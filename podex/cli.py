"""Podex command line entry point."""
from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import json
import logging
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

from . import APP_NAME, VERSION
from .app_server import AppServerClient, AppServerDisconnected, AppServerError
from .assets import AssetStore
from .auth import AuthManager, create_pair_code
from .bridge import Bridge
from .config import Config, load_config
from .events import EventBus
from .notifications import Notifier
from .store import Store
from .web import create_app

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def primary_ipv4() -> str:
    """Best-effort primary IPv4 address of this host (no packet is sent)."""
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))  # TEST-NET-1, only selects the outgoing interface
        ip = sock.getsockname()[0]
    except OSError:
        return ""
    finally:
        sock.close()
    return "" if not ip or ip.startswith("127.") else ip


def suggest_base_urls(config: Config) -> list[str]:
    """URLs a phone on the same network can use to reach this server directly."""
    urls: list[str] = []
    if config.public_url:
        urls.append(config.public_url.rstrip("/"))
    host = (config.host or "").strip()
    if host in ("0.0.0.0", "::", ""):
        ip = primary_ipv4()
        if ip:
            urls.append(f"http://{ip}:{config.port}")
    elif host not in LOOPBACK_HOSTS:
        literal = f"[{host}]" if ":" in host and not host.startswith("[") else host
        urls.append(f"http://{literal}:{config.port}")
    unique: list[str] = []
    for url in urls:
        if url not in unique:
            unique.append(url)
    return unique


def pair_link(base: str, code: str) -> str:
    """One-tap deep link understood by Podex for Android (podex://pair?...)."""
    return f"podex://pair?url={quote(base.rstrip('/'), safe='')}&code={code}"


def print_pair_targets(base: str, code: str) -> None:
    print(f"手机访问地址: {base}")
    print(f"一键配对链接: {pair_link(base, code)}")
    print(f"网页配对链接: {base.rstrip('/')}/#/pair?code={code}")
    print("提示: Android 应用点「粘贴」可识别一键配对链接；手机浏览器可直接打开网页配对链接。")


SSH_KEY_COMMENT = "podex-android"
SSH_JUMP_KEY_COMMENT = "podex-android-jump"
# Lines written by PocketDex (before the rename) are still recognized and upgraded in place.
SSH_TARGET_COMMENTS = {SSH_KEY_COMMENT, "pocketdex-android"}


def format_ttl(ttl: float) -> str:
    seconds = max(0, int(ttl))
    if seconds >= 60 and seconds % 60 == 0:
        return f"{seconds // 60} 分钟"
    if seconds >= 60:
        return f"{seconds // 60} 分 {seconds % 60} 秒"
    return f"{seconds} 秒"


def parse_gateway(value: str) -> tuple[str, int]:
    """Parses an SSH gateway given as host:port (IPv6 as [addr]:port; bare host uses port 22)."""
    text = (value or "").strip()
    if not text:
        raise ValueError("SSH 网关地址不能为空，例如 --gateway 192.144.128.48:33167")
    if text.startswith("["):
        host, _sep, rest = text[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") else 22
    elif text.count(":") == 1:
        host, port_text = text.rsplit(":", 1)
        port = int(port_text)
    else:
        host, port = text, 22
    host = host.strip()
    if not host or not (0 < port < 65536):
        raise ValueError("SSH 网关地址应形如 host:port，端口范围 1-65535")
    return host, port


def load_or_create_ssh_key(state_dir: Path) -> tuple[bytes, str]:
    """Returns (PEM private key, OpenSSH public key line) for the app's tunnel key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    ssh_dir = Path(state_dir) / "ssh"
    key_path = ssh_dir / "id_ecdsa"
    if key_path.exists():
        pem = key_path.read_bytes()
        key = serialization.load_pem_private_key(pem, password=None)
    else:
        ssh_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(ssh_dir, 0o700)
        except OSError:
            pass
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(pem)
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode("ascii")
    return pem, f"{public} {SSH_KEY_COMMENT}"


def ssh_authorized_key_line(public_line: str, server_port: int, extra_forward: tuple[str, int] | None = None,
                            jump_only: bool = False) -> str:
    """Builds the restricted authorized_keys line for the lane key.

    Target-side lines allow forwarding to the Podex port (and, when the server also acts as
    a jump host, to the final target's sshd). jump_only lines are for a separate jump host and
    only allow forwarding to the final target's sshd.
    """
    key_part = " ".join(public_line.split()[:2])
    if jump_only and extra_forward:
        targets = [f"{extra_forward[0]}:{int(extra_forward[1])}"]
        comment = SSH_JUMP_KEY_COMMENT
    else:
        targets = [f"127.0.0.1:{int(server_port)}"]
        if extra_forward:
            targets.append(f"{extra_forward[0]}:{int(extra_forward[1])}")
        comment = SSH_KEY_COMMENT
    permit = ",".join(f'permitopen="{target}"' for target in targets)
    options = f'restrict,port-forwarding,{permit},command="/bin/false"'
    return f"{options} {key_part} {comment}"


def ensure_authorized_key(public_line: str, server_port: int, authorized_keys: Path | None = None,
                          extra_forward: tuple[str, int] | None = None) -> bool:
    """Adds or updates the managed restricted key line in authorized_keys. True when changed."""
    path = Path(authorized_keys) if authorized_keys else Path.home() / ".ssh" / "authorized_keys"
    blob = public_line.split()[1]
    desired = ssh_authorized_key_line(public_line, server_port, extra_forward=extra_forward)
    old_text = path.read_text(encoding="utf-8") if path.exists() else ""
    new_lines: list[str] = []
    placed = False
    for line in old_text.splitlines():
        parts = line.split()
        is_managed = blob in line and parts and parts[-1] in SSH_TARGET_COMMENTS
        if is_managed:
            if not placed:
                new_lines.append(desired)
                placed = True
            continue
        new_lines.append(line)
    if not placed:
        new_lines.append(desired)
    new_text = "\n".join(new_lines) + "\n"
    if new_text == old_text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    path.write_text(new_text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return True


def ssh_pair_link(host: str, port: int, user: str, local_port: int, code: str, pem: bytes,
                  target_host: str | None = None, target_port: int | None = None,
                  target_user: str | None = None) -> str:
    key_b64 = base64.urlsafe_b64encode(pem).decode("ascii").rstrip("=")
    base = f"http://127.0.0.1:{int(local_port)}"
    link = (
        f"podex://pair?url={quote(base, safe='')}&code={quote(code, safe='')}"
        f"&ssh_host={quote(host, safe='')}&ssh_port={int(port)}"
        f"&ssh_user={quote(user, safe='')}&ssh_key={key_b64}"
    )
    if target_host and target_port:
        link += f"&ssh_target_host={quote(target_host, safe='')}&ssh_target_port={int(target_port)}"
        if target_user:
            link += f"&ssh_target_user={quote(target_user, safe='')}"
    return link


def build_runtime(config: Config):
    store = Store(config.state)
    assets = AssetStore(config.state, store, config.max_upload_bytes)
    auth = AuthManager(store)
    bus = EventBus()
    notifier = Notifier(store, config)
    client = AppServerClient(config.socket)
    bridge = Bridge(client, store, config, bus, assets, notifier)
    app = create_app(config, store, bridge, assets, notifier, auth, bus)

    async def on_startup(_app):
        await bridge.start()

    async def on_cleanup(_app):
        await bridge.stop()
        await notifier.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app, bridge


def cmd_serve(args) -> int:
    config = load_config(
        args.config,
        host=args.host,
        port=args.port,
        state_dir=args.state,
        socket_path=args.socket,
        public_url=args.public_url,
        poll_interval=args.poll_interval,
    )
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    store = Store(config.state)
    snapshot = store.snapshot()
    devices = [dev for dev in snapshot.get("devices", []) if not dev.get("revoked_at")]
    app, _bridge = build_runtime(config)

    from aiohttp import web

    banner = (
        f"{APP_NAME} {VERSION} listening on http://{config.host}:{config.port}\n"
        f"  state     : {config.state}\n"
        f"  app-server: {config.socket}\n"
        f"  devices   : {len(devices)} paired"
    )
    phone_urls = suggest_base_urls(config)
    if phone_urls:
        banner += "\n  phone url : " + ", ".join(phone_urls)
    print(banner, flush=True)
    if not devices:
        print("  尚未配对设备：运行 `python -m podex pair` 生成配对码。", flush=True)
    web.run_app(app, host=config.host, port=config.port, print=None, access_log=None, handle_signals=True)
    return 0


def cmd_pair(args) -> int:
    config = load_config(args.config, state_dir=args.state, public_url=args.url)
    store = Store(config.state)
    result = create_pair_code(store, ttl=args.ttl, note=args.note or "")
    snapshot = store.snapshot()
    code = result["code"]
    base = (args.url or config.public_url or "").rstrip("/")
    ttl = int(result["ttl"])
    ttl_text = format_ttl(ttl)
    print(f"配对码: {code}")
    print(f"有效期: {ttl_text}，一次性使用")
    print(f"服务器: {snapshot.get('server_name') or ''}")
    if base:
        print_pair_targets(base, code)
        return 0
    candidates = suggest_base_urls(config)
    if candidates:
        print_pair_targets(candidates[0], code)
        for extra in candidates[1:]:
            print(f"其他可用地址: {extra}")
        return 0
    print("提示: 服务当前仅监听 127.0.0.1，手机无法直接连接。")
    print("      让手机直连：在 config.toml 设置 host = \"0.0.0.0\"（或运行 ./scripts/install.sh --lan）后重启服务；")
    print("      也可以用 --url http://<服务器IP或域名>:8790 生成配对链接。")
    return 0


def cmd_ssh_pair(args) -> int:
    config = load_config(args.config, state_dir=args.state)
    host, port = parse_gateway(args.gateway)
    ssh_user = (args.ssh_user or getpass.getuser()).strip()
    if not ssh_user:
        raise ValueError("SSH 用户名不能为空")
    local_port = int(args.local_port)
    if not (1024 <= local_port <= 65535):
        raise ValueError("手机本地端口应在 1024-65535 之间")
    target = None
    if args.target:
        target_host, target_port = parse_gateway(args.target)
        target_user = (args.target_user or ssh_user).strip()
        if not target_user:
            raise ValueError("目标服务器 SSH 用户名不能为空")
        target = (target_host, target_port, target_user)
    pem, public_line = load_or_create_ssh_key(config.state)
    authorized_keys = Path(args.authorized_keys).expanduser() if args.authorized_keys else None
    extra_forward = (target[0], target[1]) if target else None
    changed = ensure_authorized_key(public_line, config.port, authorized_keys, extra_forward=extra_forward)
    store = Store(config.state)
    result = create_pair_code(store, ttl=args.ttl, note=args.note or "ssh")
    code = result["code"]
    if target:
        link = ssh_pair_link(host, port, ssh_user, local_port, code, pem,
                             target_host=target[0], target_port=target[1], target_user=target[2])
    else:
        link = ssh_pair_link(host, port, ssh_user, local_port, code, pem)
    print(f"配对码: {code}")
    print(f"有效期: {format_ttl(result['ttl'])}，一次性使用")
    if target:
        print(f"SSH 跳板机: {host}:{port}（用户 {ssh_user}）")
        print(f"SSH 目标服务器: {target[0]}:{target[1]}（用户 {target[2]}）")
    else:
        print(f"SSH 网关: {host}:{port}（用户 {ssh_user}）")
    if target:
        allowed = f'127.0.0.1:{config.port} 与 {target[0]}:{target[1]}'
    else:
        allowed = f'127.0.0.1:{config.port}'
    if changed:
        print(f"已更新受限 SSH 公钥到 authorized_keys（允许转发到 {allowed}，不能登录 shell）。")
    else:
        print(f"authorized_keys 中已有该受限 SSH 公钥（允许转发到 {allowed}）。")
    if target:
        jump_line = ssh_authorized_key_line(public_line, config.port, extra_forward=extra_forward, jump_only=True)
        print("如果跳板机是另一台机器（本机 authorized_keys 不是跳板机的），请把下面这行加入跳板机的 ~/.ssh/authorized_keys：")
        print(jump_line)
        print("如果跳板机与当前服务器是同一台机器 / 同一个账号，上面的授权已自动生效，无需额外操作。")
    print("一键配对链接（含 SSH 通道配置；复制到手机剪贴板，在 Podex Android 应用配置页点「粘贴」）：")
    print(link)
    print("说明: 手机需能访问该 SSH 网关（例如同一校园网）；链接内含仅可转发到 Podex 端口的专用密钥，请勿公开分享。")
    print("      需要 Podex Android v0.5.0 及以上。" if target else "      需要 Podex Android v0.4.0 及以上。")
    return 0


def cmd_devices(args) -> int:
    config = load_config(args.config, state_dir=args.state)
    store = Store(config.state)
    auth = AuthManager(store)
    if args.revoke:
        ok = auth.revoke(args.revoke)
        print("已撤销设备访问权限" if ok else "未找到该设备或已撤销")
        return 0 if ok else 1
    devices = auth.list_devices()
    active = [item for item in devices if not item["revoked"]]
    if not active:
        print("暂无已配对设备。")
        return 0
    print(f"{'ID':<14} {'名称':<20} {'最近使用':<20} {'创建时间'}")
    for item in active:
        last_seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(item.get("last_seen_at") or 0))
        created = time.strftime("%Y-%m-%d %H:%M", time.localtime(item.get("created_at") or 0))
        print(f"{item['id']:<14} {item['name'][:18]:<20} {last_seen:<20} {created}")
    return 0


def cmd_doctor(args) -> int:
    config = load_config(args.config, state_dir=args.state, socket_path=args.socket)
    report: dict = {"version": VERSION, "state_dir": str(config.state), "socket": str(config.socket)}

    async def probe():
        client = AppServerClient(config.socket)
        await client.start()
        try:
            await client.wait_connected(8)
            rows = await client.call("thread/list", {"limit": 5, "sourceKinds": []}, timeout=15)
            report["app_server"] = {"connected": True, "threads_seen": len((rows or {}).get("data") or [])}
        except (asyncio.TimeoutError, AppServerDisconnected, AppServerError, PermissionError, OSError, ValueError) as error:
            report["app_server"] = {"connected": False, "error": f"{type(error).__name__}: {str(error)[:160]}"}
        finally:
            await client.stop()

    asyncio.run(probe())
    try:
        store = Store(config.state)
        snapshot = store.snapshot()
        report["state"] = {
            "ok": True,
            "devices": len([dev for dev in snapshot.get("devices", []) if not dev.get("revoked_at")]),
            "projects": len(snapshot.get("projects", [])),
        }
    except Exception as error:  # noqa: BLE001
        report["state"] = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    report["web"] = {"ok": (config.web / "index.html").exists(), "dir": str(config.web)}
    report["access"] = {"listen": f"{config.host}:{config.port}", "urls": suggest_base_urls(config)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("app_server", {}).get("connected") else 1


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=None, help="配置文件路径（默认 ~/.config/podex/config.toml）")
    common.add_argument("--state", default=None, help="状态目录（默认 ~/.local/state/podex）")

    parser = argparse.ArgumentParser(prog="podex", description=f"{APP_NAME} — 自托管 Codex 移动端服务")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", parents=[common], help="启动 HTTP/WebSocket 服务与内置 PWA")
    serve.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1）")
    serve.add_argument("--port", type=int, default=None, help="监听端口（默认 8790）")
    serve.add_argument("--socket", default=None, help="Codex app-server Unix socket 路径")
    serve.add_argument("--public-url", default=None, help="对外访问地址（通知点击链接、配对链接使用）")
    serve.add_argument("--poll-interval", type=float, default=None, help="后台完成状态轮询间隔（秒，默认 10）")
    serve.add_argument("--quiet", action="store_true", help="减少日志输出")
    serve.set_defaults(func=cmd_serve)

    pair = sub.add_parser("pair", parents=[common], help="生成一次性配对码")
    pair.add_argument("--ttl", type=float, default=600, help="有效期秒数（默认 600，最大 1800）")
    pair.add_argument("--url", default=None, help="PWA 对外地址，用于打印配对链接")
    pair.add_argument("--note", default="", help="备注")
    pair.set_defaults(func=cmd_pair)

    ssh_pair = sub.add_parser(
        "ssh-pair",
        parents=[common],
        help="生成经 SSH 网关连接的一键配对链接（服务器在校园网、内网或跳板机后）",
    )
    ssh_pair.add_argument("--gateway", required=True, metavar="HOST:PORT", help="手机可访问的 SSH 网关 / 跳板机地址，如 192.144.128.48:33167")
    ssh_pair.add_argument("--target", default=None, metavar="HOST:PORT", help="经跳板机跳转后的目标服务器 sshd 地址，如 183.174.228.167:5102（省略表示网关本身就是目标）")
    ssh_pair.add_argument("--ssh-user", default=None, help="SSH 登录用户名（跳板机与目标服务器默认使用同一用户名）")
    ssh_pair.add_argument("--target-user", default=None, help="目标服务器 SSH 用户名（默认与 --ssh-user 相同）")
    ssh_pair.add_argument("--local-port", type=int, default=18790, help="手机端本地转发端口（默认 18790）")
    ssh_pair.add_argument("--authorized-keys", default=None, help="authorized_keys 路径（默认 ~/.ssh/authorized_keys）")
    ssh_pair.add_argument("--ttl", type=float, default=600, help="配对码有效期秒数（默认 600，最大 1800）")
    ssh_pair.add_argument("--note", default="", help="备注")
    ssh_pair.set_defaults(func=cmd_ssh_pair)

    devices = sub.add_parser("devices", parents=[common], help="查看或撤销已配对设备")
    devices.add_argument("--revoke", default=None, metavar="DEVICE_ID", help="撤销指定设备")
    devices.set_defaults(func=cmd_devices)

    doctor = sub.add_parser("doctor", parents=[common], help="自检：app-server 连接、状态目录与静态资源")
    doctor.add_argument("--socket", default=None, help="Codex app-server Unix socket 路径")
    doctor.set_defaults(func=cmd_doctor)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except SystemExit:
        raise
    except Exception as error:  # noqa: BLE001
        print(f"错误: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())