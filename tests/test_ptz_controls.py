"""Opt-in, persistence and safe velocity contracts for live PTZ controls."""
from types import SimpleNamespace

import pytest

from tunglam_apriltag.camera.config_persistence import (
    MonitoringConfig, monitoring_config_from_mapping, monitoring_config_to_mapping,
    load_monitoring_config, save_monitoring_config,
)
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.onvif_ptz import (
    OnvifPtzController, OnvifUnavailableError, PtzCapabilities, _CachedSession, _velocity,
)
from tunglam_apriltag.web.application import WebUiApplication


def camera(**kwargs):
    return CameraConfig(camera_id="crane", label="Crane", zone="yard",
                        source="rtsp://alice:secret@10.20.30.40/stream", role="live_monitor",
                        **kwargs)


def test_ptz_is_opt_in_and_capabilities_do_not_contact_disabled_camera():
    c = camera()
    assert c.ptz_enabled is False
    assert OnvifPtzController().capabilities(c).to_mapping() == {
        "available": False, "pan_tilt": False, "zoom": False, "home": False,
        "presets": False, "reason": "ptz_disabled",
    }


def test_ptz_configuration_survives_json_and_toml_round_trip(tmp_path):
    cfg = MonitoringConfig(cameras=(camera(ptz_enabled=True, onvif_port=8899),))
    mapped = monitoring_config_to_mapping(cfg)
    restored = monitoring_config_from_mapping(mapped).cameras[0]
    assert restored.ptz_enabled is True
    assert restored.onvif_port == 8899
    path = tmp_path / "monitoring.toml"
    save_monitoring_config(path, cfg)
    assert load_monitoring_config(path).cameras[0] == restored


def test_ptz_cannot_be_enabled_on_warehouse_camera():
    mapped = monitoring_config_to_mapping(MonitoringConfig(cameras=(camera(),)))
    mapped["cameras"][0].update(role="warehouse_vision", ptz_enabled=True)
    with pytest.raises(ValueError, match="live.monitor"):
        monitoring_config_from_mapping(mapped)


@pytest.mark.parametrize("port", [0, 65536, True, "abc"])
def test_invalid_onvif_ports_are_rejected(port):
    mapped = monitoring_config_to_mapping(MonitoringConfig(cameras=(camera(),)))
    mapped["cameras"][0]["onvif_port"] = port
    with pytest.raises(ValueError, match="onvif_port"):
        monitoring_config_from_mapping(mapped)


def test_move_api_rejects_camera_without_ptz_opt_in():
    app = WebUiApplication.__new__(WebUiApplication)
    app.manager = SimpleNamespace(config=MonitoringConfig(cameras=(camera(),)))
    with pytest.raises(ValueError, match="PTZ.*disabled"):
        app._live_camera_for_ptz("crane")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), True])
def test_velocity_rejects_nonfinite_and_boolean_values(value):
    with pytest.raises(ValueError):
        _velocity(value)


def test_overlapping_discovery_cannot_use_session_from_another_configuration(monkeypatch):
    controller = OnvifPtzController()
    c = camera(ptz_enabled=True)
    caps = PtzCapabilities(True, pan_tilt=True)
    wrong_session = SimpleNamespace(host="10.20.30.99")

    def concurrent_refresh(_camera, *, refresh=False):
        controller._cache[c.camera_id] = _CachedSession(
            expires_at=float("inf"), identity=("rtsp://other-host/stream", 80),
            session=wrong_session, capabilities=caps,
        )
        return caps

    monkeypatch.setattr(controller, "capabilities", concurrent_refresh)
    with pytest.raises(OnvifUnavailableError):
        controller._require_session(c)
