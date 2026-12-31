"""Tests for phone-facing helpers in podex.cli (access URLs and pairing links)."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from podex import cli
from podex.config import Config, load_config


class PairLinkTests(unittest.TestCase):
    def test_pair_link_encodes_url_and_code(self):
        link = cli.pair_link("http://192.168.1.10:8790/", "ABCD1234")
        self.assertEqual(link, "podex://pair?url=http%3A%2F%2F192.168.1.10%3A8790&code=ABCD1234")

    def test_pair_link_https(self):
        link = cli.pair_link("https://dex.example.com", "WXYZ9876")
        self.assertEqual(link, "podex://pair?url=https%3A%2F%2Fdex.example.com&code=WXYZ9876")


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
            "一键配对链接: podex://pair?url=http%3A%2F%2F192.168.1.10%3A8790&code=", output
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
            "一键配对链接: podex://pair?url=http%3A%2F%2F192.168.1.23%3A8790&code=", output
        )

    def test_pair_public_url_in_config(self):
        Path(self.config).write_text(
            'host = "127.0.0.1"\npublic_url = "https://dex.example.com"\n', encoding="utf-8"
        )
        output = self.run_pair()
        self.assertIn("一键配对链接: podex://pair?url=https%3A%2F%2Fdex.example.com&code=", output)


class SshPairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = str(self.root / "state")
        self.config = str(self.root / "config.toml")
        self.authorized_keys = self.root / "authorized_keys"

    def run_ssh_pair(self, *extra: str) -> str:
        out = io.StringIO()
        args = [
            "ssh-pair",
            "--config", self.config,
            "--state", self.state,
            "--authorized-keys", str(self.authorized_keys),
            *extra,
        ]
        with contextlib.redirect_stdout(out):
            code = cli.main(args)
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_parse_gateway(self):
        self.assertEqual(cli.parse_gateway("192.144.128.48:33167"), ("192.144.128.48", 33167))
        self.assertEqual(cli.parse_gateway("dex.example.com"), ("dex.example.com", 22))
        self.assertEqual(cli.parse_gateway("[::1]:2200"), ("::1", 2200))
        with self.assertRaises(ValueError):
            cli.parse_gateway("")

    def test_ssh_pair_link_round_trip(self):
        pem, public_line = cli.load_or_create_ssh_key(Path(self.state))
        link = cli.ssh_pair_link("192.144.128.48", 33167, "zhaoxichao", 18790, "ABCD1234", pem)
        self.assertTrue(link.startswith("podex://pair?"))
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(link)
        params = parse_qs(parsed.query)
        self.assertEqual(parsed.scheme, "podex")
        self.assertEqual(parsed.netloc, "pair")
        self.assertEqual(params["url"], ["http://127.0.0.1:18790"])
        self.assertEqual(params["code"], ["ABCD1234"])
        self.assertEqual(params["ssh_host"], ["192.144.128.48"])
        self.assertEqual(params["ssh_port"], ["33167"])
        self.assertEqual(params["ssh_user"], ["zhaoxichao"])
        import base64

        raw = params["ssh_key"][0]
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        self.assertEqual(decoded, pem)
        self.assertIn(b"EC PRIVATE KEY", decoded)
        self.assertTrue(public_line.startswith("ecdsa-sha2-nistp256 "))

    def test_ssh_key_is_reused_and_private(self):
        pem1, pub1 = cli.load_or_create_ssh_key(Path(self.state))
        pem2, pub2 = cli.load_or_create_ssh_key(Path(self.state))
        self.assertEqual(pem1, pem2)
        self.assertEqual(pub1, pub2)
        key_path = Path(self.state) / "ssh" / "id_ecdsa"
        self.assertTrue(key_path.exists())
        if hasattr(os, "getuid"):  # POSIX permissions only; Windows chmod is best-effort
            self.assertEqual(key_path.stat().st_mode & 0o077, 0)

    def test_ensure_authorized_key_upgrades_legacy_comment(self):
        _pem, public_line = cli.load_or_create_ssh_key(Path(self.state))
        legacy_line = public_line.replace(" podex-android", " pocketdex-android")
        self.authorized_keys.write_text(legacy_line + "\n", encoding="utf-8")
        self.assertTrue(cli.ensure_authorized_key(public_line, 8790, self.authorized_keys))
        lines = self.authorized_keys.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith(" podex-android"))

    def test_ensure_authorized_key_adds_restricted_line_once(self):
        _pem, public_line = cli.load_or_create_ssh_key(Path(self.state))
        self.authorized_keys.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest user@laptop\n", encoding="utf-8")
        self.assertTrue(cli.ensure_authorized_key(public_line, 8790, self.authorized_keys))
        self.assertFalse(cli.ensure_authorized_key(public_line, 8790, self.authorized_keys))
        lines = self.authorized_keys.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn('restrict,port-forwarding,permitopen="127.0.0.1:8790",command="/bin/false"', lines[1])
        self.assertTrue(lines[1].endswith(" podex-android"))
        if hasattr(os, "getuid"):
            self.assertEqual(self.authorized_keys.stat().st_mode & 0o077, 0)

    def test_cmd_ssh_pair_prints_link_and_adds_key(self):
        output = self.run_ssh_pair("--gateway", "192.144.128.48:33167", "--ssh-user", "zhaoxichao", "--ttl", "600")
        self.assertIn("配对码: ", output)
        self.assertIn("有效期: 10 分钟", output)
        self.assertIn("SSH 网关: 192.144.128.48:33167（用户 zhaoxichao）", output)
        self.assertIn("已更新受限 SSH 公钥", output)
        self.assertIn("podex://pair?url=http%3A%2F%2F127.0.0.1%3A18790&code=", output)
        self.assertIn("&ssh_host=192.144.128.48&ssh_port=33167&ssh_user=zhaoxichao&ssh_key=", output)
        self.assertEqual(len(self.authorized_keys.read_text(encoding="utf-8").splitlines()), 1)
        second = self.run_ssh_pair("--gateway", "192.144.128.48:33167", "--ssh-user", "zhaoxichao", "--local-port", "18800")
        self.assertIn("authorized_keys 中已有该受限 SSH 公钥", second)
        self.assertEqual(len(self.authorized_keys.read_text(encoding="utf-8").splitlines()), 1)
        self.assertIn("url=http%3A%2F%2F127.0.0.1%3A18800", second)

    def test_cmd_ssh_pair_requires_gateway(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            cli.main(["ssh-pair", "--config", self.config, "--state", self.state])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("gateway", err.getvalue())


    def test_ssh_pair_link_with_target_round_trip(self):
        from urllib.parse import parse_qs, urlparse

        pem, _public = cli.load_or_create_ssh_key(Path(self.state))
        link = cli.ssh_pair_link(
            "192.144.128.48", 33167, "zhaoxichao", 18790, "ABCD1234", pem,
            target_host="183.174.228.167", target_port=5102, target_user="zhaoxichao",
        )
        params = parse_qs(urlparse(link).query)
        self.assertEqual(params["ssh_host"], ["192.144.128.48"])
        self.assertEqual(params["ssh_port"], ["33167"])
        self.assertEqual(params["ssh_target_host"], ["183.174.228.167"])
        self.assertEqual(params["ssh_target_port"], ["5102"])
        self.assertEqual(params["ssh_target_user"], ["zhaoxichao"])

    def test_ensure_authorized_key_upgrades_to_combined_permitopen(self):
        _pem, public_line = cli.load_or_create_ssh_key(Path(self.state))
        self.assertTrue(cli.ensure_authorized_key(public_line, 8790, self.authorized_keys))
        self.assertTrue(
            cli.ensure_authorized_key(
                public_line, 8790, self.authorized_keys, extra_forward=("183.174.228.167", 5102)
            )
        )
        lines = self.authorized_keys.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn('permitopen="127.0.0.1:8790"', lines[0])
        self.assertIn('permitopen="183.174.228.167:5102"', lines[0])
        self.assertTrue(lines[0].endswith(" podex-android"))
        self.assertFalse(
            cli.ensure_authorized_key(
                public_line, 8790, self.authorized_keys, extra_forward=("183.174.228.167", 5102)
            )
        )

    def test_cmd_ssh_pair_with_target_prints_jump_line(self):
        output = self.run_ssh_pair(
            "--gateway", "192.144.128.48:33167",
            "--target", "183.174.228.167:5102",
            "--ssh-user", "zhaoxichao",
            "--target-user", "zhaoxichao",
            "--ttl", "600",
        )
        self.assertIn("SSH 跳板机: 192.144.128.48:33167（用户 zhaoxichao）", output)
        self.assertIn("SSH 目标服务器: 183.174.228.167:5102（用户 zhaoxichao）", output)
        self.assertIn("&ssh_target_host=183.174.228.167&ssh_target_port=5102&ssh_target_user=zhaoxichao", output)
        self.assertIn("podex-android-jump", output)
        authorized = self.authorized_keys.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(authorized), 1)
        self.assertIn('permitopen="127.0.0.1:8790"', authorized[0])
        self.assertIn('permitopen="183.174.228.167:5102"', authorized[0])
        self.assertTrue(authorized[0].endswith(" podex-android"))


class RenameCompatibilityTests(unittest.TestCase):
    def _clean_env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PODEX_", "POCKETDEX_"))}
        env.update(extra)
        return env

    def test_legacy_env_vars_still_honoured(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = str(Path(tmp) / "legacy-state")
            env = self._clean_env(POCKETDEX_PORT="18999", POCKETDEX_STATE=state_path)
            missing_config = str(Path(tmp) / "missing.toml")
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("podex.config.default_config_path", return_value=Path(missing_config)):
                cfg = load_config(None)
                state = cfg.state
            self.assertEqual(cfg.port, 18999)
            self.assertEqual(Path(state), Path(state_path))

    def test_legacy_config_and_state_dirs_used_as_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            legacy_config = home / ".config" / "pocketdex" / "config.toml"
            legacy_config.parent.mkdir(parents=True)
            legacy_config.write_text('port = 18998\n', encoding="utf-8")
            legacy_state = home / ".local" / "state" / "pocketdex"
            legacy_state.mkdir(parents=True)
            env = self._clean_env()
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("pathlib.Path.home", return_value=home):
                cfg = load_config(None)
                state = cfg.state
            self.assertEqual(cfg.port, 18998)
            self.assertEqual(Path(state), legacy_state)

    def test_new_paths_take_priority_over_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            new_config = home / ".config" / "podex" / "config.toml"
            new_config.parent.mkdir(parents=True)
            new_config.write_text('port = 18997\nhost = "0.0.0.0"\n', encoding="utf-8")
            new_state = home / ".local" / "state" / "podex"
            new_state.mkdir(parents=True)
            env = self._clean_env()
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("pathlib.Path.home", return_value=home):
                cfg = load_config(None)
                state = cfg.state
            self.assertEqual(cfg.port, 18997)
            self.assertEqual(cfg.host, "0.0.0.0")
            self.assertEqual(Path(state), new_state)


if __name__ == "__main__":
    unittest.main()