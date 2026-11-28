import asyncio
import json
import logging
import struct
import time
from collections.abc import Awaitable, Callable
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)

KICKED_CLOSE_CODE = 4001
CONNECT_TIMEOUT_S = 5.0
HEADER_LEN = struct.Struct(">I")

CONNECTING = "connecting"
CONNECTED = "connected"
DISCONNECTED = "disconnected"
KICKED = "kicked"

Handler = Callable[[dict[str, Any], bytes | None], Awaitable[None]]
Listener = Callable[..., Awaitable[None]]


class FrameError(ValueError):
    """A frame that does not follow the text/binary message format."""


def parse_frame(raw: str | bytes) -> tuple[str, dict[str, Any], bytes | None]:
    """Split a text or binary frame into (type, data, payload); payload is None for text frames."""
    header, payload = _split_binary(raw) if isinstance(raw, bytes) else (raw, None)
    try:
        message = json.loads(header)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise FrameError(f"header is not JSON: {e}") from e
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise FrameError("message has no string 'type'")
    data = message.get("data") or {}
    if not isinstance(data, dict):
        raise FrameError("'data' is not an object")
    return message["type"], data, payload


def _split_binary(raw: bytes) -> tuple[bytes, bytes]:
    if len(raw) < HEADER_LEN.size:
        raise FrameError(f"binary frame too short ({len(raw)} bytes)")
    (header_len,) = HEADER_LEN.unpack_from(raw)
    end = HEADER_LEN.size + header_len
    if end > len(raw):
        raise FrameError(f"header length {header_len} exceeds frame size {len(raw)}")
    return raw[HEADER_LEN.size : end], raw[end:]


class AcmsLink:
    """Persistent WebSocket to ACMS's GCS-data server that dispatches its messages by type."""

    def __init__(
        self, url: str, *, min_backoff: float = 0.5, max_backoff: float = 10.0
    ):
        self.url = url
        self.min_backoff = min_backoff
        self.max_backoff = max_backoff
        self._handlers: dict[str, Handler] = {}
        self._status_listeners: list[Listener] = []
        self._connect_listeners: list[Listener] = []
        self._unknown_types: set[str] = set()
        self._task: asyncio.Task | None = None
        self.status = self._make_status(DISCONNECTED, "not started")

    def on(self, type_: str) -> Callable[[Handler], Handler]:
        """Decorator: call `handler(data, payload)` for every message of this type."""

        def register(handler: Handler) -> Handler:
            self._handlers[type_] = handler
            return handler

        return register

    def on_status(self, listener: Listener) -> Listener:
        """Decorator: await `listener(status)` whenever the link state changes."""
        self._status_listeners.append(listener)
        return listener

    def on_connect(self, listener: Listener) -> Listener:
        """Decorator: await `listener()` after each successful connect, before its first frame."""
        self._connect_listeners.append(listener)
        return listener

    def _make_status(self, state: str, reason: str) -> dict[str, Any]:
        return {"state": state, "reason": reason, "url": self.url, "since": time.time()}

    async def _set_status(self, state: str, reason: str = "") -> None:
        self.status = self._make_status(state, reason)
        await _notify(self._status_listeners, dict(self.status))

    async def dispatch(self, raw: str | bytes) -> None:
        """Parse one frame and run its handler. Bad frames and handler errors are logged."""
        try:
            type_, data, payload = parse_frame(raw)
        except FrameError as e:
            logger.warning("Ignoring malformed frame from ACMS: %s", e)
            return
        handler = self._handlers.get(type_)
        if handler is None:
            if type_ not in self._unknown_types:
                self._unknown_types.add(type_)
                logger.warning(
                    "No handler for ACMS message type %r (logged once)", type_
                )
            return
        try:
            await handler(data, payload)
        except Exception:
            logger.exception("ACMS handler for %r failed", type_)

    async def run(self) -> None:
        """Stay connected, reconnecting with backoff, until kicked (close code 4001) or cancelled."""
        backoff = self.min_backoff
        while True:
            await self._set_status(CONNECTING, f"connecting to {self.url}")
            try:
                ws = await asyncio.wait_for(
                    connect(self.url, max_size=None), CONNECT_TIMEOUT_S
                )
            except Exception as e:
                reason = f"cannot connect to {self.url}: {str(e) or type(e).__name__}"
            else:
                backoff = self.min_backoff
                logger.info("ACMS link connected to %s", self.url)
                await _notify(self._connect_listeners)
                await self._set_status(CONNECTED)
                code, close_reason = await self._read(ws)
                if code == KICKED_CLOSE_CODE:
                    reason = "kicked off by another GCS client (4001); not reconnecting"
                    logger.error(
                        "ACMS link: %s. Restart the backend to take it back.", reason
                    )
                    await self._set_status(KICKED, reason)
                    return
                reason = f"connection closed (code {code}) {close_reason}".strip()
            logger.warning("ACMS link: %s; retrying in %.1f s", reason, backoff)
            await self._set_status(DISCONNECTED, reason)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, self.max_backoff)

    async def _read(self, ws: ClientConnection) -> tuple[int | None, str]:
        """Dispatch frames until the socket closes; return the close code and reason received."""
        try:
            async for raw in ws:
                await self.dispatch(raw)
        except ConnectionClosed:
            pass
        finally:
            await ws.close()
        rcvd = ws.protocol.close_rcvd
        return (rcvd.code, rcvd.reason) if rcvd is not None else (None, "")

    def start(self) -> asyncio.Task:
        """Start the connection loop as a background task on the running event loop."""
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(
                self.run(), name="acms-link"
            )
        return self._task

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None


async def _notify(listeners: list[Listener], *args: Any) -> None:
    for listener in listeners:
        try:
            await listener(*args)
        except Exception:
            logger.exception("ACMS link listener failed")
