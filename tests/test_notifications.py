"""Notifications: markdown stripping, VAPID JWT, RFC 8291 encryption, ntfy + Web Push delivery."""
from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from pocketdex.config import Config
from pocketdex.notifications import (
    VAPID_SUBJECT,
    Notifier,
    b64url_decode,
    b64url_encode,
    encrypt_webpush,
    ensure_vapid,
    load_vapid_private_key,
    strip_markdown,
    vapid_authorization,
)
from pocketdex.store import Store


def make_ua_subscription(endpoint: str = "https://push.example.com/abc") -> tuple[dict, ec.EllipticCurvePrivateKey, bytes]:
    """Create a browser-side push subscription (P-256 key pair + 16-byte auth secret)."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_raw = private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    auth_secret = os.urandom(16)
    subscription = {
        "endpoint": endpoint,
        "keys": {"p256dh": b64url_encode(public_raw), "auth": b64url_encode(auth_secret)},
    }
    return subscription, private_key, auth_secret


class StripMarkdownTests(unittest.TestCase):
    def test_strips_markup_and_truncates(self):
        text = (
            "## 标题\n\n"
            "这是 **粗体** 和 [链接](https://example.com) 以及 `inline`。\n\n"
            "```python\nprint('hello')\n```\n\n"
            "- 第一项\n- 第二项\n\n"
            "![图片](https://example.com/a.png)\n\n"
            "> 引用\n" + "很长" * 200
        )
        stripped = strip_markdown(text, limit=60)
        self.assertLessEqual(len(stripped), 60)
        self.assertTrue(stripped.endswith("…"))
        self.assertNotIn("**", stripped)
        self.assertNotIn("```", stripped)
        self.assertNotIn("https://example.com", stripped)
        self.assertIn("代码", stripped)
        self.assertIn("标题", stripped)
        short = strip_markdown("# A\n\n- B **bold**", 100)
        self.assertEqual(short, "A B bold")


class VapidTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "state")

    def test_ensure_vapid_is_stable(self):
        first = ensure_vapid(self.store)
        second = ensure_vapid(self.store)
        self.assertEqual(first["public_key"], second["public_key"])
        self.assertEqual(len(b64url_decode(first["public_key"])), 65)
        self.assertEqual(b64url_decode(first["public_key"])[0], 0x04)
        self.assertEqual(ensure_vapid(Store(Path(self.tmp.name) / "state"))["public_key"], first["public_key"])

    def test_vapid_authorization_signature_and_claims(self):
        vapid = ensure_vapid(self.store)
        header_value = vapid_authorization(vapid, "https://fcm.googleapis.com/fcm/send/xyz", now=1_700_000_000)
        self.assertTrue(header_value.startswith("vapid t="))
        self.assertIn(", k=", header_value)
        token = header_value[len("vapid t="):].split(", k=")[0]
        self.assertEqual(header_value.split(", k=")[1], vapid["public_key"])
        header_b64, claims_b64, sig_b64 = token.split(".")
        header = json.loads(b64url_decode(header_b64))
        claims = json.loads(b64url_decode(claims_b64))
        self.assertEqual(header["alg"], "ES256")
        self.assertEqual(claims["aud"], "https://fcm.googleapis.com")
        self.assertEqual(claims["sub"], VAPID_SUBJECT)
        self.assertEqual(claims["exp"], 1_700_000_000 + 12 * 3600)
        # Verify the ES256 signature with the public key embedded in `k`.
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64url_decode(vapid["public_key"]))
        raw_sig = b64url_decode(sig_b64)
        self.assertEqual(len(raw_sig), 64)
        der_sig = encode_dss_signature(
            int.from_bytes(raw_sig[:32], "big"), int.from_bytes(raw_sig[32:], "big")
        )
        public_key.verify(der_sig, f"{header_b64}.{claims_b64}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
        # Different endpoint origin -> different aud.
        other = vapid_authorization(vapid, "https://updates.push.services.mozilla.com/wpush/v2/x", now=1_700_000_000)
        other_claims = json.loads(b64url_decode(other[len("vapid t="):].split(".")[1]))
        self.assertEqual(other_claims["aud"], "https://updates.push.services.mozilla.com")
        with self.assertRaises(ValueError):
            vapid_authorization(vapid, "ftp://bad")


class WebPushEncryptionTests(unittest.TestCase):
    def test_rfc8291_roundtrip_decrypts_with_ua_private_key(self):
        subscription, ua_private, auth_secret = make_ua_subscription()
        payload = json.dumps({"title": "项目 › 对话", "body": "完成", "url": "/#/chat?id=x"}, ensure_ascii=False).encode("utf-8")
        body = encrypt_webpush(subscription, payload)
        # Header: salt(16) | rs(4) | idlen(1) | keyid(65) | ciphertext
        salt = body[:16]
        record_size = int.from_bytes(body[16:20], "big")
        idlen = body[20]
        as_public_bytes = body[21:21 + idlen]
        ciphertext = body[21 + idlen:]
        self.assertEqual(record_size, 4096)
        self.assertEqual(idlen, 65)
        self.assertEqual(as_public_bytes[0], 0x04)

        ua_public_bytes = ua_private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        as_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public_bytes)
        ecdh_secret = ua_private.exchange(ec.ECDH(), as_public)
        info = b"WebPush: info\x00" + ua_public_bytes + as_public_bytes
        ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth_secret, info=info).derive(ecdh_secret)
        cek = HKDF(algorithm=hashes.SHA256(), length=16, salt=salt,
                   info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
        nonce = HKDF(algorithm=hashes.SHA256(), length=12, salt=salt,
                     info=b"Content-Encoding: nonce\x00").derive(ikm)
        plaintext = AESGCM(cek).decrypt(nonce, ciphertext, b"")
        self.assertEqual(plaintext[-1], 2)
        self.assertEqual(plaintext[:-1], payload)
        # Two encryptions of the same payload use fresh salts / ephemeral keys.
        self.assertNotEqual(encrypt_webpush(subscription, payload), body)

    def test_oversized_payload_rejected(self):
        subscription, _, _ = make_ua_subscription()
        with self.assertRaises(ValueError):
            encrypt_webpush(subscription, b"x" * 5000)


class NotifierDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state"
        self.store = Store(self.state)
        self.received: list[dict] = []
        self.push_status = 201
        self.push_bodies: list[bytes] = []
        self.push_headers: list[dict] = []

        async def ntfy_handler(request: web.Request):
            body = await request.json()
            self.received.append({"json": body, "auth": request.headers.get("Authorization", "")})
            return web.json_response({"ok": True})

        async def push_handler(request: web.Request):
            self.push_headers.append(dict(request.headers))
            self.push_bodies.append(await request.read())
            return web.Response(status=self.push_status)

        app = web.Application()
        app.router.add_post("/", ntfy_handler)
        app.router.add_post("/push", push_handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.base = str(self.server.make_url("")).rstrip("/")

    async def asyncTearDown(self):
        await self.server.close()
        self.tmp.cleanup()

    def _config(self):
        return Config(state_dir=str(self.state), public_url="https://pdex.example.com")

    def _enable_ntfy(self, topic="pdex-topic", token="secret-token"):
        def mutate(data):
            ntfy = data["settings"]["ntfy"]
            ntfy.update({"enabled": True, "url": self.base, "topic": topic, "token": token})
        self.store.mutate(mutate)

    async def test_ntfy_payload_and_auth_header(self):
        self._enable_ntfy()
        notifier = Notifier(self.store, self._config())
        try:
            result = await notifier.send(
                "proj › 标题", "任务输出摘要", url="https://pdex.example.com/#/chat?id=thr_1",
                tags=["white_check_mark"], priority=4,
            )
            self.assertEqual(result["ntfy"], "ok")
            self.assertEqual(len(self.received), 1)
            sent = self.received[0]
            self.assertEqual(sent["auth"], "Bearer secret-token")
            self.assertEqual(sent["json"]["topic"], "pdex-topic")
            self.assertEqual(sent["json"]["title"], "proj › 标题")
            self.assertEqual(sent["json"]["message"], "任务输出摘要")
            self.assertEqual(sent["json"]["click"], "https://pdex.example.com/#/chat?id=thr_1")
            self.assertEqual(sent["json"]["tags"], ["white_check_mark"])
            self.assertEqual(sent["json"]["priority"], 4)
            status = notifier.status()
            self.assertTrue(status["ntfy"]["enabled"])
            self.assertTrue(status["ntfy"]["has_token"])
            self.assertTrue(status["webpush"]["supported"])
        finally:
            await notifier.close()

    async def test_ntfy_skipped_when_disabled(self):
        notifier = Notifier(self.store, self._config())
        try:
            result = await notifier.send("t", "b")
            self.assertEqual(result["ntfy"], "skipped")
            self.assertEqual(self.received, [])
        finally:
            await notifier.close()

    async def test_webpush_delivery_and_expired_cleanup(self):
        subscription, ua_private, auth_secret = make_ua_subscription(endpoint=f"{self.base}/push")
        self.store.mutate(lambda data: data["push_subscriptions"].append(subscription))
        notifier = Notifier(self.store, self._config())
        try:
            result = await notifier.send("T", "B", url="https://pdex.example.com/#/chat?id=thr_1")
            self.assertEqual(result["webpush"], "ok")
            self.assertEqual(len(self.push_bodies), 1)
            headers = {key.lower(): value for key, value in self.push_headers[0].items()}
            self.assertEqual(headers["content-encoding"], "aes128gcm")
            self.assertTrue(headers["authorization"].startswith("vapid t="))
            self.assertEqual(headers["ttl"], "86400")
            self.assertIn("urgency", headers)
            # Decrypt what the server sent using the browser-side private key.
            body = self.push_bodies[0]
            salt, record_size = body[:16], int.from_bytes(body[16:20], "big")
            idlen = body[20]
            as_public_bytes, ciphertext = body[21:21 + idlen], body[21 + idlen:]
            ua_public_bytes = ua_private.public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
            )
            as_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public_bytes)
            ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth_secret,
                       info=b"WebPush: info\x00" + ua_public_bytes + as_public_bytes).derive(ua_private.exchange(ec.ECDH(), as_public))
            cek = HKDF(algorithm=hashes.SHA256(), length=16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
            nonce = HKDF(algorithm=hashes.SHA256(), length=12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
            payload = json.loads(AESGCM(cek).decrypt(nonce, ciphertext, b"")[:-1])
            self.assertEqual(payload["title"], "T")
            self.assertEqual(payload["body"], "B")
            self.assertEqual(payload["url"], "https://pdex.example.com/#/chat?id=thr_1")
            self.assertEqual(payload["icon"], "/static/icons/icon-192.png")

            # Endpoint gone (404/410) -> subscription is dropped automatically.
            self.push_status = 410
            second = await notifier.send("T2", "B2")
            self.assertIn("error", second["webpush"])
            remaining = self.store.snapshot()["push_subscriptions"]
            self.assertEqual(remaining, [])
        finally:
            await notifier.close()

    async def test_notifier_test_endpoint(self):
        self._enable_ntfy()
        notifier = Notifier(self.store, self._config())
        try:
            result = await notifier.test()
            self.assertEqual(result["ntfy"], "ok")
            self.assertEqual(len(self.received), 1)
            self.assertIn("PocketDex", self.received[0]["json"]["title"])
        finally:
            await notifier.close()


if __name__ == "__main__":
    unittest.main()