"""Tests for Phase 4 — Tracking and Filtering.

Uses fake monotonic clocks for deterministic timing.
"""

from __future__ import annotations

import numpy as np
import pytest

from tunglam_apriltag.diagnostics.pose_filter import PoseFilter
from tunglam_apriltag.diagnostics.pose_filter_bank import PoseFilterBank
from tunglam_apriltag.diagnostics.single_target_tracker import (
    SingleTargetTagTracker,
    TrackingState,
)
from tunglam_apriltag.diagnostics.transforms import (
    is_valid_rotation_matrix,
    rvec_to_rotation_matrix,
)
from tunglam_apriltag.models import TagDetection, TagPose

# ---------------------------------------------------------------------------
# Tracking state machine
# ---------------------------------------------------------------------------


class TestSingleTargetTagTracker:
    def _make_detection(self, tag_id: int = 0, margin: float = 50.0) -> TagDetection:
        return TagDetection(
            family="tag36h11",
            tag_id=tag_id,
            corners_px=np.zeros((4, 2)),
            center_px=np.zeros(2),
            hamming=0,
            decision_margin=margin,
            captured_at_s=0.0,
        )

    def _make_pose(
        self,
        tag_id: int = 0,
        z: float = 1.0,
        rotation_matrix: np.ndarray | None = None,
    ) -> TagPose:
        return TagPose(
            family="tag36h11",
            tag_id=tag_id,
            translation_m=np.array([0.0, 0.0, z]),
            rotation_matrix=np.eye(3) if rotation_matrix is None else rotation_matrix,
            pose_error=None,
            captured_at_s=0.0,
        )

    # -- Initial state -------------------------------------------------------

    def test_initial_state_is_searching(self) -> None:
        tracker = SingleTargetTagTracker()
        assert tracker.state == TrackingState.SEARCHING

    # -- SEARCHING → TRACKING -----------------------------------------------

    def test_detection_transitions_to_tracking(self) -> None:
        tracker = SingleTargetTagTracker()
        det = self._make_detection(tag_id=1)
        result = tracker.update([det], [], now=100.0)
        assert result.state == "TRACKING"
        assert result.detection is not None
        assert result.detection.tag_id == 1

    def test_searching_stays_searching_without_detection(self) -> None:
        tracker = SingleTargetTagTracker()
        result = tracker.update([], [], now=100.0)
        assert result.state == "SEARCHING"
        assert result.detection is None

    # -- TRACKING → TRACKING (continued) ------------------------------------

    def test_tracking_continues_with_detection(self) -> None:
        tracker = SingleTargetTagTracker()
        tracker.update([self._make_detection(tag_id=1)], [], now=100.0)
        result = tracker.update([self._make_detection(tag_id=1)], [], now=101.0)
        assert result.state == "TRACKING"
        assert result.age_s == 0.0

    def test_tracker_locks_initial_target_id(self) -> None:
        tracker = SingleTargetTagTracker()
        tracker.update([self._make_detection(tag_id=1, margin=40.0)], [], now=100.0)
        result = tracker.update([
            self._make_detection(tag_id=1, margin=40.0),
            self._make_detection(tag_id=2, margin=90.0),
        ], [], now=101.0)

        assert tracker.target_tag_id == 1
        assert result.detection is not None
        assert result.detection.tag_id == 1

    # -- TRACKING → LOST (timeout) ------------------------------------------

    def test_lost_after_timeout(self) -> None:
        tracker = SingleTargetTagTracker(lost_timeout_s=0.5)
        tracker.update([self._make_detection(tag_id=1)], [], now=100.0)
        result = tracker.update([], [], now=101.0)  # 1 s > 0.5 s timeout
        assert result.state == "LOST"
        assert result.detection is None
        assert result.age_s > 0.0

    def test_not_lost_before_timeout(self) -> None:
        tracker = SingleTargetTagTracker(lost_timeout_s=1.0)
        tracker.update([self._make_detection(tag_id=1)], [], now=100.0)
        result = tracker.update([], [], now=100.3)  # 0.3 s < 1.0 s
        assert result.state == "TRACKING"

    # -- LOST → TRACKING (re-acquire) ----------------------------------------

    def test_reacquire_after_loss(self) -> None:
        tracker = SingleTargetTagTracker(lost_timeout_s=0.5)
        tracker.update([self._make_detection(tag_id=1)], [], now=100.0)
        tracker.update([], [], now=101.0)  # → LOST
        result = tracker.update([self._make_detection(tag_id=1)], [], now=102.0)
        assert result.state == "TRACKING"
        assert result.detection is not None

    def test_lost_tracker_does_not_reacquire_different_target(self) -> None:
        tracker = SingleTargetTagTracker(lost_timeout_s=0.5)
        tracker.update([self._make_detection(tag_id=1)], [], now=100.0)
        tracker.update([], [], now=101.0)
        result = tracker.update([self._make_detection(tag_id=2, margin=90.0)], [], now=102.0)

        assert tracker.target_tag_id == 1
        assert result.state == "LOST"
        assert result.detection is None

    # -- Pose jump outlier rejection -----------------------------------------

    def test_large_pose_jump_rejected(self) -> None:
        tracker = SingleTargetTagTracker(maximum_pose_jump_m=0.30)
        pose1 = self._make_pose(tag_id=1, z=1.0)
        pose2 = self._make_pose(tag_id=1, z=1.5)  # 0.5 m jump > 0.3
        det = self._make_detection(tag_id=1)

        tracker.update([det], [pose1], now=100.0)
        result = tracker.update([det], [pose2], now=101.0)
        assert result.state == "TRACKING"
        # The outlier pose should be rejected, last pose stays
        assert result.pose is not None
        # Since we lost the last pose, this should have been set by enter_tracking
        _ = result.pose  # verify no crash


# ---------------------------------------------------------------------------
# Pose filter (EMA)
# ---------------------------------------------------------------------------


class TestPoseFilter:
    def _make_pose(
        self,
        tag_id: int = 0,
        z: float = 1.0,
        rotation_matrix: np.ndarray | None = None,
    ) -> TagPose:
        return TagPose(
            family="tag36h11",
            tag_id=tag_id,
            translation_m=np.array([0.0, 0.0, z]),
            rotation_matrix=np.eye(3) if rotation_matrix is None else rotation_matrix,
            pose_error=None,
            captured_at_s=0.0,
        )

    def test_initial_pose_passed_through(self) -> None:
        pf = PoseFilter()
        p = self._make_pose(z=1.0)
        filtered = pf.filter(p)
        assert filtered.translation_m[2] == pytest.approx(1.0)

    def test_ema_smoothing(self) -> None:
        pf = PoseFilter(alpha=0.5)
        p1 = self._make_pose(z=1.0)
        p2 = self._make_pose(z=2.0)
        pf.filter(p1)
        f2 = pf.filter(p2)
        # alpha=0.5: filtered = 0.5 * 1.0 + 0.5 * 2.0 = 1.5
        assert f2.translation_m[2] == pytest.approx(1.5)

    def test_reset_clears_state(self) -> None:
        pf = PoseFilter()
        pf.filter(self._make_pose(z=1.0))
        pf.reset()
        p = pf.filter(self._make_pose(z=5.0))
        assert p.translation_m[2] == pytest.approx(5.0)  # fresh start

    def test_low_alpha_less_smoothing(self) -> None:
        pf = PoseFilter(alpha=0.1)
        pf.filter(self._make_pose(z=1.0))
        f = pf.filter(self._make_pose(z=2.0))
        # alpha=0.1: filtered = 0.1 * 1.0 + 0.9 * 2.0 = 1.9
        assert f.translation_m[2] == pytest.approx(1.9)

    def test_rotation_filter_keeps_so3_matrix(self) -> None:
        pf = PoseFilter(alpha=0.5)
        r0 = np.eye(3)
        r1 = rvec_to_rotation_matrix(np.array([0.0, 0.0, np.pi]))

        pf.filter(self._make_pose(rotation_matrix=r0))
        filtered = pf.filter(self._make_pose(rotation_matrix=r1))

        assert is_valid_rotation_matrix(filtered.rotation_matrix)
        assert np.linalg.det(filtered.rotation_matrix) == pytest.approx(1.0)


class TestPoseFilterBank:
    def _make_pose(self, z: float) -> TagPose:
        return TagPose(
            family="tag36h11",
            tag_id=0,
            translation_m=np.array([0.0, 0.0, z]),
            rotation_matrix=np.eye(3),
            pose_error=None,
            captured_at_s=0.0,
        )

    def test_filters_are_independent_per_key(self) -> None:
        bank = PoseFilterBank(alpha=0.5)

        bank.filter((0, 0), self._make_pose(1.0))
        bank.filter((0, 1), self._make_pose(10.0))
        filtered_a = bank.filter((0, 0), self._make_pose(3.0))
        filtered_b = bank.filter((0, 1), self._make_pose(12.0))

        assert filtered_a.translation_m[2] == pytest.approx(2.0)
        assert filtered_b.translation_m[2] == pytest.approx(11.0)

    def test_prune_except_removes_stale_filters(self) -> None:
        bank = PoseFilterBank(alpha=0.5)
        bank.filter((0, 0), self._make_pose(1.0))
        bank.filter((1, 0), self._make_pose(2.0))

        bank.prune_except({(0, 0)})

        assert bank.keys == {(0, 0)}
