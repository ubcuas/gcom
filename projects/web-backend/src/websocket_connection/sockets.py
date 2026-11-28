from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import socketio
from asgiref.sync import sync_to_async

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")


@sio.event
async def connect(sid: str, _: Mapping[str, Any]) -> None:
    """Runs whenever a client connects to the server

    Args:
        sid (str): The session ID of the connecting client
    """
    print(f"[SOCKET] Client Connected (SID={sid})")
    await sio.emit("my_response", {"data": "Connected", "count": 0}, room=sid)

    from aeac_stream.state import snapshot

    await sio.emit("aeac_traffic", snapshot(), room=sid)


@sio.event
async def disconnect(sid: str) -> None:
    """Runs whenever a client disconnects from the server

    Args:
        sid (str): The session ID of the disconnecting
    """
    print(f"[SOCKET] Client Disconnected (  SID={sid})")


@sio.on("message")
async def log_message(sid: str, *args: list[str]) -> None:
    """Runs whenever a message is sent to the server

    Args:
        sid (str): The session ID of the client sending the message
        *args (List[str]): The arguments of the message
    """
    print(f"[SOCKET] Message from {sid}: {args}")


@sio.on("ping")
async def ping(sid: str, _: dict = {}) -> None:
    """Runs whenever a client pings the server and emits a 'pong' event in response

    Args:
        sid (str): The session ID of the client pinging the server
    """
    print(f"[SOCKET] Ping from {sid}")
    await sio.emit("pong", room=sid)


@sio.on("annotation_update")
async def annotation_update(sid: str, data: dict) -> None:
    """Validate, retain, and broadcast an annotation update to every client."""
    from annotation_stream.views import (
        annotation_update_response,
        parse_annotation_update,
    )

    parsed = parse_annotation_update(data)
    if parsed is None:
        await sio.emit(
            "annotation_error", {"error": "Invalid annotation update"}, room=sid
        )
        return

    image_id, annotations = parsed
    response = await sync_to_async(annotation_update_response)(image_id, annotations)
    if response.status_code != 200:
        await sio.emit("annotation_error", {"error": "Unknown image"}, room=sid)
        return

    await sio.emit(
        "annotation_update",
        {"imageId": image_id, "annotations": annotations},
    )


async def broadcast_aeac_traffic() -> None:
    from aeac_stream.state import snapshot

    await sio.emit("aeac_traffic", snapshot())


@sio.on("drone_update")
async def drone_update(sid: str, data: dict) -> None:
    """
    Runs whenever the drone telemetry data is received
    Saves the telemetry data to the database and deletes records over 5 mins old

    Args:
        sid (str): The session ID of the client sending the update
        data (dict): The telemetry data of the drone
    """

    await sync_to_async(process_drone_update)(data)
    await sio.emit("drone_update", data)


def process_drone_update(data: dict) -> None:
    """
    Handles the synchronous processing of the drone update
    Saves the telemetry data to the database and deletes records over 5 mins old
    """
    from drone.models import DroneTelemetry
    from drone.serializers import DroneTelemetrySerializer

    # Validate telemetry data
    telemetry = DroneTelemetrySerializer(data=data)
    telemetry.is_valid(raise_exception=True)

    telemetry.save()

    # Drop records older than 5 minutes
    cutoff_time = (datetime.now() - timedelta(minutes=5)).timestamp()
    old_records = DroneTelemetry.objects.filter(timestamp__lt=int(cutoff_time))
    old_records.delete()


@sio.on("aeac_telemetry")
async def aeac_telemetry(sid: str, data: dict) -> None:
    """Forward MPS-built telemetry to the AEAC competition server."""
    from mapping.aeac_forwarder import ensure_started

    forwarder = ensure_started()
    if forwarder is not None:
        await forwarder.send_telemetry(data)
