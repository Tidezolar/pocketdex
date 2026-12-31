"""End-to-end HTTP + WebSocket tests for podex.web (POSIX only: uses AF_UNIX fake app-server)."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

import aiohttp
from aiohttp import FormData, WSMsgType, WSServerHandshakeError, web

from podex import VERSION
from podex.app_server import AppServerClient
from podex.assets import AssetStore
from podex.auth import AuthManager, create_pair_code
from podex.bridge import Bridge
from podex.config import Config, DEFAULT_WEB_DIR
from podex.events import EventBus
from podex.notifications import Notifier
from podex.store import Store
from podex.web import create_app
from tests.fake_app_server import FakeAppServer
from tests.fake_codex import FakeCodex

requires_posix = unittest.skipIf(os.name == "nt", "AF_UNIX transport is unavailable on Windows")
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82"
)


@requires_posix
class WebApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.home_tmp = tempfile.TemporaryDirectory(dir=Path.home(), prefix="podex-web-")
        self.addCleanup(self.home_tmp.cleanup)
        self.home = Path(self.home_tmp.name).resolve()
        self.project = self.home / "proj-web"
        self.project.mkdir()
        self.local_image = self.home / "preview.png"
        self.local_image.write_bytes(PNG_BYTES)
        self.outside_tmp = tempfile.TemporaryDirectory(prefix="podex-web-outside-")
        self.addCleanup(self.outside_tmp.cleanup)
        self.outside = Path(self.outside_tmp.name).resolve() / "outside"
        self.outside.mkdir()

        self.codex = FakeCodex()
        base = self.codex.now()
        self.codex.add_thread("thr_web_1", str(self.project), "网页对话", updated=base - 10,
                              turns=[self.codex.make_turn(text="第一轮回答"), self.codex.make_turn(text="第二轮回答")])
        running = self.codex.make_turn(status="inProgress")
        self.running_turn_id = running["id"]
        self.codex.add_thread("thr_web_active", str(self.project), "运行中", updated=base - 5,
                              status="active", turns=[running])

        self.socket_path = self.root / "app-server.sock"
        self.server = FakeAppServer(self.socket_path, handler=self.codex)
        await self.server.start()
        self.store = Store(self.state)
        self.assets = AssetStore(self.state, self.store, max_bytes=1024)
        self.bus = EventBus()
        self.config = Config(
            state_dir=str(self.state),
            socket_path=str(self.socket_path),
            monitor_enabled=False,
            public_url="https://pdex.example.com",
            approval_timeout=5.0,
            max_upload_bytes=1024,
            web_dir=str(DEFAULT_WEB_DIR),
        )
        self.notifier = Notifier(self.store, self.config)
        self.auth = AuthManager(self.store)
        self.client = AppServerClient(self.socket_path)
        self.bridge = Bridge(self.client, self.store, self.config, self.bus, self.assets, self.notifier)
        await self.bridge.start()
        await self.client.wait_connected(5)
        app = create_app(self.config, self.store, self.bridge, self.assets, self.notifier, self.auth, self.bus)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = self.runner.addresses[0][1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.session = aiohttp.ClientSession()

    async def asyncTearDown(self):
        await self.session.close()
        await self.runner.cleanup()
        await self.bridge.stop()
        await self.server.stop()
        await self.notifier.close()

    # -- helpers ---------------------------------------------------------
    async def pair(self, device_name: str = "测试手机") -> tuple[str, dict]:
        made = create_pair_code(self.store, ttl=600)
        async with self.session.post(f"{self.base}/api/pair",
                                     json={"code": made["code"], "device_name": device_name}) as response:
            self.assertEqual(response.status, 200, await response.text())
            data = await response.json()
        return data["token"], data

    @staticmethod
    def bearer(token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    async def wait_until(self, predicate, timeout: float = 3.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("condition not met in time")

    # -- tests -----------------------------------------------------------
    async def test_public_endpoints_and_static_pwa(self):
        async with self.session.get(f"{self.base}/api/info") as response:
            self.assertEqual(response.status, 200)
            info = await response.json()
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(info["app"], "podex")
        self.assertEqual(info["name"], "Podex")
        self.assertEqual(info["protocol"], 1)
        self.assertTrue(info["server_name"])
        self.assertEqual(info["features"], {"webpush": True, "ntfy": True, "approvals": True})

        async with self.session.get(f"{self.base}/api/health") as response:
            health = await response.json()
        self.assertTrue(health["ok"])
        self.assertTrue(health["app_server"]["connected"])

        async with self.session.get(f"{self.base}/") as response:
            self.assertEqual(response.status, 200)
            html = await response.text()
            self.assertEqual(response.headers["Cache-Control"], "no-cache")
            self.assertIn("script-src 'self'", response.headers["Content-Security-Policy"])
            self.assertEqual(response.headers["X-Frame-Options"], "DENY")
            self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertIn("Podex", html)
        self.assertIn('type="module"', html)
        self.assertNotIn("<script>", html)  # no inline scripts under CSP

        async with self.session.get(f"{self.base}/pair") as response:
            self.assertEqual(response.status, 200)
            self.assertIn("Podex", await response.text())

        async with self.session.get(f"{self.base}/sw.js") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Service-Worker-Allowed"], "/")
            self.assertEqual(response.headers["Cache-Control"], "no-cache")
            script = await response.text()
        self.assertIn("podex-v", script)
        self.assertIn("/static/js/app.js", script)

        async with self.session.get(f"{self.base}/manifest.webmanifest") as response:
            self.assertEqual(response.status, 200)
            manifest = await response.json()
        self.assertEqual(manifest["name"], "Podex")
        self.assertEqual(manifest["display"], "standalone")

        async with self.session.get(f"{self.base}/favicon.ico") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "image/png")

        for path, content_type in (
            ("/static/css/app.css", "text/css"),
            ("/static/js/app.js", "javascript"),
            ("/static/js/pages/chat.js", "javascript"),
            ("/static/vendor/marked.min.js", "javascript"),
            ("/static/icons/icon-192.png", "image/png"),
        ):
            async with self.session.get(f"{self.base}{path}") as response:
                self.assertEqual(response.status, 200, path)
                self.assertIn(content_type, response.headers["Content-Type"], path)
                if path.startswith("/static/js") or path.startswith("/static/css"):
                    self.assertIn("default-src 'self'", response.headers.get("Content-Security-Policy", ""))
                    self.assertEqual(response.headers.get("Cache-Control"), "no-cache")

        # Unauthenticated API access is rejected with a JSON error.
        async with self.session.get(f"{self.base}/api/me") as response:
            self.assertEqual(response.status, 401)
            payload = await response.json()
        self.assertEqual(payload["error"]["code"], "unauthorized")
        async with self.session.get(f"{self.base}/api/threads") as response:
            self.assertEqual(response.status, 401)
        async with self.session.get(f"{self.base}/api/auth/app.js") as response:
            self.assertEqual(response.status, 401)
        async with self.session.get(f"{self.base}/static/missing-file.js") as response:
            self.assertEqual(response.status, 404)

    async def test_pair_flow_devices_and_logout(self):
        made = create_pair_code(self.store, ttl=600)
        messy_code = f" {made['code'][:4].lower()}-{made['code'][4:].lower()} "
        async with self.session.post(f"{self.base}/api/pair",
                                     json={"code": messy_code, "device_name": "iPhone 16"}) as response:
            self.assertEqual(response.status, 200)
            paired = await response.json()
        self.assertTrue(paired["token"].startswith("pd_"))
        self.assertEqual(paired["device"]["name"], "iPhone 16")
        self.assertEqual(paired["server"]["version"], VERSION)
        token = paired["token"]
        device_id = paired["device"]["id"]

        # The same code cannot be used twice.
        async with self.session.post(f"{self.base}/api/pair",
                                     json={"code": made["code"], "device_name": "Again"}) as response:
            self.assertEqual(response.status, 401)
            self.assertEqual((await response.json())["error"]["code"], "invalid_pair_code")

        async with self.session.get(f"{self.base}/api/me", headers=self.bearer(token)) as response:
            self.assertEqual(response.status, 200)
            me = await response.json()
        self.assertEqual(me["device"]["id"], device_id)
        self.assertEqual(me["device"]["name"], "iPhone 16")
        self.assertTrue(me["app_server"]["connected"])
        self.assertEqual(me["server"]["version"], VERSION)
        self.assertEqual(me["notifications"]["public_url"], "https://pdex.example.com")
        self.assertTrue(me["notifications"]["webpush"]["supported"])
        self.assertFalse(me["notifications"]["ntfy"]["enabled"])
        self.assertEqual(me["features"], {"webpush": True, "ntfy": True, "approvals": True})

        async with self.session.get(f"{self.base}/api/devices", headers=self.bearer(token)) as response:
            devices = await response.json()
        self.assertEqual(len(devices["devices"]), 1)
        self.assertTrue(devices["devices"][0]["current"])
        self.assertEqual(devices["all_count"], 1)

        second_token, second = await self.pair("iPad")
        async with self.session.get(f"{self.base}/api/devices", headers=self.bearer(token)) as response:
            devices = await response.json()
        self.assertEqual(len(devices["devices"]), 2)
        self.assertEqual(sum(1 for d in devices["devices"] if d["current"]), 1)

        async with self.session.delete(f"{self.base}/api/devices/{second['device']['id']}",
                                       headers=self.bearer(token)) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"ok": True})
        async with self.session.get(f"{self.base}/api/me", headers=self.bearer(second_token)) as response:
            self.assertEqual(response.status, 401)
        async with self.session.delete(f"{self.base}/api/devices/{second['device']['id']}",
                                       headers=self.bearer(token)) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "device_not_found")
        async with self.session.get(f"{self.base}/api/devices", headers=self.bearer(token)) as response:
            devices = await response.json()
        self.assertEqual(len(devices["devices"]), 1)
        self.assertEqual(devices["all_count"], 2)

        async with self.session.post(f"{self.base}/api/logout", headers=self.bearer(token)) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"ok": True})
        async with self.session.get(f"{self.base}/api/me", headers=self.bearer(token)) as response:
            self.assertEqual(response.status, 401)

    async def test_pair_rate_limit_and_bad_requests(self):
        async with self.session.post(f"{self.base}/api/pair", data="not json",
                                     headers={"Content-Type": "application/json"}) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "bad_json")
        async with self.session.post(f"{self.base}/api/pair", json=[1, 2, 3]) as response:
            self.assertEqual(response.status, 400)
        for _ in range(8):
            async with self.session.post(f"{self.base}/api/pair", json={"code": "WRONG123"}) as response:
                self.assertEqual(response.status, 401)
        # 11th attempt within the window is throttled, even with a valid code.
        made = create_pair_code(self.store, ttl=600)
        async with self.session.post(f"{self.base}/api/pair", json={"code": made["code"]}) as response:
            self.assertEqual(response.status, 429)
            self.assertEqual((await response.json())["error"]["code"], "rate_limited")

    async def test_origin_checks_on_mutating_requests(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        async with self.session.post(f"{self.base}/api/projects", json={"path": str(self.project)},
                                     headers={**headers, "Origin": "https://evil.example.com"}) as response:
            self.assertEqual(response.status, 403)
            self.assertEqual((await response.json())["error"]["code"], "bad_origin")
        async with self.session.post(f"{self.base}/api/projects", json={"path": str(self.project)},
                                     headers={**headers, "Origin": self.base}) as response:
            self.assertEqual(response.status, 201)
        async with self.session.post(f"{self.base}/api/projects", json={"path": str(self.project)},
                                     headers={**headers, "Origin": "https://pdex.example.com"}) as response:
            self.assertEqual(response.status, 201)
        # Safe methods are not blocked by Origin.
        async with self.session.get(f"{self.base}/api/projects",
                                    headers={**headers, "Origin": "https://evil.example.com"}) as response:
            self.assertEqual(response.status, 200)

    async def test_projects_and_directory_browser(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        async with self.session.get(f"{self.base}/api/projects", headers=headers) as response:
            payload = await response.json()
        projects = payload["projects"]
        by_path = {item["path"]: item for item in projects}
        self.assertIn(str(self.project), by_path)
        self.assertEqual(by_path[str(self.project)]["thread_count"], 2)
        self.assertFalse(by_path[str(self.project)]["registered"])
        recent = payload["threads"]
        self.assertEqual([item["id"] for item in recent], ["thr_web_active", "thr_web_1"])
        self.assertEqual(recent[0]["project"], "proj-web")
        self.assertEqual(recent[0]["cwd"], str(self.project))

        async with self.session.post(f"{self.base}/api/projects", json={"path": str(self.project)},
                                     headers=headers) as response:
            self.assertEqual(response.status, 201)
            self.assertEqual(await response.json(), {"path": str(self.project), "name": "proj-web"})
        async with self.session.post(f"{self.base}/api/projects", json={"path": str(self.outside)},
                                     headers=headers) as response:
            self.assertEqual(response.status, 403)
            self.assertEqual((await response.json())["error"]["code"], "outside_home")
        async with self.session.get(f"{self.base}/api/projects", headers=headers) as response:
            projects = (await response.json())["projects"]
        self.assertTrue(next(p for p in projects if p["path"] == str(self.project))["registered"])

        async with self.session.get(f"{self.base}/api/fs/dirs", headers=headers) as response:
            self.assertEqual(response.status, 200)
            home_view = await response.json()
        self.assertTrue(home_view["is_home"])
        self.assertIn(self.home.name, [entry["name"] for entry in home_view["dirs"]])
        async with self.session.get(f"{self.base}/api/fs/dirs", params={"path": str(self.home)},
                                    headers=headers) as response:
            fixture_view = await response.json()
        self.assertIn("proj-web", [entry["name"] for entry in fixture_view["dirs"]])
        async with self.session.get(f"{self.base}/api/fs/dirs", params={"path": str(self.project)},
                                    headers=headers) as response:
            child = await response.json()
        self.assertEqual(child["path"], str(self.project))
        self.assertEqual(child["parent"], str(self.home))

        async with self.session.delete(f"{self.base}/api/projects", json={"path": str(self.project)},
                                       headers=headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"ok": True})
        # Removing a project hides it even though its cwd still owns threads.
        async with self.session.get(f"{self.base}/api/projects", headers=headers) as response:
            payload = await response.json()
        self.assertNotIn(str(self.project), {item["path"] for item in payload["projects"]})
        self.assertEqual(payload["threads"], [])
        # Adding it back lifts the hidden flag.
        async with self.session.post(f"{self.base}/api/projects", json={"path": str(self.project)},
                                     headers=headers) as response:
            self.assertEqual(response.status, 201)
        async with self.session.get(f"{self.base}/api/projects", headers=headers) as response:
            payload = await response.json()
        restored = next(item for item in payload["projects"] if item["path"] == str(self.project))
        self.assertTrue(restored["registered"])
        self.assertEqual([item["id"] for item in payload["threads"]], ["thr_web_active", "thr_web_1"])
        async with self.session.post(f"{self.base}/api/projects", data="[bad",
                                     headers={**headers, "Content-Type": "application/json"}) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "bad_json")

    async def test_server_files_list_and_read(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        docs = self.project / "docs"
        docs.mkdir()
        (docs / "pic.png").write_bytes(PNG_BYTES)
        (docs / "guide.md").write_text("# 指南\n\n![图](pic.png)\n", encoding="utf-8")
        (docs / "notes.txt").write_text("server file\n", encoding="utf-8")
        pdf_bytes = b"%PDF-1.4\n%fake\n"
        (docs / "paper.pdf").write_bytes(pdf_bytes)

        async with self.session.get(f"{self.base}/api/files", params={"path": str(docs)},
                                    headers=headers) as response:
            self.assertEqual(response.status, 200)
            listing = await response.json()
        self.assertEqual(listing["path"], str(docs))
        self.assertEqual([item["name"] for item in listing["entries"]], ["guide.md", "notes.txt", "paper.pdf", "pic.png"])
        self.assertEqual(listing["parent"], str(self.project))

        async with self.session.get(f"{self.base}/api/files/read", params={"path": str(docs / "guide.md")},
                                    headers=headers) as response:
            self.assertEqual(response.status, 200)
            markdown = await response.json()
        self.assertEqual(markdown["kind"], "markdown")
        self.assertIn("![图](/api/local-image?path=", markdown["content"])

        async with self.session.get(f"{self.base}/api/files/read", params={"path": str(docs / "notes.txt")},
                                    headers=headers) as response:
            text = await response.json()
        self.assertEqual(text["kind"], "text")
        self.assertEqual(text["content"], "server file\n")

        async with self.session.get(f"{self.base}/api/files/read", params={"path": str(docs / "pic.png")},
                                    headers=headers) as response:
            image = await response.json()
        self.assertEqual(image["kind"], "image")
        async with self.session.get(f"{self.base}{image['url']}") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.read(), PNG_BYTES)

        async with self.session.get(f"{self.base}/api/files/read", params={"path": str(docs / "paper.pdf")},
                                    headers=headers) as response:
            pdf = await response.json()
        self.assertEqual(pdf["kind"], "pdf")
        self.assertTrue(pdf["url"].startswith("/api/local-file?path="))
        async with self.session.get(f"{self.base}{pdf['url']}") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "application/pdf")
            self.assertEqual(await response.read(), pdf_bytes)
        async with self.session.get(f"{self.base}/api/local-file", params={"path": str(docs / "paper.pdf")}) as response:
            self.assertEqual(response.status, 404)

        async with self.session.get(f"{self.base}/api/files", params={"path": str(self.outside)},
                                    headers=headers) as response:
            self.assertEqual(response.status, 403)
            self.assertEqual((await response.json())["error"]["code"], "outside_home")
        async with self.session.get(f"{self.base}/api/files/read", params={"path": str(self.home / "missing.txt")},
                                    headers=headers) as response:
            self.assertEqual(response.status, 404)
        async with self.session.get(f"{self.base}/api/files", params={"path": str(docs)}) as response:
            self.assertEqual(response.status, 401)

    async def test_threads_turns_messages_interrupt_rename(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        async with self.session.get(f"{self.base}/api/threads", params={"cwd": str(self.project)},
                                    headers=headers) as response:
            self.assertEqual(response.status, 200)
            listing = await response.json()
        self.assertEqual(listing["total"], 2)
        self.assertEqual([t["id"] for t in listing["threads"]], ["thr_web_active", "thr_web_1"])
        async with self.session.get(f"{self.base}/api/threads", params={"limit": "abc"}, headers=headers) as response:
            self.assertEqual(response.status, 400)

        async with self.session.get(f"{self.base}/api/threads/thr_web_1", headers=headers) as response:
            thread = await response.json()
        self.assertEqual(thread["thread"]["title"], "网页对话")
        self.assertIsNone(thread["active_turn_id"])
        async with self.session.get(f"{self.base}/api/threads/thr_web_missing", headers=headers) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "thread_not_found")

        async with self.session.get(f"{self.base}/api/threads/thr_web_1/turns",
                                    params={"limit": 1}, headers=headers) as response:
            page = await response.json()
        self.assertEqual(len(page["turns"]), 1)
        self.assertEqual(page["turns"][0]["items"][0]["text"], "第二轮回答")
        self.assertEqual(page["next_cursor"], "1")
        async with self.session.get(f"{self.base}/api/threads/thr_web_1/turns",
                                    params={"limit": 1, "cursor": page["next_cursor"]}, headers=headers) as response:
            older = await response.json()
        self.assertEqual(older["turns"][0]["items"][0]["text"], "第一轮回答")
        self.assertIsNone(older["next_cursor"])
        async with self.session.get(f"{self.base}/api/threads/thr_web_1/turns",
                                    params={"limit": "xyz"}, headers=headers) as response:
            self.assertEqual(response.status, 400)

        # New thread through the special "new" id.
        async with self.session.post(f"{self.base}/api/threads/new/messages",
                                     json={"text": "你好，新对话", "cwd": str(self.project)},
                                     headers=headers) as response:
            self.assertEqual(response.status, 201)
            created = await response.json()
        self.assertEqual(created["action"], "started")
        self.assertTrue(created["thread_id"].startswith("thr_new_"))
        self.assertEqual(created["title"], "你好，新对话")
        # Local mutations invalidate the short catalog cache immediately.
        async with self.session.get(f"{self.base}/api/threads", params={"cwd": str(self.project)},
                                    headers=headers) as response:
            after_create = await response.json()
        self.assertIn(created["thread_id"], [item["id"] for item in after_create["threads"]])

        # Steering a running turn.
        async with self.session.post(f"{self.base}/api/threads/thr_web_active/messages",
                                     json={"text": "顺便补上测试"}, headers=headers) as response:
            self.assertEqual(response.status, 201)
            steered = await response.json()
        self.assertEqual(steered, {"action": "steered", "thread_id": "thr_web_active",
                                   "turn_id": self.running_turn_id})
        # Empty message -> 400, invalid thread -> 400, outside cwd -> 403.
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/messages",
                                     json={"text": "   "}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "empty_message")
        async with self.session.post(f"{self.base}/api/threads/bad%20id/messages",
                                     json={"text": "hi"}, headers=headers) as response:
            self.assertEqual(response.status, 400)
        async with self.session.post(f"{self.base}/api/threads/new/messages",
                                     json={"text": "hi", "cwd": str(self.outside)}, headers=headers) as response:
            self.assertEqual(response.status, 403)

        async with self.session.post(f"{self.base}/api/threads/thr_web_active/interrupt",
                                     headers=headers) as response:
            self.assertEqual(response.status, 200)
            interrupted = await response.json()
        self.assertEqual(interrupted, {"interrupted": True, "turn_id": self.running_turn_id})
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/interrupt", headers=headers) as response:
            self.assertEqual(await response.json(), {"interrupted": False})

        async with self.session.post(f"{self.base}/api/threads/thr_web_1/rename",
                                     json={"name": "新名字"}, headers=headers) as response:
            self.assertEqual(await response.json(), {"ok": True, "name": "新名字"})
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/rename",
                                     json={"name": "  "}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "empty_name")

        async with self.session.delete(f"{self.base}/api/threads/thr_web_1", headers=headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"ok": True, "thread_id": "thr_web_1"})
        self.assertNotIn("thr_web_1", self.codex.threads)
        async with self.session.get(f"{self.base}/api/threads", params={"cwd": str(self.project)},
                                    headers=headers) as response:
            after_delete = await response.json()
        self.assertNotIn("thr_web_1", [item["id"] for item in after_delete["threads"]])
        async with self.session.delete(f"{self.base}/api/threads/thr_web_1", headers=headers) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "thread_not_found")

    async def test_turns_lite_item_detail_and_gzip(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        command = {
            "type": "commandExecution", "id": "cmd_big", "command": "pytest -q",
            "cwd": str(self.project), "status": "completed", "exitCode": 0,
            "aggregatedOutput": "output-line-" * 400,
        }
        turn = self.codex.make_turn(items=[command], text="完成")
        self.codex.add_thread("thr_web_big", str(self.project), "输出较大", turns=[turn])

        async with self.session.get(f"{self.base}/api/threads/thr_web_big/turns",
                                    params={"limit": 1}, headers={**headers, "Accept-Encoding": "gzip"}) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Encoding"), "gzip")
            full = await response.json()
        full_command = next(item for item in full["turns"][0]["items"] if item["id"] == "cmd_big")
        self.assertEqual(len(full_command["output"]), len("output-line-" * 400))

        async with self.session.get(f"{self.base}/api/threads/thr_web_big/turns",
                                    params={"limit": 1, "lite": "1"}, headers=headers) as response:
            lite = await response.json()
        lite_command = next(item for item in lite["turns"][0]["items"] if item["id"] == "cmd_big")
        self.assertEqual(lite_command["output"], "")
        self.assertTrue(lite_command["output_deferred"])

        async with self.session.get(f"{self.base}/api/threads/thr_web_big/items/cmd_big",
                                    params={"turn_id": turn["id"]}, headers=headers) as response:
            self.assertEqual(response.status, 200)
            detail = await response.json()
        self.assertEqual(detail["item"]["id"], "cmd_big")
        self.assertEqual(len(detail["item"]["output"]), len("output-line-" * 400))

        async with self.session.get(f"{self.base}/api/threads/thr_web_big/items/missing",
                                    params={"turn_id": turn["id"]}, headers=headers) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "item_not_found")
        async with self.session.get(f"{self.base}/api/threads/thr_web_big/items/cmd_big",
                                    headers=headers) as response:
            self.assertEqual(response.status, 400)

    async def test_approvals_over_http(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        await self.server.send_request(601, "item/commandExecution/requestApproval", {
            "threadId": "thr_web_active", "turnId": self.running_turn_id, "itemId": "cmd_1",
            "command": "pytest -q", "cwd": str(self.project), "reason": "运行测试",
        })
        approvals: list[dict] = []

        async def fetch():
            nonlocal approvals
            async with self.session.get(f"{self.base}/api/approvals", params={"thread_id": "thr_web_active"},
                                        headers=headers) as response:
                self.assertEqual(response.status, 200)
                approvals = (await response.json())["approvals"]

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 3
        while not approvals and loop.time() < deadline:
            await fetch()
            if not approvals:
                await asyncio.sleep(0.01)
        self.assertEqual(len(approvals), 1)
        approval = approvals[0]
        self.assertEqual(approval["command"], "pytest -q")
        self.assertEqual(approval["kind"], "command")

        async with self.session.post(f"{self.base}/api/approvals/{approval['id']}",
                                     json={"decision": "maybe"}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "invalid_decision")
        async with self.session.post(f"{self.base}/api/approvals/{approval['id']}",
                                     json={"decision": "accept"}, headers=headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"ok": True, "id": approval["id"], "decision": "accept"})
        result = await self.server.wait_for_response(601)
        self.assertEqual(result["result"], {"decision": "accept"})
        async with self.session.post(f"{self.base}/api/approvals/{approval['id']}",
                                     json={"decision": "accept"}, headers=headers) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "approval_not_found")
        async with self.session.get(f"{self.base}/api/approvals", headers=headers) as response:
            self.assertEqual(await response.json(), {"approvals": []})

    async def test_uploads_assets_and_local_images(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        form = FormData()
        form.add_field("file", PNG_BYTES, filename="shot.png", content_type="image/png")
        async with self.session.post(f"{self.base}/api/uploads", data=form, headers=headers) as response:
            self.assertEqual(response.status, 201)
            saved = await response.json()
        self.assertRegex(saved["id"], r"^[a-f0-9]{24}$")
        self.assertEqual(saved["mime"], "image/png")
        self.assertEqual(saved["size"], len(PNG_BYTES))
        self.assertEqual(saved["kind"], "image")
        self.assertEqual(saved["name"], "shot.png")
        self.assertTrue(saved["url"].startswith(f"/api/assets/{saved['id']}?sig="))

        # Capability URL works without an Authorization header.
        async with self.session.get(f"{self.base}{saved['url']}") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertIn("immutable", response.headers["Cache-Control"])
            self.assertEqual(await response.read(), PNG_BYTES)
        query = parse_qs(urlsplit(saved["url"]).query)
        async with self.session.get(f"{self.base}/api/assets/{saved['id']}",
                                    params={"sig": query["sig"][0][:-1]}) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "asset_not_found")

        # Arbitrary (non-image) files are accepted and served as downloads.
        file_form = FormData()
        file_form.add_field("file", b"hello world", filename="note.txt", content_type="text/plain")
        async with self.session.post(f"{self.base}/api/uploads", data=file_form, headers=headers) as response:
            self.assertEqual(response.status, 201)
            note = await response.json()
        self.assertEqual(note["kind"], "file")
        self.assertEqual(note["name"], "note.txt")
        self.assertEqual(note["mime"], "text/plain")
        self.assertEqual(note["size"], len(b"hello world"))
        async with self.session.get(f"{self.base}{note['url']}") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "application/octet-stream")
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertEqual(await response.read(), b"hello world")

        no_file = FormData()
        no_file.add_field("other", b"x", filename="x.bin")
        async with self.session.post(f"{self.base}/api/uploads", data=no_file, headers=headers) as response:
            self.assertEqual(response.status, 400)
        big_form = FormData()
        big_form.add_field("file", PNG_BYTES + b"\x00" * 2048, filename="big.png", content_type="image/png")
        async with self.session.post(f"{self.base}/api/uploads", data=big_form, headers=headers) as response:
            self.assertEqual(response.status, 413)
            self.assertEqual((await response.json())["error"]["code"], "asset_error")

        # Sending an uploaded image attaches it as a localImage input.
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/messages",
                                     json={"text": "看图", "images": [saved["id"]]}, headers=headers) as response:
            self.assertEqual(response.status, 201)
            await response.json()
        latest_turn = self.codex.threads["thr_web_1"]["turns"][-1]
        self.assertEqual(latest_turn["items"][0]["type"], "userMessage")
        content = latest_turn["items"][0]["content"]
        self.assertEqual([item["type"] for item in content], ["text", "localImage"])
        self.assertEqual(content[0]["text"], "看图")
        self.assertTrue(content[1]["path"].startswith(str(self.state)))

        # Sending a generic file copies it into the project and references it in text.
        self.codex.add_thread("thr_file_send", str(self.project), "文件发送",
                              turns=[self.codex.make_turn(text="一")])
        async with self.session.post(f"{self.base}/api/threads/thr_file_send/messages",
                                     json={"text": "看附件", "files": [{"id": note["id"], "name": note["name"]}]},
                                     headers=headers) as response:
            self.assertEqual(response.status, 201)
            await response.json()
        latest_turn = self.codex.threads["thr_file_send"]["turns"][-1]
        content = latest_turn["items"][0]["content"]
        self.assertEqual([item["type"] for item in content], ["text"])
        lines = content[0]["text"].splitlines()
        self.assertEqual(lines[0], "看附件")
        self.assertEqual(lines[1], "")
        self.assertEqual(lines[2], "[已上传附件，请直接读取]")
        self.assertTrue(lines[3].startswith("@.podex/uploads/"))
        copied = self.project / lines[3][1:]
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.name.endswith("-note.txt"), True)
        self.assertEqual(copied.read_bytes(), b"hello world")

        # Wrong attachment kinds and too many files are rejected.
        async with self.session.post(f"{self.base}/api/threads/thr_file_send/messages",
                                     json={"text": "x", "images": [note["id"]]}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "invalid_image")
        async with self.session.post(f"{self.base}/api/threads/thr_file_send/messages",
                                     json={"text": "x", "files": [saved["id"]]}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "invalid_file")
        async with self.session.post(f"{self.base}/api/threads/thr_file_send/messages",
                                     json={"text": "x", "files": [note["id"]] * 5}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "too_many_files")

        # Signed local-image capability URL.
        local_url = self.assets.local_image_url(str(self.local_image))
        self.assertIsNotNone(local_url)
        async with self.session.get(f"{self.base}{local_url}") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertEqual(await response.read(), PNG_BYTES)
        query = parse_qs(urlsplit(local_url).query)
        async with self.session.get(f"{self.base}/api/local-image",
                                    params={"path": query["path"][0], "sig": "0" * 24}) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["error"]["code"], "local_image_not_found")
        async with self.session.get(f"{self.base}/api/local-image", params={"path": "/etc/passwd"}) as response:
            self.assertEqual(response.status, 404)

    async def test_composer_menus_skills_search_models_review_compact(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        self.codex.call_log.clear()

        # Skills list (enabled only, deduplicated, cached).
        async with self.session.get(f"{self.base}/api/skills", params={"cwd": str(self.project)},
                                    headers=headers) as response:
            self.assertEqual(response.status, 200)
            payload = await response.json()
        self.assertFalse(payload["cached"])
        self.assertEqual(payload["count"], 1)
        self.assertEqual([skill["name"] for skill in payload["skills"]], ["demo-skill"])
        demo = payload["skills"][0]
        self.assertEqual(demo["displayName"], "Demo Skill")
        self.assertEqual(demo["shortDescription"], "演示技能")
        self.assertEqual(demo["scope"], "user")
        self.assertEqual(demo["path"], "/home/test/.agents/skills/demo-skill/SKILL.md")
        async with self.session.get(f"{self.base}/api/skills", params={"cwd": str(self.project)},
                                    headers=headers) as response:
            cached = await response.json()
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["count"], 1)
        self.assertEqual(sum(1 for call in self.codex.call_log if call["method"] == "skills/list"), 1)
        async with self.session.get(f"{self.base}/api/skills",
                                    params={"cwd": str(self.project), "refresh": "1"}, headers=headers) as response:
            refreshed = await response.json()
        self.assertFalse(refreshed["cached"])
        self.assertEqual(sum(1 for call in self.codex.call_log if call["method"] == "skills/list"), 2)
        async with self.session.get(f"{self.base}/api/skills", params={"cwd": str(self.outside)},
                                    headers=headers) as response:
            self.assertEqual(response.status, 403)

        # Project file search: files and directories, capped/sanitized, outside cwd rejected.
        async with self.session.get(f"{self.base}/api/files/search",
                                    params={"cwd": str(self.project), "q": "harness"}, headers=headers) as response:
            self.assertEqual(response.status, 200)
            found = await response.json()
        self.assertEqual(found["query"], "harness")
        self.assertEqual([(item["name"], item["path"], item["type"]) for item in found["files"]],
                         [("harness.py", "src/harness.py", "file")])
        self.assertFalse(found["truncated"])
        async with self.session.get(f"{self.base}/api/files/search",
                                    params={"cwd": str(self.project), "q": "mod"}, headers=headers) as response:
            dirs = await response.json()
        self.assertEqual(dirs["files"][0]["name"], "models")
        self.assertEqual(dirs["files"][0]["type"], "dir")
        async with self.session.get(f"{self.base}/api/files/search",
                                    params={"cwd": str(self.project), "q": ""}, headers=headers) as response:
            empty = await response.json()
        self.assertEqual(empty["files"], [])
        async with self.session.get(f"{self.base}/api/files/search",
                                    params={"cwd": str(self.outside), "q": "a"}, headers=headers) as response:
            self.assertEqual(response.status, 403)

        # Models list: visible entries only, cached, default and efforts preserved.
        async with self.session.get(f"{self.base}/api/models", headers=headers) as response:
            self.assertEqual(response.status, 200)
            models = await response.json()
        self.assertFalse(models["cached"])
        self.assertEqual(models["default"], "gpt-demo")
        self.assertEqual([model["id"] for model in models["models"]], ["gpt-demo", "gpt-fast"])
        self.assertEqual([option["effort"] for option in models["models"][0]["reasoningEfforts"]],
                         ["low", "medium", "high"])
        self.assertTrue(models["models"][0]["isDefault"])
        async with self.session.get(f"{self.base}/api/models", headers=headers) as response:
            cached_models = await response.json()
        self.assertTrue(cached_models["cached"])
        self.assertEqual(sum(1 for call in self.codex.call_log if call["method"] == "model/list"), 1)

        # Skill input + model/effort overrides flow into the turn request.
        skill_file = self.home / "skills" / "demo-skill" / "SKILL.md"
        skill_file.parent.mkdir(parents=True)
        skill_file.write_text("# demo\n", encoding="utf-8")
        self.codex.call_log.clear()
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/messages", json={
            "text": "/demo-skill 帮我检查",
            "skills": [{"name": "demo-skill", "path": str(skill_file)}],
            "model": "gpt-demo", "effort": "high",
        }, headers=headers) as response:
            self.assertEqual(response.status, 201)
            await response.json()
        content = self.codex.threads["thr_web_1"]["turns"][-1]["items"][0]["content"]
        self.assertEqual([item["type"] for item in content], ["text", "skill"])
        self.assertEqual(content[1], {"type": "skill", "name": "demo-skill", "path": str(skill_file.resolve())})
        turn_start = next(call for call in self.codex.call_log if call["method"] == "turn/start")
        self.assertEqual(turn_start["params"]["model"], "gpt-demo")
        self.assertEqual(turn_start["params"]["effort"], "high")

        # New thread forwards the selected model to thread/start and turn/start.
        self.codex.call_log.clear()
        async with self.session.post(f"{self.base}/api/threads/new/messages", json={
            "text": "新对话模型", "cwd": str(self.project), "model": "gpt-fast", "effort": "low",
        }, headers=headers) as response:
            self.assertEqual(response.status, 201)
            await response.json()
        start_call = next(call for call in self.codex.call_log if call["method"] == "thread/start")
        self.assertEqual(start_call["params"]["model"], "gpt-fast")
        new_turn = next(call for call in self.codex.call_log if call["method"] == "turn/start")
        self.assertEqual(new_turn["params"]["model"], "gpt-fast")
        self.assertEqual(new_turn["params"]["effort"], "low")

        # Invalid model/effort/skill values are rejected.
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/messages",
                                     json={"text": "x", "model": "bad model!"}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "invalid_model")
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/messages",
                                     json={"text": "x", "effort": "HIGH!"}, headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "invalid_effort")
        outside_skill = self.outside / "SKILL.md"
        outside_skill.write_text("# bad\n", encoding="utf-8")
        async with self.session.post(f"{self.base}/api/threads/thr_web_1/messages",
                                     json={"text": "x", "skills": [{"name": "bad", "path": str(outside_skill)}]},
                                     headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "invalid_skill")

        # Review & compact actions on a fresh thread.
        self.codex.add_thread("thr_menu_idle", str(self.project), "菜单操作", turns=[self.codex.make_turn(text="一")])
        self.codex.add_thread("thr_menu_compact", str(self.project), "压缩测试", turns=[self.codex.make_turn(text="二")])
        async with self.session.post(f"{self.base}/api/threads/thr_menu_idle/review", headers=headers) as response:
            self.assertEqual(response.status, 201)
            reviewed = await response.json()
        self.assertEqual(reviewed["action"], "started")
        self.assertEqual(reviewed["thread_id"], "thr_menu_idle")
        self.assertTrue(reviewed["turn_id"])
        review_call = next(call for call in self.codex.call_log if call["method"] == "review/start")
        self.assertEqual(review_call["params"]["target"], {"type": "uncommittedChanges"})
        self.assertEqual(review_call["params"]["delivery"], "inline")
        async with self.session.post(f"{self.base}/api/threads/thr_menu_idle/review", headers=headers) as response:
            self.assertEqual(response.status, 409)
            self.assertEqual((await response.json())["error"]["code"], "turn_active")
        async with self.session.post(f"{self.base}/api/threads/thr_menu_idle/compact", headers=headers) as response:
            self.assertEqual(response.status, 409)
            self.assertEqual((await response.json())["error"]["code"], "turn_active")
        async with self.session.post(f"{self.base}/api/threads/thr_menu_compact/compact", headers=headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.json(), {"ok": True, "thread_id": "thr_menu_compact"})
        self.assertTrue(any(call["method"] == "thread/compact/start" for call in self.codex.call_log))

    async def test_account_rate_limits_endpoint(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        self.codex.call_log.clear()
        async with self.session.get(f"{self.base}/api/account", headers=headers) as response:
            self.assertEqual(response.status, 200)
            payload = await response.json()
        self.assertTrue(payload["available"])
        self.assertEqual(payload["source"], "live")
        self.assertFalse(payload["cached"])
        self.assertEqual(payload["plan_type"], "plus")
        self.assertEqual(payload["plan_label"], "Plus")
        self.assertEqual(payload["buckets"][0]["primary"]["used_percent"], 22)
        self.assertEqual(payload["buckets"][0]["secondary"]["window_minutes"], 10080)
        self.assertEqual(self.codex.rate_limits_reads, 1)
        async with self.session.get(f"{self.base}/api/account", headers=headers) as response:
            cached = await response.json()
        self.assertTrue(cached["cached"])
        self.assertEqual(self.codex.rate_limits_reads, 1)
        async with self.session.get(f"{self.base}/api/account", params={"refresh": "1"}, headers=headers) as response:
            refreshed = await response.json()
        self.assertFalse(refreshed["cached"])
        self.assertEqual(self.codex.rate_limits_reads, 2)
        async with self.session.get(f"{self.base}/api/account") as response:
            self.assertEqual(response.status, 401)

    async def test_notifications_api(self):
        token, _ = await self.pair()
        headers = self.bearer(token)
        async with self.session.get(f"{self.base}/api/notifications/status", headers=headers) as response:
            status = await response.json()
        self.assertTrue(status["webpush"]["enabled"])
        self.assertTrue(status["webpush"]["supported"])
        self.assertEqual(status["webpush"]["subscriptions"], 0)
        self.assertFalse(status["ntfy"]["enabled"])
        self.assertEqual(status["public_url"], "https://pdex.example.com")

        async with self.session.get(f"{self.base}/api/notifications/vapid", headers=headers) as response:
            self.assertEqual(response.status, 200)
            public_key = (await response.json())["public_key"]
        self.assertEqual(len(public_key), 87)  # 65-byte uncompressed P-256 point, base64url without padding

        async with self.session.put(
            f"{self.base}/api/notifications/settings",
            json={"ntfy": {"enabled": True, "url": "https://ntfy.example.com/", "topic": "pdex-topic",
                           "token": "tk_secret"}},
            headers=headers,
        ) as response:
            self.assertEqual(response.status, 200)
            status = await response.json()
        self.assertTrue(status["ntfy"]["enabled"])
        self.assertEqual(status["ntfy"]["url"], "https://ntfy.example.com/")
        self.assertEqual(status["ntfy"]["topic"], "pdex-topic")
        self.assertTrue(status["ntfy"]["has_token"])
        self.assertNotIn("tk_secret", json.dumps(status))

        # Omitting token keeps the stored one; webpush toggle works.
        async with self.session.put(
            f"{self.base}/api/notifications/settings",
            json={"ntfy": {"enabled": True, "url": "https://ntfy.sh", "topic": "topic-2"}, "webpush": {"enabled": False}},
            headers=headers,
        ) as response:
            status = await response.json()
        self.assertTrue(status["ntfy"]["has_token"])
        self.assertEqual(status["ntfy"]["topic"], "topic-2")
        self.assertFalse(status["webpush"]["enabled"])
        async with self.session.put(f"{self.base}/api/notifications/settings",
                                    data="{not json", headers={**headers, "Content-Type": "application/json"}) as response:
            self.assertEqual(response.status, 400)

        subscription = {
            "endpoint": "https://push.example.com/abc",
            "keys": {"p256dh": "A" * 87, "auth": "B" * 22},
        }
        async with self.session.post(f"{self.base}/api/notifications/subscribe",
                                     json={"subscription": subscription}, headers=headers) as response:
            self.assertEqual(await response.json(), {"ok": True, "subscriptions": 1})
        async with self.session.post(f"{self.base}/api/notifications/subscribe",
                                     json={"subscription": subscription}, headers=headers) as response:
            self.assertEqual(await response.json(), {"ok": True, "subscriptions": 1})
        async with self.session.post(f"{self.base}/api/notifications/subscribe",
                                     json={"subscription": {"endpoint": "http://insecure.example.com",
                                                            "keys": {"p256dh": "x", "auth": "y"}}},
                                     headers=headers) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"]["code"], "bad_subscription")
        async with self.session.post(f"{self.base}/api/notifications/subscribe",
                                     json={}, headers=headers) as response:
            self.assertEqual(response.status, 400)
        async with self.session.post(f"{self.base}/api/notifications/unsubscribe",
                                     json={"endpoint": subscription["endpoint"]}, headers=headers) as response:
            self.assertEqual(await response.json(), {"ok": True, "removed": 1})

        # Test notification with nothing configured is a graceful no-op.
        async with self.session.put(f"{self.base}/api/notifications/settings",
                                    json={"ntfy": {"enabled": False}}, headers=headers) as response:
            self.assertEqual(response.status, 200)
        async with self.session.post(f"{self.base}/api/notifications/test", headers=headers) as response:
            self.assertEqual(response.status, 200)
            tested = await response.json()
        self.assertTrue(tested["ok"])
        self.assertEqual(tested["results"], {"ntfy": "skipped", "webpush": "skipped"})

    async def test_websocket_stream(self):
        token, _ = await self.pair()
        # Unauthorized and cross-origin handshakes are rejected before upgrade.
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.session.ws_connect(f"{self.base}/api/ws", protocols=("podex.v1", "token.pd_bad.token"))
        self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.session.ws_connect(f"{self.base}/api/ws", protocols=("podex.v1", f"token.{token}"),
                                          origin="https://evil.example.com")
        self.assertEqual(ctx.exception.status, 403)

        ws = await self.session.ws_connect(f"{self.base}/api/ws", protocols=("podex.v1", f"token.{token}"))
        try:
            self.assertEqual(ws.protocol, "podex.v1")
            hello = await asyncio.wait_for(ws.receive_json(), 3)
            self.assertEqual(hello["type"], "hello")
            self.assertEqual(hello["app"], "podex")
            self.assertEqual(hello["protocol"], 1)
            self.assertTrue(hello["app_server_connected"])
            self.assertEqual(self.bus.subscriber_count(), 1)

            await ws.send_json({"type": "ping"})
            pong = await asyncio.wait_for(ws.receive_json(), 3)
            self.assertEqual(pong["type"], "pong")

            # Events published from app-server notifications stream to the client.
            await self.server.send_notification("item/agentMessage/delta", {
                "threadId": "thr_web_active", "turnId": self.running_turn_id, "itemId": "msg_live", "delta": "流式文本",
            })
            delta = await asyncio.wait_for(ws.receive_json(), 3)
            self.assertEqual(delta["type"], "item.delta")
            self.assertEqual(delta["delta"], "流式文本")
            self.assertEqual(delta["thread_id"], "thr_web_active")

            # Events caused by REST calls arrive on the same stream.
            async with self.session.post(f"{self.base}/api/threads/thr_web_1/rename",
                                         json={"name": "实时改名"}, headers=self.bearer(token)) as response:
                self.assertEqual(response.status, 200)
            renamed = await asyncio.wait_for(ws.receive_json(), 3)
            self.assertEqual(renamed["type"], "thread.name")
            self.assertEqual(renamed["name"], "实时改名")

            self.bus.publish({"type": "notify", "thread_id": "thr_web_1", "title": "测试通知"})
            notify = await asyncio.wait_for(ws.receive_json(), 3)
            self.assertEqual(notify["type"], "notify")
            self.assertEqual(notify["title"], "测试通知")

            await ws.close()
        finally:
            if not ws.closed:
                await ws.close()
        await self.wait_until(lambda: self.bus.subscriber_count() == 0, timeout=3)

        # Older PocketDex clients still negotiate the legacy subprotocol.
        ws_legacy = await self.session.ws_connect(f"{self.base}/api/ws", protocols=("pocketdex.v1", f"token.{token}"))
        try:
            self.assertEqual(ws_legacy.protocol, "pocketdex.v1")
            hello_legacy = await asyncio.wait_for(ws_legacy.receive_json(), 3)
            self.assertEqual(hello_legacy["type"], "hello")
            self.assertEqual(hello_legacy["app"], "podex")
        finally:
            await ws_legacy.close()

        # Query-string token fallback (for clients that cannot set subprotocols).
        ws2 = await self.session.ws_connect(f"{self.base}/api/ws?token={token}", protocols=("podex.v1",))
        try:
            hello = await asyncio.wait_for(ws2.receive_json(), 3)
            self.assertEqual(hello["type"], "hello")
        finally:
            await ws2.close()
        await self.wait_until(lambda: self.bus.subscriber_count() == 0, timeout=3)

        # Bearer header fallback.
        ws3 = await self.session.ws_connect(f"{self.base}/api/ws", protocols=("podex.v1",),
                                            headers={"Authorization": f"Bearer {token}"})
        try:
            self.assertEqual((await asyncio.wait_for(ws3.receive_json(), 3))["type"], "hello")
        finally:
            await ws3.close()
        await self.wait_until(lambda: self.bus.subscriber_count() == 0, timeout=3)

    async def test_websocket_rejects_revoked_device(self):
        token, data = await self.pair()
        await asyncio.to_thread(self.auth.revoke, data["device"]["id"])
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.session.ws_connect(f"{self.base}/api/ws", protocols=("podex.v1", f"token.{token}"))
        self.assertEqual(ctx.exception.status, 401)


if __name__ == "__main__":
    unittest.main()