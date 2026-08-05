"""FFmpeg-backed RTSP source with prompt, idempotent shutdown."""

from __future__ import annotations

import logging
import shutil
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
        prefer_native_resolution: bool = False,
    ) -> None:
        self._source = source
        self._requested_width = width
        self._requested_height = height
        self._width = width
        self._height = height
        self._fps = fps
        self._prefer_native_resolution = prefer_native_resolution
        self._read_timeout_us = max(0, round(read_timeout_s * 1_000_000))
        self._frame_size = width * height * 3
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def open(self) -> None:
        self.release()
        self._width, self._height = self._resolve_output_resolution()
        self._frame_size = self._width * self._height * 3
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            # Let FFmpeg select CUDA/DXVA/D3D11 when available. ``auto``
            # falls back to software decoding for unsupported GPUs/codecs.
            "-hwaccel",
            "auto",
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
            # Keep the first source frame in each configured-FPS time bucket.
            # Unlike FFmpeg's ``fps`` filter, this caps fast streams without
            # duplicating frames when a camera is slower than the configured cap.
            (
                "select=isnan(prev_selected_t)+"
                f"gt(floor(t*{self._fps}+0.000001)\\,"
                f"floor(prev_selected_t*{self._fps}+0.000001)),"
                f"scale={self._width}:{self._height}"
            ),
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
            "Using FFmpeg RTSP source %s at %dx%d with automatic hardware decoding",
            redact_camera_source(self._source),
            self._width,
            self._height,
        )

    def _resolve_output_resolution(self) -> tuple[int, int]:
        """Limit processing size without ever upscaling a smaller RTSP stream."""
        requested = self._requested_width, self._requested_height
        probe = shutil.which("ffprobe")
        if probe is None:
            return requested
        command = [
            probe,
            "-v",
            "error",
            "-rtsp_transport",
            "tcp",
            "-timeout",
            str(self._read_timeout_us),
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0:s=x",
            self._source,
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                check=True,
                text=True,
                timeout=max(2.0, self._read_timeout_us / 1_000_000),
            )
            width_text, height_text = result.stdout.strip().split("x", maxsplit=1)
            source_width, source_height = int(width_text), int(height_text)
        except (OSError, ValueError, subprocess.SubprocessError):
            LOGGER.debug("Could not probe RTSP resolution; using requested maximum")
            return requested
        if source_width <= 0 or source_height <= 0:
            return requested
        if self._prefer_native_resolution:
            LOGGER.info(
                "Using native RTSP resolution %dx%d",
                source_width,
                source_height,
            )
            return source_width, source_height
        if source_width < requested[0] or source_height < requested[1]:
            LOGGER.info(
                "RTSP stream is %dx%d, lower than requested %dx%d; avoiding upscale",
                source_width,
                source_height,
                *requested,
            )
            return source_width, source_height
        return requested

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
        # ``raw_frame`` is immutable bytes. NumPy keeps it alive as the
        # backing store, so this view is safe to return without duplicating
        # the full BGR frame.
        frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape(
            self._height,
            self._width,
            3,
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

    @property
    def output_fps_capped(self) -> bool:
        # The select filter in open() drops frames above the configured rate.
        return True
