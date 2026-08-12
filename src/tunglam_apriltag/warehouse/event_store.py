"""Bounded asynchronous SQLite persistence for observation and state events."""

from __future__ import annotations

import logging
import pathlib
import queue
import sqlite3
import threading
import time
from typing import Any

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.models import TagDetection
from tunglam_apriltag.warehouse.occupancy_fsm import SlotState

LOGGER = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_migrations(version) VALUES (2);
CREATE TABLE IF NOT EXISTS observation_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at REAL NOT NULL,
    camera_id TEXT NOT NULL, camera_label TEXT NOT NULL, zone TEXT NOT NULL,
    tag_id INTEGER NOT NULL, decision_margin REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS slot_state_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at REAL NOT NULL,
    slot_id TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL,
    confidence REAL NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS camera_health_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at REAL NOT NULL,
    camera_id TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL, reason TEXT
);
CREATE INDEX IF NOT EXISTS observation_events_recent
    ON observation_events(observed_at DESC);
CREATE INDEX IF NOT EXISTS slot_state_events_recent
    ON slot_state_events(occurred_at DESC);
CREATE INDEX IF NOT EXISTS camera_health_events_recent
    ON camera_health_events(occurred_at DESC);
"""


class WarehouseEventStore:
    """Queue writes so camera processing never waits on SQLite I/O."""

    def __init__(self, path: pathlib.Path | str, queue_size: int = 1000) -> None:
        self.path = pathlib.Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._writer_connection = self._connect()
        self._writer_connection.executescript(_SCHEMA)
        self._writer_connection.commit()
        self._reader_connection = self._connect()
        self._writer_lock = threading.Lock()
        self._reader_lock = threading.Lock()
        self._queue: queue.Queue[tuple[str, tuple[object, ...]] | None] = queue.Queue(queue_size)
        self._pending_condition = threading.Condition()
        self._pending = 0
        self._closed = False
        self._dropped_events = 0
        self._last_write_error: str | None = None
        self._writer = threading.Thread(
            target=self._write_loop,
            name="warehouse-sqlite-writer",
            daemon=True,
        )
        self._writer.start()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, check_same_thread=False)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA busy_timeout=1000")
        return connection

    @property
    def writer_alive(self) -> bool:
        return self._writer.is_alive()

    @property
    def queue_depth(self) -> int:
        with self._pending_condition:
            return self._pending

    @property
    def dropped_events(self) -> int:
        with self._pending_condition:
            return self._dropped_events

    @property
    def last_write_error(self) -> str | None:
        with self._pending_condition:
            return self._last_write_error

    def record(self, camera: CameraConfig, detection: TagDetection) -> None:
        self._enqueue(
            "observation",
            (
                time.time(),
                camera.camera_id,
                camera.label,
                camera.zone,
                detection.tag_id,
                float(detection.decision_margin),
            ),
        )

    def record_slot_transition(self, previous: SlotState | None, current: SlotState) -> None:
        old_state = previous.stable_state if previous is not None else None
        if old_state == current.stable_state:
            return
        self._enqueue(
            "slot",
            (
                time.time(),
                current.slot_id,
                old_state,
                current.stable_state,
                current.confidence,
                current.reason,
            ),
        )

    def record_camera_health(
        self, camera_id: str, old_state: str | None, new_state: str, reason: str | None = None
    ) -> None:
        if old_state == new_state:
            return
        self._enqueue("health", (time.time(), camera_id, old_state, new_state, reason))

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        if not self.flush(timeout_s=2.0):
            LOGGER.warning("Warehouse recent-event read skipped because writer did not flush")
            return []
        safe_limit = max(1, min(int(limit), 200))
        try:
            with self._reader_lock:
                rows = self._reader_connection.execute(
                    """SELECT id, observed_at, camera_id, camera_label, zone,
                              tag_id, decision_margin
                       FROM observation_events ORDER BY observed_at DESC LIMIT ?""",
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error:
            LOGGER.exception("Warehouse recent-event read failed")
            return []
        return [
            {
                "id": event_id,
                "observed_at": observed_at,
                "camera_id": camera_id,
                "camera_label": label,
                "zone": zone,
                "tag_id": tag_id,
                "decision_margin": round(margin, 1),
            }
            for event_id, observed_at, camera_id, label, zone, tag_id, margin in rows
        ]

    def events_since(
        self,
        event_type: str | None = None,
        since: float | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Return state events at or after ``since`` (unix seconds), newest first.

        Used by the warehouse overview timeline: the caller asks for slot
        transitions since midnight so every slot can paint a 24h bar without
        the default 100-event cap hiding the early part of the day.
        """
        if not self.flush(timeout_s=2.0):
            LOGGER.warning("Warehouse events_since read skipped because writer did not flush")
            return []
        safe_limit = max(1, min(int(limit), 2000))
        selected = {event_type} if event_type else {"slot", "camera"}
        predicate = "occurred_at >= ?" if since is not None else "1"
        events: list[dict[str, Any]] = []
        try:
            with self._reader_lock:
                if "slot" in selected:
                    events.extend(
                        {
                            "id": row[0],
                            "type": "slot",
                            "occurred_at": row[1],
                            "slot_id": row[2],
                            "old_state": row[3],
                            "new_state": row[4],
                            "confidence": row[5],
                            "reason": row[6],
                        }
                        for row in self._reader_connection.execute(
                            f"SELECT id,occurred_at,slot_id,old_state,new_state,confidence,reason "
                            f"FROM slot_state_events WHERE {predicate} "
                            "ORDER BY occurred_at DESC LIMIT ?",
                            (since, safe_limit) if since is not None else (safe_limit,),
                        )
                    )
                if "camera" in selected:
                    events.extend(
                        {
                            "id": row[0],
                            "type": "camera",
                            "occurred_at": row[1],
                            "camera_id": row[2],
                            "old_state": row[3],
                            "new_state": row[4],
                            "reason": row[5],
                        }
                        for row in self._reader_connection.execute(
                            f"SELECT id,occurred_at,camera_id,old_state,new_state,reason "
                            f"FROM camera_health_events WHERE {predicate} "
                            "ORDER BY occurred_at DESC LIMIT ?",
                            (since, safe_limit) if since is not None else (safe_limit,),
                        )
                    )
        except sqlite3.Error:
            LOGGER.exception("Warehouse events_since read failed")
            return []
        return sorted(events, key=lambda event: float(event["occurred_at"]), reverse=True)[
            :safe_limit
        ]

    def events(self, event_type: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if not self.flush(timeout_s=2.0):
            LOGGER.warning("Warehouse state-event read skipped because writer did not flush")
            return []
        safe_limit = max(1, min(int(limit), 200))
        selected = {event_type} if event_type else {"slot", "camera"}
        events: list[dict[str, Any]] = []
        try:
            with self._reader_lock:
                if "slot" in selected:
                    events.extend(
                        {
                            "id": row[0],
                            "type": "slot",
                            "occurred_at": row[1],
                            "slot_id": row[2],
                            "old_state": row[3],
                            "new_state": row[4],
                            "confidence": row[5],
                            "reason": row[6],
                        }
                        for row in self._reader_connection.execute(
                            "SELECT id,occurred_at,slot_id,old_state,new_state,confidence,reason "
                            "FROM slot_state_events ORDER BY occurred_at DESC LIMIT ?",
                            (safe_limit,),
                        )
                    )
                if "camera" in selected:
                    events.extend(
                        {
                            "id": row[0],
                            "type": "camera",
                            "occurred_at": row[1],
                            "camera_id": row[2],
                            "old_state": row[3],
                            "new_state": row[4],
                            "reason": row[5],
                        }
                        for row in self._reader_connection.execute(
                            "SELECT id,occurred_at,camera_id,old_state,new_state,reason "
                            "FROM camera_health_events ORDER BY occurred_at DESC LIMIT ?",
                            (safe_limit,),
                        )
                    )
        except sqlite3.Error:
            LOGGER.exception("Warehouse state-event read failed")
            return []
        return sorted(events, key=lambda event: float(event["occurred_at"]), reverse=True)[
            :safe_limit
        ]

    def flush(self, timeout_s: float = 2.0) -> bool:
        """Wait only until the deadline for already accepted writes to finish."""
        deadline = time.monotonic() + max(0.0, timeout_s)
        with self._pending_condition:
            if not self._writer.is_alive():
                return False
            while self._pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
                self._pending_condition.wait(timeout=remaining)
            return True

    def close(self) -> bool:
        """Stop accepting work and make a bounded best effort to finish it."""
        with self._pending_condition:
            if self._closed:
                return not self._writer.is_alive()
            self._closed = True
        flushed = self.flush(timeout_s=2.0)
        try:
            self._queue.put(None, timeout=2.0)
        except queue.Full:
            LOGGER.warning("Warehouse writer queue did not drain before shutdown")
            flushed = False
        self._writer.join(timeout=2.0)
        writer_stopped = not self._writer.is_alive()
        if writer_stopped:
            with self._writer_lock:
                self._writer_connection.close()
        else:
            LOGGER.warning("Warehouse SQLite writer did not stop cleanly")
        with self._reader_lock:
            self._reader_connection.close()
        return flushed and writer_stopped

    def _enqueue(self, kind: str, values: tuple[object, ...]) -> None:
        with self._pending_condition:
            if self._closed:
                return
            try:
                self._queue.put_nowait((kind, values))
            except queue.Full:
                self._dropped_events += 1
                LOGGER.warning("Warehouse event queue is full; dropping %s event", kind)
                return
            self._pending += 1

    def _write_loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                kind, values = item
                with self._writer_lock:
                    if kind == "observation":
                        self._writer_connection.execute(
                            "INSERT INTO observation_events VALUES (NULL, ?, ?, ?, ?, ?, ?)", values
                        )
                    elif kind == "slot":
                        self._writer_connection.execute(
                            "INSERT INTO slot_state_events VALUES (NULL, ?, ?, ?, ?, ?, ?)", values
                        )
                    else:
                        self._writer_connection.execute(
                            "INSERT INTO camera_health_events VALUES (NULL, ?, ?, ?, ?, ?)", values
                        )
                    self._writer_connection.commit()
            except sqlite3.Error as exc:
                with self._pending_condition:
                    self._last_write_error = f"{type(exc).__name__}: {exc}"
                LOGGER.exception("Warehouse SQLite writer failed; camera processing continues")
            finally:
                self._queue.task_done()
                if item is not None:
                    with self._pending_condition:
                        self._pending -= 1
                        self._pending_condition.notify_all()
