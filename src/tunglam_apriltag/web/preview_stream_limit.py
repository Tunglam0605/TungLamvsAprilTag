"""Thread-safe admission control for long-lived per-camera preview streams."""
from __future__ import annotations

import threading


class PreviewStreamLimiter:
    """Bound active HTTP preview handlers per camera, including startup and cleanup."""

    def __init__(self, max_clients_per_camera: int = 4) -> None:
        if max_clients_per_camera < 1:
            raise ValueError("At least one viewer must be allowed")
        self._limit = max_clients_per_camera
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def acquire(self, camera_id: str) -> bool:
        with self._lock:
            current = self._counts.get(camera_id, 0)
            if current >= self._limit:
                return False
            self._counts[camera_id] = current + 1
            return True

    def release(self, camera_id: str) -> None:
        with self._lock:
            current = self._counts.get(camera_id, 0)
            if current <= 1:
                self._counts.pop(camera_id, None)
            else:
                self._counts[camera_id] = current - 1

    def count(self, camera_id: str) -> int:
        with self._lock:
            return self._counts.get(camera_id, 0)
