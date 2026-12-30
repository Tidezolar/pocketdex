"""Core bridge: projects, threads, turns, approvals and notifications.

Everything the phone API needs is expressed here on top of an
:class:`~pocketdex.app_server.AppServerClient`; the HTTP layer stays thin.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import time

from . import VERSION
from .app_server import AppServerClient, AppServerDisconnected, AppServerError, RpcError
from .assets import AssetStore, IMAGE_EXTENSIONS, safe_display_name
from .config import Config
from .events import EventBus
from .normalize import normalize_item, normalize_turn, thread_summary, turn_error_text, turn_final_text
from .notifications import Notifier, strip_markdown
from .store import Store

log = logging.getLogger("pocketdex.bridge")

THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,100}$")
TERMINAL = ("completed", "failed", "interrupted")
MAX_TEXT_LENGTH = 50000
MAX_IMAGES_PER_MESSAGE = 8
MAX_FILES_PER_MESSAGE = 4
MAX_SKILLS_PER_MESSAGE = 4
MAX_SEARCH_RESULTS = 30
MAX_SKILLS_CACHE = 120.0
MAX_MODELS_CACHE = 300.0
ACCOUNT_CACHE = 30.0
ACCOUNT_SESSION_CACHE = 60.0
ACCOUNT_LIVE_TIMEOUT = 4.0
MAX_RATE_BUCKETS = 4
SESSION_TAIL_BYTES = 2 * 1024 * 1024
MAX_SESSION_FILES = 8
PLAN_LABELS = {
    "free": "Free", "go": "Go", "plus": "Plus", "pro": "Pro", "prolite": "Pro Lite",
    "promax": "Pro Max", "team": "Team", "business": "Business", "enterprise": "Enterprise",
    "edu": "Edu", "edu_plus": "Edu Plus", "edu_pro": "Edu Pro", "sci": "Sci",
    "sci_plus": "Sci Plus", "unknown": "Codex",
}
CATALOG_TTL = 1.5
MAX_RECENT_THREADS = 10
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
EFFORT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,24}$")
UPLOAD_REF_DIR = ".pocketdex/uploads"
MAX_FILE_VIEW_BYTES = 512 * 1024
MAX_FILE_LIST = 500
MARKDOWN_EXTENSIONS = {".md", ".markdown", ".mdown", ".mkd", ".mdx"}
PDF_EXTENSIONS = {".pdf"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v", ".mkv", ".ogv"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".oga", ".flac", ".aac"}


class BridgeError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = int(status)
        self.code = code


def safe_directory(value) -> Path:
    """Resolve a directory that must exist, belong to the user and live under HOME."""
    home = Path.home().resolve()
    if not isinstance(value, str) or not value.strip():
        raise BridgeError("路径不能为空", 400, "invalid_path")
    try:
        path = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise BridgeError("目录不存在或无法访问", 400, "invalid_path")
    try:
        path.relative_to(home)
    except ValueError:
        raise BridgeError("目录必须位于用户主目录下", 403, "outside_home")
    if not path.is_dir():
        raise BridgeError("不是目录", 400, "invalid_path")
    if hasattr(os, "getuid"):
        try:
            if path.stat().st_uid != os.getuid():
                raise BridgeError("目录所有者不匹配", 403, "owner_mismatch")
        except OSError:
            raise BridgeError("目录无法访问", 400, "invalid_path")
    return path


def optional_directory(value) -> str | None:
    try:
        return str(safe_directory(value))
    except BridgeError:
        return None


def safe_user_path(value) -> Path:
    """Resolve a regular file or directory owned by the user under HOME."""
    home = Path.home().resolve()
    if not isinstance(value, str) or not value.strip():
        raise BridgeError("路径不能为空", 400, "invalid_path")
    raw = value.strip()
    try:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            raise BridgeError("路径必须是绝对路径", 400, "invalid_path")
        resolved = path.resolve(strict=True)
    except BridgeError:
        raise
    except (OSError, RuntimeError):
        raise BridgeError("文件或目录不存在", 404, "not_found")
    try:
        resolved.relative_to(home)
    except ValueError:
        raise BridgeError("只能访问用户主目录下的文件", 403, "outside_home")
    try:
        info = resolved.stat()
    except OSError:
        raise BridgeError("无法访问该文件", 400, "invalid_path")
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise BridgeError("不支持查看该类型的文件", 400, "unsupported_file")
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise BridgeError("文件所有者不匹配", 403, "owner_mismatch")
    return resolved


def validate_thread_id(tid) -> str:
    if not isinstance(tid, str) or not THREAD_ID_RE.match(tid):
        raise BridgeError("对话编号格式不正确", 400, "invalid_thread")
    return tid


def _mapping_value(raw: dict, *keys):
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _rate_window(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    used = _number(_mapping_value(raw, "usedPercent", "used_percent"))
    if used is None:
        return None
    used = max(0.0, min(100.0, float(used)))
    used = int(used) if used.is_integer() else round(used, 1)
    minutes = _number(_mapping_value(raw, "windowDurationMins", "window_minutes"))
    minutes = int(minutes) if minutes is not None and minutes > 0 else None
    resets = _number(_mapping_value(raw, "resetsAt", "resets_at"))
    resets = int(resets) if resets is not None and resets > 0 else None
    return {"used_percent": used, "window_minutes": minutes, "resets_at": resets}


def _rate_credits(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    has_credits = bool(_mapping_value(raw, "hasCredits", "has_credits") or False)
    unlimited = bool(raw.get("unlimited") or False)
    balance = raw.get("balance")
    balance = str(balance)[:40] if balance is not None else None
    return {"has_credits": has_credits, "unlimited": unlimited, "balance": balance}


def _rate_snapshot(raw, fallback_id: str | None = None) -> dict | None:
    if not isinstance(raw, dict):
        return None
    primary = _rate_window(raw.get("primary"))
    secondary = _rate_window(raw.get("secondary"))
    credits = _rate_credits(raw.get("credits"))
    if primary is None and secondary is None and credits is None:
        return None
    limit_id = _mapping_value(raw, "limitId", "limit_id") or fallback_id
    limit_name = _mapping_value(raw, "limitName", "limit_name")
    plan_type = _mapping_value(raw, "planType", "plan_type")
    reached = _mapping_value(raw, "rateLimitReachedType", "rate_limit_reached_type")
    return {
        "limit_id": str(limit_id)[:80] if limit_id else None,
        "limit_name": str(limit_name)[:120] if limit_name else None,
        "plan_type": str(plan_type).lower()[:40] if plan_type else None,
        "primary": primary,
        "secondary": secondary,
        "credits": credits,
        "rate_limit_reached_type": str(reached)[:80] if reached else None,
    }


def _plan_label(plan_type: str | None) -> str | None:
    if not plan_type:
        return None
    key = str(plan_type).strip().lower()
    if key in PLAN_LABELS:
        return PLAN_LABELS[key]
    return key[:1].upper() + key[1:]


def _reset_credits(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    count = _number(_mapping_value(raw, "availableCount", "available_count"))
    if count is None or count < 0:
        return None
    return {"available_count": int(count)}


def _parse_live_rate_limits(result) -> tuple[list[dict], str | None, dict | None, bool | None]:
    if not isinstance(result, dict):
        return [], None, None, None
    buckets: list[dict] = []
    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, dict):
        for key, raw in by_id.items():
            snapshot = _rate_snapshot(raw, str(key))
            if snapshot is not None:
                buckets.append(snapshot)
    if not buckets:
        snapshot = _rate_snapshot(result.get("rateLimits"))
        if snapshot is not None:
            buckets.append(snapshot)
    # Keep insertion order for other buckets, but put the primary codex bucket first.
    buckets.sort(key=lambda bucket: 0 if bucket.get("limit_id") == "codex" else 1)
    buckets = buckets[:MAX_RATE_BUCKETS]
    plan_type = next((bucket.get("plan_type") for bucket in buckets if bucket.get("plan_type")), None)
    if plan_type is None:
        raw_plan = _mapping_value(result, "planType", "plan_type")
        plan_type = str(raw_plan).lower()[:40] if raw_plan else None
    ordinary = result.get("ordinaryUsageAllowed")
    if not isinstance(ordinary, bool):
        ordinary = None
    return buckets, plan_type, _reset_credits(result.get("rateLimitResetCredits")), ordinary


def _parse_utc_timestamp(value) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return parsed.timestamp()
    except ValueError:
        return None


def _read_session_rate_snapshot(root: Path) -> dict | None:
    """Read the newest rate-limit snapshot stored in local Codex rollout logs.

    This is a bounded fallback for environments where the app-server cannot
    reach the usage endpoint (for example a temporarily broken outbound proxy).
    """
    root = Path(root)
    try:
        if not root.is_dir():
            return None
        years = sorted(
            [entry for entry in root.iterdir() if entry.is_dir() and entry.name.isdigit()],
            key=lambda entry: entry.name, reverse=True,
        )[:2]
        candidates: list[tuple[float, Path]] = []
        for year in years:
            months = sorted(
                [entry for entry in year.iterdir() if entry.is_dir() and entry.name.isdigit()],
                key=lambda entry: entry.name, reverse=True,
            )[:2]
            for month in months:
                days = sorted(
                    [entry for entry in month.iterdir() if entry.is_dir() and entry.name.isdigit()],
                    key=lambda entry: entry.name, reverse=True,
                )[:4]
                for day in days:
                    daily: list[tuple[float, Path]] = []
                    for entry in day.iterdir():
                        if not entry.is_file() or entry.suffix != ".jsonl":
                            continue
                        try:
                            daily.append((entry.stat().st_mtime, entry))
                        except OSError:
                            continue
                    daily.sort(key=lambda item: item[0], reverse=True)
                    candidates.extend(daily[:3])
                    if len(candidates) >= MAX_SESSION_FILES:
                        break
                if len(candidates) >= MAX_SESSION_FILES:
                    break
            if len(candidates) >= MAX_SESSION_FILES:
                break
    except OSError:
        return None
    for mtime, path in candidates[:MAX_SESSION_FILES]:
        try:
            with path.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                stream.seek(max(0, size - SESSION_TAIL_BYTES))
                data = stream.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in reversed(data.splitlines()):
            if "rate_limits" not in line:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(obj, dict):
                continue
            payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
            raw = payload.get("rate_limits")
            if not isinstance(raw, dict):
                info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                raw = info.get("rate_limits")
            if not isinstance(raw, dict):
                continue
            snapshot = _rate_snapshot(raw, raw.get("limit_id") or "codex")
            if snapshot is None:
                continue
            updated_at = _parse_utc_timestamp(obj.get("timestamp")) or mtime
            return {"bucket": snapshot, "updated_at": updated_at, "path": str(path)}
    return None


class Bridge:
    def __init__(
        self,
        client: AppServerClient,
        store: Store,
        config: Config,
        bus: EventBus,
        assets: AssetStore,
        notifier: Notifier,
    ):
        self.client = client
        self.store = store
        self.config = config
        self.bus = bus
        self.assets = assets
        self.notifier = notifier
        self._active_turns: dict[str, str] = {}
        self._thread_locks: dict[str, asyncio.Lock] = {}
        self._approvals: dict[str, dict] = {}
        self._approval_futures: dict[str, asyncio.Future] = {}
        self._approval_seq = 0
        self._request_to_approval: dict = {}
        self._monitor_task: asyncio.Task | None = None
        self._monitor_baseline_done = False
        self._poll_cache: dict[str, float] = {}
        self._notified_memory: set[str] = set()
        self._skills_cache: dict[str, tuple[float, dict]] = {}
        self._models_cache: tuple[float, dict] | None = None
        self._account_cache: tuple[float, dict, float] | None = None
        self._account_lock = asyncio.Lock()
        self._sessions_dir = Path.home() / ".codex" / "sessions"
        self._catalog_cache: tuple[float, list[dict]] | None = None
        self._catalog_lock = asyncio.Lock()
        self._started_at = time.time()
        self._closed = False

    # -- lifecycle -------------------------------------------------------
    async def start(self) -> None:
        self.client.on_notification = self.on_app_notification
        self.client.on_request = self.on_app_request
        self.client.on_state = self.on_app_state
        await self.client.start()
        if self.config.monitor_enabled:
            self._monitor_task = asyncio.create_task(self._monitor_loop(), name="pocketdex-monitor")

    async def stop(self) -> None:
        self._closed = True
        task, self._monitor_task = self._monitor_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        for approval_id, future in list(self._approval_futures.items()):
            if not future.done():
                future.set_result("cancel")
        self._approval_futures.clear()
        self._approvals.clear()
        await self.client.stop()

    # -- helpers ---------------------------------------------------------
    def _publish(self, event: dict) -> None:
        event.setdefault("ts", time.time())
        self.bus.publish(event)

    def _lock_for(self, key: str) -> asyncio.Lock:
        lock = self._thread_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._thread_locks[key] = lock
        return lock

    def _invalidate_catalog(self) -> None:
        self._catalog_cache = None

    async def _call(self, method: str, params: dict, timeout: float = 30.0):
        try:
            return await self.client.call(method, params, timeout=timeout)
        except AppServerDisconnected:
            raise BridgeError("Codex app-server 未连接，请稍后重试", 503, "app_server_unavailable")
        except RpcError as error:
            raise BridgeError(f"Codex 拒绝了请求：{error.message[:200]}", 502, "app_server_rejected")
        except AppServerError:
            raise BridgeError("Codex app-server 请求失败或超时", 504, "app_server_timeout")

    async def _catalog_raw(self, force: bool = False) -> list[dict]:
        if not force:
            cached = self._catalog_cache
            if cached is not None and time.monotonic() - cached[0] < CATALOG_TTL:
                return cached[1]
        async with self._catalog_lock:
            if not force:
                cached = self._catalog_cache
                if cached is not None and time.monotonic() - cached[0] < CATALOG_TTL:
                    return cached[1]
            rows = await self._fetch_catalog()
            self._catalog_cache = (time.monotonic(), rows)
            return rows

    async def _fetch_catalog(self) -> list[dict]:
        rows: list[dict] = []
        cursor = None
        seen_cursors: set[str] = set()
        try:
            for _ in range(10):
                params = {"limit": 100, "sourceKinds": []}
                if cursor:
                    params["cursor"] = cursor
                page = await self._call("thread/list", params, timeout=25)
                batch = page.get("data") or []
                if not isinstance(batch, list):
                    break
                rows.extend(row for row in batch if isinstance(row, dict))
                cursor = page.get("nextCursor")
                if not cursor or cursor in seen_cursors or not batch:
                    break
                seen_cursors.add(cursor)
        except BridgeError:
            raise
        except Exception as error:  # noqa: BLE001
            raise BridgeError("读取对话列表失败", 502, "catalog_failed") from error
        best: dict[str, dict] = {}
        for row in rows:
            tid = row.get("id")
            if not tid:
                continue
            previous = best.get(tid)
            if previous is None or (row.get("updatedAt") or 0) >= (previous.get("updatedAt") or 0):
                best[tid] = row
        return list(best.values())

    async def _get_thread_row(self, tid: str) -> dict:
        validate_thread_id(tid)
        try:
            result = await self._call("thread/read", {"threadId": tid}, timeout=20)
        except BridgeError as error:
            if error.code == "app_server_rejected":
                raise BridgeError("未找到该对话（可能已归档或被移除）", 404, "thread_not_found")
            raise
        thread = (result or {}).get("thread") if isinstance(result, dict) else None
        if not isinstance(thread, dict) or thread.get("id") != tid:
            raise BridgeError("未找到该对话（可能已归档或被移除）", 404, "thread_not_found")
        return thread

    async def _turns_page(self, tid: str, limit: int = 8, cursor: str | None = None,
                          view: str = "full") -> dict:
        params = {
            "threadId": tid,
            "limit": max(1, min(int(limit), 20)),
            "sortDirection": "desc",
            "itemsView": view,
        }
        if cursor:
            params["cursor"] = cursor
        try:
            result = await self._call("thread/turns/list", params, timeout=30)
        except BridgeError as error:
            if error.code == "app_server_rejected":
                raise BridgeError("读取对话历史失败：对话可能已不存在", 404, "turns_unavailable")
            raise
        if not isinstance(result, dict):
            return {"data": [], "nextCursor": None}
        return result

    # -- app-server events ----------------------------------------------
    def on_app_state(self, connected: bool, error: str) -> None:
        self._invalidate_catalog()
        self._publish({
            "type": "connection",
            "app_server_connected": bool(connected),
            "error": error or "",
        })

    def on_app_notification(self, method: str, params: dict) -> None:
        try:
            self._handle_notification(method, params)
        except Exception:  # noqa: BLE001
            log.exception("failed handling notification %s", method)

    def _handle_notification(self, method: str, params: dict) -> None:
        if method == "turn/started":
            self._invalidate_catalog()
            tid = params.get("threadId")
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            if tid and turn.get("id"):
                self._active_turns[tid] = turn["id"]
            self._publish({"type": "turn.started", "thread_id": tid, "turn": normalize_turn(turn, self.assets)})
        elif method == "item/started":
            item = normalize_item(params.get("item") or {}, self.assets)
            if item is not None:
                self._publish({"type": "item.started", "thread_id": params.get("threadId"),
                               "turn_id": params.get("turnId"), "item": item})
        elif method == "item/completed":
            item = normalize_item(params.get("item") or {}, self.assets)
            if item is not None:
                self._publish({"type": "item.completed", "thread_id": params.get("threadId"),
                               "turn_id": params.get("turnId"), "item": item})
        elif method == "item/agentMessage/delta":
            self._publish({"type": "item.delta", "kind": "text", "thread_id": params.get("threadId"),
                           "turn_id": params.get("turnId"), "item_id": params.get("itemId"),
                           "delta": params.get("delta") or ""})
        elif method == "item/reasoning/summaryTextDelta":
            self._publish({"type": "item.delta", "kind": "reasoning", "thread_id": params.get("threadId"),
                           "turn_id": params.get("turnId"), "item_id": params.get("itemId"),
                           "delta": params.get("delta") or ""})
        elif method == "item/commandExecution/outputDelta":
            delta = params.get("delta") or ""
            self._publish({"type": "item.delta", "kind": "command_output", "thread_id": params.get("threadId"),
                           "turn_id": params.get("turnId"), "item_id": params.get("itemId"), "delta": delta})
        elif method == "turn/completed":
            self._invalidate_catalog()
            tid = params.get("threadId")
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            self._active_turns.pop(tid, None)
            normalized = normalize_turn(turn, self.assets)
            self._publish({"type": "turn.completed", "thread_id": tid, "turn": normalized})
            asyncio.create_task(self._notify_terminal(tid, turn))
        elif method == "thread/status/changed":
            self._invalidate_catalog()
            tid = params.get("threadId")
            status = params.get("status") if isinstance(params.get("status"), dict) else {}
            kind = status.get("type") or "unknown"
            if kind != "active":
                self._active_turns.pop(tid, None)
            self._publish({"type": "thread.status", "thread_id": tid, "status": kind,
                           "active_flags": status.get("activeFlags") or []})
        elif method == "thread/name/updated":
            self._invalidate_catalog()
            self._publish({"type": "thread.name", "thread_id": params.get("threadId"),
                           "name": params.get("threadName") or ""})
        elif method == "turn/plan/updated":
            self._publish({"type": "turn.plan", "thread_id": params.get("threadId"),
                           "turn_id": params.get("turnId"), "explanation": params.get("explanation"),
                           "plan": params.get("plan") or []})
        elif method == "error":
            error = params.get("error")
            message = error.get("message") if isinstance(error, dict) else str(error or "")
            self._publish({"type": "turn.error", "thread_id": params.get("threadId"),
                           "turn_id": params.get("turnId"), "message": message or "",
                           "will_retry": bool(params.get("willRetry"))})
        elif method == "thread/started":
            self._invalidate_catalog()
            thread = params.get("thread") if isinstance(params.get("thread"), dict) else {}
            if thread.get("id"):
                self._publish({"type": "thread.updated", "thread": thread_summary(thread)})
        elif method in ("thread/archived", "thread/deleted"):
            self._invalidate_catalog()
            self._publish({"type": "thread.removed", "thread_id": params.get("threadId")})
        elif method == "serverRequest/resolved":
            # The server resolved a request without us (another client answered,
            # or the turn was cancelled). Unblock the waiting handler with cancel.
            approval_id = self._request_to_approval.get(params.get("requestId"))
            if approval_id:
                future = self._approval_futures.get(approval_id)
                if future is not None and not future.done():
                    future.set_result("cancel")
        elif method in ("skills/changed", "skills/changed/notification"):
            self._skills_cache.clear()
        elif method in ("account/rateLimits/updated", "account/updated"):
            self._account_cache = None
            self._publish({"type": "account.updated"})

    # -- approvals -------------------------------------------------------
    def on_app_request(self, request_id, method: str, params: dict):
        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            return self._wait_for_approval(request_id, method, params)
        raise RpcError(-32601, f"PocketDex does not support {method}")

    async def _wait_for_approval(self, request_id, method: str, params: dict) -> dict:
        self._approval_seq += 1
        approval_id = f"ap{self._approval_seq}-{int(time.time() * 1000)}"
        kind = "command" if method == "item/commandExecution/requestApproval" else "file_change"
        record = {
            "id": approval_id,
            "kind": kind,
            "thread_id": params.get("threadId") or "",
            "turn_id": params.get("turnId") or "",
            "item_id": params.get("itemId") or "",
            "command": params.get("command") or "",
            "cwd": params.get("cwd") or "",
            "reason": params.get("reason") or "",
            "grant_root": params.get("grantRoot") or "",
            "created_at": time.time(),
        }
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._approvals[approval_id] = record
        self._approval_futures[approval_id] = future
        self._request_to_approval[request_id] = approval_id
        self._publish({"type": "approval.requested", "approval": record})
        decision = "cancel"
        try:
            decision = await asyncio.wait_for(future, timeout=self.config.approval_timeout)
        except asyncio.TimeoutError:
            decision = "cancel"
        except asyncio.CancelledError:
            self._approvals.pop(approval_id, None)
            self._approval_futures.pop(approval_id, None)
            raise
        finally:
            self._approvals.pop(approval_id, None)
            self._approval_futures.pop(approval_id, None)
            self._request_to_approval.pop(request_id, None)
        if decision not in ("accept", "acceptForSession", "decline", "cancel"):
            decision = "cancel"
        self._publish({"type": "approval.resolved", "id": approval_id, "decision": decision,
                       "thread_id": record["thread_id"]})
        return {"decision": decision}

    def list_approvals(self, thread_id: str | None = None) -> list[dict]:
        return [
            dict(record) for record in self._approvals.values()
            if not thread_id or record.get("thread_id") == thread_id
        ]

    def resolve_approval(self, approval_id: str, decision: str) -> dict:
        record = self._approvals.get(approval_id)
        future = self._approval_futures.get(approval_id)
        if record is None or future is None:
            raise BridgeError("审批请求已过期或不存在", 404, "approval_not_found")
        if decision not in ("accept", "acceptForSession", "decline", "cancel"):
            raise BridgeError("无效的审批决定", 400, "invalid_decision")
        if decision == "acceptForSession" and record.get("kind") != "command":
            decision = "accept"
        if not future.done():
            future.set_result(decision)
        return {"ok": True, "id": approval_id, "decision": decision}

    # -- projects & directories -----------------------------------------
    def _hidden_project_paths(self, data: dict | None = None) -> set[str]:
        data = data if data is not None else self.store.peek()
        hidden: set[str] = set()
        for value in data.get("hidden_projects", []):
            if not isinstance(value, str) or not value.strip():
                continue
            resolved = optional_directory(value)
            hidden.add(resolved or value.strip())
        return hidden

    async def get_projects(self) -> dict:
        rows = await self._catalog_raw()
        hidden = self._hidden_project_paths()
        registered: list[str] = []
        for value in self.store.peek().get("projects", []):
            resolved = optional_directory(value)
            if resolved and resolved not in hidden and resolved not in registered:
                registered.append(resolved)
        projects: dict[str, dict] = {}
        recent: list[dict] = []
        cwd_cache: dict[str, str | None] = {}

        def valid_cwd(raw) -> str | None:
            key = raw if isinstance(raw, str) else ""
            if key in cwd_cache:
                return cwd_cache[key]
            resolved = optional_directory(raw) if key else None
            if resolved in hidden:
                resolved = None
            cwd_cache[key] = resolved
            return resolved

        def ensure(path: str) -> dict:
            project = projects.get(path)
            if project is None:
                project = {
                    "path": path,
                    "name": Path(path).name or path,
                    "thread_count": 0,
                    "active_count": 0,
                    "updated_at": 0,
                    "last_title": "",
                    "last_preview": "",
                    "last_thread_id": "",
                    "registered": path in registered,
                }
                projects[path] = project
            return project

        for path in registered:
            ensure(path)
        for row in rows:
            cwd = valid_cwd(row.get("cwd"))
            if not cwd:
                continue
            project = ensure(cwd)
            summary = thread_summary(row)
            if row.get("id") in self._active_turns and not summary["active"]:
                summary["active"] = True
                summary["status"] = "active"
            if summary["cwd"] != cwd:
                summary["cwd"] = cwd
                summary["project"] = Path(cwd).name or cwd
            recent.append(summary)
            project["thread_count"] += 1
            if summary["active"]:
                project["active_count"] += 1
            updated = row.get("recencyAt") or row.get("updatedAt") or 0
            if updated >= (project["updated_at"] or 0):
                project["updated_at"] = updated
                project["last_title"] = summary["title"]
                project["last_preview"] = summary["preview"]
                project["last_thread_id"] = row.get("id") or ""
        ordered = sorted(projects.values(), key=lambda item: (item["updated_at"] or 0, item["name"]), reverse=True)
        recent.sort(key=lambda item: (item.get("recency_at") or item.get("updated_at") or 0), reverse=True)
        return {"projects": ordered, "threads": recent[:MAX_RECENT_THREADS]}

    async def get_threads(self, cwd: str | None = None, limit: int = 200) -> dict:
        rows = await self._catalog_raw()
        target = str(safe_directory(cwd)) if cwd else None
        cwd_cache: dict[str, str | None] = {}
        items = []
        for row in rows:
            raw_cwd = row.get("cwd")
            key = raw_cwd if isinstance(raw_cwd, str) else ""
            if key in cwd_cache:
                cwd_value = cwd_cache[key]
            else:
                cwd_value = optional_directory(raw_cwd) if key else None
                cwd_cache[key] = cwd_value
            if cwd_value is None:
                continue
            if target is not None and cwd_value != target:
                continue
            summary = thread_summary(row)
            if summary["cwd"] != cwd_value:
                summary["cwd"] = cwd_value
                summary["project"] = Path(cwd_value).name or cwd_value
            if row.get("id") in self._active_turns and not summary["active"]:
                summary["active"] = True
                summary["status"] = "active"
            items.append(summary)
        items.sort(key=lambda item: (item.get("recency_at") or item.get("updated_at") or 0), reverse=True)
        limit = max(1, min(int(limit), 500))
        return {"threads": items[:limit], "total": len(items)}

    def browse_dirs(self, raw_path: str | None = None) -> dict:
        home = Path.home().resolve()
        path = safe_directory(raw_path) if raw_path else home
        names = []
        try:
            with os.scandir(path) as iterator:
                for entry in iterator:
                    if entry.name.startswith("."):
                        continue
                    names.append(entry.name)
        except OSError:
            raise BridgeError("无法读取该目录", 400, "invalid_path")
        names.sort(key=str.casefold)
        children: list[dict] = []
        truncated = False
        uid = os.getuid() if hasattr(os, "getuid") else None
        for name in names:
            child = path / name
            try:
                resolved = child.resolve(strict=True)
                if not resolved.is_dir():
                    continue
                resolved.relative_to(home)
                if uid is not None and resolved.stat().st_uid != uid:
                    continue
            except (OSError, ValueError, RuntimeError):
                continue
            if len(children) >= 200:
                truncated = True
                break
            children.append({"name": name, "path": str(resolved)})
        return {
            "path": str(path),
            "name": path.name or str(path),
            "parent": str(path.parent) if path != home else None,
            "is_home": path == home,
            "dirs": children,
            "truncated": truncated,
        }

    # -- server files ----------------------------------------------------
    def list_files(self, raw_path: str) -> dict:
        home = Path.home().resolve()
        path = safe_user_path(raw_path)
        if not path.is_dir():
            raise BridgeError("不是目录", 400, "not_directory")
        # Collect names and types with scandir; normal entries need no resolve()
        # and are only stat()ed after sorting/slicing to the visible page.
        candidates: list[tuple[str, str, str, os.stat_result | None]] = []
        try:
            with os.scandir(path) as iterator:
                for entry in iterator:
                    if entry.name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            target = Path(entry.path).resolve(strict=True)
                            target.relative_to(home)
                            info = target.stat()
                            if stat.S_ISDIR(info.st_mode):
                                kind = "dir"
                            elif stat.S_ISREG(info.st_mode):
                                kind = "file"
                            else:
                                continue
                            candidates.append((kind, entry.name, str(target), info))
                        elif entry.is_dir(follow_symlinks=False):
                            candidates.append(("dir", entry.name, entry.path, None))
                        elif entry.is_file(follow_symlinks=False):
                            candidates.append(("file", entry.name, entry.path, None))
                    except (OSError, ValueError, RuntimeError):
                        continue
        except OSError:
            raise BridgeError("无法读取该目录", 400, "invalid_path")
        candidates.sort(key=lambda item: (item[0] != "dir", item[1].casefold()))
        entries: list[dict] = []
        truncated = len(candidates) > MAX_FILE_LIST
        uid = os.getuid() if hasattr(os, "getuid") else None
        for kind, name, full_path, cached_info in candidates:
            if len(entries) >= MAX_FILE_LIST:
                break
            if cached_info is not None:
                info = cached_info
                resolved_path = full_path
            else:
                try:
                    info = os.stat(full_path, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(info.st_mode):
                    continue
                if kind == "dir" and not stat.S_ISDIR(info.st_mode):
                    continue
                if kind == "file" and not stat.S_ISREG(info.st_mode):
                    continue
                resolved_path = full_path
            if uid is not None and info.st_uid != uid:
                continue
            item = {
                "name": name,
                "path": resolved_path,
                "type": kind,
                "mtime": int(info.st_mtime),
            }
            if kind == "file":
                item["size"] = int(info.st_size)
                item["ext"] = Path(name).suffix.lower().lstrip(".")
            entries.append(item)
        return {
            "path": str(path),
            "name": path.name or str(path),
            "parent": str(path.parent) if path != home else None,
            "is_home": path == home,
            "entries": entries,
            "truncated": truncated,
        }

    def read_file(self, raw_path: str) -> dict:
        home = Path.home().resolve()
        path = safe_user_path(raw_path)
        info = path.stat()
        base = {
            "path": str(path),
            "name": path.name,
            "parent": str(path.parent) if path != home else None,
            "size": int(info.st_size),
            "mtime": int(info.st_mtime),
        }
        if path.is_dir():
            return {**base, "kind": "dir"}
        ext = path.suffix.lower()
        if ext in IMAGE_EXTENSIONS:
            url = self.assets.local_image_url(str(path))
            if url:
                return {**base, "kind": "image", "mime": self.assets.mime_for(path), "url": url, "language": ""}
        for kind, extensions in (("pdf", PDF_EXTENSIONS), ("video", VIDEO_EXTENSIONS), ("audio", AUDIO_EXTENSIONS)):
            if ext in extensions:
                url = self.assets.local_file_url(str(path))
                if url:
                    mime = mimetypes.guess_type(str(path))[0] or {
                        "pdf": "application/pdf", "video": "video/mp4", "audio": "audio/mpeg",
                    }[kind]
                    return {**base, "kind": kind, "mime": mime, "url": url, "language": ""}
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_FILE_VIEW_BYTES + 1)
        except OSError:
            raise BridgeError("无法读取该文件", 400, "read_failed")
        truncated = len(data) > MAX_FILE_VIEW_BYTES
        if truncated:
            data = data[:MAX_FILE_VIEW_BYTES]
        if b"\x00" in data:
            return {**base, "kind": "binary", "truncated": False, "reason": "二进制文件",
                    "url": self.assets.local_file_url(str(path))}
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
            if text.count("\ufffd") > max(8, len(text) * 0.02):
                return {**base, "kind": "binary", "truncated": False, "reason": "不是 UTF-8 文本文件",
                        "url": self.assets.local_file_url(str(path))}
        if ext in MARKDOWN_EXTENSIONS:
            text = self.assets.rewrite_markdown_images(text, base_dir=path.parent)
            return {**base, "kind": "markdown", "content": text, "truncated": truncated, "language": "markdown"}
        language = ext.lstrip(".") or "text"
        return {**base, "kind": "text", "content": text, "truncated": truncated, "language": language}

    # -- composer menus: skills, file search, models ---------------------
    async def search_files(self, raw_cwd: str, query: str) -> dict:
        cwd = str(safe_directory(raw_cwd))
        value = " ".join(str(query or "").split())[:100]
        if not value:
            return {"files": [], "query": "", "truncated": False}
        result = await self._call("fuzzyFileSearch", {"query": value, "roots": [cwd]}, timeout=8)
        rows = result.get("files") if isinstance(result, dict) else []
        rows = rows if isinstance(rows, list) else []
        files: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            rel_path = str(row.get("path") or "").replace("\\", "/").strip()
            if rel_path.startswith("/"):
                try:
                    rel_path = Path(rel_path).resolve().relative_to(Path(cwd)).as_posix()
                except (OSError, RuntimeError, ValueError):
                    continue
            if not rel_path or ".." in rel_path.split("/") or "\x00" in rel_path:
                continue
            kind = "dir" if row.get("match_type") == "directory" else "file"
            files.append({
                "name": str(row.get("file_name") or Path(rel_path).name)[:200],
                "path": rel_path[:500],
                "type": kind,
                "score": row.get("score") if isinstance(row.get("score"), (int, float)) else 0,
            })
            if len(files) >= MAX_SEARCH_RESULTS:
                break
        return {"files": files, "truncated": len(rows) > len(files), "query": value}

    async def list_skills(self, raw_cwd: str, refresh: bool = False) -> dict:
        cwd = str(safe_directory(raw_cwd))
        now = time.monotonic()
        cached = self._skills_cache.get(cwd)
        if cached is not None and not refresh and now - cached[0] < MAX_SKILLS_CACHE:
            return {**cached[1], "cached": True}
        result = await self._call("skills/list", {"cwds": [cwd]}, timeout=20)
        entries = result.get("data") if isinstance(result, dict) else []
        entries = entries if isinstance(entries, list) else []
        by_name: dict[str, tuple[int, dict]] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            entry_cwd = entry.get("cwd")
            base_rank = 0 if entry_cwd == cwd else 1
            for skill in entry.get("skills") or []:
                if not isinstance(skill, dict) or not skill.get("enabled"):
                    continue
                name = str(skill.get("name") or "").strip()
                if not name or len(name) > 120:
                    continue
                scope = str(skill.get("scope") or "")
                rank = base_rank * 10 + (0 if scope == "user" else 1 if scope == "system" else 2)
                iface = skill.get("interface") if isinstance(skill.get("interface"), dict) else {}
                item = {
                    "name": name,
                    "displayName": str(iface.get("displayName") or name)[:120],
                    "shortDescription": str(iface.get("shortDescription") or skill.get("shortDescription") or "")[:200],
                    "description": str(skill.get("description") or "")[:500],
                    "defaultPrompt": str(iface.get("defaultPrompt") or "")[:500] or None,
                    "brandColor": str(iface.get("brandColor") or "")[:16] or None,
                    "path": str(skill.get("path") or ""),
                    "scope": scope,
                    "pluginId": str(skill.get("pluginId") or "") or None,
                }
                previous = by_name.get(name)
                if previous is None or rank < previous[0]:
                    by_name[name] = (rank, item)
        skills = [item for _rank, item in by_name.values()]
        payload = {"skills": skills, "cwd": cwd, "count": len(skills)}
        self._skills_cache[cwd] = (now, payload)
        if len(self._skills_cache) > 8:
            oldest = min(self._skills_cache, key=lambda key: self._skills_cache[key][0])
            if oldest != cwd:
                self._skills_cache.pop(oldest, None)
        return {**payload, "cached": False}

    async def list_models(self, refresh: bool = False) -> dict:
        now = time.monotonic()
        cached = self._models_cache
        if cached is not None and not refresh and now - cached[0] < MAX_MODELS_CACHE:
            return {**cached[1], "cached": True}
        result = await self._call("model/list", {}, timeout=25)
        rows = result.get("data") if isinstance(result, dict) else []
        rows = rows if isinstance(rows, list) else []
        models: list[dict] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("hidden"):
                continue
            model_id = str(row.get("model") or row.get("id") or "").strip()
            if not model_id or model_id in seen or not MODEL_ID_RE.match(model_id):
                continue
            seen.add(model_id)
            efforts: list[dict] = []
            for option in row.get("supportedReasoningEfforts") or []:
                if not isinstance(option, dict):
                    continue
                effort = str(option.get("reasoningEffort") or "").strip()
                if effort and EFFORT_RE.match(effort):
                    efforts.append({"effort": effort, "description": str(option.get("description") or "")[:200]})
            models.append({
                "id": model_id,
                "displayName": str(row.get("displayName") or model_id)[:120],
                "description": str(row.get("description") or "")[:400],
                "isDefault": bool(row.get("isDefault")),
                "defaultReasoningEffort": str(row.get("defaultReasoningEffort") or "medium"),
                "reasoningEfforts": efforts,
            })
        default = next((item["id"] for item in models if item["isDefault"]), models[0]["id"] if models else None)
        payload = {"models": models, "default": default}
        self._models_cache = (now, payload)
        return {**payload, "cached": False}

    async def _fetch_account_identity(self) -> dict:
        try:
            result = await self._call("account/read", {"refreshToken": False}, timeout=ACCOUNT_LIVE_TIMEOUT)
        except Exception:  # noqa: BLE001 - optional metadata only
            return {}
        account = result.get("account") if isinstance(result, dict) and isinstance(result.get("account"), dict) else {}
        plan_type = account.get("planType") or account.get("plan_type")
        return {
            "account_type": str(account.get("type") or "")[:40] or None,
            "plan_type": str(plan_type).lower()[:40] if plan_type else None,
        }

    def _account_payload(
        self,
        *,
        buckets: list[dict] | None = None,
        plan_type: str | None = None,
        account_type: str | None = None,
        reset_credits: dict | None = None,
        ordinary_usage_allowed: bool | None = None,
        source: str | None = None,
        updated_at: float | None = None,
        stale: bool = False,
        warning: str | None = None,
        error: str | None = None,
        error_code: str | None = None,
    ) -> dict:
        buckets = [bucket for bucket in (buckets or []) if isinstance(bucket, dict)][:MAX_RATE_BUCKETS]
        available = bool(buckets)
        return {
            "available": available,
            "plan_type": plan_type,
            "plan_label": _plan_label(plan_type),
            "account_type": account_type,
            "buckets": buckets if available else [],
            "reset_credits": reset_credits if available else None,
            "ordinary_usage_allowed": ordinary_usage_allowed,
            "source": source if available else None,
            "updated_at": updated_at if available else None,
            "fetched_at": time.time(),
            "stale": bool(stale) if available else False,
            "warning": warning if available else None,
            "error": error,
            "error_code": error_code,
        }

    async def get_account_status(self, refresh: bool = False) -> dict:
        now = time.monotonic()
        cached = self._account_cache
        if not refresh and cached is not None and now - cached[0] < cached[2]:
            return {**cached[1], "cached": True}
        async with self._account_lock:
            now = time.monotonic()
            cached = self._account_cache
            if not refresh and cached is not None and now - cached[0] < cached[2]:
                return {**cached[1], "cached": True}
            # Read optional account identity and live rate limits concurrently.
            account_task = asyncio.create_task(self._fetch_account_identity())
            try:
                live = await self._call(
                    "account/rateLimits/read",
                    {"excludeResetCreditDetails": True},
                    timeout=ACCOUNT_LIVE_TIMEOUT,
                )
                live_error: Exception | None = None
            except Exception as error:  # noqa: BLE001 - fall back to local snapshot
                live = None
                live_error = error
            try:
                identity = await account_task
            except Exception:  # noqa: BLE001
                identity = {}
            plan_hint = identity.get("plan_type")
            account_type = identity.get("account_type")
            if live is not None:
                buckets, plan_type, reset_credits, ordinary = _parse_live_rate_limits(live)
                if buckets:
                    payload = self._account_payload(
                        buckets=buckets,
                        plan_type=plan_type or plan_hint,
                        account_type=account_type,
                        reset_credits=reset_credits,
                        ordinary_usage_allowed=ordinary,
                        source="live",
                        updated_at=time.time(),
                        stale=False,
                    )
                    self._account_cache = (time.monotonic(), payload, ACCOUNT_CACHE)
                    return {**payload, "cached": False}
                live_error = BridgeError("额度响应为空", 502, "rate_limits_empty")
            snapshot = await asyncio.to_thread(_read_session_rate_snapshot, self._sessions_dir)
            if snapshot is not None:
                bucket = snapshot["bucket"]
                payload = self._account_payload(
                    buckets=[bucket],
                    plan_type=bucket.get("plan_type") or plan_hint,
                    account_type=account_type,
                    source="session",
                    updated_at=snapshot.get("updated_at"),
                    stale=True,
                    warning="实时额度暂时无法获取，显示最近一次记录",
                )
                self._account_cache = (time.monotonic(), payload, ACCOUNT_SESSION_CACHE)
                return {**payload, "cached": False}
            if isinstance(live_error, BridgeError) and live_error.code == "app_server_unavailable":
                message = "Codex app-server 未连接，暂时无法读取额度"
            else:
                message = "无法获取实时额度（Codex 网络请求失败，且没有可用的本地记录）"
            payload = self._account_payload(
                plan_type=plan_hint,
                account_type=account_type,
                error=message,
                error_code="rate_limits_unavailable",
            )
            return {**payload, "cached": False}

    # -- thread actions: review, compact ---------------------------------
    async def _active_turn_for(self, tid: str) -> str | None:
        try:
            page = await self._turns_page(tid, limit=5, view="summary")
        except BridgeError:
            return self._active_turns.get(tid)
        for turn in page.get("data") or []:
            if isinstance(turn, dict) and turn.get("status") == "inProgress":
                return turn.get("id")
        self._active_turns.pop(tid, None)
        return None

    async def start_review(self, tid: str) -> dict:
        tid = validate_thread_id(tid)
        async with self._lock_for(tid):
            thread = await self._get_thread_row(tid)
            if optional_directory(thread.get("cwd")) is None:
                raise BridgeError("该对话的工作目录不可用", 403, "invalid_cwd")
            if await self._active_turn_for(tid):
                raise BridgeError("任务正在运行，请等待完成或中断后再发起审查", 409, "turn_active")
            status = thread.get("status") if isinstance(thread.get("status"), dict) else {}
            if (status.get("type") or "") == "notLoaded":
                await self._call("thread/resume", {"threadId": tid, "excludeTurns": True}, timeout=30)
            try:
                result = await self._call("review/start", {
                    "threadId": tid,
                    "target": {"type": "uncommittedChanges"},
                    "delivery": "inline",
                }, timeout=30)
            except BridgeError as error:
                if error.code == "app_server_rejected":
                    raise BridgeError("无法发起代码审查（该目录可能没有 Git 改动）", 409, "review_failed")
                raise
            turn = result.get("turn") if isinstance(result, dict) else None
            turn_id = turn.get("id") if isinstance(turn, dict) else None
            if turn_id:
                self._active_turns[tid] = turn_id
            self._invalidate_catalog()
            return {"action": "started", "thread_id": tid, "turn_id": turn_id}

    async def compact_thread(self, tid: str) -> dict:
        tid = validate_thread_id(tid)
        async with self._lock_for(tid):
            thread = await self._get_thread_row(tid)
            if optional_directory(thread.get("cwd")) is None:
                raise BridgeError("该对话的工作目录不可用", 403, "invalid_cwd")
            if await self._active_turn_for(tid):
                raise BridgeError("任务正在运行，请等待完成或中断后再压缩上下文", 409, "turn_active")
            status = thread.get("status") if isinstance(thread.get("status"), dict) else {}
            if (status.get("type") or "") == "notLoaded":
                await self._call("thread/resume", {"threadId": tid, "excludeTurns": True}, timeout=30)
            await self._call("thread/compact/start", {"threadId": tid}, timeout=30)
            self._invalidate_catalog()
            return {"ok": True, "thread_id": tid}

    def add_project(self, raw_path: str) -> dict:
        resolved = str(safe_directory(raw_path))
        raw_value = str(raw_path or "").strip()

        def mutate(data):
            projects = data.setdefault("projects", [])
            if resolved not in projects:
                projects.append(resolved)
            hidden = data.setdefault("hidden_projects", [])
            hidden[:] = [item for item in hidden if item not in (resolved, raw_value)]

        self.store.mutate(mutate)
        return {"path": resolved, "name": Path(resolved).name or resolved}

    def remove_project(self, raw_path: str) -> dict:
        value = str(raw_path or "").strip()
        if not value:
            return {"ok": True}
        resolved = optional_directory(value)
        targets = {item for item in (value, resolved) if item}

        def mutate(data):
            data["projects"] = [item for item in data.get("projects", []) if item not in targets]
            if resolved:
                hidden = data.setdefault("hidden_projects", [])
                if resolved not in hidden:
                    hidden.append(resolved)
                # Keep the list bounded if users add/remove many folders.
                del hidden[:-100]

        self.store.mutate(mutate)
        return {"ok": True}

    # -- threads & turns -------------------------------------------------
    async def get_thread(self, tid: str) -> dict:
        thread = await self._get_thread_row(tid)
        if optional_directory(thread.get("cwd")) is None:
            raise BridgeError("该对话的工作目录不可用", 403, "invalid_cwd")
        summary = thread_summary(thread)
        active_turn_id = None
        try:
            page = await self._turns_page(tid, limit=5, view="summary")
            for turn in page.get("data") or []:
                if turn.get("status") == "inProgress":
                    active_turn_id = turn.get("id")
                    break
            if active_turn_id is None:
                self._active_turns.pop(tid, None)
        except BridgeError:
            active_turn_id = self._active_turns.get(tid)
        if active_turn_id:
            self._active_turns[tid] = active_turn_id
            summary["active"] = True
            summary["status"] = "active"
        return {"thread": summary, "active_turn_id": active_turn_id}

    async def get_turns(self, tid: str, limit: int = 8, cursor: str | None = None,
                        lite: bool = False) -> dict:
        validate_thread_id(tid)
        page = await self._turns_page(tid, limit=limit, cursor=cursor, view="full")
        raw_turns = [turn for turn in (page.get("data") or []) if isinstance(turn, dict)]
        turns = [normalize_turn(turn, self.assets, lite=lite) for turn in raw_turns]
        turns.reverse()
        active_turn_id = None
        for turn in raw_turns:
            if turn.get("status") == "inProgress":
                active_turn_id = turn.get("id")
                self._active_turns[tid] = active_turn_id
                break
        return {
            "turns": turns,
            "next_cursor": page.get("nextCursor"),
            "backwards_cursor": page.get("backwardsCursor"),
            "active_turn_id": active_turn_id,
        }

    async def get_item(self, tid: str, turn_id: str, item_id: str) -> dict:
        """Fetch one item's full detail (used to lazily load large command output)."""
        validate_thread_id(tid)
        if not isinstance(turn_id, str) or not turn_id.strip() or not isinstance(item_id, str) or not item_id.strip():
            raise BridgeError("缺少要查看的步骤参数", 400, "bad_request")
        cursor = None
        for _ in range(10):
            params = {
                "threadId": tid,
                "turnId": turn_id,
                "limit": 100,
                "sortDirection": "asc",
            }
            if cursor:
                params["cursor"] = cursor
            try:
                result = await self._call("thread/items/list", params, timeout=30)
            except BridgeError as error:
                if error.code == "app_server_rejected":
                    raise BridgeError("读取步骤详情失败", 502, "item_unavailable")
                raise
            if not isinstance(result, dict):
                break
            entries = result.get("data") or []
            for entry in entries:
                raw = entry.get("item") if isinstance(entry, dict) else None
                if isinstance(raw, dict) and raw.get("id") == item_id:
                    normalized = normalize_item(raw, self.assets)
                    if normalized is None:
                        break
                    return {"item": normalized}
            cursor = result.get("nextCursor")
            if not cursor or not entries:
                break
        raise BridgeError("未找到该步骤", 404, "item_not_found")

    @staticmethod
    def _git_dir(cwd: Path) -> Path | None:
        """Return the real git directory, supporting worktrees/submodules (.git file)."""
        marker = cwd / ".git"
        try:
            if marker.is_dir():
                return marker
            if marker.is_file():
                text = marker.read_text(encoding="utf-8", errors="ignore").strip()
                if not text.startswith("gitdir:"):
                    return None
                raw = text[len("gitdir:"):].strip()
                if not raw:
                    return None
                candidate = Path(raw)
                if not candidate.is_absolute():
                    candidate = cwd / candidate
                candidate = candidate.resolve(strict=True)
                if not candidate.is_dir():
                    return None
                # Linked worktrees point at <common>/worktrees/<name>; exclude
                # lives in the common git dir (commondir file points back).
                commondir = candidate / "commondir"
                if commondir.is_file():
                    common = Path(commondir.read_text(encoding="utf-8", errors="ignore").strip())
                    if not common.is_absolute():
                        common = candidate / common
                    common = common.resolve(strict=True)
                    if common.is_dir():
                        return common
                return candidate
        except (OSError, RuntimeError, ValueError):
            return None
        return None

    @classmethod
    def _ensure_git_exclude(cls, cwd: Path) -> None:
        """Keep uploaded copies out of local git status without editing .gitignore."""
        git_dir = cls._git_dir(cwd)
        if git_dir is None:
            return
        exclude = git_dir / "info" / "exclude"
        try:
            existing = exclude.read_text(encoding="utf-8", errors="ignore") if exclude.exists() else ""
            if ".pocketdex/" in existing.splitlines():
                return
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with exclude.open("a", encoding="utf-8") as stream:
                if existing and not existing.endswith("\n"):
                    stream.write("\n")
                stream.write(".pocketdex/\n")
        except OSError:
            pass

    def _copy_upload_to_workspace(self, cwd: Path, asset_path: Path, raw_name: str | None) -> str:
        display_name = safe_display_name(raw_name or asset_path.name, fallback="file")
        if not Path(display_name).suffix and asset_path.suffix and asset_path.suffix != ".bin":
            display_name += asset_path.suffix
        uploads_dir = cwd / UPLOAD_REF_DIR
        uploads_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target_name = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}-{display_name}"
        target = uploads_dir / target_name
        tmp = uploads_dir / f".upload-{secrets.token_hex(4)}"
        try:
            shutil.copyfile(asset_path, tmp)
            os.replace(tmp, target)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        self._ensure_git_exclude(cwd)
        return target.relative_to(cwd).as_posix()

    async def send_message(self, tid: str | None, text: str, images: list | None = None,
                           cwd: str | None = None, files: list | None = None,
                           skills: list | None = None, model: str | None = None,
                           effort: str | None = None) -> dict:
        text = text if isinstance(text, str) else ""
        if len(text) > MAX_TEXT_LENGTH:
            raise BridgeError(f"消息过长（最多 {MAX_TEXT_LENGTH} 字）", 413, "too_long")
        images = images or []
        files = files or []
        skills = skills or []
        if not isinstance(images, list) or len(images) > MAX_IMAGES_PER_MESSAGE:
            raise BridgeError(f"最多附带 {MAX_IMAGES_PER_MESSAGE} 张图片", 400, "too_many_images")
        if not isinstance(files, list) or len(files) > MAX_FILES_PER_MESSAGE:
            raise BridgeError(f"最多附带 {MAX_FILES_PER_MESSAGE} 个文件", 400, "too_many_files")
        if len(images) + len(files) > MAX_IMAGES_PER_MESSAGE:
            raise BridgeError(f"最多附带 {MAX_IMAGES_PER_MESSAGE} 个附件", 400, "too_many_attachments")
        if not isinstance(skills, list) or len(skills) > MAX_SKILLS_PER_MESSAGE:
            raise BridgeError(f"一次最多启用 {MAX_SKILLS_PER_MESSAGE} 个技能", 400, "too_many_skills")
        model_value = None
        if isinstance(model, str) and model.strip():
            model_value = model.strip()
            if not MODEL_ID_RE.match(model_value):
                raise BridgeError("模型名称无效", 400, "invalid_model")
        effort_value = None
        if isinstance(effort, str) and effort.strip():
            effort_value = effort.strip()
            if not EFFORT_RE.match(effort_value):
                raise BridgeError("推理强度无效", 400, "invalid_effort")

        skill_items: list[dict] = []
        for entry in skills:
            if not isinstance(entry, dict):
                raise BridgeError("技能信息无效", 400, "invalid_skill")
            name = str(entry.get("name") or "").strip()[:120]
            raw_path = entry.get("path")
            if not name or not isinstance(raw_path, str) or not raw_path.strip():
                raise BridgeError("技能信息无效", 400, "invalid_skill")
            try:
                resolved = safe_user_path(raw_path)
            except BridgeError:
                raise BridgeError("技能文件不存在或不可访问", 400, "invalid_skill")
            if not resolved.is_file():
                raise BridgeError("技能文件不存在或不可访问", 400, "invalid_skill")
            skill_items.append({"type": "skill", "name": name, "path": str(resolved)})

        image_items: list[dict] = []
        for asset_id in images:
            path = self.assets.asset_path(str(asset_id))
            if path is None:
                raise BridgeError("图片不存在或已失效，请重新上传", 400, "invalid_image")
            if not self.assets.is_image_path(path):
                raise BridgeError("该附件不是图片，请作为文件发送", 400, "invalid_image")
            image_items.append({"type": "localImage", "path": str(path)})

        file_sources: list[tuple[Path, str]] = []
        for entry in files:
            if isinstance(entry, dict):
                asset_id = entry.get("id")
                raw_name = entry.get("name") if isinstance(entry.get("name"), str) else None
            else:
                asset_id = entry
                raw_name = None
            path = self.assets.asset_path(str(asset_id or ""))
            if path is None or self.assets.is_image_path(path):
                raise BridgeError("文件不存在或已失效，请重新上传", 400, "invalid_file")
            file_sources.append((path, raw_name or path.name))

        if not text.strip() and not image_items and not file_sources and not skill_items:
            raise BridgeError("消息不能为空", 400, "empty_message")

        async def build_input(project_dir: Path) -> list[dict]:
            refs: list[str] = []
            for source_path, raw_name in file_sources:
                relative = await asyncio.to_thread(
                    self._copy_upload_to_workspace, project_dir, source_path, raw_name
                )
                refs.append(relative)
            full_text = text
            if refs:
                block = "[已上传附件，请直接读取]\n" + "\n".join(f"@{ref}" for ref in refs)
                full_text = (text.rstrip() + "\n\n" + block) if text.strip() else block
            if len(full_text) > MAX_TEXT_LENGTH:
                raise BridgeError(f"消息过长（最多 {MAX_TEXT_LENGTH} 字）", 413, "too_long")
            items: list[dict] = []
            if full_text.strip():
                items.append({"type": "text", "text": full_text})
            items.extend(skill_items)
            items.extend(image_items)
            return items

        title_source = text.strip() or (file_sources[0][1] if file_sources else "")
        if tid in (None, "", "new"):
            if not cwd:
                raise BridgeError("新建对话需要指定项目目录", 400, "missing_cwd")
            project_dir_path = safe_directory(cwd)
            project_dir = str(project_dir_path)
            input_items = await build_input(project_dir_path)
            async with self._lock_for("new:" + project_dir):
                start_params: dict = {"cwd": project_dir}
                if model_value:
                    start_params["model"] = model_value
                started = await self._call("thread/start", start_params, timeout=30)
                thread = (started or {}).get("thread") if isinstance(started, dict) else None
                new_tid = thread.get("id") if isinstance(thread, dict) else None
                if not isinstance(new_tid, str) or not THREAD_ID_RE.match(new_tid):
                    raise BridgeError("app-server 返回了无效的对话编号", 502, "invalid_thread")
                turn_params: dict = {"threadId": new_tid, "input": input_items}
                if model_value:
                    turn_params["model"] = model_value
                if effort_value:
                    turn_params["effort"] = effort_value
                turn = await self._call("turn/start", turn_params, timeout=30)
                turn_id = ((turn or {}).get("turn") or {}).get("id") if isinstance(turn, dict) else None
                if turn_id:
                    self._active_turns[new_tid] = turn_id
                self._invalidate_catalog()
                title = self._derive_title(title_source)
                if title:
                    asyncio.create_task(self._auto_name(new_tid, title))
                self._publish({"type": "thread.updated", "thread": {
                    "id": new_tid, "title": title or "新对话", "preview": " ".join(title_source.split())[:160],
                    "cwd": project_dir, "project": Path(project_dir).name, "status": "active",
                    "active_flags": [], "active": True, "created_at": time.time(),
                    "updated_at": time.time(), "recency_at": time.time(), "model": model_value,
                    "source": None, "ephemeral": False,
                }})
                return {"action": "started", "thread_id": new_tid, "turn_id": turn_id, "title": title}

        tid = validate_thread_id(tid)
        async with self._lock_for(tid):
            thread = await self._get_thread_row(tid)
            cwd_value = thread.get("cwd")
            if optional_directory(cwd_value) is None:
                raise BridgeError("该对话的工作目录不可用", 403, "invalid_cwd")
            project_dir_path = safe_directory(cwd_value)
            input_items = await build_input(project_dir_path)
            active_turn_id = await self._active_turn_for(tid)
            status = thread.get("status") if isinstance(thread.get("status"), dict) else {}
            status_kind = status.get("type") or ""
            if active_turn_id:
                try:
                    await self._call("turn/steer", {
                        "threadId": tid,
                        "expectedTurnId": active_turn_id,
                        "input": input_items,
                    }, timeout=30)
                except BridgeError as error:
                    if error.code == "app_server_rejected":
                        raise BridgeError("补充要求未被接受（任务可能刚刚结束），请重试", 409, "steer_failed")
                    raise
                self._active_turns[tid] = active_turn_id
                self._invalidate_catalog()
                return {"action": "steered", "thread_id": tid, "turn_id": active_turn_id}
            if status_kind == "active":
                raise BridgeError("任务运行中但暂时无法确认当前轮次，请稍后重试", 409, "active_unknown")
            if status_kind == "notLoaded":
                await self._call("thread/resume", {"threadId": tid, "excludeTurns": True}, timeout=30)
            turn_params = {"threadId": tid, "input": input_items}
            if model_value:
                turn_params["model"] = model_value
            if effort_value:
                turn_params["effort"] = effort_value
            turn = await self._call("turn/start", turn_params, timeout=30)
            turn_id = ((turn or {}).get("turn") or {}).get("id") if isinstance(turn, dict) else None
            if turn_id:
                self._active_turns[tid] = turn_id
            self._invalidate_catalog()
            return {"action": "started", "thread_id": tid, "turn_id": turn_id}

    async def interrupt(self, tid: str) -> dict:
        tid = validate_thread_id(tid)
        async with self._lock_for(tid):
            active_id = None
            try:
                page = await self._turns_page(tid, limit=5, view="summary")
                for turn in page.get("data") or []:
                    if turn.get("status") == "inProgress":
                        active_id = turn.get("id")
                        break
            except BridgeError:
                pass
            if not active_id:
                active_id = self._active_turns.get(tid)
            if not active_id:
                return {"interrupted": False}
            await self._call("turn/interrupt", {"threadId": tid, "turnId": active_id}, timeout=20)
            return {"interrupted": True, "turn_id": active_id}

    async def rename(self, tid: str, name: str) -> dict:
        tid = validate_thread_id(tid)
        value = " ".join(str(name or "").split())[:120]
        if not value:
            raise BridgeError("名称不能为空", 400, "empty_name")
        await self._call("thread/name/set", {"threadId": tid, "name": value}, timeout=20)
        self._invalidate_catalog()
        self._publish({"type": "thread.name", "thread_id": tid, "name": value})
        return {"ok": True, "name": value}

    async def delete_thread(self, tid: str) -> dict:
        tid = validate_thread_id(tid)
        async with self._lock_for(tid):
            try:
                await self._call("thread/delete", {"threadId": tid}, timeout=30)
            except BridgeError as error:
                if error.code == "app_server_rejected":
                    raise BridgeError("未找到该对话（可能已删除）", 404, "thread_not_found")
                raise
            self._active_turns.pop(tid, None)
            self._approvals.pop(tid, None)
            self._invalidate_catalog()
            self._publish({"type": "thread.removed", "thread_id": tid})
            return {"ok": True, "thread_id": tid}

    @staticmethod
    def _derive_title(text: str) -> str:
        value = " ".join((text or "").split())
        return value[:28]

    async def _auto_name(self, tid: str, title: str) -> None:
        try:
            await self.client.call("thread/name/set", {"threadId": tid, "name": title}, timeout=15)
            self._invalidate_catalog()
            self._publish({"type": "thread.name", "thread_id": tid, "name": title})
        except Exception:  # noqa: BLE001 - naming failure never blocks the turn
            pass

    # -- completion notifications & background monitor -------------------
    async def _notify_terminal(self, tid: str | None, turn_raw: dict) -> None:
        if not tid or not isinstance(turn_raw, dict):
            return
        turn_id = turn_raw.get("id") or ""
        status = turn_raw.get("status")
        if not turn_id or status not in TERMINAL:
            return
        key = f"{tid}:{turn_id}"
        if key in self._notified_memory:
            return
        try:
            fresh = await asyncio.to_thread(self.store.remember_notified, key)
        except Exception:  # noqa: BLE001
            fresh = True
        self._notified_memory.add(key)
        if not fresh:
            return
        name = ""
        cwd = ""
        try:
            thread = await self._get_thread_row(tid)
            summary = thread_summary(thread)
            name = summary["title"]
            cwd = summary["cwd"]
        except Exception:  # noqa: BLE001
            pass
        project = Path(cwd).name if cwd else ""
        prefix = {"failed": "⚠️ ", "interrupted": "⏸️ "}.get(status, "")
        breadcrumb = " › ".join(part for part in (project, name or "新对话") if part)
        title = f"{prefix}{breadcrumb}" if breadcrumb else f"{prefix}PocketDex"
        answer = turn_final_text(turn_raw)
        if not answer:
            answer = turn_error_text(turn_raw) or ("任务已中断" if status == "interrupted" else "（无文本输出）")
        body = strip_markdown(answer, self.config.notify_excerpt)
        base = self.config.public_url.rstrip("/") if self.config.public_url else ""
        link = f"{base}/#/chat?id={tid}"
        event = {
            "type": "notify",
            "thread_id": tid,
            "turn_id": turn_id,
            "status": status,
            "title": title,
            "project": project,
            "thread_title": name or "新对话",
            "body": body,
            "url": link,
        }
        self._publish(event)
        tags = ["white_check_mark"] if status == "completed" else (["warning"] if status == "failed" else ["pause_button"])
        try:
            await self.notifier.send(title, body, url=link if base else f"/#/chat?id={tid}", tags=tags)
        except Exception:  # noqa: BLE001
            log.exception("notification send failed")

    async def _monitor_loop(self) -> None:
        while not self._closed:
            try:
                if self.client.connected:
                    if not self._monitor_baseline_done:
                        await self._baseline_terminal_turns()
                        self._monitor_baseline_done = True
                    else:
                        await self._poll_once()
                else:
                    self._monitor_baseline_done = False
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001
                log.debug("monitor iteration failed: %s", error)
            try:
                await asyncio.sleep(self.config.poll_interval)
            except asyncio.CancelledError:
                raise

    async def _baseline_terminal_turns(self) -> None:
        try:
            rows = await self._catalog_raw(force=True)
        except BridgeError:
            return
        keys: list[str] = []
        for row in rows:
            tid = row.get("id")
            if not tid:
                continue
            try:
                page = await self._turns_page(tid, limit=1, view="summary")
            except BridgeError:
                continue
            latest = (page.get("data") or [None])[0]
            if not latest:
                continue
            if latest.get("status") == "inProgress":
                self._active_turns[tid] = latest.get("id")
                continue
            if latest.get("status") in TERMINAL:
                stamp = latest.get("completedAt") or latest.get("startedAt") or 0
                if stamp and stamp > 1e11:  # app-server reports turn timestamps in ms
                    stamp = stamp / 1000.0
                if not stamp or stamp <= self._started_at:
                    key = f"{tid}:{latest.get('id')}"
                    keys.append(key)
                    self._notified_memory.add(key)
            self._poll_cache[tid] = row.get("updatedAt") or 0

        if keys:
            def mutate(data):
                notified = data.setdefault("notified", [])
                known = set(notified)
                for key in keys:
                    if key not in known:
                        notified.append(key)
                        known.add(key)

            try:
                await asyncio.to_thread(self.store.mutate, mutate)
            except Exception:  # noqa: BLE001
                pass

    async def _poll_once(self) -> None:
        try:
            rows = await self._catalog_raw(force=True)
        except BridgeError:
            return
        for row in rows:
            tid = row.get("id")
            if not tid:
                continue
            updated = row.get("updatedAt") or 0
            if self._poll_cache.get(tid) == updated:
                continue
            self._poll_cache[tid] = updated
            if optional_directory(row.get("cwd")) is None:
                continue
            self._publish({"type": "thread.updated", "thread": thread_summary(row)})
            try:
                page = await self._turns_page(tid, limit=1, view="summary")
            except BridgeError:
                continue
            latest = (page.get("data") or [None])[0]
            if not latest:
                continue
            status = latest.get("status")
            if status == "inProgress":
                self._active_turns[tid] = latest.get("id")
                continue
            self._active_turns.pop(tid, None)
            if status not in TERMINAL:
                continue
            key = f"{tid}:{latest.get('id')}"
            if key in self._notified_memory:
                continue
            if await asyncio.to_thread(self.store.is_notified, key):
                self._notified_memory.add(key)
                continue
            try:
                full_page = await self._turns_page(tid, limit=1, view="full")
                full_turn = (full_page.get("data") or [latest])[0]
            except BridgeError:
                full_turn = latest
            self._publish({"type": "turn.completed", "thread_id": tid,
                           "turn": normalize_turn(full_turn, self.assets)})
            await self._notify_terminal(tid, full_turn)

    # -- status ----------------------------------------------------------
    def status(self) -> dict:
        return {
            "version": VERSION,
            "app_server": {
                "connected": bool(self.client.connected),
                "last_error": (self.client.last_error or "")[:240],
            },
            "active_turns": len(self._active_turns),
            "subscribers": self.bus.subscriber_count(),
        }