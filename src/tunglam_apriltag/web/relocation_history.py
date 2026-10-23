"""Seven-day audit history for automatic AprilTag reference relocation."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

RETENTION_SECONDS = 7 * 24 * 60 * 60
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
SQLITE_JOURNAL_SIZE_LIMIT_BYTES = 16 * 1024 * 1024
LOGGER = logging.getLogger(__name__)


class ReferenceRelocationHistory:
    """Persist relocation metadata and compact evidence images in SQLite."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        retention_seconds: float = RETENTION_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.database_path = Path(database_path).resolve()
        self.retention_seconds = max(60.0, float(retention_seconds))
        self._clock = clock
        self._lock = threading.RLock()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            self._ensure_auto_vacuum(connection)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS reference_relocations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at REAL NOT NULL,
                    camera_id TEXT NOT NULL,
                    slot_id TEXT NOT NULL,
                    tag_id INTEGER NOT NULL,
                    family TEXT NOT NULL,
                    previous_corners_json TEXT NOT NULL,
                    new_corners_json TEXT NOT NULL,
                    evidence_jpeg BLOB
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reference_relocations_lookup
                ON reference_relocations(camera_id, slot_id, tag_id, occurred_at)
                """
            )
        self.cleanup()

    def record(
        self,
        *,
        occurred_at: float,
        camera_id: str,
        slot_id: str,
        tag_id: int,
        family: str,
        previous_corners: tuple[tuple[float, float], ...],
        new_corners: tuple[tuple[float, float], ...],
        evidence_jpeg: bytes | None,
    ) -> int:
        """Store one relocation after the new reference was persisted successfully."""
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, self._clock())
            cursor = connection.execute(
                """
                INSERT INTO reference_relocations (
                    occurred_at, camera_id, slot_id, tag_id, family,
                    previous_corners_json, new_corners_json, evidence_jpeg
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    float(occurred_at),
                    str(camera_id),
                    str(slot_id),
                    int(tag_id),
                    str(family),
                    json.dumps(previous_corners, separators=(",", ":")),
                    json.dumps(new_corners, separators=(",", ":")),
                    sqlite3.Binary(evidence_jpeg) if evidence_jpeg else None,
                ),
            )
            return int(cursor.lastrowid)

    def list_events(
        self,
        camera_id: str,
        slot_id: str,
        tag_id: int,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return newest-first metadata without loading image BLOBs."""
        page_size = min(MAX_PAGE_SIZE, max(1, int(limit)))
        page_offset = max(0, int(offset))
        now = self._clock()
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, now)
            parameters = (str(camera_id), str(slot_id), int(tag_id))
            count = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM reference_relocations
                    WHERE camera_id = ? AND slot_id = ? AND tag_id = ?
                    """,
                    parameters,
                ).fetchone()[0]
            )
            rows = connection.execute(
                """
                SELECT id, occurred_at, family,
                       previous_corners_json, new_corners_json,
                       evidence_jpeg IS NOT NULL
                FROM reference_relocations
                WHERE camera_id = ? AND slot_id = ? AND tag_id = ?
                ORDER BY occurred_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (*parameters, page_size, page_offset),
            ).fetchall()
        events = []
        for index, row in enumerate(rows):
            events.append(
                {
                    "id": int(row[0]),
                    "occurred_at": float(row[1]),
                    "family": str(row[2]),
                    "previous_corners": json.loads(row[3]),
                    "new_corners": json.loads(row[4]),
                    "has_image": bool(row[5]),
                    "occurrence_number": count - page_offset - index,
                }
            )
        return {
            "camera_id": str(camera_id),
            "slot_id": str(slot_id),
            "tag_id": int(tag_id),
            "retention_days": int(self.retention_seconds // (24 * 60 * 60)),
            "total_count": count,
            "offset": page_offset,
            "limit": page_size,
            "has_more": page_offset + len(events) < count,
            "events": events,
        }

    def image(self, event_id: int) -> bytes | None:
        """Return one retained evidence image by opaque numeric event ID."""
        now = self._clock()
        with self._lock, self._connect() as connection:
            self._delete_expired(connection, now)
            row = connection.execute(
                "SELECT evidence_jpeg FROM reference_relocations WHERE id = ?",
                (int(event_id),),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return bytes(row[0])

    def cleanup(self) -> int:
        """Delete all records and images older than the seven-day retention window."""
        with self._lock, self._connect() as connection:
            removed = self._delete_expired(connection, self._clock())
        if removed:
            self._truncate_wal()
        return removed

    def _delete_expired(self, connection: sqlite3.Connection, now: float) -> int:
        cursor = connection.execute(
            "DELETE FROM reference_relocations WHERE occurred_at < ?",
            (float(now) - self.retention_seconds,),
        )
        return max(0, int(cursor.rowcount))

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
        """Make expired evidence release database pages instead of only rows."""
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
            LOGGER.debug("Reference history WAL checkpoint deferred: %s", exc)

