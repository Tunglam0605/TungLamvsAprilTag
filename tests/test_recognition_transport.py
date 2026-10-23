"""Safety contract for Linux raw recognition transport selection."""

from __future__ import annotations

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.transport import recognition_transport_policy


def _camera(**changes: object) -> CameraConfig:
    values = {
        "camera_id": "cam-a",
        "label": "Camera A",
        "zone": "Kho",
        "source": "rtsp://camera.invalid/stream1",
        "detector_mode": "bit_match",
    }
    values.update(changes)
    return CameraConfig(**values)


def test_linux_rtsp_bit_match_automatically_uses_shared_bgr24() -> None:
    policy = recognition_transport_policy(_camera(), platform="linux", environment={})

    assert policy.pixel_format == "bgr24"
    assert policy.reason == "shared_preview_auto"


def test_explicit_bgr24_is_the_runtime_rollback() -> None:
    policy = recognition_transport_policy(
        _camera(),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "bgr24"},
    )

    assert policy.pixel_format == "bgr24"
    assert policy.reason == "explicit_fallback"


def test_gray8_never_changes_non_rtsp_or_full_detector_contracts() -> None:
    for camera in (
        _camera(source="0"),
        _camera(detector_mode="apriltag"),
    ):
        policy = recognition_transport_policy(
            camera,
            platform="linux",
            environment={"APRILTAG_RECOGNITION_TRANSPORT": "gray8"},
        )
        assert policy.pixel_format == "bgr24"
        assert policy.reason == "unsupported_pipeline"


def test_explicit_gray8_remains_available_for_linux_headless_benchmarks() -> None:
    policy = recognition_transport_policy(
        _camera(),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "gray8"},
    )

    assert policy.pixel_format == "gray8"
    assert policy.reason == "explicit_native_gray"


def test_windows_stays_on_bgr24_in_auto_mode() -> None:
    policy = recognition_transport_policy(_camera(), platform="win32", environment={})

    assert policy.pixel_format == "bgr24"
    assert policy.reason == "shared_preview_auto"


def test_invalid_override_fails_safe_to_bgr24() -> None:
    policy = recognition_transport_policy(
        _camera(),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "nv12"},
    )

    assert policy.pixel_format == "bgr24"
    assert policy.reason == "invalid_override"
