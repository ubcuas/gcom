import asyncio
import json
import struct
from unittest.mock import AsyncMock

from django.test import Client, SimpleTestCase
from websockets.asyncio.server import serve

from . import handlers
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
from .store import Detection, DetectionStore

JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"
DETECTION = {
    "detection_id": 3,
    "bbox": [10, 20, 50, 80],
    "image_width": 848,
    "image_height": 480,
    "confidence": 0.9,
    "stamp": 12.5,
    "target": [1.0, 2.0, 0.1],
    "drone_position": [1.2, 2.1, 3.0],
}


class FrameParsingTest(SimpleTestCase):
    def test_text_frame(self):
        self.assertEqual(
            parse_frame('{"type": "pickup_status", "data": {"state": "flying"}}'),
            ("pickup_status", {"state": "flying"}, None),
        )

    def test_binary_frame(self):
        header = json.dumps({"type": "detection_confirmed", "data": DETECTION}).encode()
        frame = struct.pack(">I", len(header)) + header + JPEG
        self.assertEqual(parse_frame(frame), ("detection_confirmed", DETECTION, JPEG))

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


class DetectionStoreTest(SimpleTestCase):
    def test_capacity_evicts_oldest_and_replace_keeps_position(self):
        store = DetectionStore(capacity=2)
        self.assertEqual(store.add(Detection(1, {}, b"1")), [])
        self.assertEqual(store.add(Detection(2, {}, b"2")), [])
        self.assertEqual(store.add(Detection(1, {}, b"1b")), [])  # replace, still oldest
        self.assertEqual(store.add(Detection(3, {}, b"3")), [1])
        self.assertEqual([d.detection_id for d in store.list()], [2, 3])
        self.assertEqual(store.add(Detection(2, {}, b"2b")), [])
        self.assertEqual(store.get(2).jpeg, b"2b")
        self.assertIsNotNone(store.remove(2))
        self.assertIsNone(store.remove(2))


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


class HandlersAndEndpointsTest(SimpleTestCase):
    def setUp(self):
        handlers.detections.clear()
        self.sent = []
        self._send = handlers.relay.send
        handlers.relay.send = lambda event, data: self.sent.append((event, data))

    def tearDown(self):
        handlers.relay.send = self._send
        handlers.detections.clear()

    async def test_confirm_then_drop(self):
        await handlers.acms.dispatch(
            encode_frame("detection_confirmed", DETECTION, JPEG)
        )
        event, data = self.sent[-1]
        self.assertEqual(event, "detection_confirmed")
        self.assertEqual(data["image"], JPEG)
        self.assertEqual(data["bbox"], DETECTION["bbox"])
        self.assertEqual(data["target"], DETECTION["target"])
        self.assertEqual(data["drone_position"], DETECTION["drone_position"])

        await handlers.acms.dispatch(
            encode_frame("detection_dropped", {"detection_id": 3})
        )
        self.assertEqual(
            self.sent[-1], ("detection_dropped", {"detection_id": 3, "reason": "acms"})
        )
        self.assertEqual(len(handlers.detections), 0)

        n = len(self.sent)
        await handlers.acms.dispatch(
            encode_frame("detection_dropped", {"detection_id": 99})
        )
        self.assertEqual(len(self.sent), n)  # unknown id: nothing relayed

    async def test_connect_clears_store_and_emits_event(self):
        await handlers.acms.dispatch(
            encode_frame("detection_confirmed", DETECTION, JPEG)
        )
        self.assertEqual(len(handlers.detections), 1)
        await handlers.acms._notify_connected()
        self.assertEqual(len(handlers.detections), 0)
        self.assertEqual(self.sent[-1], ("detections_cleared", {}))

    async def test_reconfirm_keeps_received_at_and_order(self):
        for i in (1, 2):
            await handlers.acms.dispatch(
                encode_frame("detection_confirmed", {**DETECTION, "detection_id": i}, JPEG)
            )
        first_seen = handlers.detections.get(1).received_at
        await handlers.acms.dispatch(
            encode_frame("detection_confirmed", {**DETECTION, "detection_id": 1}, JPEG)
        )
        self.assertEqual(handlers.detections.get(1).received_at, first_seen)
        self.assertEqual([d.detection_id for d in handlers.detections.list()], [1, 2])

    async def test_pickup_status_relayed(self):
        status = {"detection_id": 3, "state": "descending", "message": "2 m to go"}
        await handlers.acms.dispatch(encode_frame("pickup_status", status))
        self.assertEqual(self.sent, [("pickup_status", status)])

    async def test_eviction_emits_drop(self):
        for i in range(handlers.MAX_DETECTIONS + 1):
            await handlers.acms.dispatch(
                encode_frame(
                    "detection_confirmed", {**DETECTION, "detection_id": i}, JPEG
                )
            )
        self.assertIn(
            ("detection_dropped", {"detection_id": 0, "reason": "evicted"}), self.sent
        )
        self.assertEqual(len(handlers.detections), handlers.MAX_DETECTIONS)

    def test_detections_endpoints(self):
        asyncio.run(
            handlers.acms.dispatch(encode_frame("detection_confirmed", DETECTION, JPEG))
        )
        body = Client().get("/api/acms/detections").json()
        [detection] = body["detections"]
        self.assertEqual(detection["detection_id"], 3)
        self.assertEqual(detection["bbox"], [10, 20, 50, 80])
        self.assertEqual(detection["target"], [1.0, 2.0, 0.1])
        self.assertTrue(detection["image_url"].endswith("/api/acms/detections/3/image"))
        self.assertNotIn("image", detection)

        image = Client().get("/api/acms/detections/3/image")
        self.assertEqual(image["Content-Type"], "image/jpeg")
        self.assertEqual(image.content, JPEG)
        self.assertEqual(Client().get("/api/acms/detections/99/image").status_code, 404)

    def test_link_status_endpoint(self):
        body = Client().get("/api/acms/link_status").json()
        self.assertIn(
            body["state"], {"connecting", "connected", "disconnected", "kicked"}
        )
        self.assertIn("reason", body)
