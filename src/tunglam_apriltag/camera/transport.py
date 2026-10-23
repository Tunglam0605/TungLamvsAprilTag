"""Select the raw recognition transport independently from camera semantics."""

from __future__ import annotations

import dataclasses
import os
import sys
from collections.abc import Mapping

from tunglam_apriltag.camera.models import CameraConfig

RECOGNITION_TRANSPORT_ENV = "APRILTAG_RECOGNITION_TRANSPORT"
# Preserve the camera's native/high-resolution spatial detail in automatic mode,
# but bound temporal load so several RTSP cameras cannot build processing lag.
# Ten FPS is ample for warehouse occupancy while retaining every source pixel.
AUTO_RTSP_FPS_LIMIT = 10


@dataclasses.dataclass(frozen=True)
class RecognitionTransportPolicy:
    """One explainable raw-frame format decision with an explicit fallback."""

    pixel_format: str
    reason: str


def capture_fps_limit(config: CameraConfig) -> int:
    """Bound recognition FPS while preserving configured live-monitor smoothness."""
    if config.is_live_monitor:
        return config.fps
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
    """Keep BGR24 as the production auto path; retain GRAY8 as an explicit experiment.

    Automatic recognition keeps the existing single native/high-resolution BGR24
    capture so WebUI preview and recognition share one RTSP session and no spatial
    detail is discarded. Explicit ``gray8`` remains available only on the proven
    Linux RTSP bit-match path for controlled benchmarking. This pass therefore
    reduces temporal load without changing image-quality or preview contracts.
    """
    if config.is_live_monitor:
        return RecognitionTransportPolicy("bgr24", "live_monitor_shared_preview")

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

