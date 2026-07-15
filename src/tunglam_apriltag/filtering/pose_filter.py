"""Pose filtering — EMA smoother and outlier rejection.

The filter is applied *after* the tracker rejects large jumps, providing
a secondary smoothing layer for accepted poses.
"""

from __future__ import annotations

import logging

import numpy as np

from tunglam_apriltag.models import TagPose

LOGGER = logging.getLogger(__name__)


class PoseFilter:
    """Exponential Moving Average (EMA) filter for tag pose translation.

    Parameters
    ----------
    alpha:
        Smoothing factor in ``[0, 1]``.  Higher values = more smoothing.
        ``alpha=0.5`` means the filtered value is 50 % new, 50 % history.
    """

    def __init__(self, alpha: float = 0.5) -> None:
        self._alpha = np.clip(alpha, 0.0, 1.0)
        self._filtered_t: np.ndarray | None = None
        self._last_pose: TagPose | None = None

    def filter(self, pose: TagPose) -> TagPose:
        """Apply EMA smoothing to the translation of a pose.

        Returns a new ``TagPose`` with smoothed translation.  The rotation
        matrix is passed through unchanged.
        """
        if self._filtered_t is None:
            self._filtered_t = pose.translation_m.copy()
        else:
            self._filtered_t = (
                self._alpha * self._filtered_t + (1.0 - self._alpha) * pose.translation_m
            )

        self._last_pose = pose

        return TagPose(
            family=pose.family,
            tag_id=pose.tag_id,
            translation_m=self._filtered_t.copy(),
            rotation_matrix=pose.rotation_matrix.copy(),
            pose_error=pose.pose_error,
            captured_at_s=pose.captured_at_s,
        )

    def reset(self) -> None:
        """Reset the filter state (e.g. on tag loss)."""
        self._filtered_t = None
        self._last_pose = None

    @property
    def alpha(self) -> float:
        return self._alpha

    @property
    def last_pose(self) -> TagPose | None:
        return self._last_pose
