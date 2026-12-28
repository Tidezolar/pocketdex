"""Task-completion notifications: Web Push (VAPID, RFC 8291) + ntfy.

Both channels are optional and best effort.  In-app notifications always flow
over the WebSocket; these channels are for when the phone screen is off.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

log = logging.getLogger("pocketdex.notifications")

try:  # cryptography is present on the server (and in CI); keep import optional
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
except ImportError:  # pragma: no cover
    ec = None

VAPID_SUBJECT = "mailto:pocketdex@localhost"
WEBPUSH_TTL = 24 * 3600


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def strip_markdown(text: str, limit: int = 160) -> str:
    value = text or ""
    value = re.sub(r"```.*?```", " [代码] ", value, flags=re.S)
    value = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"^\s{0,3}#{1,6}\s*", "", value, flags=re.M)
    value = re.sub(r"^\s{0,3}[-*+]\s+", "", value, flags=re.M)
    value = re.sub(r"^\s{0,3}\d+\.\s+", "", value, flags=re.M)
    value = re.sub(r"^\s*>\s?", "", value, flags=re.M)
    value = re.sub(r"[*_`~|]+", "", value)
    value = re.sub(r"-{3,}", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


# -- Web Push -------------------------------------------------------------

def ensure_vapid(store) -> dict:
    """Return ``{"private_key": der_b64, "public_key": raw_b64}``, generating once."""
    data = store.snapshot()
    vapid = data.get("vapid")
    if isinstance(vapid, dict) and vapid.get("private_key") and vapid.get("public_key"):
        return vapid
    if ec is None:
        raise RuntimeError("cryptography is not installed")

    def mutate(payload):
        existing = payload.get("vapid")
        if isinstance(existing, dict) and existing.get("private_key"):
            return existing
        private_key = ec.generate_private_key(ec.SECP256R1())
        der = private_key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        public_raw = private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        entry = {
            "private_key": b64url_encode(der),
            "public_key": b64url_encode(public_raw),
            "created_at": int(time.time()),
        }
        payload["vapid"] = entry
        return entry

    return store.mutate(mutate)


def load_vapid_private_key(vapid: dict):
    der = b64url_decode(vapid["private_key"])
    return serialization.load_der_private_key(der, password=None)


def vapid_authorization(vapid: dict, endpoint: str, now: float | None = None) -> str:
    parsed = urlsplit(endpoint)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("invalid push endpoint")
    audience = f"{parsed.scheme}://{parsed.netloc}"
    timestamp = int(now if now is not None else time.time())
    header = {"typ": "JWT", "alg": "ES256"}
    claims = {"aud": audience, "exp": timestamp + 12 * 3600, "sub": VAPID_SUBJECT}
    signing_input = (
        b64url_encode(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + b64url_encode(json.dumps(claims, separators=(",", ":")).encode())
    )
    private_key = load_vapid_private_key(vapid)
    der_signature = private_key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r_value, s_value = decode_dss_signature(der_signature)
    raw_signature = r_value.to_bytes(32, "big") + s_value.to_bytes(32, "big")
    token = signing_input + "." + b64url_encode(raw_signature)
    return f"vapid t={token}, k={vapid['public_key']}"


def encrypt_webpush(subscription: dict, payload: bytes, *, record_size: int = 4096) -> bytes:
    """RFC 8291 / RFC 8188 aes128gcm single-record encryption."""
    keys = subscription.get("keys") or {}
    ua_public_bytes = b64url_decode(keys["p256dh"])
    auth_secret = b64url_decode(keys["auth"])
    ua_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public_bytes)
    as_private = ec.generate_private_key(ec.SECP256R1())
    as_public_bytes = as_private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    ecdh_secret = as_private.exchange(ec.ECDH(), ua_public)
    info = b"WebPush: info\x00" + ua_public_bytes + as_public_bytes
    ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth_secret, info=info).derive(ecdh_secret)
    salt = os.urandom(16)
    cek = HKDF(algorithm=hashes.SHA256(), length=16, salt=salt,
               info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(algorithm=hashes.SHA256(), length=12, salt=salt,
                 info=b"Content-Encoding: nonce\x00").derive(ikm)
    max_chunk = record_size - 17  # 16-byte GCM tag + 1 byte padding delimiter
    if len(payload) + 1 > max_chunk:
        raise ValueError("payload too large for a single Web Push record")
    plaintext = payload + b"\x02"
    ciphertext = AESGCM(cek).encrypt(nonce, plaintext, b"")
    header = salt + record_size.to_bytes(4, "big") + bytes([len(as_public_bytes)]) + as_public_bytes
    return header + ciphertext


# -- notifier -------------------------------------------------------------

class Notifier:
    def __init__(self, store, config):
        self.store = store
        self.config = config
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            import aiohttp
            timeout = aiohttp.ClientTimeout(total=10)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # -- status ----------------------------------------------------------
    def status(self) -> dict:
        data = self.store.snapshot()
        settings = data.get("settings", {})
        ntfy = settings.get("ntfy", {})
        webpush_settings = settings.get("webpush", {})
        vapid = data.get("vapid") or {}
        return {
            "webpush": {
                "enabled": bool(webpush_settings.get("enabled", True)),
                "supported": ec is not None,
                "public_key": vapid.get("public_key") or "",
                "subscriptions": len(data.get("push_subscriptions", [])),
            },
            "ntfy": {
                "enabled": bool(ntfy.get("enabled")),
                "url": ntfy.get("url") or "",
                "topic": ntfy.get("topic") or "",
                "has_token": bool(ntfy.get("token")),
            },
            "public_url": self.config.public_url or "",
        }

    def webpush_public_key(self) -> str:
        return ensure_vapid(self.store)["public_key"]

    def ntfy_configured(self) -> bool:
        settings = self.store.snapshot().get("settings", {}).get("ntfy", {})
        return bool(settings.get("enabled") and settings.get("url") and settings.get("topic"))

    # -- sending ---------------------------------------------------------
    async def send(self, title: str, body: str, *, url: str = "", tags: list[str] | None = None,
                   priority: int = 3) -> dict:
        results = {"ntfy": "skipped", "webpush": "skipped"}
        if self.ntfy_configured():
            results["ntfy"] = await self._send_ntfy(title, body, url=url, tags=tags or [], priority=priority)
        if ec is not None and self.store.snapshot().get("settings", {}).get("webpush", {}).get("enabled", True):
            results["webpush"] = await self._send_webpush(title, body, url=url)
        return results

    async def _send_ntfy(self, title: str, body: str, *, url: str, tags: list[str], priority: int) -> str:
        ntfy = self.store.snapshot().get("settings", {}).get("ntfy", {})
        base_url = str(ntfy.get("url") or "").strip().rstrip("/")
        topic = str(ntfy.get("topic") or "").strip()
        if not base_url or not topic or not base_url.lower().startswith(("http://", "https://")):
            return "error: ntfy 配置不完整"
        payload = {
            "topic": topic,
            "title": title[:120],
            "message": body[:1000],
            "priority": int(priority),
            "tags": tags or [],
        }
        if url:
            payload["click"] = url
        headers = {}
        token = str(ntfy.get("token") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            session = await self._get_session()
            async with session.post(base_url, json=payload, headers=headers) as response:
                if 200 <= response.status < 300:
                    return "ok"
                return f"error: HTTP {response.status}"
        except Exception as error:  # noqa: BLE001
            log.warning("ntfy send failed: %s", error)
            return f"error: {type(error).__name__}"

    async def _send_webpush(self, title: str, body: str, *, url: str) -> str:
        data = self.store.snapshot()
        subscriptions = data.get("push_subscriptions", [])
        if not subscriptions:
            return "skipped"
        try:
            vapid = ensure_vapid(self.store)
        except Exception as error:  # noqa: BLE001
            return f"error: {type(error).__name__}"
        payload = json.dumps({
            "title": title[:120],
            "body": body[:500],
            "url": url or "/",
            "tag": url or title,
            "icon": "/static/icons/icon-192.png",
            "time": int(time.time()),
        }, ensure_ascii=False).encode("utf-8")
        ok = 0
        errors = 0
        expired: list[str] = []
        session = await self._get_session()
        for subscription in subscriptions:
            endpoint = subscription.get("endpoint") if isinstance(subscription, dict) else None
            if not endpoint:
                continue
            try:
                authorization = vapid_authorization(vapid, endpoint)
                encrypted = encrypt_webpush(subscription, payload)
            except Exception as error:  # noqa: BLE001
                log.warning("webpush encryption failed: %s", error)
                errors += 1
                continue
            headers = {
                "Authorization": authorization,
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": str(WEBPUSH_TTL),
                "Urgency": "normal",
            }
            try:
                async with session.post(endpoint, data=encrypted, headers=headers) as response:
                    if 200 <= response.status < 300:
                        ok += 1
                    elif response.status in (404, 410):
                        expired.append(endpoint)
                    else:
                        errors += 1
                        log.warning("webpush endpoint HTTP %s", response.status)
            except Exception as error:  # noqa: BLE001
                errors += 1
                log.warning("webpush send failed: %s", error)
        if expired:
            def mutate(state):
                state["push_subscriptions"] = [
                    sub for sub in state.get("push_subscriptions", [])
                    if sub.get("endpoint") not in expired
                ]
            try:
                self.store.mutate(mutate)
            except Exception:
                pass
        if ok and not errors and not expired:
            return "ok"
        if ok:
            return f"partial: {ok} ok, {errors} failed, {len(expired)} expired"
        if errors or expired:
            return f"error: {errors} failed, {len(expired)} expired"
        return "skipped"

    async def test(self) -> dict:
        title = "PocketDex 测试通知"
        body = "通知通道工作正常。"
        return await self.send(title, body, url=self.config.public_url or "/", tags=["white_check_mark"])