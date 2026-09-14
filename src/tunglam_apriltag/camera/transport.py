"""Select the raw recognition transport independently from camera semantics."""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Mapping

from tunglam_apriltag.camera.models import CameraConfig

RECOGNITION_TRANSPORT_ENV = "APRILTAG_RECOGNITION_TRANSPORT"
# Warehouse occupancy benefits more from bounded latency than excessive frame
# rate. Keep native/high-resolution spatial detail, but cap automatic RTSP at
# 10 FPS so multiple cameras cannot build CPU/memory pressure.
AUTO_RTSP_FPS_LIMIT = 10


@dataclasses.dataclass(frozen=True)
class RecognitionTransportPolicy:
    """One explainable raw-frame format decision with an explicit fallback."""

    pixel_format: str
    reason: str


def capture_fps_limit(config: CameraConfig) -> int:
    """Bound automatic RTSP frame rate without reducing spatial resolution."""
    automatic_rtsp = (
        config.performance_mode == "auto"
        and isinstance(config.source, str)
        and config.source.lower().startswith("rtsp://")
    )
    return AUTO_RTSP_FPS_LIMIT if automatic_rtsp else config.fps


def recognition_transport_policy(
    config: CameraConfig,
    *,
    platform: str | None = None,
    environment: Mapping[str, str] | None = None,
) -> RecognitionTransportPolicy:
    """Use native-resolution GRAY8 for RTSP recognition whenever possible.

    AprilTag and bit-match recognition both operate on luminance. GRAY8 keeps
    every source pixel while cutting raw pipe/memory traffic to one third of
    BGR24. Color is provided by the existing on-demand preview capture, so
    recognition quality is unchanged and WebUI still receives color images.
    ``platform`` remains accepted for API compatibility with existing tests.
    """
    del platform
    values = os.environ if environment is None else environment
    requested = values.get(RECOGNITION_TRANSPORT_ENV, "auto").strip().lower()
    is_rtsp = isinstance(config.source, str) and config.source.lower().startswith("rtsp://")

    if requested not in {"auto", "bgr24", "gray8"}:
        return RecognitionTransportPolicy("bgr24", "invalid_override")
    if requested == "bgr24":
        return RecognitionTransportPolicy("bgr24", "explicit_fallback")
    if requested == "gray8":
        if not is_rtsp:
            return RecognitionTransportPolicy("bgr24", "unsupported_pipeline")
        return RecognitionTransportPolicy("gray8", "explicit_native_gray")
    if is_rtsp:
        return RecognitionTransportPolicy("gray8", "native_gray_auto")
    return RecognitionTransportPolicy("bgr24", "shared_preview_auto")
