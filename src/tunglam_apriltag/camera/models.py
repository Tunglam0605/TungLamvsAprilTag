"""Camera configuration and immutable runtime snapshots."""

from __future__ import annotations

import dataclasses
from typing import Any

from tunglam_apriltag.detection.families import DEFAULT_TAG_FAMILY

AUTO_ROI_FUSION_MAX_EXPANSION = 1.35
CAMERA_ROLE_WAREHOUSE_VISION = "warehouse_vision"
CAMERA_ROLE_LIVE_MONITOR = "live_monitor"
CAMERA_ROLES = (CAMERA_ROLE_WAREHOUSE_VISION, CAMERA_ROLE_LIVE_MONITOR)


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


def _roi_union(first: ROIRegion, second: ROIRegion) -> ROIRegion:
    """Return the smallest normalized rectangle containing both ROIs."""
    x0 = min(first.x, second.x)
    y0 = min(first.y, second.y)
    x1 = max(first.x + first.width, second.x + second.width)
    y1 = max(first.y + first.height, second.y + second.height)
    return ROIRegion(x0, y0, x1 - x0, y1 - y0)


def _fuse_detector_rois(
    rois: tuple[ROIRegion, ...],
    *,
    maximum_expansion: float = AUTO_ROI_FUSION_MAX_EXPANSION,
) -> tuple[ROIRegion, ...]:
    """Fuse nearby ROIs while bounding extra detector work.

    The operation never rescales a frame or an ROI, so every AprilTag keeps the
    same source pixels. Two regions are merged only when their bounding rectangle
    is at most ``maximum_expansion`` times the sum of their current areas. This
    removes repeated native detector invocations for dense slot layouts without
    turning sparse layouts into an expensive full-frame scan.
    """
    if len(rois) <= 1:
        return rois

    pending = list(rois)
    while len(pending) > 1:
        best: tuple[float, float, int, int, ROIRegion] | None = None
        for first_index in range(len(pending) - 1):
            for second_index in range(first_index + 1, len(pending)):
                first = pending[first_index]
                second = pending[second_index]
                merged = _roi_union(first, second)
                current_area = first.area() + second.area()
                expansion = merged.area() / current_area
                if expansion > maximum_expansion:
                    continue
                candidate = (
                    expansion,
                    merged.area(),
                    first_index,
                    second_index,
                    merged,
                )
                if best is None or candidate[:4] < best[:4]:
                    best = candidate
        if best is None:
            break

        _, _, first_index, second_index, merged = best
        pending[first_index] = merged
        del pending[second_index]

    return tuple(
        sorted(
            pending,
            key=lambda roi: (roi.y, roi.x, roi.height, roi.width),
        )
    )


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
    role: str = CAMERA_ROLE_WAREHOUSE_VISION
    ptz_enabled: bool = False
    onvif_port: int = 80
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
    bit_match_adaptive_mode: str = "assist"
    draw_detections: bool = False
    debug_enabled: bool = False

    @property
    def is_warehouse_vision(self) -> bool:
        """Return whether this camera is allowed to contribute warehouse evidence."""
        return self.role == CAMERA_ROLE_WAREHOUSE_VISION

    @property
    def is_live_monitor(self) -> bool:
        """Return whether this camera is video-only and must never run recognition."""
        return self.role == CAMERA_ROLE_LIVE_MONITOR

    def accepts(self, tag_id: int) -> bool:
        """Only warehouse-vision cameras may forward detections to slot routing."""
        del tag_id
        return self.is_warehouse_vision

    def detects(self, tag_id: int) -> bool:
        """Only warehouse-vision cameras expose detections for commissioning."""
        del tag_id
        return self.is_warehouse_vision

    @property
    def detector_max_width(self) -> int:
        """Public configuration name; supports older persisted field names."""
        return self.detector_initial_width

    def configured_detector_rois(self) -> tuple[ROIRegion, ...]:
        """Return ROIs exactly as configured, without performance fusion."""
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

    def detector_rois(self) -> tuple[ROIRegion, ...]:
        """Return effective native-resolution detector regions.

        In automatic AprilTag mode, nearby configured ROIs are fused to reduce
        repeated detector calls. Fusion changes only the crop boundaries: source
        resolution and tag pixels are preserved. Manual mode and bit-match keep
        the exact configured regions for deterministic engineering behaviour.
        """
        configured = self.configured_detector_rois()
        if (
            self.performance_mode == "auto"
            and self.detector_mode == "apriltag"
            and len(configured) > 1
        ):
            return _fuse_detector_rois(configured)
        return configured

    def detector_roi_area(self) -> float:
        """Return aggregate normalized area actually processed by the detector."""
        return sum(roi.area() for roi in self.detector_rois())

    def detector_max_roi_width_ratio(self) -> float:
        """Widest effective ROI, used to cap detector downsampling."""
        return max(roi.width for roi in self.detector_rois())

    def detector_max_roi_height_ratio(self) -> float:
        """Tallest effective ROI, used for runtime geometry reporting."""
        return max(roi.height for roi in self.detector_rois())

    def roi_bounds(self, frame_shape: tuple[int, ...]) -> tuple[int, int, int, int]:
        """Return safe pixel bounds for this camera's first effective ROI."""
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

