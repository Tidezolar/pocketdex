"""Runtime configuration and default paths for PocketDex.

Everything is optional: by default PocketDex talks to the current user's
existing Codex app-server socket, stores state under
``~/.local/state/pocketdex`` and serves the bundled PWA from the repository.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import tomllib

from . import APP_ID

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent
DEFAULT_WEB_DIR = REPO_DIR / "web"
DEFAULT_PORT = 8790
DEFAULT_HOST = "127.0.0.1"


def default_socket_path() -> Path:
    return Path.home() / ".codex" / "app-server-control" / "app-server-control.sock"


def default_config_path() -> Path:
    return Path(os.environ.get("POCKETDEX_CONFIG") or (Path.home() / ".config" / APP_ID / "config.toml"))


def default_state_dir() -> Path:
    return Path(os.environ.get("POCKETDEX_STATE") or (Path.home() / ".local" / "state" / APP_ID))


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
        "POCKETDEX_HOST": "host",
        "POCKETDEX_PORT": "port",
        "POCKETDEX_SOCKET": "socket_path",
        "POCKETDEX_STATE": "state_dir",
        "POCKETDEX_WEB_DIR": "web_dir",
        "POCKETDEX_PUBLIC_URL": "public_url",
        "POCKETDEX_POLL_INTERVAL": "poll_interval",
    }
    for env_name, key in env_map.items():
        if os.environ.get(env_name):
            setattr(config, key, _coerce(key, os.environ[env_name]))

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