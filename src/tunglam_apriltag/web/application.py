"""Application service that joins monitoring, warehouse state and MQTT output."""

from __future__ import annotations

import dataclasses
import hmac
import json
import logging
import math
import queue
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from tunglam_apriltag import __version__
from tunglam_apriltag.camera.manager import (
    CameraConfig,
    CameraMonitorManager,
    MonitoringConfig,
    ReferenceRelocation,
    load_monitoring_config_resilient,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)
from tunglam_apriltag.camera.models import ROIRegion
from tunglam_apriltag.camera.onvif_ptz import OnvifPtzController
from tunglam_apriltag.detection.partial_tag_matcher import SlotVisibilityEvidence
from tunglam_apriltag.detection.tag_reference import get_expected_pattern
from tunglam_apriltag.models import TagDetection
from tunglam_apriltag.output import (
    OutputPublisher,
    mqtt_topic_for,
    output_config_from_mapping,
    output_config_to_mapping,
)
from tunglam_apriltag.qualification.commissioning import LiveQualificationCommissioning
from tunglam_apriltag.runtime.role_scope import validate_camera_ownership
from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.registry import SlotRegistry
from tunglam_apriltag.warehouse.slot_observer import TagPresenceIndex
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine
from tunglam_apriltag.web.event_recorder import EventRecorder, EventRecorderConfig
from tunglam_apriltag.web.output_projection import (
    project_fms_alerts,
    project_fms_status,
)
from tunglam_apriltag.web.relocation_history import ReferenceRelocationHistory
from tunglam_apriltag.web.security import CAMERA_ADMIN_COOKIE, SessionStore
from tunglam_apriltag.web.slot_history import SlotStateHistory

LOGGER = logging.getLogger(__name__)

GUEST_CAPABILITIES = ("public_history.read",)
OPERATOR_CAPABILITIES = GUEST_CAPABILITIES + (
    "monitor.read",
    "video.read",
    "camera.ptz",
    "history.full_read",
    "qualification.read",
    "qualification.write",
)
ADMIN_CAPABILITIES = OPERATOR_CAPABILITIES + (
    "warehouse.write",
    "camera.configure",
    "camera.reference",
    "camera.debug",
    "integration.read",
    "integration.write",
    "admin.lock",
)


def _configured_tag_ids(config: MonitoringConfig) -> tuple[int, ...]:
    """Return the warehouse grid IDs accepted by the legacy presence index."""
    return config.warehouse.tag_ids()


def _frame_age_ms(captured_at_s: object, decided_at_s: object) -> float:
    """Measure evidence age in the monotonic capture clock domain; unknown is unsafe."""
    if not isinstance(captured_at_s, (int, float)) or isinstance(captured_at_s, bool):
        return math.inf
    if not isinstance(decided_at_s, (int, float)) or isinstance(decided_at_s, bool):
        return math.inf
    captured, decided = float(captured_at_s), float(decided_at_s)
    if not math.isfinite(captured) or not math.isfinite(decided) or decided < captured:
        return math.inf
    return (decided - captured) * 1000.0


def _bit_match_history_diagnostics(evidence: SlotVisibilityEvidence) -> dict[str, Any]:
    """Freeze the matcher and geometry evidence used by one occupancy vote."""
    result = evidence.result
    geometry = evidence.geometry
    geometry_summary = None
    if geometry is not None:
        geometry_summary = {
            "status": geometry.status,
            "reason": geometry.reason,
            "center_shift_percent": (
                round(geometry.center_shift_ratio * 100.0, 1)
                if geometry.center_shift_ratio is not None
                else None
            ),
            "rotation_delta_deg": (
                round(geometry.rotation_delta_deg, 1)
                if geometry.rotation_delta_deg is not None
                else None
            ),
            "scale_percent": (
                round(geometry.scale_ratio * 100.0, 1)
                if geometry.scale_ratio is not None
                else None
            ),
            "roi_coverage_percent": (
                round(geometry.roi_coverage_ratio * 100.0, 1)
                if geometry.roi_coverage_ratio is not None
                else None
            ),
        }
    return {
        "mode": "bit_match",
        "visible": bool(result.visible),
        "total_bits": int(result.total_bits),
        "readable_bits": int(result.readable_bits),
        "matched_bits": int(result.matched_bits),
        "required_matched_bits": int(result.required_matched_bits),
        "mismatched_bits": int(result.mismatched_bits),
        "unknown_bits": int(result.unknown_bits),
        "visibility_percent": round(result.tag_visibility_percent, 1),
        "readable_percent": round(result.coverage_ratio * 100.0, 1),
        "match_percent": round(result.match_ratio * 100.0, 1),
        "contrast_percent": round(result.contrast_quality * 100.0, 1),
        "sharpness_percent": round(result.sharpness_quality * 100.0, 1),
        "matcher_latency_ms": round(result.matcher_latency_ms, 3),
        "visibility_source": result.visibility_source,
        "adaptive_reference_ready": result.adaptive_reference_ready,
        "adaptive_reference_samples": result.adaptive_reference_samples,
        "empty_reference_similarity_percent": (
            round(result.empty_reference_similarity * 100.0, 1)
            if result.empty_reference_similarity is not None
            else None
        ),
        "geometry": geometry_summary,
    }


def _ordered_manual_corners(value: object) -> list[list[float]]:
    """Validate and order an operator quad as BL, BR, TR, TL for AprilTag."""

    if not isinstance(value, list) or len(value) != 4:
        raise ValueError("Tag boundary corners must contain four [x, y] points")
    points: list[tuple[float, float]] = []
    for raw_point in value:
        if not isinstance(raw_point, list) or len(raw_point) != 2:
            raise ValueError("Tag boundary corners must contain four [x, y] points")
        try:
            point = (float(raw_point[0]), float(raw_point[1]))
        except (TypeError, ValueError) as exc:
            raise ValueError("Tag boundary corner coordinates must be numbers") from exc
        if not all(math.isfinite(coordinate) and 0.0 <= coordinate <= 1.0 for coordinate in point):
            raise ValueError("Tag boundary corners must stay inside the source frame")
        points.append(point)
    if len(set(points)) != 4:
        raise ValueError("Tag boundary corners must be four distinct points")

    center_x = sum(point[0] for point in points) / 4.0
    center_y = sum(point[1] for point in points) / 4.0
    around = sorted(points, key=lambda point: math.atan2(point[1] - center_y, point[0] - center_x))
    bottom_left_index = max(
        range(4),
        key=lambda index: around[index][1] - around[index][0],
    )
    ordered = [around[(bottom_left_index - offset) % 4] for offset in range(4)]
    crosses = []
    for index in range(4):
        first = ordered[index]
        second = ordered[(index + 1) % 4]
        third = ordered[(index + 2) % 4]
        crosses.append(
            (second[0] - first[0]) * (third[1] - second[1])
            - (second[1] - first[1]) * (third[0] - second[0])
        )
    if any(abs(cross) < 1e-7 for cross in crosses) or not (
        all(cross > 0 for cross in crosses) or all(cross < 0 for cross in crosses)
    ):
        raise ValueError("Tag boundary corners must form a convex quadrilateral")
    area = abs(
        sum(
            ordered[index][0] * ordered[(index + 1) % 4][1]
            - ordered[(index + 1) % 4][0] * ordered[index][1]
            for index in range(4)
        )
    ) / 2.0
    if area < 0.0001:
        raise ValueError("Tag boundary quadrilateral is too small")
    return [[x, y] for x, y in ordered]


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
        qualification_enabled: bool = False,
        qualification_dataset_dir: Path | str | None = None,
        event_recorder_enabled: bool = False,
        allowed_camera_role: str | None = None,
    ) -> None:
        """Compose security, camera, warehouse and MQTT services."""
        self.config_path = Path(config_path).resolve()
        self._allowed_camera_role = allowed_camera_role
        # Uptime includes dependency/configuration startup and must not jump
        # when the system clock changes.
        self._started_at = time.monotonic()
        if camera_admin_token is None:
            # Embedded/test callers that omit an admin credential get an
            # unreachable random elevation secret, never an implicit promotion
            # of the operator credential. The CLI requires an explicit value.
            effective_admin_token = secrets.token_urlsafe(32)
        else:
            if not camera_admin_token:
                raise ValueError("APRILTAG_CAMERA_ADMIN_TOKEN must not be empty")
            if hmac.compare_digest(token, camera_admin_token):
                raise ValueError(
                    "APRILTAG_CAMERA_ADMIN_TOKEN must be different from "
                    "APRILTAG_WEBUI_TOKEN"
                )
            effective_admin_token = camera_admin_token
        project_root = (
            self.config_path.parent.parent
            if self.config_path.parent.name.lower() == "config"
            else self.config_path.parent
        )
        # The primary sign-in accepts either operational or administrator
        # credentials. Administrator credentials also receive a separate,
        # revocable privilege session below.
        self.sessions = SessionStore(
            (token, effective_admin_token),
            session_seconds,
            storage_path=project_root / "data" / "webui_operator_sessions.json",
        )
        self.camera_admin_sessions = SessionStore(
            effective_admin_token,
            session_seconds,
            cookie_name=CAMERA_ADMIN_COOKIE,
            # Elevated configuration access has an absolute lifetime. Camera
            # status/SSE traffic must not keep an unattended admin tab
            # privileged forever.
            sliding=False,
        )
        self.reference_history = ReferenceRelocationHistory(
            project_root / "data" / "reference-relocations.db"
        )
        self.slot_history = SlotStateHistory(
            project_root / "data" / "warehouse-slot-history.db"
        )
        self.event_recorder = EventRecorder(
            project_root / "data" / "event-recorder.jsonl",
            config=EventRecorderConfig(enabled=event_recorder_enabled),
        )
        self.ptz = OnvifPtzController()
        config_result = load_monitoring_config_resilient(self.config_path)
        self._configuration_health = config_result.status()
        config = config_result.config
        if self._allowed_camera_role is not None:
            validate_camera_ownership(config, self._allowed_camera_role)
        self.presence = TagPresenceIndex(config.presence_timeout_s, _configured_tag_ids(config))
        registry = _slot_registry(config)
        self._warehouse_runtime_lock = threading.RLock()
        initial_states = {
            slot.slot_id: state
            for slot in registry.slots
            if (state := self.slot_history.latest_state(slot.slot_id)) is not None
        }
        self._warehouse_runtime = WarehouseRuntime(
            registry, SlotStateEngine(registry, initial_states=initial_states)
        )
        self._slot_history_transition_lock = threading.Lock()
        self._last_slot_transition_at: dict[str, float] = {}
        self._safety_metrics_lock = threading.Lock()
        self._stable_transitions_total = 0
        self._unsafe_empty_transitions = 0
        self._camera_runtime_lock = threading.RLock()
        self._camera_runtime_states = {
            camera.camera_id: "starting" if camera.enabled else "disabled"
            for camera in config.cameras
        }
        self._camera_detector_modes = {
            camera.camera_id: camera.detector_mode for camera in config.cameras
        }
        self._runtime_verified_views: set[tuple[str, str]] = set()
        # A configured assignment becomes an observation voter only after this
        # camera has proved it can actually see the slot's expected Tag ID.
        self._runtime_seen_views: set[tuple[str, str]] = set()
        self.manager = CameraMonitorManager(
            config,
            presence_callback=self._record_presence,
            cycle_callback=self._record_cycle,
            health_transition_callback=self._record_health_transition,
            visibility_cycle_callback=self._record_visibility_cycle,
            adaptive_reference_path=project_root / "data" / "adaptive-empty-references.json",
        )
        self._output_sequence_lock = threading.Lock()
        self._output_sequence = 0
        self._output_publisher = OutputPublisher(
            config.integration,
            self._output_payloads,
            self._output_topic,
        )
        qualification_root = (
            Path(qualification_dataset_dir)
            if qualification_dataset_dir is not None
            else project_root / "data" / "qualification" / "live"
        )
        self.qualification = LiveQualificationCommissioning(
            lambda: self.manager.config,
            self.snapshot_for,
            self.slot,
            qualification_root,
            enabled=qualification_enabled,
            capture_callback=self._record_qualification_capture,
        )
        self._lifecycle_lock = threading.RLock()
        self._config_save_lock = threading.RLock()
        self._status_subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._status_subscribers_lock = threading.Lock()
        self._reference_rescan_stop = threading.Event()
        self._reference_rescan_thread: threading.Thread | None = None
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
            self._reference_rescan_stop.clear()
            self._reference_rescan_thread = threading.Thread(
                target=self._reference_rescan_loop,
                name="apriltag-reference-rescan",
            )
            self._reference_rescan_thread.start()
            self._running = True

    def close(self) -> None:
        """Stop all camera and MQTT background services."""
        with self._lifecycle_lock:
            if self._closed:
                return
            self._closed = True
            self.suspend()
        self.event_recorder.close()

    def suspend(self) -> None:
        """Release RTSP, MQTT and reference workers without closing the WebUI."""
        with self._lifecycle_lock:
            # Invalidate public occupancy immediately, before I/O teardown.
            self._running = False
            self._reference_rescan_stop.set()
            rescan_thread = self._reference_rescan_thread
            self._reference_rescan_thread = None
            if rescan_thread is not None and rescan_thread.ident is not None:
                rescan_thread.join(timeout=15.0)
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
        """Exchange either accepted credential for a primary operator session."""
        return self.sessions.login(token, client_ip)

    def login_with_role(
        self,
        token: Any,
        client_ip: str,
    ) -> tuple[str, str | None, str] | None:
        """Sign in once, adding administrator privilege when its token was used."""
        primary_session_id = self.sessions.login(token, client_ip)
        if primary_session_id is None:
            return None
        if not self.camera_admin_sessions.matches(token):
            return primary_session_id, None, "operator"
        try:
            admin_session_id = self.camera_admin_sessions.login(token, client_ip)
        except PermissionError:
            self.sessions.revoke(primary_session_id)
            raise
        if admin_session_id is None:
            self.sessions.revoke(primary_session_id)
            return None
        return primary_session_id, admin_session_id, "admin"

    def camera_authorized(self, cookie_header: str | None) -> bool:
        """Check the additional camera-administrator session cookie."""
        return self.camera_admin_sessions.authorized(cookie_header)

    def camera_login(self, token: Any, client_ip: str) -> str | None:
        """Exchange the camera-admin token for its separate session ID."""
        return self.camera_admin_sessions.login(token, client_ip)

    def camera_logout(self, cookie_header: str | None) -> None:
        """Drop administrator privilege while retaining the primary session."""
        self.camera_admin_sessions.logout(cookie_header)

    def logout(self, cookie_header: str | None) -> None:
        """Invalidate both privilege levels represented by the cookie header."""
        self.sessions.logout(cookie_header)
        self.camera_admin_sessions.logout(cookie_header)

    def session_identity(self, cookie_header: str | None) -> dict[str, Any]:
        """Return the safe role/capability contract for the current request."""
        authenticated = self.sessions.authorized(cookie_header)
        if not authenticated:
            return {
                "authenticated": False,
                "role": "guest",
                "capabilities": list(GUEST_CAPABILITIES),
            }
        if self.camera_admin_sessions.authorized(cookie_header):
            return {
                "authenticated": True,
                "role": "admin",
                "capabilities": list(ADMIN_CAPABILITIES),
            }
        return {
            "authenticated": True,
            "role": "operator",
            "capabilities": list(OPERATOR_CAPABILITIES),
        }

    def cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        """Build the primary Set-Cookie value for login or logout."""
        return self.sessions.cookie_header(session_id, clear=clear)

    def camera_cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        """Build the administrator Set-Cookie value for login or logout."""
        return self.camera_admin_sessions.cookie_header(session_id, clear=clear)

    def config(self, *, admin_view: bool = True) -> dict[str, Any]:
        """Return full admin config or the minimum operator monitoring model."""
        mapping = monitoring_config_to_mapping(self.manager.config)
        if admin_view:
            return mapping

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

    def status(self, *, include_diagnostics: bool = False) -> dict[str, Any]:
        """Build a role-appropriate operational snapshot for WebUI clients."""
        cameras = self.manager.status()
        status = {
            "version": __version__,
            "cameras": cameras,
            "warehouse": self._warehouse_status(cameras),
        }
        return self.project_status(status, include_diagnostics=include_diagnostics)

    @staticmethod
    def project_status(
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

    def subscribe_status_events(self) -> queue.Queue[dict[str, Any]]:
        """Subscribe to real-time WebUI status push notifications."""
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=20)
        with self._status_subscribers_lock:
            self._status_subscribers.add(q)
        return q

    def unsubscribe_status_events(self, q: queue.Queue[dict[str, Any]]) -> None:
        """Unsubscribe a queue from status push notifications."""
        with self._status_subscribers_lock:
            self._status_subscribers.discard(q)

    def notify_status_subscribers(self, status: dict[str, Any] | None = None) -> None:
        """Publish the current status snapshot to all active SSE subscribers."""
        with self._status_subscribers_lock:
            if not self._status_subscribers:
                return
            subscribers = list(self._status_subscribers)
        current_status = (
            status
            if status is not None
            else self.status(include_diagnostics=True)
        )
        for subscriber in subscribers:
            try:
                if subscriber.full():
                    try:
                        subscriber.get_nowait()
                    except queue.Empty:
                        pass
                subscriber.put_nowait(current_status)
            except queue.Full:
                # Another publisher won the bounded-queue race. The newer
                # snapshot already waiting in the queue is sufficient because
                # SSE transports complete snapshots, not ordered deltas.
                pass

    def integration_config(self) -> dict[str, Any]:
        """Return MQTT settings without returning the broker password."""
        integration = output_config_to_mapping(self.manager.config.integration)
        integration["warehouse_name"] = self.manager.config.warehouse.name
        try:
            integration["mqtt"]["topics"] = {
                kind: self._output_topic(kind) for kind in ("json", "bits", "alerts")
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

    def fms_output_status(
        self,
        cameras: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return the MQTT v2, row-major, two-bit state contract for FMS."""
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        if cameras is None:
            cameras = self.manager.status()
        pending_slots = self._pending_commissioning_slot_ids()
        with self._output_sequence_lock:
            self._output_sequence += 1
            sequence = self._output_sequence
        config = self.manager.config
        return project_fms_status(
            runtime,
            cameras,
            pending_slots,
            config.integration,
            config.warehouse.name,
            sequence=sequence,
        )

    def fms_alert_status(
        self,
        cameras: list[dict[str, Any]] | None = None,
        *,
        sequence: int | None = None,
    ) -> dict[str, Any]:
        """Return retained machine-readable camera and slot diagnostics."""
        if cameras is None:
            cameras = self.manager.status()
        with self._warehouse_runtime_lock:
            registry = self._warehouse_runtime.registry
        config = self.manager.config
        return project_fms_alerts(
            registry,
            cameras,
            self._pending_commissioning_slot_ids(),
            config.integration,
            config.warehouse.name,
            sequence=sequence,
        )

    def _output_payloads(self) -> tuple[bytes, bytes, bytes]:
        """Encode status and alerts once for all MQTT topics in one cycle."""

        cameras = self.manager.status()
        status = self.fms_output_status(cameras)
        alerts = self.fms_alert_status(cameras, sequence=status["sequence"])
        return (
            json.dumps(status, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            status["state_bits"].encode("ascii"),
            json.dumps(alerts, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        )

    def _output_payload(self, data_format: str) -> tuple[bytes, str]:
        """Compatibility adapter for internal diagnostics and older callers."""

        json_payload, bits_payload, alerts_payload = self._output_payloads()
        if data_format in {"bitstring", "bits"}:
            return bits_payload, "text/plain; charset=utf-8"
        if data_format == "alerts":
            return alerts_payload, "application/json; charset=utf-8"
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
        """Serialize manual and automatic configuration transactions."""
        with self._config_save_lock:
            return self._save_cameras_locked(
                payload,
                include_camera_sources=include_camera_sources,
            )

    def _save_cameras_locked(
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
        # The warehouse editor sends only the warehouse layout. Schema-v2
        # slots are authoritative when parsing, so retaining the old slot list
        # would silently overwrite the newly entered rows, columns and tag IDs
        # in the response. Rebuild the positional slot list here while keeping
        # camera assignments for positions that still exist.
        if "warehouse" in payload and "slots" not in payload:
            slots = _slots_for_warehouse_layout(current_mapping["slots"], warehouse)
        slots = _without_stale_references(slots, warehouse)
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
                    "reference_rescan_interval_s": current.reference_rescan_interval_s,
                    "reference_rescan_confirmation_samples": (
                        current.reference_rescan_confirmation_samples
                    ),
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
        if self._allowed_camera_role is not None:
            validate_camera_ownership(candidate, self._allowed_camera_role)
        new_registry = _slot_registry(candidate)
        with self._warehouse_runtime_lock:
            current_slot_states = {
                slot.slot_id: state.stable_state
                for slot in self._warehouse_runtime.registry.slots
                if (state := self._warehouse_runtime.engine.state(slot.slot_id)) is not None
                and state.stable_state in {"EMPTY", "OCCUPIED"}
            }
        for slot in new_registry.slots:
            if slot.slot_id not in current_slot_states:
                hist_state = self.slot_history.latest_state(slot.slot_id)
                if hist_state:
                    current_slot_states[slot.slot_id] = hist_state
        new_runtime = WarehouseRuntime(
            new_registry, SlotStateEngine(new_registry, initial_states=current_slot_states)
        )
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
            self._runtime_verified_views.clear()
            self._runtime_seen_views.clear()
            self._camera_detector_modes = {
                camera.camera_id: camera.detector_mode for camera in candidate.cameras
            }
        bit_match_slots_changed = candidate.slots != current.slots and any(
            camera.detector_mode == "bit_match" for camera in candidate.cameras
        )
        if candidate.cameras == current.cameras and not bit_match_slots_changed:
            self.manager.update_config(candidate)
        else:
            self.manager.replace_config(candidate, restart_workers=self._running)
        # A configuration save replaces the in-memory FSMs.  Camera health is
        # edge-triggered by the supervisor, so an already-failed camera will
        # not necessarily emit another callback after that replacement.
        self._reconcile_warehouse_camera_health(current_states, time.monotonic())
        mapping = monitoring_config_to_mapping(candidate)
        if not include_camera_sources:
            for camera in mapping["cameras"]:
                camera["source"] = ""
        return mapping

    def run_reference_rescan_once(self) -> int:
        """Run one full-frame relocation cycle; primarily exposed for diagnostics/tests."""
        config = self.manager.config
        updates: list[ReferenceRelocation] = []
        for camera in config.cameras:
            if self._reference_rescan_stop.is_set():
                break
            if not camera.enabled:
                continue
            updates.extend(
                self.manager.rescan_camera_references(
                    camera.camera_id,
                    confirmation_samples=config.reference_rescan_confirmation_samples,
                )
            )
        return self._apply_reference_relocations(tuple(updates))

    def _reference_rescan_loop(self) -> None:
        """Wait the configured interval, then recalibrate without extra RTSP sessions."""
        while not self._reference_rescan_stop.is_set():
            interval = self.manager.config.reference_rescan_interval_s
            wait_seconds = interval if interval > 0.0 else 3600.0
            if self._reference_rescan_stop.wait(wait_seconds):
                return
            try:
                if interval > 0.0:
                    self.run_reference_rescan_once()
            except Exception:
                # Calibration is maintenance work. It must never stop capture,
                # warehouse state or the MQTT publisher.
                LOGGER.exception("Automatic full-frame reference rescan failed")
            finally:
                self.reference_history.cleanup()
                self.slot_history.cleanup()

    def _apply_reference_relocations(
        self,
        updates: tuple[ReferenceRelocation, ...],
    ) -> int:
        """Persist confirmed moves only if no operator changed the view meanwhile."""
        if not updates:
            return 0
        with self._config_save_lock:
            mapping = monitoring_config_to_mapping(self.manager.config)
            by_key = {(item.camera_id, item.slot_id): item for item in updates}
            applied = 0
            applied_updates: list[ReferenceRelocation] = []
            for slot in mapping["slots"]:
                for view in slot.get("views", []):
                    update = by_key.get((view.get("camera_id"), slot.get("id")))
                    if update is None:
                        continue
                    current_corners = tuple(
                        tuple(float(value) for value in point)
                        for point in view.get("reference_corners", [])
                    )
                    if current_corners != update.previous_reference_corners:
                        continue
                    view.update(
                        {
                            "roi_x": update.roi.x,
                            "roi_y": update.roi.y,
                            "roi_width": update.roi.width,
                            "roi_height": update.roi.height,
                            "reference_version": 1,
                            "reference_family": update.reference_family,
                            "reference_tag_id": update.tag_id,
                            "reference_expected_bits": update.reference_expected_bits,
                            "reference_corners": [
                                list(point) for point in update.reference_corners
                            ],
                            "reference_source": "scan",
                            "reference_status": "ACTIVE",
                        }
                    )
                    applied += 1
                    applied_updates.append(update)
            if not applied:
                return 0
            self._save_cameras_locked({"slots": mapping["slots"]})
            for update in applied_updates:
                try:
                    self.reference_history.record(
                        occurred_at=update.detected_at,
                        camera_id=update.camera_id,
                        slot_id=update.slot_id,
                        tag_id=update.tag_id,
                        family=update.reference_family,
                        previous_corners=update.previous_reference_corners,
                        new_corners=update.reference_corners,
                        evidence_jpeg=update.evidence_jpeg,
                    )
                except Exception:
                    LOGGER.exception(
                        "Could not store relocation history for camera %s slot %s",
                        update.camera_id,
                        update.slot_id,
                    )
            LOGGER.info("Automatically relocated %d camera/slot references", applied)
            return applied

    def reference_relocation_history(
        self,
        camera_id: str,
        slot_id: str,
        tag_id: int,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return the retained relocation audit trail for one assigned Tag ID."""
        camera = next(
            (item for item in self.manager.config.cameras if item.camera_id == camera_id),
            None,
        )
        slot = next(
            (item for item in self.manager.config.slots if item.slot_id == slot_id),
            None,
        )
        if camera is None or slot is None or slot.tag_id != int(tag_id):
            raise ValueError("Unknown camera, slot or Tag ID assignment")
        if not any(view.camera_id == camera_id for view in slot.views):
            raise ValueError("Tag ID is not assigned to this camera")
        return self.reference_history.list_events(
            camera_id,
            slot_id,
            int(tag_id),
            limit=limit,
            offset=offset,
        )

    def reference_relocation_image(self, event_id: int) -> bytes | None:
        """Return one authenticated evidence image from the seven-day history."""
        return self.reference_history.image(event_id)

    def slot_state_history(
        self,
        slot_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
        state: str | None = None,
        start_at: float | None = None,
        end_at: float | None = None,
    ) -> dict[str, Any]:
        """Return bounded EMPTY/OCCUPIED history for one current warehouse slot."""
        with self._warehouse_runtime_lock:
            slot_ids = {slot.slot_id for slot in self._warehouse_runtime.registry.slots}
        if slot_id not in slot_ids:
            raise ValueError("Unknown warehouse slot")
        return self.slot_history.list_events(
            slot_id,
            limit=limit,
            offset=offset,
            state=state,
            start_at=start_at,
            end_at=end_at,
        )

    def public_history_index(self) -> dict[str, Any]:
        """Return the non-sensitive warehouse/slot catalog for guest history."""
        config = self.manager.config
        with self._warehouse_runtime_lock:
            registry = self._warehouse_runtime.registry
            slots = tuple(slot for slot in registry.slots if slot.enabled)
        return {
            "warehouse": {
                "name": config.warehouse.name,
                "rows": registry.rows,
                "columns": registry.columns,
            },
            "slots": [
                {
                    "id": slot.slot_id,
                    "row": slot.row,
                    "column": slot.column,
                }
                for slot in slots
            ],
        }

    def public_slot_state_history(
        self,
        slot_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
        state: str | None = None,
    ) -> dict[str, Any]:
        """Project slot history onto the intentionally small guest contract."""
        with self._warehouse_runtime_lock:
            public_slot_ids = {
                slot.slot_id
                for slot in self._warehouse_runtime.registry.slots
                if slot.enabled
            }
        if slot_id not in public_slot_ids:
            raise ValueError("Unknown warehouse slot")
        history = self.slot_history.list_public_events(
            slot_id,
            limit=limit,
            offset=offset,
            state=state,
        )
        return {
            "slot_id": history["slot_id"],
            "retention_days": history["retention_days"],
            "total_count": history["total_count"],
            "offset": history["offset"],
            "limit": history["limit"],
            "has_more": history["has_more"],
            "events": [
                {
                    "occurred_at": event["occurred_at"],
                    "state": event["state"],
                    "previous_state": event["previous_state"],
                    # Keep detector and occupancy-policy details private. The
                    # authenticated history retains the full technical reason.
                    "reason": "confirmed",
                    # Guests can see that stronger evidence exists, but the
                    # facility image itself remains behind primary login.
                    "has_image": event["has_image"],
                }
                for event in history["events"]
            ],
        }

    def slot_state_history_image(self, event_id: int) -> bytes | None:
        """Return one authenticated evidence image from the slot-state history."""
        return self.slot_history.image(event_id)

    def adaptive_reference_inspection(self, *, slot_id: str | None = None) -> dict[str, object]:
        """Return adaptive-empty evidence metadata for elevated administrators only."""
        if slot_id is not None:
            with self._warehouse_runtime_lock:
                known_slots = {slot.slot_id for slot in self._warehouse_runtime.registry.slots}
            if slot_id not in known_slots:
                raise ValueError("Unknown warehouse slot")
        return self.manager.adaptive_reference_inspection(slot_id=slot_id)

    def adaptive_reference_thumbnail(self, reference_id: str, index: int) -> bytes | None:
        """Return one stored adaptive-reference ROI thumbnail."""
        return self.manager.adaptive_reference_thumbnail(reference_id, index)

    def _live_camera_for_ptz(self, camera_id: str) -> CameraConfig:
        """Resolve one enabled live-monitor camera without exposing its source."""
        camera = next(
            (item for item in self.manager.config.cameras if item.camera_id == camera_id),
            None,
        )
        if camera is None:
            raise LookupError("Camera not found")
        if not camera.enabled:
            raise ValueError("Camera is disabled")
        if not camera.is_live_monitor:
            raise ValueError("PTZ is available only for live-monitor cameras")
        if not camera.ptz_enabled:
            raise ValueError("PTZ is disabled for this camera")
        return camera

    def camera_ptz_capabilities(
        self,
        camera_id: str,
        *,
        refresh: bool = False,
    ) -> dict[str, bool | str | None]:
        """Return safe ONVIF PTZ capabilities for one live-monitor camera."""
        camera = self._live_camera_for_ptz(camera_id)
        return self.ptz.capabilities(camera, refresh=refresh).to_mapping()

    def camera_ptz_move(
        self,
        camera_id: str,
        *,
        pan: object = 0.0,
        tilt: object = 0.0,
        zoom: object = 0.0,
    ) -> dict[str, bool]:
        """Issue one bounded ONVIF continuous move."""
        camera = self._live_camera_for_ptz(camera_id)
        self.ptz.move(camera, pan=pan, tilt=tilt, zoom=zoom)
        return {"ok": True}

    def camera_ptz_stop(self, camera_id: str) -> dict[str, bool]:
        """Stop pan, tilt and zoom immediately."""
        camera = self._live_camera_for_ptz(camera_id)
        self.ptz.stop(camera)
        return {"ok": True}

    def camera_ptz_presets(self, camera_id: str) -> list[dict[str, str]]:
        """Return presets for one live-monitor PTZ camera."""
        camera = self._live_camera_for_ptz(camera_id)
        return self.ptz.presets(camera)

    def camera_ptz_preset(self, camera_id: str, preset_token: object) -> dict[str, bool]:
        """Move one live-monitor camera to a validated ONVIF preset."""
        camera = self._live_camera_for_ptz(camera_id)
        self.ptz.goto_preset(camera, preset_token)
        return {"ok": True}

    def camera_ptz_home(self, camera_id: str) -> dict[str, bool]:
        """Return a PTZ camera to its ONVIF home position."""
        camera = self._live_camera_for_ptz(camera_id)
        self.ptz.goto_home(camera)
        return {"ok": True}

    def source_jpeg_for(self, camera_id: str) -> bytes | None:
        """Return a one-shot full-source JPEG used by the ROI editor."""
        return self.manager.source_jpeg_for(camera_id)

    def qualification_status(self) -> dict[str, object]:
        """Return diagnostic-only qualification status, with no local paths."""
        return self.qualification.status()

    def capture_qualification_sample(self, payload: dict[str, object]) -> dict[str, object]:
        """Persist one deliberately labelled current snapshot; never alters runtime state."""
        return self.qualification.capture(payload)

    def scan_camera(
        self,
        camera_id: str,
        roi: dict[str, object] | None = None,
    ) -> list[dict[str, object]]:
        """One-shot scan for detector ROI setup or commissioning.

        ``roi`` is optional for backwards compatibility.  When supplied, the
        manager detects only inside that normalized rectangle but returns
        corners in full-frame coordinates, ready to persist as a reference.
        """
        region = None
        if roi is not None:
            if not isinstance(roi, dict):
                raise ValueError("ROI must be an object")
            try:
                region = ROIRegion(
                    x=float(roi["x"]),
                    y=float(roi["y"]),
                    width=float(roi["width"]),
                    height=float(roi["height"]),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("ROI must contain valid x, y, width and height") from exc
            if region.x + region.width > 1.0 or region.y + region.height > 1.0:
                raise ValueError("ROI must stay inside the source frame")
        return self.manager.scan_camera(camera_id, region)

    def manual_camera_reference(
        self,
        camera_id: str,
        slot_id: str,
        tag_bounds: dict[str, object],
    ) -> dict[str, object]:
        """Build a safe pending reference from an operator-marked tag boundary.

        The server owns the family codeword, so an operator never types bits or
        a Tag ID.  Manual geometry remains pending until runtime independently
        verifies the real tag; while pending it cannot create occupancy evidence.
        """
        config = self.manager.config
        camera = next((item for item in config.cameras if item.camera_id == camera_id), None)
        slot = next((item for item in config.slots if item.slot_id == slot_id), None)
        if camera is None:
            raise ValueError("Unknown camera")
        if slot is None or not slot.enabled:
            raise ValueError("Unknown or disabled warehouse slot")
        if not isinstance(tag_bounds, dict):
            raise ValueError("Tag boundary must be an object")
        raw_corners = tag_bounds.get("corners")
        if raw_corners is not None:
            corners = _ordered_manual_corners(raw_corners)
            xs = [point[0] for point in corners]
            ys = [point[1] for point in corners]
            boundary = ROIRegion(
                x=min(xs),
                y=min(ys),
                width=max(xs) - min(xs),
                height=max(ys) - min(ys),
            )
        else:
            try:
                boundary = ROIRegion(
                    x=float(tag_bounds["x"]),
                    y=float(tag_bounds["y"]),
                    width=float(tag_bounds["width"]),
                    height=float(tag_bounds["height"]),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    "Tag boundary must contain four corners or valid x, y, width and height"
                ) from exc
            corners = [
                [boundary.x, boundary.y + boundary.height],
                [boundary.x + boundary.width, boundary.y + boundary.height],
                [boundary.x + boundary.width, boundary.y],
                [boundary.x, boundary.y],
            ]
        if boundary.x + boundary.width > 1.0 or boundary.y + boundary.height > 1.0:
            raise ValueError("Tag boundary must stay inside the source frame")
        pattern = get_expected_pattern(config.warehouse.family, slot.tag_id)
        pad_factor = (
            (pattern.total_width / max(1, pattern.width_at_border) - 1.0) / 2.0
            + 0.15
        )
        pad_x = max(0.01, boundary.width * pad_factor)
        pad_y = max(0.01, boundary.height * pad_factor)
        roi_x = max(0.0, boundary.x - pad_x)
        roi_y = max(0.0, boundary.y - pad_y)
        roi = {
            "x": roi_x,
            "y": roi_y,
            "width": min(1.0 - roi_x, boundary.width + 2.0 * pad_x),
            "height": min(1.0 - roi_y, boundary.height + 2.0 * pad_y),
        }
        return {
            "roi": roi,
            "reference_version": 1,
            "reference_family": config.warehouse.family,
            "reference_tag_id": slot.tag_id,
            "reference_expected_bits": pattern.expected_bits,
            "reference_corners": corners,
            "reference_source": "manual",
            "reference_status": "PENDING_VERIFICATION",
        }

    def snapshot_for(self, camera_id: str, preview_profile: str | None = None):
        """Return the latest immutable worker snapshot for one camera."""
        return self.manager.snapshot_for(camera_id, preview_profile)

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
            "detection_mode": runtime.get("detection_mode", camera.detector_mode),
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

    def add_preview_client(
        self,
        camera_id: str,
        delta: int,
        preview_profile: str = "high",
    ) -> bool:
        """Register or release a browser so JPEG work is demand-driven."""
        return self.manager.add_preview_client(camera_id, delta, preview_profile)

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
        with self._safety_metrics_lock:
            stable_transitions_total = self._stable_transitions_total
            unsafe_empty_transitions = self._unsafe_empty_transitions
        with self._warehouse_runtime_lock:
            required_camera_ids = sorted(
                {
                    view.camera_id
                    for slot in self._warehouse_runtime.registry.slots
                    if slot.monitored
                    for view in slot.views
                }
            )
        recorder_summary = self.event_recorder.summary()
        # `EventRecorder.summary()` is also used by the diagnostics UI and can
        # contain an event payload.  Monitoring needs only bounded counters;
        # keep this endpoint free of recorder paths and event metadata.
        event_recorder = {
            key: recorder_summary[key]
            for key in (
                "enabled",
                "dropped_queue_full",
                "writer_failures",
                "retention_failures",
                "accepted",
            )
            if key in recorder_summary
        }
        if "persisted" in recorder_summary:
            event_recorder["persisted"] = recorder_summary["persisted"]
        return {
            "uptime_s": round(time.monotonic() - self._started_at, 3),
            "active_camera_count": sum(camera["enabled"] for camera in cameras),
            "configuration": dict(self._configuration_health),
            "stable_transitions_total": stable_transitions_total,
            "unsafe_empty_transitions": unsafe_empty_transitions,
            "safety_invariants": {
                "stable_transitions_total": stable_transitions_total,
                "unsafe_empty_transitions": unsafe_empty_transitions,
            },
            "required_camera_ids": required_camera_ids,
            "event_recorder": event_recorder,
            "cameras": [
                {
                    "id": camera["id"],
                    "enabled": camera["enabled"],
                    "state": camera["state"],
                    "capture_fps": camera.get("capture_fps"),
                    "processing_fps": camera.get("processing_fps", camera.get("fps")),
                    "capture_fps_sample": camera.get("capture_fps_sample"),
                    "processing_fps_sample": camera.get("processing_fps_sample"),
                    "detector_latency_ms": camera.get("detector_latency_ms"),
                    "pipeline_latency_ms": camera.get("pipeline_latency_ms"),
                    "jpeg_latency_ms": camera.get("jpeg_latency_ms"),
                    "geometry_verifier_latency_ms": camera.get(
                        "geometry_verifier_latency_ms"
                    ),
                    "grayscale_latency_ms": camera.get("grayscale_latency_ms"),
                    "bit_match_latency_ms": camera.get("bit_match_latency_ms"),
                    "alignment_search_latency_ms": camera.get(
                        "alignment_search_latency_ms"
                    ),
                    "captured_frames": camera.get("captured_frames", 0),
                    "processed_frames": camera.get("processed_frames", 0),
                    "skipped_frames": camera.get("skipped_frames", 0),
                    "frame_bytes": camera.get("frame_bytes", 0),
                    "recognition_pixel_format": camera.get(
                        "recognition_pixel_format", "bgr24"
                    ),
                    "recognition_transport_reason": camera.get(
                        "recognition_transport_reason"
                    ),
                    "recognition_transport_mib_s": camera.get(
                        "recognition_transport_mib_s", 0.0
                    ),
                    "preview_clients": camera.get("preview_clients", 0),
                    "configured_fps": camera.get("configured_fps"),
                    "capture_fps_limit": camera.get("capture_fps_limit"),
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
        """Render stable slot states and their durations in row-major order."""
        offline = self._allowed_camera_role == "warehouse_vision" and not self._running
        misaligned_slots = _misaligned_slot_ids(cameras)
        pending_slots = self._pending_commissioning_slot_ids()
        warehouse = self.manager.config.warehouse
        if not warehouse.configured:
            return {
                "generated_at": _utc(),
                "rows": 0,
                "columns": 0,
                "matrix": [],
                "state_age_s": [],
                "view_health": [],
                "summary": _summary([]),
            }
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        state_by_position = {
            (slot.row, slot.column): runtime.engine.state(slot.slot_id)
            for slot in runtime.registry.slots
        }
        slot_id_by_position = {
            (slot.row, slot.column): slot.slot_id for slot in runtime.registry.slots
        }
        slot_by_id = {slot.slot_id: slot for slot in runtime.registry.slots}
        now = time.monotonic()
        matrix = []
        state_age_s = []
        view_health = []
        for row in range(1, warehouse.rows + 1):
            states = []
            ages = []
            row_view_health = []
            for column in range(1, warehouse.columns + 1):
                slot_state = state_by_position.get((row, column))
                slot_id = slot_id_by_position.get((row, column), "")
                state_name = (
                    "UNKNOWN"
                    if offline
                    else "MISALIGNED"
                    if slot_id in misaligned_slots
                    else "PENDING_VERIFICATION"
                    if slot_id in pending_slots
                    else slot_state.stable_state if slot_state is not None else "UNKNOWN"
                )
                states.append(state_name)
                ages.append(
                    max(0.0, now - slot_state.stable_changed_at)
                    if slot_state is not None
                    and state_name in {"EMPTY", "OCCUPIED"}
                    and slot_state.stable_changed_at > 0.0
                    else None
                )
                slot = slot_by_id.get(slot_id)
                row_view_health.append(
                    self._slot_camera_views(slot, runtime, cameras)
                    if slot is not None
                    else []
                )
            matrix.append(states)
            state_age_s.append(ages)
            view_health.append(row_view_health)
        return {
            "generated_at": _utc(),
            "rows": warehouse.rows,
            "columns": warehouse.columns,
            "matrix": matrix,
            "state_age_s": state_age_s,
            "view_health": view_health,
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
        captured_at_s: float | None = None,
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
            if (
                matching is not None
                and matching.decision_margin >= runtime.engine.policy.minimum_decision_margin
            ):
                with self._camera_runtime_lock:
                    self._runtime_seen_views.add((camera.camera_id, slot.slot_id))
            eligible_healthy = self._eligible_healthy_cameras(slot, healthy)
            eligible_configured = self._eligible_configured_cameras(slot)
            if camera.camera_id not in eligible_configured:
                # An unproven assignment must not cast a negative vote merely
                # because its ROI happens not to contain this tag.
                continue
            observation_captured_at = (
                captured_at_s
                if captured_at_s is not None
                else matching.captured_at_s
                if matching is not None
                else processed_at
            )
            if matching is None and set(eligible_healthy) != set(eligible_configured):
                runtime.engine.incomplete_camera_quorum(
                    slot.slot_id,
                    now=processed_at,
                    healthy_camera_ids=eligible_healthy,
                )
                continue
            self._record_slot_observation(
                runtime,
                slot,
                camera.camera_id,
                SlotObservation(
                    slot_id=slot.slot_id,
                    tag_id=slot.tag_id,
                    camera_id=camera.camera_id,
                    visible=matching is not None,
                    decision_margin=(
                        float(matching.decision_margin) if matching is not None else None
                    ),
                    pixel_size=pixel_size,
                    captured_at=observation_captured_at,
                    processed_at=processed_at,
                    frame_sequence=sequence,
                    frame_age_ms=(
                        _frame_age_ms(observation_captured_at, processed_at)
                    ),
                    diagnostics={
                        "mode": "apriltag",
                        "visible": matching is not None,
                        "decision_margin": (
                            round(float(matching.decision_margin), 1)
                            if matching is not None
                            else None
                        ),
                        "minimum_decision_margin": (
                            runtime.engine.policy.minimum_decision_margin
                        ),
                        "pixel_size": round(pixel_size, 1) if pixel_size is not None else None,
                    },
                ),
                healthy_camera_ids=eligible_healthy,
            )

    def _record_visibility_cycle(
        self,
        camera: CameraConfig,
        evidence: tuple[SlotVisibilityEvidence, ...],
        captured_at: float,
        processed_at: float,
        sequence: int,
    ) -> None:
        """Feed already-associated partial-bit evidence into the existing slot engine."""
        with self._camera_runtime_lock:
            self._camera_runtime_states[camera.camera_id] = "online"
            healthy = tuple(
                camera_id
                for camera_id, state in self._camera_runtime_states.items()
                if state == "online"
            )
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        configured_slots = {slot.slot_id: slot for slot in runtime.registry.slots}
        for item in evidence:
            slot = configured_slots.get(item.slot_id)
            if slot is None or slot.tag_id != item.tag_id:
                continue
            with self._camera_runtime_lock:
                verification_key = (camera.camera_id, slot.slot_id)
                if item.occupancy_eligible:
                    self._runtime_verified_views.add(verification_key)
                    if item.result.visible:
                        self._runtime_seen_views.add(verification_key)
                else:
                    self._runtime_verified_views.discard(verification_key)
                    # Saving an estimated manual reference while goods cover
                    # the tag must not be interpreted as missing-tag evidence.
                    continue
                eligible_healthy = self._eligible_healthy_cameras(slot, healthy)
            result = item.result
            if not item.safe_for_missing_evidence:
                # A separately decoded, clean four-corner observation proved
                # that this tag/view moved. Feeding its bit-match miss into the
                # occupancy timer could incorrectly report goods. Suppress the
                # unsafe negative only; positive sightings remain authoritative.
                runtime.engine.view_unhealthy(
                    slot.slot_id,
                    camera.camera_id,
                    healthy_camera_ids=eligible_healthy,
                    now=processed_at,
                )
                continue
            eligible_configured = self._eligible_configured_cameras(slot)
            if not result.visible and set(eligible_healthy) != set(eligible_configured):
                runtime.engine.incomplete_camera_quorum(
                    slot.slot_id,
                    now=processed_at,
                    healthy_camera_ids=eligible_healthy,
                )
                continue
            self._record_slot_observation(
                runtime,
                slot,
                camera.camera_id,
                SlotObservation(
                    slot_id=slot.slot_id,
                    tag_id=slot.tag_id,
                    camera_id=camera.camera_id,
                    visible=result.visible,
                    decision_margin=None,
                    pixel_size=None,
                    captured_at=captured_at,
                    processed_at=processed_at,
                    frame_sequence=sequence,
                    frame_age_ms=_frame_age_ms(captured_at, processed_at),
                    visibility_score=result.visibility_score,
                    diagnostics=_bit_match_history_diagnostics(item),
                ),
                healthy_camera_ids=eligible_healthy,
            )

    def _capture_slot_evidence(
        self,
        slot: object,
        state: str,
        trigger_camera_id: str,
    ) -> tuple[str, bytes | None]:
        """Capture JPEG evidence for confirmed slot transition with multi-camera fallback.

        1. Try trigger_camera_id with its specific slot ROI.
        2. Fall back to any other camera assigned to this slot with its ROI.
        3. Fall back to full frame of trigger camera without ROI.
        """
        slot_id = getattr(slot, "slot_id", None)
        tag_id = getattr(slot, "tag_id", None)
        views = tuple(getattr(slot, "views", ()))

        # 1. Primary: trigger_camera_id with configured ROI
        trigger_view = next(
            (v for v in views if getattr(v, "camera_id", None) == trigger_camera_id),
            None,
        )
        if trigger_view is not None:
            roi = (
                trigger_view.roi_x,
                trigger_view.roi_y,
                trigger_view.roi_width,
                trigger_view.roi_height,
            )
            try:
                evidence = self.manager.history_evidence_jpeg_for(
                    trigger_camera_id,
                    roi=roi,
                    slot_id=slot_id,
                    tag_id=tag_id,
                    state=state,
                )
                if evidence is not None:
                    return trigger_camera_id, evidence
            except TypeError:
                evidence = self.manager.history_evidence_jpeg_for(trigger_camera_id)
                if evidence is not None:
                    return trigger_camera_id, evidence
            except Exception:
                pass

        # 2. Multi-camera fallback: try other cameras assigned to this slot
        for alt_view in views:
            alt_cam_id = getattr(alt_view, "camera_id", None)
            if not alt_cam_id or alt_cam_id == trigger_camera_id:
                continue
            alt_roi = (
                alt_view.roi_x,
                alt_view.roi_y,
                alt_view.roi_width,
                alt_view.roi_height,
            )
            try:
                evidence = self.manager.history_evidence_jpeg_for(
                    alt_cam_id,
                    roi=alt_roi,
                    slot_id=slot_id,
                    tag_id=tag_id,
                    state=state,
                )
                if evidence is not None:
                    return alt_cam_id, evidence
            except Exception:
                pass

        # 3. Fall back to full frame of trigger camera without ROI
        try:
            evidence = self.manager.history_evidence_jpeg_for(trigger_camera_id)
            if evidence is not None:
                return trigger_camera_id, evidence
        except Exception:
            pass

        return trigger_camera_id, None

    def _record_slot_observation(
        self,
        runtime: WarehouseRuntime,
        slot: object,
        camera_id: str,
        observation: SlotObservation,
        *,
        healthy_camera_ids: tuple[str, ...],
    ) -> None:
        """Apply one vote and audit only a newly confirmed EMPTY/OCCUPIED state."""
        with self._slot_history_transition_lock:
            previous = runtime.engine.state(slot.slot_id)
            current = runtime.engine.record(
                observation,
                healthy_camera_ids=healthy_camera_ids,
            )
            previous_state = previous.stable_state if previous is not None else None
            if (
                current.stable_state not in {"EMPTY", "OCCUPIED"}
                or previous_state == current.stable_state
            ):
                return
            self._record_stable_transition_metrics(
                current=current,
                observation=observation,
                healthy_camera_ids=healthy_camera_ids,
                policy=runtime.engine.policy,
            )
            if (
                previous_state not in {"EMPTY", "OCCUPIED"}
                and self.slot_history.latest_state(slot.slot_id) == current.stable_state
            ):
                # Restart/reconfiguration temporarily resets the in-memory FSM.
                # Reconfirming the same persisted occupancy is not a physical
                # warehouse-state change and must not duplicate the timeline.
                self.notify_status_subscribers()
                return

            obs_time = (
                float(observation.processed_at)
                if isinstance(observation.processed_at, (int, float))
                and not isinstance(observation.processed_at, bool)
                and math.isfinite(float(observation.processed_at))
                else time.monotonic()
            )
            last_transition = self._last_slot_transition_at.get(slot.slot_id)
            if (
                last_transition is not None
                and (obs_time - last_transition) < 1.0
                and previous_state in {"EMPTY", "OCCUPIED"}
            ):
                # Suppress rapid sub-second flip-flops from multi-camera disagreements
                return
            self._last_slot_transition_at[slot.slot_id] = obs_time

            try:
                captured_cam_id, evidence = self._capture_slot_evidence(
                    slot=slot,
                    state=current.stable_state,
                    trigger_camera_id=camera_id,
                )
                self.slot_history.record(
                    occurred_at=time.time(),
                    slot_id=slot.slot_id,
                    tag_id=slot.tag_id,
                    state=current.stable_state,
                    previous_state=previous_state,
                    camera_id=captured_cam_id,
                    reason=current.reason,
                    evidence_jpeg=evidence,
                    diagnostics={
                        **(observation.diagnostics or {}),
                        "decision": {
                            "reason": current.reason,
                            "confidence_percent": round(current.confidence * 100.0, 1),
                            "source_camera_ids": list(current.source_camera_ids),
                            "trigger_camera_id": camera_id,
                            "captured_camera_id": captured_cam_id,
                            "empty_confirm_frames": runtime.engine.policy.empty_confirm_frames,
                            "empty_confirm_s": runtime.engine.policy.empty_confirm_s,
                            "occupied_confirm_s": runtime.engine.policy.occupied_confirm_s,
                        },
                    },
                )
            except Exception:
                # Audit persistence must never interrupt occupancy processing.
                LOGGER.exception("Could not store state history for slot %s", slot.slot_id)
            try:
                # This is intentionally independent of history/evidence persistence.
                self.event_recorder.record(
                    "SLOT_STATE_TRANSITION",
                    camera_id=camera_id,
                    slot_id=slot.slot_id,
                    previous_state=previous_state,
                    current_state=current.stable_state,
                    reason=current.reason,
                    expected_tag_id=slot.tag_id,
                    partial_match_evidence=(observation.diagnostics or {}),
                    metadata={"source_camera_ids": list(current.source_camera_ids)},
                )
            except Exception:
                LOGGER.exception(
                    "Could not enqueue state transition diagnostic for slot %s", slot.slot_id
                )
            finally:
                # Persistence is an audit side effect. A disk/database failure
                # must never prevent the confirmed live state reaching WebUI.
                self.notify_status_subscribers()

    def _record_stable_transition_metrics(
        self,
        *,
        current: Any,
        observation: SlotObservation,
        healthy_camera_ids: tuple[str, ...],
        policy: Any,
    ) -> None:
        """Count confirmed transitions without influencing their live outcome."""
        unsafe_empty = False
        if current.stable_state == "EMPTY":
            source_camera_ids = tuple(current.source_camera_ids)
            positive_reason = current.reason in {
                "tag_visible_confirmed",
                "tag_visible_recovery",
            }
            camera_ids_consistent = (
                bool(healthy_camera_ids)
                and bool(source_camera_ids)
                and set(source_camera_ids).issubset(set(healthy_camera_ids))
                and observation.camera_id in source_camera_ids
            )
            max_age_ms = policy.camera_evidence_max_age_s * 1000.0
            frame_age = observation.frame_age_ms
            state_age = current.observation_age_ms
            observation_stale = (
                not isinstance(frame_age, (int, float))
                or isinstance(frame_age, bool)
                or not math.isfinite(frame_age)
                or frame_age < 0
                or frame_age > max_age_ms
                or not isinstance(state_age, (int, float))
                or isinstance(state_age, bool)
                or not math.isfinite(state_age)
                or state_age < 0
                or state_age > max_age_ms
            )
            unsafe_empty = (
                not observation.qualified_visible(policy.minimum_decision_margin)
                or not positive_reason
                or not camera_ids_consistent
                or observation_stale
            )
        with self._safety_metrics_lock:
            self._stable_transitions_total += 1
            if unsafe_empty:
                self._unsafe_empty_transitions += 1

    def _eligible_healthy_cameras(
        self,
        slot: object,
        healthy_camera_ids: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Use only healthy warehouse-vision cameras in this slot's fusion quorum."""
        vision_camera_ids = {
            camera.camera_id
            for camera in self.manager.config.cameras
            if camera.is_warehouse_vision
        }
        return tuple(
            view.camera_id
            for view in slot.views
            if view.camera_id in healthy_camera_ids
            and view.camera_id in vision_camera_ids
            and self._view_is_proven(slot, view)
        )

    def _view_is_proven(self, slot: object, view: object) -> bool:
        """Return whether this camera has ever validly observed this slot tag."""
        key = (view.camera_id, slot.slot_id)
        if self._camera_detector_modes.get(view.camera_id) == "bit_match" and not (
            view.commissioning_status == "ACTIVE"
            or key in self._runtime_verified_views
        ):
            return False
        return (
            (
                view.has_bit_match_reference
                and view.commissioning_status == "ACTIVE"
            )
            or key in self._runtime_verified_views
            or key in self._runtime_seen_views
        )

    def _eligible_configured_cameras(self, slot: object) -> tuple[str, ...]:
        """Return enabled, commissioned views required for a negative vote."""
        enabled = tuple(
            camera.camera_id
            for camera in self.manager.config.cameras
            if camera.enabled and camera.is_warehouse_vision
        )
        with self._camera_runtime_lock:
            return self._eligible_healthy_cameras(slot, enabled)

    def _pending_commissioning_slot_ids(self) -> set[str]:
        """Return slots whose assigned views are all safely waiting verification."""
        with self._warehouse_runtime_lock:
            slots = self._warehouse_runtime.registry.slots
        with self._camera_runtime_lock:
            verified = set(self._runtime_verified_views)
            camera_modes = dict(self._camera_detector_modes)
        pending: set[str] = set()
        for slot in slots:
            if not slot.views:
                continue
            has_pending = False
            has_ready = False
            for view in slot.views:
                if camera_modes.get(view.camera_id) != "bit_match":
                    has_ready = True
                elif view.commissioning_status == "ACTIVE" or (
                    view.camera_id,
                    slot.slot_id,
                ) in verified:
                    has_ready = True
                elif view.commissioning_status == "PENDING_VERIFICATION":
                    has_pending = True
            if has_pending and not has_ready:
                pending.add(slot.slot_id)
        return pending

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
        try:
            self.event_recorder.record(
                "CAMERA_STATE_CHANGE" if new_state == "online" else "CAMERA_FAULT",
                camera_id=camera_id,
                previous_state=old_state,
                current_state=new_state,
                reason=reason,
                camera_health={"state": new_state, "occurred_at": occurred_at},
            )
        except Exception:
            LOGGER.exception("Could not enqueue camera diagnostic event")
        if new_state != "online":
            self._apply_camera_unhealthy_state(camera_id, healthy, occurred_at)
        self.notify_status_subscribers()

    def _reconcile_warehouse_camera_health(
        self, camera_states: dict[str, str], occurred_at: float
    ) -> None:
        """Apply already-active camera outages to a newly built warehouse runtime."""
        healthy = tuple(
            camera_id for camera_id, state in camera_states.items() if state == "online"
        )
        for camera in self.manager.config.cameras:
            if camera.enabled and camera_states.get(camera.camera_id) != "online":
                self._apply_camera_unhealthy_state(camera.camera_id, healthy, occurred_at)

    def _apply_camera_unhealthy_state(
        self,
        camera_id: str,
        healthy_camera_ids: tuple[str, ...],
        occurred_at: float,
    ) -> None:
        """Make a known unhealthy camera unavailable to every proven slot view."""
        configured = next(
            (
                camera
                for camera in self.manager.config.cameras
                if camera.camera_id == camera_id
            ),
            None,
        )
        if configured is None or not configured.enabled:
            return
        with self._warehouse_runtime_lock:
            runtime = self._warehouse_runtime
        for slot, view in runtime.registry.views_for_camera(camera_id):
            if not self._view_is_proven(slot, view):
                continue
            # Qualification belongs to a camera/slot view, not to the camera
            # globally.  An online camera that has never proved it can see this
            # tag must not keep the slot out of FAULT.
            eligible_healthy = self._eligible_healthy_cameras(slot, healthy_camera_ids)
            runtime.engine.camera_unhealthy(
                camera_id,
                healthy_camera_ids=eligible_healthy,
                now=occurred_at,
                eligible_slot_ids=frozenset((slot.slot_id,)),
            )

    def _record_qualification_capture(self, sample: object) -> None:
        """Observe a completed qualification write; never affect that capture."""
        try:
            self.event_recorder.record(
                "QUALIFICATION_CAPTURE",
                camera_id=getattr(sample, "camera_id", None),
                slot_id=getattr(sample, "slot_id", None),
                expected_tag_id=getattr(sample, "expected_tag_id", None),
                detected_tag_id=getattr(sample, "detected_tag_id", None),
                decision_margin=getattr(sample, "decision_margin", None),
                hamming=getattr(sample, "hamming", None),
                geometry_status=getattr(sample, "geometry_status", None),
                image_quality_status=getattr(sample, "image_quality_status", None),
                metadata={"sample_id": Path(getattr(sample, "image_path", "")).stem},
            )
        except Exception:
            LOGGER.exception("Could not enqueue qualification diagnostic event")

    def _slot_detail(
        self, slot_id: str, runtime: WarehouseRuntime | None = None
    ) -> dict[str, object]:
        """Return one slot without exposing camera connection credentials."""
        if runtime is None:
            with self._warehouse_runtime_lock:
                runtime = self._warehouse_runtime
        slot = runtime.registry.by_id(slot_id)
        state = runtime.engine.state(slot_id)
        cameras = self.manager.status()
        misaligned = slot_id in _misaligned_slot_ids(cameras)
        pending = slot_id in self._pending_commissioning_slot_ids()
        configured_cameras = list(dict.fromkeys(view.camera_id for view in slot.views))
        camera_views = self._slot_camera_views(slot, runtime, cameras)
        if self._allowed_camera_role == "warehouse_vision" and not self._running:
            return {
                "slot_id": slot_id,
                "state": "UNKNOWN",
                "occupancy_state": "UNKNOWN",
                "confidence": 0.0,
                "reason": "engine_stopped",
                "changed_at": None,
                "last_observation_at": None,
                "cameras": configured_cameras,
                "source_cameras": [],
                "camera_views": camera_views,
            }
        if state is None:
            return {
                "slot_id": slot_id,
                "state": (
                    "MISALIGNED"
                    if misaligned
                    else "PENDING_VERIFICATION" if pending else "UNKNOWN"
                ),
                "occupancy_state": "UNKNOWN",
                "confidence": 0.0,
                "reason": (
                    "geometry_misaligned"
                    if misaligned
                    else "commissioning_pending"
                    if pending
                    else "camera_unassigned" if not slot.monitored else "startup_unconfirmed"
                ),
                "changed_at": None,
                "last_observation_at": None,
                "cameras": configured_cameras,
                "source_cameras": [],
                "camera_views": camera_views,
            }
        return {
            "slot_id": slot_id,
            "state": (
                "MISALIGNED"
                if misaligned
                else "PENDING_VERIFICATION" if pending else state.stable_state
            ),
            "occupancy_state": state.stable_state,
            "confidence": state.confidence,
            "reason": (
                "geometry_misaligned"
                if misaligned
                else "commissioning_pending" if pending else state.reason
            ),
            "changed_at": state.changed_at,
            "stable_changed_at": state.stable_changed_at,
            "last_observation_at": state.last_observation_at,
            # ``cameras`` is the stable configured many-to-many assignment.
            # ``source_cameras`` identifies cameras that contributed to the
            # current runtime decision and may temporarily be a subset.
            "cameras": configured_cameras,
            "source_cameras": list(state.source_camera_ids),
            "camera_views": camera_views,
        }

    def _slot_camera_views(
        self,
        slot: object,
        runtime: WarehouseRuntime,
        cameras: list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        """Describe each assigned camera's current ability to prove one slot."""
        by_id = {str(camera.get("id")): camera for camera in cameras}
        now = time.monotonic()
        evidence = runtime.engine.view_evidence(getattr(slot, "slot_id"), now=now)
        with self._camera_runtime_lock:
            seen_views = set(self._runtime_seen_views)
        result: list[dict[str, str]] = []
        for view in getattr(slot, "views", ()):
            camera_id = str(view.camera_id)
            camera = by_id.get(camera_id, {})
            label = str(camera.get("label") or camera_id)
            runtime_state = str(camera.get("state") or "unavailable").lower()
            if runtime_state != "online":
                status, reason = "UNAVAILABLE", runtime_state
            elif camera_id in evidence and evidence[camera_id].visible:
                status, reason = "VISIBLE", "tag_visible"
            elif camera_id in evidence:
                status, reason = "MISSING", "tag_missing"
            elif (camera_id, getattr(slot, "slot_id")) not in seen_views:
                status, reason = "UNVERIFIED", "view_not_yet_proven"
            else:
                status, reason = "STALE", "evidence_expired"
            result.append(
                {
                    "camera_id": camera_id,
                    "label": label,
                    "status": status,
                    "reason": reason,
                }
            )
        return result


def _utc() -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(time.time(), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _summary(matrix: list[list[str]]) -> dict[str, int]:
    flat = [state for row in matrix for state in row]
    return {
        state.lower(): flat.count(state)
        for state in (
            "EMPTY",
            "OCCUPIED",
            "UNKNOWN",
            "FAULT",
            "MISALIGNED",
            "PENDING_VERIFICATION",
        )
    }


def _misaligned_slot_ids(cameras: list[dict[str, Any]]) -> set[str]:
    """Return only slots with a confirmed geometry change, never mere absence."""
    return {
        str(alert.get("slot_id"))
        for camera in cameras
        for alert in camera.get("geometry_alerts", [])
        if isinstance(alert, dict)
        and alert.get("status") == "CHANGED"
        and alert.get("slot_id")
    }


def _age_ms(timestamp: float | None, now: float) -> float | None:
    return None if timestamp is None else max(0.0, (now - timestamp) * 1000)


def _without_stale_references(slots: Any, warehouse: Any) -> Any:
    """Clear commissioned geometry when its family or expected slot ID changed."""
    if not isinstance(slots, list) or not isinstance(warehouse, dict):
        return slots
    family = warehouse.get("family")
    cleaned_slots: list[Any] = []
    reference_keys = {
        "reference_version",
        "reference_family",
        "reference_tag_id",
        "reference_expected_bits",
        "reference_corners",
        "reference_source",
        "reference_status",
    }
    for slot in slots:
        if not isinstance(slot, dict):
            cleaned_slots.append(slot)
            continue
        slot_copy = dict(slot)
        views = []
        for view in slot.get("views", []):
            if not isinstance(view, dict):
                views.append(view)
                continue
            view_copy = dict(view)
            if (
                view_copy.get("reference_family") not in (None, family)
                or view_copy.get("reference_tag_id") not in (None, slot.get("tag_id"))
            ):
                for key in reference_keys:
                    view_copy.pop(key, None)
            views.append(view_copy)
        slot_copy["views"] = views
        cleaned_slots.append(slot_copy)
    return cleaned_slots


def _slots_for_warehouse_layout(slots: Any, warehouse: Any) -> Any:
    """Reconcile schema-v2 slots with a warehouse-editor layout payload.

    Camera assignments follow the physical Tag ID, not the former row/column.
    Therefore moving an already scanned ID within the grid also moves all of
    its camera ROI and matcher references. A genuinely new ID stays
    unassigned, because copying another tag's geometry would be unsafe.
    """
    if not isinstance(slots, list) or not isinstance(warehouse, dict):
        return slots
    try:
        rows = int(warehouse.get("rows", 0))
        columns = int(warehouse.get("columns", 0))
        start = int(warehouse.get("start_tag_id", 0))
    except (TypeError, ValueError):
        return slots
    if rows <= 0 or columns <= 0:
        return []
    cells = warehouse.get("cells", [])
    if not isinstance(cells, list):
        return slots
    overrides: dict[tuple[int, int], Any] = {}
    for cell in cells:
        if not isinstance(cell, dict):
            return slots
        try:
            overrides[(int(cell["row"]), int(cell["column"]))] = cell["tag_id"]
        except (KeyError, TypeError, ValueError):
            return slots
    existing_by_position = {
        (slot.get("row"), slot.get("column")): slot
        for slot in slots
        if isinstance(slot, dict)
    }
    existing_by_tag_id = {
        slot.get("tag_id"): slot
        for slot in slots
        if isinstance(slot, dict) and slot.get("tag_id") is not None
    }
    used_tag_ids = {
        value
        for value in overrides.values()
        if isinstance(value, int) and not isinstance(value, bool)
    }
    missing_positions = [
        (row, column)
        for row in range(1, rows + 1)
        for column in range(1, columns + 1)
        if (row, column) not in overrides
    ]
    sequential_fill = any(
        start + (row - 1) * columns + column - 1 in used_tag_ids
        for row, column in missing_positions
    )
    next_available_tag_id = start

    def generated_tag_id(row: int, column: int) -> int:
        nonlocal next_available_tag_id
        preferred = start + (row - 1) * columns + column - 1
        if not sequential_fill and preferred not in used_tag_ids:
            used_tag_ids.add(preferred)
            return preferred
        while next_available_tag_id in used_tag_ids:
            next_available_tag_id += 1
        selected = next_available_tag_id
        used_tag_ids.add(selected)
        next_available_tag_id += 1
        return selected

    reconciled: list[dict[str, Any]] = []
    for row in range(1, rows + 1):
        for column in range(1, columns + 1):
            existing = existing_by_position.get((row, column), {})
            position = (row, column)
            tag_id = (
                overrides[position]
                if position in overrides
                else generated_tag_id(row, column)
            )
            matching_tag = existing_by_tag_id.get(tag_id, {})
            reconciled.append(
                {
                    "id": existing.get(
                        "id", f"R{row:02d}C{column:02d}"
                    ),
                    "row": row,
                    "column": column,
                    "tag_id": tag_id,
                    "enabled": existing.get("enabled", True),
                    "views": matching_tag.get("views", []),
                }
            )
    return reconciled

