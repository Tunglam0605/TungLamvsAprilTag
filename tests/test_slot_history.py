from __future__ import annotations

from tunglam_apriltag.web.slot_history import ROW_OVERHEAD_BYTES, SlotStateHistory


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
        }
    ]
    assert history.image(event_id) == b"evidence"
    assert history.latest_state("R01C01") == "EMPTY"
    assert history.latest_state("R99C99") is None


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


def test_slot_history_rejects_non_occupancy_states(tmp_path) -> None:
    history = SlotStateHistory(tmp_path / "history.db")

    try:
        _record(history, occurred_at=1.0, state="FAULT")
    except ValueError as exc:
        assert "EMPTY or OCCUPIED" in str(exc)
    else:
        raise AssertionError("FAULT must not become occupancy history")
