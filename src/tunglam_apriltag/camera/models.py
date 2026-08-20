"""Camera configuration and immutable runtime snapshots."""

from __future__ import annotations

import dataclasses
from typing import Any

from tunglam_apriltag.detection.families import DEFAULT_TAG_FAMILY


@dataclasses.dataclass(frozen=True)
class ROIRegion:
    """One normalised detector ROI (0..1 in each axis) inside the source frame."""

    x: float = 0.0
    y: float = 0.0
    width: float = 1.0
    height: float = 1.0

    def __post_init__(self) -> None:
        for name in ("x", "y", "width", "height"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or value < 0.0 or value > 1.0:
                raise ValueError(f"ROI {name} must be in [0, 1]")
        if self.width <= 0.0 or self.height <= 0.0:
            raise ValueError("ROI width and height must be positive")

    def bounds(self, frame_shape: tuple[int, ...]) -> tuple[int, int, int, int]:
        """Return safe pixel bounds for this ROI against a frame shape."""
        height, width = frame_shape[:2]
        x0 = min(width - 1, max(0, round(self.x * width)))
        y0 = min(height - 1, max(0, round(self.y * height)))
        x1 = min(width, max(x0 + 1, round((self.x + self.width) * width)))
        y1 = min(height, max(y0 + 1, round((self.y + self.height) * height)))
        return x0, y0, x1, y1

    def area(self) -> float:
        """Return the normalized fraction of the source frame covered by the ROI."""
        return self.width * self.height


FULL_FRAME_ROI = ROIRegion(0.0, 0.0, 1.0, 1.0)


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
    rois: tuple[ROIRegion, ...] = ()
    performance_mode: str = "auto"
    detector_initial_width: int = 1280
    minimum_working_tag_edge_px: float = 14.0
    detector_mode: str = "apriltag"
    bit_match_visible_threshold: float = 0.5
    bit_match_minimum_matched_bits: int = 18
    draw_detections: bool = False
    debug_enabled: bool = False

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

    def detector_rois(self) -> tuple[ROIRegion, ...]:
        """Return the effective detector ROIs; empty means full frame.

        The legacy single-ROI fields (``roi_x/y/width/height``) remain
        supported: when ``rois`` is empty and the legacy ROI is not the full
        frame, it is used as the single detector region.
        """
        if self.rois:
            return self.rois
        if not (
            self.roi_x == 0.0
            and self.roi_y == 0.0
            and self.roi_width == 1.0
            and self.roi_height == 1.0
        ):
            return (ROIRegion(self.roi_x, self.roi_y, self.roi_width, self.roi_height),)
        return (FULL_FRAME_ROI,)

    def detector_roi_area(self) -> float:
        """Aggregate normalised work area covered by detector ROIs.

        Overlapping regions deliberately count more than once because the
        detector processes each region independently.
        """
        return sum(roi.area() for roi in self.detector_rois())

    def detector_max_roi_width_ratio(self) -> float:
        """Widest effective ROI, used to cap detector downsampling."""
        return max(roi.width for roi in self.detector_rois())

    def detector_max_roi_height_ratio(self) -> float:
        """Tallest effective ROI, used for runtime geometry reporting."""
        return max(roi.height for roi in self.detector_rois())

    def roi_bounds(self, frame_shape: tuple[int, ...]) -> tuple[int, int, int, int]:
        """Return safe pixel bounds for this camera's normalised ROI."""
        return self.detector_rois()[0].bounds(frame_shape)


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
