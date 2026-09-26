"""Demand-driven color preview must stay independent from recognition capture."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.preview_capture import DemandColorPreviewCapture


def _wait_for(predicate, timeout: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_color_source_opens_only_while_preview_has_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = False
    created: list[dict[str, object]] = []
    offered: list[np.ndarray] = []
    released = threading.Event()

    class FakeSource:
        def __enter__(self):
            return self

        def __exit__(self, *_exc: object) -> None:
            self.release()

        def __iter__(self):
            yield np.full((48, 64, 3), 80, dtype=np.uint8), 1.0
            released.wait(timeout=1.0)

        def release(self) -> None:
            released.set()

    def make_source(_source: object, **options: object) -> FakeSource:
        created.append(options)
        return FakeSource()

    monkeypatch.setattr(
        "tunglam_apriltag.camera.preview_capture.make_camera_source",
        make_source,
    )
    stopped = threading.Event()
    capture = DemandColorPreviewCapture(
        CameraConfig(
            camera_id="cam-a",
            label="Camera A",
            zone="Kho",
            source="rtsp://camera.invalid/stream1",
        ),
        stopped,
        lambda: active,
        lambda: (1920, 20.0),
        offered.append,
        read_timeout_s=1.0,
        fps_limit=60,
    )
    capture.start()
    try:
        time.sleep(0.05)
        assert created == []

        active = True
        capture.clients_changed(True)
        assert _wait_for(lambda: len(offered) == 1)
        assert created[0]["pixel_format"] == "bgr24"
        assert created[0]["fps"] == 20
        assert created[0]["maximum_width"] == 1920
        assert created[0]["prefer_cached_resolution"] is True
        assert created[0]["low_latency_start"] is True
        assert created[0]["thread_budget"] == 2

        active = False
        capture.clients_changed(False)
        assert released.wait(timeout=1.0)
    finally:
        stopped.set()
        capture.stop()
        capture.join(1.0)
