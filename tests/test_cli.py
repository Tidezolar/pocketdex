"""Tests for phone-facing helpers in pocketdex.cli (access URLs and pairing links)."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pocketdex import cli
from pocketdex.config import Config


class PairLinkTests(unittest.TestCase):
    def test_pair_link_encodes_url_and_code(self):
        link = cli.pair_link("http://192.168.1.10:8790/", "ABCD1234")
        self.assertEqual(link, "pocketdex://pair?url=http%3A%2F%2F192.168.1.10%3A8790&code=ABCD1234")

    def test_pair_link_https(self):
        link = cli.pair_link("https://dex.example.com", "WXYZ9876")
        self.assertEqual(link, "pocketdex://pair?url=https%3A%2F%2Fdex.example.com&code=WXYZ9876")


class SuggestBaseUrlTests(unittest.TestCase):
    def test_loopback_without_public_url_has_no_direct_url(self):
        self.assertEqual(cli.suggest_base_urls(Config(host="127.0.0.1", port=8790)), [])

    def test_loopback_with_public_url(self):
        urls = cli.suggest_base_urls(Config(host="127.0.0.1", port=8790, public_url="https://dex.example.com/"))
        self.assertEqual(urls, ["https://dex.example.com"])

    def test_all_interfaces_uses_primary_ipv4(self):
        with mock.patch.object(cli, "primary_ipv4", return_value="192.168.1.10"):
            urls = cli.suggest_base_urls(Config(host="0.0.0.0", port=8790))
        self.assertEqual(urls, ["http://192.168.1.10:8790"])

    def test_specific_host_and_port(self):
        urls = cli.suggest_base_urls(Config(host="100.64.1.2", port=9000))
        self.assertEqual(urls, ["http://100.64.1.2:9000"])

    def test_public_url_first_and_deduplicated(self):
        with mock.patch.object(cli, "primary_ipv4", return_value="10.0.0.5"):
            urls = cli.suggest_base_urls(
                Config(host="0.0.0.0", port=8790, public_url="https://dex.example.com")
            )
        self.assertEqual(urls, ["https://dex.example.com", "http://10.0.0.5:8790"])


class PairCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = str(self.root / "state")
        self.config = str(self.root / "config.toml")

    def run_pair(self, *extra: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["pair", "--config", self.config, "--state", self.state, *extra])
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_pair_with_explicit_url_prints_targets(self):
        output = self.run_pair("--url", "http://192.168.1.10:8790")
        self.assertIn("配对码: ", output)
        self.assertIn("有效期: 10 分钟", output)
        self.assertIn("手机访问地址: http://192.168.1.10:8790", output)
        self.assertIn(
            "一键配对链接: pocketdex://pair?url=http%3A%2F%2F192.168.1.10%3A8790&code=", output
        )
        self.assertIn("网页配对链接: http://192.168.1.10:8790/#/pair?code=", output)

    def test_pair_short_ttl_is_printed_in_seconds(self):
        output = self.run_pair("--url", "http://192.168.1.10:8790", "--ttl", "30")
        self.assertIn("有效期: 30 秒", output)

    def test_pair_loopback_explains_how_to_enable_direct_access(self):
        output = self.run_pair()
        self.assertIn("仅监听 127.0.0.1", output)
        self.assertIn("install.sh --lan", output)

    def test_pair_all_interfaces_uses_detected_ip(self):
        Path(self.config).write_text('host = "0.0.0.0"\nport = 8790\n', encoding="utf-8")
        with mock.patch.object(cli, "primary_ipv4", return_value="192.168.1.23"):
            output = self.run_pair()
        self.assertIn("手机访问地址: http://192.168.1.23:8790", output)
        self.assertIn(
            "一键配对链接: pocketdex://pair?url=http%3A%2F%2F192.168.1.23%3A8790&code=", output
        )

    def test_pair_public_url_in_config(self):
        Path(self.config).write_text(
            'host = "127.0.0.1"\npublic_url = "https://dex.example.com"\n', encoding="utf-8"
        )
        output = self.run_pair()
        self.assertIn("一键配对链接: pocketdex://pair?url=https%3A%2F%2Fdex.example.com&code=", output)


if __name__ == "__main__":
    unittest.main()