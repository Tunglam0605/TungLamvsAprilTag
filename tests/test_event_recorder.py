from __future__ import annotations

import os
import time

import pytest

from tunglam_apriltag.web.event_recorder import (
    EventRecorder,
    EventRecorderConfig,
    sanitize_metadata,
)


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
    assert event["metadata"]["note"] == "rtsp://[REDACTED]@example"
    assert event["metadata"]["nested"]["token"] == "[REDACTED]"
    assert event["reason"] == "camera reconnect failed at rtsp://[REDACTED]@example/live"
    assert events[0]["reason"] == "camera offline"
    assert "password@example" not in (tmp_path / "events.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "value",
    [
        "password=letmein",
        "PASSWD = letmein",
        "https://example.test/live?token=abc123&normal=value",
        "api-key=abc123",
        "Authorization: Bearer abc.def.ghi",
        "authorization: basic dXNlcjpwYXNz",
        "rtsp://operator:letmein@example.test/live",
        "https://operator:p%40ss@example.test/live",
        "access-token=abc123 refresh_token=def456",
        "authorization=Bearer abc.def.ghi",
        "X-Authorization: Basic dXNlcjpwYXNz",
        "request used Bearer abc.def.ghi",
        "https://user:pass@example.test/?refresh_token=abc123&normal=value",
        "credential: abc123; secret=def456",
    ],
)
def test_string_redaction_masks_embedded_credentials(value) -> None:
    redacted = sanitize_metadata(value)
    assert "letmein" not in redacted
    assert "abc123" not in redacted
    assert "abc.def.ghi" not in redacted
    assert "dXNlcjpwYXNz" not in redacted
    assert "def456" not in redacted
    assert "pass@example" not in redacted
    assert "[REDACTED]" in redacted


def test_sensitive_mapping_keys_are_redacted_recursively() -> None:
    redacted = sanitize_metadata(
        {
            "api_key": "key-value",
            "Authorization": "Bearer abc.def.ghi",
            "nested": [{"access_token": "token-value"}, {"password": "hunter2"}],
        }
    )

    assert redacted == {
        "api_key": "[REDACTED]",
        "Authorization": "[REDACTED]",
        "nested": [{"access_token": "[REDACTED]"}, {"password": "[REDACTED]"}],
    }


def test_string_redaction_applies_to_nested_exception_reason_and_note(tmp_path) -> None:
    recorder = EventRecorder(tmp_path / "events.jsonl", config=EventRecorderConfig(enabled=True))
    assert recorder.record(
        "CAMERA_FAULT",
        reason="connection failed: password=letmein",
        metadata={
            "nested": {
                "exception": RuntimeError("Authorization: Basic dXNlcjpwYXNz"),
                "note": "https://example.test/?token=abc123",
            }
        },
    )
    recorder.close()
    persisted = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert "letmein" not in persisted
    assert "dXNlcjpwYXNz" not in persisted
    assert "abc123" not in persisted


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


@pytest.mark.parametrize("failure", ["temp", "replace", "unlink"])
def test_retention_failures_are_counted_and_producer_remains_nonblocking(
    tmp_path, monkeypatch, failure
) -> None:
    path = tmp_path / "events.jsonl"
    recorder = EventRecorder(path, config=EventRecorderConfig(enabled=True, queue_size=2))

    if failure == "temp":
        original_open = type(path).open

        def fail_temp_open(current_path, *args, **kwargs):
            if current_path.suffix == ".tmp":
                raise OSError("temporary write unavailable")
            return original_open(current_path, *args, **kwargs)

        monkeypatch.setattr(type(path), "open", fail_temp_open)
    else:

        def fail_replace(*args):
            raise OSError("replace unavailable")

        monkeypatch.setattr(os, "replace", fail_replace)
        if failure == "unlink":

            def fail_unlink(*args, **kwargs):
                raise OSError("unlink unavailable")

            monkeypatch.setattr(type(path), "unlink", fail_unlink)

    started = time.monotonic()
    assert recorder.record("CAMERA_FAULT", reason="token=abc123")
    assert time.monotonic() - started < 0.05
    recorder.close()
    failures = recorder.summary()["retention_failures"]
    assert failures >= (2 if failure == "unlink" else 1)
