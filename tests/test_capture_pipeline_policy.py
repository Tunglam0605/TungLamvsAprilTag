"""Capture policy contracts shared by Live liveness and Warehouse recognition."""

from __future__ import annotations

import dataclasses

import pytest

from tunglam_apriltag.camera.models import CameraConfig


def _camera(*, live: bool = False) -> CameraConfig:
    return CameraConfig(
        camera_id="camera-a",
        label="A",
        zone="warehouse",
        source="rtsp://example.invalid/live",
        width=1920,
        height=1080,
        role="live_monitor" if live else "warehouse_vision",
    )


def test_live_liveness_source_keeps_gray_low_resource_rtsp_contract() -> None:
    from tunglam_apriltag.camera.capture_policy import build_capture_source_options

    options = build_capture_source_options(
        _camera(live=True),
        capture_fps=2,
        read_timeout_s=4.5,
        recognition_pixel_format="bgr24",
    )
    assert options == {
        "width": 1920,
        "height": 1080,
        "fps": 2,
        "read_timeout_s": 4.5,
        "prefer_native_resolution": True,
        "pixel_format": "gray8",
        "maximum_width": 640,
        "prefer_cached_resolution": True,
        "low_latency_start": True,
        "thread_budget": 1,
    }


@pytest.mark.parametrize(
    ("pixel_format", "expected_pixel_key"),
    [("bgr24", False), ("gray8", True)],
)
def test_warehouse_source_options_keep_configured_pixel_format(
    pixel_format: str,
    expected_pixel_key: bool,
) -> None:
    from tunglam_apriltag.camera.capture_policy import build_capture_source_options

    camera = dataclasses.replace(_camera(), resolution_mode="manual")
    options = build_capture_source_options(
        camera,
        capture_fps=12,
        read_timeout_s=7.0,
        recognition_pixel_format=pixel_format,
    )
    assert options["fps"] == 12
    assert options["read_timeout_s"] == 7.0
    assert options["prefer_native_resolution"] is False
    assert ("pixel_format" in options) is expected_pixel_key
    if expected_pixel_key:
        assert options["pixel_format"] == "gray8"
    assert "maximum_width" not in options
    assert "low_latency_start" not in options


def test_capture_pacer_drops_early_frames_but_tolerates_jitter_and_long_gaps() -> None:
    from tunglam_apriltag.camera.capture_policy import CaptureOutputPacer

    pacer = CaptureOutputPacer(fps_limit=5, output_fps_capped=False)
    assert pacer.should_publish(10.0) is True
    assert pacer.should_publish(10.17) is False
    assert pacer.should_publish(10.1900000001) is True
    assert pacer.should_publish(10.21) is False
    assert pacer.should_publish(10.9) is True
    assert pacer.should_publish(10.91) is False
    assert pacer.should_publish(11.0) is True


def test_capture_pacer_backend_capability_and_new_sessions_are_independent() -> None:
    from tunglam_apriltag.camera.capture_policy import CaptureOutputPacer

    capped = CaptureOutputPacer(fps_limit=5, output_fps_capped=True)
    assert all(capped.should_publish(tick) for tick in (10.0, 10.01, 10.02))

    first_session = CaptureOutputPacer(fps_limit=5, output_fps_capped=False)
    assert first_session.should_publish(10.0) is True
    assert first_session.should_publish(10.01) is False

    reconnect = CaptureOutputPacer(fps_limit=5, output_fps_capped=False)
    assert reconnect.should_publish(10.01) is True
