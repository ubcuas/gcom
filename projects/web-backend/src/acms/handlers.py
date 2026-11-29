import logging

from django.conf import settings

from websocket_connection.sockets import sio

from .link import AcmsLink
from .store import Detection, DetectionStore

logger = logging.getLogger(__name__)

MAX_DETECTIONS = 50

acms = AcmsLink(settings.ACMS_WS_URL)
detections = DetectionStore(MAX_DETECTIONS)


def detection_fields(detection: Detection) -> dict:
    return {
        **detection.data,
        "detection_id": detection.detection_id,
        "received_at": detection.received_at,
    }


@acms.on_status
async def relay_status(status: dict) -> None:
    await sio.emit("acms_link_status", status)


@acms.on_connect
async def clear_detections() -> None:
    detections.clear()
    await sio.emit("detections_cleared", {})


@acms.on("detection_confirmed")
async def on_detection_confirmed(data: dict, payload: bytes | None) -> None:
    if not payload:
        logger.warning(
            "detection_confirmed %s arrived without an image; ignoring",
            data.get("detection_id"),
        )
        return
    detection = Detection(int(data["detection_id"]), data, payload)
    for evicted_id in detections.add(detection):
        await sio.emit(
            "detection_dropped", {"detection_id": evicted_id, "reason": "evicted"}
        )
    await sio.emit(
        "detection_confirmed", {**detection_fields(detection), "image": payload}
    )


@acms.on("detection_dropped")
async def on_detection_dropped(data: dict, _payload: bytes | None) -> None:
    detection_id = int(data["detection_id"])
    if detections.remove(detection_id):
        await sio.emit(
            "detection_dropped", {"detection_id": detection_id, "reason": "acms"}
        )


@acms.on("pickup_status")
async def on_pickup_status(data: dict, _payload: bytes | None) -> None:
    await sio.emit("pickup_status", data)


async def startup() -> None:
    """ASGI lifespan startup: connect to ACMS unless ACMS_HOST is empty."""
    if not settings.ACMS_HOST:
        logger.warning("ACMS_HOST is empty; ACMS link disabled")
        return
    acms.start()


async def shutdown() -> None:
    await acms.stop()
