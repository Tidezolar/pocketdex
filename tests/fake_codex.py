"""Stateful fake Codex app-server (threads, turns, names, steer/interrupt)."""
from __future__ import annotations

import copy
import itertools
import time

from tests.fake_app_server import FakeRpcError


class FakeCodex:
    def __init__(self):
        self._seq = itertools.count(1)
        self.threads: dict[str, dict] = {}
        self.call_log: list[dict] = []
        now = int(time.time())
        self.account = {
            "account": {"type": "chatgpt", "email": "tester@example.com", "planType": "plus"},
            "requiresOpenaiAuth": True,
        }
        self.rate_limits_error: str | None = None
        self.rate_limits_reads = 0
        self.rate_limits = {
            "rateLimits": {
                "limitId": "codex",
                "limitName": None,
                "primary": {"usedPercent": 22, "windowDurationMins": 300, "resetsAt": now + 3600},
                "secondary": {"usedPercent": 8, "windowDurationMins": 10080, "resetsAt": now + 86400},
                "credits": {"hasCredits": False, "unlimited": False, "balance": None},
                "planType": "plus",
                "rateLimitReachedType": None,
            },
            "rateLimitsByLimitId": None,
            "rateLimitResetCredits": {"availableCount": 1, "credits": []},
            "ordinaryUsageAllowed": True,
        }

    # -- fixtures --------------------------------------------------------
    def now(self) -> int:
        return int(time.time())

    def add_thread(self, tid: str, cwd: str, name: str = "已有对话", *, updated: int | None = None,
                   status: str = "idle", turns: list[dict] | None = None) -> dict:
        now = self.now()
        thread = {
            "id": tid,
            "sessionId": tid,
            "name": name,
            "preview": "历史消息预览",
            "cwd": cwd,
            "status": {"type": status},
            "createdAt": now - 1000,
            "updatedAt": updated or now,
            "recencyAt": updated or now,
            "model": "gpt-6.1-sol",
            "source": "vscode",
            "ephemeral": False,
            "turns": turns or [],
        }
        self.threads[tid] = thread
        return thread

    def make_turn(self, *, status: str = "completed", text: str | None = None,
                  items: list[dict] | None = None, error: dict | None = None,
                  started_at: int | None = None) -> dict:
        now_ms = int(time.time() * 1000)
        turn_items = list(items or [])
        if text is not None:
            turn_items.append({"type": "agentMessage", "id": f"msg_{next(self._seq)}", "text": text, "phase": "final_answer"})
        turn = {
            "id": f"turn_{next(self._seq)}",
            "items": turn_items,
            "status": status,
            "error": error,
            "startedAt": started_at or now_ms,
            "completedAt": now_ms if status in ("completed", "failed", "interrupted") else None,
            "durationMs": 1200 if status in ("completed", "failed", "interrupted") else None,
        }
        return turn

    def find_turn(self, tid: str, turn_id: str) -> dict:
        thread = self.threads[tid]
        for turn in thread["turns"]:
            if turn["id"] == turn_id:
                return turn
        raise AssertionError(f"no turn {turn_id}")

    def complete_turn(self, tid: str, turn_id: str, *, status: str = "completed",
                      text: str | None = None, error: dict | None = None,
                      items: list[dict] | None = None) -> dict:
        """Mark a running turn terminal the way the app-server would."""
        thread = self.threads[tid]
        turn = self.find_turn(tid, turn_id)
        now_ms = int(time.time() * 1000)
        turn["status"] = status
        turn["completedAt"] = now_ms
        turn["durationMs"] = max(1, now_ms - int(turn.get("startedAt") or now_ms))
        turn["error"] = error
        if text is not None:
            turn["items"].append({"type": "agentMessage", "id": f"msg_{next(self._seq)}", "text": text, "phase": "final_answer"})
        for item in items or []:
            turn["items"].append(item)
        thread["status"] = {"type": "idle"}
        thread["updatedAt"] = self.now()
        thread["recencyAt"] = self.now()
        return turn

    def append_item(self, tid: str, turn_id: str, item: dict) -> dict:
        turn = self.find_turn(tid, turn_id)
        turn["items"].append(item)
        self.threads[tid]["updatedAt"] = self.now()
        return turn

    # -- JSON-RPC handler -------------------------------------------------
    def _row(self, thread: dict) -> dict:
        return {key: copy.deepcopy(value) for key, value in thread.items() if key != "turns"}

    def __call__(self, conn, message: dict):
        method = message["method"]
        params = message.get("params") or {}
        self.call_log.append({"method": method, "params": copy.deepcopy(params)})

        if method == "thread/list":
            rows = [self._row(thread) for thread in self.threads.values()]
            cwd = params.get("cwd")
            if cwd:
                rows = [row for row in rows if row["cwd"] == cwd]
            rows.sort(key=lambda row: row.get("updatedAt") or 0, reverse=True)
            limit = int(params.get("limit") or 100)
            return {"data": rows[:limit], "nextCursor": None}

        if method == "thread/read":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, f"thread not found: {params.get('threadId')}")
            return {"thread": self._row(thread)}

        if method == "thread/turns/list":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            limit = int(params.get("limit") or 10)
            start = int(params.get("cursor") or 0)
            newest_first = list(reversed(thread["turns"]))
            page = newest_first[start:start + limit]
            next_cursor = str(start + limit) if start + limit < len(newest_first) else None
            view = params.get("itemsView") or "full"
            data = []
            for turn in page:
                item = copy.deepcopy(turn)
                if view != "full":
                    item["items"] = []
                data.append(item)
            return {"data": data, "nextCursor": next_cursor, "backwardsCursor": None}

        if method == "thread/items/list":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            turn_id = params.get("turnId")
            turn = None
            if turn_id:
                turn = next((item for item in thread["turns"] if item["id"] == turn_id), None)
                if turn is None:
                    raise FakeRpcError(-32600, "turn not found")
                raw_items = list(turn["items"])
            else:
                raw_items = [item for entry in thread["turns"] for item in entry["items"]]
            entries = [{
                "turnId": turn_id or "",
                "item": copy.deepcopy(item),
                "startedAtMs": item.get("startedAtMs"),
                "completedAtMs": item.get("completedAtMs"),
            } for item in raw_items]
            if params.get("sortDirection") == "desc":
                entries.reverse()
            limit = int(params.get("limit") or 100)
            start = int(params.get("cursor") or 0)
            page = entries[start:start + limit]
            next_cursor = str(start + limit) if start + limit < len(entries) else None
            return {"data": page, "nextCursor": next_cursor, "backwardsCursor": None}

        if method == "thread/start":
            cwd = params.get("cwd")
            tid = f"thr_new_{next(self._seq)}"
            now = self.now()
            thread = {
                "id": tid, "sessionId": tid, "name": None, "preview": "", "cwd": cwd,
                "status": {"type": "idle"}, "createdAt": now, "updatedAt": now, "recencyAt": now,
                "model": params.get("model") or "gpt-6.1-sol", "source": "pocketdex", "ephemeral": False, "turns": [],
            }
            self.threads[tid] = thread
            return {"thread": self._row(thread)}

        if method == "turn/start":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            now_ms = int(time.time() * 1000)
            items = []
            input_items = params.get("input") or []
            if input_items:
                items.append({
                    "type": "userMessage", "id": f"user_{next(self._seq)}", "content": copy.deepcopy(input_items),
                })
            turn = {
                "id": f"turn_{next(self._seq)}", "items": items, "status": "inProgress", "error": None,
                "startedAt": now_ms, "completedAt": None, "durationMs": None,
            }
            thread["turns"].append(turn)
            thread["status"] = {"type": "active", "activeFlags": []}
            thread["updatedAt"] = self.now()
            return {"turn": copy.deepcopy(turn)}

        if method == "turn/steer":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            expected = params.get("expectedTurnId")
            active = [turn for turn in thread["turns"] if turn["status"] == "inProgress"]
            if not active or active[-1]["id"] != expected:
                raise FakeRpcError(-32600, "turn is not active")
            active[-1]["items"].append({
                "type": "userMessage", "id": f"steer_{next(self._seq)}", "content": params.get("input") or [],
            })
            return {"turnId": expected}

        if method == "turn/interrupt":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            turn_id = params.get("turnId")
            for turn in thread["turns"]:
                if turn["id"] == turn_id and turn["status"] == "inProgress":
                    turn["status"] = "interrupted"
                    turn["completedAt"] = int(time.time() * 1000)
                    thread["status"] = {"type": "idle"}
                    thread["updatedAt"] = self.now()
            return {}

        if method == "thread/name/set":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            thread["name"] = params.get("name")
            thread["updatedAt"] = self.now()
            return {}

        if method == "skills/list":
            cwds = params.get("cwds") or [None]
            data = []
            for cwd in cwds:
                data.append({
                    "cwd": cwd,
                    "errors": [],
                    "skills": [
                        {
                            "name": "demo-skill",
                            "description": "Demo skill description",
                            "shortDescription": "演示技能",
                            "path": "/home/test/.agents/skills/demo-skill/SKILL.md",
                            "scope": "user",
                            "enabled": True,
                            "interface": {
                                "displayName": "Demo Skill",
                                "shortDescription": "演示技能",
                                "defaultPrompt": "Run demo",
                                "brandColor": "#123456",
                            },
                        },
                        {
                            "name": "disabled-skill",
                            "description": "Should be hidden",
                            "path": "/home/test/.agents/skills/disabled/SKILL.md",
                            "scope": "system",
                            "enabled": False,
                        },
                    ],
                })
            return {"data": data}

        if method == "account/read":
            return copy.deepcopy(self.account)

        if method == "account/rateLimits/read":
            self.rate_limits_reads += 1
            if self.rate_limits_error:
                raise FakeRpcError(-32603, self.rate_limits_error)
            return copy.deepcopy(self.rate_limits)

        if method == "model/list":
            return {
                "data": [
                    {
                        "id": "gpt-demo", "model": "gpt-demo", "displayName": "GPT Demo",
                        "description": "Demo model", "hidden": False, "isDefault": True,
                        "defaultReasoningEffort": "medium",
                        "supportedReasoningEfforts": [
                            {"reasoningEffort": "low", "description": "快"},
                            {"reasoningEffort": "medium", "description": "均衡"},
                            {"reasoningEffort": "high", "description": "深入"},
                        ],
                    },
                    {
                        "id": "gpt-fast", "model": "gpt-fast", "displayName": "GPT Fast",
                        "description": "Fast model", "hidden": False, "isDefault": False,
                        "defaultReasoningEffort": "low",
                        "supportedReasoningEfforts": [{"reasoningEffort": "low", "description": "最快"}],
                    },
                    {
                        "id": "gpt-hidden", "model": "gpt-hidden", "displayName": "Hidden",
                        "description": "Hidden model", "hidden": True, "isDefault": False,
                        "defaultReasoningEffort": "medium", "supportedReasoningEfforts": [],
                    },
                ]
            }

        if method == "fuzzyFileSearch":
            query = str(params.get("query") or "").lower()
            roots = params.get("roots") or []
            root = roots[0] if roots else "/"
            candidates = [
                ("src/harness.py", "harness.py", "file", 120),
                ("README.md", "README.md", "file", 80),
                ("docs/guide.md", "guide.md", "file", 60),
                ("src/models", "models", "directory", 40),
            ]
            files = [
                {"file_name": name, "path": path, "root": root, "match_type": kind, "score": score}
                for path, name, kind, score in candidates
                if query and (query in path.lower() or query in name.lower())
            ]
            return {"files": files}

        if method == "review/start":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            if any(turn["status"] == "inProgress" for turn in thread["turns"]):
                raise FakeRpcError(-32600, "turn is active")
            now_ms = int(time.time() * 1000)
            turn = {
                "id": f"turn_{next(self._seq)}", "items": [{
                    "type": "userMessage", "id": f"user_{next(self._seq)}",
                    "content": [{"type": "text", "text": "/review"}],
                }], "status": "inProgress", "error": None,
                "startedAt": now_ms, "completedAt": None, "durationMs": None,
            }
            thread["turns"].append(turn)
            thread["status"] = {"type": "active", "activeFlags": []}
            return {"turn": copy.deepcopy(turn), "reviewThreadId": thread["id"]}

        if method == "thread/compact/start":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            return {}

        if method == "thread/delete":
            thread_id = params.get("threadId")
            if thread_id not in self.threads:
                raise FakeRpcError(-32600, f"thread not found: {thread_id}")
            del self.threads[thread_id]
            return {}

        if method == "thread/resume":
            thread = self.threads.get(params.get("threadId"))
            if thread is None:
                raise FakeRpcError(-32600, "thread not found")
            if not any(turn["status"] == "inProgress" for turn in thread["turns"]):
                thread["status"] = {"type": "idle"}
            return {"thread": self._row(thread)}

        raise FakeRpcError(-32601, f"unknown method {method}")