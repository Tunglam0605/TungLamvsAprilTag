"""Application service that joins monitoring, warehouse state and persistence."""

from __future__ import annotations

import hmac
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
from tunglam_apriltag.warehouse.event_store import WarehouseEventStore
from tunglam_apriltag.warehouse.slot_observer import TagPresenceIndex
from tunglam_apriltag.web.security import CAMERA_ADMIN_COOKIE, SessionStore


def _configured_tag_ids(config: MonitoringConfig) -> tuple[int, ...]:
    return config.warehouse.tag_ids()


class WebUiApplication:
    """Authenticated application service; it has no HTTP or HTML dependency."""

    def __init__(
        self,
        config_path: Path | str,
        token: str,
        session_seconds: int = 1800,
        database_path: Path | str = "data/warehouse.db",
        output_token: str | None = None,
        camera_admin_token: str | None = None,
    ) -> None:
        self.config_path = Path(config_path).resolve()
        self.output_token = output_token or token
        self.sessions = SessionStore(token, session_seconds)
        self.camera_admin_sessions = SessionStore(
            camera_admin_token or token,
            session_seconds,
            cookie_name=CAMERA_ADMIN_COOKIE,
        )
        self.event_store = WarehouseEventStore(database_path)
        config = load_monitoring_config(self.config_path)
        self.presence = TagPresenceIndex(config.presence_timeout_s, _configured_tag_ids(config))
        self.manager = CameraMonitorManager(
            config,
            presence_callback=self._record_presence,
            audit_callback=self._record_audit,
        )

    def start(self) -> None:
        self.manager.start()

    def close(self) -> None:
        self.manager.close()
        self.event_store.close()

    def authorized(self, cookie_header: str | None) -> bool:
        return self.sessions.authorized(cookie_header)

    def login(self, token: Any, client_ip: str) -> str | None:
        return self.sessions.login(token, client_ip)

    def camera_authorized(self, cookie_header: str | None) -> bool:
        return self.camera_admin_sessions.authorized(cookie_header)

    def camera_login(self, token: Any, client_ip: str) -> str | None:
        return self.camera_admin_sessions.login(token, client_ip)

    def logout(self, cookie_header: str | None) -> None:
        self.sessions.logout(cookie_header)
        self.camera_admin_sessions.logout(cookie_header)

    def cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        return self.sessions.cookie_header(session_id, clear=clear)

    def camera_cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        return self.camera_admin_sessions.cookie_header(session_id, clear=clear)

    def config(self, *, include_camera_sources: bool = True) -> dict[str, Any]:
        mapping = monitoring_config_to_mapping(self.manager.config)
        if not include_camera_sources:
            for camera in mapping["cameras"]:
                camera["source"] = ""
        return mapping

    def status(self) -> dict[str, Any]:
        cameras = self.manager.status()
        return {
            "version": __version__,
            "cameras": cameras,
            "warehouse": self._warehouse_status(cameras),
            "recent_events": self.event_store.recent(15),
        }

    def output_status(self) -> dict[str, object]:
        """Public matrix contract, deliberately without tag or camera identifiers."""
        return self._warehouse_status(self.manager.status())

    def output_authorized(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(token, self.output_token)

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
        candidate = monitoring_config_from_mapping(
            {
                "schema_version": current.schema_version,
                "webui": {
                    "bind": current.bind,
                    "port": current.port,
                    "event_cooldown_s": current.event_cooldown_s,
                    "presence_timeout_s": current.presence_timeout_s,
                    "camera_stale_after_s": current.camera_stale_after_s,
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
                "slots": current_mapping["slots"],
            }
        )
        save_monitoring_config(self.config_path, candidate)
        self.presence.configure(candidate.presence_timeout_s, _configured_tag_ids(candidate))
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
        return self.manager.source_jpeg_for(camera_id)

    def snapshot_for(self, camera_id: str):
        return self.manager.snapshot_for(camera_id)

    def add_preview_client(self, camera_id: str, delta: int) -> bool:
        return self.manager.add_preview_client(camera_id, delta)

    def _warehouse_status(self, cameras: list[dict[str, Any]]) -> dict[str, object]:
        return self.presence.warehouse_snapshot(
            self.manager.config.warehouse,
            self.manager.config.cameras,
            {camera["id"]: camera["state"] for camera in cameras},
        )

    def _record_presence(self, camera: CameraConfig, detection: TagDetection) -> None:
        del camera
        self.presence.observe(detection)

    def _record_audit(self, camera: CameraConfig, detection: TagDetection) -> None:
        self.event_store.record(camera, detection)
