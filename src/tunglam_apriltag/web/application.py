"""Application service that joins monitoring, warehouse state and MQTT output."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

from tunglam_apriltag import __version__
from tunglam_apriltag.camera.manager import (
    CameraConfig,
    CameraMonitorManager,
    MonitoringConfig,
    load_monitoring_config,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)
from tunglam_apriltag.models import TagDetection
from tunglam_apriltag.output import (
    OutputPublisher,
    mqtt_topic_for,
    output_config_from_mapping,
    output_config_to_mapping,
)
from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.registry import SlotRegistry
from tunglam_apriltag.warehouse.slot_observer import TagPresenceIndex
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine
from tunglam_apriltag.web.security import CAMERA_ADMIN_COOKIE, SessionStore


def _configured_tag_ids(config: MonitoringConfig) -> tuple[int, ...]:
    """Return the warehouse grid IDs accepted by the legacy presence index."""
    return config.warehouse.tag_ids()


def _slot_registry(config: MonitoringConfig) -> SlotRegistry:
    """Prefer explicit schema-v2 views and fall back to the legacy grid."""
    if config.slots:
        return SlotRegistry(
            config.slots,
            camera_ids=(camera.camera_id for camera in config.cameras),
            rows=config.warehouse.rows,
            columns=config.warehouse.columns,
        )
    return SlotRegistry.from_legacy(config.warehouse, config.cameras)


@dataclasses.dataclass(frozen=True)
class WarehouseRuntime:
    """One immutable pairing of registry and the state bound to that registry."""

    registry: SlotRegistry
    engine: SlotStateEngine


class WebUiApplication:
    """Authenticated application service; it has no HTTP or HTML dependency."""

    def __init__(
        self,
        config_path: Path | str,
        token: str,
        session_seconds: int = 1800,
        camera_admin_token: str | None = None,
    ) -> None:
        """Compose security, camera, warehouse and MQTT services."""
        self.config_path = Path(config_path).resolve()
        # Uptime includes dependency/configuration startup and must not jump
        # when the system clock changes.
        self._started_at = time.monotonic()
        self.sessions = SessionStore(token, session_seconds)
        self.camera_admin_sessions = SessionStore(
            camera_admin_token or token,
            session_seconds,
            cookie_name=CAMERA_ADMIN_COOKIE,
        )
        config = load_monitoring_config(self.config_path)
        self.presence = TagPresenceIndex(config.presence_timeout_s, _configured_tag_ids(config))
        registry = _slot_registry(config)
        self._warehouse_runtime_lock = threading.RLock()
        self._warehouse_runtime = WarehouseRuntime(registry, SlotStateEngine(registry))
        self._camera_runtime_lock = threading.RLock()
        self._camera_runtime_states = {
            camera.camera_id: "starting" if camera.enabled else "disabled"
            for camera in config.cameras
        }
        self.manager = CameraMonitorManager(
            config,
            presence_callback=self._record_presence,
            cycle_callback=self._record_cycle,
            health_transition_callback=self._record_health_transition,
        )
        self._output_sequence_lock = threading.Lock()
        self._output_sequence = 0
        self._output_publisher = OutputPublisher(
            config.integration,
            self._output_payloads,
            self._output_topic,
        )
        self._lifecycle_lock = threading.Lock()
        self._running = False
        self._closed = False

    def start(self) -> None:
        """Start monitoring and MQTT output after the HTTP socket binds."""
        with self._lifecycle_lock:
            if self._closed:
                raise RuntimeError("WebUI application is already closed")
            if self._running:
                return
            self.manager.start()
            try:
                self._output_publisher.start()
            except Exception:
                self._output_publisher.close()
                self.manager.close()
                raise
            self._running = True

    def close(self) -> None:
        """Stop all camera and MQTT background services."""
        with self._lifecycle_lock:
            if self._closed:
                return
            self._closed = True
        self._output_publisher.close()
        self.manager.close()

    @property
    def slot_registry(self) -> SlotRegistry:
        """Compatibility accessor for callers that only need the registry."""
        with self._warehouse_runtime_lock:
            return self._warehouse_runtime.registry

    @property
    def slot_engine(self) -> SlotStateEngine:
        """Compatibility accessor for callers that only need the state engine."""
        with self._warehouse_runtime_lock:
            return self._warehouse_runtime.engine

    def authorized(self, cookie_header: str | None) -> bool:
        """Check the primary WebUI session cookie."""
        return self.sessions.authorized(cookie_header)

    def login(self, token: Any, client_ip: str) -> str | None:
        """Exchange a valid primary token for an in-memory session ID."""
        return self.sessions.login(token, client_ip)

    def camera_authorized(self, cookie_header: str | None) -> bool:
        """Check the additional camera-administrator session cookie."""
        return self.camera_admin_sessions.authorized(cookie_header)

    def camera_login(self, token: Any, client_ip: str) -> str | None:
        """Exchange the camera-admin token for its separate session ID."""
        return self.camera_admin_sessions.login(token, client_ip)

    def logout(self, cookie_header: str | None) -> None:
        """Invalidate both privilege levels represented by the cookie header."""
        self.sessions.logout(cookie_header)
        self.camera_admin_sessions.logout(cookie_header)

    def cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        """Build the primary Set-Cookie value for login or logout."""
        return self.sessions.cookie_header(session_id, clear=clear)

    def camera_cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        """Build the administrator Set-Cookie value for login or logout."""
        return self.camera_admin_sessions.cookie_header(session_id, clear=clear)

    def config(self, *, include_camera_sources: bool = True) -> dict[str, Any]:
        """Return serializable config, optionally redacting every source URL."""
        mapping = monitoring_config_to_mapping(self.manager.config)
        if not include_camera_sources:
            for camera in mapping["cameras"]:
                camera["source"] = ""
        return mapping

    def status(self) -> dict[str, Any]:
        """Build the redacted operational snapshot consumed by the overview."""
        cameras = self.manager.status()
        return {
            "version": __version__,
            "cameras": cameras,
            "warehouse": self._warehouse_status(cameras),
        }

    def integration_config(self) -> dict[str, Any]:
        """Return MQTT settings without returning the broker password."""
        integration = output_config_to_mapping(self.manager.config.integration)
        integration["warehouse_name"] = self.manager.config.warehouse.name
        try:
            integration["mqtt"]["topics"] = {
                kind: self._output_topic(kind) for kind in ("json", "bits")
            }
        except ValueError:
            integration["mqtt"]["topics"] = {}
        return {"integration": integration, "status": self._output_publisher.status()}

    def save_integration(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Persist and hot-apply outbound MQTT settings."""
        raw = payload.get("integration", payload)
        if not isinstance(raw, dict):
            raise ValueError("Request must contain an integration object")
        current = self.manager.config
        candidate_raw = dict(raw)
        if not candidate_raw.get("warehouse_id"):
            candidate_raw["warehouse_id"] = current.integration.warehouse_id
        mqtt_value = candidate_raw.get("mqtt", {})
        if not isinstance(mqtt_value, dict):
            raise ValueError("integration.mqtt must be an object")
        mqtt_raw = dict(mqtt_value)
        if not mqtt_raw.get("password") and current.integration.mqtt_password:
            mqtt_raw["password"] = current.integration.mqtt_password
        candidate_raw["mqtt"] = mqtt_raw
        candidate = output_config_from_mapping(candidate_raw)
        updated = dataclasses.replace(current, integration=candidate)
        save_monitoring_config(self.config_path, updated)
        self.manager.update_config(updated)
        self._output_publisher.update_config(candidate)
        return self.integration_config()

    def fms_output_status(self) -> dict[str, Any]:
        """Return the MQTT v2, row-major, two-bit state contract for FMS."""
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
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
            # Candidate states are deliberately non-authoritative. Publishing
            # either candidate as its previous stable value could make FMS act
            # on evidence that has not completed the confirmation policy.
            states.append(raw_state if raw_state in state_code_by_name else "UNKNOWN")
        state_bits = "".join(state_code_by_name[state] for state in states)
        with self._output_sequence_lock:
            self._output_sequence += 1
            sequence = self._output_sequence
        layout = "|".join(
            f"{index + 1}:{slot.slot_id}:{slot.row}:{slot.column}:{slot.tag_id}"
            for index, slot in enumerate(runtime.registry.slots)
        )
        layout_version = hashlib.sha256(layout.encode("utf-8")).hexdigest()[:12]
        return {
            "schema": "WAREHOUSE_STATUS_V1",
            "source_type": "vision",
            "company_id": self.manager.config.integration.company_id,
            "site_id": self.manager.config.integration.site_id,
            "warehouse_id": self.manager.config.integration.warehouse_id,
            "warehouse_name": self.manager.config.warehouse.name,
            "slot_count": len(states),
            "order": "left_to_right_top_to_bottom",
            "state_bits": state_bits,
            "states": states,
            "occupied_count": states.count("OCCUPIED"),
            "empty_count": states.count("EMPTY"),
            "unknown_count": states.count("UNKNOWN"),
            "fault_count": states.count("FAULT"),
            "sequence": sequence,
            "layout_version": layout_version,
            "generated_at": _utc(),
        }

    def _output_payloads(self) -> tuple[bytes, bytes]:
        """Encode one snapshot for both MQTT topics without advancing it twice."""

        status = self.fms_output_status()
        return (
            json.dumps(status, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            status["state_bits"].encode("ascii"),
        )

    def _output_payload(self, data_format: str) -> tuple[bytes, str]:
        """Compatibility adapter for internal diagnostics and older callers."""

        json_payload, bits_payload = self._output_payloads()
        if data_format in {"bitstring", "bits"}:
            return bits_payload, "text/plain; charset=utf-8"
        return json_payload, "application/json; charset=utf-8"

    def _output_topic(self, payload_kind: str) -> str:
        """Build the canonical topic for the current stable integration IDs."""
        integration = self.manager.config.integration
        return mqtt_topic_for(
            integration.company_id,
            integration.site_id,
            integration.warehouse_id,
            payload_kind,
        )

    def save_cameras(
        self,
        payload: dict[str, Any],
        *,
        include_camera_sources: bool = True,
    ) -> dict[str, Any]:
        """Persist camera and warehouse settings from the authenticated WebUI."""
        current = self.manager.config
        current_mapping = monitoring_config_to_mapping(current)
        cameras = payload.get("cameras", current_mapping["cameras"])
        if not isinstance(cameras, list):
            raise ValueError("Request must contain a cameras list")
        warehouse = payload.get("warehouse", current_mapping["warehouse"])
        slots = payload.get("slots", current_mapping["slots"])
        schema_version = payload.get(
            "schema_version", 2 if slots else current.schema_version
        )
        candidate = monitoring_config_from_mapping(
            {
                "schema_version": schema_version,
                "webui": {
                    "bind": current.bind,
                    "port": current.port,
                    "presence_timeout_s": current.presence_timeout_s,
                    "camera_stale_after_s": current.camera_stale_after_s,
                    "camera_startup_grace_s": current.camera_startup_grace_s,
                    "camera_processing_stale_after_s": current.camera_processing_stale_after_s,
                    "camera_read_timeout_s": current.camera_read_timeout_s,
                    "camera_frozen_after_s": current.camera_frozen_after_s,
                    "camera_frozen_difference_threshold": (
                        current.camera_frozen_difference_threshold
                    ),
                    "camera_processing_failure_limit": current.camera_processing_failure_limit,
                    "camera_processing_retry_delay_s": current.camera_processing_retry_delay_s,
                },
                "cameras": cameras,
                "warehouse": warehouse,
                "slots": slots,
                "integration": output_config_to_mapping(current.integration, include_secrets=True),
            }
        )
        candidate = dataclasses.replace(candidate, integration=current.integration)
        # A physical warehouse uses one printed family, so every detector
        # worker receives the family selected in the warehouse setup.
        candidate = dataclasses.replace(
            candidate,
            cameras=tuple(
                dataclasses.replace(camera, family=candidate.warehouse.family)
                for camera in candidate.cameras
            ),
        )
        new_registry = _slot_registry(candidate)
        new_runtime = WarehouseRuntime(new_registry, SlotStateEngine(new_registry))
        current_states = {
            camera["id"]: camera["state"] for camera in self.manager.status()
        }
        save_monitoring_config(self.config_path, candidate)
        self.presence.configure(candidate.presence_timeout_s, _configured_tag_ids(candidate))
        with self._warehouse_runtime_lock:
            self._warehouse_runtime = new_runtime
        with self._camera_runtime_lock:
            self._camera_runtime_states = {
                camera.camera_id: current_states.get(
                    camera.camera_id,
                    "starting" if camera.enabled else "disabled",
                )
                for camera in candidate.cameras
            }
        if candidate.cameras == current.cameras:
            self.manager.update_config(candidate)
        else:
            self.manager.replace_config(candidate)
        mapping = monitoring_config_to_mapping(candidate)
        if not include_camera_sources:
            for camera in mapping["cameras"]:
                camera["source"] = ""
        return mapping

    def source_jpeg_for(self, camera_id: str) -> bytes | None:
        """Return a one-shot full-source JPEG used by the ROI editor."""
        return self.manager.source_jpeg_for(camera_id)

    def scan_camera(self, camera_id: str) -> list[dict[str, object]]:
        """One-shot full-frame scan for detector ROI setup."""
        return self.manager.scan_camera(camera_id)

    def snapshot_for(self, camera_id: str):
        """Return the latest immutable worker snapshot for one camera."""
        return self.manager.snapshot_for(camera_id)

    def camera_debug(self, camera_id: str) -> dict[str, object] | None:
        """Return detector geometry only to the camera-management debug surface."""
        camera = next(
            (item for item in self.manager.config.cameras if item.camera_id == camera_id),
            None,
        )
        if camera is None:
            return None
        snapshot = self.manager.snapshot_for(camera_id)
        frame_width = snapshot.frame_width if snapshot and snapshot.frame_width else camera.width
        frame_height = (
            snapshot.frame_height if snapshot and snapshot.frame_height else camera.height
        )
        runtime = next(
            (item for item in self.manager.status() if item["id"] == camera_id),
            {},
        )
        return {
            "camera_id": camera_id,
            "frame_width": frame_width,
            "frame_height": frame_height,
            "has_frame": snapshot is not None and snapshot.jpeg is not None,
            "last_processed_frame_at": (
                snapshot.last_processed_frame_at if snapshot is not None else None
            ),
            "detections": list(snapshot.debug_detections) if snapshot is not None else [],
            "performance_mode": runtime.get("performance_mode", camera.performance_mode),
            "decode_backend": runtime.get("decode_backend"),
            "decode_fallback_reason": runtime.get("decode_fallback_reason"),
            "detector_backend": runtime.get("detector_backend"),
            "effective_detector_threads": runtime.get("effective_detector_threads"),
            "effective_detector_width": runtime.get("effective_detector_width"),
            "effective_detector_height": runtime.get("effective_detector_height"),
            "effective_quad_decimate": runtime.get("effective_quad_decimate"),
            "detector_scale": runtime.get("detector_scale"),
            "adaptive_state": runtime.get("adaptive_state"),
            "adaptive_reason": runtime.get("adaptive_reason"),
        }

    def add_preview_client(self, camera_id: str, delta: int) -> bool:
        """Register or release a browser so JPEG work is demand-driven."""
        return self.manager.add_preview_client(camera_id, delta)

    def slots(self) -> list[dict[str, object]]:
        """Authenticated slot detail view; never includes camera source URLs."""
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        return [self._slot_detail(slot.slot_id, runtime) for slot in runtime.registry.slots]

    def slot(self, slot_id: str) -> dict[str, object] | None:
        """Return one authenticated slot detail or None when unknown."""
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        if slot_id not in {slot.slot_id for slot in runtime.registry.slots}:
            return None
        return self._slot_detail(slot_id, runtime)

    def camera_health(self) -> list[dict[str, object]]:
        """Return the redacted health subset used by monitoring clients."""
        return [
            {
                key: camera[key]
                for key in (
                    "id",
                    "label",
                    "zone",
                    "state",
                    "error",
                    "last_frame_at",
                    "last_processed_frame_at",
                    "reconnect_count",
                    "consecutive_processing_failures",
                    "capture_thread_alive",
                    "processing_thread_alive",
                )
            }
            for camera in self.manager.status()
        ]

    def metrics(self) -> dict[str, object]:
        """Return operational health without exposing camera connection details."""
        now = time.time()
        cameras = self.manager.status()
        return {
            "uptime_s": round(time.monotonic() - self._started_at, 3),
            "active_camera_count": sum(camera["enabled"] for camera in cameras),
            "cameras": [
                {
                    "id": camera["id"],
                    "state": camera["state"],
                    "capture_fps": camera.get("capture_fps"),
                    "processing_fps": camera.get("processing_fps", camera.get("fps")),
                    "detector_latency_ms": camera.get("detector_latency_ms"),
                    "pipeline_latency_ms": camera.get("pipeline_latency_ms"),
                    "jpeg_latency_ms": camera.get("jpeg_latency_ms"),
                    "captured_frames": camera.get("captured_frames", 0),
                    "processed_frames": camera.get("processed_frames", 0),
                    "skipped_frames": camera.get("skipped_frames", 0),
                    "frame_bytes": camera.get("frame_bytes", 0),
                    "preview_clients": camera.get("preview_clients", 0),
                    "configured_fps": camera.get("configured_fps"),
                    "performance_mode": camera.get("performance_mode"),
                    "decode_backend": camera.get("decode_backend"),
                    "decode_fallback_reason": camera.get("decode_fallback_reason"),
                    "detector_backend": camera.get("detector_backend"),
                    "effective_detector_threads": camera.get(
                        "effective_detector_threads"
                    ),
                    "effective_detector_width": camera.get("effective_detector_width"),
                    "effective_detector_height": camera.get("effective_detector_height"),
                    "effective_quad_decimate": camera.get("effective_quad_decimate"),
                    "detector_scale": camera.get("detector_scale"),
                    "adaptive_state": camera.get("adaptive_state"),
                    "adaptive_reason": camera.get("adaptive_reason"),
                    "last_frame_at": camera["last_frame_at"],
                    "last_processed_frame_at": camera["last_processed_frame_at"],
                    "frame_age_ms": _age_ms(camera["last_frame_at"], now),
                    "processing_age_ms": _age_ms(
                        camera["last_processed_frame_at"], now
                    ),
                    "reconnect_count": camera["reconnect_count"],
                    "consecutive_processing_failures": camera[
                        "consecutive_processing_failures"
                    ],
                    "capture_thread_alive": camera["capture_thread_alive"],
                    "processing_thread_alive": camera["processing_thread_alive"],
                }
                for camera in cameras
            ],
        }

    def _warehouse_status(self, cameras: list[dict[str, Any]]) -> dict[str, object]:
        """Render stable slot states and EMPTY durations in row-major order."""
        del cameras
        warehouse = self.manager.config.warehouse
        if not warehouse.configured:
            return {
                "generated_at": _utc(),
                "rows": 0,
                "columns": 0,
                "matrix": [],
                "state_age_s": [],
                "summary": _summary([]),
            }
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        state_by_position = {
            (slot.row, slot.column): runtime.engine.state(slot.slot_id)
            for slot in runtime.registry.slots
        }
        now = time.monotonic()
        matrix = []
        state_age_s = []
        for row in range(1, warehouse.rows + 1):
            states = []
            ages = []
            for column in range(1, warehouse.columns + 1):
                slot_state = state_by_position.get((row, column))
                states.append(slot_state.stable_state if slot_state is not None else "UNKNOWN")
                ages.append(
                    max(0.0, now - slot_state.stable_changed_at)
                    if slot_state is not None
                    and slot_state.stable_state == "EMPTY"
                    and slot_state.stable_changed_at > 0.0
                    else None
                )
            matrix.append(states)
            state_age_s.append(ages)
        return {
            "generated_at": _utc(),
            "rows": warehouse.rows,
            "columns": warehouse.columns,
            "matrix": matrix,
            "state_age_s": state_age_s,
            "summary": _summary(matrix),
        }

    def _record_presence(self, camera: CameraConfig, detection: TagDetection) -> None:
        """Feed the compatibility presence index without coupling it to slots."""
        del camera
        self.presence.observe(detection)

    def _record_cycle(
        self,
        camera: CameraConfig,
        detections: list[TagDetection],
        processed_at: float,
        sequence: int,
        frame_width: int | None = None,
        frame_height: int | None = None,
    ) -> None:
        """Associate one successful camera cycle with each explicit slot ROI."""
        detections_by_tag_id: dict[int, list[TagDetection]] = {}
        for detection in detections:
            detections_by_tag_id.setdefault(detection.tag_id, []).append(detection)

        with self._camera_runtime_lock:
            self._camera_runtime_states[camera.camera_id] = "online"
            healthy = tuple(
                camera_id
                for camera_id, state in self._camera_runtime_states.items()
                if state == "online"
            )
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        for slot, view in runtime.registry.views_for_camera(camera.camera_id):
            matching = next(
                (
                    detection
                    for detection in detections_by_tag_id.get(slot.tag_id, ())
                    if view.contains(
                        float(detection.center_px[0]),
                        float(detection.center_px[1]),
                        frame_width or camera.width,
                        frame_height or camera.height,
                    )
                ),
                None,
            )
            pixel_size = None
            if matching is not None:
                pixel_size = float(
                    max(
                        abs(matching.corners_px[0][0] - matching.corners_px[1][0]),
                        abs(matching.corners_px[1][1] - matching.corners_px[2][1]),
                    )
                )
            runtime.engine.record(
                SlotObservation(
                    slot_id=slot.slot_id,
                    tag_id=slot.tag_id,
                    camera_id=camera.camera_id,
                    visible=matching is not None,
                    decision_margin=(
                        float(matching.decision_margin) if matching is not None else None
                    ),
                    pixel_size=pixel_size,
                    captured_at=(matching.captured_at_s if matching is not None else processed_at),
                    processed_at=processed_at,
                    frame_sequence=sequence,
                    frame_age_ms=0.0,
                ),
                healthy_camera_ids=healthy,
            )

    def _record_health_transition(
        self,
        camera_id: str,
        old_state: str | None,
        new_state: str,
        reason: str | None,
        occurred_at: float,
    ) -> None:
        """Receive lifecycle changes from the supervisor, never HTTP polling."""
        with self._camera_runtime_lock:
            self._camera_runtime_states[camera_id] = new_state
            healthy = tuple(
                identifier
                for identifier, state in self._camera_runtime_states.items()
                if state == "online"
            )
        if new_state != "online":
            with self._warehouse_runtime_lock:
                runtime = self._warehouse_runtime
            runtime.engine.camera_unhealthy(
                camera_id, healthy_camera_ids=healthy, now=occurred_at
            )

    def _slot_detail(
        self, slot_id: str, runtime: WarehouseRuntime | None = None
    ) -> dict[str, object]:
        """Return one slot without exposing camera connection credentials."""
        if runtime is None:
            with self._warehouse_runtime_lock:
                runtime = self._warehouse_runtime
        slot = runtime.registry.by_id(slot_id)
        state = runtime.engine.state(slot_id)
        if state is None:
            return {
                "slot_id": slot_id,
                "state": "UNKNOWN",
                "confidence": 0.0,
                "reason": "camera_unassigned" if not slot.monitored else "startup_unconfirmed",
                "changed_at": None,
                "last_observation_at": None,
                "cameras": [view.camera_id for view in slot.views],
            }
        return {
            "slot_id": slot_id,
            "state": state.stable_state,
            "confidence": state.confidence,
            "reason": state.reason,
            "changed_at": state.changed_at,
            "stable_changed_at": state.stable_changed_at,
            "last_observation_at": state.last_observation_at,
            "cameras": list(state.source_camera_ids),
        }


def _utc() -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(time.time(), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _summary(matrix: list[list[str]]) -> dict[str, int]:
    flat = [state for row in matrix for state in row]
    return {state.lower(): flat.count(state) for state in ("EMPTY", "OCCUPIED", "UNKNOWN", "FAULT")}


def _age_ms(timestamp: float | None, now: float) -> float | None:
    return None if timestamp is None else max(0.0, (now - timestamp) * 1000)
