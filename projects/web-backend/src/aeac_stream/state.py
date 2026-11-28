import time
from copy import deepcopy
from typing import Any

from django.conf import settings

DISABLED = "disabled"
CONNECTING = "connecting"
CONNECTED = "connected"
DISCONNECTED = "disconnected"
AUTH_FAILED = "auth_failed"

_state: dict[str, Any] = {
    "connection": DISCONNECTED,
    "receivedAt": None,
    "traffic": None,
}


def set_connection(status: str) -> None:
    _state["connection"] = status


def get_connection() -> str:
    return _state["connection"]


def set_traffic(payload: Any) -> None:
    _state["traffic"] = payload
    _state["receivedAt"] = time.time()


def reset() -> None:
    _state.update(connection=DISCONNECTED, receivedAt=None, traffic=None)


def snapshot() -> dict[str, Any]:
    received_at = _state["receivedAt"]
    stale = (
        received_at is None
        or time.time() - received_at > settings.AEAC_STALE_SECONDS
    )
    return {
        "connection": _state["connection"],
        "receivedAt": received_at,
        "stale": stale,
        "traffic": deepcopy(_state["traffic"]),
    }
