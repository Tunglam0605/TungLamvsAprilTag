"""Backward compatibility for the retired, ineffective bit-match visibility threshold."""
from __future__ import annotations

import pytest

from tunglam_apriltag.camera.config_persistence import (
    load_monitoring_config,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)


def test_deprecated_visibility_threshold_parses_but_is_not_emitted(tmp_path) -> None:
    legacy = {
        "cameras": [{
            "id": "cam-a",
            "label": "Camera A",
            "zone": "Warehouse",
            "source": "rtsp://example.invalid/live",
            "enabled": False,
            "bit_match_visible_threshold": 0.57,
        }],
    }
    config = monitoring_config_from_mapping(legacy)
    assert config.cameras[0].bit_match_visible_threshold == pytest.approx(0.57)

    exported = monitoring_config_to_mapping(config)["cameras"][0]
    assert "bit_match_visible_threshold" not in exported

    target = tmp_path / "warehouse.toml"
    save_monitoring_config(target, config)
    assert "bit_match_visible_threshold" not in target.read_text(encoding="utf-8")
    assert load_monitoring_config(target).cameras[0].bit_match_visible_threshold == 0.5
