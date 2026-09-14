"""Safety contract for quality-preserving raw recognition transport selection."""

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


def test_rtsp_auto_uses_native_gray_without_spatial_downscale() -> None:
    for platform in ("linux", "win32"):
        policy = recognition_transport_policy(_camera(), platform=platform, environment={})
        assert policy.pixel_format == "gray8"
        assert policy.reason == "native_gray_auto"


def test_explicit_bgr24_is_the_runtime_rollback() -> None:
    policy = recognition_transport_policy(
        _camera(),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "bgr24"},
    )

    assert policy.pixel_format == "bgr24"
    assert policy.reason == "explicit_fallback"


def test_explicit_gray8_rejects_non_rtsp_but_supports_both_detectors() -> None:
    non_rtsp = recognition_transport_policy(
        _camera(source="0"),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "gray8"},
    )
    assert non_rtsp.pixel_format == "bgr24"
    assert non_rtsp.reason == "unsupported_pipeline"

    apriltag = recognition_transport_policy(
        _camera(detector_mode="apriltag"),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "gray8"},
    )
    assert apriltag.pixel_format == "gray8"
    assert apriltag.reason == "explicit_native_gray"


def test_explicit_gray8_is_available_for_rtsp_recognition() -> None:
    policy = recognition_transport_policy(
        _camera(),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "gray8"},
    )

    assert policy.pixel_format == "gray8"
    assert policy.reason == "explicit_native_gray"


def test_invalid_override_fails_safe_to_bgr24() -> None:
    policy = recognition_transport_policy(
        _camera(),
        platform="linux",
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "nv12"},
    )

    assert policy.pixel_format == "bgr24"
    assert policy.reason == "invalid_override"
