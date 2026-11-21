"""Persistent WebSocket link from GCOM to the aircraft's GCS-data server (ACMS).

ACMS pushes messages to one GCS client at a time over ws://<acms>:8091/ws:
  text frame:   JSON {"type": str, "data": {...}}
  binary frame: [uint32 big-endian header length][UTF-8 JSON header {"type", "data"}][raw bytes]

Handlers are registered SocketIO-style and are called with (data, payload), where payload is
the raw bytes of a binary frame or None for a text frame:

    @acms.on("detection_confirmed")
    async def on_detection(data, payload): ...

`@acms.on_connect` listeners run after each successful (re)connect, before any frame from that
connection is dispatched. ACMS re-sends its current state (every confirmed detection) on each
connect, so listeners use this to discard state from the previous connection.

The link reconnects with exponential backoff after any failure or close, except close code
4001: ACMS sends that to the old client when a newer GCS connects. Reconnecting would kick
the other client in turn, so the link stops and reports the state "kicked".
"""

import asyncio
import json
import logging
import struct
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)

KICKED_CLOSE_CODE = 4001

CONNECTING = "connecting"
CONNECTED = "connected"
DISCONNECTED = "disconnected"
KICKED = "kicked"

Handler = Callable[[dict[str, Any], bytes | None], Awaitable[None]]
StatusListener = Callable[[dict[str, Any]], Awaitable[None] | None]
ConnectListener = Callable[[], Awaitable[None] | None]

_HEADER_LEN = struct.Struct(">I")


def ws_url_from_commands_url(commands_url: str) -> str:
    """http://host:8091 -> ws://host:8091/ws (https -> wss): the GCS-data server shares the port."""
    parts = urlsplit(commands_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, "/ws", "", ""))


class FrameError(ValueError):
    """A frame that does not follow the text/binary message format."""


def parse_frame(raw: str | bytes) -> tuple[str, dict[str, Any], bytes | None]:
    """Split a frame into (type, data, payload). payload is None for text frames."""
    payload = None
    if isinstance(raw, (bytes, bytearray, memoryview)):
        raw = bytes(raw)
        if len(raw) < _HEADER_LEN.size:
            raise FrameError(f"binary frame too short ({len(raw)} bytes)")
        (header_len,) = _HEADER_LEN.unpack_from(raw)
        end = _HEADER_LEN.size + header_len
        if end > len(raw):
            raise FrameError(
                f"header length {header_len} exceeds frame size {len(raw)}"
            )
        header, payload = raw[_HEADER_LEN.size : end], raw[end:]
    else:
        header = raw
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


def encode_frame(
    type_: str, data: dict[str, Any], payload: bytes | None = None
) -> str | bytes:
    """Inverse of parse_frame (used by tests and fake servers)."""
    header = json.dumps({"type": type_, "data": data})
    if payload is None:
        return header
    header_bytes = header.encode()
    return _HEADER_LEN.pack(len(header_bytes)) + header_bytes + payload


class AcmsLink:
    def __init__(
        self,
        url: str | None = None,
        *,
        min_backoff: float = 0.5,
        max_backoff: float = 10.0,
        connect_timeout: float = 5.0,
    ):
        self.url = url
        self.min_backoff = min_backoff
        self.max_backoff = max_backoff
        self.connect_timeout = connect_timeout
        self._handlers: dict[str, Handler] = {}
        self._status_listeners: list[StatusListener] = []
        self._connect_listeners: list[ConnectListener] = []
        self._unknown_types: set[str] = set()
        self._task: asyncio.Task | None = None
        self._status: dict[str, Any] = self._make_status(DISCONNECTED, "not started")

    # -- registration -------------------------------------------------------------------

    def on(self, type_: str) -> Callable[[Handler], Handler]:
        """Decorator: call `handler(data, payload)` for every message of this type."""

        def register(handler: Handler) -> Handler:
            self._handlers[type_] = handler
            return handler

        return register

    def on_status(self, listener: StatusListener) -> StatusListener:
        """Decorator: call `listener(status)` whenever the link state changes."""
        self._status_listeners.append(listener)
        return listener

    def on_connect(self, listener: ConnectListener) -> ConnectListener:
        """Decorator: call `listener()` after each successful connect, before its first frame."""
        self._connect_listeners.append(listener)
        return listener

    async def _notify_connected(self) -> None:
        for listener in self._connect_listeners:
            try:
                result = listener()
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception("ACMS link connect listener failed")

    # -- state --------------------------------------------------------------------------

    @property
    def status(self) -> dict[str, Any]:
        """{"state", "reason", "url", "since"}; since is a unix timestamp."""
        return dict(self._status)

    def _make_status(self, state: str, reason: str) -> dict[str, Any]:
        return {"state": state, "reason": reason, "url": self.url, "since": time.time()}

    async def _set_status(self, state: str, reason: str = "") -> None:
        self._status = self._make_status(state, reason)
        for listener in self._status_listeners:
            try:
                result = listener(self.status)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception("ACMS link status listener failed")

    # -- messages -----------------------------------------------------------------------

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

    # -- connection loop ----------------------------------------------------------------

    async def run(self) -> None:
        """Stay connected until kicked (4001) or cancelled."""
        backoff = self.min_backoff
        while True:
            await self._set_status(CONNECTING, f"connecting to {self.url}")
            try:
                ws = await asyncio.wait_for(
                    connect(self.url, max_size=None), self.connect_timeout
                )
            except Exception as e:  # OSError, timeout, rejected handshake, bad URL
                reason = f"cannot connect to {self.url}: {str(e) or type(e).__name__}"
                logger.warning("ACMS link: %s; retrying in %.1f s", reason, backoff)
                await self._set_status(DISCONNECTED, reason)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, self.max_backoff)
                continue

            backoff = self.min_backoff
            logger.info("ACMS link connected to %s", self.url)
            await self._notify_connected()
            await self._set_status(CONNECTED, "")
            code, reason = await self._read(ws)

            if code == KICKED_CLOSE_CODE:
                message = (
                    "Kicked off ACMS by another GCS client (4001) — not reconnecting"
                )
                logger.error("!" * 80)
                logger.error(
                    "ACMS LINK: %s. Restart the backend to take the link back.", message
                )
                logger.error("!" * 80)
                await self._set_status(KICKED, message)
                return

            if code is None:
                detail = "connection lost (no close frame)"
            else:
                detail = (
                    f"connection closed (code {code}{', ' + reason if reason else ''})"
                )
            logger.warning("ACMS link: %s; reconnecting in %.1f s", detail, backoff)
            await self._set_status(DISCONNECTED, detail)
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
