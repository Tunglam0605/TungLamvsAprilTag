"""Periodic full-frame AprilTag reference relocation scanner."""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Iterable
from typing import Any, Protocol

import cv2
import numpy as np

from tunglam_apriltag.camera.models import CameraConfig, ROIRegion
from tunglam_apriltag.compat.fast_jpeg import encode_jpeg
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.detection.geometry_guard import GeometryGuard
from tunglam_apriltag.detection.tag_reference import get_expected_pattern
from tunglam_apriltag.models import FramePacket, TagDetection
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig


@dataclasses.dataclass(frozen=True)
class ReferenceRelocation:
    """One safely confirmed full-frame update for an assigned camera view."""

    camera_id: str
    slot_id: str
    tag_id: int
    roi: ROIRegion
    reference_corners: tuple[tuple[float, float], ...]
    previous_reference_corners: tuple[tuple[float, float], ...]
    reference_family: str
    reference_expected_bits: str
    detected_at: float
    evidence_jpeg: bytes | None = None


@dataclasses.dataclass(frozen=True)
class ReferenceRescanOutcome:
    """Relocation proposals plus the redacted result used by manager telemetry."""

    updates: tuple[ReferenceRelocation, ...]
    result: str


class ReferenceFrameProvider(Protocol):
    """Small worker boundary needed by the maintenance scanner."""

    def source_frame(
        self,
        *,
        after_sequence: int | None = None,
        timeout_s: float = 1.0,
    ) -> tuple[np.ndarray, float, int] | None: ...


def scan_reference_relocations(
    camera: CameraConfig,
    frame_provider: ReferenceFrameProvider,
    assigned: Iterable[tuple[SlotConfig, SlotCameraView]],
    *,
    confirmation_samples: int,
    detector_factory: Callable[..., Any] = AprilTagDetector,
    jpeg_encoder: Callable[..., bytes | None] = encode_jpeg,
) -> ReferenceRescanOutcome:
    """Propose relocations from clean, unique and geometrically stable samples."""
    assigned_views = tuple(assigned)
    sample_count = max(2, int(confirmation_samples))
    expected_ids = {slot.tag_id for slot, _view in assigned_views}
    samples: dict[int, list[np.ndarray]] = {tag_id: [] for tag_id in expected_ids}
    ambiguous_ids: set[int] = set()
    frame_shape: tuple[int, ...] | None = None
    evidence_frame: np.ndarray | None = None
    last_sequence: int | None = None
    detector = detector_factory(
        family=camera.family,
        threads=1,
        quad_decimate=1.0,
        refine_edges=True,
        minimum_decision_margin=10.0,
    )
    try:
        for _sample_index in range(sample_count):
            frame_data = frame_provider.source_frame(
                after_sequence=last_sequence,
                timeout_s=max(1.0, 2.0 / max(1, camera.fps)),
            )
            if frame_data is None:
                break
            frame, captured_at_s, last_sequence = frame_data
            frame_shape = frame.shape
            evidence_frame = frame
            detections = detector.detect(FramePacket(frame, captured_at_s, last_sequence))
            height, width = frame.shape[:2]
            scale = np.asarray([width, height], dtype=np.float64)
            by_id: dict[int, list[TagDetection]] = {}
            for detection in detections:
                if (
                    detection.tag_id in expected_ids
                    and detection.hamming == 0
                    and detection.decision_margin >= camera.minimum_decision_margin
                ):
                    by_id.setdefault(detection.tag_id, []).append(detection)
            for tag_id in expected_ids:
                candidates = by_id.get(tag_id, ())
                if len(candidates) > 1:
                    ambiguous_ids.add(tag_id)
                elif len(candidates) == 1:
                    samples[tag_id].append(
                        np.asarray(candidates[0].corners_px, dtype=np.float64) / scale
                    )
    finally:
        close = getattr(detector, "close", None)
        if callable(close):
            close()

    updates: list[ReferenceRelocation] = []
    if frame_shape is not None:
        for slot, view in assigned_views:
            if slot.tag_id in ambiguous_ids:
                continue
            corners = confirmed_reference_corners(
                samples.get(slot.tag_id, ()),
                required_samples=sample_count,
                frame_shape=frame_shape,
            )
            if corners is None:
                continue
            pattern = get_expected_pattern(camera.family, slot.tag_id)
            roi = roi_for_reference_corners(corners, pattern)
            if not reference_relocation_needed(view, corners, roi, frame_shape):
                continue
            updates.append(
                ReferenceRelocation(
                    camera_id=camera.camera_id,
                    slot_id=slot.slot_id,
                    tag_id=slot.tag_id,
                    roi=roi,
                    reference_corners=corners,
                    previous_reference_corners=view.reference_corners,
                    reference_family=camera.family,
                    reference_expected_bits=pattern.expected_bits,
                    detected_at=time.time(),
                    evidence_jpeg=(
                        reference_relocation_evidence_jpeg(
                            evidence_frame,
                            view.reference_corners,
                            corners,
                            tag_id=slot.tag_id,
                            slot_id=slot.slot_id,
                            jpeg_encoder=jpeg_encoder,
                        )
                        if evidence_frame is not None
                        else None
                    ),
                )
            )
    result = "updated" if updates else "unchanged"
    if ambiguous_ids and not updates:
        result = "ambiguous"
    return ReferenceRescanOutcome(tuple(updates), result)


def confirmed_reference_corners(
    samples: Any,
    *,
    required_samples: int,
    frame_shape: tuple[int, ...],
) -> tuple[tuple[float, float], ...] | None:
    """Average only a complete, tightly clustered set of clean detections."""
    values = tuple(np.asarray(item, dtype=np.float64) for item in samples)
    if len(values) != required_samples or any(item.shape != (4, 2) for item in values):
        return None
    height, width = frame_shape[:2]
    if width <= 0 or height <= 0:
        return None
    scale = np.asarray([width, height], dtype=np.float64)
    stack = np.stack(values) * scale
    mean = np.mean(stack, axis=0)
    edge = max(1.0, mean_quad_edge(mean))
    center_deviation = max(
        float(np.linalg.norm(np.mean(item, axis=0) - np.mean(mean, axis=0))) / edge
        for item in stack
    )
    corner_deviation = max(
        float(np.max(np.linalg.norm(item - mean, axis=1))) / edge for item in stack
    )
    edge_deviation = max(abs(mean_quad_edge(item) / edge - 1.0) for item in stack)
    if center_deviation > 0.08 or corner_deviation > 0.12 or edge_deviation > 0.10:
        return None
    normalized = np.clip(mean / scale, 0.0, 1.0)
    return tuple(tuple(float(value) for value in point) for point in normalized)


def mean_quad_edge(corners: np.ndarray) -> float:
    """Return the mean edge length for detector corner ordering."""
    return float(
        np.mean(
            [
                np.linalg.norm(corners[(index + 1) % 4] - corners[index])
                for index in range(4)
            ]
        )
    )


def roi_for_reference_corners(
    corners: tuple[tuple[float, float], ...],
    pattern: Any,
) -> ROIRegion:
    """Create the same family-aware padded ROI used by interactive scanning."""
    points = np.asarray(corners, dtype=np.float64)
    left, top = np.min(points, axis=0)
    right, bottom = np.max(points, axis=0)
    width_at_border = max(1, int(pattern.width_at_border))
    total_width = max(width_at_border, int(pattern.total_width))
    pad_factor = (total_width / width_at_border - 1.0) / 2.0 + 0.15
    pad_x = max(0.01, float(right - left) * pad_factor)
    pad_y = max(0.01, float(bottom - top) * pad_factor)
    x = max(0.0, float(left) - pad_x)
    y = max(0.0, float(top) - pad_y)
    return ROIRegion(
        x=x,
        y=y,
        width=min(1.0 - x, float(right - left) + 2.0 * pad_x),
        height=min(1.0 - y, float(bottom - top) + 2.0 * pad_y),
    )


def reference_relocation_needed(
    view: SlotCameraView,
    corners: tuple[tuple[float, float], ...],
    roi: ROIRegion,
    frame_shape: tuple[int, ...],
) -> bool:
    """Avoid configuration churn for drift already covered by runtime alignment."""
    if not view.has_bit_match_reference or view.commissioning_status != "ACTIVE":
        return True
    guard = GeometryGuard(
        view.reference_corners,
        (view.roi_x, view.roi_y, view.roi_width, view.roi_height),
        confirmation_samples=1,
        clear_samples=1,
    )
    height, width = frame_shape[:2]
    current_px = np.asarray(corners, dtype=np.float64) * np.asarray(
        [width, height], dtype=np.float64
    )
    assessment = guard.observe(
        current_px,
        frame_shape,
        decision_margin=100.0,
        hamming=0,
    )
    if assessment.observed_status in {"SUSPECT", "CHANGED"}:
        return True
    return max(
        abs(view.roi_x - roi.x),
        abs(view.roi_y - roi.y),
        abs(view.roi_width - roi.width),
        abs(view.roi_height - roi.height),
    ) >= 0.01


def reference_relocation_evidence_jpeg(
    frame: np.ndarray,
    previous_corners: tuple[tuple[float, float], ...],
    new_corners: tuple[tuple[float, float], ...],
    *,
    tag_id: int,
    slot_id: str,
    jpeg_encoder: Callable[..., bytes | None] = encode_jpeg,
) -> bytes | None:
    """Render a compact pre-update frame with old/red and new/green geometry."""
    if frame.ndim not in (2, 3) or frame.shape[0] <= 0 or frame.shape[1] <= 0:
        return None
    image = frame.copy()
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    height, width = image.shape[:2]
    maximum_width = 1280
    if width > maximum_width:
        scale = maximum_width / width
        image = cv2.resize(
            image,
            (maximum_width, max(1, int(round(height * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    output_height, output_width = image.shape[:2]

    def draw(corners: tuple[tuple[float, float], ...], color: tuple[int, int, int]) -> None:
        if len(corners) != 4:
            return
        points = np.asarray(
            [
                [
                    int(round(float(x) * output_width)),
                    int(round(float(y) * output_height)),
                ]
                for x, y in corners
            ],
            dtype=np.int32,
        )
        cv2.polylines(image, [points], True, color, 3, cv2.LINE_AA)

    draw(previous_corners, (40, 70, 230))
    draw(new_corners, (65, 210, 110))
    label = f"{slot_id} | ID {tag_id} | OLD: red | NEW: green"
    cv2.rectangle(image, (8, 8), (min(output_width - 8, 430), 42), (12, 18, 28), -1)
    cv2.putText(
        image,
        label,
        (18, 31),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (245, 245, 245),
        1,
        cv2.LINE_AA,
    )
    return jpeg_encoder(image, quality=80)

