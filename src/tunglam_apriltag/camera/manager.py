"""Camera configuration, capture workers and multi-camera lifecycle management."""

from __future__ import annotations

import dataclasses
import itertools
import logging
import math
import os
import pathlib
import re
import tempfile
import threading
import time
from collections.abc import Mapping
from typing import Any, Callable

import cv2
import numpy as np

from tunglam_apriltag.camera.adaptive_performance import (
    SUPPORTED_QUAD_DECIMATES,
    AdaptivePerformanceController,
    CameraPerformanceDecision,
    CameraPerformanceProfile,
    PerformancePlan,
)
from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.factory import make_camera_source
from tunglam_apriltag.camera.health import FrameHealth, runtime_state
from tunglam_apriltag.camera.models import (
    CameraConfig,
    CameraSnapshot,
    CameraWorkerHealth,
    ROIRegion,
)
from tunglam_apriltag.compat.toml import load as load_toml
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.detection.families import (
    DEFAULT_TAG_FAMILY,
    tag_family_catalog,
    tag_family_info,
)
from tunglam_apriltag.models import FramePacket, TagDetection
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

LOGGER = logging.getLogger(__name__)
_PERFORMANCE_EWMA_ALPHA = 0.2
_PERFORMANCE_STALE_AFTER_S = 2.0
_JPEG_SEQUENCE = itertools.count(1)
_CAMERA_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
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
DEFAULT_DETECTOR_INITIAL_WIDTH = 1280
DEFAULT_MINIMUM_WORKING_TAG_EDGE_PX = 14.0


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
                    }
                    for view in slot.views
                ],
            }
            for slot in config.slots
        ],
    }


def save_monitoring_config(path: pathlib.Path | str, config: MonitoringConfig) -> None:
    """Atomically save WebUI configuration without introducing a TOML writer dependency."""
    target = pathlib.Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    content = _toml_text(config)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=target.parent,
        delete=False,
    ) as handle:
        handle.write(content)
        temporary = pathlib.Path(handle.name)
    try:
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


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
                )
            )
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
    return "\n".join(lines) + "\n"


def _toml_string(value: str) -> str:
    # JSON basic strings are valid TOML basic strings for the supported scalar values.
    import json

    return json.dumps(value, ensure_ascii=False)


@dataclasses.dataclass(frozen=True)
class _PreviewFrame:
    """One immutable preview job; a newer queued job replaces an older one."""

    frame: np.ndarray
    epoch: int
    debug_detections: tuple[dict[str, Any], ...]
    frame_width: int
    frame_height: int


class CameraWorker:
    """Read and process one camera independently, always preferring the newest frame."""

    def __init__(
        self,
        config: CameraConfig,
        presence_callback: Callable[[CameraConfig, TagDetection], None] | None,
        cycle_callback: Callable[[CameraConfig, list[TagDetection], float, int, int, int], None]
        | None = None,
        *,
        reconnect_delay_s: float = 2.0,
        processing_failure_limit: int = 3,
        processing_retry_delay_s: float = 0.05,
        frozen_difference_threshold: float = 2.0,
        frozen_detection_enabled: bool = True,
        read_timeout_s: float = 5.0,
        effective_detector_threads: int | None = None,
    ) -> None:
        """Create the three-thread pipeline for one immutable camera config."""
        self.config = config
        self._presence_callback = presence_callback
        self._cycle_callback = cycle_callback
        self._reconnect_delay_s = max(0.0, reconnect_delay_s)
        self._processing_failure_limit = max(1, processing_failure_limit)
        self._processing_retry_delay_s = max(0.0, processing_retry_delay_s)
        self._read_timeout_s = max(0.1, read_timeout_s)
        automatic_performance = config.performance_mode == "auto"
        initial_decimate = (
            _initial_auto_quad_decimate(config, config.width)
            if automatic_performance
            else config.quad_decimate
        )
        initial_threads = max(
            1,
            (
                config.threads
                if not automatic_performance or effective_detector_threads is None
                else effective_detector_threads
            ),
        )
        self._requested_detector_threads = initial_threads
        self._requested_quad_decimate = initial_decimate
        self._effective_detector_threads = initial_threads
        self._effective_quad_decimate = initial_decimate
        initial_roi_width = max(1, round(config.width * config.roi_width))
        initial_roi_height = max(1, round(config.height * config.roi_height))
        initial_detector_width = max(1, round(initial_roi_width / initial_decimate))
        initial_detector_height = max(1, round(initial_roi_height / initial_decimate))
        self._detector_thread_budget: int | None = None
        self._derived_detector_thread_budget: int | None = None
        self._allocated_detector_threads: int | None = None
        self._tag_edge_guard_satisfied: bool | None = None
        self._minimum_work_tag_edge_px: float | None = None
        self._minimum_observed_tag_edge_px: float | None = None
        self._dimension_quad_decimate = initial_decimate
        self._consecutive_processing_failures = 0
        self._last_processing_error: str | None = None
        self._last_processed_frame_at: float | None = None
        self._started_at: float | None = None
        self._reconnect_count = 0
        self._restart_requested = threading.Event()
        self._frame_health = FrameHealth(
            frozen_difference_threshold,
            frozen_detection_enabled=frozen_detection_enabled,
        )
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._preview_lock = threading.Lock()
        self._preview_ready = threading.Condition(self._preview_lock)
        self._preview_clients = 0
        self._preview_epoch = 0
        self._pending_preview: _PreviewFrame | None = None
        self._performance_lock = threading.Lock()
        self._captured_frames = 0
        self._processed_frames = 0
        self._skipped_frames = 0
        self._frame_bytes = 0
        self._capture_window_started: float | None = None
        self._capture_window_intervals = 0
        self._capture_fps = 0.0
        self._last_capture_tick: float | None = None
        self._processing_window_started: float | None = None
        self._processing_window_intervals = 0
        self._processing_fps = 0.0
        self._last_processing_tick: float | None = None
        self._detector_latency_ms: float | None = None
        self._pipeline_latency_ms: float | None = None
        self._jpeg_latency_ms: float | None = None
        self._decode_backend: str | None = None
        self._decode_fallback_reason: str | None = None
        self._detector_backend: str | None = None
        self._effective_detector_width = initial_detector_width
        self._effective_detector_height = initial_detector_height
        self._detector_scale = 1.0 / initial_decimate
        self._adaptive_state = "warming" if automatic_performance else "manual"
        self._adaptive_reason = (
            "awaiting_manager_plan" if automatic_performance else "manual_override"
        )
        self._generation_lock = threading.RLock()
        self._frame_ready = threading.Condition()
        self._connection_generation = 0
        self._camera: CameraSource | None = None
        self._latest_frame: tuple[np.ndarray, float, int, int] | None = None
        self._capture_finished = False
        self._capture_thread = threading.Thread(
            target=self._capture_frames,
            name=f"apriltag-capture-{config.camera_id}",
        )
        self._process_thread = threading.Thread(
            target=self._process_frames,
            name=f"apriltag-process-{config.camera_id}",
        )
        self._preview_thread = threading.Thread(
            target=self._encode_previews,
            name=f"apriltag-preview-{config.camera_id}",
        )
        self._snapshot = CameraSnapshot(None, (), None, 0.0, "starting", None)

    def start(self) -> None:
        """Start preview, capture and processing exactly once."""
        self._started_at = time.monotonic()
        self._preview_thread.start()
        self._capture_thread.start()
        self._process_thread.start()

    def stop(self) -> None:
        """Request bounded shutdown and unblock camera/preview waits."""
        self._stop_event.set()
        self._invalidate_connection()
        with self._preview_ready:
            self._pending_preview = None
            self._preview_epoch += 1
            self._preview_ready.notify_all()
        camera = self._camera
        if camera is not None:
            camera.release()

    def join(self, timeout: float = 2.0) -> None:
        """Wait for all owned threads within one shared deadline."""
        deadline = time.monotonic() + timeout
        for thread in (self._preview_thread, self._capture_thread, self._process_thread):
            if thread.ident is not None:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))

    def snapshot(self) -> CameraSnapshot:
        """Return the latest immutable camera result under the state lock."""
        with self._lock:
            return self._snapshot

    def health(self) -> CameraWorkerHealth:
        """Return lifecycle evidence without exposing worker thread objects."""
        return CameraWorkerHealth(
            capture_thread_alive=self._capture_thread.is_alive(),
            processing_thread_alive=self._process_thread.is_alive(),
            restart_requested=self._restart_requested.is_set(),
            reconnect_count=self._reconnect_count,
            last_processing_error=self._last_processing_error,
            started_at=self._started_at,
        )

    def source_jpeg(self) -> bytes | None:
        """Encode the newest full frame for ROI setup on demand.

        The normal MJPEG preview deliberately uses the configured ROI.  ROI
        setup needs the uncropped source so an operator can move or enlarge a
        previously saved region.
        """
        with self._frame_ready:
            latest = self._latest_frame
        if latest is None:
            return None
        ok, encoded = cv2.imencode(
            ".jpg",
            latest[0],
            [cv2.IMWRITE_JPEG_QUALITY, 82],
        )
        return bytes(encoded) if ok else None

    def add_preview_client(self, delta: int) -> None:
        """Enable JPEG work only while at least one browser is watching."""
        with self._preview_ready:
            previous = self._preview_clients
            self._preview_clients = max(0, self._preview_clients + delta)
            if previous > 0 and self._preview_clients == 0:
                self._pending_preview = None
                self._preview_epoch += 1
                with self._lock:
                    self._snapshot = dataclasses.replace(
                        self._snapshot,
                        jpeg=None,
                        jpeg_sequence=None,
                        jpeg_published_at=None,
                        debug_detections=(),
                        frame_width=0,
                        frame_height=0,
                    )
                with self._performance_lock:
                    self._jpeg_latency_ms = None
            self._preview_ready.notify_all()

    def performance(self, *, now: float | None = None) -> dict[str, Any]:
        """Return lightweight pipeline counters without touching frame pixels."""
        measured_at = time.perf_counter() if now is None else now
        with self._preview_lock:
            preview_clients = self._preview_clients
        with self._performance_lock:
            capture_fps = self._current_rate(
                self._capture_fps,
                self._capture_window_started,
                self._capture_window_intervals,
                self._last_capture_tick,
                measured_at,
            )
            processing_fps = self._current_rate(
                self._processing_fps,
                self._processing_window_started,
                self._processing_window_intervals,
                self._last_processing_tick,
                measured_at,
            )
            return {
                "capture_fps": round(capture_fps, 1),
                "processing_fps": round(processing_fps, 1),
                "detector_latency_ms": self._rounded_latency(self._detector_latency_ms),
                "pipeline_latency_ms": self._rounded_latency(self._pipeline_latency_ms),
                "jpeg_latency_ms": (
                    self._rounded_latency(self._jpeg_latency_ms) if preview_clients > 0 else None
                ),
                "captured_frames": self._captured_frames,
                "processed_frames": self._processed_frames,
                "skipped_frames": self._skipped_frames,
                "frame_bytes": self._frame_bytes,
                "preview_clients": preview_clients,
                "configured_fps": self.config.fps,
                "performance_mode": self.config.performance_mode,
                "decode_backend": self._decode_backend,
                "decode_fallback_reason": self._decode_fallback_reason,
                "detector_backend": self._detector_backend,
                "effective_detector_threads": self._effective_detector_threads,
                "effective_detector_width": self._effective_detector_width,
                "effective_detector_height": self._effective_detector_height,
                "effective_quad_decimate": self._effective_quad_decimate,
                "detector_scale": round(self._detector_scale, 4),
                "adaptive_state": self._adaptive_state,
                "adaptive_reason": self._adaptive_reason,
                "detector_thread_budget": self._detector_thread_budget,
                "derived_detector_thread_budget": self._derived_detector_thread_budget,
                "allocated_detector_threads": self._allocated_detector_threads,
                "tag_edge_guard_satisfied": self._tag_edge_guard_satisfied,
                "minimum_observed_tag_edge_px": self._minimum_observed_tag_edge_px,
                "minimum_work_tag_edge_px": self._minimum_work_tag_edge_px,
                "dimension_quad_decimate": self._dimension_quad_decimate,
                "working_resolution": (
                    f"{self._effective_detector_width}x{self._effective_detector_height}"
                ),
            }

    def _has_preview_clients(self) -> bool:
        with self._preview_lock:
            return self._preview_clients > 0

    def _record_capture_performance(self, frame: np.ndarray, now: float) -> None:
        with self._performance_lock:
            self._captured_frames += 1
            self._frame_bytes = int(frame.nbytes)
            (
                self._capture_window_started,
                self._capture_window_intervals,
                self._capture_fps,
            ) = self._advance_rate_window(
                self._capture_window_started,
                self._capture_window_intervals,
                self._capture_fps,
                self._last_capture_tick,
                now,
            )
            self._last_capture_tick = now

    def _record_processed_performance(self, now: float, pipeline_latency_ms: float) -> None:
        with self._performance_lock:
            self._processed_frames += 1
            (
                self._processing_window_started,
                self._processing_window_intervals,
                self._processing_fps,
            ) = self._advance_rate_window(
                self._processing_window_started,
                self._processing_window_intervals,
                self._processing_fps,
                self._last_processing_tick,
                now,
            )
            self._last_processing_tick = now
            self._pipeline_latency_ms = self._ewma(self._pipeline_latency_ms, pipeline_latency_ms)

    def _record_skipped_frames(self, count: int) -> None:
        if count <= 0:
            return
        with self._performance_lock:
            self._skipped_frames += count

    def _record_stage_latencies(
        self, detector_latency_ms: float, jpeg_latency_ms: float | None
    ) -> None:
        with self._performance_lock:
            self._detector_latency_ms = self._ewma(self._detector_latency_ms, detector_latency_ms)
            if jpeg_latency_ms is not None:
                self._jpeg_latency_ms = self._ewma(self._jpeg_latency_ms, jpeg_latency_ms)

    def _record_jpeg_latency(self, jpeg_latency_ms: float) -> None:
        with self._performance_lock:
            self._jpeg_latency_ms = self._ewma(self._jpeg_latency_ms, jpeg_latency_ms)

    def _record_decode_backend(self, camera: object) -> None:
        backend = getattr(camera, "decode_backend", None)
        fallback_reason = getattr(camera, "decode_fallback_reason", None)
        with self._performance_lock:
            self._decode_backend = str(backend) if backend else None
            self._decode_fallback_reason = str(fallback_reason) if fallback_reason else None

    def apply_performance_plan(
        self,
        decision: CameraPerformanceDecision,
        plan: PerformancePlan,
    ) -> None:
        """Hot-apply detector allocation without reconnecting the RTSP source."""
        if decision.reason == "manual_override":
            state = "manual"
        elif decision.reason in {"tag_edge_guard", "tag_edge_limited"}:
            state = "quality_limited"
        elif decision.reason in {
            "awaiting_runtime_evidence",
            "dimension_bootstrap",
            "hysteresis_latency_high",
            "hysteresis_latency_low",
            "pending_application",
        }:
            state = "warming"
        else:
            state = "balanced"
        with self._performance_lock:
            self._requested_detector_threads = decision.threads
            self._requested_quad_decimate = decision.quad_decimate
            self._detector_thread_budget = plan.effective_thread_budget
            self._derived_detector_thread_budget = plan.derived_thread_budget
            self._allocated_detector_threads = plan.allocated_threads
            self._tag_edge_guard_satisfied = decision.tag_edge_guard_satisfied
            self._minimum_work_tag_edge_px = decision.minimum_work_tag_edge_px
            self._dimension_quad_decimate = decision.dimension_quad_decimate
            self._adaptive_state = state
            self._adaptive_reason = decision.reason

    def _detector_configuration(self) -> tuple[int, float]:
        with self._performance_lock:
            return self._requested_detector_threads, self._requested_quad_decimate

    def _record_detector_runtime(self, detector: object, settings: tuple[int, float]) -> None:
        with self._performance_lock:
            backend = getattr(detector, "backend", None)
            self._detector_backend = str(backend) if backend else None
            self._effective_detector_threads, self._effective_quad_decimate = settings

    def _record_detector_geometry(self, roi_width: int, roi_height: int) -> None:
        with self._performance_lock:
            decimate = self._effective_quad_decimate
            self._effective_detector_width = max(1, round(roi_width / decimate))
            self._effective_detector_height = max(1, round(roi_height / decimate))
            self._detector_scale = 1.0 / decimate

    def _record_tag_edge_evidence(self, detections: list[TagDetection]) -> None:
        edge = _minimum_tag_edge_px(detections)
        if edge is None:
            return
        with self._performance_lock:
            if self._minimum_observed_tag_edge_px is None:
                self._minimum_observed_tag_edge_px = edge
            else:
                self._minimum_observed_tag_edge_px = min(self._minimum_observed_tag_edge_px, edge)

    @staticmethod
    def _advance_rate_window(
        started_at: float | None,
        intervals: int,
        measured_fps: float,
        last_tick: float | None,
        now: float,
    ) -> tuple[float, int, float]:
        if last_tick is None or started_at is None or now - last_tick > _PERFORMANCE_STALE_AFTER_S:
            return now, 0, 0.0
        intervals += 1
        elapsed = now - started_at
        if elapsed >= 1.0:
            return now, 0, intervals / elapsed
        return started_at, intervals, measured_fps

    @staticmethod
    def _current_rate(
        measured_fps: float,
        started_at: float | None,
        intervals: int,
        last_tick: float | None,
        now: float,
    ) -> float:
        if last_tick is None or now - last_tick > _PERFORMANCE_STALE_AFTER_S:
            return 0.0
        if measured_fps > 0.0:
            return measured_fps
        if started_at is None or intervals <= 0 or last_tick <= started_at:
            return 0.0
        return intervals / (last_tick - started_at)

    @staticmethod
    def _ewma(previous: float | None, current: float) -> float:
        if previous is None:
            return current
        return previous + _PERFORMANCE_EWMA_ALPHA * (current - previous)

    @staticmethod
    def _rounded_latency(value: float | None) -> float | None:
        return round(value, 2) if value is not None else None

    def _update_snapshot(self, **changes: Any) -> CameraSnapshot:
        """Merge one stage's fields without rolling back newer stage output."""
        with self._lock:
            self._snapshot = dataclasses.replace(self._snapshot, **changes)
            return self._snapshot

    def _queue_preview(
        self,
        frame: np.ndarray,
        debug_detections: tuple[dict[str, Any], ...],
    ) -> None:
        """Offer a processed ROI to the encoder without blocking detection."""
        with self._preview_ready:
            if self._stop_event.is_set() or self._preview_clients <= 0:
                return
            self._pending_preview = _PreviewFrame(
                frame=frame,
                epoch=self._preview_epoch,
                debug_detections=debug_detections,
                frame_width=frame.shape[1],
                frame_height=frame.shape[0],
            )
            self._preview_ready.notify()

    def _next_preview(self) -> _PreviewFrame | None:
        with self._preview_ready:
            while not self._stop_event.is_set() and self._pending_preview is None:
                self._preview_ready.wait(timeout=0.25)
            if self._stop_event.is_set():
                return None
            preview = self._pending_preview
            self._pending_preview = None
            return preview

    def _encode_previews(self) -> None:
        """Encode only the newest queued ROI and atomically publish its overlay."""
        while not self._stop_event.is_set():
            preview = self._next_preview()
            if preview is None:
                return
            started_at = time.perf_counter()
            try:
                ok, encoded = cv2.imencode(
                    ".jpg",
                    preview.frame,
                    [cv2.IMWRITE_JPEG_QUALITY, 82],
                )
            except Exception as exc:
                LOGGER.warning(
                    "Camera %s JPEG preview encode failed: %s",
                    self.config.camera_id,
                    type(exc).__name__,
                )
                continue
            latency_ms = (time.perf_counter() - started_at) * 1000.0
            if not ok:
                continue
            jpeg = bytes(encoded)
            with self._preview_ready:
                if (
                    self._stop_event.is_set()
                    or self._preview_clients <= 0
                    or preview.epoch != self._preview_epoch
                ):
                    continue
                with self._lock:
                    self._snapshot = dataclasses.replace(
                        self._snapshot,
                        jpeg=jpeg,
                        jpeg_sequence=next(_JPEG_SEQUENCE),
                        jpeg_published_at=time.time(),
                        debug_detections=preview.debug_detections,
                        frame_width=preview.frame_width,
                        frame_height=preview.frame_height,
                    )
                self._record_jpeg_latency(latency_ms)

    def _invalidate_preview(self) -> None:
        """Discard queued/in-flight output after a stream or processing failure."""
        with self._preview_ready:
            self._pending_preview = None
            self._preview_epoch += 1
            self._preview_ready.notify_all()

    def _begin_connection(self) -> int:
        """Return a generation token that owns frames from one source session."""
        with self._generation_lock, self._frame_ready:
            self._connection_generation += 1
            self._latest_frame = None
            self._frame_ready.notify_all()
            return self._connection_generation

    def _invalidate_connection(self) -> None:
        """Make every frame still processing from the current source session stale."""
        with self._generation_lock, self._frame_ready:
            self._connection_generation += 1
            self._latest_frame = None
            self._frame_ready.notify_all()

    def _connection_is_current(self, generation: int) -> bool:
        with self._generation_lock:
            return generation == self._connection_generation

    def _update_snapshot_for_generation(
        self,
        generation: int,
        **changes: Any,
    ) -> CameraSnapshot | None:
        """Publish detector state only while its source session is still current."""
        with self._generation_lock:
            if generation != self._connection_generation:
                return None
            return self._update_snapshot(**changes)

    def _queue_preview_for_generation(
        self,
        generation: int,
        frame: np.ndarray,
        debug_detections: tuple[dict[str, Any], ...],
    ) -> bool:
        with self._generation_lock:
            if generation != self._connection_generation:
                return False
            self._queue_preview(frame, debug_detections)
            return True

    def _capture_frames(self) -> None:
        """Continuously drain RTSP and retry even when the initial open fails."""
        sequence = 0
        try:
            while not self._stop_event.is_set():
                self._frame_health.reset()
                connection_generation = self._begin_connection()
                camera = make_camera_source(
                    self.config.source,
                    width=self.config.width,
                    height=self.config.height,
                    fps=self.config.fps,
                    read_timeout_s=self._read_timeout_s,
                    prefer_native_resolution=self.config.resolution_mode == "auto",
                )
                self._camera = camera
                failure: Exception | None = None
                try:
                    with camera:
                        self._record_decode_backend(camera)
                        output_fps_capped = bool(getattr(camera, "output_fps_capped", False))
                        frame_interval_s = 1.0 / self.config.fps
                        early_tolerance_s = min(frame_interval_s * 0.1, 0.01)
                        next_publish_at: float | None = None
                        for frame, captured_at_s in camera:
                            if self._stop_event.is_set():
                                break
                            # A hardware backend can transparently fall back after
                            # the first read. Keep telemetry aligned with reality.
                            self._record_decode_backend(camera)
                            capture_tick = time.perf_counter()
                            self._record_capture_performance(frame, capture_tick)
                            if not output_fps_capped:
                                if next_publish_at is None:
                                    next_publish_at = capture_tick + frame_interval_s
                                else:
                                    earliest_publish_at = next_publish_at - early_tolerance_s
                                    if capture_tick < earliest_publish_at and not math.isclose(
                                        capture_tick,
                                        earliest_publish_at,
                                        rel_tol=0.0,
                                        abs_tol=1e-9,
                                    ):
                                        self._record_skipped_frames(1)
                                        continue
                                    if capture_tick < next_publish_at:
                                        next_publish_at += frame_interval_s
                                    else:
                                        elapsed_intervals = int(
                                            (capture_tick - next_publish_at) / frame_interval_s
                                        )
                                        next_publish_at += (
                                            elapsed_intervals + 1
                                        ) * frame_interval_s
                            sequence += 1
                            received_at = time.time()
                            with self._generation_lock:
                                if connection_generation != self._connection_generation:
                                    continue
                                with self._frame_ready:
                                    self._frame_health.observe(frame, sequence, received_at)
                                    self._latest_frame = (
                                        frame,
                                        captured_at_s,
                                        sequence,
                                        connection_generation,
                                    )
                                    self._update_snapshot(
                                        last_frame_at=received_at,
                                        last_content_change_at=(
                                            self._frame_health.last_content_change_at
                                        ),
                                    )
                                    self._frame_ready.notify()
                        if not self._stop_event.is_set():
                            failure = RuntimeError("Camera stream ended unexpectedly")
                except Exception as exc:
                    failure = exc
                finally:
                    if failure is not None and not self._stop_event.is_set():
                        self._invalidate_connection()
                    # ``__exit__`` is not called when ``open()`` fails inside
                    # ``__enter__``. Release again here so partial resources
                    # are cleaned in both the initial-failure and normal paths.
                    camera.release()
                    if self._camera is camera:
                        self._camera = None

                if self._stop_event.is_set():
                    break
                if failure is not None:
                    self._reconnect_count += 1
                    self._report_camera_error(
                        failure,
                        invalidate_connection=False,
                    )
                LOGGER.info(
                    "Camera %s will reconnect in %.1f seconds",
                    self.config.camera_id,
                    self._reconnect_delay_s,
                )
                # Event.wait() makes a long retry delay immediately
                # interruptible when the server is shutting down.
                self._stop_event.wait(self._reconnect_delay_s)
        finally:
            self._camera = None
            with self._frame_ready:
                self._capture_finished = True
                self._frame_ready.notify_all()

    def _process_frames(self) -> None:
        """Detect on newest frames only; deliberately skip backlog to bound latency."""
        frame_count = 0
        window_started = time.monotonic()
        measured_fps = 0.0
        last_sequence = 0
        detector_settings = self._detector_configuration()
        detector: object | None = None
        try:
            try:
                detector = self._create_detector(detector_settings)
                self._record_detector_runtime(detector, detector_settings)
            except Exception as exc:
                self._handle_processing_error(exc)
                self._restart_requested.set()
                return
            while not self._stop_event.is_set():
                frame_data = self._next_frame(last_sequence)
                if frame_data is None:
                    break
                frame, captured_at_s, sequence, connection_generation = frame_data
                skipped_frames = max(0, sequence - last_sequence - 1)
                last_sequence = sequence
                now = time.monotonic()
                self._record_skipped_frames(skipped_frames)

                frame_count += 1
                elapsed = now - window_started
                current_fps = frame_count / elapsed if elapsed > 0.0 else 0.0
                if elapsed >= 1.0:
                    measured_fps = current_fps
                    frame_count = 0
                    window_started = now
                fps = measured_fps if measured_fps > 0.0 else current_fps

                pipeline_started = time.perf_counter()
                try:
                    requested_settings = self._detector_configuration()
                    if requested_settings != detector_settings:
                        replacement = self._create_detector(requested_settings)
                        previous = detector
                        detector = replacement
                        detector_settings = requested_settings
                        try:
                            self._record_detector_runtime(detector, detector_settings)
                        finally:
                            _close_detector(previous)
                    snapshot = self._process_one_frame(
                        detector,
                        frame,
                        captured_at_s,
                        sequence,
                        fps,
                        now,
                        connection_generation=connection_generation,
                    )
                except Exception as exc:
                    handled = self._handle_processing_error(
                        exc,
                        connection_generation=connection_generation,
                    )
                    if not handled:
                        continue
                    if self._restart_requested.is_set():
                        break
                    self._stop_event.wait(self._processing_retry_delay_s)
                    continue

                pipeline_finished = time.perf_counter()
                if snapshot is None:
                    continue
                self._record_processed_performance(
                    pipeline_finished,
                    (pipeline_finished - pipeline_started) * 1000.0,
                )
                self._consecutive_processing_failures = 0
                self._last_processing_error = None
                self._last_processed_frame_at = snapshot.last_processed_frame_at

            if self._stop_event.is_set():
                self._update_snapshot(state="stopped")
        finally:
            try:
                _close_detector(detector)
            except Exception:
                LOGGER.exception("Camera %s detector cleanup failed", self.config.camera_id)

    def _create_detector(self, settings: tuple[int, float]) -> AprilTagDetector:
        threads, quad_decimate = settings
        return AprilTagDetector(
            family=self.config.family,
            threads=threads,
            quad_decimate=quad_decimate,
            refine_edges=self.config.refine_edges,
            minimum_decision_margin=self.config.minimum_decision_margin,
        )

    def _next_frame(self, last_sequence: int) -> tuple[np.ndarray, float, int, int] | None:
        """Wait for one newer captured frame, or return when capture has stopped."""
        with self._frame_ready:
            while (
                not self._stop_event.is_set()
                and (self._latest_frame is None or self._latest_frame[2] == last_sequence)
                and not self._capture_finished
            ):
                self._frame_ready.wait(timeout=0.25)
            if self._stop_event.is_set():
                return None
            if self._latest_frame is not None and self._latest_frame[2] != last_sequence:
                return self._latest_frame
            return None

    def _process_one_frame(
        self,
        detector: AprilTagDetector,
        frame: np.ndarray,
        captured_at_s: float,
        sequence: int,
        fps: float,
        monotonic_now: float,
        *,
        connection_generation: int | None = None,
    ) -> CameraSnapshot | None:
        """Process one frame; errors are recovered by the enclosing worker loop."""
        if connection_generation is None:
            with self._generation_lock:
                connection_generation = self._connection_generation
        processed_at = time.time()
        detector_rois = self.config.detector_rois()
        multi_roi = len(detector_rois) > 1
        combined_detections: list[TagDetection] = []
        preview_patches: list[tuple[np.ndarray, int, int]] = []
        detector_started = time.perf_counter()
        for roi in detector_rois:
            x0, y0, x1, y1 = roi.bounds(frame.shape)
            patch = frame[y0:y1, x0:x1]
            preview_patches.append((patch, x0, y0))
            packet = FramePacket(
                frame_bgr=patch,
                captured_at_s=captured_at_s,
                sequence=sequence,
            )
            raw = detector.detect(packet)
            combined_detections.extend(
                _translate_detection(detection, x0, y0)
                for detection in raw
                if self.config.detects(detection.tag_id)
            )
        detector_latency_ms = (time.perf_counter() - detector_started) * 1000.0
        self._record_stage_latencies(detector_latency_ms, None)
        # Geometry evidence uses the largest ROI (or full frame when the
        # detector covers the whole source).
        largest_patch, _, _ = max(
            preview_patches,
            key=lambda item: item[0].shape[0] * item[0].shape[1],
        )
        roi_height, roi_width = largest_patch.shape[:2]
        self._record_detector_geometry(roi_width, roi_height)
        self._record_tag_edge_evidence(combined_detections)
        detections = list(combined_detections)
        accepted_detections = [
            detection for detection in detections if self.config.accepts(detection.tag_id)
        ]
        preview_requested = self._has_preview_clients()
        if multi_roi or not preview_patches:
            preview_patch = frame
            preview_offset_x, preview_offset_y = 0, 0
        else:
            preview_patch, preview_offset_x, preview_offset_y = preview_patches[0]
        debug_detections = (
            tuple(
                _debug_detection_summary(
                    detection,
                    frame_width=preview_patch.shape[1],
                    frame_height=preview_patch.shape[0],
                    x_offset=preview_offset_x,
                    y_offset=preview_offset_y,
                )
                for detection in detections
            )
            if preview_requested
            else ()
        )
        # Detector work stays outside this lock. The externally visible commit
        # is linearized against disconnect invalidation as one operation.
        with self._generation_lock:
            if connection_generation != self._connection_generation:
                return None
            if not self._report_observations(
                accepted_detections,
                connection_generation=connection_generation,
            ):
                return None
            if self._cycle_callback is not None:
                if connection_generation != self._connection_generation:
                    return None
                self._cycle_callback(
                    self.config,
                    detections,
                    monotonic_now,
                    sequence,
                    frame.shape[1],
                    frame.shape[0],
                )
            if connection_generation != self._connection_generation:
                return None
            snapshot = self._update_snapshot_for_generation(
                connection_generation,
                detected=tuple(_detection_summary(detection) for detection in detections),
                fps=fps,
                state="online",
                error=None,
                last_content_change_at=self._frame_health.last_content_change_at,
                last_processed_frame_at=processed_at,
                consecutive_processing_failures=0,
                source_width=frame.shape[1],
                source_height=frame.shape[0],
            )
            if snapshot is None:
                return None
            if preview_requested:
                self._queue_preview_for_generation(
                    connection_generation,
                    preview_patch,
                    debug_detections,
                )
            return snapshot

    def _handle_processing_error(
        self,
        exc: Exception,
        *,
        connection_generation: int | None = None,
    ) -> bool:
        """Keep the thread alive while making unsafe occupancy state visible."""
        with self._generation_lock:
            if self._stop_event.is_set() or (
                connection_generation is not None
                and connection_generation != self._connection_generation
            ):
                return False
            self._invalidate_preview()
            self._consecutive_processing_failures += 1
            self._last_processing_error = type(exc).__name__
            LOGGER.warning(
                "Camera %s frame processing failed (%d/%d): %s",
                self.config.camera_id,
                self._consecutive_processing_failures,
                self._processing_failure_limit,
                self._last_processing_error,
            )
            self._update_snapshot(
                jpeg=None,
                detected=(),
                fps=0.0,
                state="error",
                error="Không thể xử lý frame camera. Hệ thống đang thử lại.",
                last_processed_frame_at=self._last_processed_frame_at,
                consecutive_processing_failures=self._consecutive_processing_failures,
                debug_detections=(),
                frame_width=0,
                frame_height=0,
                jpeg_sequence=None,
                jpeg_published_at=None,
            )
            if self._consecutive_processing_failures == self._processing_failure_limit:
                LOGGER.error(
                    "Camera %s reached the processing failure limit; requesting restart",
                    self.config.camera_id,
                )
                self._restart_requested.set()
            return True

    def _report_camera_error(
        self,
        exc: Exception,
        *,
        invalidate_connection: bool = True,
    ) -> None:
        """Publish a reconnect-safe error snapshot without exposing secrets."""
        if not self._stop_event.is_set():
            if invalidate_connection:
                self._invalidate_connection()
            self._invalidate_preview()
            LOGGER.warning("Camera %s unavailable: %s", self.config.camera_id, exc)
            self._update_snapshot(
                jpeg=None,
                detected=(),
                last_frame_at=None,
                fps=0.0,
                state="error",
                error="Mất kết nối camera. Hệ thống đang tự kết nối lại.",
                last_content_change_at=None,
                debug_detections=(),
                frame_width=0,
                frame_height=0,
                jpeg_sequence=None,
                jpeg_published_at=None,
            )

    def _report_observations(
        self,
        detections: list[TagDetection],
        *,
        connection_generation: int | None = None,
    ) -> bool:
        """Emit live presence callbacks for one processed frame."""
        for detection in detections:
            if connection_generation is not None and not self._connection_is_current(
                connection_generation
            ):
                return False
            if self._presence_callback is not None:
                self._presence_callback(self.config, detection)
        return True


def _close_detector(detector: object | None) -> None:
    """Close a detector explicitly while remaining compatible with test doubles."""
    close = getattr(detector, "close", None)
    if callable(close):
        close()


def _detection_summary(detection: TagDetection) -> dict[str, Any]:
    return {
        "id": detection.tag_id,
        "margin": round(float(detection.decision_margin), 1),
    }


def _debug_detection_summary(
    detection: TagDetection,
    *,
    frame_width: int,
    frame_height: int,
    x_offset: int = 0,
    y_offset: int = 0,
) -> dict[str, Any]:
    """Return detector geometry in the same ROI-local space as the preview."""
    offset = np.array([x_offset, y_offset], dtype=np.float64)
    corners = detection.corners_px - offset
    center = detection.center_px - offset
    edge_vectors = np.roll(corners, -1, axis=0) - corners
    edge_lengths = np.linalg.norm(edge_vectors, axis=1)
    x_coordinates = corners[:, 0]
    y_coordinates = corners[:, 1]
    polygon_area = 0.5 * abs(
        np.dot(x_coordinates, np.roll(y_coordinates, -1))
        - np.dot(y_coordinates, np.roll(x_coordinates, -1))
    )
    bounding_width = float(np.max(x_coordinates) - np.min(x_coordinates))
    bounding_height = float(np.max(y_coordinates) - np.min(y_coordinates))
    frame_area = max(1, frame_width * frame_height)
    return {
        "id": detection.tag_id,
        "family": detection.family,
        "margin": round(float(detection.decision_margin), 1),
        "hamming": int(detection.hamming),
        "edge_px": round(float(np.mean(edge_lengths)), 1),
        "width_px": round(bounding_width, 1),
        "height_px": round(bounding_height, 1),
        "area_px2": round(float(polygon_area), 1),
        "coverage_pct": round(float(polygon_area) * 100 / frame_area, 3),
        "center_x_px": round(float(center[0]), 1),
        "center_y_px": round(float(center[1]), 1),
        "corners_px": [[round(float(x), 1), round(float(y), 1)] for x, y in corners.tolist()],
    }


def _translate_detection(detection: TagDetection, x_offset: int, y_offset: int) -> TagDetection:
    """Move ROI-local detector coordinates back into the full camera frame."""
    offset = np.array([x_offset, y_offset], dtype=np.float64)
    return dataclasses.replace(
        detection,
        corners_px=detection.corners_px + offset,
        center_px=detection.center_px + offset,
    )


def _minimum_tag_edge_px(detections: list[TagDetection]) -> float | None:
    """Return the shortest visible outer tag edge in ROI/source pixels."""
    shortest: float | None = None
    for detection in detections:
        corners = np.asarray(detection.corners_px, dtype=np.float64)
        if corners.shape != (4, 2):
            continue
        edges = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
        candidate = float(np.min(edges))
        if not np.isfinite(candidate) or candidate <= 0.0:
            continue
        shortest = candidate if shortest is None else min(shortest, candidate)
    return shortest


def _initial_auto_quad_decimate(config: CameraConfig, source_width: int) -> float:
    """Choose the configured detector work-width ceiling without changing capture."""
    required = (
        max(1, round(source_width * config.detector_max_roi_width_ratio()))
        / config.detector_initial_width
    )
    return next(
        (value for value in SUPPORTED_QUAD_DECIMATES if value >= required),
        SUPPORTED_QUAD_DECIMATES[-1],
    )


def _detector_thread_allocations(config: MonitoringConfig) -> dict[str, int]:
    """Allocate the host CPU budget before runtime latency evidence exists."""
    profiles = tuple(
        CameraPerformanceProfile(
            camera_id=camera.camera_id,
            source_width=camera.width,
            source_height=camera.height,
            target_fps=camera.fps,
            roi_width_ratio=camera.detector_max_roi_width_ratio(),
            roi_height_ratio=camera.detector_max_roi_height_ratio(),
            roi_area_ratio=camera.detector_roi_area(),
            current_threads=camera.threads,
            current_quad_decimate=(
                camera.quad_decimate
                if camera.performance_mode == "manual"
                else _initial_auto_quad_decimate(camera, camera.width)
            ),
            detector_max_width=camera.detector_max_width,
            minimum_working_tag_edge_px=camera.minimum_working_tag_edge_px,
            manual_threads=camera.threads if camera.performance_mode == "manual" else None,
            manual_quad_decimate=(
                camera.quad_decimate if camera.performance_mode == "manual" else None
            ),
        )
        for camera in config.cameras
        if camera.enabled
    )
    plan = AdaptivePerformanceController(maximum_threads_per_camera=4).plan(profiles)
    return {decision.camera_id: decision.threads for decision in plan.decisions}


class CameraMonitorManager:
    """Own active camera workers and apply configuration changes independently."""

    def __init__(
        self,
        config: MonitoringConfig,
        presence_callback: Callable[[CameraConfig, TagDetection], None] | None = None,
        cycle_callback: Callable[[CameraConfig, list[TagDetection], float, int, int, int], None]
        | None = None,
        health_transition_callback: (
            Callable[[str, str | None, str, str | None, float], None] | None
        ) = None,
    ) -> None:
        """Initialize worker ownership, supervision and adaptive planning."""
        self._lock = threading.RLock()
        self._config = config
        self._presence_callback = presence_callback
        self._cycle_callback = cycle_callback
        self._health_transition_callback = health_transition_callback
        self._health_states: dict[str, str] = {}
        self._workers: dict[str, CameraWorker] = {}
        # Browser preview connections outlive a worker restart.  Keep their
        # counts at manager level so a camera configuration/ROI save can hand
        # them to the newly created worker instead of leaving its JPEG output
        # disabled until the user refreshes the page.
        self._preview_clients: dict[str, int] = {}
        self._performance_controller = AdaptivePerformanceController(
            maximum_threads_per_camera=4,
        )
        self._last_performance_plan_at = 0.0
        self._supervisor_stop = threading.Event()
        self._supervisor_thread: threading.Thread | None = None

    @property
    def config(self) -> MonitoringConfig:
        """Return the current immutable manager configuration."""
        with self._lock:
            return self._config

    def start(self) -> None:
        """Start missing enabled workers and the singleton supervisor."""
        with self._lock:
            detector_threads = _detector_thread_allocations(self._config)
            created_workers: list[CameraWorker] = []
            for camera in self._config.cameras:
                if camera.enabled and camera.camera_id not in self._workers:
                    worker = CameraWorker(
                        camera,
                        self._presence_callback,
                        self._cycle_callback,
                        processing_failure_limit=self._config.camera_processing_failure_limit,
                        processing_retry_delay_s=self._config.camera_processing_retry_delay_s,
                        frozen_difference_threshold=(
                            self._config.camera_frozen_difference_threshold
                        ),
                        frozen_detection_enabled=self._config.camera_frozen_after_s > 0.0,
                        read_timeout_s=self._config.camera_read_timeout_s,
                        effective_detector_threads=detector_threads[camera.camera_id],
                    )
                    self._workers[camera.camera_id] = worker
                    created_workers.append(worker)
                    preview_clients = self._preview_clients.get(camera.camera_id, 0)
                    if preview_clients:
                        worker.add_preview_client(preview_clients)
            for worker in created_workers:
                worker.start()
            if self._supervisor_thread is None:
                self._supervisor_stop.clear()
                self._supervisor_thread = threading.Thread(
                    target=self._supervise,
                    name="apriltag-camera-supervisor",
                )
                self._supervisor_thread.start()
        self._apply_performance_plan()

    def replace_config(self, config: MonitoringConfig) -> None:
        """Apply camera changes without interrupting unchanged workers."""
        with self._lock:
            old_detector_threads = _detector_thread_allocations(self._config)
            new_detector_threads = _detector_thread_allocations(config)
            enabled_cameras = {
                camera.camera_id: camera for camera in config.cameras if camera.enabled
            }
            worker_settings_changed = (
                config.camera_processing_failure_limit
                != self._config.camera_processing_failure_limit
                or config.camera_processing_retry_delay_s
                != self._config.camera_processing_retry_delay_s
                or config.camera_frozen_difference_threshold
                != self._config.camera_frozen_difference_threshold
                or (config.camera_frozen_after_s > 0.0)
                != (self._config.camera_frozen_after_s > 0.0)
                or config.camera_read_timeout_s != self._config.camera_read_timeout_s
            )
            retained_workers = {
                camera_id: worker
                for camera_id, worker in self._workers.items()
                if (
                    not worker_settings_changed
                    and camera_id in enabled_cameras
                    and worker.config == enabled_cameras[camera_id]
                    and old_detector_threads.get(camera_id)
                    == new_detector_threads.get(camera_id)
                )
            }
            workers_to_stop = tuple(
                worker
                for camera_id, worker in self._workers.items()
                if camera_id not in retained_workers
            )
            self._workers = retained_workers
            self._config = config
            self._preview_clients = {
                camera_id: count
                for camera_id, count in self._preview_clients.items()
                if camera_id in enabled_cameras and count > 0
            }
        for worker in workers_to_stop:
            worker.stop()
        for worker in workers_to_stop:
            worker.join()
        self.start()

    def update_config(self, config: MonitoringConfig) -> None:
        """Persist non-camera settings without interrupting live detection."""
        with self._lock:
            self._config = config

    def close(self) -> None:
        """Stop supervision first, then stop and join every camera worker."""
        with self._lock:
            # Serialize shutdown with the final attach/start section of a
            # concurrent worker restart.
            self._supervisor_stop.set()
            supervisor = self._supervisor_thread
        if supervisor is not None and supervisor.ident is not None:
            supervisor.join(timeout=2.0)
        with self._lock:
            workers = tuple(self._workers.values())
            self._workers = {}
            self._supervisor_thread = None
        for worker in workers:
            worker.stop()
        for worker in workers:
            worker.join()

    def status(self) -> list[dict[str, Any]]:
        """Return redacted UI/API telemetry for configured cameras."""
        with self._lock:
            monitoring_config = self._config
            config_by_id = {camera.camera_id: camera for camera in monitoring_config.cameras}
            workers = dict(self._workers)
        result = []
        for camera_id, camera_config in config_by_id.items():
            worker = workers.get(camera_id)
            snapshot = (
                worker.snapshot()
                if worker is not None
                else CameraSnapshot(
                    None,
                    (),
                    None,
                    0.0,
                    "disabled",
                    None,
                )
            )
            health = self._worker_health(worker)
            performance = self._worker_performance(worker, camera_config)
            result.append(
                {
                    "id": camera_config.camera_id,
                    "label": camera_config.label,
                    "zone": camera_config.zone,
                    "enabled": camera_config.enabled,
                    "tag_ids": list(camera_config.tag_ids),
                    "state": self._runtime_state(snapshot, health, monitoring_config),
                    "error": snapshot.error,
                    "fps": round(snapshot.fps, 1),
                    "source_width": snapshot.source_width,
                    "source_height": snapshot.source_height,
                    "source_resolution": (
                        f"{snapshot.source_width or camera_config.width}x"
                        f"{snapshot.source_height or camera_config.height}"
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
                    "overlay": {
                        "frame_width": snapshot.frame_width,
                        "frame_height": snapshot.frame_height,
                        "detections": list(snapshot.debug_detections),
                    },
                    "has_frame": snapshot.jpeg is not None,
                }
            )
        return result

    def _supervise(self) -> None:
        """Restart failed/stale workers without relying on a browser status poll."""
        while not self._supervisor_stop.wait(timeout=0.25):
            if time.monotonic() - self._last_performance_plan_at >= 1.0:
                self._apply_performance_plan()
            self._restart_unhealthy_workers()

    def _apply_performance_plan(self) -> None:
        """Apply one host-wide adaptive detector plan to live workers."""
        with self._lock:
            config_by_id = {camera.camera_id: camera for camera in self._config.cameras}
            workers = dict(self._workers)
        profiles: list[CameraPerformanceProfile] = []
        for camera_id, worker in workers.items():
            camera = config_by_id.get(camera_id)
            if camera is None or not camera.enabled:
                continue
            snapshot_for_worker = getattr(worker, "snapshot", None)
            performance_for_worker = getattr(worker, "performance", None)
            apply_plan = getattr(worker, "apply_performance_plan", None)
            if not (
                callable(snapshot_for_worker)
                and callable(performance_for_worker)
                and callable(apply_plan)
            ):
                continue
            snapshot = snapshot_for_worker()
            performance = performance_for_worker()
            profiles.append(
                CameraPerformanceProfile(
                    camera_id=camera_id,
                    source_width=snapshot.source_width or camera.width,
                    source_height=snapshot.source_height or camera.height,
                    target_fps=camera.fps,
                    roi_width_ratio=camera.detector_max_roi_width_ratio(),
                    roi_height_ratio=camera.detector_max_roi_height_ratio(),
                    roi_area_ratio=camera.detector_roi_area(),
                    current_threads=max(1, int(performance["effective_detector_threads"] or 1)),
                    current_quad_decimate=float(
                        performance["effective_quad_decimate"] or 1.0
                    ),
                    observed_detector_latency_ms=performance["detector_latency_ms"],
                    observed_minimum_tag_edge_px=performance["minimum_observed_tag_edge_px"],
                    detector_max_width=camera.detector_max_width,
                    minimum_working_tag_edge_px=camera.minimum_working_tag_edge_px,
                    manual_threads=camera.threads if camera.performance_mode == "manual" else None,
                    manual_quad_decimate=(
                        camera.quad_decimate if camera.performance_mode == "manual" else None
                    ),
                )
            )
        if not profiles:
            return
        try:
            plan = self._performance_controller.plan(profiles)
        except (TypeError, ValueError) as exc:
            LOGGER.warning("Could not plan adaptive detector performance: %s", exc)
            return
        for decision in plan.decisions:
            worker = workers.get(decision.camera_id)
            apply_plan = getattr(worker, "apply_performance_plan", None)
            if callable(apply_plan):
                apply_plan(decision, plan)
        self._last_performance_plan_at = time.monotonic()

    def _restart_unhealthy_workers(self) -> None:
        """Restart dead/stale pipelines and publish every health transition."""
        with self._lock:
            config = self._config
            workers = dict(self._workers)
        for camera_id, worker in workers.items():
            health = self._worker_health(worker)
            if health is None:
                continue
            snapshot = worker.snapshot()
            state = self._runtime_state(snapshot, health, config)
            self._emit_health_transition(camera_id, state, snapshot.error)
            if (
                health.restart_requested
                or not health.capture_thread_alive
                or not health.processing_thread_alive
                or state in {"stale", "processing_stale"}
            ):
                self._restart_worker(camera_id, worker)

    @staticmethod
    def _runtime_state(
        snapshot: CameraSnapshot,
        health: CameraWorkerHealth | None,
        config: MonitoringConfig,
    ) -> str:
        """Derive an externally visible state without restarting a slow start."""
        state = runtime_state(
            snapshot.state,
            snapshot.last_frame_at,
            stale_after_s=config.camera_stale_after_s,
            last_content_change_at=snapshot.last_content_change_at,
            frozen_after_s=config.camera_frozen_after_s,
            last_processed_frame_at=snapshot.last_processed_frame_at,
            processing_stale_after_s=config.camera_processing_stale_after_s,
            processing_thread_alive=(
                health.processing_thread_alive if health is not None else False
            ),
        )
        if (
            state == "starting"
            and snapshot.last_frame_at is None
            and health is not None
            and health.started_at is not None
            and time.monotonic() - health.started_at >= config.camera_startup_grace_s
        ):
            return "stale"
        return state

    def _emit_health_transition(self, camera_id: str, state: str, reason: str | None) -> None:
        """Health observers must never be able to stop the supervisor."""
        with self._lock:
            old_state = self._health_states.get(camera_id)
            if old_state == state:
                return
            self._health_states[camera_id] = state
        if self._health_transition_callback is not None:
            try:
                self._health_transition_callback(
                    camera_id, old_state, state, reason, time.monotonic()
                )
            except Exception:
                LOGGER.exception("Camera health transition callback failed")

    def _restart_worker(self, camera_id: str, old_worker: CameraWorker) -> None:
        """Replace one unhealthy worker while preserving preview subscriptions."""
        with self._lock:
            if self._workers.get(camera_id) is not old_worker:
                return
            self._workers.pop(camera_id)
        old_worker.stop()
        old_worker.join()
        with self._lock:
            if self._supervisor_stop.is_set() or self._workers.get(camera_id) is not None:
                return
            config = self._config
            camera = next(
                (item for item in config.cameras if item.camera_id == camera_id),
                None,
            )
            if camera is None or not camera.enabled:
                return
            replacement = CameraWorker(
                camera,
                self._presence_callback,
                self._cycle_callback,
                processing_failure_limit=config.camera_processing_failure_limit,
                processing_retry_delay_s=config.camera_processing_retry_delay_s,
                frozen_difference_threshold=config.camera_frozen_difference_threshold,
                frozen_detection_enabled=config.camera_frozen_after_s > 0.0,
                read_timeout_s=config.camera_read_timeout_s,
                effective_detector_threads=_detector_thread_allocations(config)[camera_id],
            )
            # A stream handler can disconnect while the old worker is stopping.
            # Read the manager-owned count only when attaching the replacement.
            preview_clients = self._preview_clients.get(camera_id, 0)
            if preview_clients:
                replacement.add_preview_client(preview_clients)
            self._workers[camera_id] = replacement
            # Keep attach and start atomic with respect to replace_config/close.
            replacement.start()

    @staticmethod
    def _worker_health(worker: object | None) -> CameraWorkerHealth | None:
        health = getattr(worker, "health", None)
        return health() if callable(health) else None

    @staticmethod
    def _worker_performance(worker: object | None, config: CameraConfig) -> dict[str, Any]:
        get_performance = getattr(worker, "performance", None)
        if callable(get_performance):
            return get_performance()
        return {
            "capture_fps": 0.0,
            "processing_fps": 0.0,
            "detector_latency_ms": None,
            "pipeline_latency_ms": None,
            "jpeg_latency_ms": None,
            "captured_frames": 0,
            "processed_frames": 0,
            "skipped_frames": 0,
            "frame_bytes": 0,
            "preview_clients": 0,
            "configured_fps": config.fps,
            "performance_mode": config.performance_mode,
            "decode_backend": None,
            "decode_fallback_reason": None,
            "detector_backend": None,
            "effective_detector_threads": 0,
            "effective_detector_width": 0,
            "effective_detector_height": 0,
            "effective_quad_decimate": (
                1.0 if config.performance_mode == "auto" else config.quad_decimate
            ),
            "detector_scale": 0.0,
            "adaptive_state": ("disabled" if not config.enabled else "starting"),
            "adaptive_reason": ("camera_disabled" if not config.enabled else "worker_starting"),
        }

    def source_jpeg_for(self, camera_id: str) -> bytes | None:
        """Return a full-frame JPEG only for the ROI configuration screen."""
        with self._lock:
            worker = self._workers.get(camera_id)
        return worker.source_jpeg() if worker is not None else None

    def snapshot_for(self, camera_id: str) -> CameraSnapshot | None:
        """Return the latest immutable frame state for a camera stream client."""
        with self._lock:
            worker = self._workers.get(camera_id)
        return worker.snapshot() if worker is not None else None

    def scan_camera(self, camera_id: str) -> list[dict[str, Any]]:
        """One-shot full-frame scan: return tag centres/corners for ROI setup.

        Opens a temporary FFmpeg source at the camera's configured resolution,
        reads a fresh frame, and runs the detector at full quality (decimate
        1.0) so the WebUI can propose tight detector ROIs around each tag.
        """
        with self._lock:
            camera = next(
                (item for item in self._config.cameras if item.camera_id == camera_id),
                None,
            )
        if camera is None or not camera.enabled:
            return []
        detector = AprilTagDetector(
            family=camera.family,
            threads=camera.threads,
            quad_decimate=1.0,
            refine_edges=camera.refine_edges,
            minimum_decision_margin=10.0,
        )
        try:
            try:
                source = make_camera_source(
                    camera.source,
                    width=camera.width,
                    height=camera.height,
                    fps=camera.fps,
                    read_timeout_s=self._config.camera_read_timeout_s,
                    prefer_native_resolution=True,
                )
            except (OSError, RuntimeError) as exc:
                LOGGER.warning("Camera %s scan open failed: %s", camera_id, exc)
                return []
            with source:
                for _attempt in range(3):
                    frame, _at = source.read()
                    if frame is None:
                        continue
                    packed = FramePacket(frame, time.monotonic(), 0)
                    detections = detector.detect(packed)
                    height, width = frame.shape[:2]
                    return [
                        {
                            "tag_id": det.tag_id,
                            "center": [
                                float(det.center_px[0]) / max(1, width),
                                float(det.center_px[1]) / max(1, height),
                            ],
                            "width": width,
                            "height": height,
                            "margin": round(float(det.decision_margin), 1),
                        }
                        for det in detections
                    ]
            return []
        finally:
            _close_detector(detector)

    def add_preview_client(self, camera_id: str, delta: int) -> bool:
        """Update demand-driven JPEG subscribers for one configured camera."""
        with self._lock:
            worker = self._workers.get(camera_id)
            current = self._preview_clients.get(camera_id, 0)
            # During a worker restart, existing MJPEG handlers still need to
            # release their manager-owned subscription even though the worker
            # has temporarily been removed from ``_workers``.
            if worker is None and (delta >= 0 or current <= 0):
                return False
            count = max(0, current + delta)
            if count:
                self._preview_clients[camera_id] = count
            else:
                self._preview_clients.pop(camera_id, None)
        if worker is not None:
            worker.add_preview_client(delta)
        return True
