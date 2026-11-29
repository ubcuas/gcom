import logging

from django.conf import settings

from .link import AcmsLink

logger = logging.getLogger(__name__)

acms = AcmsLink(settings.ACMS_WS_URL)


async def startup() -> None:
    """ASGI lifespan startup: connect to ACMS unless ACMS_HOST is empty."""
    if not settings.ACMS_HOST:
        logger.warning("ACMS_HOST is empty; ACMS link disabled")
        return
    acms.start()


async def shutdown() -> None:
    await acms.stop()
