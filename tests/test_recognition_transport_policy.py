"""Recognition transport keeps spatial quality while reducing raw bandwidth."""

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.transport import recognition_transport_policy


def _camera(source: str, detector_mode: str = "apriltag") -> CameraConfig:
    return CameraConfig(
        camera_id="cam-a",
        label="Camera A",
        zone="Kho",
        source=source,
        detector_mode=detector_mode,
    )


def test_auto_rtsp_uses_native_gray_for_apriltag() -> None:
    policy = recognition_transport_policy(_camera("rtsp://camera.invalid/main"), environment={})
    assert policy.pixel_format == "gray8"
    assert policy.reason == "native_gray_auto"


def test_auto_rtsp_uses_native_gray_for_bit_match() -> None:
    policy = recognition_transport_policy(
        _camera("rtsp://camera.invalid/main", detector_mode="bit_match"),
        environment={},
    )
    assert policy.pixel_format == "gray8"


def test_explicit_bgr24_remains_available_for_fallback() -> None:
    policy = recognition_transport_policy(
        _camera("rtsp://camera.invalid/main"),
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "bgr24"},
    )
    assert policy.pixel_format == "bgr24"


def test_non_rtsp_auto_keeps_bgr24() -> None:
    policy = recognition_transport_policy(_camera("0"), environment={})
    assert policy.pixel_format == "bgr24"
