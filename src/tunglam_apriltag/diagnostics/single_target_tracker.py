"""tracking/tag_tracker.py — State machine theo dõi trạng thái tag.

Vấn đề: Detection có thể bị gián đoạn (tag bị che, ra khỏi khung hình, nhiễu...)
Nếu cứ mất tag là báo "không có pose" ngay thì sẽ gây giật, không ổn định.

Giải pháp: State machine với 3 trạng thái:

    SEARCHING ──→ TRACKING ──→ LOST
        ↑                       │
        └───────────────────────┘

- SEARCHING: chưa thấy tag bao giờ hoặc đã quá timeout
- TRACKING: đang bám tag ổn định
- LOST: đã từng thấy tag nhưng mất tín hiệu quá lâu

Chuyển TRACKING → LOST dựa trên age_s (thời gian từ lần cuối thấy tag).
Nếu age_s > lost_timeout_s → LOST.
"""

from __future__ import annotations

# Diagnostics-only module.
import logging
import time
from enum import Enum

from tunglam_apriltag.models import TagDetection, TagPose, TrackingResult

LOGGER = logging.getLogger(__name__)


class TrackingState(Enum):
    """3 trạng thái của tracker."""
    SEARCHING = "SEARCHING"   # Chưa thấy tag
    TRACKING = "TRACKING"     # Đang bám tag
    LOST = "LOST"             # Đã mất tag


class SingleTargetTagTracker:
    """SingleTargetTagTracker — state machine cho một tag diagnostic.

    Parameters
    ----------
    lost_timeout_s: float
        Thời gian (giây) không thấy tag trước khi chuyển TRACKING → LOST.
        Nếu để quá thấp → dễ bị LOST do detection chập chờn.
        Nếu để quá cao → chậm phản ứng khi tag thực sự mất.
    maximum_pose_jump_m: float
        Khoảng cách nhảy tối đa (mét) giữa 2 frame liên tiếp.
        Nếu pose nhảy xa hơn → coi là outlier (nhiễu) → reject pose đó.
    """

    def __init__(
        self,
        lost_timeout_s: float = 0.25,
        maximum_pose_jump_m: float = 0.30,
    ) -> None:
        """Initialize SEARCHING state and validation thresholds."""
        self._lost_timeout_s = lost_timeout_s
        self._max_jump_m = maximum_pose_jump_m

        # Trạng thái nội bộ
        self._state: TrackingState = TrackingState.SEARCHING  # Bắt đầu = SEARCHING
        self._last_detection: TagDetection | None = None       # Detection gần nhất
        self._last_pose: TagPose | None = None                 # Pose gần nhất
        self._last_seen_s: float = 0.0                         # Lần cuối thấy tag
        self._age_s: float = 0.0                               # Thời gian mất tag
        self._target_tag_id: int | None = None                  # ID tag đã lock để bám

    def update(
        self,
        detections: list[TagDetection],
        poses: list[TagPose],
        now: float | None = None,
    ) -> TrackingResult:
        """update() — Cập nhật trạng thái với frame mới nhất.

        Parameters
        ----------
        detections: Danh sách tag phát hiện được
        poses: Danh sách pose tương ứng
        now: Thời gian hiện tại (monotonic), None = tự động lấy

        Returns
        -------
        TrackingResult chứa: state, detection mới nhất, pose mới nhất, age_s
        """
        if now is None:
            now = time.monotonic()

        # --- Chọn detection tốt nhất (margin cao nhất) ---
        best_detection: TagDetection | None = None
        best_pose: TagPose | None = None

        best_detection = self._select_target_detection(detections)
        if best_detection is not None:
            # Tìm pose tương ứng với detection đó
            for p in poses:
                if p.tag_id == best_detection.tag_id:
                    best_pose = p
                    break

        # --- State machine ---
        if self._state == TrackingState.SEARCHING:
            # SEARCHING: chưa có tag → chờ detection đầu tiên
            if best_detection is not None:
                self._enter_tracking(best_detection, best_pose, now)

        elif self._state == TrackingState.TRACKING:
            # TRACKING: đang bám tag
            if best_detection is not None:
                # Kiểm tra pose jump outlier
                if best_pose is not None and self._last_pose is not None:
                    jump = _translation_distance(best_pose, self._last_pose)
                    if jump > self._max_jump_m:
                        # Nhảy quá xa → reject pose (nhưng giữ detection)
                        LOGGER.debug(
                            "Pose jump %.3f m exceeds max %.3f m — outlier",
                            jump,
                            self._max_jump_m,
                        )
                        best_pose = None

                # Cập nhật detection và pose mới nhất
                self._last_detection = best_detection
                if best_pose is not None:
                    self._last_pose = best_pose
                self._last_seen_s = now
                self._age_s = 0.0
            else:
                # Không thấy tag → tăng age_s
                self._age_s = now - self._last_seen_s
                if self._age_s > self._lost_timeout_s:
                    self._enter_lost(now)

        elif self._state == TrackingState.LOST:
            # LOST: đã mất tag, chờ thấy lại
            if best_detection is not None:
                self._enter_tracking(best_detection, best_pose, now)
            else:
                self._age_s = now - self._last_seen_s

        return TrackingResult(
            state=self._state.value,       # 'SEARCHING' | 'TRACKING' | 'LOST'
            detection=self._last_detection,
            pose=self._last_pose,
            age_s=self._age_s,
        )

    # -- Chuyển trạng thái --

    def _enter_tracking(self, detection: TagDetection, pose: TagPose | None, now: float) -> None:
        """Chuyển → TRACKING."""
        LOGGER.debug("State: SEARCHING -> TRACKING (id=%d)", detection.tag_id)
        if self._target_tag_id is None:
            self._target_tag_id = detection.tag_id
        self._state = TrackingState.TRACKING
        self._last_detection = detection
        self._last_pose = pose
        self._last_seen_s = now
        self._age_s = 0.0

    def _enter_lost(self, now: float) -> None:
        """Chuyển → LOST."""
        LOGGER.debug("State: TRACKING -> LOST (timeout=%.2f s)", self._lost_timeout_s)
        self._state = TrackingState.LOST
        self._last_detection = None
        self._last_pose = None  # Xoá pose cũ — tránh dùng nhầm dữ liệu điều khiển
        self._age_s = now - self._last_seen_s

    @property
    def state(self) -> TrackingState:
        """Return the tracker's current lifecycle state."""
        return self._state

    @property
    def last_detection(self) -> TagDetection | None:
        """Return the most recent accepted target detection."""
        return self._last_detection

    @property
    def last_pose(self) -> TagPose | None:
        """Return the most recent accepted target pose."""
        return self._last_pose

    @property
    def target_tag_id(self) -> int | None:
        """Return the AprilTag ID currently locked by the tracker."""
        return self._target_tag_id

    def _select_target_detection(
        self,
        detections: list[TagDetection],
    ) -> TagDetection | None:
        """Chọn detection cho tracker, tôn trọng target đã lock."""
        if not detections:
            return None

        if self._target_tag_id is None:
            return max(detections, key=lambda d: d.decision_margin)

        candidates = [d for d in detections if d.tag_id == self._target_tag_id]
        if not candidates:
            return None
        return max(candidates, key=lambda d: d.decision_margin)


def _translation_distance(a: TagPose, b: TagPose) -> float:
    """Khoảng cách Euclid giữa 2 pose (chỉ tính translation)."""
    import numpy as np
    return float(np.linalg.norm(a.translation_m - b.translation_m))

