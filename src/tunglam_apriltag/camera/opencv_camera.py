"""OpenCV-based camera adapter.

Uses ``cv2.VideoCapture`` internally.  All platform-/device-specific
parameters (index, resolution, FPS) come from configuration, not from
hard-coded values.
"""

from __future__ import annotations

import logging
import time

import cv2
import numpy as np

from tunglam_apriltag.camera.base import CameraSource

LOGGER = logging.getLogger(__name__)


class OpencvCamera(CameraSource):
    """Camera source backed by OpenCV ``VideoCapture``.

    Parameters
    ----------
    index:
        Device index passed to ``VideoCapture``.
    width:
        Requested frame width in pixels.
    height:
        Requested frame height in pixels.
    fps:
        Requested frames-per-second.
    """

    def __init__(
        self,
        index: int = 0,
        width: int = 640,
        height: int = 480,
        fps: int = 30,
    ) -> None:
        self._index = index
        self._width = width
        self._height = height
        self._fps = fps
        self._cap: cv2.VideoCapture | None = None
        self._sequence: int = 0

    # ------------------------------------------------------------------
    # CameraSource interface
    # ------------------------------------------------------------------

    def open(self) -> None:
        if self._cap is not None:
            LOGGER.warning("Camera %d already open, closing first", self._index)
            self.release()

        LOGGER.info(
            "Opening camera %d (%dx%d @ %d FPS)",
            self._index,
            self._width,
            self._height,
            self._fps,
        )
        cap = cv2.VideoCapture(self._index)

        if not cap.isOpened():
            raise RuntimeError(f"Failed to open camera index {self._index}")

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._height)
        cap.set(cv2.CAP_PROP_FPS, self._fps)

        actual_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        actual_fps = cap.get(cv2.CAP_PROP_FPS)

        LOGGER.debug("Camera opened: %dx%d @ %.1f FPS", actual_width, actual_height, actual_fps)

        self._cap = cap
        self._sequence = 0

    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        if self._cap is None:
            raise RuntimeError("Camera not opened — call open() first")

        ret, frame = self._cap.read()
        if not ret or frame is None:
            return None, None

        captured_at_s = time.monotonic()
        self._sequence += 1

        return frame, captured_at_s

    def release(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None
            LOGGER.debug("Camera %d released", self._index)
