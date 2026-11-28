import asyncio
import json
from http import HTTPStatus
from unittest import mock

from django.test import SimpleTestCase, override_settings
from websockets.asyncio.server import serve

from mapping import aeac_forwarder
from mapping.aeac_forwarder import AeacForwarder, build_url

from . import state

TRAFFIC = {
    "siteId": "test-site",
    "aircraft": [
        {"aircraftIndex": 0, "horizontalKeepAway": 50, "verticalKeepAway": 20},
    ],
}


def run_async(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=10))


class StateTests(SimpleTestCase):
    def setUp(self):
        state.reset()

    def test_snapshot_before_any_data_is_stale_with_no_traffic(self):
        snap = state.snapshot()
        self.assertIsNone(snap["traffic"])
        self.assertIsNone(snap["receivedAt"])
        self.assertTrue(snap["stale"])

    @override_settings(AEAC_STALE_SECONDS=5)
    def test_fresh_then_stale(self):
        with mock.patch("aeac_stream.state.time.time", return_value=1000.0):
            state.set_traffic(TRAFFIC)
        with mock.patch("aeac_stream.state.time.time", return_value=1003.0):
            self.assertFalse(state.snapshot()["stale"])
        with mock.patch("aeac_stream.state.time.time", return_value=1006.0):
            self.assertTrue(state.snapshot()["stale"])

    def test_snapshot_is_a_copy(self):
        state.set_traffic(TRAFFIC)
        state.snapshot()["traffic"]["aircraft"].clear()
        self.assertEqual(len(state.snapshot()["traffic"]["aircraft"]), 1)


class MessageTests(SimpleTestCase):
    def setUp(self):
        state.reset()
        self.updates = 0

        async def on_update():
            self.updates += 1

        self.forwarder = AeacForwarder("ws://unused", on_update=on_update)

    def test_traffic_event_updates_state_and_notifies(self):
        run_async(self.forwarder.handle(json.dumps({"event": "traffic", "payload": TRAFFIC})))
        self.assertEqual(state.snapshot()["traffic"], TRAFFIC)
        self.assertEqual(self.updates, 1)

    def test_telemetry_ack_is_counted(self):
        run_async(self.forwarder.handle(json.dumps({"event": "telemetry_ack"})))
        self.assertEqual(self.forwarder.acked, 1)
        self.assertEqual(self.updates, 0)

    def test_garbage_is_ignored(self):
        run_async(self.forwarder.handle("not json"))
        run_async(self.forwarder.handle("[1, 2]"))
        self.assertIsNone(state.snapshot()["traffic"])
        self.assertEqual(self.updates, 0)

    def test_send_without_connection_returns_false(self):
        self.assertFalse(run_async(self.forwarder.send_telemetry({"uavId": "x"})))

    def test_build_url_encodes_token(self):
        self.assertEqual(
            build_url("wss://x/prod", "a b/c="),
            "wss://x/prod?Authorization=a%20b%2Fc%3D",
        )
        self.assertEqual(
            build_url("wss://x/prod?foo=1", "t"),
            "wss://x/prod?foo=1&Authorization=t",
        )


class ConnectionTests(SimpleTestCase):
    def setUp(self):
        state.reset()

    def test_receives_traffic_sends_telemetry_and_reconnects(self):
        connections = []
        received = []

        async def handler(ws):
            connections.append(ws)
            await ws.send(json.dumps({"event": "traffic", "payload": TRAFFIC}))
            if len(connections) == 1:
                await ws.close()
                return
            async for raw in ws:
                received.append(json.loads(raw))
                await ws.send(json.dumps({"event": "telemetry_ack"}))

        async def scenario():
            statuses = []

            async def on_update():
                statuses.append(state.get_connection())

            with mock.patch.object(aeac_forwarder, "RECONNECT_DELAY_S", 0.05):
                async with serve(handler, "127.0.0.1", 0) as server:
                    port = server.sockets[0].getsockname()[1]
                    forwarder = AeacForwarder(f"ws://127.0.0.1:{port}", on_update=on_update)
                    task = asyncio.create_task(forwarder.run())
                    while len(connections) < 2 or forwarder.ws is None:
                        await asyncio.sleep(0.02)
                    self.assertTrue(await forwarder.send_telemetry({"uavId": "TEAM-UAV-01"}))
                    while forwarder.acked < 1:
                        await asyncio.sleep(0.02)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
            return statuses

        statuses = run_async(scenario())
        self.assertIn(state.DISCONNECTED, statuses)
        self.assertEqual(len(connections), 2)
        self.assertEqual(received, [{"action": "telemetry", "data": {"uavId": "TEAM-UAV-01"}}])
        self.assertEqual(state.snapshot()["traffic"], TRAFFIC)

    def test_rejected_token_stops_without_retrying(self):
        attempts = []

        def reject(connection, request):
            attempts.append(request)
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")

        async def handler(ws):
            await ws.wait_closed()

        async def scenario():
            async with serve(handler, "127.0.0.1", 0, process_request=reject) as server:
                port = server.sockets[0].getsockname()[1]
                await AeacForwarder(f"ws://127.0.0.1:{port}").run()

        run_async(scenario())
        self.assertEqual(len(attempts), 1)
        self.assertEqual(state.get_connection(), state.AUTH_FAILED)


class StartupTests(SimpleTestCase):
    def setUp(self):
        state.reset()
        patcher = mock.patch.multiple(aeac_forwarder, forwarder=None, task=None, disabled=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    @override_settings(AEAC_CONNECTION_TOKEN="")
    def test_missing_token_disables_connection(self):
        async def scenario():
            return aeac_forwarder.ensure_started()

        self.assertIsNone(run_async(scenario()))
        self.assertEqual(state.get_connection(), state.DISABLED)

    @override_settings(AEAC_CONNECTION_TOKEN="t", AEAC_WEBSOCKET_URL="ws://unused")
    def test_auth_failure_is_not_restarted_by_telemetry(self):
        async def scenario():
            with mock.patch.object(AeacForwarder, "run", new=mock.AsyncMock()) as run:
                first = aeac_forwarder.ensure_started()
                await asyncio.sleep(0)
                state.set_connection(state.AUTH_FAILED)
                second = aeac_forwarder.ensure_started()
                await asyncio.sleep(0)
                return first, second, run.await_count

        first, second, runs = run_async(scenario())
        self.assertIs(first, second)
        self.assertEqual(runs, 1)
