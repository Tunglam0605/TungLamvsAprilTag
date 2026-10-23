"""Tests cho app.py — PipelineContext, _FpsCounter, display flags, LOST."""

from __future__ import annotations

import pytest

from tunglam_apriltag.app import FrameResult, _FpsCounter, _load_calibration
from tunglam_apriltag.config import AppConfig
from tunglam_apriltag.models import TagDetection, TagObservation, TagPose, TrackingResult

# ---------------------------------------------------------------------------
# _FpsCounter
# ---------------------------------------------------------------------------


class TestFpsCounter:
    def test_init_sets_window_start(self) -> None:
        """_window_start phải được khởi tạo với now, không phải 0."""
        now = 1000.0
        fc = _FpsCounter(now=now)
        assert fc._window_start == now  # noqa: SLF101
        assert fc.frame_count == 0
        assert fc.fps == 0.0

    def test_tick_increments_frame_count(self) -> None:
        fc = _FpsCounter(now=0.0)
        fc.tick(0.1)
        assert fc.frame_count == 1
        assert fc.fps == 0.0  # Chưa đủ 1 giây

    def test_fps_after_one_second(self) -> None:
        fc = _FpsCounter(now=0.0)
        for i in range(30):
            fc.tick(0.0 + (i + 1) * 0.033)  # ~30 FPS
        # tick(30) với elapsed=30*0.033≈0.99 chưa đủ 1s
        # Gọi thêm tick(1.1) để qua ngưỡng 1s
        fc.tick(1.1)
        assert fc.fps == pytest.approx(30.0, rel=0.3)

    def test_default_now_is_monotonic(self) -> None:
        """Không truyền now → dùng time.monotonic()."""
        fc = _FpsCounter()
        assert fc._window_start > 0  # noqa: SLF101


# ---------------------------------------------------------------------------
# LOST trả pose=None
# ---------------------------------------------------------------------------


class TestTrackerLOST:
    def test_lost_pose_is_none(self) -> None:
        """Khi vào LOST, pose phải là None (không giữ pose cũ)."""
        from tunglam_apriltag.diagnostics.single_target_tracker import SingleTargetTagTracker

        tracker = SingleTargetTagTracker(lost_timeout_s=0.5)
        import numpy as np
        det = TagDetection(
            family="tag36h11", tag_id=1,
            corners_px=np.zeros((4, 2)), center_px=np.zeros(2),
            hamming=0, decision_margin=50.0, captured_at_s=0.0,
        )

        # SEARCHING → TRACKING
        result = tracker.update([det], [], now=100.0)
        assert result.state == "TRACKING"

        # TRACKING → LOST (quá timeout)
        result = tracker.update([], [], now=101.0)
        assert result.state == "LOST"
        assert result.pose is None, "LOST phải trả pose=None"
        assert result.detection is None, "LOST phải trả detection=None"


# ---------------------------------------------------------------------------
# Display flags (kiểm tra overlay nhận đúng tham số)
# ---------------------------------------------------------------------------


class TestDisplayFlags:
    def test_draw_detections_accepts_flags(self) -> None:
        """draw_detections phải chấp nhận show_fps và show_latency."""
        import numpy as np

        from tunglam_apriltag.diagnostics.overlay import draw_detections

        frame = np.full((480, 640, 3), 128, dtype=np.uint8)
        # Không raise
        draw_detections(frame, [], fps=30.0, latency_ms=10.0, show_fps=False, show_latency=False)
        draw_detections(frame, [], fps=30.0, latency_ms=10.0, show_fps=True, show_latency=True)


# ---------------------------------------------------------------------------
# Calibration resolution lifecycle
# ---------------------------------------------------------------------------


class TestCalibrationLifecycle:
    def test_explicit_calibration_must_match_actual_camera_resolution(self, tmp_path) -> None:
        calib_path = tmp_path / "calibration.toml"
        calib_path.write_text(
            """
[profile]
width = 640
height = 480
reprojection_error = 0.20

[profile.camera_matrix]
fx = 600.0
fy = 600.0
cx = 320.0
cy = 240.0

[profile.dist_coeffs]
k1 = 0.0
k2 = 0.0
p1 = 0.0
p2 = 0.0
k3 = 0.0
""".strip(),
            encoding="utf-8",
        )
        config = AppConfig(
            pose_enabled=True,
            pose_calibration_path=str(calib_path),
        )

        profile = _load_calibration(config, frame_width=1280, frame_height=720)

        assert profile is None


# ---------------------------------------------------------------------------
# FrameResult observations
# ---------------------------------------------------------------------------


class TestFrameResultObservations:
    def test_observations_keep_duplicate_id_alignment(self) -> None:
        import numpy as np

        det1 = TagDetection(
            family="tag36h11",
            tag_id=0,
            corners_px=np.zeros((4, 2)),
            center_px=np.array([10.0, 10.0]),
            hamming=0,
            decision_margin=50.0,
            captured_at_s=0.0,
        )
        det2 = TagDetection(
            family="tag36h11",
            tag_id=0,
            corners_px=np.zeros((4, 2)),
            center_px=np.array([20.0, 20.0]),
            hamming=0,
            decision_margin=55.0,
            captured_at_s=0.0,
        )
        pose1 = TagPose("tag36h11", 0, np.array([0.0, 0.0, 1.0]), np.eye(3), None, 0.0)
        pose2 = TagPose("tag36h11", 0, np.array([0.0, 0.0, 2.0]), np.eye(3), None, 0.0)
        result = FrameResult(
            observations=[
                TagObservation(det1, raw_pose=pose1, pose=pose1),
                TagObservation(det2, raw_pose=pose2, pose=pose2),
            ],
            tracking=TrackingResult("TRACKING", det1, pose1, 0.0),
            fps=0.0,
            latency_ms=0.0,
        )

        assert result.detections == [det1, det2]
        assert result.poses == [pose1, pose2]
        assert result.poses[1].translation_m[2] == 2.0
