"""Independent color capture used only while a WebUI preview has viewers."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import numpy as np

from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.factory import make_camera_source
from tunglam_apriltag.camera.models import CameraConfig

LOGGER = logging.getLogger(__name__)


class DemandColorPreviewCapture:
    """Open a second BGR stream only while at least one preview client exists."""

    def __init__(
        self,
        config: CameraConfig,
        stop_event: threading.Event,
        has_clients: Callable[[], bool],
        capture_options: Callable[[], tuple[int | None, float | None]],
        offer_frame: Callable[[np.ndarray], None],
        *,
        read_timeout_s: float,
        fps_limit: int | None = None,
    ) -> None:
        self._config = config
        self._stop_event = stop_event
        self._has_clients = has_clients
        self._capture_options = capture_options
        self._offer_frame = offer_frame
        self._read_timeout_s = read_timeout_s
        self._fps_limit = config.fps if fps_limit is None else fps_limit
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._source: CameraSource | None = None
        self._active_options: tuple[int | None, float | None] | None = None
        self._thread = threading.Thread(
            target=self._run,
            name=f"apriltag-color-preview-{config.camera_id}",
        )

    def start(self) -> None:
        """Start the dormant supervisor; it opens no RTSP stream yet."""
        self._thread.start()

    def clients_changed(self, active: bool) -> None:
        """Wake on first viewer and promptly close capture after the last."""
        self._wake.set()
        with self._lock:
            source = self._source
            active_options = self._active_options
        if source is not None and (
            not active or active_options != self._capture_options()
        ):
            source.release()

    def stop(self) -> None:
        """Unblock capture and request bounded shutdown."""
        self._wake.set()
        with self._lock:
            source = self._source
        if source is not None:
            source.release()

    def join(self, timeout: float) -> None:
        """Wait for the on-demand preview supervisor."""
        if self._thread.ident is not None:
            self._thread.join(timeout=max(0.0, timeout))

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if not self._has_clients():
                self._wake.wait(timeout=0.25)
                self._wake.clear()
                continue
            maximum_width, maximum_fps = self._capture_options()
            effective_fps = (
                self._fps_limit
                if maximum_fps is None
                else min(self._fps_limit, max(1, round(maximum_fps)))
            )
            source = make_camera_source(
                self._config.source,
                width=self._config.width,
                height=self._config.height,
                fps=effective_fps,
                read_timeout_s=self._read_timeout_s,
                prefer_native_resolution=self._config.resolution_mode == "auto",
                pixel_format="bgr24",
                maximum_width=maximum_width,
                prefer_cached_resolution=True,
                low_latency_start=True,
                thread_budget=2,
            )
            with self._lock:
                self._source = source
                self._active_options = (maximum_width, maximum_fps)
            try:
                with source:
                    for frame, _captured_at_s in source:
                        if self._stop_event.is_set() or not self._has_clients():
                            break
                        self._offer_frame(frame)
            except Exception as exc:
                if not self._stop_event.is_set() and self._has_clients():
                    LOGGER.warning(
                        "Camera %s color preview unavailable: %s",
                        self._config.camera_id,
                        type(exc).__name__,
                    )
            finally:
                source.release()
                with self._lock:
                    if self._source is source:
                        self._source = None
                        self._active_options = None
            if self._has_clients() and not self._stop_event.is_set():
                self._stop_event.wait(1.0)

