"""Async JSON-RPC client for the existing user's Codex app-server Unix socket.

The own-process boundary mirrors QQDEX's ``linux_transport.py``: verify the
socket link/peer owner, never spawn or replace an app-server, and fail closed
for server-initiated requests a client does not implement.  Unlike the QQ
adapter — which opens one short-lived connection per operation — PocketDex
keeps one persistent connection so live turn/item notifications stream to the
phone, while still multiplexing ordinary RPC calls by request id.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import socket
import stat
import struct

from . import APP_NAME, VERSION

log = logging.getLogger("pocketdex.app_server")

MAX_FRAME = 32 * 1024 * 1024
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class AppServerError(RuntimeError):
    """Transport or RPC failure talking to the Codex app-server."""


class AppServerDisconnected(AppServerError):
    """The app-server connection is not available."""


class RpcError(AppServerError):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(f"app-server error {code}: {message}")
        self.code = code
        self.message = message
        self.data = data


class UnixWebSocket:
    """Minimal RFC6455 client over an AF_UNIX stream (text frames only)."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.closed = False
        self._write_lock = asyncio.Lock()

    @classmethod
    async def connect(cls, path: Path, timeout: float = 12.0) -> "UnixWebSocket":
        path = Path(path).expanduser()
        try:
            link_stat = path.lstat()
        except OSError as error:
            raise AppServerDisconnected(f"app-server socket unavailable: {error.strerror or error}") from error
        if link_stat.st_uid != os.getuid():
            raise PermissionError("socket link owner mismatch")
        try:
            resolved = path.resolve(strict=True)
        except OSError as error:
            raise AppServerDisconnected(f"app-server socket link broken: {error}") from error
        info = resolved.stat()
        if info.st_uid != os.getuid() or not stat.S_ISSOCK(info.st_mode):
            raise PermissionError("socket owner/type mismatch")
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(resolved), limit=MAX_FRAME), timeout
            )
        except asyncio.TimeoutError as error:
            raise AppServerDisconnected("app-server connect timeout") from error
        except OSError as error:
            raise AppServerDisconnected(f"app-server connect failed: {error}") from error
        sock = writer.get_extra_info("socket")
        try:
            if sock is not None and hasattr(sock, "getsockopt"):
                _pid, uid, _gid = struct.unpack(
                    "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )
                if uid != os.getuid():
                    writer.close()
                    raise PermissionError("socket peer owner mismatch")
        except PermissionError:
            raise
        except OSError:
            pass
        ws = cls(reader, writer)
        try:
            await ws._handshake(min(timeout, 10.0))
        except Exception:
            await ws.close()
            raise
        return ws

    async def _handshake(self, timeout: float) -> None:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            "GET / HTTP/1.1\r\n"
            "Host: localhost\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.writer.write(request)
        await self.writer.drain()
        response = bytearray()
        try:
            while not response.endswith(b"\r\n\r\n"):
                chunk = await asyncio.wait_for(self.reader.read(1), timeout)
                if not chunk:
                    raise AppServerDisconnected("handshake closed by peer")
                response.extend(chunk)
                if len(response) > 16384:
                    raise AppServerError("oversized websocket handshake")
        except asyncio.TimeoutError as error:
            raise AppServerDisconnected("websocket handshake timeout") from error
        lines = response.decode("ascii", errors="replace").split("\r\n")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if " 101 " not in lines[0] or headers.get("sec-websocket-accept") != expected:
            raise AppServerError("invalid websocket handshake")

    async def _send_frame(self, data: bytes, opcode: int = 1) -> None:
        if self.closed:
            raise AppServerDisconnected("websocket closed")
        mask = os.urandom(4)
        size = len(data)
        header = bytearray([0x80 | opcode])
        if size < 126:
            header.append(0x80 | size)
        elif size < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", size))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", size))
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
        self.writer.write(bytes(header) + mask + masked)
        await self.writer.drain()

    async def send_json(self, value: dict) -> None:
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        if len(data) > MAX_FRAME:
            raise ValueError("oversized frame")
        async with self._write_lock:
            await self._send_frame(data, 1)

    async def _pong(self, payload: bytes) -> None:
        try:
            async with self._write_lock:
                await self._send_frame(payload[:125], 10)
        except Exception:
            pass

    async def _read_exact(self, count: int) -> bytes:
        try:
            return await self.reader.readexactly(count)
        except (asyncio.IncompleteReadError, ConnectionError, OSError) as error:
            raise AppServerDisconnected("connection closed") from error

    async def recv_json(self) -> dict:
        content = bytearray()
        started = False
        while True:
            first, second = await self._read_exact(2)
            opcode = first & 15
            if first & 0x70 or second & 0x80:
                raise AppServerError("unsupported frame flags")
            size = second & 127
            if size == 126:
                size = struct.unpack("!H", await self._read_exact(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", await self._read_exact(8))[0]
            if size > MAX_FRAME or len(content) + size > MAX_FRAME:
                raise AppServerError("oversized frame")
            data = await self._read_exact(size) if size else b""
            if opcode == 8:
                raise AppServerDisconnected("websocket closed")
            if opcode == 9:
                await self._pong(data)
                continue
            if opcode == 10:
                continue
            if opcode == 1 and not started:
                started = True
            elif opcode != 0 or not started:
                raise AppServerError("unexpected frame")
            content.extend(data)
            if first & 0x80:
                try:
                    value = json.loads(content.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as error:
                    raise AppServerError("invalid RPC message") from error
                if not isinstance(value, dict):
                    raise AppServerError("invalid RPC message")
                return value

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            async with self._write_lock:
                await asyncio.wait_for(self._send_frame(b"", 8), 1.0)
        except Exception:
            pass
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 1.0)
        except Exception:
            pass


class AppServerClient:
    """One persistent app-server connection with request multiplexing."""

    def __init__(
        self,
        socket_path: Path | str,
        *,
        on_notification=None,
        on_request=None,
        on_state=None,
        client_name: str = "pocketdex",
    ):
        self.socket_path = Path(socket_path)
        self.on_notification = on_notification
        self.on_request = on_request
        self.on_state = on_state
        self.client_name = client_name
        self.connected = False
        self.last_error = ""
        self._ws: UnixWebSocket | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._next_id = 0
        self._task: asyncio.Task | None = None
        self._stop = False
        self._ready = asyncio.Event()
        self._backoff = 1.0
        self._state_callback_task: asyncio.Task | None = None

    # -- lifecycle -------------------------------------------------------
    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop = False
            self._task = asyncio.create_task(self._run(), name="pocketdex-app-server")

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        await self._close_ws("")
        if self._state_callback_task is not None:
            self._state_callback_task.cancel()

    async def wait_connected(self, timeout: float = 8.0) -> None:
        if self.connected:
            return
        await asyncio.wait_for(self._ready.wait(), timeout)

    # -- RPC -------------------------------------------------------------
    async def call(self, method: str, params: dict | None = None, timeout: float = 30.0):
        ws = self._ws
        if ws is None or not self.connected:
            raise AppServerDisconnected("app-server not connected")
        self._next_id += 1
        request_id = self._next_id
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending[request_id] = future
        try:
            await ws.send_json({
                "id": request_id,
                "method": method,
                "params": params if params is not None else {},
            })
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError as error:
            raise AppServerError(f"app-server request timed out: {method}") from error
        finally:
            self._pending.pop(request_id, None)

    # -- internals -------------------------------------------------------
    def _fail_pending(self, error: Exception) -> None:
        pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(error)

    def _set_state(self, connected: bool, error: str = "") -> None:
        self.connected = connected
        if connected:
            self.last_error = ""
            self._ready.set()
        else:
            self._ready.clear()
            if error:
                self.last_error = error
        callback = self.on_state
        if callback is not None:
            try:
                result = callback(connected, self.last_error)
                if asyncio.iscoroutine(result):
                    self._state_callback_task = asyncio.create_task(result)
            except Exception:
                log.exception("app-server state callback failed")

    async def _run(self) -> None:
        while not self._stop:
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - transport errors are expected
                message = f"{type(error).__name__}: {error}"
                if not self._stop:
                    log.warning("app-server connection lost: %s", message)
                await self._close_ws(message)
            if self._stop:
                break
            delay = self._backoff
            self._backoff = min(self._backoff * 2, 10.0)
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise

    async def _session(self) -> None:
        ws = await UnixWebSocket.connect(self.socket_path)
        self._ws = ws
        error_text = ""
        try:
            init_id = 1
            self._next_id = max(self._next_id, init_id)
            await ws.send_json({
                "id": init_id,
                "method": "initialize",
                "params": {
                    "clientInfo": {
                        "name": self.client_name,
                        "title": APP_NAME,
                        "version": VERSION,
                    },
                    "capabilities": {
                        "experimentalApi": False,
                        "requestAttestation": False,
                    },
                },
            })
            while True:
                message = await asyncio.wait_for(ws.recv_json(), 15)
                if message.get("id") == init_id and "method" not in message:
                    if "error" in message:
                        raise AppServerError(f"initialize rejected: {message['error']}")
                    break
            await ws.send_json({"method": "initialized", "params": {}})
            self._backoff = 1.0
            self._set_state(True)
            while True:
                message = await ws.recv_json()
                self._dispatch(message)
        except asyncio.CancelledError:
            error_text = "cancelled"
            raise
        except Exception as error:
            error_text = f"{type(error).__name__}: {error}"
            raise
        finally:
            await self._close_ws(error_text)

    async def _close_ws(self, error: str = "") -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass
        self._fail_pending(AppServerDisconnected(error or "connection closed"))
        if self.connected or error:
            self._set_state(False, error)

    def _dispatch(self, message: dict) -> None:
        if "method" in message:
            method = message.get("method")
            params = message.get("params")
            if not isinstance(params, dict):
                params = {}
            if "id" in message:
                asyncio.create_task(self._serve_request(message.get("id"), method, params))
            else:
                self._emit_notification(method, params)
            return
        request_id = message.get("id")
        if request_id is None:
            return
        future = self._pending.pop(request_id, None)
        if future is None or future.done():
            return
        if "error" in message:
            error = message.get("error") or {}
            future.set_exception(RpcError(
                error.get("code", -1) if isinstance(error, dict) else -1,
                (error.get("message") if isinstance(error, dict) else str(error)) or "unknown error",
                error.get("data") if isinstance(error, dict) else None,
            ))
        else:
            future.set_result(message.get("result"))

    def _emit_notification(self, method: str, params: dict) -> None:
        handler = self.on_notification
        if handler is None:
            return
        try:
            result = handler(method, params)
            if asyncio.iscoroutine(result):
                asyncio.create_task(self._swallow(result, f"notification {method}"))
        except Exception:
            log.exception("notification handler failed: %s", method)

    async def _serve_request(self, request_id, method: str, params: dict) -> None:
        ws = self._ws
        try:
            if self.on_request is None:
                raise RpcError(-32601, f"client does not support {method}")
            result = self.on_request(request_id, method, params)
            if asyncio.iscoroutine(result):
                result = await result
            response = {"id": request_id, "result": result if result is not None else {}}
        except RpcError as error:
            response = {"id": request_id, "error": {"code": error.code, "message": error.message}}
        except Exception as error:  # noqa: BLE001
            log.exception("server request handler failed: %s", method)
            response = {"id": request_id, "error": {"code": -32603, "message": str(error)[:200]}}
        if ws is not None and self.connected:
            try:
                await ws.send_json(response)
            except Exception:
                pass

    @staticmethod
    async def _swallow(coro, label: str) -> None:
        try:
            await coro
        except Exception:
            log.exception("async handler failed: %s", label)