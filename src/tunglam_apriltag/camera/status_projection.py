"""Pure camera status payload projection, independent of worker lifecycle.

The manager owns worker locks and snapshot acquisition. This module only
formats an already acquired snapshot into the existing WebUI/API contract.
"""

from __future__ import annotations

from typing import Any

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.detection_diagnostics import camera_geometry_status
from tunglam_apriltag.camera.models import CameraConfig, CameraSnapshot, CameraWorkerHealth


def project_camera_status(
    config: MonitoringConfig,
    camera: CameraConfig,
    snapshot: CameraSnapshot,
    *,
    health: CameraWorkerHealth | None,
    performance: dict[str, Any],
    state: str,
    rescan_status: dict[str, Any],
) -> dict[str, Any]:
    """Build one compatible status dict without touching running workers.

    Callers are responsible for copying shared state under their own lock and
    selecting the authoritative runtime state before invoking this function.
    """
    assigned_views = tuple(
        view
        for slot in config.slots
        if slot.enabled
        for view in slot.views
        if view.camera_id == camera.camera_id
    )
    commissioned_views = sum(view.has_bit_match_reference for view in assigned_views)
    pending_views = sum(
        view.commissioning_status == "PENDING_VERIFICATION" for view in assigned_views
    )
    geometry = camera_geometry_status(snapshot.detected)
    return {
        "id": camera.camera_id,
        "label": camera.label,
        "zone": camera.zone,
        "enabled": camera.enabled,
        "role": camera.role,
        "recognition_enabled": camera.is_warehouse_vision,
        "draw_detections": camera.draw_detections,
        "debug_enabled": camera.debug_enabled,
        "tag_ids": list(camera.tag_ids),
        "configured_detection_mode": (
            camera.detector_mode if camera.is_warehouse_vision else "disabled"
        ),
        "assigned_slot_count": len(assigned_views),
        "commissioned_slot_count": commissioned_views,
        "pending_verification_slot_count": pending_views,
        "uncommissioned_slot_count": len(assigned_views) - commissioned_views,
        "reference_rescan": {
            "enabled": (
                camera.is_warehouse_vision and config.reference_rescan_interval_s > 0.0
            ),
            "interval_s": config.reference_rescan_interval_s,
            **rescan_status,
        },
        "state": state,
        "error": snapshot.error,
        "fps": round(snapshot.fps, 1),
        "source_width": snapshot.source_width,
        "source_height": snapshot.source_height,
        "source_resolution": (
            f"{snapshot.source_width or camera.width}x"
            f"{snapshot.source_height or camera.height}"
        ),
        "last_frame_at": snapshot.last_frame_at,
        "last_processed_frame_at": snapshot.last_processed_frame_at,
        "consecutive_processing_failures": snapshot.consecutive_processing_failures,
        "reconnect_count": health.reconnect_count if health is not None else 0,
        "capture_thread_alive": (
            health.capture_thread_alive if health is not None else False
        ),
        "processing_thread_alive": (
            health.processing_thread_alive if health is not None else False
        ),
        **performance,
        "detections": list(snapshot.detected),
        "geometry_status": geometry["status"],
        "geometry_alert_slots": geometry["slots"],
        "geometry_alerts": geometry["alerts"],
        "overlay": {
            "frame_width": snapshot.frame_width,
            "frame_height": snapshot.frame_height,
            "detections": list(snapshot.debug_detections),
        },
        "has_frame": snapshot.jpeg is not None,
    }
