"""Watchdog and restart policy tests with no physical camera dependency."""

from __future__ import annotations

import dataclasses
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from tunglam_apriltag.camera import health as camera_health
from tunglam_apriltag.camera import manager as monitoring
from tunglam_apriltag.camera.health import FrameHealth, runtime_state
from tunglam_apriltag.camera.models import CameraSnapshot, CameraWorkerHealth
from tunglam_apriltag.models import TagDetection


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


def test_frame_health_skips_fingerprint_when_frozen_detection_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_fingerprint(_frame: np.ndarray) -> np.ndarray:
        raise AssertionError("disabled frozen detection must not inspect frame pixels")

    monkeypatch.setattr(camera_health, "_fingerprint", unexpected_fingerprint)
    health = FrameHealth(difference_threshold=2.0, frozen_detection_enabled=False)
    frame = np.zeros((48, 64, 3), dtype=np.uint8)

    health.observe(frame, sequence=17, observed_at=10.0)
    health.observe(frame, sequence=18, observed_at=11.0)

    assert health.last_frame_at == 11.0
    assert health._last_sequence == 18
    assert health.last_content_change_at is None
    assert health._fingerprint is None


def test_manager_wires_frozen_detection_state_into_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_options: list[dict[str, object]] = []

    class FakeWorker(_LifecycleWorker):
        def __init__(self, config: object, *_: object, **options: object) -> None:
            worker_options.append(options)
            super().__init__(config)

    monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
    manager = monitoring.CameraMonitorManager(_config())
    manager.start()
    try:
        assert worker_options[0]["frozen_detection_enabled"] is False
    finally:
        manager.close()


def test_manager_applies_one_adaptive_plan_to_live_workers() -> None:
    class FakeWorker:
        def __init__(self) -> None:
            self.applied: list[tuple[object, object]] = []

        def snapshot(self) -> object:
            return SimpleNamespace(source_width=1920, source_height=1080)

        def performance(self) -> dict[str, object]:
            return {
                "effective_detector_threads": 1,
                "effective_quad_decimate": 1.0,
                "detector_latency_ms": None,
                "minimum_observed_tag_edge_px": None,
            }

        def apply_performance_plan(self, decision: object, plan: object) -> None:
            self.applied.append((decision, plan))

    manager = monitoring.CameraMonitorManager(_config())
    worker = FakeWorker()
    manager._workers = {"gate-a": worker}  # type: ignore[assignment]

    manager._apply_performance_plan()

    assert len(worker.applied) == 1
    decision, plan = worker.applied[0]
    assert decision.camera_id == "gate-a"
    assert plan.allocated_threads >= 1


def test_worker_performance_reports_rates_counters_and_ewma_latencies() -> None:
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=None,
        audit_callback=None,
    )
    frame = np.zeros((2, 3, 3), dtype=np.uint8)

    for captured_at in (10.0, 10.2, 10.4):
        worker._record_capture_performance(frame, captured_at)
    worker._record_skipped_frames(3)
    worker._record_stage_latencies(10.0, 5.0)
    worker._record_processed_performance(10.0, 30.0)
    worker._record_stage_latencies(20.0, 9.0)
    worker._record_processed_performance(10.25, 50.0)
    worker._record_processed_performance(10.5, 30.0)
    worker.add_preview_client(1)

    performance = worker.performance(now=10.5)

    expected_pipeline = {
        "capture_fps": 5.0,
        "processing_fps": 4.0,
        "detector_latency_ms": 12.0,
        "pipeline_latency_ms": 33.2,
        "jpeg_latency_ms": 5.8,
        "captured_frames": 3,
        "processed_frames": 3,
        "skipped_frames": 3,
        "frame_bytes": 18,
        "preview_clients": 1,
        "configured_fps": 5,
    }
    assert {key: performance[key] for key in expected_pipeline} == expected_pipeline
    assert performance["performance_mode"] == "auto"
    assert performance["effective_detector_threads"] == 1
    assert performance["effective_quad_decimate"] == 3.0
    assert performance["working_resolution"] == "1280x720"
    assert performance["adaptive_reason"] == "awaiting_manager_plan"

    worker.add_preview_client(-1)
    assert worker.performance(now=10.5)["jpeg_latency_ms"] is None


def test_worker_performance_restarts_rate_window_after_capture_outage() -> None:
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=None,
        audit_callback=None,
    )
    frame = np.zeros((2, 3, 3), dtype=np.uint8)
    for captured_at in (0.0, 0.2, 0.4):
        worker._record_capture_performance(frame, captured_at)
    assert worker.performance(now=0.4)["capture_fps"] == 5.0

    worker._record_capture_performance(frame, 10.6)
    assert worker.performance(now=10.6)["capture_fps"] == 0.0
    worker._record_capture_performance(frame, 10.8)
    worker._record_capture_performance(frame, 11.0)

    assert worker.performance(now=11.0)["capture_fps"] == 5.0
    assert worker.performance(now=11.0)["captured_frames"] == 6


@pytest.mark.parametrize(
    ("output_fps_capped", "capture_ticks", "published_markers", "skipped_frames"),
    [
        pytest.param(
            True,
            (10.0, 10.01, 10.02, 10.03),
            (0, 1, 2, 3),
            0,
            id="source-capped",
        ),
        pytest.param(
            False,
            tuple(10.0 + index / 5 for index in range(51)),
            tuple(range(51)),
            0,
            id="exact-configured-fps",
        ),
        pytest.param(
            False,
            (10.0,)
            + tuple(
                10.0 + index / 5 + (-0.01 if index % 2 else 0.01)
                for index in range(1, 51)
            ),
            tuple(range(51)),
            0,
            id="configured-fps-with-jitter",
        ),
        pytest.param(
            False,
            tuple(10.0 + index / 30 for index in range(301)),
            tuple(range(0, 301, 6)),
            250,
            id="fast-source-is-capped",
        ),
        pytest.param(
            False,
            tuple(10.0 + index / 2 for index in range(21)),
            tuple(range(21)),
            0,
            id="slow-source-keeps-every-frame",
        ),
    ],
)
def test_worker_capture_honors_source_fps_capability_without_sequence_gaps(
    monkeypatch: pytest.MonkeyPatch,
    output_fps_capped: bool,
    capture_ticks: tuple[float, ...],
    published_markers: tuple[int, ...],
    skipped_frames: int,
) -> None:
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=None,
        audit_callback=None,
    )
    published: list[tuple[int, int]] = []

    class FakeCamera:
        def __init__(self) -> None:
            self.output_fps_capped = output_fps_capped

        def __enter__(self) -> FakeCamera:
            return self

        def __exit__(self, *_: object) -> None:
            self.release()

        def __iter__(self):
            for marker in range(len(capture_ticks)):
                frame = np.zeros((2, 3, 3), dtype=np.uint8)
                frame[0, 0, 0] = marker // 256
                frame[0, 0, 1] = marker % 256
                yield frame, float(marker)
            worker._stop_event.set()

        def release(self) -> None:
            pass

    capture_clock = iter(capture_ticks)
    monkeypatch.setattr(
        monitoring,
        "make_camera_source",
        lambda *_args, **_kwargs: FakeCamera(),
    )
    monkeypatch.setattr(monitoring.time, "perf_counter", lambda: next(capture_clock))
    monkeypatch.setattr(
        worker._frame_health,
        "observe",
        lambda frame, sequence, _observed_at: published.append(
            (int(frame[0, 0, 0]) * 256 + int(frame[0, 0, 1]), sequence)
        ),
    )

    worker._capture_frames()

    assert tuple(marker for marker, _sequence in published) == published_markers
    assert tuple(sequence for _marker, sequence in published) == tuple(
        range(1, len(published_markers) + 1)
    )
    performance = worker.performance(now=capture_ticks[-1])
    assert performance["captured_frames"] == len(capture_ticks)
    assert performance["skipped_frames"] == skipped_frames


def test_worker_capture_resets_uncapped_source_deadline_after_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=None,
        audit_callback=None,
        reconnect_delay_s=0.0,
    )
    published: list[tuple[int, int]] = []

    class FakeCamera:
        output_fps_capped = False

        def __init__(self, marker: int, *, stop_after: bool) -> None:
            self._marker = marker
            self._stop_after = stop_after

        def __enter__(self) -> FakeCamera:
            return self

        def __exit__(self, *_: object) -> None:
            self.release()

        def __iter__(self):
            yield np.full((2, 3, 3), self._marker, dtype=np.uint8), float(
                self._marker
            )
            if self._stop_after:
                worker._stop_event.set()

        def release(self) -> None:
            pass

    cameras = iter(
        (
            FakeCamera(1, stop_after=False),
            FakeCamera(2, stop_after=True),
        )
    )
    capture_clock = iter((10.0, 10.01))
    monkeypatch.setattr(
        monitoring,
        "make_camera_source",
        lambda *_args, **_kwargs: next(cameras),
    )
    monkeypatch.setattr(monitoring.time, "perf_counter", lambda: next(capture_clock))
    monkeypatch.setattr(
        worker._frame_health,
        "observe",
        lambda frame, sequence, _observed_at: published.append(
            (int(frame[0, 0, 0]), sequence)
        ),
    )

    worker._capture_frames()

    assert published == [(1, 1), (2, 2)]
    performance = worker.performance(now=10.01)
    assert performance["captured_frames"] == 2
    assert performance["skipped_frames"] == 0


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


def test_detection_finishing_after_disconnect_cannot_publish_stale_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    detector_started = threading.Event()
    release_detector = threading.Event()
    callbacks: list[str] = []
    encode_calls = 0

    class BlockingDetector:
        def detect(self, _packet: object) -> list[TagDetection]:
            detector_started.set()
            assert release_detector.wait(timeout=1.0)
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=7,
                    corners_px=np.array(
                        [[1, 1], [11, 1], [11, 11], [1, 11]], dtype=float
                    ),
                    center_px=np.array([6, 6], dtype=float),
                    hamming=0,
                    decision_margin=80.0,
                    captured_at_s=1.0,
                )
            ]

    def unexpected_encode(*_args: object, **_kwargs: object) -> tuple[bool, np.ndarray]:
        nonlocal encode_calls
        encode_calls += 1
        return True, np.zeros(1, dtype=np.uint8)

    monkeypatch.setattr(monitoring.cv2, "imencode", unexpected_encode)
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=lambda *_: callbacks.append("presence"),
        audit_callback=lambda *_: callbacks.append("audit"),
        cycle_callback=lambda *_: callbacks.append("cycle"),
    )
    worker.add_preview_client(1)
    worker._preview_thread.start()
    generation = worker._begin_connection()
    results: list[CameraSnapshot | None] = []
    processing = threading.Thread(
        target=lambda: results.append(
            worker._process_one_frame(
                BlockingDetector(),
                np.zeros((20, 30, 3), dtype=np.uint8),
                1.0,
                1,
                1.0,
                1.0,
                connection_generation=generation,
            )
        )
    )
    processing.start()
    try:
        assert detector_started.wait(timeout=1.0)
        worker._report_camera_error(RuntimeError("stream disconnected"))
        release_detector.set()
        processing.join(timeout=1.0)

        assert not processing.is_alive()
        assert results == [None]
        assert callbacks == []
        assert encode_calls == 0
        assert not worker._handle_processing_error(
            ValueError("stale processing failure"),
            connection_generation=generation,
        )
        assert worker.snapshot().consecutive_processing_failures == 0
        snapshot = worker.snapshot()
        assert snapshot.state == "error"
        assert snapshot.jpeg is None
        assert snapshot.jpeg_sequence is None
        assert snapshot.debug_detections == ()
        assert snapshot.detected == ()
    finally:
        release_detector.set()
        worker.stop()
        worker.join(timeout=1.0)

    assert not worker._preview_thread.is_alive()


def test_disconnect_serializes_with_an_in_progress_detection_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    callback_started = threading.Event()
    release_callback = threading.Event()
    invalidation_started = threading.Event()
    callbacks: list[str] = []

    class ImmediateDetector:
        def detect(self, _packet: object) -> list[TagDetection]:
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=7,
                    corners_px=np.array(
                        [[1, 1], [11, 1], [11, 11], [1, 11]], dtype=float
                    ),
                    center_px=np.array([6, 6], dtype=float),
                    hamming=0,
                    decision_margin=80.0,
                    captured_at_s=1.0,
                )
            ]

    def blocking_presence(*_args: object) -> None:
        callbacks.append("presence")
        callback_started.set()
        assert release_callback.wait(timeout=1.0)

    worker = monitoring.CameraWorker(
        _config().cameras[0],
        event_cooldown_s=10.0,
        presence_callback=blocking_presence,
        audit_callback=lambda *_: callbacks.append("audit"),
        cycle_callback=lambda *_: callbacks.append("cycle"),
    )
    original_invalidate = worker._invalidate_connection

    def observed_invalidate() -> None:
        invalidation_started.set()
        original_invalidate()

    monkeypatch.setattr(worker, "_invalidate_connection", observed_invalidate)
    worker.add_preview_client(1)
    worker._preview_thread.start()
    generation = worker._begin_connection()
    processing = threading.Thread(
        target=worker._process_one_frame,
        args=(
            ImmediateDetector(),
            np.zeros((20, 30, 3), dtype=np.uint8),
            1.0,
            1,
            1.0,
            1.0,
        ),
        kwargs={"connection_generation": generation},
    )
    processing.start()
    assert callback_started.wait(timeout=1.0)
    disconnect = threading.Thread(
        target=worker._report_camera_error,
        args=(RuntimeError("stream disconnected"),),
    )
    disconnect.start()
    try:
        assert invalidation_started.wait(timeout=1.0)
        assert disconnect.is_alive()
        release_callback.set()
        processing.join(timeout=1.0)
        disconnect.join(timeout=1.0)

        assert not processing.is_alive()
        assert not disconnect.is_alive()
        assert callbacks == ["presence", "audit", "cycle"]
        snapshot = worker.snapshot()
        assert snapshot.state == "error"
        assert snapshot.jpeg is None
        assert snapshot.jpeg_sequence is None
        assert snapshot.debug_detections == ()
        assert snapshot.detected == ()
    finally:
        release_callback.set()
        worker.stop()
        processing.join(timeout=1.0)
        disconnect.join(timeout=1.0)
        worker.join(timeout=1.0)

    assert not worker._preview_thread.is_alive()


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


def test_restart_rechecks_preview_count_after_client_disconnects_during_join(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    join_started = threading.Event()
    allow_join = threading.Event()
    created: list[FakeWorker] = []

    class FakeWorker:
        def __init__(self, config: object, *_: object, **__: object) -> None:
            self.config = config
            self.preview_clients = 0
            self.started = False
            self.stopped = False
            created.append(self)

        def start(self) -> None:
            self.started = True

        def stop(self) -> None:
            self.stopped = True

        def join(self, timeout: float = 2.0) -> None:
            del timeout
            if self is created[0]:
                join_started.set()
                assert allow_join.wait(timeout=1.0)

        def add_preview_client(self, delta: int) -> None:
            self.preview_clients = max(0, self.preview_clients + delta)

    monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
    config = _config()
    manager = monitoring.CameraMonitorManager(config)
    old_worker = FakeWorker(config.cameras[0])
    manager._workers["gate-a"] = old_worker
    assert manager.add_preview_client("gate-a", 1)

    restart = threading.Thread(
        target=manager._restart_worker,
        args=("gate-a", old_worker),
    )
    restart.start()
    try:
        assert join_started.wait(timeout=1.0)
        assert "gate-a" not in manager._workers
        assert manager.add_preview_client("gate-a", -1)
        assert "gate-a" not in manager._preview_clients
    finally:
        allow_join.set()
        restart.join(timeout=1.0)

    assert not restart.is_alive()
    assert len(created) == 2
    replacement = created[-1]
    assert replacement.started
    assert replacement.preview_clients == 0


def test_restart_does_not_restore_camera_disabled_during_join(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    join_started = threading.Event()
    allow_join = threading.Event()
    created: list[FakeWorker] = []

    class FakeWorker:
        def __init__(self, config: object, *_: object, **__: object) -> None:
            self.config = config
            self.started = False
            self.stopped = False
            created.append(self)

        def start(self) -> None:
            self.started = True

        def stop(self) -> None:
            self.stopped = True

        def join(self, timeout: float = 2.0) -> None:
            del timeout
            if self is created[0]:
                join_started.set()
                assert allow_join.wait(timeout=1.0)

        def add_preview_client(self, _delta: int) -> None:
            pass

    monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
    config = _config()
    manager = monitoring.CameraMonitorManager(config)
    old_worker = FakeWorker(config.cameras[0])
    manager._workers["gate-a"] = old_worker

    restart = threading.Thread(
        target=manager._restart_worker,
        args=("gate-a", old_worker),
    )
    restart.start()
    try:
        assert join_started.wait(timeout=1.0)
        disabled_camera = dataclasses.replace(config.cameras[0], enabled=False)
        manager.replace_config(
            dataclasses.replace(config, cameras=(disabled_camera,)),
        )
    finally:
        allow_join.set()
        restart.join(timeout=1.0)
        manager.close()

    assert not restart.is_alive()
    assert old_worker.stopped
    assert len(created) == 1
    assert "gate-a" not in manager._workers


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
