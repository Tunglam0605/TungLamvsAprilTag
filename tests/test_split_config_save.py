"""Saving warehouse config with engine OFF must not start RTSP workers."""

from unittest.mock import Mock

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.manager import CameraMonitorManager


def test_stopped_manager_configuration_update_keeps_workers_stopped() -> None:
    manager = CameraMonitorManager(MonitoringConfig())
    manager.start = Mock()
    candidate = MonitoringConfig(camera_read_timeout_s=4.0)
    manager.replace_config(candidate, restart_workers=False)
    assert manager.config == candidate
    manager.start.assert_not_called()
