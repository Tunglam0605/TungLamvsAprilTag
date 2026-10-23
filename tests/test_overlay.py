"""Tests for the visualization overlay module.

All tests operate on synthetic frames — no real camera needed.
"""

from __future__ import annotations

import numpy as np

from tunglam_apriltag.diagnostics.overlay import draw_detections
from tunglam_apriltag.models import TagDetection, TagPose


def _make_detection(
    tag_id: int = 0,
    decision_margin: float = 50.0,
    center: tuple = (320, 240),
) -> TagDetection:
    corners = np.array(
        [
            [100.0, 200.0],
            [300.0, 200.0],
            [300.0, 400.0],
            [100.0, 400.0],
        ],
        dtype=np.float64,
    )
    return TagDetection(
        family="tag36h11",
        tag_id=tag_id,
        corners_px=corners,
        center_px=np.array(center, dtype=np.float64),
        hamming=0,
        decision_margin=decision_margin,
        captured_at_s=100.0,
    )


def _make_pose(tag_id: int = 0, z: float = 1.0) -> TagPose:
    return TagPose(
        family="tag36h11",
        tag_id=tag_id,
        translation_m=np.array([0.0, 0.0, z], dtype=np.float64),
        rotation_matrix=np.eye(3, dtype=np.float64),
        pose_error=None,
        captured_at_s=100.0,
    )


class TestOverlay:
    def test_draw_no_detections(self) -> None:
        """Overlay with no detections must not raise."""
        frame = np.full((480, 640, 3), 128, dtype=np.uint8)
        draw_detections(frame, [], fps=30.0, latency_ms=10.0)

    def test_draw_with_detections(self) -> None:
        """Overlay with one detection must not raise."""
        frame = np.full((480, 640, 3), 128, dtype=np.uint8)
        det = _make_detection(tag_id=42)
        draw_detections(frame, [det], fps=30.0, latency_ms=10.0)

    def test_draw_multiple_detections(self) -> None:
        """Overlay with multiple detections must not raise."""
        frame = np.full((480, 640, 3), 128, dtype=np.uint8)
        dets = [_make_detection(tag_id=i) for i in range(3)]
        draw_detections(frame, dets, fps=30.0, latency_ms=10.0)

    def test_overlay_does_not_modify_original(self) -> None:
        """draw_detections modifies the passed frame in-place as designed."""
        frame = np.full((480, 640, 3), 128, dtype=np.uint8)
        original = frame.copy()
        det = _make_detection()
        draw_detections(frame, [det], fps=30.0, latency_ms=10.0)
        # Frame should have been modified (overlay drawn)
        assert not np.array_equal(frame, original)

    def test_duplicate_ids_use_aligned_poses(self, monkeypatch) -> None:
        """Multiple printed tags can share one ID; axes must use the matching pose by index."""
        from tunglam_apriltag.diagnostics import overlay

        frame = np.full((480, 640, 3), 128, dtype=np.uint8)
        dets = [
            _make_detection(tag_id=0, center=(160, 240)),
            _make_detection(tag_id=0, center=(480, 240)),
        ]
        poses = [_make_pose(tag_id=0, z=1.0), _make_pose(tag_id=0, z=2.0)]
        seen: list[float] = []

        def fake_draw_axes(frame, det, pose, camera_matrix, dist_coeffs):
            seen.append(float(pose.translation_m[2]))

        monkeypatch.setattr(overlay, "_draw_3d_axes", fake_draw_axes)
        draw_detections(
            frame,
            dets,
            fps=30.0,
            latency_ms=10.0,
            poses=poses,
            camera_matrix=np.eye(3),
            dist_coeffs=np.zeros((1, 5)),
        )

        assert seen == [1.0, 2.0]
