"""Tests for Phase 1 — 2D AprilTag Detection.

Uses synthetic or fixture images; does NOT require a real camera.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time

import numpy as np
import pytest

from tunglam_apriltag.camera import ffmpeg_rtsp as ffmpeg_module
from tunglam_apriltag.camera import source
from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.ffmpeg_rtsp import FfmpegRtspSource
from tunglam_apriltag.camera.health import FrameHealth
from tunglam_apriltag.camera.redaction import redact_camera_source
from tunglam_apriltag.camera.source import OpenCvCameraSource
from tunglam_apriltag.detection import apriltag_detector as detector_module
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.models import FramePacket

# ---------------------------------------------------------------------------
# Detector — synthetic frame (no tag present)
# ---------------------------------------------------------------------------


class TestDetectorNoTag:
    """Detector must handle frames with no tags gracefully."""

    def test_no_tag_returns_empty_list(self) -> None:
        detector = AprilTagDetector()
        frame = _blank_frame()
        packet = FramePacket(
            frame_bgr=frame,
            captured_at_s=123.0,
            sequence=1,
        )
        results = detector.detect(packet)
        assert results == []

    def test_detect_does_not_raise(self) -> None:
        detector = AprilTagDetector()
        frame = _blank_frame()
        packet = FramePacket(frame_bgr=frame, captured_at_s=0.0, sequence=1)
        detector.detect(packet)  # must not raise


# ---------------------------------------------------------------------------
# Detector — configuration
# ---------------------------------------------------------------------------


class TestDetectorConfig:
    def test_custom_family(self) -> None:
        detector = AprilTagDetector(family="tag36h11")
        assert detector.family == "tag36h11"

    def test_minimum_decision_margin_filters(self) -> None:
        """Very high threshold should still work — no crash on empty output."""
        detector = AprilTagDetector(minimum_decision_margin=999.0)
        packet = FramePacket(
            frame_bgr=_blank_frame(),
            captured_at_s=0.0,
            sequence=1,
        )
        results = detector.detect(packet)
        assert results == []

    def test_native_close_is_explicit_and_idempotent(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        closed: list[object] = []

        class FakeNativeBridge:
            @staticmethod
            def create_detector(*_args: object, **_kwargs: object) -> object:
                return object()

            @staticmethod
            def detect(_detector: object, _image: np.ndarray) -> list[tuple[float, ...]]:
                return []

            @staticmethod
            def close_detector(detector: object) -> None:
                closed.append(detector)

        monkeypatch.setattr(detector_module, "_native_detector", FakeNativeBridge())
        monkeypatch.setattr(
            detector_module.ctypes,
            "WinDLL",
            lambda *_args, **_kwargs: object(),
            raising=False,
        )
        detector = AprilTagDetector(family="tag36h11")
        native_handle = detector._native  # noqa: SLF001 - lifecycle contract under test

        detector.close()
        detector.close()

        assert closed == [native_handle]
        assert detector.backend == "cpp"
        with pytest.raises(RuntimeError, match="closed"):
            detector.detect(FramePacket(_blank_frame(), 0.0, 1))

    def test_linux_native_runtime_uses_bundled_shared_library(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        package_dir = tmp_path / "pupil_apriltags"
        library_path = package_dir / "lib64" / "libapriltag.so"
        library_path.parent.mkdir(parents=True)
        library_path.touch()
        package_file = package_dir / "__init__.py"
        package_file.touch()
        monkeypatch.setattr(detector_module.pupil_apriltags, "__file__", str(package_file))
        monkeypatch.setattr(sys, "platform", "linux")

        resolved, dependencies = detector_module._native_apriltag_runtime()

        assert resolved == library_path
        assert dependencies == ()

    def test_fallback_close_destroys_detector_before_family(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[str] = []
        created: list[object] = []

        class FakeFunction:
            restype = object()

            def __init__(self, name: str) -> None:
                self.name = name

            def __call__(self, _pointer: object) -> None:
                calls.append(self.name)

        class FakeLibrary:
            apriltag_detector_destroy = FakeFunction("detector")
            tag36h11_destroy = FakeFunction("family")

        class FakePupilDetector:
            def __init__(self, **_kwargs: object) -> None:
                self.libc = FakeLibrary()
                self.tag_detector_ptr = object()
                self.tag_families = {"tag36h11": object()}
                created.append(self)

            def detect(self, _image: np.ndarray) -> list[object]:
                return []

        monkeypatch.setattr(detector_module, "_native_detector", None)
        monkeypatch.setattr(detector_module, "Detector", FakePupilDetector)
        detector = AprilTagDetector(family="tag36h11")

        detector.close()
        detector.close()

        assert calls == ["detector", "family"]
        assert created[0].tag_detector_ptr is None
        assert created[0].tag_families == {}
        assert detector.backend == "python-ctypes"

# ---------------------------------------------------------------------------
# FPS counter (from app)
# ---------------------------------------------------------------------------


class TestFpsCounter:
    def test_frame_count_increments(self) -> None:
        from tunglam_apriltag.app import _FpsCounter

        counter = _FpsCounter()
        assert counter.frame_count == 0
        counter.tick(1.0)
        assert counter.frame_count == 1
        counter.tick(2.0)
        assert counter.frame_count == 2

    def test_fps_after_multiple_ticks(self) -> None:
        from tunglam_apriltag.app import _FpsCounter

        counter = _FpsCounter()
        now = 0.0
        for _ in range(60):
            now += 1.0 / 30.0  # 30 FPS
            counter.tick(now)
        assert counter.frame_count == 60


# ---------------------------------------------------------------------------
# Camera — simulated frames
# ---------------------------------------------------------------------------


class TestCameraSimulated:
    """Camera adapter tests without real hardware."""

    def test_camera_source_defaults_to_uncapped_output_for_compatibility(self) -> None:
        class FakeCameraSource(CameraSource):
            def open(self) -> None:
                pass

            def read(self) -> tuple[None, None]:
                return None, None

            def release(self) -> None:
                pass

        assert FakeCameraSource().output_fps_capped is False

    def test_camera_sources_report_output_fps_capability(self) -> None:
        opencv = OpenCvCameraSource(fps=5)
        ffmpeg = FfmpegRtspSource(
            "rtsp://example.invalid/stream", width=64, height=48, fps=5
        )

        assert opencv.output_fps_capped is False
        assert ffmpeg.output_fps_capped is True

    def test_frame_health_accepts_gray8_transport(self) -> None:
        health = FrameHealth(1.0, frozen_detection_enabled=True)
        frame = np.full((48, 64), 120, dtype=np.uint8)

        health.observe(frame, 1, 10.0)

        assert health.last_frame_at == 10.0
        assert health.last_content_change_at == 10.0

    def test_opencv_source_rejects_unopened_read(self) -> None:
        cam = OpenCvCameraSource()
        assert cam.actual_resolution is None
        with pytest.raises(RuntimeError, match="Camera not opened"):
            cam.read()

    def test_opencv_source_rejects_unavailable_camera(self) -> None:
        """Opening a non-existent camera should raise, not hang."""
        cam = OpenCvCameraSource(9999)
        with pytest.raises(RuntimeError):
            cam.open()

    def test_failed_camera_open_releases_capture(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed initial connection must not leak the native capture handle."""

        class ClosedCapture:
            def __init__(self) -> None:
                self.released = False

            def set(self, *_: object) -> bool:
                return False

            def isOpened(self) -> bool:  # noqa: N802 - mirrors OpenCV API
                return False

            def release(self) -> None:
                self.released = True

        capture = ClosedCapture()
        monkeypatch.setattr(source.cv2, "VideoCapture", lambda *_: capture)
        camera = OpenCvCameraSource(9999)

        with pytest.raises(RuntimeError, match="Failed to open"):
            camera.open()

        assert capture.released

    def test_opencv_source_leaves_retry_to_camera_worker(self) -> None:
        """A source reports a failed read; the worker owns reconnect policy."""

        class FakeCapture:
            def __init__(self) -> None:
                self._reads = [
                    (False, None),
                    (True, _blank_frame()),
                    (False, None),
                    (False, None),
                ]

            def read(self):
                return self._reads.pop(0)

        cam = OpenCvCameraSource()
        cam._cap = FakeCapture()  # noqa: SLF101

        frame, ts = cam.read()

        assert frame is None
        assert ts is None

    def test_redacts_rtsp_credentials(self) -> None:
        assert redact_camera_source("rtsp://user:secret@example.com:554/stream") == (
            "rtsp://example.com:554/stream"
        )

    def test_ffmpeg_release_is_idempotent_and_closes_output_pipe(self) -> None:
        class FakeOutput:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        class FakeProcess:
            def __init__(self) -> None:
                self.stdout = FakeOutput()
                self.terminated = 0
                self.waited = 0
                self.finished = False

            def poll(self):
                return 0 if self.finished else None

            def terminate(self) -> None:
                self.terminated += 1
                self.finished = True

            def wait(self, timeout: float) -> None:
                self.waited += 1

        process = FakeProcess()
        camera = FfmpegRtspSource("rtsp://example.invalid/stream", width=64, height=48, fps=5)
        camera._process = process  # noqa: SLF101 - controlled process lifecycle test

        camera.release()
        camera.release()

        assert process.terminated == 1
        assert process.waited == 1
        assert process.stdout.closed

    def test_ffmpeg_rtsp_command_uses_supported_input_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        command: list[str] = []

        class FakeProcess:
            stdout = object()

        def fake_popen(args: list[str], **_kwargs: object) -> FakeProcess:
            command.extend(args)
            return FakeProcess()

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which", lambda _name: None
        )
        camera = FfmpegRtspSource("rtsp://example.invalid/stream", width=64, height=48, fps=5)

        camera.open()

        assert "-timeout" in command
        assert "-rw_timeout" not in command
        assert "-hwaccel" not in command
        assert camera.decode_backend == "software"
        assert camera.decode_fallback_reason == "no_supported_hardware_backend"

    def test_ffmpeg_rtsp_selects_a_supported_platform_hardware_backend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        command: list[str] = []

        class Result:
            stdout = "Hardware acceleration methods:\nd3d11va\ncuda\n"
            stderr = ""

        class FakeProcess:
            stdout = object()

        def fake_which(name: str) -> str | None:
            if name == "ffmpeg":
                return "C:/tools/hardware-ffmpeg.exe"
            return None

        def fake_popen(args: list[str], **_kwargs: object) -> FakeProcess:
            command.extend(args)
            return FakeProcess()

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: Result())
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which", fake_which
        )
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp._hardware_backend_candidates",
            lambda: ("d3d11va", "cuda"),
        )
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream", width=64, height=48, fps=5
        )

        camera.open()

        assert command[command.index("-hwaccel") + 1] == "d3d11va"
        assert command.index("-hwaccel") < command.index("-i")
        assert camera.decode_backend == "d3d11va"
        assert camera.decode_fallback_reason is None

    def test_ffmpeg_rtsp_falls_back_to_software_before_the_first_frame(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commands: list[list[str]] = []
        payload = bytes(range(12))

        class Result:
            stdout = "Hardware acceleration methods:\nd3d11va\n"
            stderr = ""

        class FakeOutput:
            def __init__(self, content: bytes) -> None:
                self._content = content
                self.closed = False

            def read(self, size: int) -> bytes:
                assert size == 12
                return self._content

            def close(self) -> None:
                self.closed = True

        class FakeProcess:
            def __init__(self, content: bytes) -> None:
                self.stdout = FakeOutput(content)
                self.finished = False

            def poll(self) -> int | None:
                return 0 if self.finished else None

            def terminate(self) -> None:
                self.finished = True

            def wait(self, timeout: float) -> None:
                self.finished = True

            def kill(self) -> None:
                self.finished = True

        processes = [FakeProcess(b""), FakeProcess(payload)]

        def fake_which(name: str) -> str | None:
            if name == "ffmpeg":
                return "C:/tools/fallback-ffmpeg.exe"
            return None

        def fake_popen(args: list[str], **_kwargs: object) -> FakeProcess:
            commands.append(args)
            return processes[len(commands) - 1]

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: Result())
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which", fake_which
        )
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp._hardware_backend_candidates",
            lambda: ("d3d11va",),
        )
        camera = FfmpegRtspSource(
            "rtsp://fallback.example.invalid/stream", width=2, height=2, fps=5
        )

        camera.open()
        frame, captured_at_s = camera.read()

        assert frame is not None
        assert frame.shape == (2, 2, 3)
        assert frame.tobytes() == payload
        assert captured_at_s is not None
        assert camera.decode_backend == "software"
        assert camera.decode_fallback_reason == "hardware_decode_failed"
        assert len(commands) == 2
        assert commands[0][commands[0].index("-hwaccel") + 1] == "d3d11va"
        assert "-hwaccel" not in commands[1]
        assert processes[0].stdout.closed
        camera.release()

    def test_ffmpeg_rtsp_caps_configured_fps_before_scaling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        command: list[str] = []

        class FakeProcess:
            stdout = object()

        def fake_popen(args: list[str], **_kwargs: object) -> FakeProcess:
            command.extend(args)
            return FakeProcess()

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which", lambda _name: None
        )
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream", width=1280, height=720, fps=15
        )

        camera.open()

        video_filter = command[command.index("-vf") + 1]
        assert video_filter == (
            "select=isnan(prev_selected_t)+"
            "gt(floor(t*15+0.000001)\\,"
            "floor(prev_selected_t*15+0.000001)),scale=1280:720"
        )
        assert not video_filter.startswith("fps=")

    def test_ffmpeg_preview_width_preserves_source_aspect_ratio(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which",
            lambda _name: None,
        )
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream",
            width=3840,
            height=2160,
            fps=20,
            prefer_native_resolution=True,
            maximum_width=1920,
        )

        assert camera._output_resolution(2560, 1440) == (1920, 1080)
        assert camera._output_resolution(1280, 720) == (1280, 720)

    def test_low_latency_preview_reuses_cached_resolution_without_probe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = "rtsp://cached-preview.example.invalid/stream"
        ffmpeg_module._remember_native_resolution(source, (2304, 1296))
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which",
            lambda _name: pytest.fail("cached preview must not launch ffprobe"),
        )
        camera = FfmpegRtspSource(
            source,
            width=3840,
            height=2160,
            fps=20,
            prefer_native_resolution=True,
            maximum_width=1920,
            prefer_cached_resolution=True,
        )

        assert camera._resolve_output_resolution() == (1920, 1080)

    def test_low_latency_preview_uses_aggressive_rtsp_probe_options(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        command: list[str] = []

        class FakeProcess:
            stdout = object()

        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.subprocess.Popen",
            lambda args, **_kwargs: (command.extend(args) or FakeProcess()),
        )
        camera = FfmpegRtspSource(
            "rtsp://fast-preview.example.invalid/stream",
            width=1920,
            height=1080,
            fps=20,
            low_latency_start=True,
        )

        camera._spawn_process("ffmpeg", "software")

        assert command[command.index("-analyzeduration") + 1] == "0"
        assert command[command.index("-probesize") + 1] == "32"
        assert command[command.index("-max_delay") + 1] == "0"

    def test_ffmpeg_live_thread_budget_bounds_decoder_and_filter_threads(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        command: list[str] = []

        class FakeProcess:
            stdout = object()

        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.subprocess.Popen",
            lambda args, **_kwargs: (command.extend(args) or FakeProcess()),
        )
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream",
            width=1280,
            height=720,
            fps=15,
            thread_budget=2,
        )
        camera._spawn_process("ffmpeg", "software")
        assert command[command.index("-threads") + 1] == "2"
        assert command[command.index("-filter_threads") + 1] == "2"


    def test_ffmpeg_read_returns_immutable_bytes_backed_frame_without_copy(self) -> None:
        class FakeOutput:
            def __init__(self, payload: bytes) -> None:
                self._payload = payload
                self._read = False

            def read(self, size: int) -> bytes:
                assert size == len(self._payload)
                if self._read:
                    return b""
                self._read = True
                return self._payload

        class FakeProcess:
            def __init__(self, payload: bytes) -> None:
                self.stdout = FakeOutput(payload)

        payload = bytes(range(18))
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream", width=3, height=2, fps=15
        )
        camera._process = FakeProcess(payload)  # noqa: SLF001 - controlled pipe test

        frame, captured_at_s = camera.read()

        assert frame is not None
        assert frame.shape == (2, 3, 3)
        assert frame.tobytes() == payload
        assert not frame.flags.owndata
        assert not frame.flags.writeable
        assert captured_at_s is not None

    def test_ffmpeg_gray8_reduces_pipe_frame_and_returns_two_dimensions(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        command: list[str] = []
        payload = bytes(range(6))

        class CommandProcess:
            stdout = object()

        def fake_popen(args: list[str], **_kwargs: object) -> CommandProcess:
            command.extend(args)
            return CommandProcess()

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which", lambda _name: None
        )
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream",
            width=3,
            height=2,
            fps=15,
            pixel_format="gray8",
        )

        camera._spawn_process("ffmpeg", "software")  # noqa: SLF001

        class ReadOutput:
            def __init__(self) -> None:
                self._read = False

            def read(self, size: int) -> bytes:
                assert size == len(payload)
                if self._read:
                    return b""
                self._read = True
                return payload

        class ReadProcess:
            def __init__(self) -> None:
                self.stdout = ReadOutput()

        camera._process = ReadProcess()  # noqa: SLF001
        frame, captured_at_s = camera.read()

        assert command[command.index("-pix_fmt") + 1] == "gray8"
        assert frame is not None
        assert frame.shape == (2, 3)
        assert frame.tobytes() == payload
        assert frame.nbytes == 6
        assert not frame.flags.owndata
        assert not frame.flags.writeable
        assert captured_at_s is not None
        assert camera.output_pixel_format == "gray8"

    def test_ffmpeg_rejects_unknown_raw_pixel_format(self) -> None:
        with pytest.raises(ValueError, match="pixel_format"):
            FfmpegRtspSource(
                "rtsp://example.invalid/stream",
                width=3,
                height=2,
                fps=15,
                pixel_format="nv12",
            )

    def test_ffmpeg_read_watchdog_terminates_a_stalled_pipe(self) -> None:
        """A live FFmpeg process with no bytes must return control for reconnect."""
        released = threading.Event()

        class BlockingOutput:
            closed = False

            def read(self, _size: int) -> bytes:
                released.wait(timeout=2.0)
                return b""

            def close(self) -> None:
                self.closed = True
                released.set()

        class StalledProcess:
            def __init__(self) -> None:
                self.stdout = BlockingOutput()
                self.finished = False
                self.terminated = 0
                self.killed = 0

            def poll(self) -> int | None:
                return 0 if self.finished else None

            def terminate(self) -> None:
                self.terminated += 1

            def wait(self, timeout: float) -> None:
                if not self.finished:
                    raise subprocess.TimeoutExpired("ffmpeg", timeout)

            def kill(self) -> None:
                self.killed += 1
                self.finished = True
                released.set()

        process = StalledProcess()
        camera = FfmpegRtspSource(
            "rtsp://stalled.example.invalid/stream",
            width=2,
            height=2,
            fps=5,
            read_timeout_s=0.05,
        )
        camera._closed = False  # noqa: SLF001 - controlled lifecycle test
        camera._process = process  # noqa: SLF001 - controlled process lifecycle test

        started = time.monotonic()
        frame, captured_at_s = camera.read()

        assert frame is None
        assert captured_at_s is None
        assert time.monotonic() - started < 0.5
        assert process.terminated == 1
        assert process.killed == 1
        assert process.stdout.closed
        assert camera._process is None  # noqa: SLF001

    def test_ffmpeg_rtsp_uses_stream_resolution_when_requested_size_is_higher(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Result:
            stdout = "1920x1080\n"

        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which",
            lambda name: "C:/tools/ffprobe.exe" if name == "ffprobe" else None,
        )
        monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: Result())
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream",
            width=3840,
            height=2160,
            fps=5,
        )

        assert camera._resolve_output_resolution() == (1920, 1080)  # noqa: SLF001

    def test_ffmpeg_rtsp_auto_mode_uses_native_stream_resolution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Result:
            stdout = "4096x2160\n"

        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which",
            lambda name: "C:/tools/ffprobe.exe" if name == "ffprobe" else None,
        )
        monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: Result())
        camera = FfmpegRtspSource(
            "rtsp://example.invalid/stream",
            width=3840,
            height=2160,
            fps=5,
            prefer_native_resolution=True,
        )

        assert camera._resolve_output_resolution() == (4096, 2160)  # noqa: SLF001

    def test_ffmpeg_rtsp_auto_mode_uses_cached_native_resolution_after_probe_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Result:
            stdout = "2304x1296\n"

        source_url = "rtsp://cached-resolution.example.invalid/stream"
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which",
            lambda name: "C:/tools/ffprobe.exe" if name == "ffprobe" else None,
        )
        monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: Result())
        first = FfmpegRtspSource(
            source_url,
            width=3840,
            height=2160,
            fps=5,
            prefer_native_resolution=True,
        )
        assert first._resolve_output_resolution() == (2304, 1296)  # noqa: SLF001

        def fail_probe(*_args: object, **_kwargs: object) -> None:
            raise subprocess.TimeoutExpired("ffprobe", timeout=5.0)

        monkeypatch.setattr("subprocess.run", fail_probe)
        reconnect = FfmpegRtspSource(
            source_url,
            width=3840,
            height=2160,
            fps=5,
            prefer_native_resolution=True,
        )

        assert reconnect._resolve_output_resolution() == (2304, 1296)  # noqa: SLF001

    def test_ffmpeg_rtsp_auto_mode_retries_when_probe_fails_without_cache(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "tunglam_apriltag.camera.ffmpeg_rtsp.shutil.which",
            lambda name: "C:/tools/ffprobe.exe" if name == "ffprobe" else None,
        )

        def fail_probe(*_args: object, **_kwargs: object) -> None:
            raise subprocess.TimeoutExpired("ffprobe", timeout=5.0)

        monkeypatch.setattr("subprocess.run", fail_probe)
        camera = FfmpegRtspSource(
            "rtsp://uncached-resolution.example.invalid/stream",
            width=3840,
            height=2160,
            fps=5,
            prefer_native_resolution=True,
        )

        with pytest.raises(RuntimeError, match="without upscaling"):
            camera._resolve_output_resolution()  # noqa: SLF001


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _blank_frame(height: int = 480, width: int = 640) -> np.ndarray:
    """Create a solid grey BGR frame (no tags)."""
    return np.full((height, width, 3), 128, dtype=np.uint8)
