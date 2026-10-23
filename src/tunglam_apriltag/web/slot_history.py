"""Bounded audit history for confirmed warehouse-slot occupancy changes."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_STORAGE_BYTES = 1_000_000_000
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MAX_PUBLIC_HISTORY_OFFSET = 10_000
ROW_OVERHEAD_BYTES = 512
RECORDED_STATES = frozenset({"EMPTY", "OCCUPIED"})
SQLITE_JOURNAL_SIZE_LIMIT_BYTES = 16 * 1024 * 1024
LOGGER = logging.getLogger(__name__)


class SlotStateHistory:
    """Store confirmed EMPTY/OCCUPIED events and optional JPEG evidence."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        retention_seconds: float = RETENTION_SECONDS,
        max_storage_bytes: int = MAX_STORAGE_BYTES,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.database_path = Path(database_path).resolve()
        self.retention_seconds = max(60.0, float(retention_seconds))
        self.max_storage_bytes = max(1, int(max_storage_bytes))
        self._clock = clock
        self._lock = threading.RLock()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            self._ensure_auto_vacuum(connection)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS slot_state_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at REAL NOT NULL,
                    slot_id TEXT NOT NULL,
                    tag_id INTEGER NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('EMPTY', 'OCCUPIED')),
                    previous_state TEXT,
                    camera_id TEXT,
                    reason TEXT NOT NULL,
                    evidence_jpeg BLOB,
                    diagnostics_json TEXT
                )
                """
            )
            columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(slot_state_history)")
            }
            if "diagnostics_json" not in columns:
                connection.execute(
                    "ALTER TABLE slot_state_history ADD COLUMN diagnostics_json TEXT"
                )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_slot_state_history_lookup
                ON slot_state_history(slot_id, occurred_at DESC, id DESC)
                """
            )
        self.cleanup()

    def record(
        self,
        *,
        occurred_at: float,
        slot_id: str,
        tag_id: int,
        state: str,
        previous_state: str | None,
        camera_id: str | None,
        reason: str,
        evidence_jpeg: bytes | None,
        diagnostics: dict[str, Any] | None = None,
    ) -> int:
        """Persist one confirmed state transition, then enforce both limits."""
        normalized_state = str(state).upper()
        if normalized_state not in RECORDED_STATES:
            raise ValueError("Only confirmed EMPTY or OCCUPIED states can be stored")
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, self._clock())
            cursor = connection.execute(
                """
                INSERT INTO slot_state_history (
                    occurred_at, slot_id, tag_id, state, previous_state,
                    camera_id, reason, evidence_jpeg, diagnostics_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    float(occurred_at),
                    str(slot_id),
                    int(tag_id),
                    normalized_state,
                    str(previous_state).upper() if previous_state else None,
                    str(camera_id) if camera_id else None,
                    str(reason),
                    sqlite3.Binary(evidence_jpeg) if evidence_jpeg else None,
                    self._encode_diagnostics(diagnostics),
                ),
            )
            event_id = int(cursor.lastrowid)
            self._trim_to_size(connection)
            return event_id

    def list_events(
        self,
        slot_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        state: str | None = None,
        start_at: float | None = None,
        end_at: float | None = None,
    ) -> dict[str, Any]:
        """Return newest-first event metadata without loading image BLOBs."""
        page_size = min(MAX_PAGE_SIZE, max(1, int(limit)))
        page_offset = max(0, int(offset))
        normalized_state = str(state or "").upper() or None
        if normalized_state is not None and normalized_state not in RECORDED_STATES:
            raise ValueError("State filter must be EMPTY or OCCUPIED")
        normalized_start = float(start_at) if start_at is not None else None
        normalized_end = float(end_at) if end_at is not None else None
        if normalized_start is not None and not math.isfinite(normalized_start):
            raise ValueError("Start time must be a finite timestamp")
        if normalized_end is not None and not math.isfinite(normalized_end):
            raise ValueError("End time must be a finite timestamp")
        if (
            normalized_start is not None
            and normalized_end is not None
            and normalized_end <= normalized_start
        ):
            raise ValueError("End time must be later than start time")
        now = self._clock()
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, now)
            self._trim_to_size(connection)
            where = "slot_id = ?"
            parameters: list[object] = [str(slot_id)]
            if normalized_state is not None:
                where += " AND state = ?"
                parameters.append(normalized_state)
            if normalized_start is not None:
                where += " AND occurred_at >= ?"
                parameters.append(normalized_start)
            if normalized_end is not None:
                where += " AND occurred_at < ?"
                parameters.append(normalized_end)
            count = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM slot_state_history WHERE {where}",  # noqa: S608
                    parameters,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT id, occurred_at, tag_id, state, previous_state,
                       camera_id, reason, evidence_jpeg IS NOT NULL, diagnostics_json
                FROM slot_state_history
                WHERE {where}
                ORDER BY occurred_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,  # noqa: S608
                (*parameters, page_size, page_offset),
            ).fetchall()
            storage_bytes = self._storage_bytes(connection)
        return {
            "slot_id": str(slot_id),
            "retention_days": int(self.retention_seconds // (24 * 60 * 60)),
            "max_storage_bytes": self.max_storage_bytes,
            "storage_bytes": storage_bytes,
            "total_count": count,
            "offset": page_offset,
            "limit": page_size,
            "has_more": page_offset + len(rows) < count,
            "events": [
                {
                    "id": int(row[0]),
                    "occurred_at": float(row[1]),
                    "tag_id": int(row[2]),
                    "state": str(row[3]),
                    "previous_state": str(row[4]) if row[4] else None,
                    "camera_id": str(row[5]) if row[5] else None,
                    "reason": str(row[6]),
                    "has_image": bool(row[7]),
                    "diagnostics": self._decode_diagnostics(row[8]),
                }
                for row in rows
            ],
        }

    def list_public_events(
        self,
        slot_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        state: str | None = None,
    ) -> dict[str, Any]:
        """Return the lightweight, read-only metadata allowed for guest history."""
        page_size = int(limit)
        page_offset = int(offset)
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError(f"Limit must be between 1 and {MAX_PAGE_SIZE}")
        if not 0 <= page_offset <= MAX_PUBLIC_HISTORY_OFFSET:
            raise ValueError(
                f"Offset must be between 0 and {MAX_PUBLIC_HISTORY_OFFSET}"
            )
        normalized_state = str(state or "").upper() or None
        if normalized_state is not None and normalized_state not in RECORDED_STATES:
            raise ValueError("State filter must be EMPTY or OCCUPIED")

        where = "slot_id = ? AND occurred_at >= ?"
        parameters: list[object] = [
            str(slot_id),
            self._clock() - self.retention_seconds,
        ]
        if normalized_state is not None:
            where += " AND state = ?"
            parameters.append(normalized_state)
        with self._lock, self._connect() as connection:
            count = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM slot_state_history WHERE {where}",  # noqa: S608
                    parameters,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT occurred_at, state, previous_state,
                       evidence_jpeg IS NOT NULL
                FROM slot_state_history
                WHERE {where}
                ORDER BY occurred_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,  # noqa: S608
                (*parameters, page_size, page_offset),
            ).fetchall()
        return {
            "slot_id": str(slot_id),
            "retention_days": int(self.retention_seconds // (24 * 60 * 60)),
            "total_count": count,
            "offset": page_offset,
            "limit": page_size,
            "has_more": page_offset + len(rows) < count,
            "events": [
                {
                    "occurred_at": float(row[0]),
                    "state": str(row[1]),
                    "previous_state": str(row[2]) if row[2] else None,
                    "has_image": bool(row[3]),
                }
                for row in rows
            ],
        }

    def image(self, event_id: int) -> bytes | None:
        """Return one retained evidence image by opaque numeric event ID."""
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, self._clock())
            row = connection.execute(
                "SELECT evidence_jpeg FROM slot_state_history WHERE id = ?",
                (int(event_id),),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return bytes(row[0])

    def latest_state(self, slot_id: str) -> str | None:
        """Return the newest retained occupancy state without loading its image."""
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, self._clock())
            self._trim_to_size(connection)
            row = connection.execute(
                """
                SELECT state FROM slot_state_history
                WHERE slot_id = ?
                ORDER BY occurred_at DESC, id DESC
                LIMIT 1
                """,
                (str(slot_id),),
            ).fetchone()
        return str(row[0]) if row is not None else None

    def cleanup(self) -> int:
        """Delete expired events, then oldest events until usage is at most 1 GB."""
        with self._lock, self._connect() as connection:
            removed = self._delete_expired(connection, self._clock())
            removed += self._trim_to_size(connection)
        if removed:
            self._truncate_wal()
        return removed

    def _delete_expired(self, connection: sqlite3.Connection, now: float) -> int:
        cursor = connection.execute(
            "DELETE FROM slot_state_history WHERE occurred_at < ?",
            (float(now) - self.retention_seconds,),
        )
        return max(0, int(cursor.rowcount))

    def _trim_to_size(self, connection: sqlite3.Connection) -> int:
        removed = 0
        storage_bytes = self._storage_bytes(connection)
        while storage_bytes > self.max_storage_bytes:
            rows = connection.execute(
                """
                SELECT id, COALESCE(LENGTH(evidence_jpeg), 0)
                           + COALESCE(LENGTH(diagnostics_json), 0) + ?
                FROM slot_state_history
                ORDER BY occurred_at ASC, id ASC
                LIMIT 100
                """,
                (ROW_OVERHEAD_BYTES,),
            ).fetchall()
            if not rows:
                break
            delete_ids: list[int] = []
            for event_id, event_bytes in rows:
                delete_ids.append(int(event_id))
                storage_bytes -= int(event_bytes)
                if storage_bytes <= self.max_storage_bytes:
                    break
            placeholders = ",".join("?" for _ in delete_ids)
            connection.execute(
                f"DELETE FROM slot_state_history WHERE id IN ({placeholders})",  # noqa: S608
                delete_ids,
            )
            removed += len(delete_ids)
        return removed

    @staticmethod
    def _storage_bytes(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            """
            SELECT COALESCE(SUM(
                COALESCE(LENGTH(evidence_jpeg), 0)
                + COALESCE(LENGTH(diagnostics_json), 0) + ?
            ), 0)
            FROM slot_state_history
            """,
            (ROW_OVERHEAD_BYTES,),
        ).fetchone()
        return int(row[0])

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10.0)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute(f"PRAGMA journal_size_limit={SQLITE_JOURNAL_SIZE_LIMIT_BYTES}")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA temp_store=MEMORY")
        connection.execute("PRAGMA secure_delete=ON")
        return connection

    @staticmethod
    def _ensure_auto_vacuum(connection: sqlite3.Connection) -> None:
        """Make deleted evidence pages return to disk on commit."""
        mode = int(connection.execute("PRAGMA auto_vacuum").fetchone()[0])
        if mode == 1:  # FULL
            return
        connection.execute("PRAGMA auto_vacuum=FULL")
        connection.execute("VACUUM")

    def _truncate_wal(self) -> None:
        """Best-effort WAL compaction after retention actually removed rows."""
        try:
            with self._connect() as connection:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError as exc:
            LOGGER.debug("Slot history WAL checkpoint deferred: %s", exc)

    @staticmethod
    def _encode_diagnostics(diagnostics: dict[str, Any] | None) -> str | None:
        if not diagnostics:
            return None
        return json.dumps(
            diagnostics,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )

    @staticmethod
    def _decode_diagnostics(value: object) -> dict[str, Any] | None:
        if not value:
            return None
        try:
            decoded = json.loads(str(value))
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        return decoded if isinstance(decoded, dict) else None

