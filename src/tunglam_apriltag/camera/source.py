"""OpenCV camera-source adapter without retry or reconnect policy."""

from __future__ import annotations

import logging
import os
import time

import cv2
import numpy as np

from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.redaction import redact_camera_source

LOGGER = logging.getLogger(__name__)


class OpenCvCameraSource(CameraSource):
    """Read a webcam, file or RTSP stream through OpenCV exactly once per open."""

    def __init__(
        self,
        source: str | int = 0,
        *,
        width: int = 640,
        height: int = 480,
        fps: int = 30,
    ) -> None:
        """Store requested capture settings; the device opens lazily."""
        self._source = source
        self._width = width
        self._height = height
        self._fps = fps
        self._cap: cv2.VideoCapture | None = None
        self._actual_width: int | None = None
        self._actual_height: int | None = None
        self._actual_fps: float | None = None

    def open(self) -> None:
        """Open the configured source and record settings accepted by its backend."""
        self.release()
        safe_source = redact_camera_source(self._source)
        LOGGER.info(
            "Opening camera source %s (%dx%d @ %d FPS)",
            safe_source,
            self._width,
            self._height,
            self._fps,
        )
        if isinstance(self._source, str) and self._source.lower().startswith("rtsp://"):
            os.environ.setdefault(
                "OPENCV_FFMPEG_CAPTURE_OPTIONS",
                "rtsp_transport;tcp|stimeout;10000000|max_delay;500000",
            )
            capture = cv2.VideoCapture(self._source, cv2.CAP_FFMPEG)
        else:
            capture = cv2.VideoCapture(self._source)
        try:
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except cv2.error:
            LOGGER.debug("CAP_PROP_BUFFERSIZE is not supported by this backend")
        if not capture.isOpened():
            capture.release()
            raise RuntimeError("Failed to open camera source")
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, self._width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self._height)
        capture.set(cv2.CAP_PROP_FPS, self._fps)
        self._cap = capture
        self._actual_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        self._actual_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self._actual_fps = capture.get(cv2.CAP_PROP_FPS)
        LOGGER.debug(
            "Camera source %s opened at %dx%d @ %.1f FPS",
            safe_source,
            self._actual_width,
            self._actual_height,
            self._actual_fps,
        )

    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        """Read one BGR frame and timestamp it with the monotonic clock."""
        if self._cap is None:
            raise RuntimeError("Camera not opened — call open() first")
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None, None
        return frame, time.monotonic()

    def release(self) -> None:
        """Release the OpenCV handle if it is currently open."""
        capture, self._cap = self._cap, None
        if capture is not None:
            capture.release()

    @property
    def actual_resolution(self) -> tuple[int, int] | None:
        """Return the dimensions reported by OpenCV after opening."""
        if self._actual_width is None or self._actual_height is None:
            return None
        return self._actual_width, self._actual_height

    @property
    def actual_fps(self) -> float | None:
        """Return the frame rate reported by OpenCV after opening."""
        return self._actual_fps

    @property
    def output_fps_capped(self) -> bool:
        """Report that OpenCV cannot guarantee enforcement of requested FPS."""
        # CAP_PROP_FPS is advisory and some OpenCV backends silently ignore it.
        return False

