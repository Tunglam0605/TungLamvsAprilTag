"""Capture FPS policy keeps automatic RTSP at the camera's native cadence."""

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


def test_automatic_rtsp_accepts_native_camera_fps_up_to_safe_ceiling() -> None:
    assert capture_fps_limit(_camera(source="rtsp://camera.invalid/main")) == (
        AUTO_RTSP_FPS_LIMIT
    )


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
