"""Live-only camera editor schema: constrained writes and credential-free reads."""

from __future__ import annotations

from tunglam_apriltag.camera.config_persistence import (
    MonitoringConfig,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
)
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.runtime.role_scope import validate_camera_ownership

_EDITABLE = frozenset({
    "id", "label", "zone", "source", "resolution_mode", "width", "height",
    "fps", "enabled", "ptz_enabled", "onvif_port",
})
_PUBLIC = (
    "id", "label", "zone", "resolution_mode", "width", "height",
    "fps", "enabled", "ptz_enabled", "onvif_port",
)


def public_admin_camera(camera: CameraConfig) -> dict[str, object]:
    """Never expose source URLs, usernames, passwords or endpoint host hints."""
    values: dict[str, object] = {
        "id": camera.camera_id,
        "label": camera.label,
        "zone": camera.zone,
        "resolution_mode": camera.resolution_mode,
        "width": camera.width,
        "height": camera.height,
        "fps": camera.fps,
        "enabled": camera.enabled,
        "ptz_enabled": camera.ptz_enabled,
        "onvif_port": camera.onvif_port,
    }
    return {key: values[key] for key in _PUBLIC} | {"source_configured": bool(camera.source)}


def build_live_candidate(current: MonitoringConfig, cameras: object) -> MonitoringConfig:
    """Replace only Live camera entries; validate all changes before persistence.

    Unknown fields (including Warehouse/detector ownership) fail closed. The
    existing secret source is retained when not explicitly replaced.
    """
    validate_camera_ownership(current, "live_monitor")
    if not isinstance(cameras, list) or len(cameras) > 64:
        raise ValueError("Camera list must be an array of up to 64 entries")
    mapping = monitoring_config_to_mapping(current)
    existing = {row["id"]: row for row in mapping["cameras"]}
    seen: set[str] = set()
    edited: list[dict[str, object]] = []
    for item in cameras:
        if not isinstance(item, dict) or set(item) - _EDITABLE:
            raise ValueError("Unsupported Live camera settings")
        camera_id = item.get("id")
        if not isinstance(camera_id, str) or not camera_id or camera_id in seen:
            raise ValueError("Invalid or repeated Live camera ID")
        seen.add(camera_id)
        record: dict[str, object] = dict(existing.get(camera_id, {}))
        for key, value in item.items():
            if key == "source":
                if not isinstance(value, str):
                    raise ValueError("Invalid camera source")
                if value == "" and camera_id in existing:
                    continue
            record[key] = value
        if not record.get("source"):
            raise ValueError("New camera requires an RTSP source")
        record["role"] = "live_monitor"
        edited.append(record)
    mapping["cameras"] = edited
    candidate = monitoring_config_from_mapping(mapping)
    validate_camera_ownership(candidate, "live_monitor")
    return candidate
