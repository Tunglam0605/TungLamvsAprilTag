"""Config contract for opt-in adaptive empty shadow mode."""
from __future__ import annotations

import pytest

from tunglam_apriltag.camera.config_persistence import (
    load_monitoring_config,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)


def _camera_data() -> dict:
    return {
        "id": "gate-a",
        "label": "Gate A",
        "zone": "Warehouse",
        "source": "rtsp://example.invalid/live",
        "width": 1280,
        "height": 720,
        "fps": 5,
        "enabled": False,
        "detector_mode": "bit_match",
    }


def test_shadow_mode_round_trips_and_old_configs_default_to_assist(tmp_path) -> None:
    configured = monitoring_config_from_mapping({
        "cameras": [{**_camera_data(), "bit_match_adaptive_mode": "shadow"}],
    })
    assert configured.cameras[0].bit_match_adaptive_mode == "shadow"
    outgoing_camera = monitoring_config_to_mapping(configured)["cameras"][0]
    assert outgoing_camera["bit_match_adaptive_mode"] == "shadow"

    path = tmp_path / "warehouse.toml"
    save_monitoring_config(path, configured)
    assert load_monitoring_config(path).cameras[0].bit_match_adaptive_mode == "shadow"
    old_camera = monitoring_config_from_mapping({"cameras": [_camera_data()]}).cameras[0]
    assert old_camera.bit_match_adaptive_mode == "assist"


def test_shadow_mode_rejects_unknown_policy() -> None:
    with pytest.raises(ValueError, match="bit_match_adaptive_mode"):
        monitoring_config_from_mapping({
            "cameras": [{**_camera_data(), "bit_match_adaptive_mode": "unsafe"}],
        })
