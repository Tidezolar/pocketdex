"""Convert Codex app-server thread/turn/item payloads into client messages.

The phone should not need to understand app-server internals: turns are
flattened into small typed item objects that map 1:1 to UI blocks.
"""
from __future__ import annotations

from pathlib import Path

MAX_COMMAND_OUTPUT = 12000
MAX_FILE_DIFF = 4000
MAX_TOOL_DETAIL = 1200


def _clip(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（已截断，共 {len(text)} 字）"


def _one_line(text: str, limit: int) -> str:
    value = " ".join((text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _timestamp(value):
    if isinstance(value, (int, float)) and value > 0:
        return value
    return None


def thread_status(row: dict) -> tuple[str, list]:
    status = row.get("status")
    if isinstance(status, dict):
        kind = status.get("type") or "unknown"
        flags = status.get("activeFlags") or []
        return str(kind), [str(flag) for flag in flags if isinstance(flag, str)]
    return "unknown", []


UPLOAD_REF_PREFIXES = ("@.podex/uploads/", "@.pocketdex/uploads/")


def _preview_text(value: str, limit: int) -> str:
    text = str(value or "")
    marker = "[已上传附件，请直接读取]"
    idx = text.rfind(marker)
    if idx != -1:
        tail = text[idx + len(marker):].strip()
        lines = [line for line in tail.splitlines() if line.strip()]
        if lines and all(any(line.startswith(prefix) for prefix in UPLOAD_REF_PREFIXES) for line in lines):
            text = text[:idx]
    return _one_line(text, limit)


def thread_summary(row: dict) -> dict:
    kind, flags = thread_status(row)
    cwd = row.get("cwd") or ""
    try:
        project = Path(cwd).name if cwd else ""
    except (TypeError, ValueError):
        project = ""
    return {
        "id": row.get("id") or "",
        "title": str(row.get("name") or "").strip() or "新对话",
        "preview": _preview_text(str(row.get("preview") or ""), 160),
        "cwd": cwd,
        "project": project,
        "status": kind,
        "active_flags": flags,
        "active": kind == "active",
        "created_at": row.get("createdAt"),
        "updated_at": row.get("updatedAt"),
        "recency_at": row.get("recencyAt") if row.get("recencyAt") is not None else row.get("updatedAt"),
        "model": row.get("model"),
        "source": row.get("source") if isinstance(row.get("source"), str) else None,
        "ephemeral": bool(row.get("ephemeral")),
    }


def normalize_image_url(value, assets):
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    lowered = value.lower()
    if lowered.startswith(("http://", "https://", "data:image/")):
        return value
    if assets is not None:
        return assets.local_image_url(value)
    return None


def normalize_item(item: dict, assets=None, *, lite: bool = False) -> dict | None:
    if not isinstance(item, dict):
        return None
    kind = item.get("type")
    item_id = item.get("id")
    at_ms = _timestamp(item.get("startedAtMs"))

    if kind == "userMessage":
        texts: list[str] = []
        images: list[str] = []
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type")
            if part_type == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            elif part_type == "localImage":
                url = normalize_image_url(part.get("path"), assets)
                if url:
                    images.append(url)
            elif part_type == "image":
                url = normalize_image_url(part.get("url"), assets)
                if url:
                    images.append(url)
        text = "\n".join(texts).strip()
        if not text and not images:
            return None
        return {"type": "user", "id": item_id, "text": text, "images": images, "at_ms": at_ms}

    if kind == "agentMessage":
        text = item.get("text") if isinstance(item.get("text"), str) else ""
        if assets is not None:
            text = assets.rewrite_markdown_images(text)
        return {
            "type": "assistant",
            "id": item_id,
            "text": text,
            "phase": item.get("phase") if isinstance(item.get("phase"), str) else None,
            "at_ms": at_ms,
        }

    if kind == "reasoning":
        summary = [str(part) for part in (item.get("summary") or []) if isinstance(part, str) and part.strip()]
        content = [str(part) for part in (item.get("content") or []) if isinstance(part, str) and part.strip()]
        if not summary and not content:
            return None
        text = "" if lite else "\n\n".join(content)
        return {"type": "reasoning", "id": item_id, "summary": summary, "text": text, "at_ms": at_ms}

    if kind == "commandExecution":
        raw_output = item.get("aggregatedOutput")
        raw_output = raw_output if isinstance(raw_output, str) else ""
        truncated = len(raw_output) > MAX_COMMAND_OUTPUT
        output = _clip(raw_output, MAX_COMMAND_OUTPUT) if truncated else raw_output
        free_form = {
            "type": "command",
            "id": item_id,
            "command": item.get("command") if isinstance(item.get("command"), str) else "",
            "cwd": item.get("cwd") if isinstance(item.get("cwd"), str) else "",
            "status": item.get("status") or "",
            "exit_code": item.get("exitCode") if isinstance(item.get("exitCode"), int) else None,
            "duration_ms": item.get("durationMs") if isinstance(item.get("durationMs"), (int, float)) else None,
            "output": output,
            "truncated": truncated,
            "at_ms": at_ms,
        }
        if lite and raw_output and free_form["status"] != "inProgress":
            free_form["output"] = ""
            free_form["output_deferred"] = True
        return free_form

    if kind == "fileChange":
        changes = []
        for change in item.get("changes") or []:
            if not isinstance(change, dict):
                continue
            change_kind = change.get("kind")
            if isinstance(change_kind, dict):
                change_kind = change_kind.get("type")
            diff = change.get("diff")
            diff = diff if isinstance(diff, str) else ""
            if len(diff) > MAX_FILE_DIFF:
                diff = _clip(diff, MAX_FILE_DIFF)
            changes.append({
                "path": str(change.get("path") or ""),
                "kind": str(change_kind or "update"),
                "diff": diff,
            })
        return {"type": "file_change", "id": item_id, "status": item.get("status") or "", "changes": changes, "at_ms": at_ms}

    if kind == "mcpToolCall":
        detail = item.get("arguments")
        detail_text = ""
        if detail is not None:
            try:
                import json
                detail_text = _clip(json.dumps(detail, ensure_ascii=False), MAX_TOOL_DETAIL)
            except (TypeError, ValueError):
                detail_text = _clip(str(detail), MAX_TOOL_DETAIL)
        error = item.get("error")
        return {
            "type": "tool",
            "id": item_id,
            "name": f"{item.get('server') or 'mcp'}.{item.get('tool') or 'tool'}",
            "status": item.get("status") or "",
            "detail": detail_text,
            "error": (error.get("message") if isinstance(error, dict) else None) or None,
            "at_ms": at_ms,
        }

    if kind == "dynamicToolCall":
        return {
            "type": "tool",
            "id": item_id,
            "name": str(item.get("tool") or "tool"),
            "status": item.get("status") or "",
            "detail": "",
            "error": None,
            "at_ms": at_ms,
        }

    if kind == "collabAgentToolCall":
        return {
            "type": "tool",
            "id": item_id,
            "name": f"agent.{item.get('tool') or 'call'}",
            "status": item.get("status") or "",
            "detail": _one_line(str(item.get("prompt") or ""), 300),
            "error": None,
            "at_ms": at_ms,
        }

    if kind == "webSearch":
        action = item.get("action")
        url = action.get("url") if isinstance(action, dict) and action.get("type") == "openPage" else None
        return {
            "type": "web_search",
            "id": item_id,
            "query": str(item.get("query") or url or ""),
            "url": url if isinstance(url, str) else None,
            "status": "completed",
            "at_ms": at_ms,
        }

    if kind == "imageGeneration":
        saved = item.get("savedPath")
        return {
            "type": "image",
            "id": item_id,
            "url": normalize_image_url(saved, assets) if saved else None,
            "status": item.get("status") or "",
            "alt": _one_line(str(item.get("revisedPrompt") or "生成的图片"), 120),
            "at_ms": at_ms,
        }

    if kind == "imageView":
        return {
            "type": "image",
            "id": item_id,
            "url": normalize_image_url(item.get("path"), assets),
            "status": "completed",
            "alt": "查看的图片",
            "at_ms": at_ms,
        }

    if kind == "plan":
        return {"type": "plan", "id": item_id, "text": str(item.get("text") or ""), "at_ms": at_ms}

    if kind == "contextCompaction":
        return {"type": "note", "id": item_id, "text": "上下文已压缩", "at_ms": at_ms}

    if kind in ("enteredReviewMode", "exitedReviewMode"):
        label = "进入审查模式" if kind == "enteredReviewMode" else "退出审查模式"
        return {"type": "note", "id": item_id, "text": label, "at_ms": at_ms}

    if kind == "subAgentActivity":
        return {"type": "note", "id": item_id, "text": f"子代理活动：{item.get('kind') or ''}", "at_ms": at_ms}

    # hookPrompt, functionCallOutput, sleep and unknown future items are ignored.
    return None


def normalize_turn(turn: dict, assets=None, *, lite: bool = False) -> dict:
    if not isinstance(turn, dict):
        turn = {}
    items = []
    for raw in turn.get("items") or []:
        normalized = normalize_item(raw, assets, lite=lite)
        if normalized is not None:
            items.append(normalized)
    error = turn.get("error")
    if isinstance(error, dict):
        error_message = error.get("message") or None
    elif error:
        error_message = str(error)
    else:
        error_message = None
    return {
        "id": turn.get("id"),
        "status": turn.get("status") or "unknown",
        "error": error_message,
        "started_at": _timestamp(turn.get("startedAt")),
        "completed_at": _timestamp(turn.get("completedAt")),
        "duration_ms": turn.get("durationMs") if isinstance(turn.get("durationMs"), (int, float)) else None,
        "items": items,
    }


def turn_final_text(turn: dict) -> str:
    """Extract the final assistant answer from a raw or normalized turn."""
    texts: list[str] = []
    for item in turn.get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") in ("agentMessage", "assistant"):
            phase = item.get("phase")
            text = item.get("text")
            if isinstance(text, str) and text.strip() and phase in (None, "final_answer"):
                texts.append(text)
    if not texts:
        for item in turn.get("items") or []:
            if isinstance(item, dict) and item.get("type") in ("agentMessage", "assistant"):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    texts.append(text)
    return "\n\n".join(texts)


def turn_error_text(turn: dict) -> str:
    error = turn.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or "")
    if error:
        return str(error)
    return ""