"""Camera configuration, capture workers and multi-camera lifecycle management."""

from __future__ import annotations

import dataclasses
import logging
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable

import cv2  # noqa: F401  # Backward-compatible module export used by integrations/tests.
import numpy as np

from tunglam_apriltag.camera.adaptive_performance import (
    SUPPORTED_QUAD_DECIMATES,
    AdaptivePerformanceController,
    CameraPerformanceDecision,
    CameraPerformanceProfile,
    PerformancePlan,
)
from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.config_persistence import (
    AUTOMATIC_RESOLUTION,
    CAMERA_DETECTOR_MODES,
    CAMERA_FPS_PRESETS,
    CAMERA_PERFORMANCE_MODES,
    CAMERA_RESOLUTION_PRESETS,
    DEFAULT_DETECTOR_INITIAL_WIDTH,
    DEFAULT_MINIMUM_WORKING_TAG_EDGE_PX,
    DEFAULT_REFERENCE_RESCAN_CONFIRMATION_SAMPLES,
    DEFAULT_REFERENCE_RESCAN_INTERVAL_S,
    ConfigLoadResult,
    ConfigurationRecoveryError,
    MonitoringConfig,
    load_monitoring_config,
    load_monitoring_config_resilient,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    bit_match_debug_summary as _bit_match_debug_summary,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    bit_match_summary as _bit_match_summary,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    camera_geometry_status as _camera_geometry_status,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    debug_detection_summary as _debug_detection_summary,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    detection_summary as _detection_summary,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    minimum_tag_edge_px as _minimum_tag_edge_px,
)
from tunglam_apriltag.camera.detection_diagnostics import (
    translate_detection as _translate_detection,
)
from tunglam_apriltag.camera.factory import make_camera_source
from tunglam_apriltag.camera.health import FrameHealth, runtime_state
from tunglam_apriltag.camera.models import (
    FULL_FRAME_ROI,
    CameraConfig,
    CameraSnapshot,
    CameraWorkerHealth,
    ROIRegion,
)
from tunglam_apriltag.camera.preview import (
    LEGACY_PREVIEW_PROFILE,
    PREVIEW_PROFILES,
    CameraPreviewMixin,
    normalize_preview_profile,
)
from tunglam_apriltag.camera.preview_capture import DemandColorPreviewCapture
from tunglam_apriltag.camera.reference_relocation import (
    ReferenceRelocation,
    scan_reference_relocations,
)
from tunglam_apriltag.camera.transport import (
    capture_fps_limit,
    recognition_transport_policy,
)
from tunglam_apriltag.compat.fast_jpeg import encode_jpeg
from tunglam_apriltag.detection.adaptive_reference_store import (
    AdaptiveReferenceKey,
    AdaptiveReferenceStore,
)
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.detection.geometry_guard import GeometryAssessment, GeometryGuard
from tunglam_apriltag.detection.partial_tag_matcher import (
    PartialTagMatcher,
    SlotVisibilityEvidence,
)
from tunglam_apriltag.detection.tag_reference import get_expected_pattern
from tunglam_apriltag.models import FramePacket, TagDetection
from tunglam_apriltag.output import OutputIntegrationConfig
from tunglam_apriltag.warehouse.models import WarehouseCell, WarehouseConfig
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry

__all__ = [
    "AUTOMATIC_RESOLUTION",
    "CAMERA_DETECTOR_MODES",
    "CAMERA_FPS_PRESETS",
    "CAMERA_PERFORMANCE_MODES",
    "CAMERA_RESOLUTION_PRESETS",
    "DEFAULT_DETECTOR_INITIAL_WIDTH",
    "DEFAULT_MINIMUM_WORKING_TAG_EDGE_PX",
    "DEFAULT_REFERENCE_RESCAN_CONFIRMATION_SAMPLES",
    "DEFAULT_REFERENCE_RESCAN_INTERVAL_S",
    "CameraConfig",
    "CameraMonitorManager",
    "CameraSnapshot",
    "CameraWorker",
    "CameraWorkerHealth",
    "MonitoringConfig",
    "PREVIEW_PROFILES",
    "ConfigLoadResult",
    "ConfigurationRecoveryError",
    "OutputIntegrationConfig",
    "ROIRegion",
    "ReferenceRelocation",
    "SlotCameraView",
    "SlotConfig",
    "SlotRegistry",
    "WarehouseCell",
    "WarehouseConfig",
    "load_monitoring_config",
    "load_monitoring_config_resilient",
    "monitoring_config_from_mapping",
    "monitoring_config_to_mapping",
    "save_monitoring_config",
]

LOGGER = logging.getLogger(__name__)
_PERFORMANCE_EWMA_ALPHA = 0.2
_PERFORMANCE_STALE_AFTER_S = 2.0
@dataclasses.dataclass
class _BitMatchTarget:
    """One cached matcher bound to a camera's configured slot view."""

    slot_id: str
    tag_id: int
    matcher: PartialTagMatcher
    geometry_guard: GeometryGuard | None = None
    reference_source: str = "scan"
    reference_status: str = "ACTIVE"

    @property
    def occupancy_eligible(self) -> bool:
        """Return whether this view has passed commissioning verification."""
        return self.reference_status in {"ACTIVE", "RUNTIME_VERIFIED"}

    def accept_runtime_verification(self, assessment: GeometryAssessment) -> None:
        """Activate a pending manual reference only after stable clean geometry."""
        if self.reference_status == "PENDING_VERIFICATION" and assessment.status == "OK":
            self.reference_status = "RUNTIME_VERIFIED"


class CameraWorker(CameraPreviewMixin):
    """Read and process one camera independently, always preferring the newest frame."""

    def __init__(
        self,
        config: CameraConfig,
        presence_callback: Callable[[CameraConfig, TagDetection], None] | None,
        cycle_callback: Callable[
            [CameraConfig, list[TagDetection], float, int, int, int, float], None
        ]
        | None = None,
        *,
        reconnect_delay_s: float = 2.0,
        processing_failure_limit: int = 3,
        processing_retry_delay_s: float = 0.05,
        frozen_difference_threshold: float = 2.0,
        frozen_detection_enabled: bool = True,
        read_timeout_s: float = 5.0,
        initial_reconnect_count: int = 0,
        effective_detector_threads: int | None = None,
        bit_match_targets: tuple[_BitMatchTarget, ...] = (),
        visibility_cycle_callback: (
            Callable[
                [CameraConfig, tuple[SlotVisibilityEvidence, ...], float, float, int], None
            ]
            | None
        ) = None,
    ) -> None:
        """Create the three-thread pipeline for one immutable camera config."""
        self.config = config
        self._presence_callback = presence_callback
        self._cycle_callback = cycle_callback
        self._visibility_cycle_callback = visibility_cycle_callback
        self._bit_match_targets = bit_match_targets
        # The configured detector mode is authoritative.  A bit-match camera
        # may legitimately have zero commissioned slot views while a warehouse
        # is being installed; silently switching it back to AprilTag makes the
        # runtime disagree with the operator's explicit selection.
        self._effective_detection_mode = (
            config.detector_mode if config.is_warehouse_vision else "live"
        )
        self._reconnect_delay_s = max(0.0, reconnect_delay_s)
        self._processing_failure_limit = max(1, processing_failure_limit)
        self._processing_retry_delay_s = max(0.0, processing_retry_delay_s)
        self._read_timeout_s = max(0.1, read_timeout_s)
        automatic_performance = (
            config.performance_mode == "auto" and self._effective_detection_mode == "apriltag"
        )
        initial_decimate = (
            _initial_auto_quad_decimate(config, config.width)
            if automatic_performance
            else (1.0 if self._effective_detection_mode == "bit_match" else config.quad_decimate)
        )
        initial_threads = max(
            1,
            (
                (1 if self._effective_detection_mode == "bit_match" else config.threads)
                if not automatic_performance or effective_detector_threads is None
                else effective_detector_threads
            ),
        )
        self._requested_detector_threads = initial_threads
        self._requested_quad_decimate = initial_decimate
        self._effective_detector_threads = initial_threads
        self._effective_quad_decimate = initial_decimate
        initial_roi_width = max(1, round(config.width * config.roi_width))
        initial_roi_height = max(1, round(config.height * config.roi_height))
        initial_detector_width = max(1, round(initial_roi_width / initial_decimate))
        initial_detector_height = max(1, round(initial_roi_height / initial_decimate))
        if self._effective_detection_mode == "bit_match":
            initial_detector_width = max(
                (
                    int(getattr(target.matcher, "canonical_size", 128))
                    for target in bit_match_targets
                ),
                default=128,
            )
            initial_detector_height = initial_detector_width
        self._detector_thread_budget: int | None = None
        self._derived_detector_thread_budget: int | None = None
        self._allocated_detector_threads: int | None = None
        self._tag_edge_guard_satisfied: bool | None = None
        self._minimum_work_tag_edge_px: float | None = None
        self._minimum_observed_tag_edge_px: float | None = None
        self._dimension_quad_decimate = initial_decimate
        self._consecutive_processing_failures = 0
        self._last_processing_error: str | None = None
        self._last_processed_frame_at: float | None = None
        self._started_at: float | None = None
        self._reconnect_count = max(0, initial_reconnect_count)
        self._restart_requested = threading.Event()
        self._frame_health = FrameHealth(
            frozen_difference_threshold,
            frozen_detection_enabled=frozen_detection_enabled,
        )
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._initialize_preview_state(config.camera_id, encode_jpeg)
        transport_policy = recognition_transport_policy(config)
        self._capture_fps_limit = capture_fps_limit(config)
        self._health_capture_fps_limit = 2 if config.is_live_monitor else self._capture_fps_limit
        self._recognition_pixel_format = transport_policy.pixel_format
        self._recognition_transport_reason = transport_policy.reason
        self._color_preview_capture: DemandColorPreviewCapture | None = None
        if config.is_live_monitor:
            self._use_external_color_preview()
            self._color_preview_capture = DemandColorPreviewCapture(
                config,
                self._stop_event,
                self._has_preview_clients,
                self._external_preview_capture_options,
                self._offer_external_color_frame,
                read_timeout_s=self._read_timeout_s,
                fps_limit=self._capture_fps_limit,
            )
        elif self._recognition_pixel_format == "gray8":
            self._use_external_color_preview()
            self._color_preview_capture = DemandColorPreviewCapture(
                config,
                self._stop_event,
                self._has_preview_clients,
                self._external_preview_capture_options,
                self._offer_external_color_frame,
                read_timeout_s=self._read_timeout_s,
                fps_limit=self._capture_fps_limit,
            )
        elif (
            isinstance(config.source, str)
            and config.source.lower().startswith("rtsp://")
        ):
            self._use_shared_capture_preview()
        self._performance_lock = threading.Lock()
        self._captured_frames = 0
        self._processed_frames = 0
        self._skipped_frames = 0
        self._frame_bytes = 0
        self._capture_window_started: float | None = None
        self._capture_window_intervals = 0
        self._capture_fps = 0.0
        self._capture_fps_sample = 0.0
        self._last_capture_tick: float | None = None
        self._processing_window_started: float | None = None
        self._processing_window_intervals = 0
        self._processing_fps = 0.0
        self._processing_fps_sample = 0.0
        self._last_processing_tick: float | None = None
        self._detector_latency_ms: float | None = None
        self._pipeline_latency_ms: float | None = None
        self._jpeg_latency_ms: float | None = None
        self._geometry_verifier_latency_ms: float | None = None
        self._grayscale_latency_ms: float | None = None
        self._bit_match_latency_ms: float | None = None
        self._alignment_search_latency_ms: float | None = None
        self._last_geometry_verification_at: float | None = None
        self._next_geometry_verification_at = 0.0
        self._decode_backend: str | None = None
        self._decode_fallback_reason: str | None = None
        self._detector_backend: str | None = None
        self._effective_detector_width = initial_detector_width
        self._effective_detector_height = initial_detector_height
        self._detector_scale = 1.0 / initial_decimate
        self._adaptive_state = (
            "bit_match"
            if self._effective_detection_mode == "bit_match"
            else "warming"
            if automatic_performance
            else "manual"
        )
        self._adaptive_reason = (
            "commissioned_reference"
            if self._effective_detection_mode == "bit_match"
            else "awaiting_manager_plan"
            if automatic_performance
            else "manual_override"
        )
        self._generation_lock = threading.RLock()
        self._frame_ready = threading.Condition()
        self._connection_generation = 0
        self._camera: CameraSource | None = None
        self._latest_frame: tuple[np.ndarray, float, int, int] | None = None
        self._capture_finished = False
        self._capture_thread = threading.Thread(
            target=self._capture_frames,
            name=f"apriltag-capture-{config.camera_id}",
        )
        self._process_thread = threading.Thread(
            target=self._process_frames,
            name=f"apriltag-process-{config.camera_id}",
        )
        self._snapshot = CameraSnapshot(None, (), None, 0.0, "starting", None)

    def start(self) -> None:
        """Start preview, capture and processing exactly once."""
        self._started_at = time.monotonic()
        self._preview_thread.start()
        if self._color_preview_capture is not None:
            self._color_preview_capture.start()
        self._capture_thread.start()
        self._process_thread.start()

    def stop(self) -> None:
        """Request bounded shutdown and unblock camera/preview waits."""
        self._stop_event.set()
        if self._color_preview_capture is not None:
            self._color_preview_capture.stop()
        self._invalidate_connection()
        with self._preview_ready:
            self._pending_preview = None
            self._preview_epoch += 1
            self._preview_ready.notify_all()
        camera = self._camera
        if camera is not None:
            camera.release()

    def join(self, timeout: float = 2.0) -> None:
        """Wait for all owned threads within one shared deadline."""
        deadline = time.monotonic() + timeout
        for thread in (self._preview_thread, self._capture_thread, self._process_thread):
            if thread.ident is not None:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if self._color_preview_capture is not None:
            self._color_preview_capture.join(max(0.0, deadline - time.monotonic()))

    def _preview_clients_changed(self, active: bool) -> None:
        """Start or stop the independent color stream without touching recognition."""
        if self._color_preview_capture is not None:
            self._color_preview_capture.clients_changed(active)

    def health(self) -> CameraWorkerHealth:
        """Return lifecycle evidence without exposing worker thread objects."""
        return CameraWorkerHealth(
            capture_thread_alive=self._capture_thread.is_alive(),
            processing_thread_alive=self._process_thread.is_alive(),
            restart_requested=self._restart_requested.is_set(),
            reconnect_count=self._reconnect_count,
            last_processing_error=self._last_processing_error,
            started_at=self._started_at,
        )

    def source_frame(
        self,
        *,
        after_sequence: int | None = None,
        timeout_s: float = 1.0,
    ) -> tuple[np.ndarray, float, int] | None:
        """Copy one fresh full-source frame for infrequent calibration work."""
        deadline = time.monotonic() + max(0.0, timeout_s)
        with self._frame_ready:
            while not self._stop_event.is_set():
                latest = self._latest_frame
                if latest is not None and (
                    after_sequence is None or latest[2] != after_sequence
                ):
                    return latest[0].copy(), latest[1], latest[2]
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return None
                self._frame_ready.wait(timeout=min(0.25, remaining))
        return None

    def performance(self, *, now: float | None = None) -> dict[str, Any]:
        """Return lightweight pipeline counters without touching frame pixels."""
        measured_at = time.perf_counter() if now is None else now
        with self._preview_lock:
            preview_clients = self._preview_clients
        with self._performance_lock:
            capture_fps = self._current_rate(
                self._capture_fps,
                self._capture_window_started,
                self._capture_window_intervals,
                self._last_capture_tick,
                measured_at,
            )
            processing_fps = self._current_rate(
                self._processing_fps,
                self._processing_window_started,
                self._processing_window_intervals,
                self._last_processing_tick,
                measured_at,
            )
            capture_fps_sample = (
                self._capture_fps_sample
                if self._capture_fps_sample > 0.0
                else capture_fps
            )
            processing_fps_sample = (
                self._processing_fps_sample
                if self._processing_fps_sample > 0.0
                else processing_fps
            )
            return {
                "detection_mode": self._effective_detection_mode,
                "capture_fps": round(capture_fps, 1),
                "processing_fps": round(processing_fps, 1),
                "capture_fps_sample": round(capture_fps_sample, 1),
                "processing_fps_sample": round(processing_fps_sample, 1),
                "detector_latency_ms": self._rounded_latency(self._detector_latency_ms),
                "pipeline_latency_ms": self._rounded_latency(self._pipeline_latency_ms),
                "jpeg_latency_ms": (
                    self._rounded_latency(self._jpeg_latency_ms) if preview_clients > 0 else None
                ),
                "geometry_verifier_latency_ms": self._rounded_latency(
                    self._geometry_verifier_latency_ms
                ),
                "grayscale_latency_ms": self._rounded_latency(self._grayscale_latency_ms),
                "bit_match_latency_ms": self._rounded_latency(self._bit_match_latency_ms),
                "alignment_search_latency_ms": self._rounded_latency(
                    self._alignment_search_latency_ms
                ),
                "last_geometry_verification_at": self._last_geometry_verification_at,
                "captured_frames": self._captured_frames,
                "processed_frames": self._processed_frames,
                "skipped_frames": self._skipped_frames,
                "frame_bytes": self._frame_bytes,
                "recognition_pixel_format": self._recognition_pixel_format,
                "recognition_transport_reason": self._recognition_transport_reason,
                "recognition_transport_mib_s": round(
                    self._frame_bytes * capture_fps / (1024.0**2),
                    3,
                ),
                "preview_clients": preview_clients,
                "configured_fps": self.config.fps,
                "capture_fps_limit": self._health_capture_fps_limit,
                "preview_fps_limit": (
                    self._capture_fps_limit if self.config.is_live_monitor else None
                ),
                "performance_mode": self.config.performance_mode,
                "decode_backend": self._decode_backend,
                "decode_fallback_reason": self._decode_fallback_reason,
                "detector_backend": self._detector_backend,
                "effective_detector_threads": self._effective_detector_threads,
                "effective_detector_width": self._effective_detector_width,
                "effective_detector_height": self._effective_detector_height,
                "effective_quad_decimate": self._effective_quad_decimate,
                "detector_scale": round(self._detector_scale, 4),
                "adaptive_state": self._adaptive_state,
                "adaptive_reason": self._adaptive_reason,
                "detector_thread_budget": self._detector_thread_budget,
                "derived_detector_thread_budget": self._derived_detector_thread_budget,
                "allocated_detector_threads": self._allocated_detector_threads,
                "tag_edge_guard_satisfied": self._tag_edge_guard_satisfied,
                "minimum_observed_tag_edge_px": self._minimum_observed_tag_edge_px,
                "minimum_work_tag_edge_px": self._minimum_work_tag_edge_px,
                "dimension_quad_decimate": self._dimension_quad_decimate,
                "working_resolution": (
                    f"{self._effective_detector_width}x{self._effective_detector_height}"
                ),
            }

    def _record_capture_performance(self, frame: np.ndarray, now: float) -> None:
        with self._performance_lock:
            self._captured_frames += 1
            self._frame_bytes = int(frame.nbytes)
            (
                self._capture_window_started,
                self._capture_window_intervals,
                self._capture_fps,
                self._capture_fps_sample,
            ) = self._advance_rate_window(
                self._capture_window_started,
                self._capture_window_intervals,
                self._capture_fps,
                self._capture_fps_sample,
                self._last_capture_tick,
                now,
            )
            self._last_capture_tick = now

    def _record_processed_performance(self, now: float, pipeline_latency_ms: float) -> None:
        with self._performance_lock:
            self._processed_frames += 1
            (
                self._processing_window_started,
                self._processing_window_intervals,
                self._processing_fps,
                self._processing_fps_sample,
            ) = self._advance_rate_window(
                self._processing_window_started,
                self._processing_window_intervals,
                self._processing_fps,
                self._processing_fps_sample,
                self._last_processing_tick,
                now,
            )
            self._last_processing_tick = now
            self._pipeline_latency_ms = self._ewma(self._pipeline_latency_ms, pipeline_latency_ms)

    def _record_skipped_frames(self, count: int) -> None:
        if count <= 0:
            return
        with self._performance_lock:
            self._skipped_frames += count

    def _record_stage_latencies(
        self, detector_latency_ms: float, jpeg_latency_ms: float | None
    ) -> None:
        with self._performance_lock:
            self._detector_latency_ms = self._ewma(self._detector_latency_ms, detector_latency_ms)
            if jpeg_latency_ms is not None:
                self._jpeg_latency_ms = self._ewma(self._jpeg_latency_ms, jpeg_latency_ms)

    def _record_bit_match_latencies(
        self,
        total_matcher_latency_ms: float,
        grayscale_latency_ms: float,
        bit_match_latency_ms: float,
        alignment_search_latency_ms: float,
    ) -> None:
        with self._performance_lock:
            self._detector_latency_ms = self._ewma(
                self._detector_latency_ms, total_matcher_latency_ms
            )
            self._grayscale_latency_ms = self._ewma(
                self._grayscale_latency_ms, grayscale_latency_ms
            )
            self._bit_match_latency_ms = self._ewma(
                self._bit_match_latency_ms, bit_match_latency_ms
            )
            self._alignment_search_latency_ms = self._ewma(
                self._alignment_search_latency_ms, alignment_search_latency_ms
            )

    def _record_decode_backend(self, camera: object) -> None:
        backend = getattr(camera, "decode_backend", None)
        fallback_reason = getattr(camera, "decode_fallback_reason", None)
        with self._performance_lock:
            self._decode_backend = str(backend) if backend else None
            self._decode_fallback_reason = str(fallback_reason) if fallback_reason else None

    def apply_performance_plan(
        self,
        decision: CameraPerformanceDecision,
        plan: PerformancePlan,
    ) -> None:
        """Hot-apply detector allocation without reconnecting the RTSP source."""
        if decision.reason == "manual_override":
            state = "manual"
        elif decision.reason in {"tag_edge_guard", "tag_edge_limited"}:
            state = "quality_limited"
        elif decision.reason in {
            "awaiting_runtime_evidence",
            "dimension_bootstrap",
            "hysteresis_latency_high",
            "hysteresis_latency_low",
            "pending_application",
        }:
            state = "warming"
        else:
            state = "balanced"
        with self._performance_lock:
            self._requested_detector_threads = decision.threads
            self._requested_quad_decimate = decision.quad_decimate
            self._detector_thread_budget = plan.effective_thread_budget
            self._derived_detector_thread_budget = plan.derived_thread_budget
            self._allocated_detector_threads = plan.allocated_threads
            self._tag_edge_guard_satisfied = decision.tag_edge_guard_satisfied
            self._minimum_work_tag_edge_px = decision.minimum_work_tag_edge_px
            self._dimension_quad_decimate = decision.dimension_quad_decimate
            self._adaptive_state = state
            self._adaptive_reason = decision.reason

    def _detector_configuration(self) -> tuple[int, float]:
        with self._performance_lock:
            return self._requested_detector_threads, self._requested_quad_decimate

    def _record_detector_runtime(self, detector: object, settings: tuple[int, float]) -> None:
        with self._performance_lock:
            backend = getattr(detector, "backend", None)
            self._detector_backend = str(backend) if backend else None
            self._effective_detector_threads, self._effective_quad_decimate = settings

    def _record_detector_geometry(self, roi_width: int, roi_height: int) -> None:
        with self._performance_lock:
            decimate = self._effective_quad_decimate
            self._effective_detector_width = max(1, round(roi_width / decimate))
            self._effective_detector_height = max(1, round(roi_height / decimate))
            self._detector_scale = 1.0 / decimate

    def _record_tag_edge_evidence(self, detections: list[TagDetection]) -> None:
        edge = _minimum_tag_edge_px(detections)
        if edge is None:
            return
        with self._performance_lock:
            if self._minimum_observed_tag_edge_px is None:
                self._minimum_observed_tag_edge_px = edge
            else:
                self._minimum_observed_tag_edge_px = min(self._minimum_observed_tag_edge_px, edge)

    @staticmethod
    def _advance_rate_window(
        started_at: float | None,
        intervals: int,
        measured_fps: float,
        latest_sample: float,
        last_tick: float | None,
        now: float,
    ) -> tuple[float, int, float, float]:
        if last_tick is None or started_at is None or now - last_tick > _PERFORMANCE_STALE_AFTER_S:
            return now, 0, 0.0, 0.0
        intervals += 1
        elapsed = now - started_at
        if elapsed >= 1.0:
            sample = intervals / elapsed
            stable = (
                sample
                if measured_fps <= 0.0
                else measured_fps + _PERFORMANCE_EWMA_ALPHA * (sample - measured_fps)
            )
            return now, 0, stable, sample
        return started_at, intervals, measured_fps, latest_sample

    @staticmethod
    def _current_rate(
        measured_fps: float,
        started_at: float | None,
        intervals: int,
        last_tick: float | None,
        now: float,
    ) -> float:
        if last_tick is None or now - last_tick > _PERFORMANCE_STALE_AFTER_S:
            return 0.0
        if measured_fps > 0.0:
            return measured_fps
        if started_at is None or intervals <= 0 or last_tick <= started_at:
            return 0.0
        return intervals / (last_tick - started_at)

    @staticmethod
    def _ewma(previous: float | None, current: float) -> float:
        if previous is None:
            return current
        return previous + _PERFORMANCE_EWMA_ALPHA * (current - previous)

    @staticmethod
    def _rounded_latency(value: float | None) -> float | None:
        return round(value, 2) if value is not None else None

    def _update_snapshot(self, **changes: Any) -> CameraSnapshot:
        """Merge one stage's fields without rolling back newer stage output."""
        with self._lock:
            self._snapshot = dataclasses.replace(self._snapshot, **changes)
            return self._snapshot

    def _begin_connection(self) -> int:
        """Return a generation token that owns frames from one source session."""
        with self._generation_lock, self._frame_ready:
            self._connection_generation += 1
            self._latest_frame = None
            self._frame_ready.notify_all()
            return self._connection_generation

    def _invalidate_connection(self) -> None:
        """Make every frame still processing from the current source session stale."""
        with self._generation_lock, self._frame_ready:
            self._connection_generation += 1
            self._latest_frame = None
            self._frame_ready.notify_all()

    def _connection_is_current(self, generation: int) -> bool:
        with self._generation_lock:
            return generation == self._connection_generation

    def _update_snapshot_for_generation(
        self,
        generation: int,
        **changes: Any,
    ) -> CameraSnapshot | None:
        """Publish detector state only while its source session is still current."""
        with self._generation_lock:
            if generation != self._connection_generation:
                return None
            return self._update_snapshot(**changes)

    def _queue_preview_for_generation(
        self,
        generation: int,
        frame: np.ndarray,
        debug_detections: tuple[dict[str, Any], ...],
    ) -> bool:
        with self._generation_lock:
            if generation != self._connection_generation:
                return False
            self._publish_recognition_preview(frame, debug_detections)
            return True

    def _capture_frames(self) -> None:
        """Continuously drain RTSP and retry even when the initial open fails."""
        sequence = 0
        try:
            while not self._stop_event.is_set():
                self._frame_health.reset()
                connection_generation = self._begin_connection()
                effective_capture_fps = self._health_capture_fps_limit
                source_options: dict[str, Any] = {
                    "width": self.config.width,
                    "height": self.config.height,
                    "fps": effective_capture_fps,
                    "read_timeout_s": self._read_timeout_s,
                    "prefer_native_resolution": self.config.resolution_mode == "auto",
                }
                if self.config.is_live_monitor:
                    # Live cameras need only a tiny liveness stream here. Their
                    # color preview is opened independently and only on demand.
                    source_options["pixel_format"] = "gray8"
                    source_options["maximum_width"] = 640
                    source_options["prefer_cached_resolution"] = True
                    source_options["low_latency_start"] = True
                    source_options["thread_budget"] = 1
                elif self._recognition_pixel_format != "bgr24":
                    source_options["pixel_format"] = self._recognition_pixel_format
                camera = make_camera_source(self.config.source, **source_options)
                self._camera = camera
                failure: Exception | None = None
                try:
                    with camera:
                        self._record_decode_backend(camera)
                        output_fps_capped = bool(getattr(camera, "output_fps_capped", False))
                        frame_interval_s = 1.0 / effective_capture_fps
                        early_tolerance_s = min(frame_interval_s * 0.1, 0.01)
                        next_publish_at: float | None = None
                        for frame, captured_at_s in camera:
                            if self._stop_event.is_set():
                                break
                            # A hardware backend can transparently fall back after
                            # the first read. Keep telemetry aligned with reality.
                            self._record_decode_backend(camera)
                            capture_tick = time.perf_counter()
                            self._record_capture_performance(frame, capture_tick)
                            if not output_fps_capped:
                                if next_publish_at is None:
                                    next_publish_at = capture_tick + frame_interval_s
                                else:
                                    earliest_publish_at = next_publish_at - early_tolerance_s
                                    if capture_tick < earliest_publish_at and not math.isclose(
                                        capture_tick,
                                        earliest_publish_at,
                                        rel_tol=0.0,
                                        abs_tol=1e-9,
                                    ):
                                        self._record_skipped_frames(1)
                                        continue
                                    if capture_tick < next_publish_at:
                                        next_publish_at += frame_interval_s
                                    else:
                                        elapsed_intervals = int(
                                            (capture_tick - next_publish_at) / frame_interval_s
                                        )
                                        next_publish_at += (
                                            elapsed_intervals + 1
                                        ) * frame_interval_s
                            sequence += 1
                            received_at = time.time()
                            with self._generation_lock:
                                if connection_generation != self._connection_generation:
                                    continue
                                with self._frame_ready:
                                    self._frame_health.observe(frame, sequence, received_at)
                                    self._latest_frame = (
                                        frame,
                                        captured_at_s,
                                        sequence,
                                        connection_generation,
                                    )
                                    self._update_snapshot(
                                        last_frame_at=received_at,
                                        last_content_change_at=(
                                            self._frame_health.last_content_change_at
                                        ),
                                    )
                                    self._frame_ready.notify()
                            self._offer_shared_capture_frame(frame)
                        if not self._stop_event.is_set():
                            failure = RuntimeError("Camera stream ended unexpectedly")
                except Exception as exc:
                    failure = exc
                finally:
                    if failure is not None and not self._stop_event.is_set():
                        self._invalidate_connection()
                    # ``__exit__`` is not called when ``open()`` fails inside
                    # ``__enter__``. Release again here so partial resources
                    # are cleaned in both the initial-failure and normal paths.
                    camera.release()
                    if self._camera is camera:
                        self._camera = None

                if self._stop_event.is_set():
                    break
                if failure is not None:
                    self._reconnect_count += 1
                    self._report_camera_error(
                        failure,
                        invalidate_connection=False,
                    )
                LOGGER.info(
                    "Camera %s will reconnect in %.1f seconds",
                    self.config.camera_id,
                    self._reconnect_delay_s,
                )
                # Event.wait() makes a long retry delay immediately
                # interruptible when the server is shutting down.
                self._stop_event.wait(self._reconnect_delay_s)
        finally:
            self._camera = None
            with self._frame_ready:
                self._capture_finished = True
                self._frame_ready.notify_all()

    def _process_frames(self) -> None:
        """Detect on newest frames only; deliberately skip backlog to bound latency."""
        frame_count = 0
        window_started = time.monotonic()
        measured_fps = 0.0
        last_sequence = 0
        detector_settings = self._detector_configuration()
        detector: object | None = None
        try:
            if self._effective_detection_mode == "live":
                with self._performance_lock:
                    self._detector_backend = None
                    self._adaptive_state = "live_monitor"
                    self._adaptive_reason = "recognition_disabled_by_camera_role"
            elif self._effective_detection_mode == "apriltag":
                try:
                    detector = self._create_detector(detector_settings)
                    self._record_detector_runtime(detector, detector_settings)
                except Exception as exc:
                    self._handle_processing_error(exc)
                    self._restart_requested.set()
                    return
            else:
                with self._performance_lock:
                    self._detector_backend = "partial-bit-match"
                if any(target.geometry_guard is not None for target in self._bit_match_targets):
                    try:
                        # Diagnostic-only detector: it measures actual corners
                        # once per second and never emits occupancy evidence.
                        detector = AprilTagDetector(
                            family=self.config.family,
                            threads=1,
                            quad_decimate=2.0,
                            refine_edges=True,
                            minimum_decision_margin=self.config.minimum_decision_margin,
                        )
                    except Exception:
                        LOGGER.exception(
                            "Camera %s geometry verifier is unavailable",
                            self.config.camera_id,
                        )
            while not self._stop_event.is_set():
                frame_data = self._next_frame(last_sequence)
                if frame_data is None:
                    break
                frame, captured_at_s, sequence, connection_generation = frame_data
                skipped_frames = max(0, sequence - last_sequence - 1)
                last_sequence = sequence
                now = time.monotonic()
                self._record_skipped_frames(skipped_frames)

                frame_count += 1
                elapsed = now - window_started
                current_fps = frame_count / elapsed if elapsed > 0.0 else 0.0
                if elapsed >= 1.0:
                    measured_fps = (
                        current_fps
                        if measured_fps <= 0.0
                        else self._ewma(measured_fps, current_fps)
                    )
                    frame_count = 0
                    window_started = now
                fps = measured_fps if measured_fps > 0.0 else current_fps

                pipeline_started = time.perf_counter()
                try:
                    requested_settings = self._detector_configuration()
                    if (
                        self._effective_detection_mode == "apriltag"
                        and requested_settings != detector_settings
                    ):
                        replacement = self._create_detector(requested_settings)
                        previous = detector
                        detector = replacement
                        detector_settings = requested_settings
                        try:
                            self._record_detector_runtime(detector, detector_settings)
                        finally:
                            _close_detector(previous)
                    if self._effective_detection_mode == "live":
                        snapshot = self._process_live_frame(
                            frame,
                            captured_at_s,
                            sequence,
                            fps,
                            now,
                            connection_generation=connection_generation,
                        )
                    else:
                        snapshot = self._process_one_frame(
                            detector,
                            frame,
                            captured_at_s,
                            sequence,
                            fps,
                            now,
                            connection_generation=connection_generation,
                        )
                except Exception as exc:
                    handled = self._handle_processing_error(
                        exc,
                        connection_generation=connection_generation,
                    )
                    if not handled:
                        continue
                    if self._restart_requested.is_set():
                        break
                    self._stop_event.wait(self._processing_retry_delay_s)
                    continue

                pipeline_finished = time.perf_counter()
                if snapshot is None:
                    continue
                self._record_processed_performance(
                    pipeline_finished,
                    (pipeline_finished - pipeline_started) * 1000.0,
                )
                self._consecutive_processing_failures = 0
                self._last_processing_error = None
                self._last_processed_frame_at = snapshot.last_processed_frame_at

            if self._stop_event.is_set():
                self._update_snapshot(state="stopped")
        finally:
            try:
                _close_detector(detector)
            except Exception:
                LOGGER.exception("Camera %s detector cleanup failed", self.config.camera_id)

    def _process_live_frame(
        self,
        frame: np.ndarray,
        captured_at_s: float,
        sequence: int,
        fps: float,
        now: float,
        *,
        connection_generation: int,
    ) -> CameraSnapshot | None:
        """Publish a live-monitor frame without detector, ROI, FSM or MQTT evidence."""
        self._queue_preview_for_generation(connection_generation, frame, ())
        return self._update_snapshot_for_generation(
            connection_generation,
            detected=(),
            debug_detections=(),
            fps=fps,
            state="online",
            error=None,
            frame_width=int(frame.shape[1]) if frame.ndim >= 2 else 0,
            frame_height=int(frame.shape[0]) if frame.ndim >= 2 else 0,
            source_width=int(frame.shape[1]) if frame.ndim >= 2 else 0,
            source_height=int(frame.shape[0]) if frame.ndim >= 2 else 0,
            last_processed_frame_at=time.time(),
        )

    def _create_detector(self, settings: tuple[int, float]) -> AprilTagDetector:
        threads, quad_decimate = settings
        return AprilTagDetector(
            family=self.config.family,
            threads=threads,
            quad_decimate=quad_decimate,
            refine_edges=self.config.refine_edges,
            minimum_decision_margin=self.config.minimum_decision_margin,
        )

    def _next_frame(self, last_sequence: int) -> tuple[np.ndarray, float, int, int] | None:
        """Wait for one newer captured frame, or return when capture has stopped."""
        with self._frame_ready:
            while (
                not self._stop_event.is_set()
                and (self._latest_frame is None or self._latest_frame[2] == last_sequence)
                and not self._capture_finished
            ):
                self._frame_ready.wait(timeout=0.25)
            if self._stop_event.is_set():
                return None
            if self._latest_frame is not None and self._latest_frame[2] != last_sequence:
                return self._latest_frame
            return None

    def _process_one_frame(
        self,
        detector: AprilTagDetector | None,
        frame: np.ndarray,
        captured_at_s: float,
        sequence: int,
        fps: float,
        monotonic_now: float,
        *,
        connection_generation: int | None = None,
    ) -> CameraSnapshot | None:
        """Process one frame; errors are recovered by the enclosing worker loop."""
        if connection_generation is None:
            with self._generation_lock:
                connection_generation = self._connection_generation
        processed_at = time.time()
        if self._effective_detection_mode == "bit_match":
            return self._process_bit_match_frame(
                detector,
                frame,
                captured_at_s,
                processed_at,
                sequence,
                fps,
                monotonic_now,
                connection_generation,
            )
        if detector is None:
            raise RuntimeError("AprilTag detector is unavailable")
        detector_rois = self.config.detector_rois()
        multi_roi = len(detector_rois) > 1
        combined_detections: list[TagDetection] = []
        preview_patches: list[tuple[np.ndarray, int, int]] = []
        detector_started = time.perf_counter()
        for roi in detector_rois:
            x0, y0, x1, y1 = roi.bounds(frame.shape)
            patch = frame[y0:y1, x0:x1]
            preview_patches.append((patch, x0, y0))
            packet = FramePacket(
                frame_bgr=patch,
                captured_at_s=captured_at_s,
                sequence=sequence,
            )
            raw = detector.detect(packet)
            combined_detections.extend(
                _translate_detection(detection, x0, y0)
                for detection in raw
                if self.config.detects(detection.tag_id)
            )
        detector_latency_ms = (time.perf_counter() - detector_started) * 1000.0
        self._record_stage_latencies(detector_latency_ms, None)
        # Geometry evidence uses the largest ROI (or full frame when the
        # detector covers the whole source).
        largest_patch, _, _ = max(
            preview_patches,
            key=lambda item: item[0].shape[0] * item[0].shape[1],
        )
        roi_height, roi_width = largest_patch.shape[:2]
        self._record_detector_geometry(roi_width, roi_height)
        self._record_tag_edge_evidence(combined_detections)
        detections = list(combined_detections)
        accepted_detections = [
            detection for detection in detections if self.config.accepts(detection.tag_id)
        ]
        preview_requested = self._has_preview_clients()
        if multi_roi or not preview_patches:
            preview_patch = frame
            preview_offset_x, preview_offset_y = 0, 0
        else:
            preview_patch, preview_offset_x, preview_offset_y = preview_patches[0]
        debug_detections = (
            tuple(
                _debug_detection_summary(
                    detection,
                    frame_width=preview_patch.shape[1],
                    frame_height=preview_patch.shape[0],
                    x_offset=preview_offset_x,
                    y_offset=preview_offset_y,
                )
                for detection in detections
            )
            if preview_requested
            else ()
        )
        # Detector work stays outside this lock. The externally visible commit
        # is linearized against disconnect invalidation as one operation.
        with self._generation_lock:
            if connection_generation != self._connection_generation:
                return None
            if not self._report_observations(
                accepted_detections,
                connection_generation=connection_generation,
            ):
                return None
            if self._cycle_callback is not None:
                if connection_generation != self._connection_generation:
                    return None
                self._cycle_callback(
                    self.config,
                    detections,
                    time.monotonic(),
                    sequence,
                    frame.shape[1],
                    frame.shape[0],
                    captured_at_s,
                )
            if connection_generation != self._connection_generation:
                return None
            snapshot = self._update_snapshot_for_generation(
                connection_generation,
                detected=tuple(_detection_summary(detection) for detection in detections),
                fps=fps,
                state="online",
                error=None,
                last_content_change_at=self._frame_health.last_content_change_at,
                last_processed_frame_at=processed_at,
                consecutive_processing_failures=0,
                source_width=frame.shape[1],
                source_height=frame.shape[0],
            )
            if snapshot is None:
                return None
            if preview_requested:
                self._queue_preview_for_generation(
                    connection_generation,
                    preview_patch,
                    debug_detections,
                )
            return snapshot

    def _process_bit_match_frame(
        self,
        geometry_detector: AprilTagDetector | None,
        frame: np.ndarray,
        captured_at_s: float,
        processed_at: float,
        sequence: int,
        fps: float,
        monotonic_now: float,
        connection_generation: int,
    ) -> CameraSnapshot | None:
        """Evaluate bit evidence and isolated low-rate geometry diagnostics."""
        started = time.perf_counter()
        gray_started = time.perf_counter()
        if frame.ndim == 2:
            full_gray = frame
        elif frame.ndim == 3 and frame.shape[2] == 1:
            full_gray = frame[:, :, 0]
        elif frame.ndim == 3 and frame.shape[2] == 3:
            full_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        else:
            full_gray = frame
        if full_gray.dtype != np.uint8:
            full_gray = np.clip(full_gray, 0, 255).astype(np.uint8)
        full_gray = np.ascontiguousarray(full_gray)
        grayscale_latency_ms = (time.perf_counter() - gray_started) * 1000.0

        self._verify_bit_match_geometry(
            geometry_detector,
            full_gray,
            captured_at_s,
            sequence,
            monotonic_now,
        )

        match_started = time.perf_counter()
        evidence_list = []
        alignment_search_latency_ms = 0.0
        for target in self._bit_match_targets:
            try:
                res = target.matcher.match(frame, grayscale=full_gray)
            except TypeError:
                res = target.matcher.match(frame)
            if getattr(res, "alignment_searched", False):
                alignment_search_latency_ms += getattr(res, "matcher_latency_ms", 0.0)
            evidence_list.append(
                SlotVisibilityEvidence(
                    target.slot_id,
                    target.tag_id,
                    res,
                    tuple(
                        tuple(float(value) for value in point)
                        for point in getattr(
                            target.matcher,
                            "aligned_normalized_corners",
                            target.matcher.normalized_corners,
                        )
                    ),
                    (
                        target.geometry_guard.snapshot()
                        if target.geometry_guard is not None
                        else None
                    ),
                    target.reference_status,
                )
            )
        evidence = tuple(evidence_list)
        bit_match_latency_ms = (time.perf_counter() - match_started) * 1000.0
        total_matcher_latency_ms = (time.perf_counter() - started) * 1000.0
        self._record_bit_match_latencies(
            total_matcher_latency_ms,
            grayscale_latency_ms,
            bit_match_latency_ms,
            alignment_search_latency_ms,
        )
        preview_requested = self._has_preview_clients()
        summaries = tuple(_bit_match_summary(item) for item in evidence)
        debug = tuple(_bit_match_debug_summary(item, frame.shape) for item in evidence)
        with self._generation_lock:
            if connection_generation != self._connection_generation:
                return None
            if self._visibility_cycle_callback is not None:
                self._visibility_cycle_callback(
                    self.config,
                    evidence,
                    captured_at_s,
                    time.monotonic(),
                    sequence,
                )
            if connection_generation != self._connection_generation:
                return None
            snapshot = self._update_snapshot_for_generation(
                connection_generation,
                detected=summaries,
                fps=fps,
                state="online",
                error=None,
                last_content_change_at=self._frame_health.last_content_change_at,
                last_processed_frame_at=processed_at,
                consecutive_processing_failures=0,
                source_width=frame.shape[1],
                source_height=frame.shape[0],
            )
            if snapshot is None:
                return None
            if preview_requested:
                self._queue_preview_for_generation(
                    connection_generation,
                    frame,
                    debug,
                )
            return snapshot

    def _verify_bit_match_geometry(
        self,
        detector: AprilTagDetector | None,
        frame: np.ndarray,
        captured_at_s: float,
        sequence: int,
        monotonic_now: float,
    ) -> None:
        """Measure corners once per second without feeding the occupancy engine."""
        targets = tuple(
            target for target in self._bit_match_targets if target.geometry_guard is not None
        )
        if not targets or monotonic_now < self._next_geometry_verification_at:
            return
        self._next_geometry_verification_at = monotonic_now + 1.0
        self._last_geometry_verification_at = time.time()
        if detector is None:
            for target in targets:
                target.geometry_guard.observe_missing()
            return
        started = time.perf_counter()
        try:
            detections = detector.detect(
                FramePacket(
                    frame_bgr=frame,
                    captured_at_s=captured_at_s,
                    sequence=sequence,
                )
            )
            detections_by_id: dict[int, list[TagDetection]] = {}
            for detection in detections:
                # Geometry alarms require a clean ID decode. A corrected ID is
                # useful for presence but unsafe as a calibration reference.
                if detection.hamming == 0:
                    detections_by_id.setdefault(detection.tag_id, []).append(detection)
            height, width = frame.shape[:2]
            frame_scale = np.asarray([width, height], dtype=np.float64)
            for target in targets:
                guard = target.geometry_guard
                candidates = detections_by_id.get(target.tag_id, ())
                if not candidates:
                    guard.observe_missing()
                    continue
                baseline_center = np.mean(guard.reference_corners * frame_scale, axis=0)
                selected = min(
                    candidates,
                    key=lambda item: float(np.linalg.norm(item.center_px - baseline_center)),
                )
                assessment = guard.observe(
                    selected.corners_px,
                    frame.shape,
                    decision_margin=selected.decision_margin,
                    hamming=selected.hamming,
                )
                target.accept_runtime_verification(assessment)
        except Exception:
            # Fail open for the warehouse state: verifier failure cannot stop
            # bit matching and cannot create a missing-tag observation.
            LOGGER.exception(
                "Camera %s geometry verification failed",
                self.config.camera_id,
            )
            for target in targets:
                target.geometry_guard.observe_missing()
        finally:
            latency_ms = (time.perf_counter() - started) * 1000.0
            with self._performance_lock:
                self._geometry_verifier_latency_ms = self._ewma(
                    self._geometry_verifier_latency_ms,
                    latency_ms,
                )

    def _handle_processing_error(
        self,
        exc: Exception,
        *,
        connection_generation: int | None = None,
    ) -> bool:
        """Keep the thread alive while making unsafe occupancy state visible."""
        with self._generation_lock:
            if self._stop_event.is_set() or (
                connection_generation is not None
                and connection_generation != self._connection_generation
            ):
                return False
            self._invalidate_preview()
            self._consecutive_processing_failures += 1
            self._last_processing_error = type(exc).__name__
            LOGGER.warning(
                "Camera %s frame processing failed (%d/%d): %s",
                self.config.camera_id,
                self._consecutive_processing_failures,
                self._processing_failure_limit,
                self._last_processing_error,
            )
            self._update_snapshot(
                jpeg=None,
                detected=(),
                fps=0.0,
                state="error",
                error="Không thể xử lý frame camera. Hệ thống đang thử lại.",
                last_processed_frame_at=self._last_processed_frame_at,
                consecutive_processing_failures=self._consecutive_processing_failures,
                debug_detections=(),
                frame_width=0,
                frame_height=0,
                jpeg_sequence=None,
                jpeg_published_at=None,
            )
            if self._consecutive_processing_failures == self._processing_failure_limit:
                LOGGER.error(
                    "Camera %s reached the processing failure limit; requesting restart",
                    self.config.camera_id,
                )
                self._restart_requested.set()
            return True

    def _report_camera_error(
        self,
        exc: Exception,
        *,
        invalidate_connection: bool = True,
    ) -> None:
        """Publish a reconnect-safe error snapshot without exposing secrets."""
        if not self._stop_event.is_set():
            if invalidate_connection:
                self._invalidate_connection()
            self._invalidate_preview()
            LOGGER.warning("Camera %s unavailable: %s", self.config.camera_id, exc)
            self._update_snapshot(
                jpeg=None,
                detected=(),
                last_frame_at=None,
                fps=0.0,
                state="error",
                error="Mất kết nối camera. Hệ thống đang tự kết nối lại.",
                last_content_change_at=None,
                debug_detections=(),
                frame_width=0,
                frame_height=0,
                jpeg_sequence=None,
                jpeg_published_at=None,
            )

    def _report_observations(
        self,
        detections: list[TagDetection],
        *,
        connection_generation: int | None = None,
    ) -> bool:
        """Emit live presence callbacks for one processed frame."""
        for detection in detections:
            if connection_generation is not None and not self._connection_is_current(
                connection_generation
            ):
                return False
            if self._presence_callback is not None:
                self._presence_callback(self.config, detection)
        return True


def _close_detector(detector: object | None) -> None:
    """Close a detector explicitly while remaining compatible with test doubles."""
    close = getattr(detector, "close", None)
    if callable(close):
        close()


def _initial_auto_quad_decimate(config: CameraConfig, source_width: int) -> float:
    """Choose the configured detector work-width ceiling without changing capture."""
    required = (
        max(1, round(source_width * config.detector_max_roi_width_ratio()))
        / config.detector_initial_width
    )
    return next(
        (value for value in SUPPORTED_QUAD_DECIMATES if value >= required),
        SUPPORTED_QUAD_DECIMATES[-1],
    )


def _detector_thread_allocations(config: MonitoringConfig) -> dict[str, int]:
    """Allocate the host CPU budget before runtime latency evidence exists."""
    profiles = tuple(
        CameraPerformanceProfile(
            camera_id=camera.camera_id,
            source_width=camera.width,
            source_height=camera.height,
            target_fps=camera.fps,
            roi_width_ratio=camera.detector_max_roi_width_ratio(),
            roi_height_ratio=camera.detector_max_roi_height_ratio(),
            roi_area_ratio=camera.detector_roi_area(),
            current_threads=camera.threads,
            current_quad_decimate=(
                camera.quad_decimate
                if camera.performance_mode == "manual"
                else _initial_auto_quad_decimate(camera, camera.width)
            ),
            detector_max_width=camera.detector_max_width,
            minimum_working_tag_edge_px=camera.minimum_working_tag_edge_px,
            manual_threads=camera.threads if camera.performance_mode == "manual" else None,
            manual_quad_decimate=(
                camera.quad_decimate if camera.performance_mode == "manual" else None
            ),
        )
        for camera in config.cameras
        if camera.enabled and camera.is_warehouse_vision
    )
    plan = AdaptivePerformanceController(maximum_threads_per_camera=4).plan(profiles)
    return {decision.camera_id: decision.threads for decision in plan.decisions}


def _bit_match_targets(
    config: MonitoringConfig,
    camera: CameraConfig,
    adaptive_reference_store: AdaptiveReferenceStore | None = None,
) -> tuple[_BitMatchTarget, ...]:
    """Build matchers for commissioned views without changing the selected mode.

    Slot-to-camera assignment is many-to-many.  Views without a commissioned
    reference remain unobserved by this camera until setup is completed; other
    complete views continue to run in bit-match mode.
    """
    if not camera.is_warehouse_vision or camera.detector_mode != "bit_match":
        return ()
    assigned = tuple(
        (slot, view)
        for slot in config.slots
        if slot.enabled
        for view in slot.views
        if view.camera_id == camera.camera_id
    )
    commissioned = tuple(
        (slot, view) for slot, view in assigned if view.has_bit_match_reference
    )
    if len(commissioned) != len(assigned):
        LOGGER.warning(
            "Camera %s is using bit_match with %d/%d commissioned slot references",
            camera.camera_id,
            len(commissioned),
            len(assigned),
        )
    targets: list[_BitMatchTarget] = []
    for slot, view in commissioned:
        try:
            pattern = get_expected_pattern(view.reference_family or camera.family, slot.tag_id)
            if (
                view.reference_family != camera.family
                or view.reference_tag_id != slot.tag_id
                or view.reference_expected_bits != pattern.expected_bits
            ):
                raise ValueError(f"stale matcher reference for slot {slot.slot_id}")
            key = AdaptiveReferenceKey(
                camera.camera_id,
                slot.slot_id,
                slot.tag_id,
                pattern.family,
                pattern.expected_bits,
                tuple(tuple(float(value) for value in point) for point in view.reference_corners),
                (view.roi_x, view.roi_y, view.roi_width, view.roi_height),
                pattern.total_width * 12,
            )
            matcher = PartialTagMatcher(
                pattern,
                view.reference_corners,
                normalized_roi=(view.roi_x, view.roi_y, view.roi_width, view.roi_height),
                visible_threshold=camera.bit_match_visible_threshold,
                minimum_matched_bits=camera.bit_match_minimum_matched_bits,
                adaptive_empty_ready_callback=(
                    (lambda snapshot, key=key: adaptive_reference_store.save(key, snapshot))
                    if adaptive_reference_store is not None
                    else None
                ),
            )
            if adaptive_reference_store is not None:
                snapshot = adaptive_reference_store.load(key)
                if snapshot is not None:
                    matcher.restore_adaptive_empty_snapshot(snapshot)
            targets.append(
                _BitMatchTarget(
                    slot.slot_id,
                    slot.tag_id,
                    matcher,
                    GeometryGuard(
                        view.reference_corners,
                        (
                            view.roi_x,
                            view.roi_y,
                            view.roi_width,
                            view.roi_height,
                        ),
                    ),
                    view.commissioning_source,
                    view.commissioning_status,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            LOGGER.warning(
                "Camera %s ignored invalid bit_match reference for slot %s (%s)",
                camera.camera_id,
                slot.slot_id,
                exc,
            )
    return tuple(targets)


def _camera_slot_view_signature(
    config: MonitoringConfig,
    camera_id: str,
) -> tuple[tuple[str, int, SlotCameraView], ...]:
    """Return only slot-view data that can change one camera's bit matcher."""
    return tuple(
        (slot.slot_id, slot.tag_id, view)
        for slot in config.slots
        if slot.enabled
        for view in slot.views
        if view.camera_id == camera_id
    )


def _camera_worker_settings(camera: CameraConfig) -> CameraConfig:
    """Exclude WebUI-only preferences when deciding whether to restart capture."""
    return dataclasses.replace(camera, draw_detections=False, debug_enabled=False)


class CameraMonitorManager:
    """Own active camera workers and apply configuration changes independently."""

    def __init__(
        self,
        config: MonitoringConfig,
        presence_callback: Callable[[CameraConfig, TagDetection], None] | None = None,
        cycle_callback: Callable[
            [CameraConfig, list[TagDetection], float, int, int, int, float], None
        ]
        | None = None,
        health_transition_callback: (
            Callable[[str, str | None, str, str | None, float], None] | None
        ) = None,
        visibility_cycle_callback: (
            Callable[
                [CameraConfig, tuple[SlotVisibilityEvidence, ...], float, float, int], None
            ]
            | None
        ) = None,
        adaptive_reference_path: Path | str | None = None,
    ) -> None:
        """Initialize worker ownership, supervision and adaptive planning."""
        self._lock = threading.RLock()
        self._config = config
        self._presence_callback = presence_callback
        self._cycle_callback = cycle_callback
        self._health_transition_callback = health_transition_callback
        self._visibility_cycle_callback = visibility_cycle_callback
        self._adaptive_reference_store = (
            AdaptiveReferenceStore(adaptive_reference_path)
            if adaptive_reference_path is not None
            else None
        )
        self._health_states: dict[str, str] = {}
        self._workers: dict[str, CameraWorker] = {}
        # Browser preview connections outlive a worker restart.  Keep their
        # counts at manager level so a camera configuration/ROI save can hand
        # them to the newly created worker instead of leaving its JPEG output
        # disabled until the user refreshes the page.
        self._preview_clients: dict[str, int] = {}
        self._preview_profile_clients: dict[str, dict[str, int]] = {}
        self._reference_rescan_status: dict[str, dict[str, Any]] = {}
        self._performance_controller = AdaptivePerformanceController(
            maximum_threads_per_camera=4,
        )
        self._last_performance_plan_at = 0.0
        self._supervisor_stop = threading.Event()
        self._supervisor_thread: threading.Thread | None = None

    @property
    def config(self) -> MonitoringConfig:
        """Return the current immutable manager configuration."""
        with self._lock:
            return self._config

    def start(self) -> None:
        """Start missing enabled workers and the singleton supervisor."""
        with self._lock:
            detector_threads = _detector_thread_allocations(self._config)
            created_workers: list[CameraWorker] = []
            for camera in self._config.cameras:
                if camera.enabled and camera.camera_id not in self._workers:
                    worker = CameraWorker(
                        camera,
                        self._presence_callback,
                        self._cycle_callback,
                        processing_failure_limit=self._config.camera_processing_failure_limit,
                        processing_retry_delay_s=self._config.camera_processing_retry_delay_s,
                        frozen_difference_threshold=(
                            self._config.camera_frozen_difference_threshold
                        ),
                        frozen_detection_enabled=self._config.camera_frozen_after_s > 0.0,
                        read_timeout_s=self._config.camera_read_timeout_s,
                        effective_detector_threads=detector_threads.get(camera.camera_id),
                        bit_match_targets=_bit_match_targets(
                            self._config, camera, self._adaptive_reference_store
                        ),
                        visibility_cycle_callback=self._visibility_cycle_callback,
                    )
                    self._workers[camera.camera_id] = worker
                    created_workers.append(worker)
                    for profile, preview_clients in self._preview_profile_clients.get(
                        camera.camera_id,
                        {},
                    ).items():
                        if preview_clients:
                            self._update_worker_preview_clients(
                                worker,
                                preview_clients,
                                profile,
                            )
            for worker in created_workers:
                worker.start()
            if self._supervisor_thread is None:
                self._supervisor_stop.clear()
                self._supervisor_thread = threading.Thread(
                    target=self._supervise,
                    name="apriltag-camera-supervisor",
                )
                self._supervisor_thread.start()
        self._apply_performance_plan()

    def replace_config(
        self, config: MonitoringConfig, *, restart_workers: bool = True
    ) -> None:
        """Apply changes; optionally retain the explicitly stopped engine state."""
        with self._lock:
            enabled_cameras = {
                camera.camera_id: camera for camera in config.cameras if camera.enabled
            }
            worker_settings_changed = (
                config.camera_processing_failure_limit
                != self._config.camera_processing_failure_limit
                or config.camera_processing_retry_delay_s
                != self._config.camera_processing_retry_delay_s
                or config.camera_frozen_difference_threshold
                != self._config.camera_frozen_difference_threshold
                or (config.camera_frozen_after_s > 0.0)
                != (self._config.camera_frozen_after_s > 0.0)
                or config.camera_read_timeout_s != self._config.camera_read_timeout_s
            )
            retained_workers = {
                camera_id: worker
                for camera_id, worker in self._workers.items()
                if (
                    not worker_settings_changed
                    and camera_id in enabled_cameras
                    and _camera_worker_settings(worker.config)
                    == _camera_worker_settings(enabled_cameras[camera_id])
                    and not (
                        enabled_cameras[camera_id].detector_mode == "bit_match"
                        and _camera_slot_view_signature(config, camera_id)
                        != _camera_slot_view_signature(self._config, camera_id)
                    )
                )
            }
            workers_to_stop = tuple(
                worker
                for camera_id, worker in self._workers.items()
                if camera_id not in retained_workers
            )
            self._workers = retained_workers
            self._config = config
            self._preview_clients = {
                camera_id: count
                for camera_id, count in self._preview_clients.items()
                if camera_id in enabled_cameras and count > 0
            }
            self._preview_profile_clients = {
                camera_id: {
                    profile: count
                    for profile, count in profiles.items()
                    if count > 0
                }
                for camera_id, profiles in self._preview_profile_clients.items()
                if camera_id in enabled_cameras
            }
        for worker in workers_to_stop:
            worker.stop()
        for worker in workers_to_stop:
            worker.join()
        if restart_workers:
            self.start()

    def update_config(self, config: MonitoringConfig) -> None:
        """Persist non-camera settings without interrupting live detection."""
        with self._lock:
            self._config = config

    def close(self) -> None:
        """Stop supervision first, then stop and join every camera worker."""
        with self._lock:
            # Serialize shutdown with the final attach/start section of a
            # concurrent worker restart.
            self._supervisor_stop.set()
            supervisor = self._supervisor_thread
        if supervisor is not None and supervisor.ident is not None:
            supervisor.join(timeout=2.0)
        with self._lock:
            workers = tuple(self._workers.values())
            self._workers = {}
            self._supervisor_thread = None
        for worker in workers:
            worker.stop()
        for worker in workers:
            worker.join()

    def status(self) -> list[dict[str, Any]]:
        """Return redacted UI/API telemetry for configured cameras."""
        with self._lock:
            monitoring_config = self._config
            config_by_id = {camera.camera_id: camera for camera in monitoring_config.cameras}
            workers = dict(self._workers)
            rescan_status = dict(self._reference_rescan_status)
        result = []
        for camera_id, camera_config in config_by_id.items():
            assigned_views = tuple(
                view
                for slot in monitoring_config.slots
                if slot.enabled
                for view in slot.views
                if view.camera_id == camera_id
            )
            commissioned_views = sum(
                view.has_bit_match_reference for view in assigned_views
            )
            pending_views = sum(
                view.commissioning_status == "PENDING_VERIFICATION"
                for view in assigned_views
            )
            worker = workers.get(camera_id)
            snapshot = (
                worker.snapshot()
                if worker is not None
                else CameraSnapshot(
                    None,
                    (),
                    None,
                    0.0,
                    "disabled",
                    None,
                )
            )
            health = self._worker_health(worker)
            performance = self._worker_performance(worker, camera_config)
            geometry = _camera_geometry_status(snapshot.detected)
            result.append(
                {
                    "id": camera_config.camera_id,
                    "label": camera_config.label,
                    "zone": camera_config.zone,
                    "enabled": camera_config.enabled,
                    "role": camera_config.role,
                    "recognition_enabled": camera_config.is_warehouse_vision,
                    "draw_detections": camera_config.draw_detections,
                    "debug_enabled": camera_config.debug_enabled,
                    "tag_ids": list(camera_config.tag_ids),
                    "configured_detection_mode": (
                        camera_config.detector_mode
                        if camera_config.is_warehouse_vision
                        else "disabled"
                    ),
                    "assigned_slot_count": len(assigned_views),
                    "commissioned_slot_count": commissioned_views,
                    "pending_verification_slot_count": pending_views,
                    "uncommissioned_slot_count": len(assigned_views) - commissioned_views,
                    "reference_rescan": {
                        "enabled": (
                            camera_config.is_warehouse_vision
                            and monitoring_config.reference_rescan_interval_s > 0.0
                        ),
                        "interval_s": monitoring_config.reference_rescan_interval_s,
                        **rescan_status.get(camera_id, {}),
                    },
                    "state": self._runtime_state(snapshot, health, monitoring_config),
                    "error": snapshot.error,
                    "fps": round(snapshot.fps, 1),
                    "source_width": snapshot.source_width,
                    "source_height": snapshot.source_height,
                    "source_resolution": (
                        f"{snapshot.source_width or camera_config.width}x"
                        f"{snapshot.source_height or camera_config.height}"
                    ),
                    "last_frame_at": snapshot.last_frame_at,
                    "last_processed_frame_at": snapshot.last_processed_frame_at,
                    "consecutive_processing_failures": snapshot.consecutive_processing_failures,
                    "reconnect_count": health.reconnect_count if health is not None else 0,
                    "capture_thread_alive": (
                        health.capture_thread_alive if health is not None else False
                    ),
                    "processing_thread_alive": (
                        health.processing_thread_alive if health is not None else False
                    ),
                    **performance,
                    "detections": list(snapshot.detected),
                    "geometry_status": geometry["status"],
                    "geometry_alert_slots": geometry["slots"],
                    "geometry_alerts": geometry["alerts"],
                    "overlay": {
                        "frame_width": snapshot.frame_width,
                        "frame_height": snapshot.frame_height,
                        "detections": list(snapshot.debug_detections),
                    },
                    "has_frame": snapshot.jpeg is not None,
                }
            )
        return result

    def _supervise(self) -> None:
        """Restart failed/stale workers without relying on a browser status poll."""
        while not self._supervisor_stop.wait(timeout=0.25):
            if time.monotonic() - self._last_performance_plan_at >= 1.0:
                self._apply_performance_plan()
            self._restart_unhealthy_workers()

    def _apply_performance_plan(self) -> None:
        """Apply one host-wide adaptive detector plan to live workers."""
        with self._lock:
            config_by_id = {camera.camera_id: camera for camera in self._config.cameras}
            workers = dict(self._workers)
        profiles: list[CameraPerformanceProfile] = []
        for camera_id, worker in workers.items():
            camera = config_by_id.get(camera_id)
            if camera is None or not camera.enabled:
                continue
            snapshot_for_worker = getattr(worker, "snapshot", None)
            performance_for_worker = getattr(worker, "performance", None)
            apply_plan = getattr(worker, "apply_performance_plan", None)
            if not (
                callable(snapshot_for_worker)
                and callable(performance_for_worker)
                and callable(apply_plan)
            ):
                continue
            snapshot = snapshot_for_worker()
            performance = performance_for_worker()
            if performance.get("detection_mode", "apriltag") != "apriltag":
                continue
            profiles.append(
                CameraPerformanceProfile(
                    camera_id=camera_id,
                    source_width=snapshot.source_width or camera.width,
                    source_height=snapshot.source_height or camera.height,
                    target_fps=(
                        max(1.0, float(performance.get("capture_fps") or camera.fps))
                        if camera.performance_mode == "auto"
                        else camera.fps
                    ),
                    roi_width_ratio=camera.detector_max_roi_width_ratio(),
                    roi_height_ratio=camera.detector_max_roi_height_ratio(),
                    roi_area_ratio=camera.detector_roi_area(),
                    current_threads=max(1, int(performance["effective_detector_threads"] or 1)),
                    current_quad_decimate=float(
                        performance["effective_quad_decimate"] or 1.0
                    ),
                    observed_detector_latency_ms=performance["detector_latency_ms"],
                    observed_minimum_tag_edge_px=performance["minimum_observed_tag_edge_px"],
                    detector_max_width=camera.detector_max_width,
                    minimum_working_tag_edge_px=camera.minimum_working_tag_edge_px,
                    manual_threads=camera.threads if camera.performance_mode == "manual" else None,
                    manual_quad_decimate=(
                        camera.quad_decimate if camera.performance_mode == "manual" else None
                    ),
                )
            )
        if not profiles:
            self._last_performance_plan_at = time.monotonic()
            return
        try:
            plan = self._performance_controller.plan(profiles)
        except (TypeError, ValueError) as exc:
            LOGGER.warning("Could not plan adaptive detector performance: %s", exc)
            return
        for decision in plan.decisions:
            worker = workers.get(decision.camera_id)
            apply_plan = getattr(worker, "apply_performance_plan", None)
            if callable(apply_plan):
                apply_plan(decision, plan)
        self._last_performance_plan_at = time.monotonic()

    def _restart_unhealthy_workers(self) -> None:
        """Restart dead/stale pipelines and publish every health transition."""
        with self._lock:
            config = self._config
            workers = dict(self._workers)
        for camera_id, worker in workers.items():
            health = self._worker_health(worker)
            if health is None:
                continue
            snapshot = worker.snapshot()
            state = self._runtime_state(snapshot, health, config)
            self._emit_health_transition(camera_id, state, snapshot.error)
            if (
                health.restart_requested
                or not health.capture_thread_alive
                or not health.processing_thread_alive
                or state in {"stale", "processing_stale"}
            ):
                self._restart_worker(camera_id, worker)

    @staticmethod
    def _runtime_state(
        snapshot: CameraSnapshot,
        health: CameraWorkerHealth | None,
        config: MonitoringConfig,
    ) -> str:
        """Derive an externally visible state without restarting a slow start."""
        state = runtime_state(
            snapshot.state,
            snapshot.last_frame_at,
            stale_after_s=config.camera_stale_after_s,
            last_content_change_at=snapshot.last_content_change_at,
            frozen_after_s=config.camera_frozen_after_s,
            last_processed_frame_at=snapshot.last_processed_frame_at,
            processing_stale_after_s=config.camera_processing_stale_after_s,
            processing_thread_alive=(
                health.processing_thread_alive if health is not None else False
            ),
        )
        if (
            state == "starting"
            and snapshot.last_frame_at is None
            and health is not None
            and health.started_at is not None
            and time.monotonic() - health.started_at >= config.camera_startup_grace_s
        ):
            return "stale"
        return state

    def _emit_health_transition(self, camera_id: str, state: str, reason: str | None) -> None:
        """Health observers must never be able to stop the supervisor."""
        with self._lock:
            old_state = self._health_states.get(camera_id)
            if old_state == state:
                return
            self._health_states[camera_id] = state
        if self._health_transition_callback is not None:
            try:
                self._health_transition_callback(
                    camera_id, old_state, state, reason, time.monotonic()
                )
            except Exception:
                LOGGER.exception("Camera health transition callback failed")

    def _restart_worker(self, camera_id: str, old_worker: CameraWorker) -> None:
        """Replace one unhealthy worker while preserving preview subscriptions."""
        old_health = self._worker_health(old_worker)
        reconnect_count = (old_health.reconnect_count if old_health is not None else 0) + 1
        with self._lock:
            if self._workers.get(camera_id) is not old_worker:
                return
            self._workers.pop(camera_id)
        old_worker.stop()
        old_worker.join()
        with self._lock:
            if self._supervisor_stop.is_set() or self._workers.get(camera_id) is not None:
                return
            config = self._config
            camera = next(
                (item for item in config.cameras if item.camera_id == camera_id),
                None,
            )
            if camera is None or not camera.enabled:
                return
            replacement = CameraWorker(
                camera,
                self._presence_callback,
                self._cycle_callback,
                processing_failure_limit=config.camera_processing_failure_limit,
                processing_retry_delay_s=config.camera_processing_retry_delay_s,
                frozen_difference_threshold=config.camera_frozen_difference_threshold,
                frozen_detection_enabled=config.camera_frozen_after_s > 0.0,
                read_timeout_s=config.camera_read_timeout_s,
                initial_reconnect_count=reconnect_count,
                effective_detector_threads=_detector_thread_allocations(config).get(camera_id),
                bit_match_targets=_bit_match_targets(
                    config, camera, self._adaptive_reference_store
                ),
                visibility_cycle_callback=self._visibility_cycle_callback,
            )
            # A stream handler can disconnect while the old worker is stopping.
            # Read the manager-owned count only when attaching the replacement.
            for profile, preview_clients in self._preview_profile_clients.get(
                camera_id,
                {},
            ).items():
                if preview_clients:
                    self._update_worker_preview_clients(
                        replacement,
                        preview_clients,
                        profile,
                    )
            self._workers[camera_id] = replacement
            # Keep attach and start atomic with respect to replace_config/close.
            replacement.start()

    @staticmethod
    def _worker_health(worker: object | None) -> CameraWorkerHealth | None:
        health = getattr(worker, "health", None)
        return health() if callable(health) else None

    @staticmethod
    def _worker_performance(worker: object | None, config: CameraConfig) -> dict[str, Any]:
        get_performance = getattr(worker, "performance", None)
        if callable(get_performance):
            return get_performance()
        return {
            "detection_mode": (
                config.detector_mode if config.is_warehouse_vision else "live"
            ),
            "capture_fps": 0.0,
            "processing_fps": 0.0,
            "detector_latency_ms": None,
            "pipeline_latency_ms": None,
            "jpeg_latency_ms": None,
            "captured_frames": 0,
            "processed_frames": 0,
            "skipped_frames": 0,
            "frame_bytes": 0,
            "recognition_pixel_format": "bgr24",
            "recognition_transport_reason": "camera_disabled",
            "recognition_transport_mib_s": 0.0,
            "preview_clients": 0,
            "configured_fps": config.fps,
            "performance_mode": config.performance_mode,
            "decode_backend": None,
            "decode_fallback_reason": None,
            "detector_backend": None,
            "effective_detector_threads": 0,
            "effective_detector_width": 0,
            "effective_detector_height": 0,
            "effective_quad_decimate": (
                1.0 if config.performance_mode == "auto" else config.quad_decimate
            ),
            "detector_scale": 0.0,
            "adaptive_state": ("disabled" if not config.enabled else "starting"),
            "adaptive_reason": ("camera_disabled" if not config.enabled else "worker_starting"),
        }

    def source_jpeg_for(self, camera_id: str) -> bytes | None:
        """Return a full-frame JPEG only for the ROI configuration screen."""
        with self._lock:
            worker = self._workers.get(camera_id)
        return worker.source_jpeg() if worker is not None else None

    def history_evidence_jpeg_for(
        self,
        camera_id: str,
        *,
        roi: tuple[float, float, float, float] | None = None,
        slot_id: str | None = None,
        tag_id: int | None = None,
        state: str | None = None,
    ) -> bytes | None:
        """Return a compact full-scene JPEG with ROI highlighted for audit events."""
        with self._lock:
            worker = self._workers.get(camera_id)
        if worker is None:
            return None
        if hasattr(worker, "history_evidence_jpeg"):
            return worker.history_evidence_jpeg(
                roi=roi,
                slot_id=slot_id,
                tag_id=tag_id,
                state=state,
                maximum_width=1280,
                quality=76,
            )
        return worker.source_jpeg(maximum_width=1280, quality=76)

    def adaptive_reference_inspection(self, *, slot_id: str | None = None) -> dict[str, object]:
        """Return only administrator-safe metadata for durable empty references."""
        store = self._adaptive_reference_store
        if store is None:
            return {"references": []}
        rows = store.inspection_rows()
        if slot_id is not None:
            rows = [row for row in rows if row["slot_id"] == slot_id]
        return {"references": rows}

    def adaptive_reference_thumbnail(self, reference_id: str, index: int) -> bytes | None:
        """Return one previously accepted canonical ROI thumbnail."""
        store = self._adaptive_reference_store
        return store.thumbnail(reference_id, index) if store is not None else None

    def rescan_camera_references(
        self,
        camera_id: str,
        *,
        confirmation_samples: int,
    ) -> tuple[ReferenceRelocation, ...]:
        """Find assigned IDs on fresh full frames and propose safe relocations.

        The method never mutates configuration. Every expected ID must appear
        exactly once, decode with Hamming 0 and remain geometrically consistent
        across all requested frames. Missing or duplicate IDs are ignored.
        """
        with self._lock:
            config = self._config
            camera = next(
                (item for item in config.cameras if item.camera_id == camera_id),
                None,
            )
            worker = self._workers.get(camera_id)
            assigned = tuple(
                (slot, view)
                for slot in config.slots
                if slot.enabled
                for view in slot.views
                if view.camera_id == camera_id
            )
        started_at = time.time()
        if (
            camera is None
            or not camera.enabled
            or not camera.is_warehouse_vision
            or worker is None
            or not assigned
        ):
            self._record_reference_rescan(camera_id, started_at, "not_applicable", 0)
            return ()

        try:
            outcome = scan_reference_relocations(
                camera,
                worker,
                assigned,
                confirmation_samples=confirmation_samples,
                detector_factory=AprilTagDetector,
                jpeg_encoder=encode_jpeg,
            )
        except Exception:
            LOGGER.exception("Camera %s automatic reference rescan failed", camera_id)
            self._record_reference_rescan(camera_id, started_at, "error", 0)
            return ()
        self._record_reference_rescan(
            camera_id,
            started_at,
            outcome.result,
            len(outcome.updates),
        )
        return outcome.updates

    def _record_reference_rescan(
        self,
        camera_id: str,
        started_at: float,
        result: str,
        update_count: int,
    ) -> None:
        """Publish low-rate calibration telemetry without exposing images."""
        with self._lock:
            self._reference_rescan_status[camera_id] = {
                "last_started_at": started_at,
                "last_completed_at": time.time(),
                "last_result": result,
                "last_update_count": max(0, int(update_count)),
            }

    def _effective_preview_profile(self, camera_id: str, profile: object) -> str:
        """Keep LIVE_MONITOR high/auto streams on the bounded 1280x15 profile."""
        normalized = normalize_preview_profile(profile)
        with self._lock:
            camera = next(
                (item for item in self._config.cameras if item.camera_id == camera_id),
                None,
            )
        if camera is not None and camera.is_live_monitor and normalized == "high":
            return "live"
        return normalized

    def snapshot_for(
        self,
        camera_id: str,
        preview_profile: str | None = None,
    ) -> CameraSnapshot | None:
        """Return the latest immutable frame state for a camera stream client."""
        effective_profile = (
            self._effective_preview_profile(camera_id, preview_profile)
            if preview_profile is not None
            else None
        )
        with self._lock:
            worker = self._workers.get(camera_id)
        return worker.snapshot(effective_profile) if worker is not None else None

    def scan_camera(
        self,
        camera_id: str,
        roi: ROIRegion | None = None,
    ) -> list[dict[str, Any]]:
        """One-shot scan: return full-frame tag geometry for ROI setup.

        Opens a temporary FFmpeg source at the camera's configured resolution,
        reads a fresh frame, and runs the detector at full quality (decimate
        1.0).  A selected ROI is cropped before detection so a manually drawn
        region can be commissioned without replacing the user's rectangle.
        """
        with self._lock:
            camera = next(
                (item for item in self._config.cameras if item.camera_id == camera_id),
                None,
            )
        if camera is None or not camera.enabled:
            return []
        detector = AprilTagDetector(
            family=camera.family,
            threads=camera.threads,
            quad_decimate=1.0,
            refine_edges=camera.refine_edges,
            minimum_decision_margin=10.0,
        )
        try:
            try:
                source = make_camera_source(
                    camera.source,
                    width=camera.width,
                    height=camera.height,
                    fps=camera.fps,
                    read_timeout_s=self._config.camera_read_timeout_s,
                    prefer_native_resolution=True,
                )
            except (OSError, RuntimeError) as exc:
                LOGGER.warning("Camera %s scan open failed: %s", camera_id, exc)
                return []
            with source:
                for _attempt in range(3):
                    frame, _at = source.read()
                    if frame is None:
                        continue
                    height, width = frame.shape[:2]
                    region = roi or FULL_FRAME_ROI
                    x0, y0, x1, y1 = region.bounds(frame.shape)
                    patch = frame[y0:y1, x0:x1]
                    packed = FramePacket(patch, time.monotonic(), 0)
                    detections = [
                        _translate_detection(detection, x0, y0)
                        for detection in detector.detect(packed)
                    ]
                    output: list[dict[str, Any]] = []
                    for det in detections:
                        pattern = get_expected_pattern(camera.family, det.tag_id)
                        output.append(
                            {
                                "tag_id": det.tag_id,
                                "family": camera.family,
                                "center": [
                                    float(det.center_px[0]) / max(1, width),
                                    float(det.center_px[1]) / max(1, height),
                                ],
                                "corners": [
                                    [float(x) / max(1, width), float(y) / max(1, height)]
                                    for x, y in det.corners_px.tolist()
                                ],
                                "expected_bits": pattern.expected_bits,
                                "total_bits": pattern.total_bits,
                                "total_width": pattern.total_width,
                                "width_at_border": pattern.width_at_border,
                                "width": width,
                                "height": height,
                                "margin": round(float(det.decision_margin), 1),
                            }
                        )
                    return output
            return []
        finally:
            _close_detector(detector)

    @staticmethod
    def _update_worker_preview_clients(
        worker: CameraWorker,
        delta: int,
        profile: str,
    ) -> None:
        """Keep legacy workers compatible with the default preview profile."""
        if profile == LEGACY_PREVIEW_PROFILE:
            worker.add_preview_client(delta)
        else:
            worker.add_preview_client(delta, profile)

    def add_preview_client(
        self,
        camera_id: str,
        delta: int,
        profile: str = LEGACY_PREVIEW_PROFILE,
    ) -> bool:
        """Update demand-driven JPEG subscribers for one configured camera."""
        profile = self._effective_preview_profile(camera_id, profile)
        with self._lock:
            worker = self._workers.get(camera_id)
            current = self._preview_clients.get(camera_id, 0)
            # During a worker restart, existing MJPEG handlers still need to
            # release their manager-owned subscription even though the worker
            # has temporarily been removed from ``_workers``.
            if worker is None and (delta >= 0 or current <= 0):
                return False
            count = max(0, current + delta)
            if count:
                self._preview_clients[camera_id] = count
            else:
                self._preview_clients.pop(camera_id, None)
            profiles = self._preview_profile_clients.setdefault(camera_id, {})
            profile_count = max(0, profiles.get(profile, 0) + delta)
            if profile_count:
                profiles[profile] = profile_count
            else:
                profiles.pop(profile, None)
            if not profiles:
                self._preview_profile_clients.pop(camera_id, None)
        if worker is not None:
            self._update_worker_preview_clients(worker, delta, profile)
        return True

