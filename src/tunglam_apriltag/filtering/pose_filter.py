"""filtering/pose_filter.py — Lọc làm mượt dữ liệu pose.

Vấn đề: Pose estimation từ solvePnP có thể bị nhiễu (jitter) giữa các frame
liên tiếp do detection không hoàn hảo. Nếu dùng pose thô trực tiếp,
các thông số sẽ bị giật, không mượt.

Giải pháp: Bộ lọc EMA (Exponential Moving Average).

Công thức:
    filtered_t = alpha × filtered_t_previous + (1 - alpha) × new_t

- alpha = 0.5: 50% giá trị cũ + 50% giá trị mới (cân bằng)
- alpha gần 1: rất mượt, nhưng chậm phản ứng (lag)
- alpha gần 0: gần như không lọc, giữ nguyên nhiễu

Lọc cả translation (x, y, z) và rotation (dùng ma trận × alpha + (1-alpha) × mới).
"""

from __future__ import annotations

import logging

import numpy as np

from tunglam_apriltag.models import TagPose

LOGGER = logging.getLogger(__name__)


class PoseFilter:
    """PoseFilter — Lọc EMA cho vị trí 3D và hướng của tag.

    Parameters
    ----------
    alpha: float (0 ≤ alpha ≤ 1)
        Hệ số làm mượt. Mặc định 0.5:
        - 0.9: rất mượt, phản ứng chậm
        - 0.5: cân bằng (mặc định)
        - 0.1: gần như không lọc
    """

    def __init__(self, alpha: float = 0.5) -> None:
        self._alpha = np.clip(alpha, 0.0, 1.0)
        self._filtered_t: np.ndarray | None = None  # Translation đã lọc
        self._filtered_r: np.ndarray | None = None  # Rotation đã lọc (ma trận 3×3)
        self._last_pose: TagPose | None = None

    def filter(self, pose: TagPose) -> TagPose:
        """filter() — Làm mượt cả translation và rotation của pose.

        Parameters
        ----------
        pose: TagPose input (có thể bị nhiễu)

        Returns
        -------
        TagPose mới với translation và rotation đã lọc.
        """
        # Lọc translation
        if self._filtered_t is None:
            self._filtered_t = pose.translation_m.copy()
        else:
            self._filtered_t = (
                self._alpha * self._filtered_t
                + (1.0 - self._alpha) * pose.translation_m
            )

        # Lọc rotation — EMA trên từng phần tử của ma trận 3×3
        if self._filtered_r is None:
            self._filtered_r = pose.rotation_matrix.copy()
        else:
            self._filtered_r = (
                self._alpha * self._filtered_r
                + (1.0 - self._alpha) * pose.rotation_matrix
            )

        self._last_pose = pose

        return TagPose(
            family=pose.family,
            tag_id=pose.tag_id,
            translation_m=self._filtered_t.copy(),
            rotation_matrix=self._filtered_r.copy(),
            pose_error=pose.pose_error,
            captured_at_s=pose.captured_at_s,
        )

    def reset(self) -> None:
        """reset() — Xoá bộ nhớ của filter (khi mất tag thì reset)."""
        self._filtered_t = None
        self._filtered_r = None
        self._last_pose = None

    @property
    def alpha(self) -> float:
        return self._alpha

    @property
    def last_pose(self) -> TagPose | None:
        return self._last_pose
