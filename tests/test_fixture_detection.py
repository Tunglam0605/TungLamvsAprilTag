"""Detection tests using real fixture images.

These tests use a real photograph containing AprilTags (tag36h11)
from the official AprilRobotics test dataset.
"""

from __future__ import annotations

import os

import cv2
import pytest

from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.models import FramePacket


@pytest.fixture
def fixture_dir() -> str:
    return os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture
def test_image(fixture_dir: str):
    """Load the official AprilTag test image."""
    path = os.path.join(fixture_dir, "33369213973_9d9bb4cc96_c.jpg")
    img = cv2.imread(path, cv2.IMREAD_COLOR)
    if img is None:
        pytest.skip(f"Test image not found at {path}")
    return img


class TestDetectorFixtures:
    def test_detect_real_tags(self, test_image):
        """Detect multiple tag36h11 tags in a real photograph."""
        detector = AprilTagDetector(family="tag36h11")
        packet = FramePacket(frame_bgr=test_image, captured_at_s=0.0, sequence=1)
        results = detector.detect(packet)
        assert len(results) > 0, "Should detect at least one tag"

        for det in results:
            assert det.family == "tag36h11"
            assert det.tag_id == 0
            assert det.corners_px.shape == (4, 2)
            assert det.center_px.shape == (2,)
            assert det.decision_margin >= 0

    def test_detect_rejects_low_margin(self, test_image):
        """Very high threshold should filter out all detections."""
        detector = AprilTagDetector(family="tag36h11", minimum_decision_margin=999.0)
        packet = FramePacket(frame_bgr=test_image, captured_at_s=0.0, sequence=1)
        results = detector.detect(packet)
        assert len(results) == 0

    def test_tag_corners_are_valid(self, test_image):
        """Verify detected corners make sense (within image bounds)."""
        detector = AprilTagDetector(family="tag36h11")
        packet = FramePacket(frame_bgr=test_image, captured_at_s=0.0, sequence=1)
        results = detector.detect(packet)

        h, w = test_image.shape[:2]
        for det in results:
            for corner in det.corners_px:
                x, y = corner
                assert 0 <= x <= w
                assert 0 <= y <= h

    def test_detect_invalid_image_graceful(self):
        """Detector handles invalid images without crashing."""
        import numpy as np

        detector = AprilTagDetector()
        # All-white image should have no detections
        blank = FramePacket(
            frame_bgr=np.full((480, 640, 3), 255, dtype=np.uint8),
            captured_at_s=0.0,
            sequence=1,
        )
        results = detector.detect(blank)
        assert results == []
