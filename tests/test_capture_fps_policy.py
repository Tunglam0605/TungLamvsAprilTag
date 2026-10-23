"""Capture FPS policy bounds automatic RTSP processing to the supported rate."""

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.transport import AUTO_RTSP_FPS_LIMIT, capture_fps_limit


def _camera(*, source: str, performance_mode: str = "auto", fps: int = 15) -> CameraConfig:
    return CameraConfig(
        camera_id="cam-a",
        label="Camera A",
        zone="Kho",
        source=source,
        performance_mode=performance_mode,
        fps=fps,
    )


def test_automatic_rtsp_caps_processing_at_ten_fps_without_changing_resolution() -> None:
    """Auto mode limits temporal load while spatial quality remains source-controlled."""
    assert AUTO_RTSP_FPS_LIMIT == 10
    assert capture_fps_limit(_camera(source="rtsp://camera.invalid/main")) == 10


def test_manual_rtsp_honors_engineer_fps_limit() -> None:
    assert (
        capture_fps_limit(
            _camera(
                source="rtsp://camera.invalid/main",
                performance_mode="manual",
                fps=20,
            )
        )
        == 20
    )


def test_non_rtsp_source_keeps_configured_fps() -> None:
    assert capture_fps_limit(_camera(source="0", fps=25)) == 25
