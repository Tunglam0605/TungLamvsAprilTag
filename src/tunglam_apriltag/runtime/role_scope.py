"""Pure camera ownership projection; never opens streams or persists settings."""

from __future__ import annotations

import dataclasses
from typing import Literal

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.models import (
    CAMERA_ROLE_LIVE_MONITOR,
    CAMERA_ROLE_WAREHOUSE_VISION,
)
from tunglam_apriltag.output import OutputIntegrationConfig
from tunglam_apriltag.warehouse.models import WarehouseConfig

CameraRole = Literal["live_monitor", "warehouse_vision"]
_ROLES = frozenset((CAMERA_ROLE_LIVE_MONITOR, CAMERA_ROLE_WAREHOUSE_VISION))


def _require_role(role: str) -> None:
    if role not in _ROLES:
        raise ValueError(f"Invalid camera process role: {role!r}")


def _check_slot_ownership(config: MonitoringConfig, warehouse_ids: set[str]) -> None:
    for slot in config.slots:
        for view in slot.views:
            if view.camera_id not in warehouse_ids:
                raise ValueError(
                    f"Slot {slot.slot_id} references non-warehouse camera "
                    f"{view.camera_id!r}"
                )


def validate_camera_ownership(config: MonitoringConfig, role: str) -> None:
    """Reject mixed ownership before any application creates workers."""
    _require_role(role)
    ids: set[str] = set()
    for camera in config.cameras:
        if camera.camera_id in ids:
            raise ValueError(f"duplicate camera ID: {camera.camera_id}")
        ids.add(camera.camera_id)
        if camera.role != role:
            raise ValueError(
                f"Camera {camera.camera_id!r} belongs to {camera.role!r}, not {role!r}"
            )
    if role == CAMERA_ROLE_WAREHOUSE_VISION:
        _check_slot_ownership(config, ids)
    elif config.slots or config.warehouse.configured or config.integration.enabled:
        raise ValueError("Live monitor configuration must not own warehouse state")


def scope_monitoring_config(config: MonitoringConfig, role: CameraRole) -> MonitoringConfig:
    """Produce an immutable disjoint view, failing closed on unsafe slot mappings.

    This is a *runtime* partition of the legacy combined config. Saving a split
    config remains an explicit migration step; callers must not write this
    projection back over the original warehouse configuration.
    """
    _require_role(role)
    ids: set[str] = set()
    for camera in config.cameras:
        if camera.camera_id in ids:
            raise ValueError(f"duplicate camera ID: {camera.camera_id}")
        ids.add(camera.camera_id)
        if camera.role not in _ROLES:
            raise ValueError(f"Unknown camera role for {camera.camera_id!r}")

    warehouse_ids = {
        camera.camera_id
        for camera in config.cameras
        if camera.role == CAMERA_ROLE_WAREHOUSE_VISION
    }
    _check_slot_ownership(config, warehouse_ids)
    selected = tuple(camera for camera in config.cameras if camera.role == role)
    if role == CAMERA_ROLE_LIVE_MONITOR:
        scoped = dataclasses.replace(
            config,
            cameras=selected,
            slots=(),
            warehouse=WarehouseConfig(),
            integration=OutputIntegrationConfig(),
            reference_rescan_interval_s=0.0,
        )
    else:
        scoped = dataclasses.replace(config, cameras=selected)
    validate_camera_ownership(scoped, role)
    return scoped
