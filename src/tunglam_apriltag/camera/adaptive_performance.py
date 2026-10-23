"""Process-wide CPU and detector workload adaptation."""

from __future__ import annotations

import dataclasses
import math
import os
import threading
from collections.abc import Iterable

SUPPORTED_QUAD_DECIMATES = (1.0, 1.5, 2.0, 3.0, 4.0)
MAX_DETECTOR_THREADS = 32


def derive_detector_thread_budget(logical_cpu_count: int | None = None) -> int:
    """Reserve roughly one CPU quarter for I/O/WebUI and return detector capacity."""
    cpus = logical_cpu_count if logical_cpu_count is not None else os.cpu_count()
    cpus = max(1, cpus or 1)
    if cpus == 1:
        return 1
    return min(MAX_DETECTOR_THREADS, cpus - max(1, math.ceil(cpus * 0.25)))


@dataclasses.dataclass(frozen=True)
class CameraPerformanceProfile:
    """Runtime measurements and optional overrides for one camera detector."""
    camera_id: str
    source_width: int
    source_height: int
    target_fps: float
    enabled: bool = True
    roi_width_ratio: float = 1.0
    roi_height_ratio: float = 1.0
    roi_area_ratio: float | None = None
    current_threads: int = 1
    current_quad_decimate: float = 1.0
    observed_detector_latency_ms: float | None = None
    observed_minimum_tag_edge_px: float | None = None
    detector_max_width: int = 1280
    minimum_working_tag_edge_px: float = 14.0
    manual_threads: int | None = None
    manual_quad_decimate: float | None = None

    def __post_init__(self) -> None:
        """Reject invalid measurements early so the planner can assume sane inputs."""
        if not self.camera_id.strip():
            raise ValueError("camera_id must not be empty")
        if self.source_width < 1 or self.source_height < 1:
            raise ValueError("source dimensions must be positive")
        if self.target_fps <= 0 or not math.isfinite(self.target_fps):
            raise ValueError("target_fps must be positive")
        if not 0 < self.roi_width_ratio <= 1 or not 0 < self.roi_height_ratio <= 1:
            raise ValueError("ROI ratios must be in (0, 1]")
        if self.roi_area_ratio is not None and (
            self.roi_area_ratio <= 0 or not math.isfinite(self.roi_area_ratio)
        ):
            raise ValueError("roi_area_ratio must be positive and finite")
        _threads(self.current_threads)
        _decimate(self.current_quad_decimate)
        if self.manual_threads is not None:
            _threads(self.manual_threads)
        if self.manual_quad_decimate is not None:
            _decimate(self.manual_quad_decimate)
        if self.detector_max_width < 1:
            raise ValueError("detector_max_width must be positive")
        if self.minimum_working_tag_edge_px <= 0:
            raise ValueError("minimum_working_tag_edge_px must be positive")
        if self.observed_detector_latency_ms is not None and (
            self.observed_detector_latency_ms < 0
            or not math.isfinite(self.observed_detector_latency_ms)
        ):
            raise ValueError("observed detector latency must be non-negative")
        if self.observed_minimum_tag_edge_px is not None and (
            self.observed_minimum_tag_edge_px <= 0
            or not math.isfinite(self.observed_minimum_tag_edge_px)
        ):
            raise ValueError("observed tag edge must be positive")

    @property
    def roi_width_px(self) -> int:
        """Return the effective detector ROI width in source pixels."""
        return max(1, round(self.source_width * self.roi_width_ratio))

    @property
    def roi_height_px(self) -> int:
        """Return the effective detector ROI height in source pixels."""
        return max(1, round(self.source_height * self.roi_height_ratio))

    @property
    def load(self) -> float:
        """Detector workload; multi-ROI cameras use their total covered area."""
        factor = self.roi_area_ratio if self.roi_area_ratio is not None else (
            self.roi_width_ratio * self.roi_height_ratio
        )
        return self.source_width * self.source_height * factor * self.target_fps


@dataclasses.dataclass(frozen=True)
class CameraPerformanceDecision:
    """Immutable detector settings selected for one planning cycle."""
    camera_id: str
    threads: int
    quad_decimate: float
    roi_width_px: int
    roi_height_px: int
    target_latency_ms: float
    estimated_detector_latency_ms: float | None
    minimum_work_tag_edge_px: float | None
    tag_edge_guard_satisfied: bool | None
    dimension_quad_decimate: float
    threads_are_manual: bool
    decimate_is_manual: bool
    reason: str


@dataclasses.dataclass(frozen=True)
class PerformancePlan:
    """Process-wide thread budget and the decisions made for active cameras."""
    logical_cpu_count: int
    derived_thread_budget: int
    effective_thread_budget: int
    allocated_threads: int
    decisions: tuple[CameraPerformanceDecision, ...]

    def for_camera(self, camera_id: str) -> CameraPerformanceDecision:
        """Return the decision for ``camera_id`` or raise ``StopIteration``."""
        return next(item for item in self.decisions if item.camera_id == camera_id)


@dataclasses.dataclass
class _State:
    """Hysteresis counters retained between planning cycles for one camera."""
    recommended: float
    last_current: float
    slow: int = 0
    fast: int = 0


class AdaptivePerformanceController:
    """Keep one stable multi-camera plan and move decimation one safe step at a time."""

    def __init__(
        self,
        *,
        logical_cpu_count: int | None = None,
        total_thread_budget: int | None = None,
        maximum_threads_per_camera: int = 4,
        slow_hysteresis_samples: int = 2,
        fast_hysteresis_samples: int = 4,
        target_latency_utilisation: float = 0.85,
    ) -> None:
        """Configure resource limits and adaptation hysteresis thresholds."""
        cpus = logical_cpu_count if logical_cpu_count is not None else os.cpu_count()
        self.logical_cpu_count = max(1, cpus or 1)
        self.derived_thread_budget = (
            derive_detector_thread_budget(self.logical_cpu_count)
            if total_thread_budget is None
            else total_thread_budget
        )
        _threads(self.derived_thread_budget)
        _threads(maximum_threads_per_camera)
        self.maximum_threads_per_camera = maximum_threads_per_camera
        self.slow_hysteresis_samples = max(1, slow_hysteresis_samples)
        self.fast_hysteresis_samples = max(1, fast_hysteresis_samples)
        self.target_latency_utilisation = target_latency_utilisation
        self._states: dict[str, _State] = {}
        self._lock = threading.RLock()

    def plan(self, profiles: Iterable[CameraPerformanceProfile]) -> PerformancePlan:
        """Build a stable resource plan for all enabled camera profiles."""
        active = tuple(profile for profile in profiles if profile.enabled)
        ids = [profile.camera_id for profile in active]
        if len(ids) != len(set(ids)):
            raise ValueError("camera IDs must be unique")
        with self._lock:
            for stale_id in self._states.keys() - set(ids):
                self._states.pop(stale_id, None)
            allocations, effective_budget = self._allocate(active)
            decisions = tuple(
                self._decide(profile, allocations[profile.camera_id]) for profile in active
            )
        return PerformancePlan(
            self.logical_cpu_count,
            self.derived_thread_budget,
            effective_budget,
            sum(item.threads for item in decisions),
            decisions,
        )

    def _allocate(
        self, profiles: tuple[CameraPerformanceProfile, ...]
    ) -> tuple[dict[str, int], int]:
        """Allocate spare threads proportionally to each automatic camera's load."""
        manual = {
            item.camera_id: item.manual_threads
            for item in profiles
            if item.manual_threads is not None
        }
        automatic = tuple(item for item in profiles if item.manual_threads is None)
        required = sum(manual.values()) + len(automatic)
        budget = max(self.derived_thread_budget, required)
        result = dict(manual)
        for item in automatic:
            result[item.camera_id] = 1
        extras = budget - required
        if not automatic or extras <= 0:
            return result, budget
        total_load = sum(item.load for item in automatic)
        quotas = {item.camera_id: extras * item.load / total_load for item in automatic}
        caps = self.maximum_threads_per_camera - 1
        granted = {key: min(caps, math.floor(value)) for key, value in quotas.items()}
        for key, value in granted.items():
            result[key] += value
        remaining = extras - sum(granted.values())
        for item in sorted(
            automatic,
            key=lambda value: (quotas[value.camera_id] - granted[value.camera_id], value.load),
            reverse=True,
        ):
            if remaining <= 0:
                break
            if result[item.camera_id] < self.maximum_threads_per_camera:
                result[item.camera_id] += 1
                remaining -= 1
        return result, budget

    def _decide(self, profile: CameraPerformanceProfile, threads: int) -> CameraPerformanceDecision:
        """Choose decimation using latency evidence, tag size and hysteresis."""
        current = _decimate(profile.current_quad_decimate)
        dimension = _at_or_above(profile.roi_width_px / profile.detector_max_width)
        target = 1000.0 / profile.target_fps * self.target_latency_utilisation
        if profile.manual_quad_decimate is not None:
            self._states.pop(profile.camera_id, None)
            return self._decision(
                profile, threads, profile.manual_quad_decimate, target, dimension, "manual_override"
            )
        state = self._states.setdefault(profile.camera_id, _State(current, current))
        if current != state.recommended:
            if current == state.last_current:
                return self._decision(
                    profile, threads, state.recommended, target, dimension, "pending_application"
                )
            state.recommended = state.last_current = current
            state.slow = state.fast = 0
        else:
            state.last_current = current
        safe_max = self._safe_max(profile, current)
        if profile.observed_minimum_tag_edge_px is not None and current > safe_max:
            state.recommended = safe_max
            state.slow = state.fast = 0
            return self._decision(profile, threads, safe_max, target, dimension, "tag_edge_guard")
        latency = self._estimate(profile, threads, current)
        if latency is None:
            selected = min(dimension, safe_max)
            if profile.observed_minimum_tag_edge_px is not None and selected != current:
                state.recommended = selected
                return self._decision(
                    profile, threads, selected, target, dimension, "dimension_bootstrap"
                )
            return self._decision(
                profile, threads, current, target, dimension, "awaiting_runtime_evidence"
            )
        if latency > target * 1.1:
            state.fast = 0
            desired = min(
                max(dimension, _at_or_above(current * math.sqrt(latency / target))), safe_max
            )
            if desired <= current:
                state.slow = 0
                return self._decision(
                    profile, threads, current, target, dimension, "tag_edge_limited"
                )
            state.slow += 1
            if state.slow < self.slow_hysteresis_samples:
                return self._decision(
                    profile, threads, current, target, dimension, "hysteresis_latency_high"
                )
            state.slow = 0
            state.recommended = min(_next(current, 1), desired)
            return self._decision(
                profile, threads, state.recommended, target, dimension, "latency_high"
            )
        if latency < target * 0.6:
            state.slow = 0
            lower = _next(current, -1)
            projected = self._estimate(profile, threads, lower)
            if lower == current or projected is None or projected > target:
                state.fast = 0
                return self._decision(profile, threads, current, target, dimension, "steady")
            state.fast += 1
            if state.fast < self.fast_hysteresis_samples:
                return self._decision(
                    profile, threads, current, target, dimension, "hysteresis_latency_low"
                )
            state.fast = 0
            state.recommended = lower
            return self._decision(profile, threads, lower, target, dimension, "latency_low")
        state.slow = state.fast = 0
        return self._decision(profile, threads, current, target, dimension, "steady")

    @staticmethod
    def _safe_max(profile: CameraPerformanceProfile, current: float) -> float:
        """Return the highest decimation that preserves the minimum tag edge."""
        if profile.observed_minimum_tag_edge_px is None:
            return current
        return _at_or_below(
            profile.observed_minimum_tag_edge_px / profile.minimum_working_tag_edge_px
        )

    @staticmethod
    def _estimate(profile: CameraPerformanceProfile, threads: int, decimate: float) -> float | None:
        """Scale measured latency for a candidate thread/decimation setting."""
        if profile.observed_detector_latency_ms is None:
            return None
        current = _decimate(profile.current_quad_decimate)
        thread_ratio = _efficiency(profile.current_threads) / _efficiency(threads)
        return profile.observed_detector_latency_ms * (current / decimate) ** 2 * thread_ratio

    def _decision(
        self,
        profile: CameraPerformanceProfile,
        threads: int,
        decimate: float,
        target: float,
        dimension: float,
        reason: str,
    ) -> CameraPerformanceDecision:
        """Materialize one decision and its diagnostic values."""
        edge = profile.observed_minimum_tag_edge_px
        work_edge = None if edge is None else edge / decimate
        return CameraPerformanceDecision(
            profile.camera_id,
            threads,
            decimate,
            profile.roi_width_px,
            profile.roi_height_px,
            target,
            self._estimate(profile, threads, decimate),
            work_edge,
            None if work_edge is None else work_edge >= profile.minimum_working_tag_edge_px,
            dimension,
            profile.manual_threads is not None,
            profile.manual_quad_decimate is not None,
            reason,
        )


def _threads(value: int) -> int:
    """Validate and return a supported detector thread count."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_DETECTOR_THREADS
    ):
        raise ValueError("detector threads must be between 1 and 32")
    return value


def _decimate(value: float) -> float:
    """Normalize a decimation value to its canonical supported float."""
    for supported in SUPPORTED_QUAD_DECIMATES:
        if math.isclose(value, supported, rel_tol=0.0, abs_tol=1e-9):
            return supported
    raise ValueError("quad_decimate is unsupported")


def _at_or_above(value: float) -> float:
    """Round up to the nearest supported decimation factor."""
    return next((item for item in SUPPORTED_QUAD_DECIMATES if item >= value), 4.0)


def _at_or_below(value: float) -> float:
    """Round down to the nearest supported decimation factor."""
    return next((item for item in reversed(SUPPORTED_QUAD_DECIMATES) if item <= value), 1.0)


def _next(value: float, direction: int) -> float:
    """Move one step through supported factors, clamped at both ends."""
    index = SUPPORTED_QUAD_DECIMATES.index(_decimate(value))
    return SUPPORTED_QUAD_DECIMATES[
        max(0, min(len(SUPPORTED_QUAD_DECIMATES) - 1, index + direction))
    ]


def _efficiency(threads: int) -> float:
    """Approximate detector scaling while accounting for diminishing returns."""
    return 1.0 + 0.2 * math.log2(max(1, threads))

