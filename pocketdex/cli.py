"""PocketDex command line entry point."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time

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
    print(banner, flush=True)
    if not devices:
        print("  尚未配对设备：运行 `python -m pocketdex pair` 生成配对码。", flush=True)
    web.run_app(app, host=config.host, port=config.port, print=None, access_log=None, handle_signals=True)
    return 0


def cmd_pair(args) -> int:
    config = load_config(args.config, state_dir=args.state, public_url=args.url)
    store = Store(config.state)
    result = create_pair_code(store, ttl=args.ttl, note=args.note or "")
    snapshot = store.snapshot()
    code = result["code"]
    base = (args.url or config.public_url or "").rstrip("/")
    print(f"配对码: {code}")
    print(f"有效期: {int(result['ttl'] // 60)} 分钟，一次性使用")
    print(f"服务器: {snapshot.get('server_name') or ''}")
    if base:
        print(f"配对链接: {base}/#/pair?code={code}")
    else:
        print("提示: 在服务器地址基础上打开 PWA，进入配对页输入配对码；"
              "或用 --url https://你的地址 生成配对链接。")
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
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("app_server", {}).get("connected") else 1


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=None, help="配置文件路径（默认 ~/.config/pocketdex/config.toml）")
    common.add_argument("--state", default=None, help="状态目录（默认 ~/.local/state/pocketdex）")

    parser = argparse.ArgumentParser(prog="pocketdex", description=f"{APP_NAME} — 自托管 Codex 移动端服务")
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