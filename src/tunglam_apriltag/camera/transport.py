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
    """Prefer one shared BGR24 capture; keep GRAY8 as an explicit experiment.

    A shared BGR24 source feeds recognition and WebUI preview without opening a
    second RTSP session when an operator starts viewing.  Explicit ``gray8`` is
    retained for headless/benchmark deployments and is rejected for unsupported
    sources or detector modes instead of silently changing their frame contract.
    """
    host_platform = sys.platform if platform is None else platform
    values = os.environ if environment is None else environment
    requested = values.get(RECOGNITION_TRANSPORT_ENV, "auto").strip().lower()
    if requested not in {"auto", "bgr24", "gray8"}:
        return RecognitionTransportPolicy("bgr24", "invalid_override")
    if requested == "bgr24":
        return RecognitionTransportPolicy("bgr24", "explicit_fallback")
    if requested == "auto":
        return RecognitionTransportPolicy("bgr24", "shared_preview_auto")
    compatible = (
        host_platform.startswith("linux")
        and config.detector_mode == "bit_match"
        and isinstance(config.source, str)
        and config.source.lower().startswith("rtsp://")
    )
    if not compatible:
        return RecognitionTransportPolicy("bgr24", "unsupported_pipeline")
    return RecognitionTransportPolicy("gray8", "explicit_native_gray")
