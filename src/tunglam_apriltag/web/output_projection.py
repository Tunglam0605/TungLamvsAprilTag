"""Pure warehouse and camera projections for the outbound FMS contracts."""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from typing import Any


def project_fms_status(
    runtime: Any,
    cameras: list[dict[str, Any]],
    pending_slot_ids: set[str],
    integration: Any,
    warehouse_name: str,
    *,
    sequence: int,
) -> dict[str, Any]:
    """Project stable slot states onto WAREHOUSE_STATUS_V1 without side effects."""
    state_code_by_name = {
        "EMPTY": "00",
        "OCCUPIED": "01",
        "UNKNOWN": "10",
        "FAULT": "11",
    }
    states: list[str] = []
    for slot in runtime.registry.slots:
        slot_state = runtime.engine.state(slot.slot_id)
        raw_state = (
            "UNKNOWN"
            if slot_state is None
            else getattr(slot_state.state, "value", str(slot_state.state))
        )
        # Candidate states are deliberately non-authoritative. Publishing a
        # previous stable value could make FMS act before confirmation ends.
        states.append(raw_state if raw_state in state_code_by_name else "UNKNOWN")
    state_bits = "".join(state_code_by_name[state] for state in states)
    misaligned_slots = _misaligned_slot_ids(cameras)
    diagnostic_states = [
        "MISALIGNED"
        if slot.slot_id in misaligned_slots
        else "PENDING_VERIFICATION"
        if slot.slot_id in pending_slot_ids
        else state
        for slot, state in zip(runtime.registry.slots, states)
    ]
    layout = "|".join(
        f"{index + 1}:{slot.slot_id}:{slot.row}:{slot.column}:{slot.tag_id}"
        for index, slot in enumerate(runtime.registry.slots)
    )
    layout_version = hashlib.sha256(layout.encode("utf-8")).hexdigest()[:12]
    return {
        "schema": "WAREHOUSE_STATUS_V1",
        "source_type": "vision",
        "company_id": integration.company_id,
        "site_id": integration.site_id,
        "warehouse_id": integration.warehouse_id,
        "warehouse_name": warehouse_name,
        "slot_count": len(states),
        "order": "left_to_right_top_to_bottom",
        "state_bits": state_bits,
        "states": states,
        "diagnostic_states": diagnostic_states,
        "occupied_count": states.count("OCCUPIED"),
        "empty_count": states.count("EMPTY"),
        "unknown_count": states.count("UNKNOWN"),
        "fault_count": states.count("FAULT"),
        "misaligned_count": diagnostic_states.count("MISALIGNED"),
        "pending_verification_count": diagnostic_states.count(
            "PENDING_VERIFICATION"
        ),
        "sequence": sequence,
        "layout_version": layout_version,
        "generated_at": _utc(),
    }


def project_fms_alerts(
    registry: Any,
    cameras: list[dict[str, Any]],
    pending_slot_ids: set[str],
    integration: Any,
    warehouse_name: str,
    *,
    sequence: int | None,
) -> dict[str, Any]:
    """Project camera and slot diagnostics onto WAREHOUSE_ALERTS_V1."""
    slot_by_id = {slot.slot_id: slot for slot in registry.slots}
    position_by_id = {
        slot.slot_id: index for index, slot in enumerate(registry.slots, start=1)
    }
    alerts: list[dict[str, Any]] = []
    camera_problem_details = {
        "error": ("CAMERA_RUNTIME_ERROR", "Camera gặp lỗi xử lý."),
        "stale": ("CAMERA_VIDEO_STALE", "Camera không còn cung cấp khung hình mới."),
        "frozen": ("CAMERA_VIDEO_FROZEN", "Hình ảnh camera đang bị đứng."),
        "processing_stale": (
            "CAMERA_PROCESSING_STALE",
            "Luồng xử lý nhận diện của camera không còn cập nhật.",
        ),
        "stopped": ("CAMERA_STOPPED", "Camera đã dừng ngoài dự kiến."),
        "offline": ("CAMERA_OFFLINE", "Không kết nối được camera."),
    }
    for camera in cameras:
        camera_id = str(camera.get("id") or "")
        camera_label = str(camera.get("label") or camera_id)
        state = str(camera.get("state") or "offline")
        if camera.get("enabled") and state in camera_problem_details:
            message_code, message = camera_problem_details[state]
            alerts.append(
                {
                    "type": "CAMERA_UNAVAILABLE",
                    "severity": "CRITICAL",
                    "status": "ACTIVE",
                    "camera_id": camera_id,
                    "camera_label": camera_label,
                    "camera_state": state.upper(),
                    "reason": state.upper(),
                    "message_code": message_code,
                    "message": message,
                }
            )
        for geometry in camera.get("geometry_alerts", []):
            if not isinstance(geometry, dict):
                continue
            geometry_status = str(geometry.get("status") or "SUSPECT")
            slot_id = str(geometry.get("slot_id") or "")
            slot = slot_by_id.get(slot_id)
            alert_type = (
                "SLOT_MISALIGNED"
                if geometry_status == "CHANGED"
                else "SLOT_GEOMETRY_SUSPECT"
            )
            alerts.append(
                {
                    "type": alert_type,
                    "severity": (
                        "CRITICAL" if geometry_status == "CHANGED" else "WARNING"
                    ),
                    "status": "ACTIVE",
                    "diagnostic_state": (
                        "MISALIGNED" if geometry_status == "CHANGED" else "SUSPECT"
                    ),
                    "camera_id": camera_id,
                    "camera_label": camera_label,
                    "slot_id": slot_id,
                    "slot_position": position_by_id.get(slot_id),
                    "tag_id": (
                        slot.tag_id if slot is not None else geometry.get("tag_id")
                    ),
                    "reason": geometry.get("reason"),
                    "center_shift_percent": geometry.get("center_shift_percent"),
                    "rotation_delta_deg": geometry.get("rotation_delta_deg"),
                    "scale_percent": geometry.get("scale_percent"),
                    "roi_coverage_percent": geometry.get("roi_coverage_percent"),
                    "message_code": "CHECK_CAMERA_OR_TAG_POSITION",
                    "message": "Cần kiểm tra vị trí camera hoặc mã tại ô kho.",
                }
            )
    for slot_id in sorted(pending_slot_ids):
        slot = slot_by_id.get(slot_id)
        alerts.append(
            {
                "type": "SLOT_COMMISSIONING_PENDING",
                "severity": "WARNING",
                "status": "ACTIVE",
                "diagnostic_state": "PENDING_VERIFICATION",
                "slot_id": slot_id,
                "slot_position": position_by_id.get(slot_id),
                "tag_id": slot.tag_id if slot is not None else None,
                "camera_ids": (
                    [view.camera_id for view in slot.views] if slot is not None else []
                ),
                "message_code": "WAIT_FOR_TAG_VERIFICATION",
                "message": "Tham chiếu thủ công đang chờ camera xác nhận mã thật.",
            }
        )
    return {
        "schema": "WAREHOUSE_ALERTS_V1",
        "source_type": "vision",
        "company_id": integration.company_id,
        "site_id": integration.site_id,
        "warehouse_id": integration.warehouse_id,
        "warehouse_name": warehouse_name,
        "overall_status": "ALERT" if alerts else "OK",
        "active_alert_count": len(alerts),
        "misaligned_slot_count": sum(
            alert["type"] == "SLOT_MISALIGNED" for alert in alerts
        ),
        "alerts": alerts,
        # Populated by the publisher only on an alert-to-recovery transition.
        "resolved_alert_count": 0,
        "resolved_alerts": [],
        "sequence": sequence,
        "generated_at": _utc(),
    }


def _misaligned_slot_ids(cameras: list[dict[str, Any]]) -> set[str]:
    """Return slots with confirmed geometry changes, never mere absence."""
    return {
        str(alert.get("slot_id"))
        for camera in cameras
        for alert in camera.get("geometry_alerts", [])
        if isinstance(alert, dict)
        and alert.get("status") == "CHANGED"
        and alert.get("slot_id")
    }


def _utc() -> str:
    """Return the outbound contract timestamp in canonical UTC form."""
    return datetime.fromtimestamp(time.time(), tz=timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )

