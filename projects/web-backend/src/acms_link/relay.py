"""Bounded, fire-and-forget relay of events to the frontend over Socket.IO.

ACMS handlers call `send()`, which never blocks; one task drains the queue with `sio.emit`.
If the frontend falls behind and the queue fills, the oldest event is dropped with a warning,
so a slow browser can never stall the ACMS link or grow memory without bound.
"""

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


class FrontendRelay:
    def __init__(self, sio, maxsize: int = 100):
        self.sio = sio
        self.maxsize = maxsize
        self._queue: asyncio.Queue | None = None
        self._task: asyncio.Task | None = None
        self.dropped = 0

    def send(self, event: str, data: Any) -> None:
        if self._queue is None:
            return  # not started (e.g. tests, or the ASGI lifespan did not run)
        if self._queue.full():
            self._queue.get_nowait()
            self.dropped += 1
            logger.warning(
                "Frontend relay queue full (%d); dropped oldest event", self.maxsize
            )
        self._queue.put_nowait((event, data))

    async def _run(self) -> None:
        while True:
            event, data = await self._queue.get()
            try:
                await self.sio.emit(event, data)
            except Exception:
                logger.exception("Failed to emit %r to frontend", event)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._queue = asyncio.Queue(self.maxsize)
            self._task = asyncio.get_running_loop().create_task(
                self._run(), name="frontend-relay"
            )

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._queue = None
