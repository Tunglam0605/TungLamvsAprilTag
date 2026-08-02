"""SQLite audit trail for warehouse observations.

The server keeps the stream-processing path independent from the persistence
layer.  A short cooldown in ``CameraWorker`` prevents one visible tag from
creating an event for every video frame.
"""

from __future__ import annotations

import pathlib
import sqlite3
import threading
import time
from typing import Any

from tunglam_apriltag.camera.manager import CameraConfig
from tunglam_apriltag.models import TagDetection


class WarehouseEventStore:
    """Durable, local audit log for accepted camera/tag observations."""

    def __init__(self, path: pathlib.Path | str) -> None:
        self.path = pathlib.Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=NORMAL")
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS observation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                observed_at REAL NOT NULL,
                camera_id TEXT NOT NULL,
                camera_label TEXT NOT NULL,
                zone TEXT NOT NULL,
                tag_id INTEGER NOT NULL,
                decision_margin REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS observation_events_recent
                ON observation_events(observed_at DESC);
            CREATE INDEX IF NOT EXISTS observation_events_camera_tag
                ON observation_events(camera_id, tag_id, observed_at DESC);
            """
        )
        self._connection.commit()
        self._lock = threading.Lock()

    def record(self, camera: CameraConfig, detection: TagDetection) -> None:
        """Append one policy-approved tag observation."""
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO observation_events (
                    observed_at, camera_id, camera_label, zone, tag_id, decision_margin
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    camera.camera_id,
                    camera.label,
                    camera.zone,
                    detection.tag_id,
                    float(detection.decision_margin),
                ),
            )
            self._connection.commit()

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        """Return most-recent first, using a bounded result for the WebUI."""
        safe_limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT observed_at, camera_id, camera_label, zone, tag_id, decision_margin
                FROM observation_events
                ORDER BY observed_at DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [
            {
                "observed_at": observed_at,
                "camera_id": camera_id,
                "camera_label": camera_label,
                "zone": zone,
                "tag_id": tag_id,
                "decision_margin": round(decision_margin, 1),
            }
            for observed_at, camera_id, camera_label, zone, tag_id, decision_margin in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._connection.close()
