"""The process-wide ACMS link and its message handlers.

Socket.IO events emitted to the frontend:
  acms_link_status     {"state": connecting|connected|disconnected|kicked, "reason", "url", "since"}

No ACMS message types are handled yet; register them here with `@acms.on("<type>")`.
"""

import logging

from django.conf import settings

from websocket_connection.sockets import sio

from .link import AcmsLink
from .relay import FrontendRelay

logger = logging.getLogger(__name__)

acms = AcmsLink()
relay = FrontendRelay(sio)


@acms.on_status
def relay_status(status: dict) -> None:
    relay.send("acms_link_status", status)


async def startup() -> None:
    """ASGI lifespan startup: begin relaying and connect to ACMS (unless ACMS_WS_URL is empty)."""
    relay.start()
    acms.url = settings.ACMS_WS_URL
    if not acms.url:
        logger.warning("ACMS_WS_URL is empty; ACMS link disabled")
        return
    acms.start()


async def shutdown() -> None:
    await acms.stop()
    await relay.stop()
