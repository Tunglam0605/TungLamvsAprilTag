"""Global tag-presence state aggregated from every camera worker."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from tunglam_apriltag.models import TagDetection


class TagPresenceIndex:
    """Expose one camera-agnostic presence state for each configured tag ID."""

    def __init__(self, timeout_s: float, tag_ids: Iterable[int] = ()) -> None:
        self._timeout_s = timeout_s
        self._known_ids = set(tag_ids)
        self._seen_at: dict[int, float] = {}
        self._lock = threading.Lock()

    def configure(self, timeout_s: float, tag_ids: Iterable[int]) -> None:
        with self._lock:
            self._timeout_s = timeout_s
            # A warehouse edit is authoritative: IDs removed from its grid
            # must no longer leak into the aggregate output as stale cells.
            self._known_ids = set(tag_ids)
            self._seen_at = {
                tag_id: seen_at for tag_id, seen_at in self._seen_at.items()
                if tag_id in self._known_ids
            }

    def observe(self, detection: TagDetection) -> None:
        with self._lock:
            self._known_ids.add(detection.tag_id)
            self._seen_at[detection.tag_id] = time.time()

    def snapshot(self) -> dict[str, object]:
        now = time.time()
        with self._lock:
            tags = [
                {
                    "id": tag_id,
                    "present": now - self._seen_at.get(tag_id, float("-inf")) <= self._timeout_s,
                    "updated_at": _utc(self._seen_at[tag_id]) if tag_id in self._seen_at else None,
                }
                for tag_id in sorted(self._known_ids)
            ]
        return {"generated_at": _utc(now), "tags": tags}

    def warehouse_snapshot(
        self,
        warehouse: Any,
        cameras: Iterable[Any],
        camera_states: dict[str, str],
    ) -> dict[str, object]:
        """Return a camera-agnostic occupancy matrix with no tag IDs.

        A visible tag marks its physical cell as ``EMPTY``.  Once a tag has
        been seen at least once, a timeout while a relevant camera remains
        online marks the cell ``OCCUPIED``.  Startup/no-assignment is
        ``UNKNOWN`` and loss of every relevant camera is ``CAMERA_OFFLINE``.
        """
        now = time.time()
        if not warehouse.configured:
            return {"generated_at": _utc(now), "rows": 0, "columns": 0, "matrix": []}
        configured_cameras = tuple(cameras)
        with self._lock:
            seen_at = dict(self._seen_at)
            timeout_s = self._timeout_s
        matrix: list[list[str]] = []
        tag_ids = iter(warehouse.tag_ids())
        for _row in range(warehouse.rows):
            states: list[str] = []
            for _column in range(warehouse.columns):
                tag_id = next(tag_ids)
                relevant = [
                    camera for camera in configured_cameras
                    if camera.enabled and camera.accepts(tag_id)
                ]
                if not relevant:
                    states.append("UNKNOWN")
                    continue
                if not any(camera_states.get(camera.camera_id) == "online" for camera in relevant):
                    states.append("CAMERA_OFFLINE")
                    continue
                last_seen = seen_at.get(tag_id)
                if last_seen is None:
                    states.append("UNKNOWN")
                elif now - last_seen <= timeout_s:
                    states.append("EMPTY")
                else:
                    states.append("OCCUPIED")
            matrix.append(states)
        return {
            "generated_at": _utc(now),
            "rows": warehouse.rows,
            "columns": warehouse.columns,
            "matrix": matrix,
        }


def _utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat().replace("+00:00", "Z")
