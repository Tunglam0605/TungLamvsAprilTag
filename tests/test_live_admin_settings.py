"""Contracts for Live camera administration without leaking RTSP credentials."""

from __future__ import annotations

import pytest

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.runtime.live_camera_settings import (
    build_live_candidate,
    public_admin_camera,
)


def live_config() -> MonitoringConfig:
    return MonitoringConfig(
        cameras=(
            CameraConfig(
                camera_id="cam-1", label="Camera 1", zone="live",
                source="rtsp://user:secret@10.2.3.4:554/stream",
                role="live_monitor", ptz_enabled=True,
                width=1280, height=720, resolution_mode="manual", fps=15,
            ),
        ),
    )


def test_admin_camera_projection_hides_connection_secrets():
    item = public_admin_camera(live_config().cameras[0])
    assert item["id"] == "cam-1"
    assert item["ptz_enabled"] is True
    assert item["source_configured"] is True
    assert "source" not in item
    assert "secret" not in repr(item)
    assert "10.2.3.4" not in repr(item)


def test_existing_camera_update_preserves_source_when_blank():
    current = live_config()
    candidate = build_live_candidate(
        current,
        [{"id": "cam-1", "label": "Camera đổi tên", "enabled": False, "source": ""}],
    )
    camera = candidate.cameras[0]
    assert camera.source == current.cameras[0].source
    assert camera.label == "Camera đổi tên"
    assert camera.enabled is False
    assert camera.role == "live_monitor"
    assert candidate.warehouse == current.warehouse
    assert candidate.slots == current.slots


def test_new_camera_requires_source_and_is_live_only():
    current = live_config()
    with pytest.raises(ValueError):
        build_live_candidate(current, [{"id": "new-cam", "label": "Mới"}])
    candidate = build_live_candidate(
        current,
        [{"id": "new-cam", "label": "Mới", "source": "rtsp://192.0.2.10/stream",
          "fps": 10, "width": 960, "height": 540, "resolution_mode": "manual"}],
    )
    assert len(candidate.cameras) == 1
    assert candidate.cameras[0].role == "live_monitor"
    assert candidate.cameras[0].fps == 10




class FakeManager:
    def __init__(self, config):
        self.config = config
        self.replacements = []
        self.fail_replace = False

    def replace_config(self, config, *, restart_workers=True):
        self.replacements.append((config, restart_workers))
        if self.fail_replace:
            raise RuntimeError("fake worker failure")
        self.config = config

    def start(self):
        pass

    def status(self):
        return []

    def close(self):
        pass


def test_live_service_admin_camera_save_persists_only_live_config(tmp_path):
    from tunglam_apriltag.camera.config_persistence import load_monitoring_config, save_monitoring_config
    from tunglam_apriltag.runtime.live_monitor import LiveMonitorService

    path = tmp_path / "live.toml"
    save_monitoring_config(path, live_config())
    service = LiveMonitorService(live_config(), manager_factory=FakeManager, config_path=path)
    result = service.save_admin_cameras(
        [{"id": "cam-1", "label": "Thay đổi", "enabled": False}], expected_revision=0
    )
    assert result["revision"] == 1
    assert service.manager.replacements[0][1] is False
    assert load_monitoring_config(path).cameras[0].enabled is False
    assert service.admin_cameras()["cameras"][0]["source_configured"] is True
    assert "source" not in service.admin_cameras()["cameras"][0]


def test_live_service_rejects_stale_revision_without_disk_mutation(tmp_path):
    from tunglam_apriltag.camera.config_persistence import save_monitoring_config
    from tunglam_apriltag.runtime.live_monitor import LiveMonitorService, LiveConfigConflict

    path = tmp_path / "live.toml"
    save_monitoring_config(path, live_config())
    service = LiveMonitorService(live_config(), manager_factory=FakeManager, config_path=path)
    before = path.read_bytes()
    with pytest.raises(LiveConfigConflict):
        service.save_admin_cameras([{"id": "cam-1", "enabled": False}], expected_revision=99)
    assert path.read_bytes() == before
    assert service.manager.replacements == []


def test_live_service_restores_file_after_manager_failure(tmp_path):
    from tunglam_apriltag.camera.config_persistence import load_monitoring_config, save_monitoring_config
    from tunglam_apriltag.runtime.live_monitor import LiveMonitorService

    path = tmp_path / "live.toml"
    save_monitoring_config(path, live_config())
    service = LiveMonitorService(live_config(), manager_factory=FakeManager, config_path=path)
    service.manager.fail_replace = True
    with pytest.raises(RuntimeError):
        service.save_admin_cameras([{"id": "cam-1", "enabled": False}], expected_revision=0)
    assert service.config.cameras[0].enabled is True
    assert load_monitoring_config(path).cameras[0].enabled is True
    assert service.admin_cameras()["revision"] == 0



def test_live_file_service_rejects_combined_warehouse_camera_ownership(tmp_path):
    from tunglam_apriltag.runtime.live_monitor import LiveMonitorService

    mixed = MonitoringConfig(cameras=live_config().cameras + (
        CameraConfig(
            camera_id="recognition", label="Warehouse", zone="warehouse",
            source="rtsp://192.0.2.5/stream", role="warehouse_vision",
        ),
    ))
    with pytest.raises(ValueError):
        LiveMonitorService(
            mixed, manager_factory=FakeManager, config_path=tmp_path / "unsafe.toml"
        )


def test_live_service_stops_pending_ptz_before_disabling_camera(tmp_path):
    from tunglam_apriltag.camera.config_persistence import save_monitoring_config
    from tunglam_apriltag.runtime.live_monitor import LiveMonitorService

    class RecordingPtz:
        def __init__(self):
            self.stopped = []

        def stop(self, camera):
            self.stopped.append(camera.camera_id)

    ptz = RecordingPtz()
    path = tmp_path / "live.toml"
    save_monitoring_config(path, live_config())
    service = LiveMonitorService(
        live_config(), manager_factory=FakeManager, config_path=path, ptz=ptz
    )
    service._ptz_moving.add("cam-1")
    service.save_admin_cameras([{"id": "cam-1", "enabled": False}], expected_revision=0)
    assert ptz.stopped == ["cam-1"]
    assert not service._ptz_moving

@pytest.mark.parametrize("cameras", [
    [{"id": "cam-1", "role": "warehouse_vision"}],
    [{"id": "cam-1", "tag_ids": [1]}],
    [{"id": "cam-1"}, {"id": "cam-1"}],
    {"id": "cam-1"},
    [{"id": "cam-1", "source": 5}],
    [{"id": "cam-1", "enabled": "true"}],
])
def test_admin_payload_rejects_unsafe_shapes(cameras):
    with pytest.raises(ValueError):
        build_live_candidate(live_config(), cameras)
