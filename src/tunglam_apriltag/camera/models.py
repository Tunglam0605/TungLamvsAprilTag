"""Camera configuration and immutable runtime snapshots."""

from __future__ import annotations

import dataclasses
from typing import Any

from tunglam_apriltag.detection.families import DEFAULT_TAG_FAMILY


@dataclasses.dataclass(frozen=True)
class CameraConfig:
    """One independently monitored camera; slot membership is defined by the registry."""

    camera_id: str
    label: str
    zone: str
    source: str
    resolution_mode: str = "auto"
    width: int = 3840
    height: int = 2160
    fps: int = 15
    enabled: bool = True
    tag_ids: tuple[int, ...] = ()
    discovery_mode: bool = False
    family: str = DEFAULT_TAG_FAMILY
    threads: int = 1
    quad_decimate: float = 1.0
    refine_edges: bool = False
    minimum_decision_margin: float = 35.0
    roi_x: float = 0.0
    roi_y: float = 0.0
    roi_width: float = 1.0
    roi_height: float = 1.0
    performance_mode: str = "auto"
    detector_initial_width: int = 1280
    minimum_working_tag_edge_px: float = 14.0

    def accepts(self, tag_id: int) -> bool:
        """All camera workers forward every detected AprilTag to slot routing."""
        del tag_id
        return True

    def detects(self, tag_id: int) -> bool:
        """All detected tags are available for monitoring and commissioning."""
        del tag_id
        return True

    @property
    def detector_max_width(self) -> int:
        """Public configuration name; supports older persisted field names."""
        return self.detector_initial_width

    def roi_bounds(self, frame_shape: tuple[int, ...]) -> tuple[int, int, int, int]:
        """Return safe pixel bounds for this camera's normalised ROI."""
        height, width = frame_shape[:2]
        x0 = min(width - 1, max(0, round(self.roi_x * width)))
        y0 = min(height - 1, max(0, round(self.roi_y * height)))
        x1 = min(width, max(x0 + 1, round((self.roi_x + self.roi_width) * width)))
        y1 = min(height, max(y0 + 1, round((self.roi_y + self.roi_height) * height)))
        return x0, y0, x1, y1


@dataclasses.dataclass(frozen=True)
class CameraSnapshot:
    """A thread-safe view of the most recent processed camera frame."""

    jpeg: bytes | None
    detected: tuple[dict[str, Any], ...]
    last_frame_at: float | None
    fps: float
    state: str
    error: str | None
    last_content_change_at: float | None = None
    last_processed_frame_at: float | None = None
    consecutive_processing_failures: int = 0
    debug_detections: tuple[dict[str, Any], ...] = ()
    frame_width: int = 0
    frame_height: int = 0
    source_width: int = 0
    source_height: int = 0
    jpeg_sequence: int | None = None
    jpeg_published_at: float | None = None


@dataclasses.dataclass(frozen=True)
class CameraWorkerHealth:
    """Public, immutable lifecycle evidence for one camera worker."""

    capture_thread_alive: bool
    processing_thread_alive: bool
    restart_requested: bool
    reconnect_count: int
    last_processing_error: str | None
    started_at: float | None = None
