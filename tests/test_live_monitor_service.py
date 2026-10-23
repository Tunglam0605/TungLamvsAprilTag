"""Live monitoring must never construct warehouse workers or output publishers."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.runtime.live_monitor import LiveMonitorService


def _config() -> MonitoringConfig:
    return MonitoringConfig(
        cameras=(
            CameraConfig(
                camera_id="live",
                label="Live Cam",
                zone="A",
                source="rtsp://safe",
                role="live_monitor",
                ptz_enabled=True,
            ),
            CameraConfig(
                camera_id="warehouse",
                label="Warehouse Cam",
                zone="B",
                source="rtsp://safe",
                role="warehouse_vision",
            ),
        )
    )


def test_live_service_scopes_workers_and_remains_stopped_until_enabled() -> None:
    manager = Mock()
    manager.status.return_value = [{"id": "live", "state": "streaming"}]
    service = LiveMonitorService(
        _config(), manager_factory=lambda config: _manager(config, manager)
    )
    assert service.status()["engine"]["state"] == "STOPPED"
    manager.start.assert_not_called()
    assert service.cameras() == [{"id": "live", "label": "Live Cam", "ptz_enabled": True}]
    service.start()
    manager.start.assert_called_once_with()
    service.stop()
    manager.close.assert_called_once_with()
    service.start()
    assert manager.start.call_count == 2


def _manager(config: MonitoringConfig, mock_manager: Mock) -> Mock:
    assert [camera.camera_id for camera in config.cameras] == ["live"]
    assert config.slots == ()
    assert not config.integration.enabled
    return mock_manager


def test_live_ptz_is_denied_when_engine_off_or_for_warehouse_camera() -> None:
    manager = Mock()
    ptz = Mock()
    service = LiveMonitorService(_config(), manager_factory=lambda _: manager, ptz=ptz)
    with pytest.raises(RuntimeError):
        service.ptz_move("live", pan=0.25, tilt=0.0, zoom=0.0)
    service.start()
    with pytest.raises(LookupError):
        service.ptz_move("warehouse", pan=0.25, tilt=0.0, zoom=0.0)
    service.ptz_move("live", pan=0.25, tilt=0.0, zoom=0.0)
    ptz.move.assert_called_once()
    service.stop()
    with pytest.raises(RuntimeError):
        service.ptz_move("live", pan=0.25, tilt=0.0, zoom=0.0)


def test_live_service_does_not_subscribe_when_stopped() -> None:
    manager = Mock()
    service = LiveMonitorService(_config(), manager_factory=lambda _: manager)
    assert not service.add_preview_client("live", 1)
    service.start()
    manager.add_preview_client.return_value = True
    assert service.add_preview_client("live", 1)
    assert service.add_preview_client("live", -1)
    service.stop()
    manager.add_preview_client.assert_any_call("live", 1, "high")


def test_engine_stop_brakes_any_camera_with_outstanding_ptz_move() -> None:
    manager = Mock()
    ptz = Mock()
    service = LiveMonitorService(_config(), manager_factory=lambda _: manager, ptz=ptz)
    service.start()
    service.ptz_move("live", pan=0.3, tilt=0.1, zoom=0)
    service.stop()
    ptz.stop.assert_called_once()
    manager.close.assert_called_once()
