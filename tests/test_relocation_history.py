"""Retention and pagination tests for automatic reference relocation history."""

from __future__ import annotations

from tunglam_apriltag.web.relocation_history import (
    RETENTION_SECONDS,
    SQLITE_JOURNAL_SIZE_LIMIT_BYTES,
    ReferenceRelocationHistory,
)


def test_history_records_images_counts_occurrences_and_expires(tmp_path) -> None:
    now = [1_000_000.0]
    store = ReferenceRelocationHistory(
        tmp_path / "history.db",
        clock=lambda: now[0],
    )
    corners = ((0.1, 0.3), (0.3, 0.3), (0.3, 0.1), (0.1, 0.1))
    first_id = store.record(
        occurred_at=now[0],
        camera_id="gate-a",
        slot_id="A01",
        tag_id=4,
        family="tagStandard41h12",
        previous_corners=corners,
        new_corners=corners,
        evidence_jpeg=b"first-jpeg",
    )
    now[0] += 60.0
    second_id = store.record(
        occurred_at=now[0],
        camera_id="gate-a",
        slot_id="A01",
        tag_id=4,
        family="tagStandard41h12",
        previous_corners=corners,
        new_corners=corners,
        evidence_jpeg=b"second-jpeg",
    )

    first_page = store.list_events("gate-a", "A01", 4, limit=1)
    assert first_page["total_count"] == 2
    assert first_page["has_more"] is True
    assert first_page["events"][0]["id"] == second_id
    assert first_page["events"][0]["occurrence_number"] == 2
    assert store.image(first_id) == b"first-jpeg"

    second_page = store.list_events("gate-a", "A01", 4, limit=1, offset=1)
    assert second_page["events"][0]["occurrence_number"] == 1

    now[0] += RETENTION_SECONDS + 1.0
    assert store.cleanup() == 2
    assert store.list_events("gate-a", "A01", 4)["total_count"] == 0
    assert store.image(second_id) is None


def test_relocation_history_reclaims_pages_and_bounds_wal(tmp_path) -> None:
    store = ReferenceRelocationHistory(tmp_path / "history.db")

    with store._connect() as connection:
        assert connection.execute("PRAGMA auto_vacuum").fetchone()[0] == 1
        assert (
            connection.execute("PRAGMA journal_size_limit").fetchone()[0]
            == SQLITE_JOURNAL_SIZE_LIMIT_BYTES
        )
