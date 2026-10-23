"""Independent configuration files and service entrypoints."""

from __future__ import annotations

import pytest

from tunglam_apriltag.camera.config_persistence import (
    MonitoringConfig,
    load_monitoring_config,
    save_monitoring_config,
)
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.runtime.live_main import build_parser as live_parser
from tunglam_apriltag.runtime.split_config import split_config_files
from tunglam_apriltag.runtime.warehouse_main import build_parser as warehouse_parser


def test_two_entrypoints_have_distinct_ports_and_configs() -> None:
    live = live_parser().parse_args([])
    warehouse = warehouse_parser().parse_args([])
    assert (live.port, warehouse.port) == (8080, 8081)
    assert live.config != warehouse.config
    assert not live.auto_start and not warehouse.auto_start


def test_split_migration_preserves_existing_combined_config(tmp_path) -> None:
    source = tmp_path / "config" / "monitoring.toml"
    original = MonitoringConfig(
        cameras=(
            CameraConfig(
                camera_id="live", label="Live", source="rtsp://safe", zone="A", role="live_monitor"
            ),
            CameraConfig(camera_id="wh", label="WH", source="rtsp://safe", zone="B"),
        )
    )
    save_monitoring_config(source, original)
    before = source.read_bytes()
    dest = tmp_path / "staging"
    live_path, warehouse_path = split_config_files(source, dest)
    assert source.read_bytes() == before
    live = load_monitoring_config(live_path)
    warehouse = load_monitoring_config(warehouse_path)
    assert live.port == 8080
    assert warehouse.port == 8081
    assert [c.camera_id for c in live.cameras] == ["live"]
    assert [c.camera_id for c in warehouse.cameras] == ["wh"]
    assert not live.integration.enabled
    with pytest.raises(FileExistsError):
        split_config_files(source, dest)
