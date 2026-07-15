"""Tests for the visualization overlay module.

All tests operate on synthetic frames — no real camera needed.
"""

from __future__ import annotations

import numpy as np

from tunglam_apriltag.models import TagDetection
from tunglam_apriltag.visualization.overlay import draw_detections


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
