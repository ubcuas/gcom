import asyncio
import json
from contextlib import suppress
from urllib.parse import quote

from django.conf import settings
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from aeac_stream import state

RECONNECT_DELAY_S = 1
MAX_RECONNECT_DELAY_S = 10
AUTH_FAILURE_CODES = (401, 403)


def build_url(url, token):
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}Authorization={quote(token, safe='')}"


async def _noop():
    pass


class AeacForwarder:
    def __init__(self, url, on_update=None):
        self.url = url
        self.ws = None
        self.on_update = on_update or _noop
        self.sent = 0
        self.acked = 0

    async def send_telemetry(self, telemetry):
        if self.ws is None:
            return False

        try:
            await self.ws.send(json.dumps({"action": "telemetry", "data": telemetry}))
            self.sent += 1
            return True
        except ConnectionClosed:
            return False

    async def set_connection(self, status):
        state.set_connection(status)
        await self.on_update()

    async def run(self):
        delay = RECONNECT_DELAY_S

        while True:
            await self.set_connection(state.CONNECTING)
            try:
                async with connect(self.url, ping_interval=None) as ws:
                    self.ws = ws
                    delay = RECONNECT_DELAY_S
                    print("[AEAC] Connected")
                    await self.set_connection(state.CONNECTED)

                    async for raw in ws:
                        await self.handle(raw)

                print("[AEAC] Server closed the connection")
            except asyncio.CancelledError:
                raise
            except InvalidStatus as e:
                code = e.response.status_code
                if code in AUTH_FAILURE_CODES:
                    self.ws = None
                    print(f"[AEAC] Token rejected (HTTP {code}), not retrying")
                    await self.set_connection(state.AUTH_FAILED)
                    return
                print(f"[AEAC] Handshake rejected (HTTP {code})")
            except Exception as e:
                print(f"[AEAC] Connection lost ({type(e).__name__})")
            finally:
                self.ws = None

            await self.set_connection(state.DISCONNECTED)
            print(f"[AEAC] Reconnecting in {delay}s")
            await asyncio.sleep(delay)
            delay = min(delay * 2, MAX_RECONNECT_DELAY_S)

    async def handle(self, raw):
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            print("[AEAC] Dropped non-JSON message")
            return

        if not isinstance(message, dict):
            return

        event = message.get("event")

        if event == "telemetry_ack":
            self.acked += 1
        elif event == "traffic":
            state.set_traffic(message.get("payload"))
            await self.on_update()
        elif event == "infraction":
            print(f"[AEAC] INFRACTION: {message}")
        elif event == "error":
            print(f"[AEAC] Server error: {message.get('message', message)}")
        else:
            print(f"[AEAC] {event}: {message}")


forwarder = None
task = None
disabled = False


def get_forwarder():
    return forwarder


def ensure_started():
    global forwarder, task, disabled

    if disabled:
        return None

    if forwarder is None:
        token = settings.AEAC_CONNECTION_TOKEN
        if not token:
            print("[AEAC] AEAC_CONNECTION_TOKEN not set; AEAC connection disabled")
            disabled = True
            state.set_connection(state.DISABLED)
            return None

        from websocket_connection.sockets import broadcast_aeac_traffic

        url = build_url(settings.AEAC_WEBSOCKET_URL, token)
        forwarder = AeacForwarder(url, on_update=broadcast_aeac_traffic)

    if task is None or (task.done() and state.get_connection() != state.AUTH_FAILED):
        task = asyncio.get_running_loop().create_task(forwarder.run())

    return forwarder


async def start():
    ensure_started()


async def stop():
    global task

    if task is None:
        return

    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    task = None
