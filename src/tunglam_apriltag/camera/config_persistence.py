"""Configuration models, TOML serialization and validation for monitoring settings."""

from __future__ import annotations

import dataclasses
import io
import logging
import os
import pathlib
import re
import tempfile
from collections.abc import Mapping
from typing import Any

import numpy as np

from tunglam_apriltag.camera.models import (
    CAMERA_ROLE_LIVE_MONITOR,
    CAMERA_ROLE_WAREHOUSE_VISION,
    CAMERA_ROLES,
    CameraConfig,
    ROIRegion,
)
from tunglam_apriltag.compat.toml import load as load_toml
from tunglam_apriltag.detection.families import (
    DEFAULT_TAG_FAMILY,
    tag_family_catalog,
    tag_family_info,
)
from tunglam_apriltag.output import (
    OutputIntegrationConfig,
    output_config_from_mapping,
    output_config_to_mapping,
    output_config_toml_lines,
    warehouse_topic_id,
)
from tunglam_apriltag.warehouse.models import (
    DEFAULT_WAREHOUSE_NAME,
    MAX_WAREHOUSE_GRID_CELLS,
    WarehouseCell,
    WarehouseConfig,
)
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry

CAMERA_RESOLUTION_PRESETS = (
    (960, 540),
    (1280, 720),
    (1920, 1080),
    (2304, 1296),  # 3 MP
    (2688, 1520),  # 4 MP
    (3840, 2160),  # 8 MP
)
CAMERA_FPS_PRESETS = (5, 10, 15)
AUTOMATIC_RESOLUTION = CAMERA_RESOLUTION_PRESETS[-1]
CAMERA_PERFORMANCE_MODES = ("auto", "manual")
CAMERA_DETECTOR_MODES = ("apriltag", "bit_match")
DEFAULT_DETECTOR_INITIAL_WIDTH = 1280
DEFAULT_MINIMUM_WORKING_TAG_EDGE_PX = 14.0
DEFAULT_REFERENCE_RESCAN_INTERVAL_S = 300.0
DEFAULT_REFERENCE_RESCAN_CONFIRMATION_SAMPLES = 3
CONFIG_BACKUP_COUNT = 5

_CAMERA_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
LOGGER = logging.getLogger(__name__)


class ConfigurationRecoveryError(RuntimeError):
    """Raised when a broken primary config has no valid recovery copy."""


@dataclasses.dataclass(frozen=True)
class ConfigLoadResult:
    """Validated startup config plus a redacted durability/recovery summary."""

    config: MonitoringConfig
    state: str
    source: str
    primary_error: str | None = None
    protection_error: str | None = None

    def status(self) -> dict[str, str | bool | None]:
        """Return safe diagnostics without paths, credentials or TOML content."""
        return {
            "state": self.state,
            "loaded_from": self.source,
            "recovered": self.state == "recovered",
            "primary_error": self.primary_error,
            "protection_error": self.protection_error,
        }


@dataclasses.dataclass(frozen=True)
class MonitoringConfig:
    """Persistent WebUI settings and all configured camera workers."""

    bind: str = "127.0.0.1"
    port: int = 8080
    presence_timeout_s: float = 3.0
    camera_stale_after_s: float = 5.0
    camera_startup_grace_s: float = 10.0
    camera_processing_stale_after_s: float = 3.0
    camera_read_timeout_s: float = 5.0
    camera_frozen_after_s: float = 0.0
    camera_frozen_difference_threshold: float = 2.0
    camera_processing_failure_limit: int = 3
    camera_processing_retry_delay_s: float = 0.05
    reference_rescan_interval_s: float = DEFAULT_REFERENCE_RESCAN_INTERVAL_S
    reference_rescan_confirmation_samples: int = DEFAULT_REFERENCE_RESCAN_CONFIRMATION_SAMPLES
    schema_version: int = 1
    cameras: tuple[CameraConfig, ...] = ()
    warehouse: WarehouseConfig = WarehouseConfig()
    slots: tuple[SlotConfig, ...] = ()
    integration: OutputIntegrationConfig = OutputIntegrationConfig()


def load_monitoring_config(path: pathlib.Path | str) -> MonitoringConfig:
    """Load a monitoring TOML file; a missing file represents an empty setup."""
    resolved = pathlib.Path(path).resolve()
    if not resolved.exists():
        return MonitoringConfig()
    with open(resolved, "rb") as fh:
        raw: dict[str, Any] = load_toml(fh)
    return monitoring_config_from_mapping(raw)


def load_monitoring_config_resilient(path: pathlib.Path | str) -> ConfigLoadResult:
    """Load the primary config or atomically recover the newest validated copy.

    A missing config with no recovery files remains a supported first-run empty
    setup. An existing but invalid config never silently becomes an empty setup:
    startup restores the last-known-good/backup copy or fails closed.
    """
    target = pathlib.Path(path).resolve()
    last_known_good = _last_known_good_path(target)
    primary_error: str | None = None

    if target.exists():
        try:
            config = _load_existing_config(target)
        except (OSError, TypeError, ValueError) as exc:
            primary_error = _safe_error(exc)
            LOGGER.error(
                "Primary monitoring configuration is invalid; attempting recovery: %s",
                primary_error,
            )
        else:
            protection_error = _protect_valid_primary(target, last_known_good)
            return ConfigLoadResult(
                config=config,
                state="ok" if protection_error is None else "degraded",
                source="primary",
                protection_error=protection_error,
            )

    candidates = (last_known_good, *_backup_paths(target))
    candidate_errors: list[str] = []
    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            _load_existing_config(candidate)
            recovered_bytes = candidate.read_bytes()
        except (OSError, TypeError, ValueError) as exc:
            candidate_errors.append(f"{_recovery_source(target, candidate)}: {_safe_error(exc)}")
            continue

        if target.exists():
            try:
                _atomic_write_bytes(_corrupt_path(target), target.read_bytes())
            except OSError as exc:
                # Preserving the broken input is useful diagnostics, but must
                # not prevent recovery from a known-good configuration.
                LOGGER.warning("Could not preserve invalid primary config: %s", exc)
        _atomic_write_bytes(target, recovered_bytes)
        config = _load_existing_config(target)
        protection_error = _protect_valid_primary(target, last_known_good)
        source = _recovery_source(target, candidate)
        LOGGER.warning("Recovered monitoring configuration from %s", source)
        return ConfigLoadResult(
            config=config,
            state="recovered",
            source=source,
            primary_error=primary_error or "primary configuration was missing",
            protection_error=protection_error,
        )

    if not target.exists() and primary_error is None:
        return ConfigLoadResult(
            config=MonitoringConfig(),
            state="first_run",
            source="defaults",
        )

    details = "; ".join(candidate_errors) if candidate_errors else "no recovery copy exists"
    raise ConfigurationRecoveryError(
        "Primary monitoring configuration is invalid and recovery failed: " + details
    )


def _load_existing_config(path: pathlib.Path) -> MonitoringConfig:
    """Strictly parse one existing config path."""
    with open(path, "rb") as handle:
        raw: dict[str, Any] = load_toml(handle)
    return monitoring_config_from_mapping(raw)


def _config_from_bytes(payload: bytes) -> MonitoringConfig:
    """Validate serialized TOML before it can replace a durable file."""
    raw: dict[str, Any] = load_toml(io.BytesIO(payload))
    return monitoring_config_from_mapping(raw)


def _last_known_good_path(target: pathlib.Path) -> pathlib.Path:
    return target.with_name(f"{target.name}.last-known-good")


def _backup_paths(target: pathlib.Path) -> tuple[pathlib.Path, ...]:
    return tuple(
        target.with_name(f"{target.name}.backup.{index}")
        for index in range(1, CONFIG_BACKUP_COUNT + 1)
    )


def _corrupt_path(target: pathlib.Path) -> pathlib.Path:
    return target.with_name(f"{target.name}.corrupt")


def _recovery_source(target: pathlib.Path, candidate: pathlib.Path) -> str:
    if candidate == _last_known_good_path(target):
        return "last-known-good"
    return candidate.name.removeprefix(f"{target.name}.")


def _safe_error(exc: BaseException) -> str:
    """Describe validation failures without including file content or secrets."""
    return f"{type(exc).__name__}: {exc}"


def _protect_valid_primary(
    target: pathlib.Path,
    last_known_good: pathlib.Path,
) -> str | None:
    """Refresh last-known-good; availability wins if protection storage fails."""
    try:
        payload = target.read_bytes()
        _config_from_bytes(payload)
        if not last_known_good.exists() or last_known_good.read_bytes() != payload:
            _atomic_write_bytes(last_known_good, payload)
        return None
    except (OSError, TypeError, ValueError) as exc:
        error = _safe_error(exc)
        LOGGER.error("Monitoring configuration is valid but backup protection failed: %s", error)
        return error


def monitoring_config_from_mapping(raw: Mapping[str, Any]) -> MonitoringConfig:
    """Validate TOML/API input and convert it to immutable runtime settings."""
    if not isinstance(raw, Mapping):
        raise ValueError("Monitoring configuration must be an object")

    webui = raw.get("webui", {})
    if not isinstance(webui, Mapping):
        raise ValueError("[webui] must be a table")
    bind = _string(webui.get("bind", "127.0.0.1"), "webui.bind", max_length=255)
    port = _integer(webui.get("port", 8080), "webui.port", minimum=1, maximum=65535)
    presence_timeout_s = _number(
        webui.get("presence_timeout_s", raw.get("presence_timeout_s", 3.0)),
        "presence_timeout_s",
        minimum=0.1,
        maximum=3600.0,
    )
    camera_stale_after_s = _number(
        webui.get("camera_stale_after_s", raw.get("camera_stale_after_s", 5.0)),
        "webui.camera_stale_after_s",
        minimum=0.1,
        maximum=3600.0,
    )
    camera_startup_grace_s = _number(
        webui.get("camera_startup_grace_s", raw.get("camera_startup_grace_s", 10.0)),
        "webui.camera_startup_grace_s",
        minimum=0.1,
        maximum=3600.0,
    )
    camera_processing_stale_after_s = _number(
        webui.get(
            "camera_processing_stale_after_s",
            raw.get("camera_processing_stale_after_s", 3.0),
        ),
        "webui.camera_processing_stale_after_s",
        minimum=0.1,
        maximum=3600.0,
    )
    camera_read_timeout_s = _number(
        webui.get("camera_read_timeout_s", raw.get("camera_read_timeout_s", 5.0)),
        "webui.camera_read_timeout_s",
        minimum=0.1,
        maximum=3600.0,
    )
    camera_frozen_after_s = _number(
        webui.get("camera_frozen_after_s", raw.get("camera_frozen_after_s", 0.0)),
        "webui.camera_frozen_after_s",
        minimum=0.0,
        maximum=3600.0,
    )
    camera_frozen_difference_threshold = _number(
        webui.get(
            "camera_frozen_difference_threshold",
            raw.get("camera_frozen_difference_threshold", 2.0),
        ),
        "webui.camera_frozen_difference_threshold",
        minimum=0.0,
        maximum=255.0,
    )
    camera_processing_failure_limit = _integer(
        webui.get(
            "camera_processing_failure_limit",
            raw.get("camera_processing_failure_limit", 3),
        ),
        "webui.camera_processing_failure_limit",
        minimum=1,
        maximum=100,
    )
    camera_processing_retry_delay_s = _number(
        webui.get(
            "camera_processing_retry_delay_s",
            raw.get("camera_processing_retry_delay_s", 0.05),
        ),
        "webui.camera_processing_retry_delay_s",
        minimum=0.0,
        maximum=60.0,
    )
    reference_rescan_interval_s = _number(
        webui.get(
            "reference_rescan_interval_s",
            raw.get("reference_rescan_interval_s", DEFAULT_REFERENCE_RESCAN_INTERVAL_S),
        ),
        "webui.reference_rescan_interval_s",
        minimum=0.0,
        maximum=86_400.0,
    )
    reference_rescan_confirmation_samples = _integer(
        webui.get(
            "reference_rescan_confirmation_samples",
            raw.get(
                "reference_rescan_confirmation_samples",
                DEFAULT_REFERENCE_RESCAN_CONFIRMATION_SAMPLES,
            ),
        ),
        "webui.reference_rescan_confirmation_samples",
        minimum=2,
        maximum=10,
    )

    schema_version = _integer(raw.get("schema_version", 1), "schema_version", minimum=1, maximum=2)
    supplied_cameras = raw.get("cameras", [])
    if not isinstance(supplied_cameras, list):
        raise ValueError("[[cameras]] entries must be a list")
    cameras = tuple(_camera_from_mapping(item) for item in supplied_cameras)
    camera_ids = [camera.camera_id for camera in cameras]
    if len(camera_ids) != len(set(camera_ids)):
        raise ValueError("Camera IDs must be unique")
    warehouse = _warehouse_from_mapping(raw.get("warehouse", {}))
    slots = _slots_from_mapping(
        raw.get("slots", []),
        camera_ids=set(camera_ids),
        rows=warehouse.rows,
        columns=warehouse.columns,
        family=warehouse.family,
    )
    if slots:
        if schema_version < 2:
            raise ValueError("[[slots]] requires schema_version = 2")
        warehouse = dataclasses.replace(
            warehouse,
            cells=tuple(WarehouseCell(slot.row, slot.column, slot.tag_id) for slot in slots),
        )
    integration_value = raw.get("integration", {})
    if isinstance(integration_value, Mapping) and not integration_value.get("warehouse_id"):
        integration_value = dict(integration_value)
        integration_value["warehouse_id"] = warehouse_topic_id(warehouse.name)
    integration = output_config_from_mapping(integration_value)
    return MonitoringConfig(
        bind=bind,
        port=port,
        presence_timeout_s=presence_timeout_s,
        camera_stale_after_s=camera_stale_after_s,
        camera_startup_grace_s=camera_startup_grace_s,
        camera_processing_stale_after_s=camera_processing_stale_after_s,
        camera_read_timeout_s=camera_read_timeout_s,
        camera_frozen_after_s=camera_frozen_after_s,
        camera_frozen_difference_threshold=camera_frozen_difference_threshold,
        camera_processing_failure_limit=camera_processing_failure_limit,
        camera_processing_retry_delay_s=camera_processing_retry_delay_s,
        reference_rescan_interval_s=reference_rescan_interval_s,
        reference_rescan_confirmation_samples=reference_rescan_confirmation_samples,
        schema_version=schema_version,
        cameras=cameras,
        warehouse=warehouse,
        slots=slots,
        integration=integration,
    )


def monitoring_config_to_mapping(config: MonitoringConfig) -> dict[str, Any]:
    """Return the JSON-safe shape used by the WebUI API."""
    return {
        "schema_version": config.schema_version,
        "tag_families": list(tag_family_catalog(grid_limit=MAX_WAREHOUSE_GRID_CELLS)),
        "webui": {
            "bind": config.bind,
            "port": config.port,
            "presence_timeout_s": config.presence_timeout_s,
            "camera_stale_after_s": config.camera_stale_after_s,
            "camera_startup_grace_s": config.camera_startup_grace_s,
            "camera_processing_stale_after_s": config.camera_processing_stale_after_s,
            "camera_read_timeout_s": config.camera_read_timeout_s,
            "camera_frozen_after_s": config.camera_frozen_after_s,
            "camera_frozen_difference_threshold": config.camera_frozen_difference_threshold,
            "camera_processing_failure_limit": config.camera_processing_failure_limit,
            "camera_processing_retry_delay_s": config.camera_processing_retry_delay_s,
            "reference_rescan_interval_s": config.reference_rescan_interval_s,
            "reference_rescan_confirmation_samples": (
                config.reference_rescan_confirmation_samples
            ),
        },
        "integration": output_config_to_mapping(config.integration),
        "warehouse": {
            "name": config.warehouse.name,
            "family": config.warehouse.family,
            "rows": config.warehouse.rows,
            "columns": config.warehouse.columns,
            "start_tag_id": config.warehouse.start_tag_id,
            "cells": [
                {"row": cell.row, "column": cell.column, "tag_id": cell.tag_id}
                for cell in config.warehouse.cells
            ],
        },
        "cameras": [
            {
                "id": camera.camera_id,
                "label": camera.label,
                "zone": camera.zone,
                "source": camera.source,
                "resolution_mode": camera.resolution_mode,
                "width": camera.width,
                "height": camera.height,
                "fps": camera.fps,
                "enabled": camera.enabled,
                "role": camera.role,
                "ptz_enabled": camera.ptz_enabled,
                "onvif_port": camera.onvif_port,
                "tag_ids": list(camera.tag_ids),
                "discovery_mode": camera.discovery_mode,
                "family": camera.family,
                "threads": camera.threads,
                "quad_decimate": camera.quad_decimate,
                "refine_edges": camera.refine_edges,
                "minimum_decision_margin": camera.minimum_decision_margin,
                "performance_mode": camera.performance_mode,
                "detector_max_width": camera.detector_max_width,
                "minimum_working_tag_edge_px": camera.minimum_working_tag_edge_px,
                "detector_mode": camera.detector_mode,
                "bit_match_minimum_matched_bits": camera.bit_match_minimum_matched_bits,
                "bit_match_adaptive_mode": camera.bit_match_adaptive_mode,
                "draw_detections": camera.draw_detections,
                "debug_enabled": camera.debug_enabled,
                "roi": {
                    "x": camera.roi_x,
                    "y": camera.roi_y,
                    "width": camera.roi_width,
                    "height": camera.roi_height,
                },
                "rois": [
                    {
                        "x": roi.x,
                        "y": roi.y,
                        "width": roi.width,
                        "height": roi.height,
                    }
                    for roi in camera.rois
                ],
            }
            for camera in config.cameras
        ],
        "slots": [
            {
                "id": slot.slot_id,
                "row": slot.row,
                "column": slot.column,
                "tag_id": slot.tag_id,
                "enabled": slot.enabled,
                "views": [
                    {
                        "camera_id": view.camera_id,
                        "roi_x": view.roi_x,
                        "roi_y": view.roi_y,
                        "roi_width": view.roi_width,
                        "roi_height": view.roi_height,
                        "priority": view.priority,
                        "reference_version": view.reference_version,
                        "reference_family": view.reference_family,
                        "reference_tag_id": view.reference_tag_id,
                        "reference_expected_bits": view.reference_expected_bits,
                        "reference_corners": [list(corner) for corner in view.reference_corners],
                        "reference_source": (
                            view.commissioning_source
                            if view.has_bit_match_reference
                            else None
                        ),
                        "reference_status": (
                            view.commissioning_status
                            if view.has_bit_match_reference
                            else None
                        ),
                    }
                    for view in slot.views
                ],
            }
            for slot in config.slots
        ],
    }


def save_monitoring_config(path: pathlib.Path | str, config: MonitoringConfig) -> None:
    """Durably save validated TOML and maintain bounded rollback copies."""
    target = pathlib.Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = _toml_text(config).encode("utf-8")
    _config_from_bytes(payload)

    if target.exists():
        try:
            previous = target.read_bytes()
            _config_from_bytes(previous)
            _rotate_config_backups(target)
            _atomic_write_bytes(_backup_paths(target)[0], previous)
        except (OSError, TypeError, ValueError) as exc:
            # An externally damaged primary must never displace a valid backup.
            LOGGER.warning("Skipping primary config backup because it is invalid: %s", exc)

    _atomic_write_bytes(target, payload)
    _load_existing_config(target)
    protection_error = _protect_valid_primary(target, _last_known_good_path(target))
    if protection_error is not None:
        LOGGER.error(
            "Configuration was saved but last-known-good protection is degraded: %s",
            protection_error,
        )


def _rotate_config_backups(target: pathlib.Path) -> None:
    """Rotate backup.1..backup.5 while keeping the newest prior config first."""
    backups = _backup_paths(target)
    for index in range(len(backups) - 1, 0, -1):
        source = backups[index - 1]
        if source.exists():
            os.replace(source, backups[index])
    _fsync_directory(target.parent)


def _atomic_write_bytes(target: pathlib.Path, payload: bytes) -> None:
    """Write, fsync and atomically replace one security-sensitive local file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb",
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = pathlib.Path(handle.name)
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    try:
        os.replace(temporary, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        _fsync_directory(target.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _fsync_directory(directory: pathlib.Path) -> None:
    """Persist directory entries on POSIX; Windows has no directory fsync API."""
    if os.name == "nt":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(directory, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _camera_from_mapping(value: Any) -> CameraConfig:
    """Validate one camera table and normalize legacy ROI fields."""
    if not isinstance(value, Mapping):
        raise ValueError("Each [[cameras]] entry must be a table")
    camera_id = _string(value.get("id"), "camera.id", max_length=40)
    if not _CAMERA_ID.fullmatch(camera_id):
        raise ValueError("camera.id may contain letters, numbers, '_' and '-'")
    label = _string(value.get("label", camera_id), "camera.label", max_length=80)
    zone = _string(value.get("zone", "default"), "camera.zone", max_length=80)
    source = _string(value.get("source"), "camera.source", max_length=2048)
    resolution_mode = _string(
        value.get("resolution_mode", "auto"),
        "camera.resolution_mode",
        max_length=16,
    )
    if resolution_mode not in {"auto", "manual"}:
        raise ValueError("camera.resolution_mode must be 'auto' or 'manual'")
    role = _string(
        value.get("role", CAMERA_ROLE_WAREHOUSE_VISION),
        "camera.role",
        max_length=32,
    )
    if role not in CAMERA_ROLES:
        raise ValueError(
            "camera.role must be 'warehouse_vision' or 'live_monitor'"
        )
    tag_ids_raw = value.get("tag_ids", [])
    if not isinstance(tag_ids_raw, list):
        raise ValueError("camera.tag_ids must be an array of integer IDs")
    tag_ids = tuple(
        _integer(tag_id, "camera.tag_ids", minimum=0, maximum=2_147_483_647)
        for tag_id in tag_ids_raw
    )
    if len(tag_ids) != len(set(tag_ids)):
        raise ValueError("camera.tag_ids must not contain duplicates")
    width = _integer(value.get("width", 1280), "camera.width", minimum=160, maximum=7680)
    height = _integer(value.get("height", 720), "camera.height", minimum=120, maximum=4320)
    fps = _integer(value.get("fps", 15), "camera.fps", minimum=1, maximum=60)
    if (width, height) not in CAMERA_RESOLUTION_PRESETS:
        raise ValueError("camera resolution must be one of the configured presets")
    if resolution_mode == "auto":
        width, height = AUTOMATIC_RESOLUTION
    if fps not in CAMERA_FPS_PRESETS:
        raise ValueError("camera.fps must be one of the configured presets")
    performance_mode = _string(
        value.get("performance_mode", "auto"),
        "camera.performance_mode",
        max_length=16,
    )
    if performance_mode not in CAMERA_PERFORMANCE_MODES:
        raise ValueError("camera.performance_mode must be 'auto' or 'manual'")
    detector_mode = _string(
        value.get("detector_mode", "apriltag"),
        "camera.detector_mode",
        max_length=16,
    )
    if detector_mode not in CAMERA_DETECTOR_MODES:
        raise ValueError("camera.detector_mode must be 'apriltag' or 'bit_match'")
    bit_match_visible_threshold = _number(
        value.get("bit_match_visible_threshold", 0.5),
        "camera.bit_match_visible_threshold",
        minimum=0.0,
        maximum=1.0,
    )
    bit_match_minimum_matched_bits = _integer(
        value.get("bit_match_minimum_matched_bits", 18),
        "camera.bit_match_minimum_matched_bits",
        minimum=1,
        maximum=64,
    )
    bit_match_adaptive_mode = _string(
        value.get("bit_match_adaptive_mode", "assist"),
        "camera.bit_match_adaptive_mode",
        max_length=16,
    )
    if bit_match_adaptive_mode not in {"assist", "shadow"}:
        raise ValueError("camera.bit_match_adaptive_mode must be 'assist' or 'shadow'")
    detector_initial_width = _integer(
        value.get(
            "detector_initial_width",
            value.get("detector_max_width", DEFAULT_DETECTOR_INITIAL_WIDTH),
        ),
        "camera.detector_max_width",
        minimum=320,
        maximum=3840,
    )
    minimum_working_tag_edge_px = _number(
        value.get(
            "minimum_working_tag_edge_px",
            DEFAULT_MINIMUM_WORKING_TAG_EDGE_PX,
        ),
        "camera.minimum_working_tag_edge_px",
        minimum=8.0,
        maximum=256.0,
    )
    roi = value.get("roi", {})
    if not isinstance(roi, Mapping):
        raise ValueError("camera.roi must be an object")
    roi_x = _number(roi.get("x", value.get("roi_x", 0.0)), "camera.roi.x", minimum=0.0, maximum=1.0)
    roi_y = _number(roi.get("y", value.get("roi_y", 0.0)), "camera.roi.y", minimum=0.0, maximum=1.0)
    roi_width = _number(
        roi.get("width", value.get("roi_width", 1.0)),
        "camera.roi.width",
        minimum=0.001,
        maximum=1.0,
    )
    roi_height = _number(
        roi.get("height", value.get("roi_height", 1.0)),
        "camera.roi.height",
        minimum=0.001,
        maximum=1.0,
    )
    if roi_x + roi_width > 1.0 + 1e-9 or roi_y + roi_height > 1.0 + 1e-9:
        raise ValueError("camera.roi must stay inside the source frame")
    rois_raw = value.get("rois", [])
    if rois_raw:
        if not isinstance(rois_raw, list):
            raise ValueError("camera.rois must be an array of ROI objects")
        rois = tuple(_roi_from_mapping(item) for item in rois_raw)
    else:
        rois = ()
    ptz_enabled = _boolean(value.get("ptz_enabled", False), "camera.ptz_enabled")
    if ptz_enabled and role != CAMERA_ROLE_LIVE_MONITOR:
        raise ValueError("PTZ is available only for live-monitor cameras")
    onvif_port = _integer(
        value.get("onvif_port", 80),
        "camera.onvif_port",
        minimum=1,
        maximum=65535,
    )

    return CameraConfig(
        camera_id=camera_id,
        label=label,
        zone=zone,
        source=source,
        resolution_mode=resolution_mode,
        width=width,
        height=height,
        fps=fps,
        enabled=_boolean(value.get("enabled", True), "camera.enabled"),
        role=role,
        ptz_enabled=ptz_enabled,
        onvif_port=onvif_port,
        tag_ids=tag_ids,
        discovery_mode=_boolean(value.get("discovery_mode", False), "camera.discovery_mode"),
        family=_string(value.get("family", DEFAULT_TAG_FAMILY), "camera.family", max_length=64),
        threads=_integer(value.get("threads", 1), "camera.threads", minimum=1, maximum=32),
        quad_decimate=_number(
            value.get("quad_decimate", 1.0),
            "camera.quad_decimate",
            minimum=1.0,
            maximum=8.0,
        ),
        refine_edges=_boolean(value.get("refine_edges", False), "camera.refine_edges"),
        minimum_decision_margin=_number(
            value.get("minimum_decision_margin", 35.0),
            "camera.minimum_decision_margin",
            minimum=0.0,
            maximum=10_000.0,
        ),
        roi_x=roi_x,
        roi_y=roi_y,
        roi_width=roi_width,
        roi_height=roi_height,
        rois=rois,
        performance_mode=performance_mode,
        detector_initial_width=detector_initial_width,
        minimum_working_tag_edge_px=minimum_working_tag_edge_px,
        detector_mode=detector_mode,
        bit_match_visible_threshold=bit_match_visible_threshold,
        bit_match_minimum_matched_bits=bit_match_minimum_matched_bits,
        bit_match_adaptive_mode=bit_match_adaptive_mode,
        draw_detections=_boolean(
            value.get("draw_detections", False),
            "camera.draw_detections",
        ),
        debug_enabled=_boolean(
            value.get("debug_enabled", False),
            "camera.debug_enabled",
        ),
    )


def _roi_from_mapping(value: Any) -> ROIRegion:
    """Parse one normalised ROI region from API/TOML input."""
    if not isinstance(value, Mapping):
        raise ValueError("camera.rois entries must be objects")
    roi = ROIRegion(
        x=_number(value.get("x", 0.0), "camera.roi.x", minimum=0.0, maximum=1.0),
        y=_number(value.get("y", 0.0), "camera.roi.y", minimum=0.0, maximum=1.0),
        width=_number(value.get("width", 1.0), "camera.roi.width", minimum=0.001, maximum=1.0),
        height=_number(value.get("height", 1.0), "camera.roi.height", minimum=0.001, maximum=1.0),
    )
    if roi.x + roi.width > 1.0 + 1e-9 or roi.y + roi.height > 1.0 + 1e-9:
        raise ValueError("camera.rois entry must stay inside the source frame")
    return roi


def _warehouse_from_mapping(value: Any) -> WarehouseConfig:
    """Build a warehouse grid while enforcing the selected family capacity."""
    if not isinstance(value, Mapping):
        raise ValueError("[warehouse] must be a table")
    name = _string(value.get("name", DEFAULT_WAREHOUSE_NAME), "warehouse.name", max_length=120)
    family = _string(value.get("family", DEFAULT_TAG_FAMILY), "warehouse.family", max_length=64)
    family_info = tag_family_info(family)
    rows = _integer(
        value.get("rows", 0),
        "warehouse.rows",
        minimum=0,
        maximum=MAX_WAREHOUSE_GRID_CELLS,
    )
    columns = _integer(
        value.get("columns", 0),
        "warehouse.columns",
        minimum=0,
        maximum=MAX_WAREHOUSE_GRID_CELLS,
    )
    if bool(rows) != bool(columns):
        raise ValueError("warehouse.rows and warehouse.columns must both be set")
    grid_limit = min(family_info.id_count, MAX_WAREHOUSE_GRID_CELLS)
    if rows * columns > grid_limit:
        raise ValueError(
            f"warehouse grid has {rows * columns} cells but {family} supports a maximum of "
            f"{grid_limit} editable positions"
        )
    start_tag_id = _integer(
        value.get("start_tag_id", 0),
        "warehouse.start_tag_id",
        minimum=0,
        maximum=family_info.maximum_id,
    )
    if rows and columns and start_tag_id + rows * columns - 1 > family_info.maximum_id:
        raise ValueError(
            f"warehouse ID range exceeds {family}: valid IDs are 0 to {family_info.maximum_id}"
        )
    supplied_cells = value.get("cells", [])
    if not isinstance(supplied_cells, list):
        raise ValueError("warehouse.cells must be a list")
    cells: list[WarehouseCell] = []
    positions: set[tuple[int, int]] = set()
    for item in supplied_cells:
        if not isinstance(item, Mapping):
            raise ValueError("Each warehouse.cells entry must be a table")
        row = _integer(item.get("row"), "warehouse.cells.row", minimum=1, maximum=max(rows, 1))
        column = _integer(
            item.get("column"),
            "warehouse.cells.column",
            minimum=1,
            maximum=max(columns, 1),
        )
        if not rows or not columns:
            raise ValueError("warehouse.cells requires a configured grid")
        position = (row, column)
        if position in positions:
            raise ValueError("warehouse.cells must not contain duplicate positions")
        positions.add(position)
        cells.append(
            WarehouseCell(
                row=row,
                column=column,
                tag_id=_integer(
                    item.get("tag_id"),
                    "warehouse.cells.tag_id",
                    minimum=0,
                    maximum=family_info.maximum_id,
                ),
            )
        )
    warehouse = WarehouseConfig(
        rows=rows,
        columns=columns,
        start_tag_id=start_tag_id,
        cells=tuple(cells),
        name=name,
        family=family,
    )
    tag_ids = warehouse.tag_ids()
    if len(tag_ids) != len(set(tag_ids)):
        raise ValueError("warehouse tag IDs must be unique")
    return warehouse


def _slots_from_mapping(
    value: Any,
    *,
    camera_ids: set[str],
    rows: int,
    columns: int,
    family: str,
) -> tuple[SlotConfig, ...]:
    """Parse schema-v2 slot/view assignments and reject ambiguous mappings."""
    if not isinstance(value, list):
        raise ValueError("[[slots]] entries must be a list")
    maximum_tag_id = tag_family_info(family).maximum_id
    slots: list[SlotConfig] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError("Each [[slots]] entry must be a table")
        views_raw = item.get("views", [])
        if not isinstance(views_raw, list):
            raise ValueError("slot.views must be a list")
        views = []
        for view in views_raw:
            if not isinstance(view, Mapping):
                raise ValueError("Each [[slots.views]] entry must be a table")
            views.append(
                SlotCameraView(
                    camera_id=_string(view.get("camera_id"), "slot.view.camera_id", max_length=40),
                    roi_x=_number(
                        view.get("roi_x", 0.0), "slot.view.roi_x", minimum=0.0, maximum=1.0
                    ),
                    roi_y=_number(
                        view.get("roi_y", 0.0), "slot.view.roi_y", minimum=0.0, maximum=1.0
                    ),
                    roi_width=_number(
                        view.get("roi_width", 1.0),
                        "slot.view.roi_width",
                        minimum=0.001,
                        maximum=1.0,
                    ),
                    roi_height=_number(
                        view.get("roi_height", 1.0),
                        "slot.view.roi_height",
                        minimum=0.001,
                        maximum=1.0,
                    ),
                    priority=_integer(
                        view.get("priority", 0), "slot.view.priority", minimum=0, maximum=1000
                    ),
                    reference_version=(
                        None
                        if view.get("reference_version") is None
                        else _integer(
                            view.get("reference_version"),
                            "slot.view.reference_version",
                            minimum=1,
                            maximum=1,
                        )
                    ),
                    reference_family=(
                        None
                        if view.get("reference_family") in (None, "")
                        else _string(
                            view.get("reference_family"),
                            "slot.view.reference_family",
                            max_length=64,
                        )
                    ),
                    reference_tag_id=(
                        None
                        if view.get("reference_tag_id") is None
                        else _integer(
                            view.get("reference_tag_id"),
                            "slot.view.reference_tag_id",
                            minimum=0,
                            maximum=maximum_tag_id,
                        )
                    ),
                    reference_expected_bits=(
                        None
                        if view.get("reference_expected_bits") in (None, "")
                        else _string(
                            view.get("reference_expected_bits"),
                            "slot.view.reference_expected_bits",
                            max_length=64,
                        )
                    ),
                    reference_corners=_reference_corners_from_mapping(
                        view.get("reference_corners", [])
                    ),
                    reference_source=(
                        None
                        if view.get("reference_source") in (None, "")
                        else _string(
                            view.get("reference_source"),
                            "slot.view.reference_source",
                            max_length=16,
                        )
                    ),
                    reference_status=(
                        None
                        if view.get("reference_status") in (None, "")
                        else _string(
                            view.get("reference_status"),
                            "slot.view.reference_status",
                            max_length=32,
                        )
                    ),
                )
            )
            if (
                views[-1].reference_family is not None
                and views[-1].reference_family != family
            ):
                raise ValueError("slot view reference family must match warehouse family")
        slots.append(
            SlotConfig(
                slot_id=_string(item.get("id"), "slot.id", max_length=80),
                row=_integer(item.get("row"), "slot.row", minimum=1, maximum=max(rows, 1)),
                column=_integer(
                    item.get("column"), "slot.column", minimum=1, maximum=max(columns, 1)
                ),
                tag_id=_integer(
                    item.get("tag_id"), "slot.tag_id", minimum=0, maximum=maximum_tag_id
                ),
                enabled=_boolean(item.get("enabled", True), "slot.enabled"),
                views=tuple(views),
            )
        )
    if slots:
        SlotRegistry(slots, camera_ids=camera_ids, rows=rows, columns=columns)
    return tuple(slots)


def _string(value: Any, name: str, *, max_length: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    cleaned = value.strip()
    if len(cleaned) > max_length or "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise ValueError(f"{name} contains unsupported characters or is too long")
    return cleaned


def _integer(value: Any, name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


def _number(value: Any, name: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not np.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return number


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


def _reference_corners_from_mapping(value: Any) -> tuple[tuple[float, float], ...]:
    """Parse four normalized full-frame reference corners, or an empty reference."""
    if value in (None, []):
        return ()
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError("slot.view.reference_corners must contain four points")
    corners: list[tuple[float, float]] = []
    for point in value:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError("slot.view.reference_corners points must be [x, y]")
        corners.append(
            (
                _number(point[0], "slot.view.reference_corners.x", minimum=0.0, maximum=1.0),
                _number(point[1], "slot.view.reference_corners.y", minimum=0.0, maximum=1.0),
            )
        )
    return tuple(corners)


def _toml_text(config: MonitoringConfig) -> str:
    """Serialize the complete immutable config without a third-party writer."""
    lines = [
        "# Managed by TungLamvsAprilTag WebUI.",
        "# Keep this file private when camera sources contain credentials.",
        f"schema_version = {config.schema_version}",
        "",
        "[webui]",
        f"bind = {_toml_string(config.bind)}",
        f"port = {config.port}",
        "",
        f"presence_timeout_s = {config.presence_timeout_s}",
        f"camera_stale_after_s = {config.camera_stale_after_s}",
        f"camera_startup_grace_s = {config.camera_startup_grace_s}",
        f"camera_processing_stale_after_s = {config.camera_processing_stale_after_s}",
        f"camera_read_timeout_s = {config.camera_read_timeout_s}",
        f"camera_frozen_after_s = {config.camera_frozen_after_s}",
        f"camera_frozen_difference_threshold = {config.camera_frozen_difference_threshold}",
        f"camera_processing_failure_limit = {config.camera_processing_failure_limit}",
        f"camera_processing_retry_delay_s = {config.camera_processing_retry_delay_s}",
        f"reference_rescan_interval_s = {config.reference_rescan_interval_s}",
        "reference_rescan_confirmation_samples = "
        f"{config.reference_rescan_confirmation_samples}",
    ]
    lines.extend(output_config_toml_lines(config.integration))
    if config.warehouse.configured:
        lines.extend(
            [
                "",
                "[warehouse]",
                f"name = {_toml_string(config.warehouse.name)}",
                f"family = {_toml_string(config.warehouse.family)}",
                f"rows = {config.warehouse.rows}",
                f"columns = {config.warehouse.columns}",
                f"start_tag_id = {config.warehouse.start_tag_id}",
            ]
        )
        for cell in config.warehouse.cells:
            lines.extend(
                [
                    "",
                    "[[warehouse.cells]]",
                    f"row = {cell.row}",
                    f"column = {cell.column}",
                    f"tag_id = {cell.tag_id}",
                ]
            )
    for camera in config.cameras:
        lines.extend(
            [
                "",
                "[[cameras]]",
                f"id = {_toml_string(camera.camera_id)}",
                f"label = {_toml_string(camera.label)}",
                f"zone = {_toml_string(camera.zone)}",
                f"source = {_toml_string(camera.source)}",
                f"resolution_mode = {_toml_string(camera.resolution_mode)}",
                f"width = {camera.width}",
                f"height = {camera.height}",
                f"fps = {camera.fps}",
                f"enabled = {'true' if camera.enabled else 'false'}",
                f"role = {_toml_string(camera.role)}",
                f"ptz_enabled = {str(camera.ptz_enabled).lower()}",
                f"onvif_port = {camera.onvif_port}",
                f"tag_ids = [{', '.join(str(tag_id) for tag_id in camera.tag_ids)}]",
                f"discovery_mode = {'true' if camera.discovery_mode else 'false'}",
                f"family = {_toml_string(camera.family)}",
                f"threads = {camera.threads}",
                f"quad_decimate = {camera.quad_decimate}",
                f"refine_edges = {'true' if camera.refine_edges else 'false'}",
                f"minimum_decision_margin = {camera.minimum_decision_margin}",
                f"performance_mode = {_toml_string(camera.performance_mode)}",
                f"detector_max_width = {camera.detector_max_width}",
                f"minimum_working_tag_edge_px = {camera.minimum_working_tag_edge_px}",
                f"detector_mode = {_toml_string(camera.detector_mode)}",
                "bit_match_minimum_matched_bits = "
                f"{camera.bit_match_minimum_matched_bits}",
                f"bit_match_adaptive_mode = {_toml_string(camera.bit_match_adaptive_mode)}",
                f"draw_detections = {'true' if camera.draw_detections else 'false'}",
                f"debug_enabled = {'true' if camera.debug_enabled else 'false'}",
                f"roi_x = {camera.roi_x}",
                f"roi_y = {camera.roi_y}",
                f"roi_width = {camera.roi_width}",
                f"roi_height = {camera.roi_height}",
            ]
        )
        for roi in camera.rois:
            lines.extend(
                [
                    "",
                    "[[cameras.rois]]",
                    f"x = {roi.x}",
                    f"y = {roi.y}",
                    f"width = {roi.width}",
                    f"height = {roi.height}",
                ]
            )
    for slot in config.slots:
        lines.extend(
            [
                "",
                "[[slots]]",
                f"id = {_toml_string(slot.slot_id)}",
                f"row = {slot.row}",
                f"column = {slot.column}",
                f"tag_id = {slot.tag_id}",
                f"enabled = {'true' if slot.enabled else 'false'}",
            ]
        )
        for view in slot.views:
            lines.extend(
                [
                    "",
                    "[[slots.views]]",
                    f"camera_id = {_toml_string(view.camera_id)}",
                    f"roi_x = {view.roi_x}",
                    f"roi_y = {view.roi_y}",
                    f"roi_width = {view.roi_width}",
                    f"roi_height = {view.roi_height}",
                    f"priority = {view.priority}",
                ]
            )
            if view.has_bit_match_reference:
                corners = ", ".join(
                    f"[{x}, {y}]" for x, y in view.reference_corners
                )
                lines.extend(
                    [
                        f"reference_version = {view.reference_version}",
                        f"reference_family = {_toml_string(view.reference_family or '')}",
                        f"reference_tag_id = {view.reference_tag_id}",
                        "reference_expected_bits = "
                        f"{_toml_string(view.reference_expected_bits or '')}",
                        f"reference_corners = [{corners}]",
                        f"reference_source = {_toml_string(view.commissioning_source)}",
                        f"reference_status = {_toml_string(view.commissioning_status)}",
                    ]
                )
    return "\n".join(lines) + "\n"


def _toml_string(value: str) -> str:
    # JSON basic strings are valid TOML basic strings for the supported scalar values.
    import json

    return json.dumps(value, ensure_ascii=False)

