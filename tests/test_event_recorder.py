from __future__ import annotations

import time

import pytest

from tunglam_apriltag.web.event_recorder import EventRecorder, EventRecorderConfig


def test_disabled_recorder_does_not_create_files(tmp_path) -> None:
    recorder = EventRecorder(tmp_path / "events.jsonl")
    assert not recorder.record("SLOT_STATE_TRANSITION", slot_id="S-1")
    recorder.close()
    assert not (tmp_path / "events.jsonl").exists()


def test_schema_roundtrip_and_secret_redaction(tmp_path) -> None:
    recorder = EventRecorder(tmp_path / "events.jsonl", config=EventRecorderConfig(enabled=True))
    assert recorder.record(
        "SLOT_STATE_TRANSITION",
        camera_id="cam-1",
        slot_id="S-1",
        current_state="EMPTY",
        reason="camera reconnect failed at rtsp://user:password@example/live",
        metadata={
            "rtsp_url": "rtsp://user:password@example",
            "note": "rtsp://user:password@example",
            "nested": {"token": "nope"},
        },
    )
    assert recorder.record("CAMERA_FAULT", reason="camera offline")
    recorder.close()
    events = recorder.query()
    event = events[1]
    assert event["schema_version"] == 1
    assert event["event_id"]
    assert event["metadata"]["rtsp_url"] == "[REDACTED]"
    assert event["metadata"]["note"] == "[REDACTED]"
    assert event["metadata"]["nested"]["token"] == "[REDACTED]"
    assert event["reason"] == "[REDACTED]"
    assert events[0]["reason"] == "camera offline"
    assert "password@example" not in (tmp_path / "events.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "settings",
    [
        {"queue_size": 0},
        {"max_records": 0},
        {"max_bytes": 0},
        {"max_age_seconds": 0},
        {"shutdown_timeout_s": -0.1},
    ],
)
def test_invalid_config_bounds_fail_before_recorder_start(settings) -> None:
    with pytest.raises(ValueError):
        EventRecorderConfig(**settings)


def test_queue_overflow_is_nonblocking(tmp_path) -> None:
    recorder = EventRecorder(
        tmp_path / "events.jsonl", config=EventRecorderConfig(enabled=True, queue_size=1)
    )
    recorder._append = lambda event: time.sleep(0.2)  # type: ignore[method-assign]
    recorder.record("CAMERA_STATE_CHANGE")
    recorder.record("CAMERA_STATE_CHANGE")
    started = time.monotonic()
    recorder.record("CAMERA_STATE_CHANGE")
    assert time.monotonic() - started < 0.05
    recorder.close()
    assert recorder.summary()["dropped_queue_full"] >= 1


def test_retention_and_writer_failure_are_contained(tmp_path) -> None:
    path = tmp_path / "events.jsonl"
    recorder = EventRecorder(
        path,
        config=EventRecorderConfig(enabled=True, max_records=2, max_bytes=10_000),
    )
    for number in range(4):
        assert recorder.record("GEOMETRY_EVENT", metadata={"number": number})
    recorder.close()
    assert len(recorder.query(limit=10)) == 2

    failed = EventRecorder(path, config=EventRecorderConfig(enabled=True))
    failed._append = lambda event: (_ for _ in ()).throw(OSError("disk unavailable"))  # type: ignore[method-assign]
    assert failed.record("CAMERA_FAULT")
    failed.close()
    assert failed.summary()["writer_failures"] == 1
    failed.close()
