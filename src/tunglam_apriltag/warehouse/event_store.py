"""Bounded asynchronous SQLite persistence for observation and state events."""

from __future__ import annotations

import logging
import pathlib
import queue
import sqlite3
import threading
import time
import uuid
from collections import deque
from typing import Any

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.models import TagDetection
from tunglam_apriltag.warehouse.occupancy_fsm import SlotState

LOGGER = logging.getLogger(__name__)
RUNTIME_HEARTBEAT_INTERVAL_S = 5.0
RUNTIME_HEARTBEAT_TIMEOUT_S = 15.0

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
CREATE TABLE IF NOT EXISTS runtime_sessions (
    runtime_id TEXT PRIMARY KEY,
    started_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    stopped_at REAL,
    stop_reason TEXT
);
CREATE INDEX IF NOT EXISTS observation_events_recent
    ON observation_events(observed_at DESC);
CREATE INDEX IF NOT EXISTS slot_state_events_recent
    ON slot_state_events(occurred_at DESC);
CREATE INDEX IF NOT EXISTS camera_health_events_recent
    ON camera_health_events(occurred_at DESC);
CREATE INDEX IF NOT EXISTS runtime_sessions_recent
    ON runtime_sessions(started_at DESC);
INSERT OR IGNORE INTO schema_migrations(version) VALUES (3);
"""


class InMemoryEventStore:
    """Bounded event history for one running process, without disk I/O.

    This deliberately exposes the small read/write surface used by the WebUI
    timeline.  It lets operators inspect live changes when long-term storage
    is disabled; its contents disappear when the process stops.
    """

    def __init__(self, limit: int = 2_000) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=max(1, int(limit)))
        self._lock = threading.Lock()
        self._next_id = 1

    @property
    def writer_alive(self) -> bool:
        return True

    @property
    def queue_depth(self) -> int:
        return 0

    @property
    def dropped_events(self) -> int:
        return 0

    @property
    def last_write_error(self) -> None:
        return None

    def record(self, camera: CameraConfig, detection: TagDetection) -> None:
        """Raw detector audits are intentionally not retained in temporary history."""
        del camera, detection

    def record_slot_transition(self, previous: SlotState | None, current: SlotState) -> None:
        old_state = previous.stable_state if previous is not None else None
        if old_state == current.stable_state:
            return
        self._append(
            {
                "type": "slot",
                "occurred_at": time.time(),
                "slot_id": current.slot_id,
                "old_state": old_state,
                "new_state": current.stable_state,
                "confidence": current.confidence,
                "reason": current.reason,
            }
        )

    def record_camera_health(
        self, camera_id: str, old_state: str | None, new_state: str, reason: str | None = None
    ) -> None:
        if old_state == new_state:
            return
        self._append(
            {
                "type": "camera",
                "occurred_at": time.time(),
                "camera_id": camera_id,
                "old_state": old_state,
                "new_state": new_state,
                "reason": reason,
            }
        )

    def events_since(
        self, event_type: str | None = None, since: float | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 2_000))
        selected = {event_type} if event_type else {"slot", "camera"}
        with self._lock:
            events = [
                dict(event)
                for event in self._events
                if event["type"] in selected
                and (since is None or float(event["occurred_at"]) >= float(since))
            ]
        return sorted(
            events,
            key=lambda event: float(event["occurred_at"]),
            reverse=True,
        )[:safe_limit]

    def events(self, event_type: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return self.events_since(event_type, None, limit)

    def flush(self, timeout_s: float = 2.0) -> bool:
        del timeout_s
        return True

    def close(self) -> bool:
        return True

    def _append(self, event: dict[str, Any]) -> None:
        with self._lock:
            event["id"] = self._next_id
            self._next_id += 1
            self._events.append(event)


class WarehouseEventStore:
    """Queue writes so camera processing never waits on SQLite I/O."""

    def __init__(
        self,
        path: pathlib.Path | str,
        queue_size: int = 1000,
        *,
        enabled: bool = True,
    ) -> None:
        self.path = pathlib.Path(path).resolve()
        self._enabled = bool(enabled)
        # Do not even create an empty database while persistent history is
        # disabled.  The running WebUI uses its separate RAM-only history.
        self._using_memory_database = not self._enabled
        self._connection_path = str(self.path) if self._enabled else ":memory:"
        if self._enabled:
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
        connection = sqlite3.connect(self._connection_path, check_same_thread=False)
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

    @property
    def enabled(self) -> bool:
        with self._pending_condition:
            return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """Enable or pause future history writes without deleting old rows."""
        should_activate = bool(enabled) and self._using_memory_database
        if should_activate:
            # No writes can be queued while disabled.  Swap the private
            # in-memory database for the configured SQLite path before any
            # durable event is accepted.
            with self._writer_lock, self._reader_lock:
                self._writer_connection.close()
                self._reader_connection.close()
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._connection_path = str(self.path)
                self._using_memory_database = False
                self._writer_connection = self._connect()
                self._writer_connection.executescript(_SCHEMA)
                self._writer_connection.commit()
                self._reader_connection = self._connect()
        with self._pending_condition:
            self._enabled = bool(enabled)

    def record(self, camera: CameraConfig, detection: TagDetection) -> None:
        if not self.enabled:
            return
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
        if not self.enabled:
            return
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
        if not self.enabled:
            return
        if old_state == new_state:
            return
        self._enqueue("health", (time.time(), camera_id, old_state, new_state, reason))

    def start_runtime(
        self,
        *,
        started_at: float | None = None,
        runtime_id: str | None = None,
    ) -> str:
        """Persist one process run and conservatively close abandoned runs.

        A previously open row means that its process did not execute the
        graceful shutdown path.  Its last proven-alive heartbeat is therefore
        the only safe end of coverage; extending it to this new start would
        incorrectly classify downtime as monitored time.
        """
        start = time.time() if started_at is None else float(started_at)
        identifier = runtime_id or uuid.uuid4().hex
        if not identifier:
            raise ValueError("runtime_id must not be empty")
        with self._writer_lock:
            self._writer_connection.execute(
                """UPDATE runtime_sessions
                   SET stopped_at = MIN(last_seen_at, ?), stop_reason = 'stale'
                   WHERE stopped_at IS NULL""",
                (start,),
            )
            self._writer_connection.execute(
                """INSERT INTO runtime_sessions(
                       runtime_id, started_at, last_seen_at, stopped_at, stop_reason
                   ) VALUES (?, ?, ?, NULL, NULL)""",
                (identifier, start, start),
            )
            self._writer_connection.commit()
        return identifier

    def heartbeat_runtime(
        self,
        runtime_id: str,
        *,
        seen_at: float | None = None,
    ) -> bool:
        """Advance the last proven-alive timestamp of one open runtime."""
        seen = time.time() if seen_at is None else float(seen_at)
        with self._writer_lock:
            cursor = self._writer_connection.execute(
                """UPDATE runtime_sessions
                   SET last_seen_at = MAX(last_seen_at, ?)
                   WHERE runtime_id = ? AND stopped_at IS NULL""",
                (seen, runtime_id),
            )
            self._writer_connection.commit()
        return cursor.rowcount == 1

    def stop_runtime(
        self,
        runtime_id: str,
        *,
        stopped_at: float | None = None,
    ) -> bool:
        """Close a runtime at a proven graceful-shutdown timestamp."""
        stopped = time.time() if stopped_at is None else float(stopped_at)
        with self._writer_lock:
            cursor = self._writer_connection.execute(
                """UPDATE runtime_sessions
                   SET last_seen_at = MAX(last_seen_at, ?),
                       stopped_at = MAX(last_seen_at, ?),
                       stop_reason = 'graceful'
                   WHERE runtime_id = ? AND stopped_at IS NULL""",
                (stopped, stopped, runtime_id),
            )
            self._writer_connection.commit()
        return cursor.rowcount == 1

    def runtime_coverage(
        self,
        since: float,
        until: float,
        *,
        active_runtime_id: str | None = None,
        heartbeat_timeout_s: float = RUNTIME_HEARTBEAT_TIMEOUT_S,
    ) -> list[dict[str, Any]]:
        """Return non-overlapping proven runtime intervals inside a window."""
        lower = float(since)
        upper = float(until)
        if upper <= lower:
            return []
        timeout = max(0.0, float(heartbeat_timeout_s))
        try:
            with self._reader_lock:
                rows = self._reader_connection.execute(
                    """SELECT runtime_id, started_at, last_seen_at,
                              stopped_at, stop_reason
                       FROM runtime_sessions
                       WHERE started_at < ?
                         AND (stopped_at IS NULL OR stopped_at > ?)
                       ORDER BY started_at ASC""",
                    (upper, lower),
                ).fetchall()
        except sqlite3.Error:
            LOGGER.exception("Warehouse runtime-coverage read failed")
            return []

        intervals: list[dict[str, Any]] = []
        for runtime_id, started_at, last_seen_at, stopped_at, stop_reason in rows:
            active = runtime_id == active_runtime_id and stopped_at is None
            if stopped_at is not None:
                covered_until = float(stopped_at)
            elif active:
                # The caller is executing inside this runtime, which itself is
                # proof that the process is alive at least through ``until``.
                covered_until = upper
            else:
                # An orphan open row may be inspected before another startup
                # has closed it. Never infer more than one conservative
                # heartbeat timeout beyond its last proof of life.
                covered_until = min(upper, float(last_seen_at) + timeout)
            covered_from = max(lower, float(started_at))
            covered_until = min(upper, covered_until)
            if covered_until <= covered_from:
                continue

            # A newer runtime takes precedence if clock changes or corrupted
            # legacy data would otherwise create overlapping coverage.
            if intervals and covered_from < intervals[-1]["to"]:
                intervals[-1]["to"] = covered_from
                if intervals[-1]["to"] <= intervals[-1]["from"]:
                    intervals.pop()
            intervals.append(
                {
                    "runtime_id": runtime_id,
                    "from": covered_from,
                    "to": covered_until,
                    "active": active,
                    "stop_reason": stop_reason,
                }
            )
        return intervals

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
