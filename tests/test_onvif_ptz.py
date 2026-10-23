from __future__ import annotations

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.onvif_ptz import (
    ACTION_CONTINUOUS_MOVE,
    ACTION_GET_CAPABILITIES,
    ACTION_GET_CONFIGURATION_OPTIONS,
    ACTION_GET_NODE,
    ACTION_GET_PRESETS,
    ACTION_GET_PROFILES,
    ACTION_GOTO_PRESET,
    ACTION_STOP,
    OnvifPtzController,
    _pin_xaddr,
    _soap_envelope,
)


def _camera(*, role: str = "live_monitor") -> CameraConfig:
    return CameraConfig(
        camera_id="live-a",
        label="Live A",
        zone="yard",
        source="rtsp://alice:secret-pass@10.20.30.40:554/stream1",
        role=role,
        ptz_enabled=(role == "live_monitor"),
    )


def test_service_xaddr_is_pinned_to_configured_camera_host():
    assert (
        _pin_xaddr("http://attacker.invalid:8899/onvif/ptz_service", "10.20.30.40")
        == "http://10.20.30.40:8899/onvif/ptz_service"
    )


def test_ws_security_envelope_contains_digest_not_plaintext_password():
    payload = _soap_envelope("<tds:GetCapabilities/>", "alice", "secret-pass")
    assert b"alice" in payload
    assert b"secret-pass" not in payload
    assert b"PasswordDigest" in payload


def test_discovery_and_move_are_bounded_and_never_follow_foreign_host():
    controller = OnvifPtzController()
    calls: list[tuple[str, str, str]] = []

    capabilities = b"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>
      <tt:Capabilities>
        <tt:Media><tt:XAddr>http://foreign.invalid:80/onvif/media_service</tt:XAddr></tt:Media>
        <tt:PTZ><tt:XAddr>http://foreign.invalid:80/onvif/ptz_service</tt:XAddr></tt:PTZ>
      </tt:Capabilities></s:Body></s:Envelope>"""
    profiles = b"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
      xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>
      <trt:GetProfilesResponse><trt:Profiles token="profile-1">
       <tt:PTZConfiguration token="ptz-config-1">
        <tt:NodeToken>node-1</tt:NodeToken>
       </tt:PTZConfiguration>
      </trt:Profiles></trt:GetProfilesResponse></s:Body></s:Envelope>"""
    options = b"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body><tt:Spaces>
      <tt:ContinuousPanTiltVelocitySpace/><tt:ContinuousZoomVelocitySpace/>
      </tt:Spaces></s:Body></s:Envelope>"""
    presets = b"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"
      xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>
      <tptz:GetPresetsResponse>
       <tptz:Preset token="preset-1"><tt:Name>Gate</tt:Name></tptz:Preset>
       <tptz:Preset token="preset-2"><tt:Name>Crane</tt:Name></tptz:Preset>
      </tptz:GetPresetsResponse></s:Body></s:Envelope>"""
    node = b"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"><s:Body>
      <tptz:PTZNode><tptz:HomeSupported>true</tptz:HomeSupported>
      <tptz:MaximumNumberOfPresets>8</tptz:MaximumNumberOfPresets></tptz:PTZNode>
      </s:Body></s:Envelope>"""

    def fake_soap(endpoint: str, action: str, body: str, username: str, password: str) -> bytes:
        assert username == "alice"
        assert password == "secret-pass"
        calls.append((endpoint, action, body))
        if action == ACTION_GET_CAPABILITIES:
            return capabilities
        if action == ACTION_GET_PROFILES:
            return profiles
        if action == ACTION_GET_CONFIGURATION_OPTIONS:
            return options
        if action == ACTION_GET_NODE:
            return node
        if action == ACTION_GET_PRESETS:
            return presets
        return b"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body/></s:Envelope>"""

    controller._soap = fake_soap  # type: ignore[method-assign]
    caps = controller.capabilities(_camera())
    assert caps.available
    assert caps.pan_tilt
    assert caps.zoom
    assert caps.home
    assert caps.presets

    controller.move(_camera(), pan=0.5, tilt=-0.25, zoom=0.0)
    move = next(call for call in calls if call[1] == ACTION_CONTINUOUS_MOVE)
    assert move[0].startswith("http://10.20.30.40")
    assert "foreign.invalid" not in move[0]
    assert "<tptz:Timeout>PT2S</tptz:Timeout>" in move[2]

    controller.stop(_camera())
    assert any(call[1] == ACTION_STOP for call in calls)

    listed = controller.presets(_camera())
    assert listed == [
        {"token": "preset-1", "name": "Gate"},
        {"token": "preset-2", "name": "Crane"},
    ]
    controller.goto_preset(_camera(), "preset-2")
    goto = next(call for call in calls if call[1] == ACTION_GOTO_PRESET)
    assert "<tptz:PresetToken>preset-2</tptz:PresetToken>" in goto[2]


def test_non_live_camera_is_fail_closed():
    controller = OnvifPtzController()
    caps = controller.capabilities(_camera(role="warehouse_vision"))
    assert not caps.available
    assert caps.reason == "camera_not_live_monitor"
