"""Pure, conservative image-quality assessment for qualification evidence.

This module is diagnostic only.  Its result must never be interpreted as a
warehouse-state decision or as absence of an AprilTag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from math import isfinite

import cv2
import numpy as np


class ImageQualityStatus(str, Enum):
    GOOD = "GOOD"
    DEGRADED = "DEGRADED"
    BAD = "BAD"


@dataclass(frozen=True)
class ImageQualityThresholds:
    """Documented commissioning defaults for uint8 images, not FSM thresholds.

    ``min_luma``/``max_luma`` and the clipping fractions flag exposure problems.
    Contrast is grayscale standard deviation; sharpness is Laplacian variance.
    The BAD limits identify unusable extremes, while the regular limits produce
    DEGRADED so commissioning can tune them with recorded evidence.
    """

    min_luma: float = 35.0
    max_luma: float = 220.0
    bad_min_luma: float = 20.0
    bad_max_luma: float = 235.0
    min_contrast: float = 18.0
    bad_min_contrast: float = 8.0
    min_sharpness: float = 25.0
    bad_min_sharpness: float = 10.0
    highlight_value: int = 250
    dark_value: int = 5
    max_highlight_fraction: float = 0.05
    max_dark_fraction: float = 0.20
    bad_clipping_fraction: float = 0.45
    frozen_mean_abs_delta: float = 1.0
    frozen_consecutive_frames: int = 3

    def __post_init__(self) -> None:
        luma_values = (self.bad_min_luma, self.min_luma, self.max_luma, self.bad_max_luma)
        if not all(isfinite(value) for value in luma_values) or not (
            0 <= self.bad_min_luma <= self.min_luma <= self.max_luma <= self.bad_max_luma <= 255
        ):
            raise ValueError(
                "luma limits must satisfy 0 <= bad_min <= min <= max <= bad_max <= 255"
            )
        for name, bad_limit, warning_limit in (
            ("contrast", self.bad_min_contrast, self.min_contrast),
            ("sharpness", self.bad_min_sharpness, self.min_sharpness),
        ):
            if not (isfinite(bad_limit) and isfinite(warning_limit)) or not (
                0 <= bad_limit <= warning_limit
            ):
                raise ValueError(f"{name} limits must be finite and satisfy 0 <= bad <= warning")
        if not (0 <= self.dark_value < self.highlight_value <= 255):
            raise ValueError("dark_value and highlight_value must be ordered uint8 values")
        if (
            not isinstance(self.frozen_consecutive_frames, int)
            or self.frozen_consecutive_frames < 2
        ):
            raise ValueError("frozen_consecutive_frames must be at least 2")
        if not isfinite(self.frozen_mean_abs_delta) or self.frozen_mean_abs_delta < 0:
            raise ValueError("frozen_mean_abs_delta must be finite and nonnegative")
        for value in (
            self.max_highlight_fraction,
            self.max_dark_fraction,
            self.bad_clipping_fraction,
        ):
            if not isfinite(value) or not 0 <= value <= 1:
                raise ValueError("clipping fractions must be between zero and one")
        if (
            self.max_highlight_fraction > self.bad_clipping_fraction
            or self.max_dark_fraction > self.bad_clipping_fraction
        ):
            raise ValueError("warning clipping fractions must not exceed bad_clipping_fraction")


@dataclass(frozen=True)
class ImageQualityResult:
    status: ImageQualityStatus
    reasons: tuple[str, ...] = ()
    metrics: tuple[tuple[str, float], ...] = ()

    def metrics_dict(self) -> dict[str, float]:
        """Return a JSON-ready copy; the stored result itself remains immutable."""
        return dict(self.metrics)

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "reasons": list(self.reasons),
            "metrics": self.metrics_dict(),
        }


@dataclass
class FrozenFrameTracker:
    """Isolated per-stream temporal evidence; callers own its lifecycle."""

    thresholds: ImageQualityThresholds = field(default_factory=ImageQualityThresholds)
    _previous: np.ndarray | None = field(default=None, init=False, repr=False)
    _consecutive: int = field(default=0, init=False, repr=False)

    def observe(self, gray: np.ndarray) -> tuple[bool, float, int]:
        if self._previous is None or self._previous.shape != gray.shape:
            self._previous = gray.copy()
            self._consecutive = 0
            return False, float("nan"), self._consecutive
        delta = float(np.mean(np.abs(gray.astype(np.int16) - self._previous.astype(np.int16))))
        self._previous = gray.copy()
        if delta <= self.thresholds.frozen_mean_abs_delta:
            self._consecutive += 1
        else:
            self._consecutive = 0
        frozen = self._consecutive >= self.thresholds.frozen_consecutive_frames - 1
        return frozen, delta, self._consecutive

    def reset(self) -> None:
        self._previous = None
        self._consecutive = 0


class ImageQualityGate:
    """Small facade for callers that want one isolated tracker per stream."""

    def __init__(
        self,
        thresholds: ImageQualityThresholds | None = None,
        *,
        frozen_tracker: FrozenFrameTracker | None = None,
    ) -> None:
        self.thresholds = thresholds or ImageQualityThresholds()
        self.frozen_tracker = frozen_tracker

    def assess(self, frame: object) -> ImageQualityResult:
        return assess_image_quality(
            frame, thresholds=self.thresholds, frozen_tracker=self.frozen_tracker
        )


def _as_gray(frame: object) -> np.ndarray | None:
    if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.size == 0:
        return None
    if frame.ndim == 2:
        return frame
    if frame.ndim == 3 and frame.shape[2] == 1:
        return frame[:, :, 0]
    if frame.ndim == 3 and frame.shape[2] == 3:
        return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return None


def assess_image_quality(
    frame: object,
    *,
    thresholds: ImageQualityThresholds | None = None,
    frozen_tracker: FrozenFrameTracker | None = None,
) -> ImageQualityResult:
    """Assess grayscale or BGR uint8 input without raising on malformed frames."""
    limits = thresholds or ImageQualityThresholds()
    gray = _as_gray(frame)
    if gray is None:
        return ImageQualityResult(ImageQualityStatus.BAD, ("malformed_frame",))

    luma = float(np.mean(gray))
    contrast = float(np.std(gray))
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    highlights = float(np.mean(gray >= limits.highlight_value))
    darks = float(np.mean(gray <= limits.dark_value))
    metrics = {
        "mean_luma": luma,
        "contrast_stddev": contrast,
        "laplacian_variance": sharpness,
        "highlight_fraction": highlights,
        "dark_fraction": darks,
    }
    bad: list[str] = []
    degraded: list[str] = []
    if luma < limits.bad_min_luma or luma > limits.bad_max_luma:
        bad.append("extreme_luma")
    elif luma < limits.min_luma or luma > limits.max_luma:
        degraded.append("luma_out_of_range")
    if contrast < limits.bad_min_contrast:
        bad.append("very_low_contrast")
    elif contrast < limits.min_contrast:
        degraded.append("low_contrast")
    if sharpness < limits.bad_min_sharpness:
        bad.append("very_blurry")
    elif sharpness < limits.min_sharpness:
        degraded.append("blurry")
    if highlights > limits.bad_clipping_fraction or darks > limits.bad_clipping_fraction:
        bad.append("severe_clipping")
    else:
        if highlights > limits.max_highlight_fraction:
            degraded.append("highlight_clipping")
        if darks > limits.max_dark_fraction:
            degraded.append("dark_clipping")
    if frozen_tracker is not None:
        frozen, delta, count = frozen_tracker.observe(gray)
        metrics["frame_mean_abs_delta"] = delta
        metrics["frozen_consecutive_frames"] = float(count)
        if frozen:
            bad.append("frozen_frame")
    if bad:
        status = ImageQualityStatus.BAD
    elif degraded:
        status = ImageQualityStatus.DEGRADED
    else:
        status = ImageQualityStatus.GOOD
    return ImageQualityResult(status, tuple(bad + degraded), tuple(sorted(metrics.items())))

