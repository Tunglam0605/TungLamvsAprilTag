"""Stateless allow-list projections for operator-facing warehouse APIs.

The auth/session layer chooses the caller's role. These functions only
materialize the permitted payload fields and never inspect camera secrets.
"""

from __future__ import annotations

from typing import Any


def project_operator_config(mapping: dict[str, Any]) -> dict[str, Any]:
    """Return only operator-visible configuration fields."""
    # Operator pages need camera labels, stream display geometry, the
    # warehouse matrix and camera-to-slot assignments. They do not need
    # RTSP credentials, MQTT destinations, detector tuning, ROI geometry or
    # bit-reference material. Build an allow-list projection instead of
    # trying to remember every sensitive key that must be removed.
    return {
        "schema_version": mapping["schema_version"],
        "tag_families": mapping["tag_families"],
        "warehouse": mapping["warehouse"],
        "cameras": [
            {
                "id": camera["id"],
                "label": camera["label"],
                "zone": camera["zone"],
                "resolution_mode": camera["resolution_mode"],
                "width": camera["width"],
                "height": camera["height"],
                "fps": camera["fps"],
                "enabled": camera["enabled"],
                "role": camera["role"],
                "ptz_enabled": camera["ptz_enabled"],
            }
            for camera in mapping["cameras"]
        ],
        "slots": [
            {
                "id": slot["id"],
                "row": slot["row"],
                "column": slot["column"],
                "tag_id": slot["tag_id"],
                "enabled": slot["enabled"],
                "views": [
                    {"camera_id": view["camera_id"]}
                    for view in slot["views"]
                ],
            }
            for slot in mapping["slots"]
        ],
    }


def project_public_status(
    status: dict[str, Any],
    *,
    include_diagnostics: bool,
) -> dict[str, Any]:
    """Allow-list an operator snapshot while preserving the admin payload."""
    if include_diagnostics:
        return status

    safe_cameras: list[dict[str, Any]] = []
    camera_keys = (
        "id",
        "label",
        "zone",
        "enabled",
        "role",
        "recognition_enabled",
        "draw_detections",
        "state",
        "error",
        "fps",
        "source_width",
        "source_height",
        "source_resolution",
        "last_frame_at",
        "last_processed_frame_at",
        "reconnect_count",
        "capture_thread_alive",
        "processing_thread_alive",
        "geometry_status",
        "geometry_alert_slots",
        "has_frame",
    )
    overlay_detection_keys = (
        "id",
        "corners_px",
        "edge_px",
        "hamming",
        "visible",
        "tag_visibility_percent",
        "confidence_percent",
    )
    for camera in status.get("cameras", []):
        safe_camera = {
            key: camera[key]
            for key in camera_keys
            if key in camera
        }
        overlay = camera.get("overlay")
        if isinstance(overlay, dict):
            safe_detections = []
            for detection in overlay.get("detections", []):
                if not isinstance(detection, dict):
                    continue
                safe_detection = {
                    key: detection[key]
                    for key in overlay_detection_keys
                    if key in detection
                }
                geometry = detection.get("geometry")
                if isinstance(geometry, dict):
                    safe_detection["geometry"] = {
                        key: geometry[key]
                        for key in ("status", "current_corners")
                        if key in geometry
                    }
                safe_detections.append(safe_detection)
            safe_camera["overlay"] = {
                "frame_width": overlay.get("frame_width"),
                "frame_height": overlay.get("frame_height"),
                "detections": safe_detections,
            }
        safe_cameras.append(safe_camera)

    warehouse = status.get("warehouse", {})
    safe_warehouse = {
        key: warehouse[key]
        for key in (
            "generated_at",
            "rows",
            "columns",
            "matrix",
            "state_age_s",
            "view_health",
            "summary",
        )
        if key in warehouse
    }
    return {
        "version": status.get("version"),
        "cameras": safe_cameras,
        "warehouse": safe_warehouse,
    }
