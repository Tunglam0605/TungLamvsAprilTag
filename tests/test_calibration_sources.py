"""Diagnostic calibration tools use the shared camera-source selection."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from tunglam_apriltag.calibration import calibrate, find_focal


class _FakeCamera:
    def __init__(self) -> None:
        self.opened = False
        self.released = False

    def open(self) -> None:
        self.opened = True

    def read(self) -> tuple[np.ndarray, float]:
        return np.zeros((48, 64, 3), dtype=np.uint8), 0.0

    def release(self) -> None:
        self.released = True


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        camera_source="rtsp://example.invalid/stream1",
        camera_index=0,
        camera_width=640,
        camera_height=480,
        camera_fps=15,
        apriltag_family="tag36h11",
    )


def test_chessboard_calibration_uses_factory_and_releases_camera(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    camera = _FakeCamera()
    calls: list[object] = []
    monkeypatch.setattr(calibrate, "load_config", lambda _: _config())
    monkeypatch.setattr(
        calibrate,
        "make_camera_source",
        lambda source, **kwargs: calls.append((source, kwargs)) or camera,
    )
    monkeypatch.setattr(calibrate.cv2, "imshow", lambda *_: None)
    monkeypatch.setattr(calibrate.cv2, "waitKey", lambda _: ord("q"))
    monkeypatch.setattr(calibrate.cv2, "destroyWindow", lambda _: None)

    assert calibrate._capture_frames(None, (9, 6), 15) == []
    assert calls == [
        (
            "rtsp://example.invalid/stream1",
            {"width": 640, "height": 480, "fps": 15},
        )
    ]
    assert camera.opened
    assert camera.released


def test_focal_finder_uses_factory_and_releases_camera(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    camera = _FakeCamera()
    calls: list[object] = []

    class FakeDetector:
        def __init__(self, **_: object) -> None:
            pass

        def detect(self, _gray: np.ndarray) -> list[object]:
            return []

    monkeypatch.setattr(find_focal, "load_config", lambda _: _config())
    monkeypatch.setattr(
        find_focal,
        "make_camera_source",
        lambda source, **kwargs: calls.append((source, kwargs)) or camera,
    )
    monkeypatch.setattr(find_focal, "Detector", FakeDetector)
    monkeypatch.setattr(find_focal.cv2, "imshow", lambda *_: None)
    monkeypatch.setattr(find_focal.cv2, "waitKey", lambda _: ord("q"))
    monkeypatch.setattr(find_focal.cv2, "destroyWindow", lambda _: None)

    args = SimpleNamespace(
        tag_size_mm=50.0,
        distance_m=1.0,
        config=None,
        output="ignored.toml",
    )
    assert find_focal.run_focal_finder(args) == 1
    assert calls == [
        (
            "rtsp://example.invalid/stream1",
            {"width": 640, "height": 480, "fps": 15},
        )
    ]
    assert camera.opened
    assert camera.released
