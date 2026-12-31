"""normalize.py + assets.py: item mapping, uploads, signed local image URLs."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from podex.assets import AssetError, AssetStore, sniff_image
from podex.normalize import (
    normalize_item,
    normalize_turn,
    thread_summary,
    turn_error_text,
    turn_final_text,
)
from podex.store import Store

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF_BYTES = b"GIF89a" + b"\x00" * 16
WEBP_BYTES = b"RIFF\x10\x00\x00\x00WEBP" + b"\x00" * 16


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "state")
        self.assets = AssetStore(Path(self.tmp.name) / "state", self.store, max_bytes=1024)
        self.home_tmp = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(self.home_tmp.cleanup)
        self.home = Path(self.home_tmp.name)
        self.local_png = self.home / "shot.png"
        self.local_png.write_bytes(PNG_BYTES)

    def test_sniff_image_magic(self):
        self.assertEqual(sniff_image(PNG_BYTES)[0], "image/png")
        self.assertEqual(sniff_image(JPEG_BYTES)[0], "image/jpeg")
        self.assertEqual(sniff_image(GIF_BYTES)[0], "image/gif")
        self.assertEqual(sniff_image(WEBP_BYTES)[0], "image/webp")
        self.assertIsNone(sniff_image(b"<svg></svg>"))
        self.assertIsNone(sniff_image(b""))

    def test_save_and_verify_asset(self):
        saved = self.assets.save_bytes(PNG_BYTES)
        self.assertRegex(saved["id"], r"^[a-f0-9]{24}$")
        self.assertEqual(saved["mime"], "image/png")
        self.assertEqual(saved["size"], len(PNG_BYTES))
        self.assertTrue(saved["url"].startswith(f"/api/assets/{saved['id']}?sig="))
        signature = parse_qs(urlsplit(saved["url"]).query)["sig"][0]
        path = self.assets.verify_asset(saved["id"], signature)
        self.assertIsNotNone(path)
        self.assertEqual(path.read_bytes(), PNG_BYTES)
        self.assertIsNone(self.assets.verify_asset(saved["id"], signature + "0"))
        self.assertIsNone(self.assets.verify_asset("0" * 24, signature))
        self.assertEqual(self.assets.mime_for(path), "image/png")

    def test_save_generic_file(self):
        saved = self.assets.save_bytes(b"hello file\n", "../../论文 报告.pdf")
        self.assertEqual(saved["kind"], "file")
        self.assertEqual(saved["mime"], "application/pdf")
        self.assertEqual(saved["name"], "论文 报告.pdf")
        self.assertRegex(saved["id"], r"^[a-f0-9]{24}$")
        signature = parse_qs(urlsplit(saved["url"]).query)["sig"][0]
        path = self.assets.verify_asset(saved["id"], signature)
        self.assertIsNotNone(path)
        self.assertEqual(path.suffix, ".pdf")
        self.assertFalse(self.assets.is_image_path(path))
        self.assertEqual(path.read_bytes(), b"hello file\n")
        # A non-image payload with an image filename must not be served as an image.
        disguised = self.assets.save_bytes(b"plain text", "fake.png")
        self.assertEqual(disguised["kind"], "file")
        disguised_path = self.assets.verify_asset(
            disguised["id"], parse_qs(urlsplit(disguised["url"]).query)["sig"][0]
        )
        self.assertEqual(disguised_path.suffix, ".bin")
        self.assertFalse(self.assets.is_image_path(disguised_path))

    def test_save_keeps_dotfile_name(self):
        saved = self.assets.save_bytes(b"node_modules/\n", ".gitignore")
        self.assertEqual(saved["name"], ".gitignore")
        self.assertEqual(saved["kind"], "file")
        verified = self.assets.verify_asset(saved["id"], saved["url"].split("sig=")[1])
        self.assertIsNotNone(verified)
        self.assertTrue(str(verified).startswith(str(self.assets.dir)))

    def test_rejects_bad_uploads(self):
        with self.assertRaises(AssetError):
            self.assets.save_bytes(b"")
        with self.assertRaises(AssetError) as ctx:
            self.assets.save_bytes(PNG_BYTES + b"\x00" * 2048)
        self.assertEqual(ctx.exception.status, 413)

    def test_local_image_url_and_verification(self):
        url = self.assets.local_image_url(str(self.local_png))
        self.assertIsNotNone(url)
        self.assertTrue(url.startswith("/api/local-image?path="))
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["path"][0], str(self.local_png.resolve()))
        resolved = self.assets.verify_local_request(query["path"][0], query["sig"][0])
        self.assertEqual(resolved, self.local_png.resolve())
        # Only the canonical resolved path spelling is accepted (no path aliasing).
        self.assertIsNone(
            self.assets.verify_local_request(f"{self.local_png.parent}/./{self.local_png.name}", query["sig"][0])
        )
        # Signature is bound to the exact resolved path and purpose.
        self.assertIsNone(self.assets.verify_local_request(query["path"][0], query["sig"][0][:-1]))
        other_image = self.home / "other.png"
        other_image.write_bytes(PNG_BYTES)
        self.assertIsNone(self.assets.verify_local_request(str(other_image.resolve()), query["sig"][0]))
        self.assertIsNone(self.assets.verify_local_request(str(other_image), query["sig"][0]))
        # Non-image, directory, missing and ~ paths are rejected.
        other = self.home / "notes.txt"
        other.write_text("hi", encoding="utf-8")
        self.assertIsNone(self.assets.local_image_url(str(other)))
        self.assertIsNone(self.assets.local_image_url(str(self.home)))
        self.assertIsNone(self.assets.local_image_url(str(self.home / "missing.png")))
        self.assertIsNone(self.assets.local_image_url("shot.png"))
        self.assertIsNone(self.assets.local_image_url("https://example.com/a.png"))

    def test_local_file_url_and_verification(self):
        note = self.home / "paper.pdf"
        note.write_bytes(b"%PDF-1.4\n")
        url = self.assets.local_file_url(str(note))
        self.assertIsNotNone(url)
        self.assertTrue(url.startswith("/api/local-file?path="))
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(self.assets.verify_local_file_request(query["path"][0], query["sig"][0]), note.resolve())
        self.assertIsNone(self.assets.verify_local_file_request(query["path"][0], query["sig"][0][:-1]))
        self.assertIsNone(self.assets.verify_local_file_request(str(self.local_png.resolve()), query["sig"][0]))
        # Image signatures cannot be reused as raw-file signatures and vice versa.
        image_url = self.assets.local_image_url(str(self.local_png))
        image_query = parse_qs(urlsplit(image_url).query)
        self.assertIsNone(self.assets.verify_local_file_request(str(self.local_png.resolve()), image_query["sig"][0]))
        self.assertIsNone(self.assets.verify_local_request(str(note.resolve()), query["sig"][0]))
        self.assertIsNone(self.assets.local_file_url(str(self.home)))
        self.assertIsNone(self.assets.local_file_url("paper.pdf"))
        self.assertIsNone(self.assets.local_file_url(str(self.home / "missing.pdf")))

    @unittest.skipIf(os.name == "nt", "Windows temp dir lives under HOME; needs POSIX /tmp")
    def test_local_image_outside_home_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            image = Path(outside) / "outside.png"
            image.write_bytes(PNG_BYTES)
            self.assertIsNone(self.assets.local_image_url(str(image)))
            self.assertIsNone(self.assets.verify_local_request(str(image.resolve()), "0" * 24))

    @unittest.skipIf(os.name == "nt", "file:// URL parsing is POSIX-oriented here")
    def test_local_image_accepts_file_url(self):
        url = self.assets.local_image_url(f"file://{self.local_png}")
        self.assertIsNotNone(url)
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(self.assets.verify_local_request(query["path"][0], query["sig"][0]), self.local_png.resolve())

    def test_rewrite_markdown_images(self):
        text = (
            "看图 ![截图]({path}) 和 ![远程](https://example.com/a.png) 以及 ![数据](data:image/png;base64,AAAA)\n"
            "```markdown\n![代码里]({path})\n```\n"
            "![已有](/api/assets/abcdefabcdefabcdefabcdef?sig=abc)\n"
            "![尖括号](<{path}>)"
        ).format(path=self.local_png)
        rewritten = self.assets.rewrite_markdown_images(text)
        lines = rewritten.split("\n")
        self.assertIn("/api/local-image?path=", lines[0])
        self.assertIn("![截图](", lines[0])
        self.assertIn("https://example.com/a.png", lines[0])
        self.assertIn("data:image/png;base64,AAAA", lines[0])
        # code fence is untouched
        self.assertEqual(lines[1], "```markdown")
        self.assertEqual(lines[2], f"![代码里]({self.local_png})")
        self.assertEqual(lines[3], "```")
        self.assertEqual(lines[4], "![已有](/api/assets/abcdefabcdefabcdefabcdef?sig=abc)")
        self.assertIn("![尖括号](/api/local-image?path=", lines[5])
        # Text without markdown images is returned unchanged.
        self.assertEqual(self.assets.rewrite_markdown_images("plain"), "plain")

    def test_rewrite_markdown_images_relative_to_base_dir(self):
        docs = self.home / "docs"
        docs.mkdir()
        (docs / "pic.png").write_bytes(PNG_BYTES)
        text = (
            "![相对](pic.png) ![上级](../shot.png) ![远程](https://example.com/a.png)\n"
            '<p align="center"><img src="pic.png" width="10">'
            '<img src="https://example.com/b.png"></p>'
        )
        rewritten = self.assets.rewrite_markdown_images(text, base_dir=docs)
        self.assertEqual(rewritten.count("/api/local-image?path="), 3)
        self.assertIn("https://example.com/a.png", rewritten)
        self.assertIn("https://example.com/b.png", rewritten)
        self.assertIn("![相对](", rewritten)
        self.assertIn("<img src=\"/api/local-image?path=", rewritten)


class BridgeWorktreeTests(unittest.TestCase):
    def test_git_exclude_supports_worktree_git_file(self):
        from podex.bridge import Bridge
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_git = root / "main.git"
            (repo_git / "info").mkdir(parents=True)
            worktree_git = repo_git / "worktrees" / "wt"
            worktree_git.mkdir(parents=True)
            (worktree_git / "commondir").write_text("../..\n", encoding="utf-8")
            worktree = root / "worktree"
            worktree.mkdir()
            (worktree / ".git").write_text(f"gitdir: {worktree_git}\n", encoding="utf-8")
            (repo_git / "info" / "exclude").write_text("*.log", encoding="utf-8")
            Bridge._ensure_git_exclude(worktree)
            Bridge._ensure_git_exclude(worktree)
            lines = (repo_git / "info" / "exclude").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines.count(".podex/"), 1)
        self.assertIn("*.log", lines)

    def test_git_exclude_ignores_missing_git_dir(self):
        from podex.bridge import Bridge
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").write_text("gitdir: /nonexistent/path\n", encoding="utf-8")
            Bridge._ensure_git_exclude(root)
            self.assertFalse(Path("/nonexistent/path/info/exclude").exists())


class NormalizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "state")
        self.assets = AssetStore(Path(self.tmp.name) / "state", self.store)
        self.home_tmp = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(self.home_tmp.cleanup)
        self.local_png = Path(self.home_tmp.name) / "gen.png"
        self.local_png.write_bytes(PNG_BYTES)

    def test_thread_summary(self):
        row = {
            "id": "thr_abc", "name": "  修复构建  ", "preview": "line1\nline2", "cwd": "/home/u/proj",
            "status": {"type": "active", "activeFlags": ["waitingOnApproval"]},
            "createdAt": 10, "updatedAt": 20, "recencyAt": 30, "model": "gpt", "source": "vscode", "ephemeral": False,
        }
        summary = thread_summary(row)
        self.assertEqual(summary["title"], "修复构建")
        self.assertEqual(summary["preview"], "line1 line2")
        self.assertEqual(summary["project"], "proj")
        self.assertTrue(summary["active"])
        self.assertEqual(summary["active_flags"], ["waitingOnApproval"])
        self.assertEqual(summary["recency_at"], 30)
        empty = thread_summary({"id": "x", "cwd": "", "status": {"type": "idle"}, "updatedAt": 5})
        self.assertEqual(empty["title"], "新对话")
        self.assertEqual(empty["recency_at"], 5)
        self.assertFalse(empty["active"])

    def test_user_message_with_local_image(self):
        item = {
            "type": "userMessage", "id": "u1",
            "content": [
                {"type": "text", "text": "看看这个"},
                {"type": "localImage", "path": str(self.local_png)},
                {"type": "image", "url": "https://example.com/a.png"},
            ],
        }
        result = normalize_item(item, self.assets)
        self.assertEqual(result["type"], "user")
        self.assertEqual(result["text"], "看看这个")
        self.assertEqual(len(result["images"]), 2)
        self.assertIn("/api/local-image?path=", result["images"][0])
        self.assertEqual(result["images"][1], "https://example.com/a.png")

    def test_agent_message_rewrites_markdown_images(self):
        text = f"结果：![图]({self.local_png})"
        result = normalize_item({"type": "agentMessage", "id": "a1", "text": text, "phase": "final_answer"}, self.assets)
        self.assertEqual(result["type"], "assistant")
        self.assertEqual(result["phase"], "final_answer")
        self.assertIn("/api/local-image?path=", result["text"])

    def test_reasoning_empty_is_skipped(self):
        self.assertIsNone(normalize_item({"type": "reasoning", "id": "r0", "summary": [], "content": []}, self.assets))
        self.assertIsNone(normalize_item({"type": "reasoning", "id": "r0", "summary": ["  "], "content": [""]}, self.assets))
        result = normalize_item({"type": "reasoning", "id": "r1", "summary": ["思考"], "content": ["细节"]}, self.assets)
        self.assertEqual(result["type"], "reasoning")
        self.assertEqual(result["summary"], ["思考"])
        self.assertEqual(result["text"], "细节")

    def test_command_execution(self):
        item = {
            "type": "commandExecution", "id": "c1", "command": "ls -la", "cwd": "/tmp",
            "status": "completed", "exitCode": 0, "durationMs": 12, "aggregatedOutput": "a\nb",
            "startedAtMs": 1700000000000,
        }
        result = normalize_item(item, self.assets)
        self.assertEqual(result["type"], "command")
        self.assertEqual(result["output"], "a\nb")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["duration_ms"], 12)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["at_ms"], 1700000000000)
        long_item = dict(item, aggregatedOutput="x" * 13000)
        truncated = normalize_item(long_item, self.assets)
        self.assertTrue(truncated["truncated"])
        self.assertIn("已截断", truncated["output"])
        self.assertLess(len(truncated["output"]), 12200)

    def test_lite_mode_defers_command_output_and_reasoning_detail(self):
        command = {
            "type": "commandExecution", "id": "c1", "command": "ls", "status": "completed",
            "aggregatedOutput": "x" * 2000,
        }
        lite_command = normalize_item(command, self.assets, lite=True)
        self.assertEqual(lite_command["output"], "")
        self.assertTrue(lite_command["output_deferred"])
        self.assertFalse(lite_command["truncated"])
        full_command = normalize_item(command, self.assets)
        self.assertEqual(len(full_command["output"]), 2000)
        self.assertNotIn("output_deferred", full_command)
        running = dict(command, status="inProgress")
        still_full = normalize_item(running, self.assets, lite=True)
        self.assertEqual(len(still_full["output"]), 2000)
        reasoning = {"type": "reasoning", "id": "r1", "summary": ["思考"], "content": ["细节"]}
        self.assertEqual(normalize_item(reasoning, self.assets, lite=True)["text"], "")
        self.assertEqual(normalize_item(reasoning, self.assets)["text"], "细节")

    def test_file_change_accepts_dict_kind(self):
        item = {
            "type": "fileChange", "id": "f1", "status": "completed",
            "changes": [
                {"path": "/a.py", "kind": {"type": "add"}, "diff": "+x"},
                {"path": "/b.py", "kind": "delete", "diff": ""},
            ],
        }
        result = normalize_item(item, self.assets)
        self.assertEqual(result["type"], "file_change")
        self.assertEqual([c["kind"] for c in result["changes"]], ["add", "delete"])
        self.assertEqual(result["changes"][0]["diff"], "+x")

    def test_tools_web_search_and_images(self):
        tool = normalize_item({"type": "mcpToolCall", "id": "t1", "server": "gh", "tool": "search",
                               "arguments": {"q": "x"}, "status": "failed",
                               "error": {"message": "boom"}}, self.assets)
        self.assertEqual(tool["type"], "tool")
        self.assertEqual(tool["name"], "gh.search")
        self.assertIn('"q": "x"', tool["detail"])
        self.assertEqual(tool["error"], "boom")
        self.assertEqual(normalize_item({"type": "dynamicToolCall", "id": "t2", "tool": "calc", "status": "completed"}, self.assets)["name"], "calc")
        collab = normalize_item({"type": "collabAgentToolCall", "id": "t3", "tool": "spawn", "prompt": "do x", "status": "completed"}, self.assets)
        self.assertEqual(collab["name"], "agent.spawn")
        search = normalize_item({"type": "webSearch", "id": "w1", "query": "podex",
                                 "action": {"type": "openPage", "url": "https://example.com"}}, self.assets)
        self.assertEqual(search["type"], "web_search")
        self.assertEqual(search["url"], "https://example.com")
        generated = normalize_item({"type": "imageGeneration", "id": "g1", "savedPath": str(self.local_png),
                                    "status": "completed", "revisedPrompt": "cat"}, self.assets)
        self.assertEqual(generated["type"], "image")
        self.assertIn("/api/local-image?path=", generated["url"])
        viewed = normalize_item({"type": "imageView", "id": "v1", "path": str(self.local_png)}, self.assets)
        self.assertEqual(viewed["type"], "image")
        plan = normalize_item({"type": "plan", "id": "p1", "text": "1. do"}, self.assets)
        self.assertEqual(plan["text"], "1. do")
        self.assertEqual(normalize_item({"type": "contextCompaction", "id": "n1"}, self.assets)["type"], "note")
        self.assertEqual(normalize_item({"type": "subAgentActivity", "id": "n2", "kind": "started"}, self.assets)["text"], "子代理活动：started")
        self.assertIsNone(normalize_item({"type": "hookPrompt", "id": "h1"}, self.assets))
        self.assertIsNone(normalize_item({"type": "brandNewItemType", "id": "x"}, self.assets))

    def test_normalize_turn_and_text_helpers(self):
        turn = {
            "id": "turn1", "status": "completed", "startedAt": 100, "completedAt": 200, "durationMs": 100,
            "items": [
                {"type": "userMessage", "id": "u1", "content": [{"type": "text", "text": "hi"}]},
                {"type": "agentMessage", "id": "a1", "text": "working", "phase": "commentary"},
                {"type": "reasoning", "id": "r1", "summary": [], "content": []},
                {"type": "agentMessage", "id": "a2", "text": "final answer", "phase": "final_answer"},
            ],
        }
        normalized = normalize_turn(turn, self.assets)
        self.assertEqual([i["type"] for i in normalized["items"]], ["user", "assistant", "assistant"])
        self.assertEqual(normalized["duration_ms"], 100)
        self.assertEqual(turn_final_text(turn), "final answer")
        failed = {"id": "t2", "status": "failed", "error": {"message": "rate limited"}, "items": []}
        self.assertEqual(normalize_turn(failed, self.assets)["error"], "rate limited")
        self.assertEqual(turn_error_text(failed), "rate limited")
        fallback = {"items": [{"type": "agentMessage", "text": "partial", "phase": "commentary"}]}
        self.assertEqual(turn_final_text(fallback), "partial")

    def test_thread_summary_hides_upload_marker_from_preview(self):
        row = {
            "id": "t1",
            "cwd": str(self.tmp.name),
            "preview": "read this file [已上传附件，请直接读取] @.podex/uploads/20261229-225410-ae76-probe-note.txt",
        }
        self.assertEqual(thread_summary(row)["preview"], "read this file")
        legacy = {
            "id": "t3",
            "cwd": str(self.tmp.name),
            "preview": "from old version [已上传附件，请直接读取] @.pocketdex/uploads/20261229-225410-old.txt",
        }
        self.assertEqual(thread_summary(legacy)["preview"], "from old version")
        normal = {"id": "t2", "cwd": str(self.tmp.name), "preview": "diagnose [已上传附件] failure"}
        self.assertEqual(thread_summary(normal)["preview"], "diagnose [已上传附件] failure")


if __name__ == "__main__":
    unittest.main()