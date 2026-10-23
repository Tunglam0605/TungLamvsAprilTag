"""PoseFilterBank — quản lý nhiều PoseFilter độc lập theo từng tag."""

from __future__ import annotations

# Diagnostics-only module.
from collections.abc import Hashable

from tunglam_apriltag.diagnostics.pose_filter import PoseFilter
from tunglam_apriltag.models import TagPose

PoseFilterKey = Hashable


class PoseFilterBank:
    """Ngân hàng EMA filter, mỗi tag/occurrence dùng một PoseFilter riêng.

    App dùng key dạng ``(tag_id, occurrence)``. Nhờ vậy nhiều bản in cùng ID trong
    một frame không dùng chung bộ nhớ lọc, tránh làm sai hoặc nhiễu trục XYZ.
    """

    def __init__(self, alpha: float = 0.5) -> None:
        """Configure smoothing shared by filters created lazily per key."""
        self._alpha = alpha
        self._filters: dict[PoseFilterKey, PoseFilter] = {}

    def filter(self, key: PoseFilterKey, pose: TagPose) -> TagPose:
        """Lọc pose bằng filter riêng của key, tự tạo filter khi key mới xuất hiện."""
        pose_filter = self._filters.setdefault(key, PoseFilter(alpha=self._alpha))
        return pose_filter.filter(pose)

    def reset(self, key: PoseFilterKey | None = None) -> None:
        """Xoá filter của một key, hoặc xoá toàn bộ nếu key=None."""
        if key is None:
            self._filters.clear()
            return
        self._filters.pop(key, None)

    def prune_except(self, active_keys: set[PoseFilterKey]) -> None:
        """Xoá filter không còn xuất hiện ở frame hiện tại để tránh giữ state cũ mãi."""
        stale_keys = set(self._filters) - active_keys
        for key in stale_keys:
            self._filters.pop(key, None)

    @property
    def keys(self) -> set[PoseFilterKey]:
        """Các key hiện có filter."""
        return set(self._filters)

