#!/usr/bin/env python3
"""End-to-end smoke check against a running PocketDex instance.

Runs from the server itself (it talks to ``--base`` over HTTP + WebSocket) and
exercises the same API the PWA uses.  By default it is read-only: pairing,
listing projects/threads/turns and checking the WebSocket handshake.  Pass
``--message`` to start a real (cheap) Codex turn in a new thread and watch it
stream to completion, and ``--interrupt-message`` to verify interruption.

Examples::

    python3 scripts/smoke.py --code ABCD2345
    python3 scripts/smoke.py --code ABCD2345 --message "只回复：pong" --cwd ~/workspace
    python3 scripts/smoke.py --base http://127.0.0.1:8790 --code ABCD2345 --message "..." --interrupt-message "..."
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import time

import aiohttp


class Smoke:
    def __init__(self, base: str, code: str, device_name: str, logout: bool):
        self.base = base.rstrip("/")
        self.code = code
        self.device_name = device_name
        self.logout = logout
        self.token = ""
        self.device: dict = {}
        self.failures: list[str] = []

    def check(self, condition: bool, label: str, detail: str = "") -> None:
        mark = "OK  " if condition else "FAIL"
        print(f"[{mark}] {label}" + (f" — {detail}" if detail else ""))
        if not condition:
            self.failures.append(label)

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    async def json(self, session: aiohttp.ClientSession, method: str, path: str, **kwargs) -> tuple[int, dict]:
        headers = kwargs.pop("headers", {})
        if getattr(self, "token", ""):
            headers = {**self.headers, **headers}
        async with session.request(method, f"{self.base}{path}", headers=headers, **kwargs) as response:
            try:
                payload = await response.json()
            except Exception:  # noqa: BLE001
                payload = {"raw": await response.text()}
            return response.status, payload

    async def open_ws(self, session: aiohttp.ClientSession) -> aiohttp.ClientWebSocketResponse:
        ws = await session.ws_connect(
            f"{self.base}/api/ws", protocols=("pocketdex.v1", f"token.{self.token}"), heartbeat=20
        )
        hello = await asyncio.wait_for(ws.receive_json(), 5)
        self.check(hello.get("type") == "hello", "ws hello", f"app={hello.get('app')} protocol={hello.get('protocol')}")
        await ws.send_json({"type": "ping"})
        pong = await asyncio.wait_for(ws.receive_json(), 5)
        self.check(pong.get("type") == "pong", "ws ping/pong")
        return ws

    async def run_message(
        self, session: aiohttp.ClientSession, ws: aiohttp.ClientWebSocketResponse, text: str, cwd: str,
        interrupt_after_first_delta: bool = False, timeout: float = 180.0,
    ) -> dict:
        status, started = await self.json(session, "POST", "/api/threads/new/messages", json={"text": text, "cwd": cwd})
        self.check(status == 201 and started.get("action") == "started", "start new thread turn",
                   f"status={status} thread={started.get('thread_id')} turn={started.get('turn_id')}")
        if status != 201:
            print(json.dumps(started, ensure_ascii=False))
            return {}
        tid, turn_id = started["thread_id"], started["turn_id"]
        deltas = 0
        command_items = 0
        interrupted_sent = False
        turn_event: dict = {}
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = await asyncio.wait_for(ws.receive_json(), min(10.0, max(0.1, deadline - time.monotonic())))
            except asyncio.TimeoutError:
                continue
            kind = event.get("type")
            if kind == "item.delta" and event.get("thread_id") == tid:
                if event.get("delta"):
                    deltas += 1
                if interrupt_after_first_delta and not interrupted_sent and event.get("kind") == "text":
                    interrupted_sent = True
                    st, res = await self.json(session, "POST", f"/api/threads/{tid}/interrupt")
                    self.check(st == 200 and res.get("interrupted") is True, "interrupt running turn", str(res))
            elif kind == "item.started" and event.get("thread_id") == tid:
                item = event.get("item") or {}
                if item.get("type") == "command":
                    command_items += 1
            elif kind == "approval.requested":
                approval = event.get("approval") or {}
                print(f"       approval requested: {approval.get('kind')} {approval.get('command') or approval.get('reason')}")
                st, res = await self.json(session, "POST", f"/api/approvals/{approval.get('id')}", json={"decision": "decline"})
                self.check(st == 200, "decline unexpected approval", str(res))
            elif kind == "turn.completed" and event.get("thread_id") == tid:
                turn = event.get("turn") or {}
                if turn.get("id") == turn_id:
                    turn_event = turn
                    break
            elif kind == "thread.updated" and (event.get("thread") or {}).get("id") == tid:
                pass
        self.check(bool(turn_event), "turn.completed received over ws")
        if not turn_event:
            return {"thread_id": tid, "turn_id": turn_id}
        items = turn_event.get("items") or []
        answers = [i.get("text", "") for i in items if i.get("type") == "assistant"]
        print(f"       status={turn_event.get('status')} deltas={deltas} command_items={command_items} "
              f"duration_ms={turn_event.get('duration_ms')} items={[i.get('type') for i in items]}")
        print(f"       final answer: {answers[-1][:300] if answers else '(none)'!r}")
        return {"thread_id": tid, "turn_id": turn_id, "turn": turn_event, "started": started}

    async def main(self) -> int:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            status, health = await self.json(session, "GET", "/api/health")
            self.check(status == 200 and health.get("ok") is True, "GET /api/health",
                       f"app_server.connected={health.get('app_server', {}).get('connected')}")
            status, info = await self.json(session, "GET", "/api/info")
            self.check(status == 200 and info.get("app") == "pocketdex", "GET /api/info",
                       f"{info.get('name')} {info.get('version')} features={info.get('features')}")

            if self.code:
                status, paired = await self.json(session, "POST", "/api/pair",
                                                 json={"code": self.code, "device_name": self.device_name})
                self.check(status == 200 and str(paired.get("token", "")).startswith("pd_"), "POST /api/pair",
                           f"status={status} device={paired.get('device')}")
                if status == 200:
                    self.token = paired["token"]
                    self.device = paired.get("device") or {}
            if not self.token:
                print("no token: pass --code from `python3 -m pocketdex pair`", file=sys.stderr)
                return 2

            status, me = await self.json(session, "GET", "/api/me")
            self.check(status == 200 and (me.get("device") or {}).get("id") == self.device.get("id"), "GET /api/me",
                       f"notifications.webpush.supported={(me.get('notifications') or {}).get('webpush', {}).get('supported')}")

            status, data = await self.json(session, "GET", "/api/projects")
            projects = data.get("projects") or []
            self.check(status == 200 and isinstance(projects, list), "GET /api/projects", f"{len(projects)} project(s)")
            for project in projects[:6]:
                print(f"       - {project.get('name')}: threads={project.get('thread_count')} "
                      f"active={project.get('active_count')} last={project.get('last_title')!r}")

            cwd = ""
            if projects:
                cwd = projects[0]["path"]
                status, data = await self.json(session, "GET", "/api/threads", params={"cwd": cwd, "limit": 50})
                threads = data.get("threads") or []
                self.check(status == 200, f"GET /api/threads?cwd={cwd}", f"{len(threads)} thread(s)")
                if threads:
                    tid = threads[0]["id"]
                    status, data = await self.json(session, "GET", f"/api/threads/{tid}")
                    self.check(status == 200 and (data.get("thread") or {}).get("id") == tid, "GET /api/threads/{tid}",
                               f"title={((data.get('thread') or {}).get('title'))!r} active_turn_id={data.get('active_turn_id')}")
                    status, page = await self.json(session, "GET", f"/api/threads/{tid}/turns", params={"limit": 3})
                    turns = page.get("turns") or []
                    self.check(status == 200 and isinstance(turns, list), "GET /api/threads/{tid}/turns",
                               f"{len(turns)} turn(s), next_cursor={page.get('next_cursor')!r}")
                    if page.get("next_cursor"):
                        status, older = await self.json(session, "GET", f"/api/threads/{tid}/turns",
                                                        params={"limit": 3, "cursor": page["next_cursor"]})
                        self.check(status == 200, "GET older turns page",
                                   f"{len(older.get('turns') or [])} turn(s)")

            status, dirs = await self.json(session, "GET", "/api/fs/dirs")
            self.check(status == 200 and dirs.get("is_home") is True, "GET /api/fs/dirs",
                       f"{len(dirs.get('dirs') or [])} dir(s) in home")

            ws = await self.open_ws(session)
            try:
                if self.args.message:
                    print(f"--- live message: {self.args.message!r} in {self.args.cwd or cwd or str(Path.home())}")
                    result = await self.run_message(session, ws, self.args.message, self.args.cwd or cwd or str(Path.home()))
                    if result.get("thread_id"):
                        tid = result["thread_id"]
                        status, detail = await self.json(session, "GET", f"/api/threads/{tid}")
                        self.check(status == 200, "GET new thread after turn",
                                   f"title={((detail.get('thread') or {}).get('title'))!r}")
                        status, page = await self.json(session, "GET", f"/api/threads/{tid}/turns", params={"limit": 2})
                        turns = page.get("turns") or []
                        self.check(status == 200 and any(t.get("id") == result.get("turn_id") for t in turns),
                                   "turn persisted in history")
                        await self.json(session, "POST", f"/api/threads/{tid}/rename",
                                        json={"name": result.get("started", {}).get("title") or "PocketDex 冒烟测试"})
                if self.args.interrupt_message:
                    print(f"--- interrupt test: {self.args.interrupt_message!r}")
                    await self.run_message(session, ws, self.args.interrupt_message,
                                           self.args.cwd or cwd or str(Path.home()), interrupt_after_first_delta=True)
            finally:
                await ws.close()

            if self.logout:
                status, res = await self.json(session, "POST", "/api/logout")
                self.check(status == 200 and res.get("ok") is True, "POST /api/logout")
                status, _ = await self.json(session, "GET", "/api/me")
                self.check(status == 401, "token rejected after logout")

        print()
        if self.failures:
            print(f"SMOKE FAILED ({len(self.failures)}): {self.failures}")
            return 1
        print("SMOKE OK")
        return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="PocketDex live smoke test")
    parser.add_argument("--base", default="http://127.0.0.1:8790")
    parser.add_argument("--code", default="", help="一次性配对码（python3 -m pocketdex pair 生成）")
    parser.add_argument("--device-name", default="smoke-test")
    parser.add_argument("--message", default="", help="可选：在新建对话里发送一条真实消息并等待完成")
    parser.add_argument("--interrupt-message", default="", help="可选：发送一条长任务并在首个增量后中断")
    parser.add_argument("--cwd", default="", help="--message 使用的项目目录（默认取第一个项目）")
    parser.add_argument("--no-logout", action="store_true", help="保留本次配对的设备（默认测试后登出撤销）")
    args = parser.parse_args(argv)
    smoke = Smoke(args.base, args.code, args.device_name, logout=not args.no_logout)
    smoke.args = args
    try:
        return asyncio.run(smoke.main())
    except aiohttp.ClientError as error:
        print(f"connection error: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())