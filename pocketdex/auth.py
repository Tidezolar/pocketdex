"""Single-user pairing codes, device tokens, signatures and rate limits."""
from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import hmac
import secrets
import time

PAIR_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PAIR_CODE_LENGTH = 8
TOKEN_PREFIX = "pd_"
MAX_PAIR_TTL = 30 * 60
DEFAULT_PAIR_TTL = 10 * 60


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_pair_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch in PAIR_ALPHABET)


def create_pair_code(store, ttl: float = DEFAULT_PAIR_TTL, note: str = "") -> dict:
    ttl = max(30.0, min(float(ttl), MAX_PAIR_TTL))
    code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(PAIR_CODE_LENGTH))
    now = time.time()
    expires_at = now + ttl

    def mutate(data):
        cutoff = now - 3600
        data["pair_codes"] = [
            entry for entry in data.get("pair_codes", [])
            if entry.get("expires_at", 0) > cutoff or entry.get("used_at")
        ][-20:]
        data["pair_codes"].append({
            "hash": _sha256(code),
            "created_at": now,
            "expires_at": expires_at,
            "used_at": None,
            "note": note[:64],
        })

    store.mutate(mutate)
    return {"code": code, "expires_at": expires_at, "ttl": ttl}


def consume_pair_code(store, code: str, device_name: str = "") -> dict | None:
    normalized = normalize_pair_code(code)
    if len(normalized) != PAIR_CODE_LENGTH:
        return None
    digest = _sha256(normalized)
    now = time.time()

    def mutate(data):
        for entry in data.get("pair_codes", []):
            if not hmac.compare_digest(entry.get("hash", ""), digest):
                continue
            if entry.get("used_at") or entry.get("expires_at", 0) < now:
                return None
            entry["used_at"] = now
            device_id = secrets.token_hex(6)
            secret = secrets.token_urlsafe(32)
            name = (device_name or "").strip()[:64] or "未命名设备"
            data.setdefault("devices", []).append({
                "id": device_id,
                "name": name,
                "token_hash": _sha256(secret),
                "created_at": now,
                "last_seen_at": now,
                "revoked_at": None,
            })
            return {
                "device_id": device_id,
                "name": name,
                "token": f"{TOKEN_PREFIX}{device_id}.{secret}",
            }
        return None

    return store.mutate(mutate)


def parse_token(token: str) -> tuple[str, str] | None:
    if not token or not token.startswith(TOKEN_PREFIX) or "." not in token:
        return None
    device_id, _, secret = token[len(TOKEN_PREFIX):].partition(".")
    if not device_id or not secret or len(device_id) > 32 or len(secret) > 128:
        return None
    if any(ch not in "0123456789abcdef" for ch in device_id):
        return None
    return device_id, secret


def verify_token(store, token: str) -> dict | None:
    parsed = parse_token(token)
    if parsed is None:
        return None
    device_id, secret = parsed
    data = store.snapshot()
    for device in data.get("devices", []):
        if device.get("id") != device_id or device.get("revoked_at"):
            continue
        if hmac.compare_digest(device.get("token_hash", ""), _sha256(secret)):
            return {
                "id": device["id"],
                "name": device.get("name", ""),
                "created_at": device.get("created_at"),
                "last_seen_at": device.get("last_seen_at"),
            }
    return None


def revoke_device(store, device_id: str) -> bool:
    now = time.time()

    def mutate(data):
        changed = False
        for device in data.get("devices", []):
            if device.get("id") == device_id and not device.get("revoked_at"):
                device["revoked_at"] = now
                changed = True
        return changed

    return bool(store.mutate(mutate))


class AuthManager:
    """Token verification with throttled ``last_seen_at`` updates."""

    def __init__(self, store):
        self.store = store
        self._touched: dict[str, float] = {}

    def verify(self, token: str) -> dict | None:
        device = verify_token(self.store, token)
        if device is not None:
            self._touch(device["id"])
        return device

    def _touch(self, device_id: str) -> None:
        now = time.time()
        if now - self._touched.get(device_id, 0) < 60:
            return
        self._touched[device_id] = now

        def mutate(data):
            for device in data.get("devices", []):
                if device.get("id") == device_id and not device.get("revoked_at"):
                    device["last_seen_at"] = now

        try:
            self.store.mutate(mutate)
        except Exception:
            pass

    def list_devices(self) -> list[dict]:
        data = self.store.snapshot()
        return [
            {
                "id": device.get("id"),
                "name": device.get("name", ""),
                "created_at": device.get("created_at"),
                "last_seen_at": device.get("last_seen_at"),
                "revoked": bool(device.get("revoked_at")),
            }
            for device in data.get("devices", [])
        ]

    def revoke(self, device_id: str) -> bool:
        return revoke_device(self.store, device_id)


class RateLimiter:
    """Tiny in-memory sliding-window limiter (single-user instance)."""

    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        queue = self._hits[key]
        while queue and queue[0] <= now - window:
            queue.popleft()
        if len(queue) >= limit:
            return False
        queue.append(now)
        return True


def sign_value(secret_hex: str, purpose: str, value: str, length: int = 24) -> str:
    key = bytes.fromhex(secret_hex)
    return hmac.new(key, f"{purpose}:{value}".encode("utf-8"), hashlib.sha256).hexdigest()[:length]


def verify_signature(secret_hex: str, purpose: str, value: str, signature: str) -> bool:
    if not signature or not isinstance(signature, str) or len(signature) != 24:
        return False
    expected = sign_value(secret_hex, purpose, value, length=24)
    return hmac.compare_digest(expected, signature)