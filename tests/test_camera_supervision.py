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
from tunglam_apriltag.detection.geometry_guard import GeometryGuard
from tunglam_apriltag.detection.partial_tag_matcher import TagVisibilityResult
from tunglam_apriltag.detection.tag_reference import get_expected_pattern
from tunglam_apriltag.models import TagDetection


def test_bit_match_worker_processes_slot_views_without_apriltag_detector() -> None:
    emitted = []

    class FakeMatcher:
        normalized_corners = np.asarray(
            [[0.1, 0.3], [0.3, 0.3], [0.3, 0.1], [0.1, 0.1]], dtype=np.float32
        )

        def match(self, _frame: np.ndarray) -> TagVisibilityResult:
            return TagVisibilityResult(
                expected_tag_id=4,
                total_bits=41,
                readable_bits=32,
                matched_bits=31,
                mismatched_bits=1,
                unknown_bits=9,
                coverage_ratio=32 / 41,
                match_ratio=31 / 32,
                visibility_score=0.71,
                visible=True,
                matcher_latency_ms=0.2,
                adaptive_reference_ready=True,
                adaptive_reference_samples=7,
                empty_reference_similarity=0.981,
                visibility_source="adaptive_empty_reference",
            )

    camera = dataclasses.replace(_config().cameras[0], detector_mode="bit_match")
    target = monitoring._BitMatchTarget("A01", 4, FakeMatcher())
    worker = monitoring.CameraWorker(
        camera,
        None,
        bit_match_targets=(target,),
        visibility_cycle_callback=lambda *_args: emitted.append(_args),
    )

    snapshot = worker._process_one_frame(
        None,
        np.zeros((100, 200, 3), dtype=np.uint8),
        1.0,
        1,
        15.0,
        1.0,
        connection_generation=0,
    )

    assert snapshot is not None
    assert snapshot.detected[0]["slot_id"] == "A01"
    assert snapshot.detected[0]["tag_visibility_percent"] == 71.0
    assert snapshot.detected[0]["confidence_percent"] == 71.0
    assert snapshot.detected[0]["readable_percent"] == pytest.approx(78.0)
    assert snapshot.detected[0]["visibility_source"] == "adaptive_empty_reference"
    assert snapshot.detected[0]["adaptive_reference_ready"] is True
    assert snapshot.detected[0]["adaptive_reference_samples"] == 7
    assert snapshot.detected[0]["empty_reference_similarity"] == pytest.approx(98.1)
    assert emitted[0][1][0].result.visible
    assert worker.performance()["detection_mode"] == "bit_match"


def test_bit_match_without_reference_keeps_explicit_runtime_mode() -> None:
    config = _config()
    camera = dataclasses.replace(config.cameras[0], detector_mode="bit_match")
    config = dataclasses.replace(config, cameras=(camera,))

    targets = monitoring._bit_match_targets(config, camera)
    worker = monitoring.CameraWorker(camera, None, bit_match_targets=targets)

    assert targets == ()
    assert worker.performance()["detection_mode"] == "bit_match"


def test_geometry_alarm_never_changes_visible_bit_evidence() -> None:
    emitted = []

    class FakeMatcher:
        normalized_corners = np.asarray(
            [[0.1, 0.3], [0.3, 0.3], [0.3, 0.1], [0.1, 0.1]], dtype=np.float32
        )
        aligned_normalized_corners = tuple(tuple(point) for point in normalized_corners)

        def match(self, _frame: np.ndarray) -> TagVisibilityResult:
            return TagVisibilityResult(
                expected_tag_id=4,
                total_bits=36,
                readable_bits=30,
                matched_bits=24,
                mismatched_bits=1,
                unknown_bits=6,
                coverage_ratio=30 / 36,
                match_ratio=24 / 30,
                visibility_score=0.7,
                visible=True,
                matcher_latency_ms=0.2,
            )

    class FakeGeometryDetector:
        def detect(self, packet):
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=4,
                    corners_px=np.asarray(
                        [[80, 30], [120, 30], [120, 10], [80, 10]], dtype=np.float64
                    ),
                    center_px=np.asarray([100, 20], dtype=np.float64),
                    hamming=0,
                    decision_margin=80.0,
                    captured_at_s=packet.captured_at_s,
                )
            ]

    camera = dataclasses.replace(_config().cameras[0], detector_mode="bit_match")
    guard = GeometryGuard(
        ((0.1, 0.3), (0.3, 0.3), (0.3, 0.1), (0.1, 0.1)),
        (0.0, 0.0, 1.0, 1.0),
    )
    worker = monitoring.CameraWorker(
        camera,
        None,
        bit_match_targets=(monitoring._BitMatchTarget("A01", 4, FakeMatcher(), guard),),
        visibility_cycle_callback=lambda *_args: emitted.append(_args),
    )
    frame = np.zeros((100, 200, 3), dtype=np.uint8)

    snapshots = [
        worker._process_one_frame(
            FakeGeometryDetector(),
            frame,
            float(sequence),
            sequence,
            15.0,
            float(sequence) * 1.1,
            connection_generation=0,
        )
        for sequence in range(1, 4)
    ]

    assert snapshots[-1].detected[0]["geometry"]["status"] == "CHANGED"
    assert snapshots[-1].detected[0]["visible"] is True
    assert all(event[1][0].result.visible for event in emitted)


def test_geometry_detector_failure_is_diagnostic_only() -> None:
    class FakeMatcher:
        normalized_corners = np.asarray(
            [[0.1, 0.3], [0.3, 0.3], [0.3, 0.1], [0.1, 0.1]], dtype=np.float32
        )

        def match(self, _frame: np.ndarray) -> TagVisibilityResult:
            return TagVisibilityResult(
                4, 36, 30, 24, 1, 6, 30 / 36, 24 / 30, 0.7, True, 0.2
            )

    class FailingDetector:
        def detect(self, _packet):
            raise RuntimeError("diagnostic failure")

    camera = dataclasses.replace(_config().cameras[0], detector_mode="bit_match")
    guard = GeometryGuard(
        ((0.1, 0.3), (0.3, 0.3), (0.3, 0.1), (0.1, 0.1)),
        (0.0, 0.0, 1.0, 1.0),
    )
    worker = monitoring.CameraWorker(
        camera,
        None,
        bit_match_targets=(monitoring._BitMatchTarget("A01", 4, FakeMatcher(), guard),),
    )

    snapshot = worker._process_one_frame(
        FailingDetector(),
        np.zeros((100, 200, 3), dtype=np.uint8),
        1.0,
        1,
        15.0,
        1.0,
        connection_generation=0,
    )

    assert snapshot is not None
    assert snapshot.detected[0]["visible"] is True
    assert snapshot.detected[0]["geometry"]["observed_status"] == "UNVERIFIABLE"
    assert snapshot.consecutive_processing_failures == 0


def test_pending_manual_target_activates_only_after_stable_clean_geometry() -> None:
    emitted = []

    class FakeMatcher:
        normalized_corners = np.asarray(
            [[0.1, 0.3], [0.3, 0.3], [0.3, 0.1], [0.1, 0.1]], dtype=np.float32
        )

        def match(self, _frame: np.ndarray) -> TagVisibilityResult:
            return TagVisibilityResult(
                4, 41, 41, 41, 0, 0, 1.0, 1.0, 1.0, True, 0.1
            )

    class CleanGeometryDetector:
        def detect(self, packet):
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=4,
                    corners_px=np.asarray(
                        [[20, 30], [60, 30], [60, 10], [20, 10]], dtype=np.float64
                    ),
                    center_px=np.asarray([40, 20], dtype=np.float64),
                    hamming=0,
                    decision_margin=90.0,
                    captured_at_s=packet.captured_at_s,
                )
            ]

    camera = dataclasses.replace(_config().cameras[0], detector_mode="bit_match")
    guard = GeometryGuard(
        ((0.1, 0.3), (0.3, 0.3), (0.3, 0.1), (0.1, 0.1)),
        (0.0, 0.0, 1.0, 1.0),
    )
    target = monitoring._BitMatchTarget(
        "A01",
        4,
        FakeMatcher(),
        guard,
        "manual",
        "PENDING_VERIFICATION",
    )
    worker = monitoring.CameraWorker(
        camera,
        None,
        bit_match_targets=(target,),
        visibility_cycle_callback=lambda *_args: emitted.append(_args),
    )
    frame = np.zeros((100, 200, 3), dtype=np.uint8)

    for sequence in range(1, 6):
        worker._process_one_frame(
            CleanGeometryDetector(),
            frame,
            float(sequence),
            sequence,
            15.0,
            float(sequence) * 1.1,
            connection_generation=0,
        )

    assert emitted[0][1][0].commissioning_status == "PENDING_VERIFICATION"
    assert emitted[-1][1][0].commissioning_status == "RUNTIME_VERIFIED"
    assert emitted[-1][1][0].occupancy_eligible


def test_bit_match_uses_commissioned_views_and_skips_incomplete_assignments() -> None:
    pattern = get_expected_pattern("tagStandard41h12", 4)
    config = monitoring.monitoring_config_from_mapping(
        {
            "schema_version": 2,
            "warehouse": {
                "family": "tagStandard41h12",
                "rows": 1,
                "columns": 2,
                "start_tag_id": 4,
            },
            "cameras": [
                {
                    "id": "gate-a",
                    "source": "rtsp://example.invalid/stream1",
                    "detector_mode": "bit_match",
                }
            ],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [
                        {
                            "camera_id": "gate-a",
                            "roi_x": 0.1,
                            "roi_y": 0.1,
                            "roi_width": 0.2,
                            "roi_height": 0.2,
                            "reference_version": 1,
                            "reference_family": "tagStandard41h12",
                            "reference_tag_id": 4,
                            "reference_expected_bits": pattern.expected_bits,
                            "reference_corners": [
                                [0.12, 0.28],
                                [0.28, 0.28],
                                [0.28, 0.12],
                                [0.12, 0.12],
                            ],
                        }
                    ],
                },
                {
                    "id": "A02",
                    "row": 1,
                    "column": 2,
                    "tag_id": 5,
                    "views": [{"camera_id": "gate-a"}],
                },
            ],
        }
    )
    camera = config.cameras[0]

    targets = monitoring._bit_match_targets(config, camera)
    worker = monitoring.CameraWorker(camera, None, bit_match_targets=targets)

    assert [target.slot_id for target in targets] == ["A01"]
    assert worker.performance()["detection_mode"] == "bit_match"


def test_periodic_full_frame_rescan_confirms_and_proposes_same_id_relocation(
    monkeypatch,
) -> None:
    pattern = get_expected_pattern("tagStandard41h12", 4)
    config = monitoring.monitoring_config_from_mapping(
        {
            "schema_version": 2,
            "warehouse": {
                "family": "tagStandard41h12",
                "rows": 1,
                "columns": 1,
                "start_tag_id": 4,
            },
            "cameras": [{**_config_mapping(), "detector_mode": "bit_match"}],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [
                        {
                            "camera_id": "gate-a",
                            "roi_x": 0.05,
                            "roi_y": 0.05,
                            "roi_width": 0.25,
                            "roi_height": 0.35,
                            "reference_version": 1,
                            "reference_family": "tagStandard41h12",
                            "reference_tag_id": 4,
                            "reference_expected_bits": pattern.expected_bits,
                            "reference_corners": [
                                [0.10, 0.30],
                                [0.25, 0.30],
                                [0.25, 0.10],
                                [0.10, 0.10],
                            ],
                        }
                    ],
                }
            ],
        }
    )

    class FakeWorker:
        sequence = 0

        def source_frame(self, **_kwargs):
            self.sequence += 1
            return np.zeros((100, 200, 3), dtype=np.uint8), 1.0, self.sequence

    class FakeDetector:
        def __init__(self, **_kwargs):
            pass

        def detect(self, packet):
            jitter = (packet.sequence - 2) * 0.2
            corners = np.asarray(
                [[100, 70], [140, 70], [140, 45], [100, 45]], dtype=np.float64
            )
            corners[:, 0] += jitter
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=4,
                    corners_px=corners,
                    center_px=np.mean(corners, axis=0),
                    hamming=0,
                    decision_margin=90.0,
                    captured_at_s=1.0,
                )
            ]

        def close(self):
            pass

    monkeypatch.setattr(monitoring, "AprilTagDetector", FakeDetector)
    manager = monitoring.CameraMonitorManager(config)
    manager._workers["gate-a"] = FakeWorker()

    updates = manager.rescan_camera_references("gate-a", confirmation_samples=3)

    assert len(updates) == 1
    assert updates[0].slot_id == "A01"
    assert updates[0].tag_id == 4
    assert np.mean(np.asarray(updates[0].reference_corners), axis=0)[0] == pytest.approx(0.6)
    assert updates[0].roi.x > 0.35
    assert updates[0].evidence_jpeg is not None
    assert updates[0].evidence_jpeg.startswith(b"\xff\xd8")


def test_periodic_full_frame_rescan_keeps_reference_when_id_is_missing_or_ambiguous(
    monkeypatch,
) -> None:
    pattern = get_expected_pattern("tagStandard41h12", 4)
    config = monitoring.monitoring_config_from_mapping(
        {
            "schema_version": 2,
            "warehouse": {
                "family": "tagStandard41h12",
                "rows": 1,
                "columns": 1,
                "start_tag_id": 4,
            },
            "cameras": [{**_config_mapping(), "detector_mode": "bit_match"}],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [
                        {
                            "camera_id": "gate-a",
                            "reference_version": 1,
                            "reference_family": "tagStandard41h12",
                            "reference_tag_id": 4,
                            "reference_expected_bits": pattern.expected_bits,
                            "reference_corners": [
                                [0.10, 0.30],
                                [0.25, 0.30],
                                [0.25, 0.10],
                                [0.10, 0.10],
                            ],
                        }
                    ],
                }
            ],
        }
    )

    class FakeWorker:
        sequence = 0

        def source_frame(self, **_kwargs):
            self.sequence += 1
            return np.zeros((100, 200, 3), dtype=np.uint8), 1.0, self.sequence

    class MissingDetector:
        def __init__(self, **_kwargs):
            pass

        def detect(self, _packet):
            return []

        def close(self):
            pass

    monkeypatch.setattr(monitoring, "AprilTagDetector", MissingDetector)
    manager = monitoring.CameraMonitorManager(config)
    manager._workers["gate-a"] = FakeWorker()

    assert manager.rescan_camera_references("gate-a", confirmation_samples=3) == ()
    assert manager.config.slots[0].views[0].reference_corners == (
        (0.10, 0.30),
        (0.25, 0.30),
        (0.25, 0.10),
        (0.10, 0.10),
    )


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


def _config_mapping() -> dict[str, object]:
    return {
        "id": "gate-a",
        "source": "rtsp://example.invalid/stream1",
        "width": 1280,
        "height": 720,
        "fps": 5,
        "enabled": True,
    }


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
    assert (
        runtime_state(
            "online",
            97.0,
            stale_after_s=5.0,
            last_processed_frame_at=97.0,
            processing_stale_after_s=3.0,
            processing_thread_alive=True,
            now=100.5,
        )
        == "online"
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
        presence_callback=None,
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
        "capture_fps_sample": 5.0,
        "processing_fps_sample": 4.0,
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
        presence_callback=None,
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


def test_completed_fps_windows_are_smoothed_but_keep_the_raw_sample() -> None:
    started_at, intervals, stable, sample = monitoring.CameraWorker._advance_rate_window(
        0.0,
        4,
        10.0,
        10.0,
        0.8,
        1.0,
    )

    assert started_at == 1.0
    assert intervals == 0
    assert stable == pytest.approx(9.0)
    assert sample == pytest.approx(5.0)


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
        dataclasses.replace(_config().cameras[0], performance_mode="manual"),
        presence_callback=None,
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
        presence_callback=None,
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
        presence_callback=None,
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

    def unexpected_encode(*_args: object, **_kwargs: object) -> bytes:
        nonlocal encode_calls
        encode_calls += 1
        return b"unexpected"

    monkeypatch.setattr(monitoring, "encode_jpeg", unexpected_encode)
    worker = monitoring.CameraWorker(
        _config().cameras[0],
        presence_callback=lambda *_: callbacks.append("presence"),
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
        presence_callback=blocking_presence,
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
        assert callbacks == ["presence", "cycle"]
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


def test_restart_reuses_adaptive_reference_store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """A watchdog reconnect must retain persisted bit-match adaptive references."""
    config = _config()
    manager = monitoring.CameraMonitorManager(
        config, adaptive_reference_path=tmp_path / "adaptive-references.json"
    )
    passed_stores = []

    def observe_targets(configuration, camera, store=None):
        del configuration, camera
        passed_stores.append(store)
        return ()

    class ReplacementWorker:
        def __init__(self, camera, *args, **kwargs):
            del camera, args, kwargs

        def start(self):
            pass

    class OldWorker:
        def stop(self):
            pass

        def join(self):
            pass

    monkeypatch.setattr(monitoring, "_bit_match_targets", observe_targets)
    monkeypatch.setattr(monitoring, "CameraWorker", ReplacementWorker)
    old_worker = OldWorker()
    manager._workers["gate-a"] = old_worker

    manager._restart_worker("gate-a", old_worker)

    assert passed_stores == [manager._adaptive_reference_store]
    assert passed_stores[0] is not None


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
        initial_reconnect_count = int(__.get("initial_reconnect_count", 0))
        self._health = health or CameraWorkerHealth(
            True,
            True,
            False,
            initial_reconnect_count,
            None,
            time.monotonic(),
        )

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
    assert manager._workers["gate-a"].health().reconnect_count == 1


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


def test_bit_match_worker_shares_grayscale_and_records_breakdown_latencies() -> None:
    calls = []

    class SpyMatcher:
        normalized_corners = np.asarray(
            [[0.1, 0.3], [0.3, 0.3], [0.3, 0.1], [0.1, 0.1]], dtype=np.float32
        )

        def match(
            self, _frame: np.ndarray, *, grayscale: np.ndarray | None = None
        ) -> TagVisibilityResult:
            calls.append(grayscale)
            return TagVisibilityResult(
                expected_tag_id=4,
                total_bits=41,
                readable_bits=32,
                matched_bits=31,
                mismatched_bits=1,
                unknown_bits=9,
                coverage_ratio=32 / 41,
                match_ratio=31 / 32,
                visibility_score=0.71,
                visible=True,
                matcher_latency_ms=1.5,
                alignment_searched=True,
            )

    camera = dataclasses.replace(_config().cameras[0], detector_mode="bit_match")
    target = monitoring._BitMatchTarget("A01", 4, SpyMatcher())
    worker = monitoring.CameraWorker(
        camera,
        None,
        bit_match_targets=(target,),
    )

    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    snapshot = worker._process_one_frame(
        None,
        frame,
        1.0,
        1,
        15.0,
        1.0,
        connection_generation=0,
    )

    assert snapshot is not None
    assert len(calls) == 1
    assert calls[0] is not None
    assert calls[0].ndim == 2
    perf = worker.performance()
    assert "grayscale_latency_ms" in perf
    assert "bit_match_latency_ms" in perf
    assert "alignment_search_latency_ms" in perf
    assert perf["grayscale_latency_ms"] is not None
    assert perf["bit_match_latency_ms"] is not None

