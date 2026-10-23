"""Warehouse process can suspend while keeping its WebUI and config usable."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tunglam_apriltag.camera.config_persistence import MonitoringConfig, save_monitoring_config
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.warehouse.models import WarehouseConfig
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine
from tunglam_apriltag.web.application import WarehouseRuntime, WebUiApplication


def test_warehouse_suspends_and_restarts_own_camera_workers(tmp_path) -> None:
    path = tmp_path / "config" / "warehouse.toml"
    save_monitoring_config(path, MonitoringConfig())
    app = WebUiApplication(
        path, "operator", camera_admin_token="admin", allowed_camera_role="warehouse_vision"
    )
    try:
        app.start()
        assert app._running
        app.suspend()
        assert not app._running
        app.start()
        assert app._running
        app.suspend()
        assert not app._running
    finally:
        app.close()


def test_warehouse_rejects_live_camera_when_saving_config(tmp_path) -> None:
    path = tmp_path / "config" / "warehouse.toml"
    camera = CameraConfig(camera_id="wh", label="WH", zone="A", source="rtsp://safe")
    save_monitoring_config(path, MonitoringConfig(cameras=(camera,)))
    app = WebUiApplication(
        path, "operator", camera_admin_token="admin", allowed_camera_role="warehouse_vision"
    )
    try:
        mapping = app.config()
        changed = dict(mapping)
        changed["cameras"] = [dict(mapping["cameras"][0], role="live_monitor")]
        with pytest.raises(ValueError):
            app.save_cameras(changed)
        assert app.manager.config.cameras == (camera,)
    finally:
        app.close()


def test_warehouse_rejects_mixed_config_at_boot(tmp_path) -> None:
    path = tmp_path / "config" / "warehouse.toml"
    camera = CameraConfig(
        camera_id="cam", label="Live", source="rtsp://safe", zone="A", role="live_monitor"
    )
    save_monitoring_config(path, replace(MonitoringConfig(), cameras=(camera,)))
    with pytest.raises(ValueError):
        WebUiApplication(
            path, "operator", camera_admin_token="admin", allowed_camera_role="warehouse_vision"
        )


def test_warehouse_engine_off_makes_slot_status_non_authoritative(tmp_path) -> None:
    path = tmp_path / "config" / "warehouse.toml"
    slot = SlotConfig(
        slot_id="S1", row=1, column=1, tag_id=0,
        views=(SlotCameraView(camera_id="wh"),),
    )
    camera = CameraConfig(
        camera_id="wh", label="Warehouse", zone="A", source="rtsp://safe", enabled=False
    )
    save_monitoring_config(
        path, MonitoringConfig(
            schema_version=2, cameras=(camera,), slots=(slot,),
            warehouse=WarehouseConfig(rows=1, columns=1),
        )
    )
    app = WebUiApplication(
        path, "operator", camera_admin_token="admin", allowed_camera_role="warehouse_vision"
    )
    try:
        registry = app.slot_registry
        app._warehouse_runtime = WarehouseRuntime(
            registry, SlotStateEngine(registry, initial_states={"S1": "EMPTY"})
        )
        assert app.status()["warehouse"]["matrix"] == [["UNKNOWN"]]
        detail = app.slot("S1")
        assert detail is not None
        assert detail["occupancy_state"] == "UNKNOWN"
        assert detail["reason"] == "engine_stopped"
    finally:
        app.close()
