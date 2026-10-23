"""Video-only composition: no warehouse, detection callbacks, or MQTT publisher."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.manager import CameraMonitorManager
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.onvif_ptz import OnvifPtzController
from tunglam_apriltag.runtime.engine import EngineController
from tunglam_apriltag.runtime.role_scope import scope_monitoring_config

LOGGER = logging.getLogger(__name__)


class LiveMonitorService:
    """Own only live-monitor workers and PTZ, with independent engine lifecycle."""

    def __init__(
        self,
        config: MonitoringConfig,
        *,
        manager_factory: Callable[[MonitoringConfig], CameraMonitorManager] = CameraMonitorManager,
        ptz: OnvifPtzController | None = None,
    ) -> None:
        self.config = scope_monitoring_config(config, "live_monitor")
        self.manager = manager_factory(self.config)
        self.ptz = ptz if ptz is not None else OnvifPtzController()
        self._ptz_lock = threading.RLock()
        self._ptz_moving: set[str] = set()
        self.engine = EngineController(self.manager.start, self._stop_workers)

    def _stop_workers(self) -> None:
        # Serialize a final STOP after outstanding ONVIF moves so an engine
        # switch cannot leave a moving camera waiting for its PT2S timeout.
        with self._ptz_lock:
            moving = tuple(self._ptz_moving)
            self._ptz_moving.clear()
            for camera_id in moving:
                try:
                    self.ptz.stop(self._camera(camera_id))
                except Exception:
                    LOGGER.warning("PTZ stop failed during live engine shutdown: %s", camera_id)
        self.manager.close()

    def start(self) -> dict[str, Any]:
        return self.engine.start()

    def stop(self) -> dict[str, Any]:
        return self.engine.stop()

    def status(self) -> dict[str, Any]:
        safe_fields = {
            "id", "label", "zone", "enabled", "role", "state", "error",
            "fps", "last_frame_at", "reconnect_count", "has_frame",
        }
        cameras = [
            {key: value for key, value in camera.items() if key in safe_fields}
            for camera in self.manager.status()
        ]
        return {"engine": self.engine.status(), "cameras": cameras}

    def cameras(self) -> list[dict[str, Any]]:
        return [
            {"id": camera.camera_id, "label": camera.label, "ptz_enabled": camera.ptz_enabled}
            for camera in self.config.cameras
        ]

    def _camera(self, camera_id: str) -> CameraConfig:
        for camera in self.config.cameras:
            if camera.camera_id == camera_id:
                return camera
        raise LookupError("Camera not found")

    def _running_camera(self, camera_id: str) -> CameraConfig:
        camera = self._camera(camera_id)
        if self.engine.status()["state"] != "RUNNING":
            raise RuntimeError("Live monitor engine is stopped")
        if not camera.enabled:
            raise ValueError("Camera is disabled")
        return camera

    def add_preview_client(self, camera_id: str, delta: int, profile: str = "high") -> bool:
        if delta > 0 and self.engine.status()["state"] != "RUNNING":
            return False
        if not any(camera.camera_id == camera_id for camera in self.config.cameras):
            return False
        return self.manager.add_preview_client(camera_id, delta, profile)

    def snapshot_for(self, camera_id: str, profile: str = "high") -> Any:
        self._camera(camera_id)
        return self.manager.snapshot_for(camera_id, profile)

    def ptz_capabilities(self, camera_id: str) -> dict[str, Any]:
        return self.ptz.capabilities(self._running_camera(camera_id)).to_mapping()

    def ptz_move(self, camera_id: str, *, pan: float, tilt: float, zoom: float) -> None:
        with self._ptz_lock:
            self.ptz.move(
                self._running_camera(camera_id), pan=pan, tilt=tilt, zoom=zoom
            )
            self._ptz_moving.add(camera_id)

    def ptz_stop(self, camera_id: str) -> None:
        with self._ptz_lock:
            self.ptz.stop(self._running_camera(camera_id))
            self._ptz_moving.discard(camera_id)

    def close(self) -> None:
        if self.engine.status()["state"] != "STOPPED":
            self.engine.stop()
