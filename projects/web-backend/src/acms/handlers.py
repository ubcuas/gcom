import logging

from django.conf import settings

from websocket_connection.sockets import sio

from .link import AcmsLink
from .process_status import AcmsStatusLink

logger = logging.getLogger(__name__)

acms = AcmsLink(settings.ACMS_WS_URL)
acms_status = AcmsStatusLink(settings.ACMS_STATUS_URL, sio)
acms_status.register_events()


async def startup() -> None:
    """ASGI lifespan startup: connect to ACMS unless ACMS_HOST is empty."""
    if not settings.ACMS_HOST:
        logger.warning("ACMS_HOST is empty; ACMS link disabled")
        return
    acms.start()
    acms_status.start()


async def shutdown() -> None:
    await acms.stop()
    await acms_status.stop()
