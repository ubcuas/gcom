import asyncio
import json
import struct
from unittest.mock import AsyncMock

from django.test import Client, SimpleTestCase
from websockets.asyncio.server import serve

from .link import (
    CONNECTED,
    DISCONNECTED,
    KICKED,
    AcmsLink,
    FrameError,
    encode_frame,
    parse_frame,
    ws_url_from_commands_url,
)
from .relay import FrontendRelay

PAYLOAD = b"\x00\x01binary-payload"
DATA = {"id": 3, "values": [1.0, 2.0]}


class FrameParsingTest(SimpleTestCase):
    def test_text_frame(self):
        self.assertEqual(
            parse_frame('{"type": "status", "data": {"state": "flying"}}'),
            ("status", {"state": "flying"}, None),
        )

    def test_binary_frame(self):
        header = json.dumps({"type": "thing", "data": DATA}).encode()
        frame = struct.pack(">I", len(header)) + header + PAYLOAD
        self.assertEqual(parse_frame(frame), ("thing", DATA, PAYLOAD))

    def test_encode_round_trip(self):
        self.assertEqual(
            parse_frame(encode_frame("a", {"x": 1}, b"\x00\x01")),
            ("a", {"x": 1}, b"\x00\x01"),
        )
        self.assertEqual(
            parse_frame(encode_frame("a", {"x": 1})), ("a", {"x": 1}, None)
        )

    def test_missing_data_is_empty(self):
        self.assertEqual(parse_frame('{"type": "x"}'), ("x", {}, None))

    def test_malformed(self):
        for frame in [
            "not json",
            '{"data": {}}',
            '{"type": "x", "data": 5}',
            b"\x00\x00",
            struct.pack(">I", 100) + b"{}",
            struct.pack(">I", 3) + b"\xff\xfe\xfd",
        ]:
            with self.subTest(frame=frame), self.assertRaises(FrameError):
                parse_frame(frame)

    def test_ws_url_default(self):
        self.assertEqual(
            ws_url_from_commands_url("http://10.0.0.5:8091"), "ws://10.0.0.5:8091/ws"
        )
        self.assertEqual(ws_url_from_commands_url("https://acms/"), "wss://acms/ws")


class DispatchTest(SimpleTestCase):
    async def test_dispatch_by_type(self):
        link = AcmsLink()
        calls = []

        @link.on("a")
        async def on_a(data, payload):
            calls.append(("a", data, payload))

        @link.on("b")
        async def on_b(data, payload):
            calls.append(("b", data, payload))

        await link.dispatch(encode_frame("b", {"n": 1}, b"img"))
        await link.dispatch(encode_frame("a", {"n": 2}))
        self.assertEqual(calls, [("b", {"n": 1}, b"img"), ("a", {"n": 2}, None)])

    async def test_unknown_type_logged_once_and_bad_input_survives(self):
        link = AcmsLink()

        @link.on("boom")
        async def boom(data, payload):
            raise RuntimeError("handler bug")

        with self.assertLogs("acms_link.link", "WARNING") as logs:
            await link.dispatch(encode_frame("mystery", {}))
            await link.dispatch(encode_frame("mystery", {}))
            await link.dispatch("garbage")
            await link.dispatch(encode_frame("boom", {}))
        self.assertEqual(sum("mystery" in line for line in logs.output), 1)
        self.assertTrue(any("malformed" in line for line in logs.output))
        self.assertTrue(any("handler bug" in line for line in logs.output))


class FakeAcms:
    """WebSocket server that runs `script(ws)` for each connection."""

    def __init__(self, script):
        self.script = script
        self.connections = 0

    async def _handler(self, ws):
        self.connections += 1
        await self.script(ws, self.connections)

    async def __aenter__(self):
        self._server = await serve(self._handler, "127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self._server.sockets[0].getsockname()[1]}/ws"
        return self

    async def __aexit__(self, *exc):
        self._server.close()
        await self._server.wait_closed()


async def wait_until(predicate, timeout=3.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


class ConnectionLoopTest(SimpleTestCase):
    def make_link(self, url):
        link = AcmsLink(url, min_backoff=0.05, max_backoff=0.1)
        self.states = []
        link.on_status(lambda s: self.states.append(s["state"]))
        return link

    async def test_kicked_4001_does_not_reconnect(self):
        async def script(ws, n):
            await ws.send(encode_frame("hello", {}))
            # websockets 13 discards frames still buffered when the close arrives
            await asyncio.sleep(0.1)
            await ws.close(4001, "newer client")

        async with FakeAcms(script) as server:
            link = self.make_link(server.url)
            received = []
            link.on("hello")(AsyncMock(side_effect=lambda d, p: received.append(d)))
            with self.assertLogs("acms_link.link", "ERROR") as logs:
                await asyncio.wait_for(link.start(), 3)  # run() returns by itself
            await asyncio.sleep(0.3)  # several backoff periods: still no new connection
            self.assertEqual(server.connections, 1)
        self.assertEqual(received, [{}])
        self.assertEqual(link.status["state"], KICKED)
        self.assertIn("4001", link.status["reason"])
        self.assertTrue(any("Kicked off ACMS" in line for line in logs.output))
        self.assertEqual(self.states[-1], KICKED)

    async def test_reconnects_after_other_close_codes(self):
        async def script(ws, n):
            if n == 1:
                await ws.close(1011, "server error")
            elif n == 2:
                await ws.close(1000)
            else:
                await ws.wait_closed()  # stay open

        async with FakeAcms(script) as server:
            link = self.make_link(server.url)
            link.start()
            try:
                await wait_until(
                    lambda: (
                        server.connections == 3 and link.status["state"] == CONNECTED
                    )
                )
            finally:
                await link.stop()
        self.assertIn(DISCONNECTED, self.states)
        self.assertNotIn(KICKED, self.states)

    async def test_on_connect_runs_each_connect_before_frames(self):
        async def script(ws, n):
            await ws.send(encode_frame("hello", {"n": n}))
            await asyncio.sleep(0.1)
            if n == 1:
                await ws.close(1000)
            else:
                await ws.wait_closed()

        async with FakeAcms(script) as server:
            link = self.make_link(server.url)
            log = []
            link.on_connect(lambda: log.append("connect"))
            link.on("hello")(AsyncMock(side_effect=lambda d, p: log.append(d["n"])))
            link.start()
            try:
                await wait_until(lambda: len(log) == 4)
            finally:
                await link.stop()
        self.assertEqual(log, ["connect", 1, "connect", 2])

    async def test_retries_when_unreachable(self):
        link = self.make_link("ws://127.0.0.1:1/ws")
        link.start()
        try:
            await wait_until(lambda: self.states.count(DISCONNECTED) >= 2)
        finally:
            await link.stop()
        self.assertIn("cannot connect", link.status["reason"])


class RelayTest(SimpleTestCase):
    async def test_bounded_queue_drops_oldest(self):
        sio = AsyncMock()
        relay = FrontendRelay(sio, maxsize=2)
        relay.start()
        relay._task.cancel()  # hold the queue so it fills
        for i in range(4):
            relay.send("e", i)
        self.assertEqual(relay.dropped, 2)
        self.assertEqual([relay._queue.get_nowait()[1] for _ in range(2)], [2, 3])
        await relay.stop()

    async def test_emits_in_order(self):
        sio = AsyncMock()
        relay = FrontendRelay(sio)
        relay.start()
        relay.send("a", 1)
        relay.send("b", 2)
        await wait_until(lambda: sio.emit.await_count == 2)
        await relay.stop()
        self.assertEqual(
            [c.args for c in sio.emit.await_args_list], [("a", 1), ("b", 2)]
        )


class EndpointsTest(SimpleTestCase):
    def test_link_status_endpoint(self):
        body = Client().get("/api/acms/link_status").json()
        self.assertIn(
            body["state"], {"connecting", "connected", "disconnected", "kicked"}
        )
        self.assertIn("reason", body)
