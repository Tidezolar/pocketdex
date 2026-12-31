"""aiohttp HTTP API, WebSocket event stream and static PWA hosting."""
from __future__ import annotations

import asyncio
import gzip
import json
import logging
import mimetypes
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from aiohttp import WSMsgType, web

from . import APP_ID, APP_NAME, PROTOCOL_VERSION, VERSION, WS_LEGACY_PROTOCOL, WS_PROTOCOL
from .assets import AssetError, AssetStore
from .auth import AuthManager, RateLimiter, consume_pair_code
from .bridge import Bridge, BridgeError
from .config import Config
from .events import EventBus
from .notifications import Notifier, ensure_vapid
from .store import Store

log = logging.getLogger("podex.web")

PUBLIC_API = {"/api/info", "/api/health", "/api/pair"}
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https: http:; connect-src 'self' ws: wss:; "
    "font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def _json_error(message: str, status: int, code: str = "error") -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}}, status=status)


def _split_host(value: str) -> str:
    value = (value or "").strip().lower()
    if value.startswith(("http://", "https://")):
        return urlsplit(value).netloc.lower()
    return value


def create_app(
    config: Config,
    store: Store,
    bridge: Bridge,
    assets: AssetStore,
    notifier: Notifier,
    auth: AuthManager,
    bus: EventBus,
) -> web.Application:
    app = web.Application(client_max_size=config.max_upload_bytes + 1024 * 1024)
    limiter = RateLimiter()
    open_sockets: set[web.WebSocketResponse] = set()
    web_dir = config.web

    # -- middlewares -----------------------------------------------------
    @web.middleware
    async def error_middleware(request: web.Request, handler):
        try:
            return await handler(request)
        except BridgeError as error:
            if request.path.startswith("/api/"):
                return _json_error(error.message, error.status, error.code)
            raise
        except AssetError as error:
            return _json_error(str(error), error.status, "asset_error")
        except web.HTTPException as exc:
            if request.path.startswith("/api/"):
                headers = {
                    key: value for key, value in (exc.headers or {}).items()
                    if key.lower() not in ("content-type", "content-length")
                }
                return web.json_response(
                    {"error": {"code": exc.reason or "http_error", "message": exc.text or exc.reason}},
                    status=exc.status, headers=headers,
                )
            raise
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("unhandled error on %s %s", request.method, request.path)
            return _json_error("服务器内部错误", 500, "internal_error")

    def origin_allowed(request: web.Request) -> bool:
        origin = request.headers.get("Origin")
        if not origin:
            return True
        try:
            origin_host = urlsplit(origin).netloc.lower()
        except ValueError:
            return False
        if not origin_host:
            return False
        if origin_host == (request.host or "").lower():
            return True
        if config.public_url and origin_host == _split_host(config.public_url):
            return True
        return False

    @web.middleware
    async def security_middleware(request: web.Request, handler):
        if request.method in MUTATING_METHODS and request.path.startswith("/api/"):
            if not origin_allowed(request):
                return _json_error("来源校验失败", 403, "bad_origin")
        response = await handler(request)
        if (isinstance(response, web.Response) and request.path.startswith("/api/")
                and response.body is not None and response.content_type == "application/json"
                and "gzip" in request.headers.get("Accept-Encoding", "").lower()
                and "Content-Encoding" not in response.headers):
            body = response.body
            if len(body) > 1024:
                compressed = gzip.compress(body, compresslevel=5)
                if len(compressed) < len(body):
                    response.body = compressed
                    response.headers["Content-Encoding"] = "gzip"
                    response.headers["Vary"] = "Accept-Encoding"
                    response.headers.pop("Content-Length", None)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        else:
            if request.path.startswith("/static/"):
                # Unversioned JS/CSS must revalidate so the service worker and
                # WebView pick up new builds after a server upgrade.
                response.headers.setdefault("Cache-Control", "no-cache")
            if not request.path.startswith("/api/assets/") and request.path not in ("/api/local-image", "/api/local-file"):
                response.headers.setdefault("Content-Security-Policy", CSP)
        return response

    @web.middleware
    async def auth_middleware(request: web.Request, handler):
        path = request.path
        if (not path.startswith("/api/") or path in PUBLIC_API or path == "/api/ws"
                or path.startswith("/api/assets/") or path in ("/api/local-image", "/api/local-file")):
            return await handler(request)
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        device = await asyncio.to_thread(auth.verify, token) if token else None
        if device is None:
            return _json_error("未登录或凭证已失效", 401, "unauthorized")
        request["device"] = device
        return await handler(request)

    app.middlewares.extend([error_middleware, security_middleware, auth_middleware])

    def device_of(request: web.Request) -> dict:
        return request.get("device") or {}

    async def read_json(request: web.Request) -> dict:
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            raise BridgeError("请求体不是有效的 JSON", 400, "bad_json")
        if not isinstance(payload, dict):
            raise BridgeError("请求体必须是 JSON 对象", 400, "bad_json")
        return payload

    # -- public endpoints ------------------------------------------------
    async def api_info(request: web.Request):
        data = await asyncio.to_thread(store.snapshot)
        status = await asyncio.to_thread(notifier.status)
        return web.json_response({
            "app": APP_ID,
            "name": APP_NAME,
            "version": VERSION,
            "protocol": PROTOCOL_VERSION,
            "server_name": data.get("server_name") or "",
            "server_time": time.time(),
            "features": {
                "webpush": bool(status["webpush"]["supported"]),
                "ntfy": True,
                "approvals": True,
            },
        })

    async def api_health(request: web.Request):
        return web.json_response({
            "ok": True,
            "version": VERSION,
            "app_server": {"connected": bool(bridge.client.connected)},
        })

    async def api_pair(request: web.Request):
        peer = request.remote or "local"
        if not limiter.allow(f"pair:{peer}", 10, 60.0):
            raise BridgeError("配对尝试过于频繁，请稍后再试", 429, "rate_limited")
        payload = await read_json(request)
        code = str(payload.get("code") or "")
        device_name = str(payload.get("device_name") or "")
        result = await asyncio.to_thread(consume_pair_code, store, code, device_name)
        if result is None:
            raise BridgeError("配对码无效或已过期", 401, "invalid_pair_code")
        data = await asyncio.to_thread(store.snapshot)
        return web.json_response({
            "token": result["token"],
            "device": {"id": result["device_id"], "name": result["name"]},
            "server": {"name": data.get("server_name") or "", "version": VERSION},
        })

    # -- account / devices ----------------------------------------------
    async def api_me(request: web.Request):
        data = await asyncio.to_thread(store.snapshot)
        status = await asyncio.to_thread(notifier.status)
        return web.json_response({
            "device": device_of(request),
            "server": {"name": data.get("server_name") or "", "version": VERSION},
            "app_server": bridge.status()["app_server"],
            "features": {"webpush": bool(status["webpush"]["supported"]), "ntfy": True, "approvals": True},
            "notifications": status,
        })

    async def api_devices(request: web.Request):
        devices = await asyncio.to_thread(auth.list_devices)
        current = device_of(request).get("id")
        for item in devices:
            item["current"] = item["id"] == current
        return web.json_response({"devices": [item for item in devices if not item["revoked"]],
                                  "all_count": len(devices)})

    async def api_device_revoke(request: web.Request):
        device_id = request.match_info["device_id"]
        revoked = await asyncio.to_thread(auth.revoke, device_id)
        if not revoked:
            raise BridgeError("设备不存在或已撤销", 404, "device_not_found")
        return web.json_response({"ok": True})

    async def api_logout(request: web.Request):
        device_id = device_of(request).get("id")
        if device_id:
            await asyncio.to_thread(auth.revoke, device_id)
        return web.json_response({"ok": True})

    # -- projects --------------------------------------------------------
    async def api_projects(request: web.Request):
        return web.json_response(await bridge.get_projects())

    async def api_project_add(request: web.Request):
        payload = await read_json(request)
        return web.json_response(await asyncio.to_thread(bridge.add_project, str(payload.get("path") or "")), status=201)

    async def api_project_remove(request: web.Request):
        payload = await read_json(request)
        return web.json_response(await asyncio.to_thread(bridge.remove_project, str(payload.get("path") or "")))

    async def api_fs_dirs(request: web.Request):
        raw_path = request.query.get("path") or None
        return web.json_response(await asyncio.to_thread(bridge.browse_dirs, raw_path))

    async def api_files(request: web.Request):
        raw_path = request.query.get("path") or ""
        return web.json_response(await asyncio.to_thread(bridge.list_files, raw_path))

    async def api_file_read(request: web.Request):
        raw_path = request.query.get("path") or ""
        return web.json_response(await asyncio.to_thread(bridge.read_file, raw_path))

    async def api_file_search(request: web.Request):
        cwd = request.query.get("cwd") or ""
        query = request.query.get("q") or ""
        return web.json_response(await bridge.search_files(cwd, query))

    async def api_skills(request: web.Request):
        cwd = request.query.get("cwd") or ""
        refresh = (request.query.get("refresh") or "").lower() in ("1", "true", "yes")
        return web.json_response(await bridge.list_skills(cwd, refresh=refresh))

    async def api_models(request: web.Request):
        refresh = (request.query.get("refresh") or "").lower() in ("1", "true", "yes")
        return web.json_response(await bridge.list_models(refresh=refresh))

    async def api_account(request: web.Request):
        refresh = (request.query.get("refresh") or "").lower() in ("1", "true", "yes")
        return web.json_response(await bridge.get_account_status(refresh=refresh))

    # -- threads ---------------------------------------------------------
    async def api_threads(request: web.Request):
        cwd = request.query.get("cwd") or None
        try:
            limit = int(request.query.get("limit") or 200)
        except ValueError:
            raise BridgeError("limit 参数无效", 400, "bad_request")
        return web.json_response(await bridge.get_threads(cwd=cwd, limit=limit))

    async def api_thread(request: web.Request):
        return web.json_response(await bridge.get_thread(request.match_info["tid"]))

    async def api_thread_turns(request: web.Request):
        tid = request.match_info["tid"]
        try:
            limit = int(request.query.get("limit") or 8)
        except ValueError:
            raise BridgeError("limit 参数无效", 400, "bad_request")
        cursor = request.query.get("cursor") or None
        lite = (request.query.get("lite") or "").lower() in ("1", "true", "yes")
        return web.json_response(await bridge.get_turns(tid, limit=limit, cursor=cursor, lite=lite))

    async def api_thread_item(request: web.Request):
        tid = request.match_info["tid"]
        turn_id = request.query.get("turn_id") or ""
        item_id = request.match_info["item_id"]
        return web.json_response(await bridge.get_item(tid, turn_id, item_id))

    async def api_thread_messages(request: web.Request):
        tid = request.match_info["tid"]
        payload = await read_json(request)
        text = payload.get("text") if isinstance(payload.get("text"), str) else ""
        images = payload.get("images") if isinstance(payload.get("images"), list) else []
        files = payload.get("files") if isinstance(payload.get("files"), list) else []
        skills = payload.get("skills") if isinstance(payload.get("skills"), list) else []
        model = payload.get("model") if isinstance(payload.get("model"), str) else None
        effort = payload.get("effort") if isinstance(payload.get("effort"), str) else None
        cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
        result = await bridge.send_message(
            tid, text, images=images, cwd=cwd, files=files, skills=skills, model=model, effort=effort,
        )
        return web.json_response(result, status=201)

    async def api_thread_interrupt(request: web.Request):
        tid = request.match_info["tid"]
        return web.json_response(await bridge.interrupt(tid))

    async def api_thread_rename(request: web.Request):
        tid = request.match_info["tid"]
        payload = await read_json(request)
        return web.json_response(await bridge.rename(tid, str(payload.get("name") or "")))

    async def api_thread_review(request: web.Request):
        tid = request.match_info["tid"]
        return web.json_response(await bridge.start_review(tid), status=201)

    async def api_thread_compact(request: web.Request):
        tid = request.match_info["tid"]
        return web.json_response(await bridge.compact_thread(tid))

    async def api_thread_delete(request: web.Request):
        tid = request.match_info["tid"]
        return web.json_response(await bridge.delete_thread(tid))

    # -- approvals -------------------------------------------------------
    async def api_approvals(request: web.Request):
        thread_id = request.query.get("thread_id") or None
        return web.json_response({"approvals": bridge.list_approvals(thread_id)})

    async def api_approval_resolve(request: web.Request):
        approval_id = request.match_info["approval_id"]
        payload = await read_json(request)
        decision = str(payload.get("decision") or "")
        return web.json_response(bridge.resolve_approval(approval_id, decision))

    # -- uploads / assets -----------------------------------------------
    async def api_upload(request: web.Request):
        if request.content_length and request.content_length > config.max_upload_bytes + 1024 * 1024:
            raise AssetError("文件过大", 413)
        try:
            reader = await request.multipart()
        except AssertionError:
            raise AssetError("请使用 multipart/form-data 上传文件", 400)
        try:
            while True:
                part = await reader.next()
                if part is None:
                    break
                if getattr(part, "name", None) != "file":
                    continue
                buffer = bytearray()
                while True:
                    chunk = await part.read_chunk(64 * 1024)
                    if not chunk:
                        break
                    buffer.extend(chunk)
                    if len(buffer) > config.max_upload_bytes:
                        raise AssetError("文件超过大小限制", 413)
                filename = getattr(part, "filename", None) or "file"
                result = await asyncio.to_thread(assets.save_bytes, bytes(buffer), filename)
                return web.json_response(result, status=201)
        finally:
            try:
                await reader.release()
            except Exception:
                pass
        raise AssetError("缺少 file 字段", 400)

    async def api_asset(request: web.Request):
        asset_id = request.match_info["asset_id"]
        signature = request.query.get("sig") or ""
        path = await asyncio.to_thread(assets.verify_asset, asset_id, signature)
        if path is None:
            raise BridgeError("文件不存在或链接已失效", 404, "asset_not_found")
        is_image = assets.is_image_path(path)
        filename = quote(path.name, safe="")
        headers = {
            "Content-Type": assets.mime_for(path) if is_image else "application/octet-stream",
            "Content-Disposition": f"{'inline' if is_image else 'attachment'}; filename*=UTF-8''{filename}",
            "Cache-Control": "private, max-age=31536000, immutable" if is_image else "private, max-age=3600",
        }
        return web.FileResponse(path, headers=headers)

    async def api_local_image(request: web.Request):
        raw_path = request.query.get("path") or ""
        signature = request.query.get("sig") or ""
        path = await asyncio.to_thread(assets.verify_local_request, raw_path, signature)
        if path is None:
            raise BridgeError("图片不存在或链接已失效", 404, "local_image_not_found")
        return web.FileResponse(path, headers={
            "Content-Type": assets.mime_for(path),
            "Cache-Control": "private, max-age=3600",
        })

    async def api_local_file(request: web.Request):
        raw_path = request.query.get("path") or ""
        signature = request.query.get("sig") or ""
        path = await asyncio.to_thread(assets.verify_local_file_request, raw_path, signature)
        if path is None:
            raise BridgeError("文件不存在或链接已失效", 404, "local_file_not_found")
        mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        filename = quote(path.name, safe="")
        return web.FileResponse(path, headers={
            "Content-Type": mime,
            "Content-Disposition": f"inline; filename*=UTF-8''{filename}",
            "Cache-Control": "private, max-age=3600",
        })

    # -- notifications ---------------------------------------------------
    async def api_notifications_status(request: web.Request):
        return web.json_response(await asyncio.to_thread(notifier.status))

    async def api_notifications_vapid(request: web.Request):
        try:
            vapid = await asyncio.to_thread(ensure_vapid, store)
            public_key = vapid["public_key"]
        except Exception as error:  # noqa: BLE001
            raise BridgeError(f"Web Push 不可用：{type(error).__name__}", 501, "webpush_unavailable")
        return web.json_response({"public_key": public_key})

    async def api_notifications_settings(request: web.Request):
        payload = await read_json(request)

        def mutate(data):
            settings = data.setdefault("settings", {})
            if isinstance(payload.get("ntfy"), dict):
                ntfy = settings.setdefault("ntfy", {})
                incoming = payload["ntfy"]
                if "enabled" in incoming:
                    ntfy["enabled"] = bool(incoming["enabled"])
                if isinstance(incoming.get("url"), str):
                    ntfy["url"] = incoming["url"].strip()[:300]
                if isinstance(incoming.get("topic"), str):
                    ntfy["topic"] = incoming["topic"].strip()[:120]
                if "token" in incoming and isinstance(incoming.get("token"), str):
                    ntfy["token"] = incoming["token"].strip()[:300]
            if isinstance(payload.get("webpush"), dict):
                webpush = settings.setdefault("webpush", {})
                if "enabled" in payload["webpush"]:
                    webpush["enabled"] = bool(payload["webpush"]["enabled"])

        await asyncio.to_thread(store.mutate, mutate)
        return web.json_response(await asyncio.to_thread(notifier.status))

    async def api_notifications_subscribe(request: web.Request):
        payload = await read_json(request)
        subscription = payload.get("subscription")
        if not isinstance(subscription, dict):
            raise BridgeError("缺少 subscription", 400, "bad_subscription")
        endpoint = subscription.get("endpoint")
        keys = subscription.get("keys")
        if (not isinstance(endpoint, str) or not endpoint.startswith("https://")
                or not isinstance(keys, dict) or not isinstance(keys.get("p256dh"), str)
                or not isinstance(keys.get("auth"), str)):
            raise BridgeError("无效的推送订阅", 400, "bad_subscription")
        entry = {
            "endpoint": endpoint[:1000],
            "keys": {"p256dh": keys["p256dh"][:200], "auth": keys["auth"][:100]},
            "created_at": time.time(),
            "device_id": device_of(request).get("id"),
        }

        def mutate(data):
            subscriptions = data.setdefault("push_subscriptions", [])
            subscriptions[:] = [sub for sub in subscriptions if sub.get("endpoint") != entry["endpoint"]]
            subscriptions.append(entry)
            return len(subscriptions)

        count = await asyncio.to_thread(store.mutate, mutate)
        return web.json_response({"ok": True, "subscriptions": count})

    async def api_notifications_unsubscribe(request: web.Request):
        payload = await read_json(request)
        endpoint = str(payload.get("endpoint") or "")

        def mutate(data):
            subscriptions = data.setdefault("push_subscriptions", [])
            before = len(subscriptions)
            subscriptions[:] = [sub for sub in subscriptions if sub.get("endpoint") != endpoint]
            return before - len(subscriptions)

        removed = await asyncio.to_thread(store.mutate, mutate)
        return web.json_response({"ok": True, "removed": removed})

    async def api_notifications_test(request: web.Request):
        result = await notifier.test()
        return web.json_response({"ok": True, "results": result})

    # -- websocket -------------------------------------------------------
    async def api_ws(request: web.Request):
        token = ""
        header = request.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
        if not token:
            protocols = request.headers.get("Sec-WebSocket-Protocol", "")
            for part in [piece.strip() for piece in protocols.split(",")]:
                if part.startswith("token."):
                    token = part[6:].strip()
        if not token:
            token = request.query.get("token", "")
        device = await asyncio.to_thread(auth.verify, token) if token else None
        if device is None:
            return _json_error("未登录或凭证已失效", 401, "unauthorized")
        if not origin_allowed(request):
            return _json_error("来源校验失败", 403, "bad_origin")
        ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=1024 * 1024,
                                   protocols=(WS_PROTOCOL, WS_LEGACY_PROTOCOL))
        await ws.prepare(request)
        open_sockets.add(ws)
        queue = bus.subscribe()
        sender = asyncio.create_task(_ws_sender(ws, queue))
        try:
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    try:
                        payload = json.loads(message.data)
                    except ValueError:
                        continue
                    if isinstance(payload, dict) and payload.get("type") == "ping":
                        try:
                            queue.put_nowait({"type": "pong", "ts": time.time()})
                        except asyncio.QueueFull:
                            pass
                elif message.type == WSMsgType.ERROR:
                    break
        finally:
            sender.cancel()
            try:
                await sender
            except (asyncio.CancelledError, Exception):
                pass
            bus.unsubscribe(queue)
            open_sockets.discard(ws)
            if not ws.closed:
                await ws.close()
        return ws

    async def _ws_sender(ws: web.WebSocketResponse, queue: asyncio.Queue) -> None:
        try:
            await ws.send_json({
                "type": "hello",
                "app": APP_ID,
                "version": VERSION,
                "protocol": PROTOCOL_VERSION,
                "app_server_connected": bool(bridge.client.connected),
                "server_time": time.time(),
            })
            while True:
                event = await queue.get()
                await ws.send_str(json.dumps(event, ensure_ascii=False))
        except (asyncio.CancelledError, ConnectionError):
            raise
        except Exception:  # noqa: BLE001
            pass

    # -- static PWA ------------------------------------------------------
    async def page_index(request: web.Request):
        path = web_dir / "index.html"
        if not path.exists():
            raise web.HTTPNotFound(text="PWA 资源缺失")
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    async def page_sw(request: web.Request):
        path = web_dir / "sw.js"
        if not path.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
            "Content-Type": "application/javascript; charset=utf-8",
        })

    async def page_manifest(request: web.Request):
        path = web_dir / "manifest.webmanifest"
        if not path.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={
            "Cache-Control": "no-cache",
            "Content-Type": "application/manifest+json; charset=utf-8",
        })

    async def page_favicon(request: web.Request):
        path = web_dir / "icons" / "icon-192.png"
        if not path.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})

    # -- routes ----------------------------------------------------------
    app.router.add_get("/api/info", api_info)
    app.router.add_get("/api/health", api_health)
    app.router.add_post("/api/pair", api_pair)
    app.router.add_get("/api/ws", api_ws)

    app.router.add_get("/api/me", api_me)
    app.router.add_get("/api/devices", api_devices)
    app.router.add_delete("/api/devices/{device_id}", api_device_revoke)
    app.router.add_post("/api/logout", api_logout)

    app.router.add_get("/api/projects", api_projects)
    app.router.add_post("/api/projects", api_project_add)
    app.router.add_delete("/api/projects", api_project_remove)
    app.router.add_get("/api/fs/dirs", api_fs_dirs)
    app.router.add_get("/api/files", api_files)
    app.router.add_get("/api/files/read", api_file_read)
    app.router.add_get("/api/files/search", api_file_search)
    app.router.add_get("/api/skills", api_skills)
    app.router.add_get("/api/models", api_models)
    app.router.add_get("/api/account", api_account)

    app.router.add_get("/api/threads", api_threads)
    app.router.add_get("/api/threads/{tid}", api_thread)
    app.router.add_get("/api/threads/{tid}/turns", api_thread_turns)
    app.router.add_get("/api/threads/{tid}/items/{item_id}", api_thread_item)
    app.router.add_post("/api/threads/{tid}/messages", api_thread_messages)
    app.router.add_post("/api/threads/{tid}/interrupt", api_thread_interrupt)
    app.router.add_post("/api/threads/{tid}/rename", api_thread_rename)
    app.router.add_post("/api/threads/{tid}/review", api_thread_review)
    app.router.add_post("/api/threads/{tid}/compact", api_thread_compact)
    app.router.add_delete("/api/threads/{tid}", api_thread_delete)

    app.router.add_get("/api/approvals", api_approvals)
    app.router.add_post("/api/approvals/{approval_id}", api_approval_resolve)

    app.router.add_post("/api/uploads", api_upload)
    app.router.add_get("/api/assets/{asset_id}", api_asset)
    app.router.add_get("/api/local-image", api_local_image)
    app.router.add_get("/api/local-file", api_local_file)

    app.router.add_get("/api/notifications/status", api_notifications_status)
    app.router.add_get("/api/notifications/vapid", api_notifications_vapid)
    app.router.add_put("/api/notifications/settings", api_notifications_settings)
    app.router.add_post("/api/notifications/subscribe", api_notifications_subscribe)
    app.router.add_post("/api/notifications/unsubscribe", api_notifications_unsubscribe)
    app.router.add_post("/api/notifications/test", api_notifications_test)

    app.router.add_get("/", page_index)
    app.router.add_get("/pair", page_index)
    app.router.add_get("/sw.js", page_sw)
    app.router.add_get("/manifest.webmanifest", page_manifest)
    app.router.add_get("/favicon.ico", page_favicon)
    if web_dir.exists():
        app.router.add_static("/static/", web_dir, show_index=False, follow_symlinks=False)

    async def on_shutdown(_app: web.Application):
        for ws in list(open_sockets):
            try:
                await ws.close()
            except Exception:
                pass
        open_sockets.clear()

    app.on_shutdown.append(on_shutdown)
    return app