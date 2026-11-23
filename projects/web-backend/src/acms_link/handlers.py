"""The process-wide ACMS link and its message handlers.

Socket.IO events emitted to the frontend:
  acms_link_status     {"state": connecting|connected|disconnected|kicked, "reason", "url", "since"}
  detection_confirmed  {detection_id, bbox, image_width, image_height, confidence, stamp,
                        target, drone_position, received_at,
                        image: <JPEG bytes as a binary attachment>}
                       target / drone_position: [x, y, z] m, ArduPilot local ENU (MAVROS local frame)
  detection_dropped    {"detection_id", "reason"}
                       removed from the store. reason "acms": ACMS stopped tracking it;
                       "evicted": store capacity.
  detections_cleared   {}  the link (re)connected and the store was cleared; ACMS re-sends every
                       detection it still tracks. Clients should clear their list and re-fetch it.
  pickup_status        {"detection_id", "state", "message"} as sent by ACMS
"""

import logging

from django.conf import settings

from websocket_connection.sockets import sio

from .link import AcmsLink
from .relay import FrontendRelay
from .store import Detection, DetectionStore

logger = logging.getLogger(__name__)

MAX_DETECTIONS = 50

acms = AcmsLink()
relay = FrontendRelay(sio)
detections = DetectionStore(MAX_DETECTIONS)


def detection_fields(detection: Detection) -> dict:
    return {
        **detection.data,
        "detection_id": detection.detection_id,
        "received_at": detection.received_at,
    }


@acms.on_status
def relay_status(status: dict) -> None:
    relay.send("acms_link_status", status)


@acms.on_connect
def clear_detections() -> None:
    # ACMS re-sends every detection it still tracks after we connect; anything it dropped while the
    # link was down would otherwise linger forever.
    detections.clear()
    relay.send("detections_cleared", {})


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
        relay.send(
            "detection_dropped", {"detection_id": evicted_id, "reason": "evicted"}
        )
    relay.send("detection_confirmed", {**detection_fields(detection), "image": payload})


@acms.on("detection_dropped")
async def on_detection_dropped(data: dict, _payload: bytes | None) -> None:
    detection_id = int(data["detection_id"])
    if detections.remove(detection_id):
        relay.send("detection_dropped", {"detection_id": detection_id, "reason": "acms"})


@acms.on("pickup_status")
async def on_pickup_status(data: dict, _payload: bytes | None) -> None:
    relay.send("pickup_status", data)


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
