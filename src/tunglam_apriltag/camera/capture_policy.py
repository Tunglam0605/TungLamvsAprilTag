"""Capture source configuration and per-session publish pacing.

These policies are intentionally independent of threads, RTSP connection
ownership, recognition and preview. CameraWorker owns the source lifecycle.
"""

from __future__ import annotations

import math
from typing import Any

from tunglam_apriltag.camera.models import CameraConfig


def build_capture_source_options(
    config: CameraConfig,
    *,
    capture_fps: int,
    read_timeout_s: float,
    recognition_pixel_format: str,
) -> dict[str, Any]:
    """Build exactly one recognition/liveness source's transport options."""
    options: dict[str, Any] = {
        "width": config.width,
        "height": config.height,
        "fps": capture_fps,
        "read_timeout_s": read_timeout_s,
        "prefer_native_resolution": config.resolution_mode == "auto",
    }
    if config.is_live_monitor:
        # A Live camera runs only a small grayscale health stream here.
        # Its color stream is demand-driven and owned by preview_capture.py.
        options.update(
            pixel_format="gray8",
            maximum_width=640,
            prefer_cached_resolution=True,
            low_latency_start=True,
            thread_budget=1,
        )
    elif recognition_pixel_format != "bgr24":
        options["pixel_format"] = recognition_pixel_format
    return options


class CaptureOutputPacer:
    """Gate one RTSP source session without buffering older frames.

    A backend declaring its own output-FPS cap bypasses this gate. Instantiate
    a new pacer for every RTSP reconnect so old deadlines cannot cross sessions.
    """

    def __init__(self, *, fps_limit: int, output_fps_capped: bool) -> None:
        interval = 1.0 / fps_limit
        self._interval_s = interval
        self._early_tolerance_s = min(interval * 0.1, 0.01)
        self._output_fps_capped = output_fps_capped
        self._next_publish_at: float | None = None

    def should_publish(self, capture_tick: float) -> bool:
        """Allow a first/newest frame and discard only truly early arrivals."""
        if self._output_fps_capped:
            return True
        if self._next_publish_at is None:
            self._next_publish_at = capture_tick + self._interval_s
            return True

        earliest = self._next_publish_at - self._early_tolerance_s
        if capture_tick < earliest and not math.isclose(
            capture_tick, earliest, rel_tol=0.0, abs_tol=1e-9
        ):
            return False
        if capture_tick < self._next_publish_at:
            self._next_publish_at += self._interval_s
        else:
            elapsed_intervals = int(
                (capture_tick - self._next_publish_at) / self._interval_s
            )
            self._next_publish_at += (elapsed_intervals + 1) * self._interval_s
        return True
