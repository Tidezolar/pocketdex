"""Bridge behaviour against the stateful FakeCodex over a real AF_UNIX app-server."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest

from pocketdex.app_server import AppServerClient
from pocketdex.assets import AssetStore
from pocketdex.bridge import Bridge, BridgeError, validate_thread_id
from pocketdex.config import Config
from pocketdex.events import EventBus
from pocketdex.notifications import Notifier
from pocketdex.store import Store
from tests.fake_app_server import FakeAppServer, FakeRpcError
from tests.fake_codex import FakeCodex

requires_posix = unittest.skipIf(os.name == "nt", "AF_UNIX transport is unavailable on Windows")
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@requires_posix
class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.home_tmp = tempfile.TemporaryDirectory(dir=Path.home(), prefix="pocketdex-test-")
        self.addCleanup(self.home_tmp.cleanup)
        self.home = Path(self.home_tmp.name).resolve()
        self.project_a = self.home / "proj-a"
        self.project_b = self.home / "proj-b"
        self.project_a.mkdir()
        self.project_b.mkdir()
        (self.home / "plain-dir").mkdir()
        (self.home / "file.txt").write_text("x", encoding="utf-8")
        (self.home / ".hidden").mkdir()
        self.outside_tmp = tempfile.TemporaryDirectory(prefix="pocketdex-outside-")
        self.addCleanup(self.outside_tmp.cleanup)
        self.outside = Path(self.outside_tmp.name).resolve() / "outside"
        self.outside.mkdir()
        self.assertFalse(str(self.outside).startswith(str(Path.home().resolve())))

        self.codex = FakeCodex()
        base = self.codex.now()
        self.alpha1_turns = [self.codex.make_turn(text=f"回答{index}") for index in range(1, 6)]
        self.codex.add_thread("thr_alpha_1", str(self.project_a), "修复构建", updated=base - 400,
                              turns=list(self.alpha1_turns))
        self.codex.add_thread("thr_alpha_2", str(self.project_a), "重构测试", updated=base - 300,
                              status="notLoaded")
        self.codex.add_thread("thr_beta_1", str(self.project_b), "研究笔记", updated=base - 100,
                              turns=[self.codex.make_turn(text="笔记内容")])
        active_turn = self.codex.make_turn(status="inProgress")
        self.beta_active_turn_id = active_turn["id"]
        self.codex.add_thread("thr_beta_active", str(self.project_b), "运行中的任务", updated=base - 200,
                              status="active", turns=[active_turn])
        self.codex.add_thread("thr_outside", str(self.outside), "外部目录", updated=base - 50)
        self.codex.add_thread("thr_nocwd", "/nonexistent/pocketdex/path", "坏目录", updated=base - 60)

        self.socket_path = self.root / "app-server.sock"
        self.server = FakeAppServer(self.socket_path, handler=self.codex)
        await self.server.start()
        self.store = Store(self.state)
        self.assets = AssetStore(self.state, self.store)
        self.bus = EventBus()
        self.queue = self.bus.subscribe()
        self.config = Config(
            state_dir=str(self.state),
            socket_path=str(self.socket_path),
            monitor_enabled=False,
            public_url="https://pdex.example.com/",
            approval_timeout=5.0,
        )
        self.notifier = Notifier(self.store, self.config)
        self.client = AppServerClient(self.socket_path)
        self.bridge = Bridge(self.client, self.store, self.config, self.bus, self.assets, self.notifier)
        await self.bridge.start()
        await self.client.wait_connected(5)

    async def asyncTearDown(self):
        await self.bridge.stop()
        await self.server.stop()
        await self.notifier.close()

    # -- helpers ---------------------------------------------------------
    async def wait_event(self, kind: str, timeout: float = 3.0, where=None) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(f"timed out waiting for event {kind}")
            event = await asyncio.wait_for(self.queue.get(), remaining)
            if event.get("type") == kind and (where is None or where(event)):
                return event

    def drain(self) -> list[dict]:
        items = []
        while True:
            try:
                items.append(self.queue.get_nowait())
            except asyncio.QueueEmpty:
                return items

    async def wait_until(self, predicate, timeout: float = 3.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("condition not met in time")

    # -- projects / directories -----------------------------------------
    async def test_get_projects_aggregates_discovered_and_registered(self):
        result = await self.bridge.get_projects()
        by_path = {item["path"]: item for item in result["projects"]}
        self.assertEqual(set(by_path), {str(self.project_a), str(self.project_b)})
        alpha = by_path[str(self.project_a)]
        self.assertEqual(alpha["name"], "proj-a")
        self.assertEqual(alpha["thread_count"], 2)
        self.assertEqual(alpha["active_count"], 0)
        self.assertFalse(alpha["registered"])
        self.assertEqual(alpha["last_title"], "重构测试")
        self.assertEqual(alpha["last_thread_id"], "thr_alpha_2")
        beta = by_path[str(self.project_b)]
        self.assertEqual(beta["thread_count"], 2)
        self.assertEqual(beta["active_count"], 1)
        # Ordering: newest activity first.
        self.assertEqual(result["projects"][0]["path"], str(self.project_b))

        added = self.bridge.add_project(str(self.project_a))
        self.assertEqual(added, {"path": str(self.project_a), "name": "proj-a"})
        self.bridge.add_project(str(self.project_a))  # idempotent
        plain = self.bridge.add_project(str(self.home / "plain-dir"))
        self.assertEqual(plain["name"], "plain-dir")
        result = await self.bridge.get_projects()
        by_path = {item["path"]: item for item in result["projects"]}
        self.assertIn(str(self.home / "plain-dir"), by_path)
        self.assertTrue(by_path[str(self.project_a)]["registered"])
        self.assertEqual(by_path[str(self.home / "plain-dir")]["thread_count"], 0)
        self.assertEqual(self.store.snapshot()["projects"], [str(self.project_a), str(self.home / "plain-dir")])

        # Recent conversations are returned alongside projects, excluding invalid dirs.
        self.assertEqual([item["id"] for item in result["threads"]],
                         ["thr_beta_1", "thr_beta_active", "thr_alpha_2", "thr_alpha_1"])
        self.assertEqual(result["threads"][1]["status"], "active")

        # Removing a project hides it (and its threads) from the home payload…
        self.bridge.remove_project(str(self.project_a))
        self.bridge.remove_project(str(self.home / "plain-dir"))
        result = await self.bridge.get_projects()
        by_path = {item["path"]: item for item in result["projects"]}
        self.assertNotIn(str(self.home / "plain-dir"), by_path)
        self.assertNotIn(str(self.project_a), by_path)
        self.assertEqual([item["id"] for item in result["threads"]],
                         ["thr_beta_1", "thr_beta_active"])
        # …while the project's thread list stays reachable by direct path.
        alpha_threads = await self.bridge.get_threads(cwd=str(self.project_a))
        self.assertEqual({item["id"] for item in alpha_threads["threads"]},
                         {"thr_alpha_1", "thr_alpha_2"})
        # Adding it back restores visibility.
        self.bridge.add_project(str(self.project_a))
        result = await self.bridge.get_projects()
        by_path = {item["path"]: item for item in result["projects"]}
        self.assertTrue(by_path[str(self.project_a)]["registered"])

    async def test_safe_directory_validation(self):
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.add_project(str(self.outside))
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "outside_home")
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.add_project(str(self.home / "missing"))
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(BridgeError):
            self.bridge.add_project(str(self.home / "file.txt"))
        with self.assertRaises(BridgeError):
            self.bridge.add_project("   ")

    def test_validate_thread_id(self):
        self.assertEqual(validate_thread_id("thr_abc-123"), "thr_abc-123")
        for bad in ("bad id!", "", "short", None, "../etc/passwd", "x" * 200):
            with self.assertRaises(BridgeError):
                validate_thread_id(bad)

    async def test_get_threads_filter_sort_limit(self):
        result = await self.bridge.get_threads()
        ids = [item["id"] for item in result["threads"]]
        self.assertEqual(ids, ["thr_beta_1", "thr_beta_active", "thr_alpha_2", "thr_alpha_1"])
        self.assertEqual(result["total"], 4)
        active = next(item for item in result["threads"] if item["id"] == "thr_beta_active")
        self.assertTrue(active["active"])
        self.assertEqual(active["project"], "proj-b")

        filtered = await self.bridge.get_threads(cwd=str(self.project_a))
        self.assertEqual([item["id"] for item in filtered["threads"]], ["thr_alpha_2", "thr_alpha_1"])
        self.assertEqual(filtered["total"], 2)
        limited = await self.bridge.get_threads(limit=2)
        self.assertEqual(len(limited["threads"]), 2)
        self.assertEqual(limited["total"], 4)
        with self.assertRaises(BridgeError):
            await self.bridge.get_threads(cwd=str(self.outside))

    def test_browse_dirs(self):
        home = Path.home().resolve()
        home_view = self.bridge.browse_dirs(None)
        self.assertTrue(home_view["is_home"])
        self.assertEqual(home_view["path"], str(home))
        self.assertIsNone(home_view["parent"])
        names = [entry["name"] for entry in home_view["dirs"]]
        self.assertIn(self.home.name, names)
        # Inside our fixture home: real directories only (no files, no dotfiles).
        fixture_view = self.bridge.browse_dirs(str(self.home))
        self.assertFalse(fixture_view["is_home"])
        self.assertEqual(fixture_view["parent"], str(home))
        fixture_names = [entry["name"] for entry in fixture_view["dirs"]]
        self.assertEqual(fixture_names, ["plain-dir", "proj-a", "proj-b"])
        self.assertNotIn("file.txt", fixture_names)
        self.assertNotIn(".hidden", fixture_names)
        child_view = self.bridge.browse_dirs(str(self.project_a))
        self.assertEqual(child_view["parent"], str(self.home))
        self.assertEqual(child_view["dirs"], [])
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.browse_dirs(str(self.outside))
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(BridgeError):
            self.bridge.browse_dirs(str(self.home / "nope"))

    def test_list_and_read_server_files(self):
        docs = self.project_a / "docs"
        docs.mkdir()
        (docs / "pic.png").write_bytes(PNG_BYTES)
        (docs / "guide.md").write_text("# 指南\n\n[说明](notes.txt)\n\n![图](pic.png)\n", encoding="utf-8")
        (docs / "notes.txt").write_text("hello 服务器文件\n", encoding="utf-8")
        (docs / "blob.bin").write_bytes(b"\x00\x01\x02binary")
        (docs / "paper.pdf").write_bytes(b"%PDF-1.4\n%fake\n")
        (docs / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        (docs / "big.log").write_text("A" * 600_000, encoding="utf-8")
        (docs / ".secret").write_text("hidden", encoding="utf-8")

        root_view = self.bridge.list_files(str(self.project_a))
        self.assertEqual([entry["name"] for entry in root_view["entries"]], ["docs"])
        self.assertEqual(root_view["entries"][0]["type"], "dir")
        self.assertEqual(root_view["parent"], str(self.home))
        docs_view = self.bridge.list_files(str(docs))
        names = [entry["name"] for entry in docs_view["entries"]]
        self.assertEqual(names, ["big.log", "blob.bin", "clip.mp4", "guide.md", "notes.txt", "paper.pdf", "pic.png"])
        self.assertNotIn(".secret", names)
        pic = next(entry for entry in docs_view["entries"] if entry["name"] == "pic.png")
        self.assertEqual(pic["type"], "file")
        self.assertEqual(pic["ext"], "png")
        self.assertEqual(pic["size"], len(PNG_BYTES))

        md = self.bridge.read_file(str(docs / "guide.md"))
        self.assertEqual(md["kind"], "markdown")
        self.assertFalse(md["truncated"])
        self.assertIn("![图](/api/local-image?path=", md["content"])
        self.assertIn("[说明](notes.txt)", md["content"])

        text = self.bridge.read_file(str(docs / "notes.txt"))
        self.assertEqual(text["kind"], "text")
        self.assertEqual(text["language"], "txt")
        self.assertEqual(text["content"], "hello 服务器文件\n")

        image = self.bridge.read_file(str(docs / "pic.png"))
        self.assertEqual(image["kind"], "image")
        self.assertEqual(image["mime"], "image/png")
        self.assertTrue(image["url"].startswith("/api/local-image?path="))

        binary = self.bridge.read_file(str(docs / "blob.bin"))
        self.assertEqual(binary["kind"], "binary")
        self.assertNotIn("content", binary)
        self.assertTrue(binary["url"].startswith("/api/local-file?path="))

        pdf = self.bridge.read_file(str(docs / "paper.pdf"))
        self.assertEqual(pdf["kind"], "pdf")
        self.assertEqual(pdf["mime"], "application/pdf")
        self.assertTrue(pdf["url"].startswith("/api/local-file?path="))
        video = self.bridge.read_file(str(docs / "clip.mp4"))
        self.assertEqual(video["kind"], "video")
        self.assertEqual(video["mime"], "video/mp4")
        self.assertTrue(video["url"].startswith("/api/local-file?path="))

        big = self.bridge.read_file(str(docs / "big.log"))
        self.assertEqual(big["kind"], "text")
        self.assertTrue(big["truncated"])
        self.assertEqual(len(big["content"]), 512 * 1024)

        as_dir = self.bridge.read_file(str(docs))
        self.assertEqual(as_dir["kind"], "dir")

        with self.assertRaises(BridgeError) as ctx:
            self.bridge.list_files(str(docs / "notes.txt"))
        self.assertEqual(ctx.exception.code, "not_directory")
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.read_file(str(self.outside))
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.list_files(str(self.outside))
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.read_file(str(self.home / "missing.txt"))
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.read_file("relative.txt")
        self.assertEqual(ctx.exception.code, "invalid_path")

    def test_list_files_symlinks_and_limit(self):
        docs = self.project_a / "links"
        docs.mkdir()
        (docs / "ok.txt").write_text("ok", encoding="utf-8")
        (docs / "sub").mkdir()
        outside_file = self.outside / "secret.txt"
        outside_file.write_text("secret", encoding="utf-8")
        os.symlink(outside_file, docs / "escape.txt")
        os.symlink(docs / "sub", docs / "sub-link")
        os.symlink(docs / "ok.txt", docs / "alias.txt")
        os.symlink(docs / "missing.txt", docs / "broken.txt")
        view = self.bridge.list_files(str(docs))
        names = [entry["name"] for entry in view["entries"]]
        self.assertEqual(names, ["sub", "sub-link", "alias.txt", "ok.txt"])
        alias = next(entry for entry in view["entries"] if entry["name"] == "alias.txt")
        self.assertEqual(alias["path"], str((docs / "ok.txt").resolve()))
        self.assertEqual(alias["type"], "file")
        sub_link = next(entry for entry in view["entries"] if entry["name"] == "sub-link")
        self.assertEqual(sub_link["path"], str((docs / "sub").resolve()))
        self.assertEqual(sub_link["type"], "dir")

        many = self.project_a / "many"
        many.mkdir()
        for index in range(520):
            (many / f"f{index:03d}.txt").touch()
        capped = self.bridge.list_files(str(many))
        self.assertEqual(len(capped["entries"]), 500)
        self.assertTrue(capped["truncated"])
        self.assertEqual(capped["entries"][0]["name"], "f000.txt")
        self.assertEqual(capped["entries"][-1]["name"], "f499.txt")

    # -- thread / turns ---------------------------------------------------
    async def test_get_thread_and_turns_pagination(self):
        thread = await self.bridge.get_thread("thr_alpha_1")
        self.assertEqual(thread["thread"]["title"], "修复构建")
        self.assertIsNone(thread["active_turn_id"])
        self.assertFalse(thread["thread"]["active"])

        page1 = await self.bridge.get_turns("thr_alpha_1", limit=2)
        self.assertEqual([turn["id"] for turn in page1["turns"]], [self.alpha1_turns[3]["id"], self.alpha1_turns[4]["id"]])
        self.assertEqual(page1["next_cursor"], "2")
        self.assertIsNone(page1["active_turn_id"])
        self.assertEqual(page1["turns"][0]["items"][0]["type"], "assistant")
        self.assertEqual(page1["turns"][0]["items"][0]["text"], "回答4")

        page2 = await self.bridge.get_turns("thr_alpha_1", limit=2, cursor="2")
        self.assertEqual([turn["id"] for turn in page2["turns"]], [self.alpha1_turns[1]["id"], self.alpha1_turns[2]["id"]])
        page3 = await self.bridge.get_turns("thr_alpha_1", limit=2, cursor="4")
        self.assertEqual([turn["id"] for turn in page3["turns"]], [self.alpha1_turns[0]["id"]])
        self.assertIsNone(page3["next_cursor"])

        active = await self.bridge.get_turns("thr_beta_active", limit=4)
        self.assertEqual(active["active_turn_id"], self.beta_active_turn_id)
        self.assertEqual(active["turns"][-1]["status"], "inProgress")

        active_thread = await self.bridge.get_thread("thr_beta_active")
        self.assertEqual(active_thread["active_turn_id"], self.beta_active_turn_id)
        self.assertTrue(active_thread["thread"]["active"])

        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.get_thread("thr_missing_99")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.get_thread("thr_outside")
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.get_thread("thr_nocwd")
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.get_turns("no such id!")
        self.assertEqual(ctx.exception.status, 400)

    async def test_lite_turns_and_item_detail_lookup(self):
        command = {
            "type": "commandExecution", "id": "cmd_detail", "command": "echo hi",
            "cwd": str(self.project_a), "status": "completed", "exitCode": 0,
            "aggregatedOutput": "full command output",
        }
        reasoning = {"type": "reasoning", "id": "rs_detail", "summary": ["**Inspecting**"], "content": ["raw detail"]}
        turn = self.codex.make_turn(items=[reasoning, command], text="完成")
        self.codex.add_thread("thr_detail_1", str(self.project_a), "步骤详情", turns=[turn])

        lite = await self.bridge.get_turns("thr_detail_1", limit=1, lite=True)
        items = lite["turns"][0]["items"]
        lite_command = next(item for item in items if item["id"] == "cmd_detail")
        self.assertEqual(lite_command["output"], "")
        self.assertTrue(lite_command["output_deferred"])
        lite_reasoning = next(item for item in items if item["id"] == "rs_detail")
        self.assertEqual(lite_reasoning["summary"], ["**Inspecting**"])
        self.assertEqual(lite_reasoning["text"], "")

        full = await self.bridge.get_turns("thr_detail_1", limit=1)
        full_command = next(item for item in full["turns"][0]["items"] if item["id"] == "cmd_detail")
        self.assertEqual(full_command["output"], "full command output")

        detail = await self.bridge.get_item("thr_detail_1", turn["id"], "cmd_detail")
        self.assertEqual(detail["item"]["output"], "full command output")
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.get_item("thr_detail_1", turn["id"], "missing_item")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.get_item("thr_detail_1", "", "cmd_detail")
        self.assertEqual(ctx.exception.status, 400)

    # -- sending messages -------------------------------------------------
    async def test_send_message_new_thread_with_auto_name_and_image(self):
        asset = self.assets.save_bytes(PNG_BYTES)
        result = await self.bridge.send_message(
            "new", "  帮我修复构建  ", images=[asset["id"]], cwd=str(self.project_a)
        )
        self.assertEqual(result["action"], "started")
        self.assertTrue(result["thread_id"].startswith("thr_new_"))
        self.assertEqual(result["title"], "帮我修复构建")
        self.assertTrue(result["turn_id"])
        self.assertEqual(self.codex.threads[result["thread_id"]]["cwd"], str(self.project_a))

        start_call = next(call for call in self.codex.call_log if call["method"] == "thread/start")
        self.assertEqual(start_call["params"], {"cwd": str(self.project_a)})
        turn_call = next(call for call in self.codex.call_log if call["method"] == "turn/start")
        self.assertEqual(turn_call["params"]["threadId"], result["thread_id"])
        self.assertEqual(turn_call["params"]["input"][0], {"type": "text", "text": "  帮我修复构建  "})
        self.assertEqual(turn_call["params"]["input"][1]["type"], "localImage")
        self.assertTrue(Path(turn_call["params"]["input"][1]["path"]).is_file())

        updated = await self.wait_event("thread.updated", where=lambda e: e["thread"]["id"] == result["thread_id"])
        self.assertTrue(updated["thread"]["active"])
        await self.wait_event("thread.name", where=lambda e: e["thread_id"] == result["thread_id"])
        await self.wait_until(lambda: self.codex.threads[result["thread_id"]]["name"] == "帮我修复构建")

    async def test_send_message_validation(self):
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("new", "   ", cwd=str(self.project_a))
        self.assertEqual(ctx.exception.code, "empty_message")
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("new", "hello")
        self.assertEqual(ctx.exception.code, "missing_cwd")
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("new", "hello", cwd=str(self.outside))
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("thr_alpha_1", "hi", images=["0" * 24])
        self.assertEqual(ctx.exception.code, "invalid_image")
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("thr_alpha_1", "hi", images=["a"] * 9)
        self.assertEqual(ctx.exception.code, "too_many_images")
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("thr_alpha_1", "x" * 50001)
        self.assertEqual(ctx.exception.status, 413)

    async def test_send_message_steers_running_turn(self):
        result = await self.bridge.send_message("thr_beta_active", "顺便补上测试")
        self.assertEqual(result, {"action": "steered", "thread_id": "thr_beta_active",
                                  "turn_id": self.beta_active_turn_id})
        steer_call = next(call for call in self.codex.call_log if call["method"] == "turn/steer")
        self.assertEqual(steer_call["params"]["expectedTurnId"], self.beta_active_turn_id)
        self.assertEqual(steer_call["params"]["input"], [{"type": "text", "text": "顺便补上测试"}])
        turn = self.codex.find_turn("thr_beta_active", self.beta_active_turn_id)
        self.assertEqual(turn["items"][-1]["type"], "userMessage")
        self.assertEqual(turn["items"][-1]["content"], [{"type": "text", "text": "顺便补上测试"}])

    async def test_send_message_steer_rejected_maps_to_409(self):
        original = self.server.handler

        def reject_steer(conn, message):
            if message["method"] == "turn/steer":
                raise FakeRpcError(-32600, "turn is not active")
            return original(conn, message)

        self.server.handler = reject_steer
        try:
            with self.assertRaises(BridgeError) as ctx:
                await self.bridge.send_message("thr_beta_active", "再来一条")
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.code, "steer_failed")
        finally:
            self.server.handler = original

    async def test_send_message_active_without_known_turn_returns_409(self):
        self.codex.add_thread("thr_stale_active", str(self.project_b), "状态异常", status="active",
                              turns=[self.codex.make_turn(text="旧的完成轮次")])
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.send_message("thr_stale_active", "继续")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.code, "active_unknown")

    async def test_send_message_idle_thread_and_not_loaded_resume(self):
        before = len(self.codex.call_log)
        result = await self.bridge.send_message("thr_alpha_1", "继续修复")
        self.assertEqual(result["action"], "started")
        self.assertEqual(result["thread_id"], "thr_alpha_1")
        new_turn = self.codex.find_turn("thr_alpha_1", result["turn_id"])
        self.assertEqual(new_turn["status"], "inProgress")

        resumed = await self.bridge.send_message("thr_alpha_2", "开始重构")
        self.assertEqual(resumed["action"], "started")
        self.assertEqual(self.codex.threads["thr_alpha_2"]["status"]["type"], "active")
        methods = [call["method"] for call in self.codex.call_log[before:]]
        self.assertIn("thread/resume", methods)
        resume_call = next(call for call in self.codex.call_log[before:] if call["method"] == "thread/resume")
        self.assertEqual(resume_call["params"], {"threadId": "thr_alpha_2", "excludeTurns": True})
        last_turn_start = len(methods) - 1 - methods[::-1].index("turn/start")
        self.assertLess(methods.index("thread/resume"), last_turn_start)

    async def test_interrupt(self):
        result = await self.bridge.interrupt("thr_beta_active")
        self.assertEqual(result, {"interrupted": True, "turn_id": self.beta_active_turn_id})
        self.assertEqual(self.codex.find_turn("thr_beta_active", self.beta_active_turn_id)["status"], "interrupted")
        idle = await self.bridge.interrupt("thr_alpha_1")
        self.assertEqual(idle, {"interrupted": False})
        with self.assertRaises(BridgeError):
            await self.bridge.interrupt("bad id!")

    async def test_rename(self):
        self.drain()
        result = await self.bridge.rename("thr_alpha_1", "  新的   名字\n第二行 ")
        self.assertEqual(result, {"ok": True, "name": "新的 名字 第二行"})
        self.assertEqual(self.codex.threads["thr_alpha_1"]["name"], "新的 名字 第二行")
        event = await self.wait_event("thread.name")
        self.assertEqual(event["thread_id"], "thr_alpha_1")
        self.assertEqual(event["name"], "新的 名字 第二行")
        with self.assertRaises(BridgeError) as ctx:
            await self.bridge.rename("thr_alpha_1", "   ")
        self.assertEqual(ctx.exception.code, "empty_name")

    # -- live notifications ----------------------------------------------
    async def test_streaming_notifications_become_events(self):
        grant_flow = {"threadId": "thr_beta_active", "turnId": self.beta_active_turn_id, "itemId": "item_9"}
        await self.server.send_notification("item/agentMessage/delta",
                                           dict(grant_flow, delta="你好"))
        event = await self.wait_event("item.delta")
        self.assertEqual((event["kind"], event["delta"], event["item_id"]), ("text", "你好", "item_9"))

        await self.server.send_notification("item/reasoning/summaryTextDelta",
                                           dict(grant_flow, itemId="rs_1", delta="思考中"))
        event = await self.wait_event("item.delta")
        self.assertEqual(event["kind"], "reasoning")

        await self.server.send_notification("item/commandExecution/outputDelta",
                                           dict(grant_flow, itemId="cmd_1", delta="output"))
        event = await self.wait_event("item.delta")
        self.assertEqual(event["kind"], "command_output")

        await self.server.send_notification("item/started", {
            "threadId": "thr_alpha_1", "turnId": "turn_z",
            "item": {"type": "agentMessage", "id": "msg_z", "text": "开始", "phase": "commentary"},
        })
        event = await self.wait_event("item.started")
        self.assertEqual(event["item"]["type"], "assistant")
        self.assertEqual(event["item"]["text"], "开始")

        # Empty reasoning items are dropped entirely (no event).
        await self.server.send_notification("item/completed", {
            "threadId": "thr_alpha_1", "turnId": "turn_z",
            "item": {"type": "reasoning", "id": "rs_empty", "summary": [], "content": []},
        })
        await self.server.send_notification("item/completed", {
            "threadId": "thr_alpha_1", "turnId": "turn_z",
            "item": {"type": "agentMessage", "id": "msg_z", "text": "完成", "phase": "final_answer"},
        })
        event = await self.wait_event("item.completed")
        self.assertEqual(event["item"]["text"], "完成")
        self.assertEqual(self.drain(), [])

        await self.server.send_notification("turn/plan/updated", {
            "threadId": "thr_alpha_1", "turnId": "turn_z", "explanation": "计划",
            "plan": [{"step": "读代码", "status": "inProgress"}],
        })
        event = await self.wait_event("turn.plan")
        self.assertEqual(event["explanation"], "计划")
        self.assertEqual(event["plan"][0]["step"], "读代码")

        await self.server.send_notification("thread/status/changed", {
            "threadId": "thr_alpha_1", "status": {"type": "active", "activeFlags": ["waitingOnApproval"]},
        })
        event = await self.wait_event("thread.status")
        self.assertEqual((event["status"], event["active_flags"]), ("active", ["waitingOnApproval"]))

        await self.server.send_notification("thread/name/updated", {"threadId": "thr_alpha_1", "threadName": "改名"})
        event = await self.wait_event("thread.name")
        self.assertEqual(event["name"], "改名")

        await self.server.send_notification("error", {
            "threadId": "thr_alpha_1", "turnId": "turn_z", "willRetry": True,
            "error": {"message": "连接中断，重试中"},
        })
        event = await self.wait_event("turn.error")
        self.assertEqual((event["message"], event["will_retry"]), ("连接中断，重试中", True))

        await self.server.send_notification("thread/archived", {"threadId": "thr_alpha_1"})
        event = await self.wait_event("thread.removed")
        self.assertEqual(event["thread_id"], "thr_alpha_1")

        await self.server.send_notification("turn/started", {
            "threadId": "thr_alpha_1", "turn": {"id": "turn_live", "status": "inProgress", "items": []},
        })
        event = await self.wait_event("turn.started")
        self.assertEqual(event["turn"]["id"], "turn_live")
        self.assertEqual(self.bridge._active_turns.get("thr_alpha_1"), "turn_live")

        await self.server.send_notification("thread/started", {
            "thread": {"id": "thr_fresh_1", "cwd": str(self.project_a), "name": "新线程",
                       "status": {"type": "active"}, "updatedAt": 1},
        })
        event = await self.wait_event("thread.updated")
        self.assertEqual(event["thread"]["id"], "thr_fresh_1")

        await self.server.send_notification("turn/completed", {
            "threadId": "thr_alpha_1",
            "turn": {"id": "turn_live", "status": "interrupted", "items": []},
        })
        event = await self.wait_event("turn.completed")
        self.assertEqual(event["turn"]["status"], "interrupted")
        self.assertNotIn("thr_alpha_1", self.bridge._active_turns)
        notify = await self.wait_event("notify")
        self.assertEqual(notify["thread_id"], "thr_alpha_1")
        self.assertEqual(notify["turn_id"], "turn_live")
        self.assertTrue(notify["title"].startswith("⏸️ "))

        self.bridge.on_app_state(False, "socket closed")
        event = await self.wait_event("connection")
        self.assertFalse(event["app_server_connected"])
        self.assertEqual(event["error"], "socket closed")

    # -- approvals ---------------------------------------------------------
    async def test_command_approval_accept_for_session(self):
        self.drain()
        await self.server.send_request(501, "item/commandExecution/requestApproval", {
            "threadId": "thr_beta_active", "turnId": self.beta_active_turn_id, "itemId": "cmd_7",
            "command": "rm -rf build", "cwd": str(self.project_a), "reason": "需要清理构建目录",
        })
        event = await self.wait_event("approval.requested")
        approval = event["approval"]
        self.assertEqual(approval["kind"], "command")
        self.assertEqual(approval["command"], "rm -rf build")
        self.assertEqual(approval["thread_id"], "thr_beta_active")
        self.assertEqual(len(self.bridge.list_approvals("thr_beta_active")), 1)
        self.assertEqual(self.bridge.list_approvals("other"), [])

        resolved = self.bridge.resolve_approval(approval["id"], "acceptForSession")
        self.assertEqual(resolved, {"ok": True, "id": approval["id"], "decision": "acceptForSession"})
        response = await self.server.wait_for_response(501)
        self.assertEqual(response["result"], {"decision": "acceptForSession"})
        done = await self.wait_event("approval.resolved")
        self.assertEqual((done["id"], done["decision"]), (approval["id"], "acceptForSession"))
        self.assertEqual(self.bridge.list_approvals(), [])
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.resolve_approval(approval["id"], "accept")
        self.assertEqual(ctx.exception.status, 404)

    async def test_file_change_approval_downgrades_session_accept(self):
        await self.server.send_request(502, "item/fileChange/requestApproval", {
            "threadId": "thr_alpha_1", "turnId": "turn_x", "itemId": "fc_1", "reason": "写文件",
            "grantRoot": str(self.project_a),
        })
        event = await self.wait_event("approval.requested")
        approval = event["approval"]
        self.assertEqual(approval["kind"], "file_change")
        self.assertEqual(approval["grant_root"], str(self.project_a))
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.resolve_approval(approval["id"], "maybe")
        self.assertEqual(ctx.exception.status, 400)
        resolved = self.bridge.resolve_approval(approval["id"], "acceptForSession")
        self.assertEqual(resolved["decision"], "accept")
        response = await self.server.wait_for_response(502)
        self.assertEqual(response["result"], {"decision": "accept"})

    async def test_unknown_server_request_rejected(self):
        await self.server.send_request(503, "item/tool/requestUserInput", {"threadId": "thr_alpha_1"})
        response = await self.server.wait_for_response(503)
        self.assertEqual(response["error"]["code"], -32601)

    async def test_server_resolved_notification_cancels_pending_approval(self):
        await self.server.send_request(504, "item/commandExecution/requestApproval", {
            "threadId": "thr_alpha_1", "turnId": "turn_x", "itemId": "cmd_1", "command": "ls",
        })
        event = await self.wait_event("approval.requested")
        approval = event["approval"]
        await self.server.send_notification("serverRequest/resolved", {
            "threadId": "thr_alpha_1", "requestId": 504,
        })
        response = await self.server.wait_for_response(504)
        self.assertEqual(response["result"], {"decision": "cancel"})
        done = await self.wait_event("approval.resolved")
        self.assertEqual(done["decision"], "cancel")
        self.assertEqual(self.bridge.list_approvals(), [])
        with self.assertRaises(BridgeError):
            self.bridge.resolve_approval(approval["id"], "accept")

    async def test_approval_timeout_auto_cancels(self):
        self.config.approval_timeout = 0.2
        await self.server.send_request(505, "item/commandExecution/requestApproval", {
            "threadId": "thr_alpha_1", "turnId": "turn_x", "itemId": "cmd_1", "command": "sleep 100",
        })
        response = await self.server.wait_for_response(505, timeout=3)
        self.assertEqual(response["result"], {"decision": "cancel"})

    # -- completion notification monitor -----------------------------------
    async def test_baseline_and_poll_emit_notify_once(self):
        base = self.codex.now()
        old_turn = self.codex.make_turn(text="旧的 **最终** 回答")
        old_turn["startedAt"] = int((base - 600) * 1000)
        old_turn["completedAt"] = int((base - 590) * 1000)
        running = self.codex.make_turn(status="inProgress")
        self.codex.add_thread("thr_mon_1", str(self.project_a), "监控对话", updated=base - 300,
                              turns=[old_turn, running])
        self.codex.add_thread("thr_old_idle", str(self.project_b), "老对话", updated=base - 500, turns=[old_turn])

        await self.bridge._baseline_terminal_turns()
        # Old terminal turns are recorded as already notified, running ones stay active.
        self.assertTrue(self.store.is_notified(f"thr_old_idle:{old_turn['id']}"))
        self.assertEqual(self.bridge._active_turns.get("thr_mon_1"), running["id"])
        self.drain()

        # Poll without changes yields nothing for the baselined threads.
        await self.bridge._poll_once()
        quiet = [e["type"] for e in self.drain()]
        self.assertNotIn("notify", quiet)
        self.assertNotIn("turn.completed", quiet)

        # Turn finishes in the background (e.g. another client or after reconnect).
        complete_thread_before = self.codex.find_turn("thr_mon_1", running["id"])
        self.assertEqual(complete_thread_before["status"], "inProgress")
        self.codex.complete_turn(
            "thr_mon_1", running["id"], status="completed",
            text="### 完成\n\n- 修改了 **3** 个文件\n- 详见 [记录](https://example.com/log)",
        )
        self.codex.threads["thr_mon_1"]["updatedAt"] = base - 10
        self.codex.threads["thr_mon_1"]["recencyAt"] = base - 10
        await self.bridge._poll_once()
        events = self.drain()
        types = [e["type"] for e in events]
        self.assertIn("thread.updated", types)
        self.assertIn("turn.completed", types)
        self.assertIn("notify", types)
        notify = next(e for e in events if e["type"] == "notify")
        self.assertEqual(notify["thread_id"], "thr_mon_1")
        self.assertEqual(notify["turn_id"], running["id"])
        self.assertEqual(notify["status"], "completed")
        self.assertEqual(notify["title"], "proj-a › 监控对话")
        self.assertEqual(notify["project"], "proj-a")
        self.assertEqual(notify["thread_title"], "监控对话")
        self.assertEqual(notify["url"], f"https://pdex.example.com/#/chat?id=thr_mon_1")
        self.assertNotIn("**", notify["body"])
        self.assertNotIn("###", notify["body"])
        self.assertNotIn("https://example.com", notify["body"])
        self.assertIn("完成", notify["body"])
        self.assertIn("3", notify["body"])
        self.assertTrue(self.store.is_notified(f"thr_mon_1:{running['id']}"))
        completed = next(e for e in events if e["type"] == "turn.completed")
        self.assertEqual(completed["turn"]["status"], "completed")

        # Same poll again: nothing new (updatedAt unchanged / dedupe by key).
        await self.bridge._poll_once()
        self.assertNotIn("notify", [e["type"] for e in self.drain()])

        # Simulate a process restart: empty in-memory dedupe, fresh poll cache.
        self.bridge._notified_memory.clear()
        self.bridge._poll_cache.clear()
        await self.bridge._poll_once()
        self.assertNotIn("notify", [e["type"] for e in self.drain()])

    async def test_failed_and_interrupted_titles(self):
        base = self.codex.now()
        failed_turn = self.codex.make_turn(status="inProgress")
        interrupted_turn = self.codex.make_turn(status="inProgress")
        self.codex.add_thread("thr_fail_1", str(self.project_a), "会失败的对话", updated=base - 100,
                              turns=[failed_turn])
        self.codex.add_thread("thr_stop_1", str(self.project_b), "会被中断的对话", updated=base - 100,
                              turns=[interrupted_turn])
        await self.bridge._baseline_terminal_turns()
        self.drain()

        self.codex.complete_turn("thr_fail_1", failed_turn["id"], status="failed",
                                 error={"message": "rate limited by upstream"})
        self.codex.threads["thr_fail_1"]["updatedAt"] = base - 5
        self.codex.complete_turn("thr_stop_1", interrupted_turn["id"], status="interrupted")
        self.codex.threads["thr_stop_1"]["updatedAt"] = base - 4
        # Don't notify the pre-existing threads whose updatedAt changed for an unrelated reason.
        await self.bridge._poll_once()
        events = self.drain()
        notify_events = {e["thread_id"]: e for e in events if e["type"] == "notify"}
        self.assertIn("thr_fail_1", notify_events)
        failed = notify_events["thr_fail_1"]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["title"], "⚠️ proj-a › 会失败的对话")
        self.assertIn("rate limited by upstream", failed["body"])
        self.assertIn("thr_stop_1", notify_events)
        stopped = notify_events["thr_stop_1"]
        self.assertEqual(stopped["status"], "interrupted")
        self.assertEqual(stopped["title"], "⏸️ proj-b › 会被中断的对话")
        self.assertEqual(stopped["body"], "任务已中断")

    async def test_monitor_loop_background_delivery(self):
        # A second bridge with the monitor loop enabled and a short interval.
        config = Config(
            state_dir=str(self.state),
            socket_path=str(self.socket_path),
            monitor_enabled=True,
            poll_interval=0.05,
            public_url="https://pdex.example.com",
        )
        client = AppServerClient(self.socket_path)
        bridge = Bridge(client, self.store, config, EventBus(), self.assets, self.notifier)
        await bridge.start()
        try:
            await client.wait_connected(5)
            await self.wait_until(lambda: bridge._monitor_baseline_done)
            base = self.codex.now()
            running = self.codex.make_turn(status="inProgress")
            self.codex.add_thread("thr_live_1", str(self.project_a), "后台任务", updated=base - 3, turns=[running])
            await self.wait_until(lambda: bridge._poll_cache.get("thr_live_1") == base - 3)
            await self.wait_until(lambda: bridge._active_turns.get("thr_live_1") == running["id"])
            self.codex.complete_turn("thr_live_1", running["id"], status="completed", text="后台完成的内容")
            self.codex.threads["thr_live_1"]["updatedAt"] = base - 1
            await self.wait_until(lambda: self.store.is_notified(f"thr_live_1:{running['id']}"), timeout=4)
        finally:
            await bridge.stop()
        self.assertIsNone(bridge._monitor_task)

    async def test_account_rate_limits_live_and_cache(self):
        result = await self.bridge.get_account_status()
        self.assertTrue(result["available"])
        self.assertEqual(result["source"], "live")
        self.assertFalse(result["stale"])
        self.assertEqual(result["plan_type"], "plus")
        self.assertEqual(result["plan_label"], "Plus")
        self.assertEqual(result["account_type"], "chatgpt")
        self.assertTrue(result["ordinary_usage_allowed"])
        self.assertEqual(result["reset_credits"], {"available_count": 1})
        self.assertEqual(len(result["buckets"]), 1)
        bucket = result["buckets"][0]
        self.assertEqual(bucket["limit_id"], "codex")
        self.assertEqual(bucket["primary"]["used_percent"], 22)
        self.assertEqual(bucket["primary"]["window_minutes"], 300)
        self.assertEqual(bucket["secondary"]["used_percent"], 8)
        self.assertEqual(bucket["secondary"]["window_minutes"], 10080)
        self.assertEqual(bucket["credits"], {"has_credits": False, "unlimited": False, "balance": None})
        self.assertEqual(self.codex.rate_limits_reads, 1)

        cached = await self.bridge.get_account_status()
        self.assertTrue(cached["cached"])
        self.assertEqual(self.codex.rate_limits_reads, 1)

        refreshed = await self.bridge.get_account_status(refresh=True)
        self.assertFalse(refreshed["cached"])
        self.assertEqual(self.codex.rate_limits_reads, 2)

        self.bridge.on_app_notification("account/rateLimits/updated", {"rateLimits": {}})
        event = await self.wait_event("account.updated")
        self.assertEqual(event["type"], "account.updated")
        await self.bridge.get_account_status()
        self.assertEqual(self.codex.rate_limits_reads, 3)

    async def test_account_rate_limits_session_fallback(self):
        self.codex.rate_limits_error = "failed to fetch codex rate limits: network down"
        sessions = self.root / "sessions"
        day = sessions / "2026" / "12" / "30"
        day.mkdir(parents=True)
        snapshot = {
            "limit_id": "codex",
            "limit_name": None,
            "primary": {"used_percent": 7.0, "window_minutes": 300, "resets_at": 1798616476},
            "secondary": {"used_percent": 1.0, "window_minutes": 10080, "resets_at": 1799203276},
            "credits": {"has_credits": False, "unlimited": False, "balance": "0"},
            "plan_type": "plus",
        }
        line = {
            "timestamp": "2026-12-30T02:45:35.963Z",
            "type": "event_msg",
            "payload": {"type": "token_count", "rate_limits": snapshot},
        }
        (day / "rollout-older.jsonl").write_text(
            json.dumps(line) + "\n" + json.dumps({"timestamp": "2026-12-30T02:46:00Z", "payload": {}}) + "\n",
            encoding="utf-8",
        )
        # A newer session file without quota data must be skipped.
        (day / "rollout-newer.jsonl").write_text(
            json.dumps({"timestamp": "2026-12-30T03:00:00Z", "payload": {"type": "token_count"}}) + "\n",
            encoding="utf-8",
        )
        older = day / "rollout-older.jsonl"
        newer = day / "rollout-newer.jsonl"
        os.utime(older, (1000, 1000))
        os.utime(newer, (2000, 2000))
        self.bridge._sessions_dir = sessions
        result = await self.bridge.get_account_status()
        self.assertTrue(result["available"])
        self.assertEqual(result["source"], "session")
        self.assertTrue(result["stale"])
        self.assertIn("实时额度", result["warning"])
        self.assertIn("最近一次记录", result["warning"])
        self.assertEqual(result["plan_type"], "plus")
        self.assertAlmostEqual(result["updated_at"], 1798598735.963, places=3)
        bucket = result["buckets"][0]
        self.assertEqual(bucket["primary"]["used_percent"], 7)
        self.assertEqual(bucket["secondary"]["used_percent"], 1)
        self.assertEqual(self.codex.rate_limits_reads, 1)
        again = await self.bridge.get_account_status()
        self.assertTrue(again["cached"])
        self.assertEqual(self.codex.rate_limits_reads, 1)

    async def test_account_rate_limits_unavailable(self):
        self.codex.rate_limits_error = "failed to fetch codex rate limits: network down"
        self.bridge._sessions_dir = self.root / "no-sessions"
        result = await self.bridge.get_account_status()
        self.assertFalse(result["available"])
        self.assertEqual(result["buckets"], [])
        self.assertEqual(result["error_code"], "rate_limits_unavailable")
        self.assertIn("无法获取实时额度", result["error"])
        self.assertEqual(result["plan_type"], "plus")
        self.assertEqual(result["plan_label"], "Plus")
        self.assertEqual(result["source"], None)
        self.assertFalse(result["cached"])

    async def test_status(self):
        status = self.bridge.status()
        self.assertTrue(status["app_server"]["connected"])
        self.assertEqual(status["subscribers"], 1)
        self.assertIn("version", status)


if __name__ == "__main__":
    unittest.main()