"""Select the raw recognition transport independently from camera semantics."""

from __future__ import annotations

import dataclasses
import os
import sys
from collections.abc import Mapping

from tunglam_apriltag.camera.models import CameraConfig

RECOGNITION_TRANSPORT_ENV = "APRILTAG_RECOGNITION_TRANSPORT"
AUTO_RTSP_FPS_LIMIT = 60


@dataclasses.dataclass(frozen=True)
class RecognitionTransportPolicy:
    """One explainable raw-frame format decision with an explicit fallback."""

    pixel_format: str
    reason: str


def capture_fps_limit(config: CameraConfig) -> int:
    """Return the capture ceiling without duplicating camera frames.

    Automatic RTSP deployments should consume the camera's native frame rate.
    FFmpeg's select filter therefore uses a deliberately high ceiling: a
    20/25/30 FPS source passes through unchanged, while an unusually fast
    source remains bounded at 60 FPS. Manual mode continues to honor the FPS
    selected by the engineer exactly.
    """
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
    """Use GRAY8 only on the proven Linux RTSP bit-match path.

    ``bgr24`` is always available as the rollback path. An explicit ``gray8``
    request is still rejected for unsupported sources/modes instead of silently
    changing their public frame contract.
    """
    host_platform = sys.platform if platform is None else platform
    values = os.environ if environment is None else environment
    requested = values.get(RECOGNITION_TRANSPORT_ENV, "auto").strip().lower()
    if requested not in {"auto", "bgr24", "gray8"}:
        return RecognitionTransportPolicy("bgr24", "invalid_override")
    if requested == "bgr24":
        return RecognitionTransportPolicy("bgr24", "explicit_fallback")
    compatible = (
        host_platform.startswith("linux")
        and config.detector_mode == "bit_match"
        and isinstance(config.source, str)
        and config.source.lower().startswith("rtsp://")
    )
    if not compatible:
        return RecognitionTransportPolicy("bgr24", "unsupported_pipeline")
    return RecognitionTransportPolicy(
        "gray8",
        "explicit_native_gray" if requested == "gray8" else "linux_bit_match_auto",
    )
