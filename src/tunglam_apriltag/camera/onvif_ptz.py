"""Minimal dependency-free ONVIF PTZ client for live-monitor cameras.

Credentials are inherited from the configured RTSP URI and never exposed by
the public capability model. Service XAddr values returned by a camera are
pinned back to that camera's configured host to avoid turning ONVIF discovery
into an SSRF primitive.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import math
import os
import threading
import time
from datetime import datetime, timezone
from html import escape
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import (
    HTTPBasicAuthHandler,
    HTTPDigestAuthHandler,
    HTTPPasswordMgrWithDefaultRealm,
    Request,
    build_opener,
)
from xml.etree import ElementTree as ET

from tunglam_apriltag.camera.models import CameraConfig

DEVICE_NS = "http://www.onvif.org/ver10/device/wsdl"
MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
PTZ_NS = "http://www.onvif.org/ver20/ptz/wsdl"
SCHEMA_NS = "http://www.onvif.org/ver10/schema"

ACTION_GET_CAPABILITIES = f"{DEVICE_NS}/GetCapabilities"
ACTION_GET_PROFILES = f"{MEDIA_NS}/GetProfiles"
ACTION_GET_CONFIGURATION_OPTIONS = f"{PTZ_NS}/GetConfigurationOptions"
ACTION_GET_NODE = f"{PTZ_NS}/GetNode"
ACTION_GET_PRESETS = f"{PTZ_NS}/GetPresets"
ACTION_GOTO_PRESET = f"{PTZ_NS}/GotoPreset"
ACTION_CONTINUOUS_MOVE = f"{PTZ_NS}/ContinuousMove"
ACTION_STOP = f"{PTZ_NS}/Stop"
ACTION_GOTO_HOME = f"{PTZ_NS}/GotoHomePosition"

DEFAULT_ONVIF_PORT = 80
DEFAULT_TIMEOUT_S = 2.5
CAPABILITY_CACHE_TTL_S = 30.0
NEGATIVE_CAPABILITY_CACHE_TTL_S = 5.0


class OnvifError(RuntimeError):
    """Base class for safe ONVIF failures."""


class OnvifUnavailableError(OnvifError):
    """Camera/service is unreachable or has no usable PTZ service."""


class OnvifAuthenticationError(OnvifError):
    """Camera rejected the configured credentials."""


@dataclasses.dataclass(frozen=True)
class PtzCapabilities:
    """Public capability contract; never contains credentials or service URLs."""

    available: bool
    pan_tilt: bool = False
    zoom: bool = False
    home: bool = False
    presets: bool = False
    reason: str | None = None

    def to_mapping(self) -> dict[str, bool | str | None]:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class _PtzSession:
    host: str
    username: str
    password: str
    media_xaddr: str
    ptz_xaddr: str
    profile_token: str
    configuration_token: str
    node_token: str | None
    capabilities: PtzCapabilities


@dataclasses.dataclass(frozen=True)
class _CachedSession:
    expires_at: float
    identity: tuple[str, int]
    session: _PtzSession | None
    capabilities: PtzCapabilities


class OnvifPtzController:
    """Discover and control ONVIF PTZ without coupling to warehouse detection."""

    def __init__(
        self,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        cache_ttl_s: float = CAPABILITY_CACHE_TTL_S,
        negative_cache_ttl_s: float = NEGATIVE_CAPABILITY_CACHE_TTL_S,
    ) -> None:
        self._timeout_s = max(0.5, min(float(timeout_s), 10.0))
        self._cache_ttl_s = max(1.0, min(float(cache_ttl_s), 300.0))
        self._negative_cache_ttl_s = max(1.0, min(float(negative_cache_ttl_s), 30.0))
        self._lock = threading.Lock()
        self._cache: dict[str, _CachedSession] = {}
        # Camera-local single-flight locks prevent concurrent browser clients
        # from overwhelming the same slow ONVIF service during discovery.
        self._discovery_locks: dict[str, threading.Lock] = {}

    def capabilities(self, camera: CameraConfig, *, refresh: bool = False) -> PtzCapabilities:
        """Return fail-closed PTZ support for one live-monitor camera."""
        if not camera.is_live_monitor:
            return PtzCapabilities(False, reason="camera_not_live_monitor")
        if not camera.ptz_enabled:
            return PtzCapabilities(False, reason="ptz_disabled")
        if not camera.enabled:
            return PtzCapabilities(False, reason="camera_disabled")

        with self._lock:
            discovery_lock = self._discovery_locks.setdefault(camera.camera_id, threading.Lock())
        # Re-read the cache after acquiring the camera-local lock. Otherwise,
        # N simultaneous viewers would all perform slow ONVIF discovery.
        with discovery_lock:
            now = time.monotonic()
            with self._lock:
                cached = self._cache.get(camera.camera_id)
                if (
                    not refresh
                    and cached is not None
                    and cached.expires_at > now
                    and cached.identity == (camera.source, camera.onvif_port)
                ):
                    return cached.capabilities

            try:
                session = self._discover(camera)
            except OnvifAuthenticationError:
                caps = PtzCapabilities(False, reason="onvif_authentication_failed")
                session = None
            except OnvifUnavailableError:
                caps = PtzCapabilities(False, reason="onvif_unavailable")
                session = None
            except OnvifError:
                caps = PtzCapabilities(False, reason="onvif_error")
                session = None
            else:
                caps = session.capabilities

            ttl = (
                self._negative_cache_ttl_s
                if caps.reason == "onvif_unavailable"
                else self._cache_ttl_s
            )
            with self._lock:
                self._cache[camera.camera_id] = _CachedSession(
                    expires_at=time.monotonic() + ttl,
                    identity=(camera.source, camera.onvif_port),
                    session=session,
                    capabilities=caps,
                )
            return caps

    def move(
        self,
        camera: CameraConfig,
        *,
        pan: float = 0.0,
        tilt: float = 0.0,
        zoom: float = 0.0,
    ) -> None:
        """Issue a bounded ContinuousMove. Timeout is a hard runaway guard."""
        session = self._require_session(camera)
        pan = _velocity(pan)
        tilt = _velocity(tilt)
        zoom = _velocity(zoom)
        if pan == tilt == zoom == 0.0:
            self.stop(camera)
            return
        if (pan or tilt) and not session.capabilities.pan_tilt:
            raise OnvifUnavailableError("Pan/tilt is not supported")
        if zoom and not session.capabilities.zoom:
            raise OnvifUnavailableError("Zoom is not supported")

        velocity_parts: list[str] = []
        if pan or tilt:
            velocity_parts.append(
                f'<tt:PanTilt x="{pan:.3f}" y="{tilt:.3f}" '
                'space="http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace"/>'
            )
        if zoom:
            velocity_parts.append(
                f'<tt:Zoom x="{zoom:.3f}" '
                'space="http://www.onvif.org/ver10/tptz/ZoomSpaces/VelocityGenericSpace"/>'
            )
        body = (
            "<tptz:ContinuousMove>"
            f"<tptz:ProfileToken>{escape(session.profile_token)}</tptz:ProfileToken>"
            "<tptz:Velocity>"
            + "".join(velocity_parts)
            + "</tptz:Velocity>"
            "<tptz:Timeout>PT2S</tptz:Timeout>"
            "</tptz:ContinuousMove>"
        )
        self._soap(
            session.ptz_xaddr,
            ACTION_CONTINUOUS_MOVE,
            body,
            session.username,
            session.password,
        )

    def stop(self, camera: CameraConfig) -> None:
        """Stop all PTZ axes for a live-monitor camera."""
        session = self._require_session(camera)
        body = (
            "<tptz:Stop>"
            f"<tptz:ProfileToken>{escape(session.profile_token)}</tptz:ProfileToken>"
            "<tptz:PanTilt>true</tptz:PanTilt>"
            "<tptz:Zoom>true</tptz:Zoom>"
            "</tptz:Stop>"
        )
        self._soap(
            session.ptz_xaddr,
            ACTION_STOP,
            body,
            session.username,
            session.password,
        )

    def presets(self, camera: CameraConfig) -> list[dict[str, str]]:
        """Return safe PTZ preset tokens/names from the camera."""
        session = self._require_session(camera)
        if not session.capabilities.presets:
            return []
        body = (
            "<tptz:GetPresets>"
            f"<tptz:ProfileToken>{escape(session.profile_token)}</tptz:ProfileToken>"
            "</tptz:GetPresets>"
        )
        xml = self._soap(
            session.ptz_xaddr,
            ACTION_GET_PRESETS,
            body,
            session.username,
            session.password,
        )
        return _preset_list(xml)

    def goto_preset(self, camera: CameraConfig, preset_token: object) -> None:
        """Move to one camera-defined preset after bounded token validation."""
        session = self._require_session(camera)
        token = _preset_token(preset_token)
        if not session.capabilities.presets:
            raise OnvifUnavailableError("Presets are not supported")
        known = {item["token"] for item in self.presets(camera)}
        if token not in known:
            raise ValueError("Unknown PTZ preset")
        body = (
            "<tptz:GotoPreset>"
            f"<tptz:ProfileToken>{escape(session.profile_token)}</tptz:ProfileToken>"
            f"<tptz:PresetToken>{escape(token)}</tptz:PresetToken>"
            "</tptz:GotoPreset>"
        )
        self._soap(
            session.ptz_xaddr,
            ACTION_GOTO_PRESET,
            body,
            session.username,
            session.password,
        )

    def goto_home(self, camera: CameraConfig) -> None:
        """Move to the camera-defined home position when supported."""
        session = self._require_session(camera)
        if not session.capabilities.home:
            raise OnvifUnavailableError("Home position is not supported")
        body = (
            "<tptz:GotoHomePosition>"
            f"<tptz:ProfileToken>{escape(session.profile_token)}</tptz:ProfileToken>"
            "</tptz:GotoHomePosition>"
        )
        self._soap(
            session.ptz_xaddr,
            ACTION_GOTO_HOME,
            body,
            session.username,
            session.password,
        )

    def invalidate(self, camera_id: str | None = None) -> None:
        with self._lock:
            if camera_id is None:
                self._cache.clear()
            else:
                self._cache.pop(camera_id, None)

    def _require_session(self, camera: CameraConfig) -> _PtzSession:
        if not camera.is_live_monitor:
            raise ValueError("PTZ is allowed only for live-monitor cameras")
        if not camera.enabled or not camera.ptz_enabled:
            raise ValueError("PTZ is disabled for this camera")
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(camera.camera_id)
            if (
                cached is not None
                and cached.expires_at > now
                and cached.identity == (camera.source, camera.onvif_port)
                and cached.session is not None
            ):
                return cached.session
        caps = self.capabilities(camera, refresh=True)
        with self._lock:
            cached = self._cache.get(camera.camera_id)
            session = (
                cached.session
                if cached is not None and cached.identity == (camera.source, camera.onvif_port)
                else None
            )
        if not caps.available or session is None:
            raise OnvifUnavailableError("PTZ is unavailable")
        return session

    def _discover(self, camera: CameraConfig) -> _PtzSession:
        host, username, password = _camera_identity(camera)
        device_xaddr = f"http://{_host_for_url(host)}:{camera.onvif_port}/onvif/device_service"
        capabilities_xml = self._soap(
            device_xaddr,
            ACTION_GET_CAPABILITIES,
            "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>",
            username,
            password,
        )
        media_raw = _xaddr_for(capabilities_xml, "Media")
        ptz_raw = _xaddr_for(capabilities_xml, "PTZ")
        if not media_raw or not ptz_raw:
            raise OnvifUnavailableError("Camera does not advertise Media/PTZ services")
        media_xaddr = _pin_xaddr(media_raw, host)
        ptz_xaddr = _pin_xaddr(ptz_raw, host)

        profiles_xml = self._soap(
            media_xaddr,
            ACTION_GET_PROFILES,
            "<trt:GetProfiles/>",
            username,
            password,
        )
        profile = _first_profile_with_ptz(profiles_xml)
        if profile is None:
            raise OnvifUnavailableError("No ONVIF media profile contains PTZ configuration")
        profile_token, configuration_token, node_token = profile

        options_body = (
            "<tptz:GetConfigurationOptions>"
            f"<tptz:ConfigurationToken>{escape(configuration_token)}</tptz:ConfigurationToken>"
            "</tptz:GetConfigurationOptions>"
        )
        options_xml = self._soap(
            ptz_xaddr,
            ACTION_GET_CONFIGURATION_OPTIONS,
            options_body,
            username,
            password,
        )
        pan_tilt = _contains_local_name(options_xml, "ContinuousPanTiltVelocitySpace")
        zoom = _contains_local_name(options_xml, "ContinuousZoomVelocitySpace")

        home = False
        presets = False
        if node_token:
            node_body = (
                "<tptz:GetNode>"
                f"<tptz:NodeToken>{escape(node_token)}</tptz:NodeToken>"
                "</tptz:GetNode>"
            )
            try:
                node_xml = self._soap(
                    ptz_xaddr,
                    ACTION_GET_NODE,
                    node_body,
                    username,
                    password,
                )
            except OnvifError:
                pass
            else:
                home = _bool_local_value(node_xml, "HomeSupported")
                maximum_presets = _int_local_value(node_xml, "MaximumNumberOfPresets")
                presets = maximum_presets > 0

        available = pan_tilt or zoom or home
        caps = PtzCapabilities(
            available=available,
            pan_tilt=pan_tilt,
            zoom=zoom,
            home=home,
            presets=presets,
            reason=None if available else "ptz_no_continuous_axes",
        )
        return _PtzSession(
            host=host,
            username=username,
            password=password,
            media_xaddr=media_xaddr,
            ptz_xaddr=ptz_xaddr,
            profile_token=profile_token,
            configuration_token=configuration_token,
            node_token=node_token,
            capabilities=caps,
        )

    def _soap(
        self,
        endpoint: str,
        action: str,
        body: str,
        username: str,
        password: str,
    ) -> bytes:
        payload = _soap_envelope(body, username, password)
        manager = HTTPPasswordMgrWithDefaultRealm()
        manager.add_password(None, endpoint, username, password)
        opener = build_opener(
            HTTPDigestAuthHandler(manager),
            HTTPBasicAuthHandler(manager),
        )
        request = Request(
            endpoint,
            data=payload,
            method="POST",
            headers={
                "Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"',
                "User-Agent": "AUBOT-Vision-ONVIF/1.0",
                "Connection": "close",
            },
        )
        try:
            with opener.open(request, timeout=self._timeout_s) as response:
                content = response.read(2 * 1024 * 1024)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise OnvifAuthenticationError("ONVIF authentication failed") from None
            if exc.code in {404, 405, 408, 500, 501, 502, 503, 504}:
                raise OnvifUnavailableError(f"ONVIF HTTP {exc.code}") from None
            raise OnvifError(f"ONVIF HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError):
            raise OnvifUnavailableError("ONVIF service unreachable") from None
        try:
            root = ET.fromstring(content)
        except ET.ParseError:
            raise OnvifError("Invalid ONVIF XML response") from None
        fault = next((item for item in root.iter() if _local_name(item.tag) == "Fault"), None)
        if fault is not None:
            reason = next(
                (
                    (item.text or "").strip()
                    for item in fault.iter()
                    if _local_name(item.tag) in {"Text", "Reason"}
                    and (item.text or "").strip()
                ),
                "ONVIF SOAP fault",
            )
            raise OnvifError(reason[:240])
        return content


def _preset_token(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("PTZ preset token must be text")
    token = value.strip()
    if not token or len(token) > 128 or any(ord(char) < 32 for char in token):
        raise ValueError("Invalid PTZ preset token")
    return token


def _preset_list(xml: bytes) -> list[dict[str, str]]:
    root = _parse(xml)
    result: list[dict[str, str]] = []
    for item in root.iter():
        if _local_name(item.tag) != "Preset":
            continue
        token = (item.attrib.get("token") or "").strip()
        if not token:
            continue
        name = next(
            (
                (child.text or "").strip()
                for child in item.iter()
                if _local_name(child.tag) == "Name" and (child.text or "").strip()
            ),
            token,
        )
        result.append({"token": token, "name": name[:120]})
    return result


def _camera_identity(camera: CameraConfig) -> tuple[str, str, str]:
    parsed = urlsplit(camera.source)
    if parsed.scheme.lower() != "rtsp" or not parsed.hostname:
        raise OnvifUnavailableError("Camera source has no usable RTSP host")
    if parsed.username is None or parsed.password is None:
        raise OnvifAuthenticationError("RTSP source does not contain ONVIF credentials")
    return parsed.hostname, unquote(parsed.username), unquote(parsed.password)


def _host_for_url(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def _pin_xaddr(value: str, expected_host: str) -> str:
    """Trust service path/port but never a camera-provided alternate host."""
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise OnvifUnavailableError("Unsupported ONVIF service scheme")
    if not parsed.path:
        raise OnvifUnavailableError("Invalid ONVIF service path")
    port = parsed.port
    netloc = _host_for_url(expected_host)
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path, parsed.query, ""))


def _soap_envelope(body: str, username: str, password: str) -> bytes:
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    digest = base64.b64encode(
        hashlib.sha1(nonce + created.encode("utf-8") + password.encode("utf-8")).digest()
    ).decode("ascii")
    nonce_b64 = base64.b64encode(nonce).decode("ascii")
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
 xmlns:tds="{DEVICE_NS}" xmlns:trt="{MEDIA_NS}" xmlns:tptz="{PTZ_NS}"
 xmlns:tt="{SCHEMA_NS}"
 xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
 xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">
 <s:Header>
  <wsse:Security s:mustUnderstand="1">
   <wsse:UsernameToken>
    <wsse:Username>{escape(username)}</wsse:Username>
    <wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest}</wsse:Password>
    <wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">{nonce_b64}</wsse:Nonce>
    <wsu:Created>{created}</wsu:Created>
   </wsse:UsernameToken>
  </wsse:Security>
 </s:Header>
 <s:Body>{body}</s:Body>
</s:Envelope>"""
    return xml.encode("utf-8")


def _velocity(value: float) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        raise ValueError("PTZ velocity must be numeric") from None
    if isinstance(value, bool) or not math.isfinite(numeric) or numeric < -1.0 or numeric > 1.0:
        raise ValueError("PTZ velocity must be between -1.0 and 1.0")
    return numeric


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse(xml: bytes) -> ET.Element:
    try:
        return ET.fromstring(xml)
    except ET.ParseError:
        raise OnvifError("Invalid ONVIF XML response") from None


def _xaddr_for(xml: bytes, service_name: str) -> str | None:
    root = _parse(xml)
    for item in root.iter():
        if _local_name(item.tag) != service_name:
            continue
        for child in item.iter():
            if _local_name(child.tag) == "XAddr" and (child.text or "").strip():
                return (child.text or "").strip()
    return None


def _first_profile_with_ptz(xml: bytes) -> tuple[str, str, str | None] | None:
    root = _parse(xml)
    for profile in root.iter():
        if _local_name(profile.tag) != "Profiles":
            continue
        profile_token = profile.attrib.get("token")
        if not profile_token:
            continue
        for child in profile.iter():
            if _local_name(child.tag) != "PTZConfiguration":
                continue
            configuration_token = child.attrib.get("token")
            if not configuration_token:
                continue
            node_token = next(
                (
                    (node.text or "").strip()
                    for node in child.iter()
                    if _local_name(node.tag) == "NodeToken" and (node.text or "").strip()
                ),
                None,
            )
            return profile_token, configuration_token, node_token
    return None


def _contains_local_name(xml: bytes, name: str) -> bool:
    root = _parse(xml)
    return any(_local_name(item.tag) == name for item in root.iter())


def _bool_local_value(xml: bytes, name: str) -> bool:
    root = _parse(xml)
    for item in root.iter():
        if _local_name(item.tag) == name:
            return (item.text or "").strip().lower() in {"1", "true", "yes"}
    return False


def _int_local_value(xml: bytes, name: str) -> int:
    root = _parse(xml)
    for item in root.iter():
        if _local_name(item.tag) != name:
            continue
        try:
            return int((item.text or "0").strip())
        except ValueError:
            return 0
    return 0

