"""FFmpeg-backed RTSP source with prompt, idempotent shutdown."""

from __future__ import annotations

import functools
import logging
import queue
import shutil
import subprocess
import sys
import threading
import time

import numpy as np

from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.redaction import redact_camera_source

LOGGER = logging.getLogger(__name__)

_SOFTWARE_DECODE_BACKEND = "software"
_NATIVE_RESOLUTION_CACHE: dict[str, tuple[int, int]] = {}
_NATIVE_RESOLUTION_CACHE_LOCK = threading.Lock()


@functools.lru_cache(maxsize=8)
def _probe_hardware_accelerators(ffmpeg_path: str) -> frozenset[str]:
    """Return hardware acceleration methods compiled into one FFmpeg binary."""
    try:
        result = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-hwaccels"],
            capture_output=True,
            check=True,
            text=True,
            timeout=5.0,
        )
    except (OSError, subprocess.SubprocessError):
        LOGGER.debug("Could not query FFmpeg hardware acceleration support")
        return frozenset()
    output = "\n".join((getattr(result, "stdout", "") or "", getattr(result, "stderr", "") or ""))
    return frozenset(
        line.strip().lower()
        for line in output.splitlines()
        if line.strip().replace("_", "").isalnum()
    )


def _hardware_backend_candidates() -> tuple[str, ...]:
    """Order portable FFmpeg backends by the host platform's native path."""
    if sys.platform == "win32":
        return "d3d11va", "dxva2", "qsv", "cuda"
    if sys.platform == "darwin":
        return ("videotoolbox",)
    return "vaapi", "qsv", "cuda", "vdpau"


def _cached_native_resolution(source: str) -> tuple[int, int] | None:
    """Return a process-local probe result keyed by a credential-redacted URL."""
    cache_key = redact_camera_source(source)
    with _NATIVE_RESOLUTION_CACHE_LOCK:
        return _NATIVE_RESOLUTION_CACHE.get(cache_key)


def _remember_native_resolution(source: str, resolution: tuple[int, int]) -> None:
    """Cache a successful native-resolution probe without retaining credentials."""
    cache_key = redact_camera_source(source)
    with _NATIVE_RESOLUTION_CACHE_LOCK:
        _NATIVE_RESOLUTION_CACHE[cache_key] = resolution


class FfmpegRtspSource(CameraSource):
    """Receive scaled BGR24 or GRAY8 frames from one FFmpeg RTSP process."""

    def __init__(
        self,
        source: str,
        *,
        width: int,
        height: int,
        fps: int,
        read_timeout_s: float = 5.0,
        prefer_native_resolution: bool = False,
        pixel_format: str = "bgr24",
        maximum_width: int | None = None,
        prefer_cached_resolution: bool = False,
        low_latency_start: bool = False,
        thread_budget: int | None = None,
    ) -> None:
        """Store RTSP and output settings; FFmpeg starts lazily in ``open``."""
        self._source = source
        self._requested_width = width
        self._requested_height = height
        self._width = width
        self._height = height
        self._fps = fps
        self._prefer_native_resolution = prefer_native_resolution
        self._maximum_width = maximum_width
        self._prefer_cached_resolution = prefer_cached_resolution
        self._low_latency_start = low_latency_start
        self._thread_budget = (
            None if thread_budget is None else max(1, min(int(thread_budget), 8))
        )
        if pixel_format not in {"bgr24", "gray8"}:
            raise ValueError("pixel_format must be 'bgr24' or 'gray8'")
        self._pixel_format = pixel_format
        self._channels = 3 if pixel_format == "bgr24" else 1
        self._read_timeout_us = max(0, round(read_timeout_s * 1_000_000))
        self._frame_size = width * height * self._channels
        self._process: subprocess.Popen[bytes] | None = None
        self._reader_process: subprocess.Popen[bytes] | None = None
        self._reader_queue: queue.Queue[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed = True
        self._decode_backend: str | None = None
        self._decode_fallback_reason: str | None = None
        self._software_fallback_attempted = False
        self._standard_start_fallback_attempted = False
        self._frames_read = 0

    def open(self) -> None:
        """Probe dimensions, choose a decoder and start one FFmpeg subprocess."""
        self.release()
        with self._lock:
            self._closed = False
        try:
            self._width, self._height = self._resolve_output_resolution()
            self._frame_size = self._width * self._height * self._channels
            ffmpeg_path = shutil.which("ffmpeg")
            self._decode_backend = self._select_decode_backend(ffmpeg_path)
            self._decode_fallback_reason = (
                "no_supported_hardware_backend"
                if self._decode_backend == _SOFTWARE_DECODE_BACKEND
                else None
            )
            self._software_fallback_attempted = False
            self._standard_start_fallback_attempted = False
            self._frames_read = 0
            process = self._spawn_process(
                ffmpeg_path or "ffmpeg",
                self._decode_backend,
            )
        except Exception:
            with self._lock:
                self._closed = True
            raise
        with self._lock:
            if self._closed:
                self._stop_process(process)
                raise RuntimeError("FFmpeg source was closed while opening")
            self._process = process
        self._ensure_reader(process)
        LOGGER.info(
            "Using FFmpeg RTSP source %s at %dx%d with %s decoding",
            redact_camera_source(self._source),
            self._width,
            self._height,
            self._decode_backend,
        )

    def _select_decode_backend(self, ffmpeg_path: str | None) -> str:
        """Select the first platform-preferred accelerator compiled into FFmpeg."""
        if ffmpeg_path is None:
            return _SOFTWARE_DECODE_BACKEND
        available = _probe_hardware_accelerators(ffmpeg_path)
        return next(
            (candidate for candidate in _hardware_backend_candidates() if candidate in available),
            _SOFTWARE_DECODE_BACKEND,
        )

    def _spawn_process(
        self,
        ffmpeg_path: str,
        decode_backend: str,
    ) -> subprocess.Popen[bytes]:
        command = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "warning",
        ]
        if self._thread_budget is not None:
            # Avoid one FFmpeg process auto-spawning threads for every logical
            # CPU. With many live cameras, bounded per-stream parallelism gives
            # much more stable frame cadence than thread oversubscription.
            command.extend(
                (
                    "-threads",
                    str(self._thread_budget),
                    "-filter_threads",
                    str(self._thread_budget),
                )
            )
        if decode_backend != _SOFTWARE_DECODE_BACKEND:
            command.extend(("-hwaccel", decode_backend))
        command.extend(
            [
                "-rtsp_transport",
                "tcp",
                "-fflags",
                "nobuffer",
                "-flags",
                "low_delay",
            ]
        )
        if self._low_latency_start and not self._standard_start_fallback_attempted:
            command.extend(
                [
                    "-analyzeduration",
                    "0",
                    "-probesize",
                    "32",
                    "-max_delay",
                    "0",
                ]
            )
        command.extend(
            [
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
                self._pixel_format,
                "-f",
                "rawvideo",
                "-",
            ]
        )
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
        return process

    def _resolve_output_resolution(self) -> tuple[int, int]:
        """Limit processing size without ever upscaling a smaller RTSP stream."""
        if self._prefer_cached_resolution:
            cached = _cached_native_resolution(self._source)
            if cached is not None:
                LOGGER.debug(
                    "Using cached RTSP resolution %dx%d for low-latency open",
                    *cached,
                )
                return self._output_resolution(*cached)
        probe = shutil.which("ffprobe")
        if probe is None:
            return self._resolution_after_probe_failure("ffprobe is unavailable")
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
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return self._resolution_after_probe_failure("ffprobe failed", cause=exc)
        if source_width <= 0 or source_height <= 0:
            return self._resolution_after_probe_failure("ffprobe returned an invalid resolution")
        _remember_native_resolution(
            self._source,
            (source_width, source_height),
        )
        return self._output_resolution(source_width, source_height)

    def _output_resolution(self, source_width: int, source_height: int) -> tuple[int, int]:
        if self._maximum_width is not None and source_width > self._maximum_width:
            scaled_height = max(
                2,
                round(source_height * self._maximum_width / source_width / 2) * 2,
            )
            return self._maximum_width, scaled_height
        requested = self._requested_width, self._requested_height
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

    def _resolution_after_probe_failure(
        self,
        reason: str,
        *,
        cause: BaseException | None = None,
    ) -> tuple[int, int]:
        cached = _cached_native_resolution(self._source)
        if cached is not None:
            LOGGER.warning(
                "%s for %s; using cached native resolution %dx%d",
                reason,
                redact_camera_source(self._source),
                *cached,
            )
            return self._output_resolution(*cached)
        if not self._prefer_native_resolution:
            LOGGER.debug("%s; using manually requested resolution", reason)
            return self._requested_width, self._requested_height
        error = RuntimeError(
            "Could not determine native RTSP resolution; retrying without upscaling"
        )
        if cause is not None:
            raise error from cause
        raise error

    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        """Read one immutable raw frame, falling back to software if needed."""
        with self._lock:
            process = self._process
        if process is None or process.stdout is None:
            raise RuntimeError("Camera not opened — call open() first")
        raw_frame, timed_out = self._read_from_process(process)
        if timed_out:
            if (
                self._low_latency_start
                and self._frames_read == 0
                and not self._standard_start_fallback_attempted
            ):
                process = self._fallback_to_standard_start(process)
                if process is not None:
                    raw_frame, timed_out = self._read_from_process(process)
            if timed_out:
                LOGGER.warning(
                    "FFmpeg produced no complete frame for %.1f seconds from %s; reconnecting",
                    self._read_timeout_seconds,
                    redact_camera_source(self._source),
                )
                self._expire_process(process)
                return None, None
        if (
            len(raw_frame) != self._frame_size
            and self._frames_read == 0
            and self._low_latency_start
            and not self._standard_start_fallback_attempted
        ):
            process = self._fallback_to_standard_start(process)
            if process is None:
                return None, None
            raw_frame, timed_out = self._read_from_process(process)
            if timed_out:
                self._expire_process(process)
                return None, None
        if (
            len(raw_frame) != self._frame_size
            and self._frames_read == 0
            and self._decode_backend not in {None, _SOFTWARE_DECODE_BACKEND}
            and not self._software_fallback_attempted
        ):
            process = self._fallback_to_software(process)
            if process is None or process.stdout is None:
                return None, None
            raw_frame, timed_out = self._read_from_process(process)
            if timed_out:
                self._expire_process(process)
                return None, None
        if len(raw_frame) != self._frame_size:
            return None, None
        return self._frame_from_bytes(raw_frame)

    def _frame_from_bytes(self, raw_frame: bytes) -> tuple[np.ndarray, float] | tuple[None, None]:
        """Publish one validated raw frame after fast/decoder fallback handling."""
        if len(raw_frame) != self._frame_size:
            return None, None
        self._frames_read += 1
        # ``raw_frame`` is immutable bytes. NumPy keeps it alive as the
        # backing store, so this view is safe to return without duplicating
        # the full frame. GRAY8 avoids two thirds of the raw pipe traffic.
        shape = (
            (self._height, self._width, 3)
            if self._pixel_format == "bgr24"
            else (self._height, self._width)
        )
        frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape(shape)
        return frame, time.monotonic()

    def _fallback_to_standard_start(
        self,
        failed_process: subprocess.Popen[bytes],
    ) -> subprocess.Popen[bytes] | None:
        """Retry unusual RTSP sources without aggressive probe options."""
        with self._lock:
            if self._closed or self._process is not failed_process:
                return None
            self._process = None
            self._standard_start_fallback_attempted = True
            backend = self._decode_backend or _SOFTWARE_DECODE_BACKEND
        reader = self._detach_process_reader(failed_process)
        self._stop_process(failed_process)
        self._join_reader(reader)
        LOGGER.info(
            "Fast RTSP start is unsupported by %s; retrying standard startup",
            redact_camera_source(self._source),
        )
        try:
            process = self._spawn_process(shutil.which("ffmpeg") or "ffmpeg", backend)
        except RuntimeError:
            LOGGER.exception("Failed to retry standard RTSP startup")
            return None
        with self._lock:
            if self._closed:
                self._stop_process(process)
                return None
            self._process = process
        self._ensure_reader(process)
        return process

    @property
    def _read_timeout_seconds(self) -> float:
        """Return a finite watchdog duration even for a zero FFmpeg timeout."""
        return max(0.1, self._read_timeout_us / 1_000_000)

    def _ensure_reader(self, process: subprocess.Popen[bytes]) -> queue.Queue[bytes]:
        """Start one blocking pipe reader isolated from the camera worker."""
        with self._lock:
            if self._process is not process:
                raise RuntimeError("FFmpeg process is no longer current")
            if self._reader_process is process and self._reader_queue is not None:
                return self._reader_queue
            output_queue: queue.Queue[bytes] = queue.Queue(maxsize=2)
            reader = threading.Thread(
                target=self._read_pipe,
                args=(process, output_queue),
                name="ffmpeg-frame-reader",
                daemon=True,
            )
            self._reader_process = process
            self._reader_queue = output_queue
            self._reader_thread = reader
        reader.start()
        return output_queue

    def _read_pipe(
        self,
        process: subprocess.Popen[bytes],
        output_queue: queue.Queue[bytes],
    ) -> None:
        """Drain complete raw frames and never block FFmpeg on a stale consumer."""
        output = process.stdout
        if output is None:
            self._offer_frame(output_queue, b"")
            return
        try:
            while True:
                with self._lock:
                    if self._reader_process is not process:
                        return
                raw_frame = output.read(self._frame_size)
                self._offer_frame(output_queue, raw_frame)
                if len(raw_frame) != self._frame_size:
                    return
        except (AttributeError, OSError, ValueError):
            self._offer_frame(output_queue, b"")

    @staticmethod
    def _offer_frame(output_queue: queue.Queue[bytes], raw_frame: bytes) -> None:
        """Keep newest frames so the pipe reader cannot build an old backlog."""
        try:
            output_queue.put_nowait(raw_frame)
            return
        except queue.Full:
            pass
        try:
            output_queue.get_nowait()
        except queue.Empty:
            pass
        try:
            output_queue.put_nowait(raw_frame)
        except queue.Full:
            pass

    def _read_from_process(
        self,
        process: subprocess.Popen[bytes],
    ) -> tuple[bytes, bool]:
        """Wait for the reader with a watchdog instead of blocking forever."""
        try:
            output_queue = self._ensure_reader(process)
        except RuntimeError:
            return b"", False
        try:
            return output_queue.get(timeout=self._read_timeout_seconds), False
        except queue.Empty:
            return b"", True

    def _detach_process_reader(
        self,
        process: subprocess.Popen[bytes],
    ) -> threading.Thread | None:
        """Detach reader state only when it still belongs to this process."""
        with self._lock:
            if self._reader_process is not process:
                return None
            reader = self._reader_thread
            self._reader_process = None
            self._reader_queue = None
            self._reader_thread = None
            return reader

    @staticmethod
    def _join_reader(reader: threading.Thread | None) -> None:
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.0)

    def _expire_process(self, process: subprocess.Popen[bytes]) -> None:
        """Terminate exactly the stalled process so the worker reconnects."""
        with self._lock:
            if self._process is not process:
                return
            self._process = None
        reader = self._detach_process_reader(process)
        self._stop_process(process)
        self._join_reader(reader)

    def _fallback_to_software(
        self,
        failed_process: subprocess.Popen[bytes],
    ) -> subprocess.Popen[bytes] | None:
        with self._lock:
            if self._closed or self._process is not failed_process:
                return None
            self._process = None
            self._software_fallback_attempted = True
            failed_backend = self._decode_backend
            self._decode_backend = _SOFTWARE_DECODE_BACKEND
            self._decode_fallback_reason = "hardware_decode_failed"
        reader = self._detach_process_reader(failed_process)
        self._stop_process(failed_process)
        self._join_reader(reader)
        LOGGER.warning(
            "FFmpeg %s decoding produced no frame for %s; falling back to software",
            failed_backend,
            redact_camera_source(self._source),
        )
        ffmpeg_path = shutil.which("ffmpeg") or "ffmpeg"
        try:
            process = self._spawn_process(ffmpeg_path, _SOFTWARE_DECODE_BACKEND)
        except RuntimeError:
            LOGGER.exception("Failed to restart FFmpeg with software decoding")
            return None
        with self._lock:
            if self._closed:
                self._stop_process(process)
                return None
            self._process = process
        self._ensure_reader(process)
        return process

    def release(self) -> None:
        """Detach and terminate the current FFmpeg process idempotently."""
        with self._lock:
            self._closed = True
            process, self._process = self._process, None
        if process is None:
            return
        reader = self._detach_process_reader(process)
        self._stop_process(process)
        self._join_reader(reader)
        LOGGER.debug("FFmpeg RTSP source released")

    @staticmethod
    def _stop_process(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                LOGGER.warning("FFmpeg process did not exit after forced termination")
        # Close only after the process exits. BufferedReader.close() can wait
        # on a concurrent read lock forever while a live-but-silent FFmpeg is
        # still holding the pipe open.
        if process.stdout is not None:
            process.stdout.close()

    @property
    def actual_resolution(self) -> tuple[int, int]:
        """Return the final output dimensions used by FFmpeg."""
        return self._width, self._height

    @property
    def actual_fps(self) -> None:
        """Return ``None`` because RTSP input timing is not measured here."""
        return None

    @property
    def decode_backend(self) -> str | None:
        """Return the active FFmpeg hardware backend, or ``software``."""
        return self._decode_backend

    @property
    def decode_fallback_reason(self) -> str | None:
        """Return why software decoding was selected, when applicable."""
        return self._decode_fallback_reason

    @property
    def output_pixel_format(self) -> str:
        """Return the raw FFmpeg pipe format used by recognition."""
        return self._pixel_format

    @property
    def output_fps_capped(self) -> bool:
        """Report that FFmpeg's fps filter enforces the configured maximum."""
        # The select filter in open() drops frames above the configured rate.
        return True

