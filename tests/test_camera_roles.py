import pytest

from tunglam_apriltag.camera.config_persistence import (
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
)
from tunglam_apriltag.camera.models import (
    CAMERA_ROLE_LIVE_MONITOR,
    CAMERA_ROLE_WAREHOUSE_VISION,
)
from tunglam_apriltag.camera.transport import capture_fps_limit, recognition_transport_policy
from tunglam_apriltag.web.application import WebUiApplication


def _mapping(role=None):
    camera = {
        "id": "cam-role",
        "label": "Role camera",
        "zone": "test",
        "source": "rtsp://example.invalid/stream",
        "resolution_mode": "auto",
        "width": 3840,
        "height": 2160,
        "fps": 15,
        "enabled": True,
    }
    if role is not None:
        camera["role"] = role
    return {
        "warehouse": {
            "name": "Kho",
            "family": "tagStandard41h12",
            "rows": 1,
            "columns": 1,
            "start_tag_id": 0,
        },
        "cameras": [camera],
    }


def test_missing_role_defaults_to_warehouse_vision():
    camera = monitoring_config_from_mapping(_mapping()).cameras[0]
    assert camera.role == CAMERA_ROLE_WAREHOUSE_VISION
    assert camera.is_warehouse_vision
    assert not camera.is_live_monitor


def test_live_monitor_role_round_trips_and_rejects_detection_contract():
    cfg = monitoring_config_from_mapping(_mapping(CAMERA_ROLE_LIVE_MONITOR))
    camera = cfg.cameras[0]
    assert camera.is_live_monitor
    assert not camera.is_warehouse_vision
    assert not camera.accepts(1)
    assert not camera.detects(1)
    assert monitoring_config_to_mapping(cfg)["cameras"][0]["role"] == CAMERA_ROLE_LIVE_MONITOR


def test_live_monitor_uses_bgr_and_configured_fps():
    camera = monitoring_config_from_mapping(_mapping(CAMERA_ROLE_LIVE_MONITOR)).cameras[0]
    assert capture_fps_limit(camera) == 15
    policy = recognition_transport_policy(
        camera,
        environment={"APRILTAG_RECOGNITION_TRANSPORT": "gray8"},
    )
    assert policy.pixel_format == "bgr24"
    assert policy.reason == "live_monitor_shared_preview"


def test_invalid_camera_role_is_rejected():
    with pytest.raises(ValueError, match="camera.role"):
        monitoring_config_from_mapping(_mapping("unknown"))


def test_camera_role_is_visible_in_operator_status_projection():
    raw = {
        "cameras": [{
            "id": "cam-live",
            "label": "Live",
            "zone": "yard",
            "enabled": True,
            "role": "live_monitor",
            "recognition_enabled": False,
            "state": "online",
            "source": "rtsp://secret.invalid/stream",
        }],
        "warehouse": {},
    }
    projected = WebUiApplication.project_status(raw, include_diagnostics=False)
    camera = projected["cameras"][0]
    assert camera["role"] == "live_monitor"
    assert camera["recognition_enabled"] is False
    assert "source" not in camera
