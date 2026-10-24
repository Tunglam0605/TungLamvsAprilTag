"""Characterization and seam tests for CameraMonitorManager decomposition."""

from __future__ import annotations

import time

import pytest

from tunglam_apriltag.camera import manager as monitoring
from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.models import CameraConfig, CameraSnapshot, CameraWorkerHealth


def _camera() -> CameraConfig:
    return CameraConfig(
        camera_id="gate-a",
        label="Cổng A",
        zone="Kho A",
        source="rtsp://user:secret@example.invalid/live",
        width=1280,
        height=720,
        role="live_monitor",
    )


def test_status_contract_keeps_runtime_health_and_redacts_connection_details() -> None:
    camera = _camera()
    manager = monitoring.CameraMonitorManager(MonitoringConfig(cameras=(camera,)))
    now = time.time()

    class WorkingCamera:
        def snapshot(self):
            return CameraSnapshot(
                b"jpeg", (), now, 13.26, "online", None,
                last_processed_frame_at=now, source_width=1920, source_height=1080,
            )

        def health(self):
            return CameraWorkerHealth(True, True, False, 7, None)

        def performance(self):
            return {"preview_clients": 2, "pipeline_latency_ms": 11.2}

    manager._workers[camera.camera_id] = WorkingCamera()
    item = manager.status()[0]

    assert item["id"] == "gate-a"
    assert item["role"] == "live_monitor"
    assert item["recognition_enabled"] is False
    assert item["state"] == "online"
    assert item["fps"] == 13.3
    assert item["source_resolution"] == "1920x1080"
    assert item["reconnect_count"] == 7
    assert item["capture_thread_alive"] is True
    assert item["processing_thread_alive"] is True
    assert item["has_frame"] is True
    assert item["preview_clients"] == 2
    assert item["pipeline_latency_ms"] == 11.2
    assert "secret" not in repr(item)
    assert "source" not in item


def test_status_projector_is_independent_of_worker_lifecycle() -> None:
    from tunglam_apriltag.camera.status_projection import project_camera_status

    camera = _camera()
    config = MonitoringConfig(cameras=(camera,))
    snapshot = CameraSnapshot(
        None, (), None, 0.0, "disabled", None,
        source_width=0, source_height=0,
    )
    result = project_camera_status(
        config, camera, snapshot,
        health=None,
        performance={"capture_fps": 0.0},
        state="disabled",
        rescan_status={},
    )

    assert result["state"] == "disabled"
    assert result["source_resolution"] == "1280x720"
    assert result["assigned_slot_count"] == 0
    assert result["reference_rescan"]["enabled"] is False
    assert result["has_frame"] is False
    assert result["capture_fps"] == 0.0


def test_worker_factory_applies_uniform_supervision_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    created = []

    class FakeWorker:
        def __init__(self, camera, *args, **kwargs):
            created.append((camera, args, kwargs))

    monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
    camera = _camera()
    config = MonitoringConfig(cameras=(camera,), camera_read_timeout_s=6.0)
    manager = monitoring.CameraMonitorManager(
        config, adaptive_reference_path=tmp_path / "adaptive.json"
    )
    manager._make_worker(
        camera, config, initial_reconnect_count=4, effective_detector_threads=2,
    )

    assert len(created) == 1
    constructed_camera, _, options = created[0]
    assert constructed_camera is camera
    assert options["read_timeout_s"] == 6.0
    assert options["initial_reconnect_count"] == 4
    assert options["effective_detector_threads"] == 2
    assert options["bit_match_targets"] == ()


@pytest.mark.parametrize("preview_requested", [False, True])
def test_bit_match_debug_projection_only_runs_with_preview_clients(
    monkeypatch: pytest.MonkeyPatch, preview_requested: bool,
) -> None:
    """Preview-only summaries must never burden an unattended 25-slot loop."""
    import threading
    from types import SimpleNamespace

    import numpy as np

    calls: list[object] = []
    queued: list[object] = []
    expected_snapshot = object()

    class Matcher:
        normalized_corners = ((0.0, 0.0),) * 4

        def match(self, frame, *, grayscale=None):
            return SimpleNamespace(alignment_searched=False)

    fake_worker = SimpleNamespace(
        config=_camera(),
        _verify_bit_match_geometry=lambda *args: None,
        _bit_match_targets=(
            SimpleNamespace(
                slot_id="R01C01",
                tag_id=4,
                matcher=Matcher(),
                geometry_guard=None,
                reference_status="ACTIVE",
            ),
        ),
        _record_bit_match_latencies=lambda *args: None,
        _has_preview_clients=lambda: preview_requested,
        _generation_lock=threading.RLock(),
        _connection_generation=1,
        _visibility_cycle_callback=None,
        _update_snapshot_for_generation=lambda *args, **kwargs: expected_snapshot,
        _frame_health=SimpleNamespace(last_content_change_at=None),
        _queue_preview_for_generation=lambda *args: queued.append(args),
    )
    monkeypatch.setattr(monitoring, "_bit_match_summary", lambda evidence: {"id": "R01C01"})

    def debug_summary(evidence, shape):
        calls.append((evidence, shape))
        return {"debug": "R01C01"}

    monkeypatch.setattr(monitoring, "_bit_match_debug_summary", debug_summary)
    result = monitoring.CameraWorker._process_bit_match_frame(
        fake_worker, None, np.zeros((20, 20), dtype=np.uint8),
        123.0, 124.0, 1, 15.0, 125.0, 1,
    )

    assert result is expected_snapshot
    assert len(calls) == (1 if preview_requested else 0)
    assert len(queued) == (1 if preview_requested else 0)


def test_manager_uses_background_adaptive_reference_writer_and_joins_on_close(tmp_path) -> None:
    manager = monitoring.CameraMonitorManager(
        monitoring.MonitoringConfig(cameras=()),
        adaptive_reference_path=tmp_path / "adaptive-references.json",
    )
    writer = manager._adaptive_reference_store._writer
    try:
        assert writer is not None
        assert writer.is_alive()
    finally:
        manager.close()
    assert not writer.is_alive()
