import asyncio
import json
import struct
from unittest.mock import AsyncMock, Mock, patch

import requests
from django.test import Client, SimpleTestCase, override_settings
from websockets.asyncio.server import serve

from . import handlers
from .link import CONNECTED, DISCONNECTED, KICKED, AcmsLink, FrameError, parse_frame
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


def acms_reply(status=200, body=None, text=None):
    response = Mock(
        status_code=status, text=text if text is not None else json.dumps(body)
    )
    response.json.side_effect = (
        (lambda: body) if body is not None else ValueError("not json")
    )
    return response


@override_settings(ACMS_COMMANDS_URL="http://acms:8091/")
class AcmsCommandsTest(SimpleTestCase):
    def _post(self, path, body=None, reply=None, error=None):
        with patch("acms.views.requests.post") as post:
            post.return_value = reply or acms_reply(
                body={"success": True, "message": "done"}
            )
            post.side_effect = error
            response = Client().post(
                f"/api/acms/{path}",
                json.dumps(body) if body is not None else "",
                content_type="application/json",
            )
        return response, post

    def test_endpoints_forward_body_to_acms(self):
        cases = [
            ("prepare_takeoff", {"altitude": 10}),
            (
                "add_route",
                {
                    "waypoints": [
                        {"latitude": 49.1, "longitude": -123.1, "altitude": 30}
                    ],
                    "append": True,
                },
            ),
            ("set_mode", {"mode": "guided"}),
            ("arm", {"arm": True}),
            ("start_mission", None),
            ("rtl", None),
            ("autonomous_pickup", {"detection_id": 7, "target": [1.0, 2.0, 0.1]}),
        ]
        for path, body in cases:
            with self.subTest(path=path):
                response, post = self._post(path, body)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"success": True, "message": "done"})
                self.assertEqual(post.call_args.args[0], f"http://acms:8091/{path}")
                sent = post.call_args.kwargs["data"]
                self.assertEqual(json.loads(sent) if sent else None, body)

    def test_acms_status_and_message_relayed(self):
        for status in (400, 502, 503, 504):
            with self.subTest(status=status):
                reply = acms_reply(status, {"success": False, "message": "not armed"})
                response, _ = self._post("start_mission", reply=reply)
                self.assertEqual(response.status_code, status)
                self.assertEqual(
                    response.json(), {"success": False, "message": "not armed"}
                )

    def test_unreachable_is_503(self):
        response, _ = self._post("rtl", error=requests.ConnectionError("refused"))
        self.assertEqual(response.status_code, 503)
        self.assertIn("cannot reach ACMS", response.json()["message"])

    def test_timeout_is_504(self):
        response, _ = self._post("rtl", error=requests.ReadTimeout())
        self.assertEqual(response.status_code, 504)

    def test_non_json_reply_is_502(self):
        response, _ = self._post(
            "rtl", reply=acms_reply(500, text="Internal Server Error")
        )
        self.assertEqual(response.status_code, 502)
        self.assertFalse(response.json()["success"])

    def test_get_not_allowed(self):
        self.assertEqual(Client().get("/api/acms/rtl").status_code, 405)


def encode_frame(type_, data, payload=None):
    header = json.dumps({"type": type_, "data": data})
    if payload is None:
        return header
    return struct.pack(">I", len(header.encode())) + header.encode() + payload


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


class DispatchTest(SimpleTestCase):
    async def test_dispatch_by_type(self):
        link = AcmsLink("ws://unused")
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
        link = AcmsLink("ws://unused")

        @link.on("boom")
        async def boom(data, payload):
            raise RuntimeError("handler bug")

        with self.assertLogs("acms.link", "WARNING") as logs:
            await link.dispatch(encode_frame("mystery", {}))
            await link.dispatch(encode_frame("mystery", {}))
            await link.dispatch("garbage")
            await link.dispatch(encode_frame("boom", {}))
        self.assertEqual(sum("mystery" in line for line in logs.output), 1)
        self.assertTrue(any("malformed" in line for line in logs.output))
        self.assertTrue(any("handler bug" in line for line in logs.output))


class FakeAcms:
    """WebSocket server that runs `script(ws, connection_number)` for each connection."""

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


def fast_link(url):
    return AcmsLink(url, min_backoff=0.05, max_backoff=0.1)


class ConnectionLoopTest(SimpleTestCase):
    def make_link(self, url):
        link = fast_link(url)
        self.states = []

        @link.on_status
        async def record(status):
            self.states.append(status["state"])

        return link

    async def test_kicked_4001_does_not_reconnect(self):
        async def script(ws, n):
            await ws.send(encode_frame("hello", {}))
            await asyncio.sleep(0.1)
            await ws.close(4001, "newer client")

        async with FakeAcms(script) as server:
            link = self.make_link(server.url)
            received = []

            @link.on("hello")
            async def on_hello(data, payload):
                received.append(data)

            with self.assertLogs("acms.link", "ERROR") as logs:
                await asyncio.wait_for(link.start(), 3)
            await asyncio.sleep(0.3)
            self.assertEqual(server.connections, 1)
        self.assertEqual(received, [{}])
        self.assertTrue(any("kicked" in line for line in logs.output))
        self.assertEqual(link.status["state"], KICKED)
        self.assertEqual(self.states[-1], KICKED)

    async def test_reconnects_after_other_close_codes(self):
        async def script(ws, n):
            if n == 1:
                await ws.close(1011, "server error")
            elif n == 2:
                await ws.close(1000)
            else:
                await ws.wait_closed()

        async with FakeAcms(script) as server:
            link = self.make_link(server.url)
            link.start()
            try:
                await wait_until(
                    lambda: server.connections == 3
                    and link.status["state"] == CONNECTED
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

            @link.on_connect
            async def connected():
                log.append("connect")

            @link.on("hello")
            async def on_hello(data, payload):
                log.append(data["n"])

            link.start()
            try:
                await wait_until(lambda: len(log) == 4)
            finally:
                await link.stop()
        self.assertEqual(log, ["connect", 1, "connect", 2])

    async def test_retries_when_unreachable(self):
        link = fast_link("ws://127.0.0.1:1/ws")
        with self.assertLogs("acms.link", "WARNING") as logs:
            link.start()
            try:
                await wait_until(lambda: len(logs.output) >= 2)
            finally:
                await link.stop()
        self.assertTrue(all("cannot connect" in line for line in logs.output))
        self.assertIn("cannot connect", link.status["reason"])


class DetectionStoreTest(SimpleTestCase):
    def test_capacity_evicts_oldest_and_replace_keeps_position(self):
        store = DetectionStore(capacity=2)
        self.assertEqual(store.add(Detection(1, {}, b"1")), [])
        self.assertEqual(store.add(Detection(2, {}, b"2")), [])
        self.assertEqual(store.add(Detection(1, {}, b"1b")), [])
        self.assertEqual(store.add(Detection(3, {}, b"3")), [1])
        self.assertEqual([d.detection_id for d in store.list()], [2, 3])
        self.assertEqual(store.add(Detection(2, {}, b"2b")), [])
        self.assertEqual(store.get(2).jpeg, b"2b")
        self.assertIsNotNone(store.remove(2))
        self.assertIsNone(store.remove(2))


class HandlersAndEndpointsTest(SimpleTestCase):
    def setUp(self):
        handlers.detections.clear()
        emit = patch("acms.handlers.sio.emit", new_callable=AsyncMock)
        self.emit = emit.start()
        self.addCleanup(emit.stop)
        self.addCleanup(handlers.detections.clear)

    @property
    def sent(self):
        return [c.args for c in self.emit.await_args_list]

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
        self.assertEqual(len(self.sent), n)

    async def test_connect_clears_store_and_emits_event(self):
        await handlers.acms.dispatch(
            encode_frame("detection_confirmed", DETECTION, JPEG)
        )
        self.assertEqual(len(handlers.detections), 1)
        await handlers.clear_detections()
        self.assertEqual(len(handlers.detections), 0)
        self.assertEqual(self.sent[-1], ("detections_cleared", {}))

    async def test_reconfirm_keeps_received_at_and_order(self):
        for i in (1, 2):
            await handlers.acms.dispatch(
                encode_frame(
                    "detection_confirmed", {**DETECTION, "detection_id": i}, JPEG
                )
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
