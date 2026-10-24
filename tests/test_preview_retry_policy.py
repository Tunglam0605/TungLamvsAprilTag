"""An offline Live camera must not consume unlimited reconnect or log capacity."""
from __future__ import annotations

from tunglam_apriltag.camera.preview_capture import PreviewRetryPolicy


def test_preview_reconnect_delay_is_bounded_and_recovers_after_valid_frame() -> None:
    policy = PreviewRetryPolicy()
    delays = [policy.failed(float(i))[0] for i in range(9)]
    assert delays == [1, 2, 4, 8, 16, 16, 16, 16, 16]
    policy.recovered()
    assert policy.failed(50.0)[0] == 1


def test_preview_failure_warnings_are_throttled_until_recovery() -> None:
    policy = PreviewRetryPolicy()
    assert policy.failed(100.0)[1] is True
    assert policy.failed(102.0)[1] is False
    assert policy.failed(159.9)[1] is False
    assert policy.failed(160.0)[1] is True
    policy.recovered()
    assert policy.failed(161.0)[1] is True


def test_preview_factory_failure_does_not_kill_reconnect_supervisor(monkeypatch) -> None:
    import threading
    import time

    from tunglam_apriltag.camera.models import CameraConfig
    from tunglam_apriltag.camera.preview_capture import DemandColorPreviewCapture

    stopped = threading.Event()
    created = []

    class FakeSource:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.release()

        def __iter__(self):
            stopped.wait(1.0)
            return iter(())

        def release(self):
            pass

    def create(*_args, **_kwargs):
        created.append(True)
        if len(created) == 1:
            raise OSError("temporary source construction failure")
        return FakeSource()

    monkeypatch.setattr("tunglam_apriltag.camera.preview_capture.make_camera_source", create)
    capture = DemandColorPreviewCapture(
        CameraConfig(camera_id="cam-factory", label="Factory", zone="test", source="rtsp://camera.invalid"),
        stopped,
        lambda: True,
        lambda: (None, None),
        lambda _frame: None,
        read_timeout_s=0.2,
    )
    capture.start()
    try:
        deadline = time.monotonic() + 2.5
        while len(created) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(created) >= 2
    finally:
        stopped.set()
        capture.stop()
        capture.join(1.0)
