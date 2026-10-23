"""Protect camera, slot, and MQTT ownership when processes are split."""

import dataclasses

import pytest

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.output import OutputIntegrationConfig
from tunglam_apriltag.runtime.role_scope import (
    scope_monitoring_config,
    validate_camera_ownership,
)
from tunglam_apriltag.warehouse.models import WarehouseConfig
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig


def sample_config() -> MonitoringConfig:
    """A realistic mixed-role input; the slot has exactly one warehouse voter."""
    warehouse_camera = CameraConfig("warehouse-1", "Kho A", "Kho", "rtsp://127.0.0.1/wh")
    live_camera = CameraConfig(
        "live-3", "Live 3", "Xuong", "rtsp://127.0.0.1/live",
        role="live_monitor", ptz_enabled=True,
    )
    slot = SlotConfig(
        slot_id="A01", row=1, column=1, tag_id=17,
        views=(SlotCameraView(camera_id="warehouse-1", roi_x=0.25, roi_width=0.5),),
    )
    return MonitoringConfig(
        port=8080,
        cameras=(warehouse_camera, live_camera),
        warehouse=WarehouseConfig(rows=1, columns=1, start_tag_id=17),
        slots=(slot,),
        integration=OutputIntegrationConfig(
            enabled=True, company_id="aubot", site_id="hn", warehouse_id="kho",
            mqtt_host="127.0.0.1",
        ),
    )


def test_live_scope_has_only_live_cameras_and_no_warehouse_side_effects() -> None:
    original = sample_config()
    result = scope_monitoring_config(original, "live_monitor")

    assert [camera.camera_id for camera in result.cameras] == ["live-3"]
    assert result.slots == ()
    assert result.warehouse.configured is False
    assert result.integration.enabled is False
    assert result.port == 8080
    assert original.slots[0].views[0].camera_id == "warehouse-1"
    validate_camera_ownership(result, "live_monitor")


def test_warehouse_scope_preserves_slot_roi_and_mqtt_and_removes_live() -> None:
    original = sample_config()
    result = scope_monitoring_config(original, "warehouse_vision")

    assert [camera.camera_id for camera in result.cameras] == ["warehouse-1"]
    assert result.slots == original.slots
    assert result.slots[0].views[0].roi_x == 0.25
    assert result.integration == original.integration
    assert result.warehouse.tag_ids() == (17,)
    validate_camera_ownership(result, "warehouse_vision")


@pytest.mark.parametrize("role", ["", "warehouse", "admin", "LIVE_MONITOR"])
def test_invalid_role_is_rejected(role: str) -> None:
    with pytest.raises(ValueError, match="role"):
        scope_monitoring_config(sample_config(), role)


def test_slot_assigned_to_live_camera_fails_closed() -> None:
    original = sample_config()
    bad_slot = dataclasses.replace(
        original.slots[0], views=(SlotCameraView(camera_id="live-3"),)
    )
    broken = dataclasses.replace(original, slots=(bad_slot,))
    with pytest.raises(ValueError, match="live-3"):
        scope_monitoring_config(broken, "warehouse_vision")


def test_duplicate_camera_ids_cannot_be_partitioned_silently() -> None:
    original = sample_config()
    duplicate = dataclasses.replace(original.cameras[1], camera_id="warehouse-1")
    broken = dataclasses.replace(original, cameras=(original.cameras[0], duplicate))
    with pytest.raises(ValueError, match="duplicate"):
        scope_monitoring_config(broken, "live_monitor")


def test_mismatched_camera_cannot_be_used_by_an_app() -> None:
    with pytest.raises(ValueError, match="live-3"):
        validate_camera_ownership(sample_config(), "warehouse_vision")
