"""Tests for Phase 1 — 2D AprilTag Detection.

Uses synthetic or fixture images; does NOT require a real camera.
"""

from __future__ import annotations

import numpy as np
import pytest

from tunglam_apriltag.camera import opencv_camera
from tunglam_apriltag.camera.opencv_camera import OpencvCamera
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.models import FramePacket

# ---------------------------------------------------------------------------
# Detector — synthetic frame (no tag present)
# ---------------------------------------------------------------------------


class TestDetectorNoTag:
    """Detector must handle frames with no tags gracefully."""

    def test_no_tag_returns_empty_list(self) -> None:
        detector = AprilTagDetector()
        frame = _blank_frame()
        packet = FramePacket(
            frame_bgr=frame,
            captured_at_s=123.0,
            sequence=1,
        )
        results = detector.detect(packet)
        assert results == []

    def test_detect_does_not_raise(self) -> None:
        detector = AprilTagDetector()
        frame = _blank_frame()
        packet = FramePacket(frame_bgr=frame, captured_at_s=0.0, sequence=1)
        detector.detect(packet)  # must not raise


# ---------------------------------------------------------------------------
# Detector — configuration
# ---------------------------------------------------------------------------


class TestDetectorConfig:
    def test_custom_family(self) -> None:
        detector = AprilTagDetector(family="tag36h11")
        assert detector.family == "tag36h11"

    def test_minimum_decision_margin_filters(self) -> None:
        """Very high threshold should still work — no crash on empty output."""
        detector = AprilTagDetector(minimum_decision_margin=999.0)
        packet = FramePacket(
            frame_bgr=_blank_frame(),
            captured_at_s=0.0,
            sequence=1,
        )
        results = detector.detect(packet)
        assert results == []


# ---------------------------------------------------------------------------
# FPS counter (from app)
# ---------------------------------------------------------------------------


class TestFpsCounter:
    def test_frame_count_increments(self) -> None:
        from tunglam_apriltag.app import _FpsCounter

        counter = _FpsCounter()
        assert counter.frame_count == 0
        counter.tick(1.0)
        assert counter.frame_count == 1
        counter.tick(2.0)
        assert counter.frame_count == 2

    def test_fps_after_multiple_ticks(self) -> None:
        from tunglam_apriltag.app import _FpsCounter

        counter = _FpsCounter()
        now = 0.0
        for _ in range(60):
            now += 1.0 / 30.0  # 30 FPS
            counter.tick(now)
        assert counter.frame_count == 60


# ---------------------------------------------------------------------------
# Camera — simulated frames
# ---------------------------------------------------------------------------


class TestCameraSimulated:
    """Camera adapter tests without real hardware."""

    def test_opencv_camera_rejects_unopened_read(self) -> None:
        cam = OpencvCamera()
        assert cam.actual_resolution is None
        with pytest.raises(RuntimeError, match="Camera not opened"):
            cam.read()

    def test_opencv_camera_context_manager(self) -> None:
        """Opening a non-existent camera should raise, not hang."""
        cam = OpencvCamera(index=9999)
        with pytest.raises(RuntimeError):
            cam.open()

    def test_failed_camera_open_releases_capture(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed initial connection must not leak the native capture handle."""

        class ClosedCapture:
            def __init__(self) -> None:
                self.released = False

            def set(self, *_: object) -> bool:
                return False

            def isOpened(self) -> bool:  # noqa: N802 - mirrors OpenCV API
                return False

            def release(self) -> None:
                self.released = True

        capture = ClosedCapture()
        monkeypatch.setattr(opencv_camera.cv2, "VideoCapture", lambda *_: capture)
        camera = OpencvCamera(index=9999)

        with pytest.raises(RuntimeError, match="Failed to open"):
            camera.open()

        assert capture.released

    def test_opencv_camera_iterator_retries_transient_read_failure(self) -> None:
        """A single failed read should not stop the capture iterator."""

        class FakeCapture:
            def __init__(self) -> None:
                self._reads = [
                    (False, None),
                    (True, _blank_frame()),
                    (False, None),
                    (False, None),
                ]

            def read(self):
                return self._reads.pop(0)

        cam = OpencvCamera(max_read_failures=2, read_retry_delay_s=0.0)
        cam._cap = FakeCapture()  # noqa: SLF101

        frame, ts = next(iter(cam))

        assert frame.shape == (480, 640, 3)
        assert ts > 0.0


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _blank_frame(height: int = 480, width: int = 640) -> np.ndarray:
    """Create a solid grey BGR frame (no tags)."""
    return np.full((height, width, 3), 128, dtype=np.uint8)
