"""FFmpeg-backed RTSP source with prompt, idempotent shutdown."""

from __future__ import annotations

import logging
import subprocess
import threading
import time

import numpy as np

from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.redaction import redact_camera_source

LOGGER = logging.getLogger(__name__)


class FfmpegRtspSource(CameraSource):
    """Receive scaled BGR frames from one FFmpeg RTSP process."""

    def __init__(
        self,
        source: str,
        *,
        width: int,
        height: int,
        fps: int,
        read_timeout_s: float = 5.0,
    ) -> None:
        self._source = source
        self._width = width
        self._height = height
        self._fps = fps
        self._read_timeout_us = max(0, round(read_timeout_s * 1_000_000))
        self._frame_size = width * height * 3
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def open(self) -> None:
        self.release()
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-rtsp_transport",
            "tcp",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            # ``-timeout`` is the RTSP input option supported by current
            # Windows FFmpeg builds.  ``-rw_timeout`` makes FFmpeg exit
            # before opening the stream on FFmpeg 8.x.
            "-timeout",
            str(self._read_timeout_us),
            "-i",
            self._source,
            "-an",
            "-vf",
            f"scale={self._width}:{self._height}",
            "-vsync",
            "0",
            "-pix_fmt",
            "bgr24",
            "-f",
            "rawvideo",
            "-",
        ]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=self._frame_size * 2,
            )
        except OSError as exc:
            raise RuntimeError("Failed to start FFmpeg for RTSP capture") from exc
        if process.stdout is None:
            process.kill()
            process.wait(timeout=2)
            raise RuntimeError("FFmpeg did not provide a video output pipe")
        with self._lock:
            self._process = process
        LOGGER.info(
            "Using FFmpeg RTSP source %s at %dx%d",
            redact_camera_source(self._source),
            self._width,
            self._height,
        )

    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        with self._lock:
            process = self._process
        if process is None or process.stdout is None:
            raise RuntimeError("Camera not opened — call open() first")
        try:
            raw_frame = process.stdout.read(self._frame_size)
        except (OSError, ValueError):
            return None, None
        if len(raw_frame) != self._frame_size:
            return None, None
        frame = (
            np.frombuffer(raw_frame, dtype=np.uint8)
            .reshape(
                self._height,
                self._width,
                3,
            )
            .copy()
        )
        return frame, time.monotonic()

    def release(self) -> None:
        with self._lock:
            process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
        if process.stdout is not None:
            process.stdout.close()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                LOGGER.warning("FFmpeg process did not exit after forced termination")
        LOGGER.debug("FFmpeg RTSP source released")

    @property
    def actual_resolution(self) -> tuple[int, int]:
        return self._width, self._height

    @property
    def actual_fps(self) -> None:
        return None
