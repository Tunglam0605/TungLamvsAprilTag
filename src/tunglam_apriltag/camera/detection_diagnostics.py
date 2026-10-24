"""Pure status/debug projections for camera detection and geometry evidence."""

from __future__ import annotations

import dataclasses
from typing import Any

import numpy as np

from tunglam_apriltag.detection.geometry_guard import GeometryAssessment
from tunglam_apriltag.detection.partial_tag_matcher import SlotVisibilityEvidence
from tunglam_apriltag.models import TagDetection


def detection_summary(detection: TagDetection) -> dict[str, Any]:
    return {
        "id": detection.tag_id,
        "margin": round(float(detection.decision_margin), 1),
    }


def bit_match_summary(evidence: SlotVisibilityEvidence) -> dict[str, Any]:
    """Return compact matcher telemetry for status and overview consumers."""
    result = evidence.result
    return {
        "id": evidence.tag_id,
        "slot_id": evidence.slot_id,
        "visible": result.visible,
        "commissioning_status": evidence.commissioning_status,
        "occupancy_eligible": evidence.occupancy_eligible,
        "confidence_percent": round(result.tag_visibility_percent, 1),
        "readable_percent": round(result.coverage_ratio * 100.0, 1),
        "tag_visibility_percent": round(result.tag_visibility_percent, 1),
        "total_bits": result.total_bits,
        "readable_bits": result.readable_bits,
        "matched_bits": result.matched_bits,
        "required_matched_bits": result.required_matched_bits,
        "unknown_bits": result.unknown_bits,
        "matcher_latency_ms": round(result.matcher_latency_ms, 3),
        "alignment_offset_x_px": round(result.alignment_offset_x_px, 1),
        "alignment_offset_y_px": round(result.alignment_offset_y_px, 1),
        "alignment_searched": result.alignment_searched,
        "visibility_source": result.visibility_source,
        "adaptive_shadow_match": result.adaptive_shadow_match,
        "adaptive_reference_ready": result.adaptive_reference_ready,
        "adaptive_reference_samples": result.adaptive_reference_samples,
        "empty_reference_similarity": (
            round(result.empty_reference_similarity * 100.0, 1)
            if result.empty_reference_similarity is not None
            else None
        ),
        "geometry": geometry_summary(evidence.geometry),
    }


def bit_match_debug_summary(
    evidence: SlotVisibilityEvidence,
    frame_shape: tuple[int, ...],
) -> dict[str, Any]:
    """Expose persisted, truthful reference geometry with matcher diagnostics."""
    result = evidence.result
    height, width = frame_shape[:2]
    corners_px = [
        [round(x * width, 1), round(y * height, 1)]
        for x, y in evidence.reference_corners
    ]
    return {
        "id": evidence.tag_id,
        "slot_id": evidence.slot_id,
        "visible": result.visible,
        "commissioning_status": evidence.commissioning_status,
        "occupancy_eligible": evidence.occupancy_eligible,
        "confidence_percent": round(result.tag_visibility_percent, 1),
        "readable_percent": round(result.coverage_ratio * 100.0, 1),
        "tag_visibility_percent": round(result.tag_visibility_percent, 1),
        "total_bits": result.total_bits,
        "coverage_ratio": round(result.coverage_ratio, 4),
        "match_ratio": round(result.match_ratio, 4),
        "contrast_quality": round(result.contrast_quality, 4),
        "sharpness_quality": round(result.sharpness_quality, 4),
        "readable_bits": result.readable_bits,
        "matched_bits": result.matched_bits,
        "required_matched_bits": result.required_matched_bits,
        "mismatched_bits": result.mismatched_bits,
        "unknown_bits": result.unknown_bits,
        "matcher_latency_ms": round(result.matcher_latency_ms, 3),
        "alignment_offset_x_px": round(result.alignment_offset_x_px, 1),
        "alignment_offset_y_px": round(result.alignment_offset_y_px, 1),
        "alignment_searched": result.alignment_searched,
        "visibility_source": result.visibility_source,
        "adaptive_shadow_match": result.adaptive_shadow_match,
        "adaptive_reference_ready": result.adaptive_reference_ready,
        "adaptive_reference_samples": result.adaptive_reference_samples,
        "empty_reference_similarity": (
            round(result.empty_reference_similarity * 100.0, 1)
            if result.empty_reference_similarity is not None
            else None
        ),
        "geometry": geometry_summary(evidence.geometry),
        "corners_px": corners_px,
        "frame_width": width,
        "frame_height": height,
    }


def geometry_summary(assessment: GeometryAssessment | None) -> dict[str, Any] | None:
    """Return diagnostics that remain explicitly separate from occupancy."""
    if assessment is None:
        return None
    return {
        "status": assessment.status,
        "observed_status": assessment.observed_status,
        "last_verified_status": assessment.last_verified_status,
        "reason": assessment.reason,
        "verified": assessment.verified,
        "center_shift_percent": (
            round(assessment.center_shift_ratio * 100.0, 1)
            if assessment.center_shift_ratio is not None
            else None
        ),
        "rotation_delta_deg": (
            round(assessment.rotation_delta_deg, 1)
            if assessment.rotation_delta_deg is not None
            else None
        ),
        "scale_percent": (
            round(assessment.scale_ratio * 100.0, 1)
            if assessment.scale_ratio is not None
            else None
        ),
        "corner_residual_percent": (
            round(assessment.corner_residual_ratio * 100.0, 1)
            if assessment.corner_residual_ratio is not None
            else None
        ),
        "roi_coverage_percent": (
            round(assessment.roi_coverage_ratio * 100.0, 1)
            if assessment.roi_coverage_ratio is not None
            else None
        ),
        "decision_margin": assessment.decision_margin,
        "hamming": assessment.hamming,
        "consecutive_samples": assessment.consecutive_samples,
        "blocks_missing_evidence": assessment.blocks_missing_evidence,
        "current_corners": [list(point) for point in assessment.current_corners],
    }


def camera_geometry_status(detections: tuple[dict[str, Any], ...]) -> dict[str, Any]:
    """Aggregate slot geometry without turning diagnostics into occupancy."""
    priority = {"OK": 0, "UNVERIFIED": 1, "UNVERIFIABLE": 2, "SUSPECT": 3, "CHANGED": 4}
    worst = "NOT_APPLICABLE"
    worst_priority = -1
    alert_slots: list[str] = []
    alerts: list[dict[str, Any]] = []
    for detection in detections:
        geometry = detection.get("geometry")
        if not isinstance(geometry, dict):
            continue
        status = str(geometry.get("status") or "UNVERIFIED")
        status_priority = priority.get(status, 1)
        if status_priority > worst_priority:
            worst = status
            worst_priority = status_priority
        if status in {"SUSPECT", "CHANGED"}:
            slot_id = str(detection.get("slot_id") or "")
            if slot_id and slot_id not in alert_slots:
                alert_slots.append(slot_id)
            alerts.append(
                {
                    "slot_id": slot_id,
                    "tag_id": detection.get("id"),
                    "status": status,
                    "reason": geometry.get("reason"),
                    "center_shift_percent": geometry.get("center_shift_percent"),
                    "rotation_delta_deg": geometry.get("rotation_delta_deg"),
                    "scale_percent": geometry.get("scale_percent"),
                    "roi_coverage_percent": geometry.get("roi_coverage_percent"),
                }
            )
    return {"status": worst, "slots": alert_slots, "alerts": alerts}


def debug_detection_summary(
    detection: TagDetection,
    *,
    frame_width: int,
    frame_height: int,
    x_offset: int = 0,
    y_offset: int = 0,
) -> dict[str, Any]:
    """Return detector geometry in the same ROI-local space as the preview."""
    offset = np.array([x_offset, y_offset], dtype=np.float64)
    corners = detection.corners_px - offset
    center = detection.center_px - offset
    edge_vectors = np.roll(corners, -1, axis=0) - corners
    edge_lengths = np.linalg.norm(edge_vectors, axis=1)
    x_coordinates = corners[:, 0]
    y_coordinates = corners[:, 1]
    polygon_area = 0.5 * abs(
        np.dot(x_coordinates, np.roll(y_coordinates, -1))
        - np.dot(y_coordinates, np.roll(x_coordinates, -1))
    )
    bounding_width = float(np.max(x_coordinates) - np.min(x_coordinates))
    bounding_height = float(np.max(y_coordinates) - np.min(y_coordinates))
    frame_area = max(1, frame_width * frame_height)
    return {
        "id": detection.tag_id,
        "family": detection.family,
        "margin": round(float(detection.decision_margin), 1),
        "hamming": int(detection.hamming),
        "edge_px": round(float(np.mean(edge_lengths)), 1),
        "width_px": round(bounding_width, 1),
        "height_px": round(bounding_height, 1),
        "area_px2": round(float(polygon_area), 1),
        "coverage_pct": round(float(polygon_area) * 100 / frame_area, 3),
        "center_x_px": round(float(center[0]), 1),
        "center_y_px": round(float(center[1]), 1),
        "corners_px": [
            [round(float(x), 1), round(float(y), 1)] for x, y in corners.tolist()
        ],
    }


def translate_detection(
    detection: TagDetection,
    x_offset: int,
    y_offset: int,
) -> TagDetection:
    """Move ROI-local detector coordinates back into the full camera frame."""
    offset = np.array([x_offset, y_offset], dtype=np.float64)
    return dataclasses.replace(
        detection,
        corners_px=detection.corners_px + offset,
        center_px=detection.center_px + offset,
    )


def minimum_tag_edge_px(detections: list[TagDetection]) -> float | None:
    """Return the shortest visible outer tag edge in ROI/source pixels."""
    shortest: float | None = None
    for detection in detections:
        corners = np.asarray(detection.corners_px, dtype=np.float64)
        if corners.shape != (4, 2):
            continue
        edges = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
        candidate = float(np.min(edges))
        if not np.isfinite(candidate) or candidate <= 0.0:
            continue
        shortest = candidate if shortest is None else min(shortest, candidate)
    return shortest

