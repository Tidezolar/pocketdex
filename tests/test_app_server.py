"""AppServerClient against a real AF_UNIX fake app-server (POSIX only)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import tempfile
import unittest

from pocketdex.app_server import AppServerClient, AppServerDisconnected, AppServerError, RpcError
from tests.fake_app_server import FakeAppServer, FakeRpcError

requires_posix = unittest.skipIf(os.name == "nt", "AF_UNIX transport is unavailable on Windows")


@requires_posix
class AppServerClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.socket_path = Path(self.tmp.name) / "app-server.sock"
        self.notifications: list[tuple[str, dict]] = []
        self.requests: list[tuple] = []
        self.states: list[tuple[bool, str]] = []
        self.server = FakeAppServer(self.socket_path, handler=self.handle)
        await self.server.start()
        self.client = AppServerClient(
            self.socket_path,
            on_notification=self.on_notification,
            on_request=self.on_request,
            on_state=lambda connected, error: self.states.append((connected, error)),
        )
        await self.client.start()
        await self.client.wait_connected(5)

    async def asyncTearDown(self):
        await self.client.stop()
        await self.server.stop()

    def on_notification(self, method, params):
        self.notifications.append((method, params))

    def handle(self, conn, message):
        method = message["method"]
        params = message.get("params") or {}
        if method == "echo":
            return {"echo": params}
        if method == "delayed":
            async def later():
                await asyncio.sleep(float(params.get("delay", 0.05)))
                return {"value": params.get("value")}
            return later()
        if method == "fail":
            raise FakeRpcError(-32000, "boom")
        return {"ok": True}

    async def on_request(self, request_id, method, params):
        self.requests.append((request_id, method, params))
        if method == "item/commandExecution/requestApproval":
            await asyncio.sleep(0.02)
            return {"decision": "accept"}
        raise RpcError(-32601, f"PocketDex does not support {method}")

    async def test_handshake_and_multiplexed_calls(self):
        first = self.server.requests[0]
        self.assertEqual(first["method"], "initialize")
        self.assertEqual(first["params"]["clientInfo"]["name"], "pocketdex")
        self.assertEqual(first["params"]["clientInfo"]["title"], "PocketDex")
        self.assertIn("capabilities", first["params"])
        self.assertTrue(any(m["method"] == "initialized" for m in self.server.notifications_from_client))
        self.assertTrue(self.client.connected)
        self.assertEqual(self.states[-1][0], True)

        echoed = await self.client.call("echo", {"a": 1})
        self.assertEqual(echoed, {"echo": {"a": 1}})
        # Concurrent calls answered out of order are matched by id.
        slow, fast, third = await asyncio.gather(
            self.client.call("delayed", {"delay": 0.12, "value": "slow"}, timeout=2),
            self.client.call("delayed", {"delay": 0.01, "value": "fast"}, timeout=2),
            self.client.call("echo", {"n": 3}, timeout=2),
        )
        self.assertEqual(slow, {"value": "slow"})
        self.assertEqual(fast, {"value": "fast"})
        self.assertEqual(third, {"echo": {"n": 3}})

    async def test_rpc_error_raises(self):
        with self.assertRaises(RpcError) as ctx:
            await self.client.call("fail", {})
        self.assertEqual(ctx.exception.code, -32000)
        self.assertEqual(ctx.exception.message, "boom")

    async def test_call_timeout(self):
        with self.assertRaises(AppServerError):
            await self.client.call("delayed", {"delay": 0.5, "value": "x"}, timeout=0.05)

    async def test_notifications_reach_callback(self):
        await self.server.send_notification("turn/started", {"threadId": "thr_1", "turn": {"id": "turn_1"}})
        for _ in range(200):
            if self.notifications:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.notifications[0][0], "turn/started")
        self.assertEqual(self.notifications[0][1]["threadId"], "thr_1")

    async def test_server_requests_and_unknown_method_fails_closed(self):
        await self.server.send_request(
            77, "item/commandExecution/requestApproval", {"threadId": "thr_1", "command": "rm -rf tmp"}
        )
        response = await self.server.wait_for_response(77)
        self.assertEqual(response["result"], {"decision": "accept"})
        self.assertEqual(self.requests[0][0], 77)

        await self.server.send_request(78, "item/tool/requestUserInput", {"threadId": "thr_1"})
        rejected = await self.server.wait_for_response(78)
        self.assertEqual(rejected["error"]["code"], -32601)
        self.assertIn("does not support", rejected["error"]["message"])

    async def test_disconnect_fails_pending_and_reconnects(self):
        pending_task = asyncio.create_task(self.client.call("delayed", {"delay": 2.0, "value": "never"}, timeout=5))
        await self.server.wait_for_request("delayed")
        await self.server.last_conn.close()
        with self.assertRaises(AppServerDisconnected):
            await pending_task
        for _ in range(400):
            if self.client.connected and len(self.server.connections) >= 2:
                break
            await asyncio.sleep(0.02)
        self.assertTrue(self.client.connected, "client did not reconnect")
        self.assertGreaterEqual(len(self.server.connections), 2)
        connected_states = [state[0] for state in self.states]
        self.assertEqual(connected_states[0], True)
        self.assertIn(False, connected_states)
        self.assertEqual(connected_states[-1], True)
        echoed = await self.client.call("echo", {"after": "reconnect"}, timeout=2)
        self.assertEqual(echoed, {"echo": {"after": "reconnect"}})

    async def test_call_before_connect_raises(self):
        client = AppServerClient(Path(self.tmp.name) / "missing.sock")
        with self.assertRaises(AppServerDisconnected):
            await client.call("echo", {})


if __name__ == "__main__":
    unittest.main()