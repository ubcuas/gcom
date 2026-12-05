"""Relays ACMS's process status stream (ws://ACMS_HOST/ws/status) to the frontend over socket.io.

ACMS sends one JSON frame per second with its modules' states and, at higher levels, their logs.
Frames must be acked: ACMS sends less detail while acks come back slowly, which is how the
radio link's backpressure shows up. Protocol: docs/gcs_process_status.md in ACMS.

socket.io events:
  client -> server  acms_status_subscribe {"level", "auto"}  join the viewers and set the level
                    acms_status_settings  {"level", "auto"}  change it
                    acms_status_unsubscribe                  leave the viewers
  server -> viewers acms_process_status   <ACMS frame>
                    acms_status_link      {"connected": bool}

One level is shared by all viewers (the last one set wins). With no viewers left, ACMS is asked for
`alive` only, so the link stays quiet while nobody is looking.
"""

import json
import logging
from typing import Any

import socketio
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from .link import AcmsLink

logger = logging.getLogger(__name__)

LEVELS = ("alive", "state", "warnings", "logs")
DEFAULT_LEVEL = "warnings"
IDLE_LEVEL = "alive"
ROOM = "acms_status"


class AcmsStatusLink(AcmsLink):
    """AcmsLink to /ws/status: acks each frame and forwards it to the socket.io viewers."""

    def __init__(self, url: str, sio: socketio.AsyncServer, **kwargs: Any):
        super().__init__(url, **kwargs)
        self.sio = sio
        self.level = DEFAULT_LEVEL
        self.auto = True
        self.last_frame: dict[str, Any] | None = None
        self._ws: ClientConnection | None = None
        self._sent_settings: tuple[str, bool] | None = None

    @property
    def connected(self) -> bool:
        return self._ws is not None

    def viewer_count(self) -> int:
        return sum(1 for _ in self.sio.manager.get_participants("/", ROOM))

    async def set_settings(self, level: Any = None, auto: Any = None) -> None:
        """Apply a viewer's level/auto choice; invalid values are ignored with a warning."""
        if level is not None:
            if level in LEVELS:
                self.level = level
            else:
                logger.warning("Ignoring unknown process status level %r", level)
        if auto is not None:
            if isinstance(auto, bool):
                self.auto = auto
            else:
                logger.warning("Ignoring non-boolean process status auto %r", auto)
        await self.sync_settings()

    async def sync_settings(self) -> None:
        """Tell ACMS the level to send at, if it changed: the viewers' choice, or IDLE_LEVEL without viewers."""
        wanted = (self.level if self.viewer_count() > 0 else IDLE_LEVEL, self.auto)
        ws = self._ws
        if ws is None or wanted == self._sent_settings:
            return
        self._sent_settings = wanted
        try:
            await ws.send(json.dumps({"level": wanted[0], "auto": wanted[1]}))
        except ConnectionClosed:
            pass  # the read loop sees the close and reconnects

    async def dispatch(self, raw: str | bytes) -> None:
        """Ack one frame and forward it to the viewers."""
        try:
            frame = json.loads(raw)
            seq = frame["seq"]
            if frame.get("type") != "process_status" or not isinstance(seq, int):
                raise ValueError("not a process_status frame")
        except (ValueError, TypeError, KeyError) as e:
            logger.warning("Ignoring malformed process status frame from ACMS: %s", e)
            return
        ws = self._ws
        if ws is not None:
            try:
                await ws.send(json.dumps({"ack": seq}))
            except ConnectionClosed:
                return
        self.last_frame = frame
        await self.sio.emit("acms_process_status", frame, room=ROOM)
        # Picks up viewers that disconnected without unsubscribing (socket.io empties their rooms)
        await self.sync_settings()

    async def _read(self, ws: ClientConnection) -> tuple[int | None, str]:
        self._ws = ws
        self._sent_settings = None  # a new connection starts at ACMS's default level
        await self.sync_settings()
        await self._emit_link_state()
        try:
            return await super()._read(ws)
        finally:
            self._ws = None
            await self._emit_link_state()

    async def _emit_link_state(self, to: str = ROOM) -> None:
        await self.sio.emit("acms_status_link", {"connected": self.connected}, room=to)

    def register_events(self) -> None:
        """Handle the viewers' socket.io events on self.sio."""

        @self.sio.on("acms_status_subscribe")
        async def subscribe(sid: str, data: Any = None) -> None:
            await self.sio.enter_room(sid, ROOM)
            settings = data if isinstance(data, dict) else {}
            await self.set_settings(settings.get("level"), settings.get("auto"))
            await self._emit_link_state(to=sid)
            if self.last_frame is not None and self.connected:
                await self.sio.emit("acms_process_status", self.last_frame, room=sid)

        @self.sio.on("acms_status_settings")
        async def change_settings(sid: str, data: Any = None) -> None:
            settings = data if isinstance(data, dict) else {}
            await self.set_settings(settings.get("level"), settings.get("auto"))

        @self.sio.on("acms_status_unsubscribe")
        async def unsubscribe(sid: str, _data: Any = None) -> None:
            await self.sio.leave_room(sid, ROOM)
            await self.sync_settings()
