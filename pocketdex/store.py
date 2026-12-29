"""Single-user JSON state with cross-process file locking and atomic writes.

The CLI (``pocketdex pair`` / ``pocketdex devices``) and the running service
share the same state file. Every read reloads when the file changed on disk,
and every mutation happens under an exclusive lock so a pairing code created
by the CLI is immediately visible to the service without a restart.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import secrets
import time

try:  # Linux / macOS
    import fcntl
except ImportError:  # pragma: no cover - Windows development environment
    fcntl = None

MAX_NOTIFIED = 600


def default_state() -> dict:
    now = int(time.time())
    return {
        "version": 1,
        "created_at": now,
        "server_name": None,
        "secret": "",
        "devices": [],
        "pair_codes": [],
        "projects": [],
        "hidden_projects": [],
        "settings": {
            "ntfy": {"enabled": False, "url": "https://ntfy.sh", "topic": "", "token": ""},
            "webpush": {"enabled": True},
        },
        "vapid": None,
        "push_subscriptions": [],
        "notified": [],
        "meta": {},
    }


class Store:
    def __init__(self, state_dir: Path | str):
        self.dir = Path(state_dir).expanduser()
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        self.path = self.dir / "state.json"
        self.lock_path = self.dir / "state.lock"
        self._data: dict | None = None
        self._stamp: tuple[int, int, int] | None = None

    # -- locking ---------------------------------------------------------
    def _acquire(self):
        if fcntl is None:
            return None
        handle = open(self.lock_path, "a+")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return handle

    @staticmethod
    def _release(handle):
        if handle is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    # -- disk ------------------------------------------------------------
    def _read_disk(self) -> dict:
        data = default_state()
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as stream:
                    loaded = json.load(stream)
                if isinstance(loaded, dict):
                    for key, value in loaded.items():
                        data[key] = value
            except (OSError, ValueError):
                pass
        if not isinstance(data.get("devices"), list):
            data["devices"] = []
        if not isinstance(data.get("pair_codes"), list):
            data["pair_codes"] = []
        if not isinstance(data.get("projects"), list):
            data["projects"] = []
        if not isinstance(data.get("hidden_projects"), list):
            data["hidden_projects"] = []
        if not isinstance(data.get("push_subscriptions"), list):
            data["push_subscriptions"] = []
        if not isinstance(data.get("notified"), list):
            data["notified"] = []
        if not isinstance(data.get("settings"), dict):
            data["settings"] = default_state()["settings"]
        for section, defaults in default_state()["settings"].items():
            if not isinstance(data["settings"].get(section), dict):
                data["settings"][section] = defaults
            else:
                for key, value in defaults.items():
                    data["settings"][section].setdefault(key, value)
        if not isinstance(data.get("meta"), dict):
            data["meta"] = {}
        if not data.get("secret"):
            data["secret"] = secrets.token_hex(32)
        if not data.get("server_name"):
            data["server_name"] = os.uname().nodename if hasattr(os, "uname") else "pocketdex"
        return data

    def _write_disk(self, data: dict) -> None:
        tmp = self.path.with_name(f".state.tmp.{os.getpid()}.{secrets.token_hex(3)}")
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                if tmp.exists():
                    os.unlink(tmp)
            except OSError:
                pass

    def _disk_stamp(self) -> tuple[int, int, int] | None:
        # Atomic writes replace the file, so the inode changes on every write.
        # Including inode and size keeps reloads correct even when two writes
        # land in the same mtime tick (coarse filesystem timestamps).
        try:
            stat = self.path.stat()
        except OSError:
            return None
        return (stat.st_ino, stat.st_size, stat.st_mtime_ns)

    def _reload(self, force: bool = False) -> None:
        stamp = self._disk_stamp()
        if force or self._data is None or stamp != self._stamp:
            self._data = self._read_disk()
            self._stamp = stamp
            if not self.path.exists():
                self._write_disk(self._data)
                self._stamp = self._disk_stamp()

    # -- public ----------------------------------------------------------
    def snapshot(self) -> dict:
        self._reload()
        return copy.deepcopy(self._data or default_state())

    def peek(self) -> dict:
        """Read-only view of the state without deepcopying.

        Callers must treat the returned mapping as immutable. Mutations always
        build a deep copy under the file lock and swap ``_data``, so holding a
        reference only risks staleness, never partial writes.
        """
        self._reload()
        return self._data or default_state()

    def mutate(self, fn):
        """Run ``fn(data)`` under an exclusive lock and persist the result."""
        handle = self._acquire()
        try:
            self._reload(force=True)
            data = copy.deepcopy(self._data or default_state())
            result = fn(data)
            if len(data.get("notified", [])) > MAX_NOTIFIED:
                data["notified"] = data["notified"][-MAX_NOTIFIED:]
            self._write_disk(data)
            self._data = data
            self._stamp = self._disk_stamp()
            return result
        finally:
            self._release(handle)

    # -- higher level helpers -------------------------------------------
    def remember_notified(self, key: str) -> bool:
        """Record a notified turn key; return True if it was new."""
        def fn(data):
            notified = data.setdefault("notified", [])
            if key in notified:
                return False
            notified.append(key)
            return True
        return bool(self.mutate(fn))

    def is_notified(self, key: str) -> bool:
        return key in self.snapshot().get("notified", [])