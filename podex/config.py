"""Runtime configuration and default paths for Podex.

Everything is optional: by default Podex talks to the current user's
existing Codex app-server socket, stores state under
``~/.local/state/podex`` and serves the bundled PWA from the repository.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import tomllib

from . import APP_ID, LEGACY_APP_ID

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent
DEFAULT_WEB_DIR = REPO_DIR / "web"
DEFAULT_PORT = 8790
DEFAULT_HOST = "127.0.0.1"


def default_socket_path() -> Path:
    return Path.home() / ".codex" / "app-server-control" / "app-server-control.sock"


def default_config_path() -> Path:
    env = os.environ.get("PODEX_CONFIG") or os.environ.get("POCKETDEX_CONFIG")
    if env:
        return Path(env)
    primary = Path.home() / ".config" / APP_ID / "config.toml"
    legacy = Path.home() / ".config" / LEGACY_APP_ID / "config.toml"
    # Keep existing PocketDex installations working after the rename.
    return legacy if not primary.exists() and legacy.exists() else primary


def default_state_dir() -> Path:
    env = os.environ.get("PODEX_STATE") or os.environ.get("POCKETDEX_STATE")
    if env:
        return Path(env)
    primary = Path.home() / ".local" / "state" / APP_ID
    legacy = Path.home() / ".local" / "state" / LEGACY_APP_ID
    return legacy if not primary.exists() and legacy.exists() else primary


@dataclass
class Config:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    socket_path: str = ""
    state_dir: str = ""
    web_dir: str = ""
    public_url: str = ""
    poll_interval: float = 10.0
    approval_timeout: float = 300.0
    max_upload_bytes: int = 10 * 1024 * 1024
    notify_excerpt: int = 160
    monitor_enabled: bool = True
    trust_proxy: bool = False

    @property
    def socket(self) -> Path:
        return Path(self.socket_path).expanduser() if self.socket_path else default_socket_path()

    @property
    def state(self) -> Path:
        return Path(self.state_dir).expanduser() if self.state_dir else default_state_dir()

    @property
    def web(self) -> Path:
        return Path(self.web_dir).expanduser() if self.web_dir else DEFAULT_WEB_DIR


_ALLOWED_KEYS = {
    "host",
    "port",
    "socket_path",
    "state_dir",
    "web_dir",
    "public_url",
    "poll_interval",
    "approval_timeout",
    "max_upload_bytes",
    "notify_excerpt",
    "monitor_enabled",
    "trust_proxy",
}


def _coerce(key: str, value):
    if key in ("port", "max_upload_bytes", "notify_excerpt"):
        return int(value)
    if key in ("poll_interval", "approval_timeout"):
        return float(value)
    if key in ("monitor_enabled", "trust_proxy"):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    return str(value)


def load_config(path: Path | str | None = None, **overrides) -> Config:
    """Load config from TOML + environment variables + explicit overrides."""
    config = Config()
    config_path = Path(path) if path else default_config_path()
    file_values: dict[str, object] = {}
    if config_path.exists():
        try:
            with config_path.open("rb") as stream:
                raw = tomllib.load(stream)
            for key, value in raw.items():
                if key in _ALLOWED_KEYS and value is not None:
                    file_values[key] = _coerce(key, value)
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise SystemExit(f"无法读取配置文件 {config_path}: {error}")
    for key, value in file_values.items():
        setattr(config, key, value)

    env_map = {
        "host": ("PODEX_HOST", "POCKETDEX_HOST"),
        "port": ("PODEX_PORT", "POCKETDEX_PORT"),
        "socket_path": ("PODEX_SOCKET", "POCKETDEX_SOCKET"),
        "state_dir": ("PODEX_STATE", "POCKETDEX_STATE"),
        "web_dir": ("PODEX_WEB_DIR", "POCKETDEX_WEB_DIR"),
        "public_url": ("PODEX_PUBLIC_URL", "POCKETDEX_PUBLIC_URL"),
        "poll_interval": ("PODEX_POLL_INTERVAL", "POCKETDEX_POLL_INTERVAL"),
    }
    for key, env_names in env_map.items():
        for env_name in env_names:
            value = os.environ.get(env_name)
            if value:
                setattr(config, key, _coerce(key, value))
                break

    for key, value in overrides.items():
        if value is None:
            continue
        if key not in _ALLOWED_KEYS:
            raise ValueError(f"unknown config key: {key}")
        setattr(config, key, _coerce(key, value))

    config.host = str(config.host).strip() or DEFAULT_HOST
    if not (1 <= int(config.port) <= 65535):
        raise SystemExit(f"无效端口: {config.port}")
    config.port = int(config.port)
    if config.poll_interval < 2:
        config.poll_interval = 2.0
    return config