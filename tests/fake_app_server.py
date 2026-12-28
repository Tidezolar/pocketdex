"""Minimal in-process Codex app-server stand-in for tests.

It listens on a real AF_UNIX socket and speaks the RFC 6455 + JSON-RPC dialect
the real codex app-server uses: handshake, masked client frames, unmasked
server frames, request/response with ids, notifications and server-initiated
requests. Unix sockets need Linux/macOS, so tests using this helper are skipped
on Windows.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from pathlib import Path
import struct

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class FakeRpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class FakeConnection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.send_lock = asyncio.Lock()
        self.closed = False

    async def read_frame(self):
        try:
            first, second = await self.reader.readexactly(2)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return None
        opcode = first & 15
        masked = bool(second & 0x80)
        size = second & 127
        try:
            if size == 126:
                size = struct.unpack("!H", await self.reader.readexactly(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", await self.reader.readexactly(8))[0]
            mask = await self.reader.readexactly(4) if masked else b""
            data = await self.reader.readexactly(size) if size else b""
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return None
        if masked:
            data = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
        return opcode, data

    async def send_frame(self, payload: bytes, opcode: int = 1) -> None:
        if self.closed:
            return
        header = bytearray([0x80 | opcode])
        size = len(payload)
        if size < 126:
            header.append(size)
        elif size < 65536:
            header.append(126)
            header.extend(struct.pack("!H", size))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", size))
        async with self.send_lock:
            if self.closed:
                return
            self.writer.write(bytes(header) + payload)
            await self.writer.drain()

    async def send_json(self, value: dict) -> None:
        await self.send_frame(json.dumps(value, ensure_ascii=False).encode("utf-8"), 1)

    async def close(self) -> None:
        if self.closed:
            return
        try:
            await self.send_frame(b"", 8)
        except Exception:  # noqa: BLE001
            pass
        self.closed = True
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass


class FakeAppServer:
    def __init__(self, socket_path: Path | str, handler=None):
        self.socket_path = Path(socket_path)
        self.handler = handler
        self.server: asyncio.AbstractServer | None = None
        self.connections: list[FakeConnection] = []
        self.requests: list[dict] = []
        self.responses: list[dict] = []
        self.notifications_from_client: list[dict] = []
        self._serve_task: asyncio.Task | None = None

    async def start(self) -> "FakeAppServer":
        if hasattr(self.socket_path, "parent"):
            self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.socket_path.unlink()
        except OSError:
            pass
        self.server = await asyncio.start_unix_server(self._accept, path=str(self.socket_path))
        return self

    async def stop(self) -> None:
        for conn in list(self.connections):
            await conn.close()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
        try:
            self.socket_path.unlink()
        except OSError:
            pass

    async def _accept(self, reader, writer):
        data = bytearray()
        try:
            while not data.endswith(b"\r\n\r\n"):
                chunk = await asyncio.wait_for(reader.read(1), 5)
                if not chunk:
                    writer.close()
                    return
                data.extend(chunk)
                if len(data) > 16384:
                    writer.close()
                    return
        except Exception:  # noqa: BLE001
            writer.close()
            return
        headers = {}
        for line in data.decode("ascii", errors="replace").split("\r\n")[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        accept = base64.b64encode(
            hashlib.sha1((headers.get("sec-websocket-key", "") + WS_GUID).encode()).digest()
        ).decode("ascii")
        writer.write((
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii"))
        await writer.drain()
        conn = FakeConnection(reader, writer)
        self.connections.append(conn)
        try:
            while True:
                frame = await conn.read_frame()
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 8:
                    break
                if opcode == 9:
                    await conn.send_frame(payload, 10)
                    continue
                if opcode != 1:
                    continue
                try:
                    message = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                await self._handle(conn, message)
        except (ConnectionError, asyncio.CancelledError, OSError):
            pass
        finally:
            conn.closed = True
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    async def _handle(self, conn: FakeConnection, message: dict) -> None:
        if "method" in message and "id" in message:
            self.requests.append(message)
            method = message["method"]
            if method == "initialize":
                await conn.send_json({"id": message["id"], "result": {"userAgent": "fake-codex/0.0"}})
                return
            if self.handler is None:
                await conn.send_json({"id": message["id"], "error": {"code": -32601, "message": f"no handler for {method}"}})
                return
            try:
                result = self.handler(conn, message)
                if asyncio.iscoroutine(result):
                    result = await result
            except FakeRpcError as error:
                await conn.send_json({"id": message["id"], "error": {"code": error.code, "message": error.message}})
                return
            if result is None:
                result = {}
            await conn.send_json({"id": message["id"], "result": result})
        elif "method" in message:
            self.notifications_from_client.append(message)
        else:
            self.responses.append(message)

    # -- helpers for tests ----------------------------------------------
    @property
    def last_conn(self) -> FakeConnection | None:
        return self.connections[-1] if self.connections else None

    async def send_notification(self, method: str, params: dict, conn: FakeConnection | None = None) -> None:
        target = conn or self.last_conn
        assert target is not None, "no client connected"
        await target.send_json({"method": method, "params": params})

    async def send_request(self, request_id, method: str, params: dict, conn: FakeConnection | None = None) -> None:
        target = conn or self.last_conn
        assert target is not None, "no client connected"
        await target.send_json({"id": request_id, "method": method, "params": params})

    async def wait_for_request(self, method: str, timeout: float = 3.0, after: int = 0) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            for message in self.requests[after:]:
                if message.get("method") == method:
                    return message
            await asyncio.sleep(0.01)
        raise AssertionError(f"timed out waiting for request {method}")

    async def wait_for_response(self, request_id, timeout: float = 3.0) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            for message in self.responses:
                if message.get("id") == request_id:
                    return message
            await asyncio.sleep(0.01)
        raise AssertionError(f"timed out waiting for response to {request_id}")