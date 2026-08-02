"""Watchdog and restart policy tests with no physical camera dependency."""

from __future__ import annotations

import time

import numpy as np
import pytest

from tunglam_apriltag.camera import manager as monitoring
from tunglam_apriltag.camera.health import FrameHealth, runtime_state
from tunglam_apriltag.camera.models import CameraSnapshot, CameraWorkerHealth


def _config() -> monitoring.MonitoringConfig:
    return monitoring.monitoring_config_from_mapping(
        {
            "webui": {
                "camera_stale_after_s": 5.0,
                "camera_processing_stale_after_s": 3.0,
            },
            "cameras": [
                {
                    "id": "gate-a",
                    "source": "rtsp://example.invalid/stream1",
                    "width": 1280,
                    "height": 720,
                    "fps": 5,
                    "enabled": True,
                    "tag_ids": [4],
                }
            ],
        }
    )


def test_processing_watchdog_detects_stale_or_dead_processing() -> None:
    assert (
        runtime_state(
            "online",
            100.0,
            stale_after_s=5.0,
            last_processed_frame_at=95.0,
            processing_stale_after_s=3.0,
            now=101.0,
        )
        == "processing_stale"
    )
    assert (
        runtime_state(
            "online",
            100.0,
            stale_after_s=5.0,
            last_processed_frame_at=100.0,
            processing_stale_after_s=3.0,
            processing_thread_alive=False,
            now=101.0,
        )
        == "processing_stale"
    )


def test_frame_health_reset_discards_previous_connection_fingerprint() -> None:
    health = FrameHealth(difference_threshold=2.0)
    health.observe(np.zeros((20, 20, 3), dtype=np.uint8), sequence=1, observed_at=10.0)
    health.reset()

    assert health.last_frame_at is None
    assert health.last_content_change_at is None
    health.observe(np.zeros((20, 20, 3), dtype=np.uint8), sequence=1, observed_at=20.0)
    assert health.last_content_change_at == 20.0


def test_processing_failure_limit_requests_a_real_worker_restart() -> None:
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=None,
        audit_callback=None,
        processing_failure_limit=2,
    )

    worker._handle_processing_error(ValueError("first"))
    assert not worker.health().restart_requested
    worker._handle_processing_error(ValueError("second"))

    assert worker.health().restart_requested
    assert worker.snapshot().consecutive_processing_failures == 2


def test_manager_restarts_processing_stale_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[FakeWorker] = []

    class FakeWorker:
        def __init__(self, config: object, *_: object, **__: object) -> None:
            self.config = config
            self.started = False
            self.stopped = False
            self.joined = False
            self.preview_clients = 0
            self._snapshot = CameraSnapshot(
                None,
                (),
                time.time(),
                0.0,
                "online",
                None,
                last_processed_frame_at=time.time(),
            )
            created.append(self)

        def start(self) -> None:
            self.started = True

        def stop(self) -> None:
            self.stopped = True

        def join(self, timeout: float = 2.0) -> None:
            del timeout
            self.joined = True

        def add_preview_client(self, delta: int) -> None:
            self.preview_clients += delta

        def health(self) -> CameraWorkerHealth:
            return CameraWorkerHealth(
                capture_thread_alive=True,
                processing_thread_alive=False,
                restart_requested=False,
                reconnect_count=0,
                last_processing_error=None,
            )

        def snapshot(self) -> CameraSnapshot:
            return self._snapshot

    monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
    config = _config()
    manager = monitoring.CameraMonitorManager(config)
    old_worker = FakeWorker(config.cameras[0])
    manager._workers["gate-a"] = old_worker

    manager._restart_unhealthy_workers()

    assert old_worker.stopped
    assert old_worker.joined
    assert len(created) == 2
    assert manager._workers["gate-a"] is created[-1]
    assert created[-1].started


class _LifecycleWorker:
    def __init__(
        self,
        config: object,
        *_: object,
        snapshot: CameraSnapshot | None = None,
        health: CameraWorkerHealth | None = None,
        **__: object,
    ) -> None:
        self.config = config
        self.started = False
        self.stopped = False
        self.joined = False
        self.preview_clients = 0
        self._snapshot = snapshot or CameraSnapshot(None, (), None, 0.0, "starting", None)
        self._health = health or CameraWorkerHealth(True, True, False, 0, None, time.monotonic())

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def join(self, timeout: float = 2.0) -> None:
        del timeout
        self.joined = True

    def add_preview_client(self, delta: int) -> None:
        self.preview_clients += delta

    def health(self) -> CameraWorkerHealth:
        return self._health

    def snapshot(self) -> CameraSnapshot:
        return self._snapshot


def test_starting_worker_is_not_restarted_before_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(monitoring, "CameraWorker", _LifecycleWorker)
    config = _config()
    worker = _LifecycleWorker(
        config.cameras[0],
        health=CameraWorkerHealth(True, True, False, 0, None, time.monotonic()),
    )
    manager = monitoring.CameraMonitorManager(config)
    manager._workers["gate-a"] = worker

    manager._restart_unhealthy_workers()
    manager._restart_unhealthy_workers()

    assert manager._workers["gate-a"] is worker
    assert not worker.stopped


def test_starting_worker_restarts_after_grace_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(monitoring, "CameraWorker", _LifecycleWorker)
    config = _config()
    worker = _LifecycleWorker(
        config.cameras[0],
        health=CameraWorkerHealth(
            True, True, False, 0, None, time.monotonic() - config.camera_startup_grace_s - 0.1
        ),
    )
    manager = monitoring.CameraMonitorManager(config)
    manager._workers["gate-a"] = worker

    manager._restart_unhealthy_workers()

    assert worker.stopped
    assert manager._workers["gate-a"] is not worker


def test_health_transition_is_emitted_without_status_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(monitoring, "CameraWorker", _LifecycleWorker)
    config = _config()
    events: list[tuple[str | None, str]] = []
    worker = _LifecycleWorker(
        config.cameras[0],
        snapshot=CameraSnapshot(
            None,
            (),
            time.time(),
            0.0,
            "online",
            None,
            last_processed_frame_at=time.time(),
        ),
    )
    manager = monitoring.CameraMonitorManager(
        config,
        health_transition_callback=lambda _id, old, new, _reason, _at: events.append((old, new)),
    )
    manager._workers["gate-a"] = worker

    manager._restart_unhealthy_workers()
    manager.status()
    manager.status()
    worker._snapshot = CameraSnapshot(
        None,
        (),
        time.time() - 10.0,
        0.0,
        "online",
        None,
        last_processed_frame_at=time.time(),
    )
    manager._restart_unhealthy_workers()

    assert events == [(None, "online"), ("online", "stale")]
