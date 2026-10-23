from __future__ import annotations

import pytest

from tunglam_apriltag.web.slot_history import (
    ROW_OVERHEAD_BYTES,
    SQLITE_JOURNAL_SIZE_LIMIT_BYTES,
    SlotStateHistory,
)


def _record(
    history: SlotStateHistory,
    *,
    occurred_at: float,
    state: str,
    image: bytes | None = b"jpeg",
) -> int:
    return history.record(
        occurred_at=occurred_at,
        slot_id="R01C01",
        tag_id=5,
        state=state,
        previous_state="EMPTY" if state == "OCCUPIED" else "OCCUPIED",
        camera_id="camera-a",
        reason="confirmed",
        evidence_jpeg=image,
    )


def test_slot_history_lists_metadata_and_returns_image(tmp_path) -> None:
    history = SlotStateHistory(tmp_path / "history.db", clock=lambda: 1_000.0)
    event_id = _record(history, occurred_at=999.0, state="EMPTY", image=b"evidence")

    result = history.list_events("R01C01")

    assert result["total_count"] == 1
    assert result["events"] == [
        {
            "id": event_id,
            "occurred_at": 999.0,
            "tag_id": 5,
            "state": "EMPTY",
            "previous_state": "OCCUPIED",
            "camera_id": "camera-a",
            "reason": "confirmed",
            "has_image": True,
            "diagnostics": None,
        }
    ]
    assert history.image(event_id) == b"evidence"
    assert history.latest_state("R01C01") == "EMPTY"
    assert history.latest_state("R99C99") is None


def test_slot_history_preserves_transition_diagnostics_and_migrates_old_schema(
    tmp_path,
) -> None:
    import sqlite3

    database = tmp_path / "legacy-history.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE slot_state_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at REAL NOT NULL,
                slot_id TEXT NOT NULL,
                tag_id INTEGER NOT NULL,
                state TEXT NOT NULL,
                previous_state TEXT,
                camera_id TEXT,
                reason TEXT NOT NULL,
                evidence_jpeg BLOB
            )
            """
        )
    history = SlotStateHistory(database, clock=lambda: 1_000.0)
    diagnostics = {
        "mode": "bit_match",
        "matched_bits": 30,
        "required_matched_bits": 25,
        "decision": {"reason": "tag_visible_confirmed"},
    }
    event_id = history.record(
        occurred_at=999.0,
        slot_id="R01C01",
        tag_id=5,
        state="EMPTY",
        previous_state="OCCUPIED",
        camera_id="camera-a",
        reason="tag_visible_confirmed",
        evidence_jpeg=None,
        diagnostics=diagnostics,
    )

    event = history.list_events("R01C01")["events"][0]

    assert event["id"] == event_id
    assert event["diagnostics"] == diagnostics


def test_slot_history_expires_records_older_than_retention(tmp_path) -> None:
    now = [1_000.0]
    history = SlotStateHistory(
        tmp_path / "history.db",
        retention_seconds=60.0,
        clock=lambda: now[0],
    )
    expired_id = _record(history, occurred_at=999.0, state="EMPTY")
    now[0] = 1_061.0

    assert history.cleanup() == 1
    assert history.image(expired_id) is None
    assert history.list_events("R01C01")["total_count"] == 0


def test_slot_history_reclaims_pages_and_bounds_wal(tmp_path) -> None:
    history = SlotStateHistory(tmp_path / "history.db")

    with history._connect() as connection:
        assert connection.execute("PRAGMA auto_vacuum").fetchone()[0] == 1
        assert (
            connection.execute("PRAGMA journal_size_limit").fetchone()[0]
            == SQLITE_JOURNAL_SIZE_LIMIT_BYTES
        )


def test_slot_history_deletes_oldest_first_when_storage_limit_is_reached(tmp_path) -> None:
    image_size = 100
    history = SlotStateHistory(
        tmp_path / "history.db",
        max_storage_bytes=(ROW_OVERHEAD_BYTES + image_size) * 2,
        clock=lambda: 1_000.0,
    )
    oldest = _record(history, occurred_at=997.0, state="EMPTY", image=b"a" * image_size)
    middle = _record(history, occurred_at=998.0, state="OCCUPIED", image=b"b" * image_size)
    newest = _record(history, occurred_at=999.0, state="EMPTY", image=b"c" * image_size)

    result = history.list_events("R01C01")

    assert [event["id"] for event in result["events"]] == [newest, middle]
    assert history.image(oldest) is None
    assert result["storage_bytes"] <= result["max_storage_bytes"]


def test_slot_history_filters_one_half_open_date_range(tmp_path) -> None:
    history = SlotStateHistory(tmp_path / "history.db", clock=lambda: 1_000.0)
    _record(history, occurred_at=100.0, state="EMPTY")
    included = _record(history, occurred_at=200.0, state="OCCUPIED")
    _record(history, occurred_at=300.0, state="EMPTY")

    result = history.list_events("R01C01", start_at=150.0, end_at=300.0)

    assert result["total_count"] == 1
    assert [event["id"] for event in result["events"]] == [included]
    with pytest.raises(ValueError, match="later than start"):
        history.list_events("R01C01", start_at=300.0, end_at=300.0)


def test_slot_history_rejects_non_occupancy_states(tmp_path) -> None:
    history = SlotStateHistory(tmp_path / "history.db")

    try:
        _record(history, occurred_at=1.0, state="FAULT")
    except ValueError as exc:
        assert "EMPTY or OCCUPIED" in str(exc)
    else:
        raise AssertionError("FAULT must not become occupancy history")


def test_public_slot_history_is_bounded_and_excludes_private_metadata(tmp_path) -> None:
    history = SlotStateHistory(tmp_path / "history.db", clock=lambda: 1_000.0)
    _record(history, occurred_at=999.0, state="EMPTY", image=b"evidence")

    result = history.list_public_events("R01C01")

    assert result["events"] == [
        {
            "occurred_at": 999.0,
            "state": "EMPTY",
            "previous_state": "OCCUPIED",
            "has_image": True,
        }
    ]
    serialized = str(result)
    for private_value in ("camera-a", "tag_id", "diagnostics", "storage_bytes"):
        assert private_value not in serialized

    for invalid_offset in (-1, 10_001, 9_223_372_036_854_775_808):
        with pytest.raises(ValueError, match="Offset must be between"):
            history.list_public_events("R01C01", offset=invalid_offset)
    for invalid_limit in (0, 101):
        with pytest.raises(ValueError, match="Limit must be between"):
            history.list_public_events("R01C01", limit=invalid_limit)
