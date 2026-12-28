"""Pairing codes, device tokens, signatures and the file-backed store."""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest

from pocketdex.auth import (
    PAIR_ALPHABET,
    AuthManager,
    RateLimiter,
    consume_pair_code,
    create_pair_code,
    normalize_pair_code,
    parse_token,
    revoke_device,
    sign_value,
    verify_signature,
    verify_token,
)
from pocketdex.store import Store


class AuthStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.store = Store(self.state)

    def test_store_initializes_state(self):
        data = self.store.snapshot()
        self.assertEqual(data["version"], 1)
        self.assertGreaterEqual(len(data["secret"]), 32)
        self.assertTrue(self.store.path.exists())
        self.assertEqual(data["settings"]["ntfy"]["url"], "https://ntfy.sh")
        self.assertTrue(data["settings"]["webpush"]["enabled"])

    def test_two_instances_share_state_like_cli_and_service(self):
        result = create_pair_code(self.store, ttl=600, note="cli")
        service_store = Store(self.state)
        consumed = consume_pair_code(service_store, result["code"], "iPhone")
        self.assertIsNotNone(consumed)
        self.assertTrue(consumed["token"].startswith("pd_"))
        # The CLI-side instance reloads from disk (mtime based invalidation).
        self.assertTrue(any(d["id"] == consumed["device_id"] for d in self.store.snapshot()["devices"]))

    def test_pair_code_single_use_and_normalization(self):
        code = create_pair_code(self.store, ttl=600)["code"]
        self.assertEqual(len(code), 8)
        self.assertTrue(all(ch in PAIR_ALPHABET for ch in code))
        self.assertIsNone(consume_pair_code(self.store, "WRONG123"))
        first = consume_pair_code(self.store, code, "  My Phone  ")
        self.assertEqual(first["name"], "My Phone")
        self.assertIsNone(consume_pair_code(self.store, code, "Again"))
        # Lowercase, spaces and punctuation are normalized.
        code2 = create_pair_code(self.store, ttl=600)["code"]
        weird = f" {code2[:4].lower()} {code2[4:].lower()}; "
        self.assertEqual(normalize_pair_code(weird), code2)
        self.assertIsNotNone(consume_pair_code(self.store, weird, ""))

    def test_pair_code_expiry(self):
        code = create_pair_code(self.store, ttl=30)["code"]

        def expire(data):
            for entry in data["pair_codes"]:
                entry["expires_at"] = time.time() - 5

        self.store.mutate(expire)
        self.assertIsNone(consume_pair_code(self.store, code, "late"))

    def test_pair_code_ttl_is_clamped(self):
        result = create_pair_code(self.store, ttl=99999)
        self.assertLessEqual(result["ttl"], 1800)
        self.assertGreaterEqual(create_pair_code(self.store, ttl=0.01)["ttl"], 30)

    def test_token_verify_and_revoke(self):
        consumed = consume_pair_code(self.store, create_pair_code(self.store)["code"], "Laptop")
        token = consumed["token"]
        parsed = parse_token(token)
        self.assertEqual(parsed[0], consumed["device_id"])
        device = verify_token(self.store, token)
        self.assertEqual(device["id"], consumed["device_id"])
        self.assertEqual(device["name"], "Laptop")
        self.assertIsNone(verify_token(self.store, token + "x"))
        self.assertIsNone(verify_token(self.store, "pd_nothex.secret"))
        self.assertIsNone(verify_token(self.store, "garbage"))
        self.assertTrue(revoke_device(self.store, consumed["device_id"]))
        self.assertIsNone(verify_token(self.store, token))
        self.assertFalse(revoke_device(self.store, consumed["device_id"]))

    def test_auth_manager_lists_and_revokes(self):
        phone = consume_pair_code(self.store, create_pair_code(self.store)["code"], "Phone")
        tablet = consume_pair_code(self.store, create_pair_code(self.store)["code"], "Tablet")
        auth = AuthManager(self.store)
        self.assertEqual(auth.verify(phone["token"])["name"], "Phone")
        self.assertEqual({d["name"] for d in auth.list_devices()}, {"Phone", "Tablet"})
        self.assertTrue(auth.revoke(tablet["device_id"]))
        self.assertIsNone(auth.verify(tablet["token"]))
        self.assertIsNotNone(auth.verify(phone["token"]))
        self.assertTrue(any(d["revoked"] for d in auth.list_devices()))

    def test_rate_limiter_sliding_window(self):
        limiter = RateLimiter()
        for _ in range(3):
            self.assertTrue(limiter.allow("k", 3, 60))
        self.assertFalse(limiter.allow("k", 3, 60))
        self.assertTrue(limiter.allow("other", 3, 60))

    def test_signatures_are_purpose_bound(self):
        secret = "ab" * 32
        signature = sign_value(secret, "asset", "abc")
        self.assertTrue(verify_signature(secret, "asset", "abc", signature))
        self.assertFalse(verify_signature(secret, "asset", "abd", signature))
        self.assertFalse(verify_signature(secret, "local", "abc", signature))
        self.assertFalse(verify_signature(secret, "asset", "abc", ""))

    def test_remember_notified_dedupes(self):
        self.assertTrue(self.store.remember_notified("t1:turn1"))
        self.assertFalse(self.store.remember_notified("t1:turn1"))
        self.assertTrue(self.store.is_notified("t1:turn1"))
        self.assertFalse(self.store.is_notified("t1:turn2"))


if __name__ == "__main__":
    unittest.main()