"""Low-rate AprilTag geometry diagnostics isolated from occupancy decisions."""

from __future__ import annotations

import dataclasses
import math

import cv2
import numpy as np


@dataclasses.dataclass(frozen=True)
class GeometryThresholds:
    """Conservative normalized limits for commissioned-view geometry."""

    warning_center_shift_ratio: float = 0.10
    critical_center_shift_ratio: float = 0.25
    warning_rotation_deg: float = 5.0
    critical_rotation_deg: float = 10.0
    warning_scale_change_ratio: float = 0.10
    critical_scale_change_ratio: float = 0.20
    warning_corner_residual_ratio: float = 0.08
    critical_corner_residual_ratio: float = 0.15
    warning_roi_coverage_ratio: float = 0.98
    critical_roi_coverage_ratio: float = 0.85


@dataclasses.dataclass(frozen=True)
class GeometryAssessment:
    """One hysteresis-filtered diagnostic result for a slot/camera view."""

    status: str = "UNVERIFIED"
    observed_status: str = "UNVERIFIED"
    reason: str = "awaiting_measurements"
    verified: bool = False
    center_shift_ratio: float | None = None
    rotation_delta_deg: float | None = None
    scale_ratio: float | None = None
    corner_residual_ratio: float | None = None
    roi_coverage_ratio: float | None = None
    decision_margin: float | None = None
    hamming: int | None = None
    consecutive_samples: int = 0
    current_corners: tuple[tuple[float, float], ...] = ()
    last_verified_status: str = "UNVERIFIED"

    @property
    def blocks_missing_evidence(self) -> bool:
        """Protect occupancy when a real corner measurement confirmed displacement."""
        return (
            self.status == "CHANGED"
            or self.last_verified_status == "CHANGED"
        )


class GeometryGuard:
    """Compare independently detected corners with immutable commissioning data.

    This class deliberately has no occupancy-state API. Missing or displaced
    geometry can therefore never be converted into missing-tag evidence.
    """

    def __init__(
        self,
        reference_corners: tuple[tuple[float, float], ...],
        normalized_roi: tuple[float, float, float, float],
        *,
        thresholds: GeometryThresholds | None = None,
        confirmation_samples: int = 3,
        clear_samples: int = 5,
    ) -> None:
        if len(reference_corners) != 4:
            raise ValueError("reference_corners must contain four points")
        self.reference_corners = np.asarray(reference_corners, dtype=np.float64)
        self.normalized_roi = normalized_roi
        self.thresholds = thresholds or GeometryThresholds()
        self.confirmation_samples = max(1, confirmation_samples)
        self.clear_samples = max(1, clear_samples)
        self._stable_status = "UNVERIFIED"
        self._candidate_status: str | None = None
        self._candidate_samples = 0
        self._last_verified_status = "UNVERIFIED"
        self._last = GeometryAssessment()

    def snapshot(self) -> GeometryAssessment:
        """Return the latest assessment without advancing hysteresis."""
        return self._last

    def observe_missing(self) -> GeometryAssessment:
        """Record an unverifiable cycle without implying a geometry change."""
        assessment = GeometryAssessment(
            observed_status="UNVERIFIABLE",
            reason="tag_not_verified",
            verified=False,
        )
        return self._apply_hysteresis(assessment)

    def observe(
        self,
        current_corners_px: np.ndarray,
        frame_shape: tuple[int, ...],
        *,
        decision_margin: float,
        hamming: int,
    ) -> GeometryAssessment:
        """Measure one high-quality full-detector observation."""
        height, width = frame_shape[:2]
        current = np.asarray(current_corners_px, dtype=np.float64)
        if current.shape != (4, 2) or width <= 0 or height <= 0:
            return self.observe_missing()
        frame_scale = np.asarray([width, height], dtype=np.float64)
        baseline = self.reference_corners * frame_scale
        baseline_edge = max(1.0, _mean_edge_length(baseline))
        center_shift = float(
            np.linalg.norm(np.mean(current, axis=0) - np.mean(baseline, axis=0))
            / baseline_edge
        )
        baseline_area = max(1.0, _polygon_area(baseline))
        current_area = max(0.0, _polygon_area(current))
        scale_ratio = math.sqrt(current_area / baseline_area) if current_area else 0.0
        rotation_delta = abs(
            _normalized_angle_delta(_orientation_deg(current), _orientation_deg(baseline))
        )
        residual = _similarity_residual_ratio(baseline, current, baseline_edge)
        roi_coverage = _roi_coverage_ratio(current, self.normalized_roi, width, height)
        observed_status, reason = self._classify(
            center_shift,
            rotation_delta,
            scale_ratio,
            residual,
            roi_coverage,
        )
        assessment = GeometryAssessment(
            observed_status=observed_status,
            reason=reason,
            verified=True,
            center_shift_ratio=center_shift,
            rotation_delta_deg=rotation_delta,
            scale_ratio=scale_ratio,
            corner_residual_ratio=residual,
            roi_coverage_ratio=roi_coverage,
            decision_margin=float(decision_margin),
            hamming=int(hamming),
            current_corners=tuple(
                tuple(float(value) for value in point / frame_scale) for point in current
            ),
        )
        return self._apply_hysteresis(assessment)

    def _classify(
        self,
        center_shift: float,
        rotation_delta: float,
        scale_ratio: float,
        residual: float,
        roi_coverage: float,
    ) -> tuple[str, str]:
        thresholds = self.thresholds
        scale_change = abs(scale_ratio - 1.0)
        critical = {
            "outside_roi": max(
                0.0,
                (thresholds.critical_roi_coverage_ratio - roi_coverage)
                / thresholds.critical_roi_coverage_ratio,
            ),
            "center_shift": center_shift / thresholds.critical_center_shift_ratio,
            "rotation_changed": rotation_delta / thresholds.critical_rotation_deg,
            "scale_changed": scale_change / thresholds.critical_scale_change_ratio,
            "perspective_changed": residual
            / thresholds.critical_corner_residual_ratio,
        }
        if (
            center_shift >= thresholds.critical_center_shift_ratio
            or rotation_delta >= thresholds.critical_rotation_deg
            or scale_change >= thresholds.critical_scale_change_ratio
            or residual >= thresholds.critical_corner_residual_ratio
            or roi_coverage <= thresholds.critical_roi_coverage_ratio
        ):
            return "CHANGED", max(critical, key=critical.get)
        warning = {
            "near_roi_boundary": max(
                0.0,
                (thresholds.warning_roi_coverage_ratio - roi_coverage)
                / thresholds.warning_roi_coverage_ratio,
            ),
            "center_shift": center_shift / thresholds.warning_center_shift_ratio,
            "rotation_changed": rotation_delta / thresholds.warning_rotation_deg,
            "scale_changed": scale_change / thresholds.warning_scale_change_ratio,
            "perspective_changed": residual / thresholds.warning_corner_residual_ratio,
        }
        if (
            center_shift >= thresholds.warning_center_shift_ratio
            or rotation_delta >= thresholds.warning_rotation_deg
            or scale_change >= thresholds.warning_scale_change_ratio
            or residual >= thresholds.warning_corner_residual_ratio
            or roi_coverage <= thresholds.warning_roi_coverage_ratio
        ):
            return "SUSPECT", max(warning, key=warning.get)
        return "OK", "within_limits"

    def _apply_hysteresis(self, assessment: GeometryAssessment) -> GeometryAssessment:
        observed = assessment.observed_status
        if observed == self._stable_status:
            self._candidate_status = None
            self._candidate_samples = 0
        else:
            if observed == self._candidate_status:
                self._candidate_samples += 1
            else:
                self._candidate_status = observed
                self._candidate_samples = 1
            required = self.clear_samples if observed == "OK" else self.confirmation_samples
            if self._candidate_samples >= required:
                self._stable_status = observed
                self._candidate_status = None
                self._candidate_samples = 0
        if self._stable_status in {"OK", "SUSPECT", "CHANGED"}:
            self._last_verified_status = self._stable_status
        self._last = dataclasses.replace(
            assessment,
            status=self._stable_status,
            consecutive_samples=self._candidate_samples,
            last_verified_status=self._last_verified_status,
        )
        return self._last


def _mean_edge_length(corners: np.ndarray) -> float:
    return float(np.mean(np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)))


def _polygon_area(corners: np.ndarray) -> float:
    x_coordinates = corners[:, 0]
    y_coordinates = corners[:, 1]
    return 0.5 * abs(
        float(
            np.dot(x_coordinates, np.roll(y_coordinates, -1))
            - np.dot(y_coordinates, np.roll(x_coordinates, -1))
        )
    )


def _orientation_deg(corners: np.ndarray) -> float:
    horizontal = ((corners[1] - corners[0]) + (corners[2] - corners[3])) / 2.0
    return math.degrees(math.atan2(float(horizontal[1]), float(horizontal[0])))


def _normalized_angle_delta(current: float, baseline: float) -> float:
    return (current - baseline + 180.0) % 360.0 - 180.0


def _similarity_residual_ratio(
    baseline: np.ndarray,
    current: np.ndarray,
    baseline_edge: float,
) -> float:
    source = baseline - np.mean(baseline, axis=0)
    target = current - np.mean(current, axis=0)
    covariance = source.T @ target
    left, singular_values, right = np.linalg.svd(covariance)
    rotation = left @ right
    if np.linalg.det(rotation) < 0.0:
        left[:, -1] *= -1.0
        rotation = left @ right
    denominator = float(np.sum(source**2))
    scale = float(np.sum(singular_values) / denominator) if denominator > 0.0 else 0.0
    fitted = source @ rotation * scale
    return float(np.mean(np.linalg.norm(target - fitted, axis=1)) / baseline_edge)


def _roi_coverage_ratio(
    corners: np.ndarray,
    normalized_roi: tuple[float, float, float, float],
    width: int,
    height: int,
) -> float:
    tag_area = _polygon_area(corners)
    if tag_area <= 0.0:
        return 0.0
    roi_x, roi_y, roi_width, roi_height = normalized_roi
    left = roi_x * width
    top = roi_y * height
    right = (roi_x + roi_width) * width
    bottom = (roi_y + roi_height) * height
    roi_polygon = np.asarray(
        [[left, top], [right, top], [right, bottom], [left, bottom]],
        dtype=np.float32,
    )
    intersection_area, _intersection = cv2.intersectConvexConvex(
        corners.astype(np.float32), roi_polygon
    )
    return float(np.clip(intersection_area / tag_area, 0.0, 1.0))

