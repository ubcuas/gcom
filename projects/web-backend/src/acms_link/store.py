"""In-memory detections received from ACMS, so the frontend can reload its page without losing them."""

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Detection:
    detection_id: int
    data: dict[str, Any]
    jpeg: bytes
    received_at: float = field(default_factory=time.time)


class DetectionStore:
    """Bounded id -> Detection map. Adding past `capacity` evicts the oldest entries.

    Mutated from the event loop and read from Django views, so access is locked.
    """

    def __init__(self, capacity: int = 50):
        self.capacity = capacity
        self._items: OrderedDict[int, Detection] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, detection: Detection) -> list[int]:
        """Insert or replace (moving it to newest); return ids evicted to stay within capacity."""
        with self._lock:
            self._items.pop(detection.detection_id, None)
            self._items[detection.detection_id] = detection
            evicted = []
            while len(self._items) > self.capacity:
                old_id, _ = self._items.popitem(last=False)
                evicted.append(old_id)
            return evicted

    def remove(self, detection_id: int) -> Detection | None:
        with self._lock:
            return self._items.pop(detection_id, None)

    def get(self, detection_id: int) -> Detection | None:
        with self._lock:
            return self._items.get(detection_id)

    def list(self) -> list[Detection]:
        """Oldest first."""
        with self._lock:
            return list(self._items.values())

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        return len(self._items)
