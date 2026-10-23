"""Local deterministic stress and evidence-only real-time soak qualification.

Nothing in this module opens RTSP connections, starts services, or changes the
monitoring runtime.  ``run_accelerated_stress`` is deliberately synthetic and
fast; ``analyze_soak_checkpoints`` only evaluates timestamped operator/system
evidence and can never turn a short run into a 24/48/72-hour pass.
"""

from __future__ import annotations

import dataclasses
import json
import math
import tempfile
import threading
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import OccupancyPolicy
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine
from tunglam_apriltag.web.event_recorder import EventRecorder, EventRecorderConfig

HOUR_S = 60 * 60
DEFAULT_MEMORY_GROWTH_TOLERANCE_BYTES = 64 * 1024 * 1024
SOAK_REPORT_SCHEMA_VERSION = 1
SOAK_ANALYZER_VERSION = 1
OFFICIAL_SOAK_POLICY_VERSION = 1
OFFICIAL_SOAK_POLICY_ID = "warehouse_official_soak_v1"
OFFICIAL_SOAK_HOURS = (24, 48, 72)
OFFICIAL_EXPECTED_INTERVAL_S = 60.0
OFFICIAL_MAX_CHECKPOINT_GAP_FACTOR = 3.0
OFFICIAL_MIN_MONITORING_COVERAGE_RATIO = 0.90
OFFICIAL_MAX_RECONNECTS_PER_HOUR = 2.0


@dataclasses.dataclass(frozen=True)
class SoakPolicy:
    """Explicit acceptance policy for one real-time soak evidence review."""

    target_duration_s: float
    memory_growth_tolerance_bytes: int = DEFAULT_MEMORY_GROWTH_TOLERANCE_BYTES
    max_recorder_drops: int = 0
    max_recorder_failures: int = 0
    max_recorder_retention_failures: int = 0
    expected_interval_s: float = 60.0
    max_checkpoint_gap_factor: float = 3.0
    min_monitoring_coverage_ratio: float = 0.90
    min_checkpoint_count: int = 2
    max_reconnects_per_hour: float = 2.0
    required_camera_ids: tuple[str, ...] | None = None
    policy_id: str = "custom_diagnostic"
    policy_version: int = 1

    def __post_init__(self) -> None:
        if self.target_duration_s <= 0:
            raise ValueError("target_duration_s must be positive")
        if self.memory_growth_tolerance_bytes < 0:
            raise ValueError("memory_growth_tolerance_bytes must not be negative")
        if min(
            self.max_recorder_drops,
            self.max_recorder_failures,
            self.max_recorder_retention_failures,
        ) < 0:
            raise ValueError("recorder limits must not be negative")
        if self.expected_interval_s <= 0 or self.max_checkpoint_gap_factor < 1:
            raise ValueError("checkpoint interval and gap factor must be positive")
        if not 0 < self.min_monitoring_coverage_ratio <= 1 or self.min_checkpoint_count < 2:
            raise ValueError("invalid monitoring coverage policy")
        if self.max_reconnects_per_hour < 0:
            raise ValueError("max_reconnects_per_hour must not be negative")
        if self.required_camera_ids is not None and (
            not self.required_camera_ids
            or any(
                not isinstance(camera_id, str) or not camera_id
                for camera_id in self.required_camera_ids
            )
            or len(self.required_camera_ids) != len(set(self.required_camera_ids))
        ):
            raise ValueError("required_camera_ids must contain unique non-empty IDs")
        if not isinstance(self.policy_id, str) or not self.policy_id:
            raise ValueError("policy_id must be a non-empty string")
        if not isinstance(self.policy_version, int) or isinstance(self.policy_version, bool):
            raise ValueError("policy_version must be an integer")


def official_soak_policy(
    hours: int, *, required_camera_ids: tuple[str, ...] | None = None
) -> SoakPolicy:
    """Return the immutable release-qualification policy for 24/48/72-hour soaks."""
    if hours not in OFFICIAL_SOAK_HOURS:
        raise ValueError("official soak hours must be 24, 48, or 72")
    return SoakPolicy(
        target_duration_s=float(hours * HOUR_S),
        memory_growth_tolerance_bytes=DEFAULT_MEMORY_GROWTH_TOLERANCE_BYTES,
        max_recorder_drops=0,
        max_recorder_failures=0,
        max_recorder_retention_failures=0,
        expected_interval_s=OFFICIAL_EXPECTED_INTERVAL_S,
        max_checkpoint_gap_factor=OFFICIAL_MAX_CHECKPOINT_GAP_FACTOR,
        min_monitoring_coverage_ratio=OFFICIAL_MIN_MONITORING_COVERAGE_RATIO,
        min_checkpoint_count=2,
        max_reconnects_per_hour=OFFICIAL_MAX_RECONNECTS_PER_HOUR,
        required_camera_ids=required_camera_ids,
        policy_id=OFFICIAL_SOAK_POLICY_ID,
        policy_version=OFFICIAL_SOAK_POLICY_VERSION,
    )


def _number(value: Any) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


def _timestamp(value: Any) -> float | None:
    numeric = _number(value)
    if numeric is not None:
        return numeric
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return None
            return parsed.astimezone(timezone.utc).timestamp()
        except ValueError:
            return None
    return None


def _value(mapping: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in mapping:
            return mapping[name]
    return None


def _counter(mapping: dict[str, Any], *names: str) -> int | None:
    value = _number(_value(mapping, *names))
    return int(value) if value is not None and value >= 0 and value.is_integer() else None


def _checkpoint(checkpoint: Any, index: int) -> tuple[dict[str, Any] | None, list[str]]:
    """Normalize one documented checkpoint without filling in absent metrics."""
    if not isinstance(checkpoint, dict):
        return None, [f"checkpoint {index} is not an object"]
    errors: list[str] = []
    if checkpoint.get("evidence_valid") is not True:
        errors.append(f"checkpoint {index} evidence_valid is not true")
    monitor_errors = checkpoint.get("monitor_errors")
    if not isinstance(monitor_errors, list) or any(
        not isinstance(error, str) or not error for error in monitor_errors
    ):
        errors.append(f"checkpoint {index} missing/invalid monitor_errors")
    elif monitor_errors:
        errors.append(f"checkpoint {index} has monitor_errors")
    timestamp = _timestamp(checkpoint.get("timestamp"))
    elapsed = _number(checkpoint.get("elapsed_s"))
    if timestamp is None:
        errors.append(f"checkpoint {index} missing/invalid timestamp")
    if elapsed is None or elapsed < 0:
        errors.append(f"checkpoint {index} missing/invalid elapsed_s")
    process_restarts = _counter(checkpoint, "process_restarts", "process_restart_count")
    service_restarts = _counter(checkpoint, "service_restarts", "service_restart_count")
    if process_restarts is None:
        errors.append(f"checkpoint {index} missing process_restarts")
    if service_restarts is None:
        errors.append(f"checkpoint {index} missing service_restarts")
    crash = _value(checkpoint, "crash", "crash_detected")
    oom = _value(checkpoint, "oom", "oom_detected")
    if not isinstance(crash, bool):
        errors.append(f"checkpoint {index} missing crash flag")
    if not isinstance(oom, bool):
        errors.append(f"checkpoint {index} missing oom flag")
    memory = checkpoint.get("memory")
    memory = memory if isinstance(memory, dict) else {}
    rss = _number(
        _value(checkpoint, "memory_rss_bytes", "memory_rss", "rss_bytes")
        if _value(checkpoint, "memory_rss_bytes", "memory_rss", "rss_bytes") is not None
        else _value(memory, "rss_bytes", "rss", "current_bytes", "current")
    )
    peak = _number(
        _value(checkpoint, "memory_peak_rss_bytes", "memory_peak", "peak_rss_bytes")
        if _value(checkpoint, "memory_peak_rss_bytes", "memory_peak", "peak_rss_bytes") is not None
        else _value(memory, "peak_rss_bytes", "peak_bytes", "peak")
    )
    if rss is None or rss < 0:
        errors.append(f"checkpoint {index} missing/invalid memory RSS")
    if peak is None or peak < 0:
        errors.append(f"checkpoint {index} missing/invalid memory peak")
    camera = checkpoint.get("camera_health", checkpoint.get("cameras"))
    if not isinstance(camera, dict):
        errors.append(f"checkpoint {index} missing camera_health")
        camera = {}
    active = _counter(camera, "active", "active_cameras")
    healthy = _counter(camera, "healthy", "healthy_cameras")
    reconnects = _counter(camera, "reconnects", "reconnect_count")
    isolated = _value(camera, "isolation_preserved", "healthy_camera_isolation_preserved")
    if active is None or healthy is None or reconnects is None:
        errors.append(f"checkpoint {index} missing active/healthy/reconnect camera metrics")
    if not isinstance(isolated, bool):
        errors.append(f"checkpoint {index} missing camera isolation flag")
    camera_rows = camera.get("cameras")
    parsed_cameras: dict[str, dict[str, int | bool | str]] = {}
    if not isinstance(camera_rows, dict):
        errors.append(f"checkpoint {index} missing per-camera health coverage")
    else:
        for camera_id, health in camera_rows.items():
            if not isinstance(camera_id, str) or not isinstance(health, dict):
                errors.append(f"checkpoint {index} invalid per-camera health")
                continue
            reconnect = _counter(health, "reconnect_count")
            enabled = health.get("enabled")
            state = health.get("state")
            capture_alive = health.get("capture_thread_alive")
            processing_alive = health.get("processing_thread_alive")
            if (
                reconnect is None
                or not isinstance(enabled, bool)
                or not isinstance(state, str)
                or not state
                or not isinstance(capture_alive, bool)
                or not isinstance(processing_alive, bool)
            ):
                errors.append(f"checkpoint {index} invalid camera {camera_id} health")
            else:
                parsed_cameras[camera_id] = {
                    "reconnect_count": reconnect,
                    "enabled": enabled,
                    "state": state,
                    "capture_thread_alive": capture_alive,
                    "processing_thread_alive": processing_alive,
                }
    required_camera_ids = checkpoint.get("required_camera_ids")
    if (
        not isinstance(required_camera_ids, list)
        or not required_camera_ids
        or any(
            not isinstance(camera_id, str) or not camera_id or camera_id not in parsed_cameras
            for camera_id in required_camera_ids
        )
        or len(required_camera_ids) != len(set(required_camera_ids))
    ):
        errors.append(f"checkpoint {index} missing/invalid required_camera_ids")
    recorder = checkpoint.get("event_recorder")
    if not isinstance(recorder, dict):
        errors.append(f"checkpoint {index} missing event_recorder")
        recorder = {}
    drops = _counter(recorder, "drops", "dropped_queue_full")
    failures = _counter(recorder, "failures", "writer_failures")
    retention_failures = _counter(recorder, "retention_failures")
    if drops is None or failures is None or retention_failures is None:
        errors.append(f"checkpoint {index} missing recorder drops/failures/retention_failures")
    safety = checkpoint.get("safety_counters")
    if not isinstance(safety, dict):
        errors.append(f"checkpoint {index} missing required safety counters")
        safety = {}
    unsafe = _counter(safety, "unsafe_empty_transitions")
    if unsafe is None:
        errors.append(f"checkpoint {index} missing/invalid required safety counters")
    if errors:
        return None, errors
    return {
        "timestamp": timestamp,
        "elapsed_s": elapsed,
        "process_restarts": process_restarts,
        "service_restarts": service_restarts,
        "crash": crash,
        "oom": oom,
        "memory_rss_bytes": rss,
        "memory_peak_rss_bytes": peak,
        "camera_active": active,
        "camera_healthy": healthy,
        "camera_reconnects": reconnects,
        "camera_isolation_preserved": isolated,
        "required_camera_ids": tuple(required_camera_ids),
        "camera_rows": parsed_cameras,
        "recorder_drops": drops,
        "recorder_failures": failures,
        "recorder_retention_failures": retention_failures,
        "unsafe_empty": unsafe,
    }, []


def analyze_soak_checkpoints(
    checkpoints: Iterable[dict[str, Any]], policy: SoakPolicy
) -> dict[str, Any]:
    """Evaluate real-time evidence; never infer absent metrics or elapsed time."""
    raw = list(checkpoints)
    normalized: list[dict[str, Any]] = []
    insufficient: list[str] = []
    for index, item in enumerate(raw):
        parsed, errors = _checkpoint(item, index)
        insufficient.extend(errors)
        if parsed is not None:
            normalized.append(parsed)
    if len(raw) < policy.min_checkpoint_count:
        insufficient.append("at least two checkpoints are required")
    invalid: list[str] = []
    if normalized and len(normalized) == len(raw):
        for earlier, later in zip(normalized, normalized[1:]):
            if later["timestamp"] <= earlier["timestamp"]:
                invalid.append("wall-clock timestamps must be strictly increasing")
            if later["elapsed_s"] <= earlier["elapsed_s"]:
                invalid.append("elapsed_s values must be strictly increasing")
    gates: dict[str, bool | None] = {}
    observed_duration = None
    continuity: dict[str, Any] = {
        "expected_interval_s": policy.expected_interval_s,
        "max_checkpoint_gap_s": policy.expected_interval_s * policy.max_checkpoint_gap_factor,
        "checkpoint_count": len(raw),
        "max_checkpoint_gap_s_observed": None,
        "coverage_ratio": None,
        "expected_checkpoint_count": None,
    }
    if not insufficient and not invalid:
        gates["evidence_valid"] = True
        timestamp_span = normalized[-1]["timestamp"] - normalized[0]["timestamp"]
        elapsed_span = normalized[-1]["elapsed_s"] - normalized[0]["elapsed_s"]
        observed_duration = min(timestamp_span, elapsed_span)
        gaps = [
            later["timestamp"] - earlier["timestamp"]
            for earlier, later in zip(normalized, normalized[1:])
        ]
        max_gap = max(gaps) if gaps else 0.0
        expected_count = int(observed_duration // policy.expected_interval_s) + 1
        unique_checkpoint_count = len(
            {(item["timestamp"], item["elapsed_s"]) for item in normalized}
        )
        coverage = unique_checkpoint_count / expected_count if expected_count else 0.0
        continuity.update(
            {
                "max_checkpoint_gap_s_observed": max_gap,
                "coverage_ratio": coverage,
                "expected_checkpoint_count": expected_count,
                "unique_checkpoint_count": unique_checkpoint_count,
            }
        )
        gates["duration"] = observed_duration >= policy.target_duration_s
        gates["checkpoint_continuity"] = max_gap <= continuity["max_checkpoint_gap_s"]
        gates["monitoring_coverage"] = (
            unique_checkpoint_count >= policy.min_checkpoint_count
            and coverage >= policy.min_monitoring_coverage_ratio
        )
        gates["no_restarts_crash_or_oom"] = all(
            not item["process_restarts"]
            and not item["service_restarts"]
            and not item["crash"]
            and not item["oom"]
            for item in normalized
        )
        gates["no_unsafe_transitions"] = all(item["unsafe_empty"] == 0 for item in normalized)
        rss = [item["memory_rss_bytes"] for item in normalized]
        growth = max(rss) - rss[0]
        monotonic = all(later >= earlier for earlier, later in zip(rss, rss[1:]))
        gates["memory_bounded"] = not (monotonic and growth > policy.memory_growth_tolerance_bytes)
        gates["recorder_within_policy"] = all(
            item["recorder_drops"] <= policy.max_recorder_drops
            and item["recorder_failures"] <= policy.max_recorder_failures
            and item["recorder_retention_failures"] <= policy.max_recorder_retention_failures
            for item in normalized
        )
        checkpoint_required_ids = set(normalized[0]["required_camera_ids"])
        required_set_stable = all(
            set(item["required_camera_ids"]) == checkpoint_required_ids for item in normalized
        )
        required_ids = (
            set(policy.required_camera_ids)
            if policy.required_camera_ids is not None
            else checkpoint_required_ids
        )
        camera_coverage = required_set_stable and all(
            required_ids.issubset(item["camera_rows"]) for item in normalized
        )
        camera_healthy = camera_coverage and all(
            all(
                item["camera_rows"][camera_id]["enabled"]
                and item["camera_rows"][camera_id]["state"] == "online"
                and item["camera_rows"][camera_id]["capture_thread_alive"]
                and item["camera_rows"][camera_id]["processing_thread_alive"]
                for camera_id in required_ids
            )
            for item in normalized
        )
        reconnect_deltas: dict[str, int] = {}
        reconnect_regression = False
        if camera_coverage:
            for camera_id in required_ids:
                counts = [item["camera_rows"][camera_id]["reconnect_count"] for item in normalized]
                if any(later < earlier for earlier, later in zip(counts, counts[1:])):
                    reconnect_regression = True
                reconnect_deltas[camera_id] = counts[-1] - counts[0]
            reconnect_total = sum(reconnect_deltas.values())
            reconnect_rate = (
                reconnect_total * HOUR_S / observed_duration if observed_duration > 0 else None
            )
        else:
            reconnect_total = None
            reconnect_rate = None
        gates["required_camera_health_coverage"] = camera_coverage and camera_healthy
        gates["reconnects_within_policy"] = (
            camera_coverage
            and not reconnect_regression
            and reconnect_rate is not None
            and reconnect_rate <= policy.max_reconnects_per_hour
        )
    else:
        required_ids = set()
        reconnect_deltas = {}
        reconnect_total = None
        reconnect_rate = None
    status = "PASS"
    reasons: list[str] = []
    if insufficient:
        status = "INSUFFICIENT"
        reasons = insufficient
    elif invalid:
        status = "INVALID"
        reasons = invalid
    else:
        failed = [name for name, passed in gates.items() if not passed]
        if failed:
            status = "FAIL"
            reasons = failed
    memory = {}
    if normalized:
        values = [item["memory_rss_bytes"] for item in normalized]
        memory = {
            "rss_first": values[0],
            "rss_last": values[-1],
            "rss_peak": max(values),
            "growth": max(values) - values[0],
        }
    return {
        "schema_version": SOAK_REPORT_SCHEMA_VERSION,
        "kind": "real_time_soak_analysis",
        "analyzer_version": SOAK_ANALYZER_VERSION,
        "mode": "real-time-soak-evidence-analyzer",
        "passed": status == "PASS",
        "status": status,
        "target_duration_s": policy.target_duration_s,
        "policy": {
            "memory_growth_tolerance_bytes": policy.memory_growth_tolerance_bytes,
            "max_recorder_drops": policy.max_recorder_drops,
            "max_recorder_failures": policy.max_recorder_failures,
            "max_recorder_retention_failures": policy.max_recorder_retention_failures,
            "expected_interval_s": policy.expected_interval_s,
            "max_checkpoint_gap_factor": policy.max_checkpoint_gap_factor,
            "min_monitoring_coverage_ratio": policy.min_monitoring_coverage_ratio,
            "min_checkpoint_count": policy.min_checkpoint_count,
            "max_reconnects_per_hour": policy.max_reconnects_per_hour,
            "required_camera_ids": sorted(policy.required_camera_ids)
            if policy.required_camera_ids
            else None,
            "policy_id": policy.policy_id,
            "policy_version": policy.policy_version,
        },
        "checkpoint_count": len(raw),
        "observed_duration_s": observed_duration,
        "gates": gates,
        "continuity": continuity,
        "reconnects": {
            "required_camera_ids": sorted(required_ids),
            "deltas": reconnect_deltas,
            "total": reconnect_total,
            "rate_per_hour": reconnect_rate,
        },
        "required_camera_ids": sorted(required_ids),
        "safety_counters": {
            "unsafe_empty_transitions_max": (
                max(item["unsafe_empty"] for item in normalized) if normalized else None
            )
        },
        "restart_summary": {
            "process_restarts_max": (
                max(item["process_restarts"] for item in normalized) if normalized else None
            ),
            "service_restarts_max": (
                max(item["service_restarts"] for item in normalized) if normalized else None
            ),
            "crash_detected": any(item["crash"] for item in normalized),
            "oom_detected": any(item["oom"] for item in normalized),
        },
        "recorder_summary": {
            "drops_max": max((item["recorder_drops"] for item in normalized), default=None),
            "writer_failures_max": max(
                (item["recorder_failures"] for item in normalized), default=None
            ),
            "retention_failures_max": max(
                (item["recorder_retention_failures"] for item in normalized), default=None
            ),
        },
        "memory": memory,
        "reasons": reasons,
        "qualification_claim": (
            "PASS is evidence-based only; this report does not claim a duration "
            "that was not observed."
        ),
    }


def parse_checkpoints(text: str) -> list[dict[str, Any]]:
    """Parse JSON/JSONL checkpoint bytes while retaining malformed rows as evidence gaps."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = []
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                payload.append(json.loads(line))
            except json.JSONDecodeError:
                # Preserve the gap so the analyzer reports insufficient evidence.
                payload.append({"invalid_checkpoint": True})
    return payload if isinstance(payload, list) else [payload]


def read_checkpoints(path: Path | str) -> list[dict[str, Any]]:
    """Read a JSON array or JSONL checkpoint file, retaining malformed rows as evidence gaps."""
    return parse_checkpoints(Path(path).read_text(encoding="utf-8"))


def _stress_engine() -> SlotStateEngine:
    registry = SlotRegistry(
        (SlotConfig("A01", 1, 1, 4, views=(SlotCameraView("synthetic-cam"),)),),
        camera_ids=("synthetic-cam",),
        rows=1,
        columns=1,
    )
    return SlotStateEngine(
        registry,
        OccupancyPolicy(
            empty_confirm_frames=2,
            visible_window_frames=2,
            minimum_visible_votes=2,
            occupied_confirm_s=0.0,
            recovery_confirm_frames=2,
            camera_evidence_max_age_s=10.0,
        ),
    )


def run_accelerated_stress(
    workdir: Path | str | None = None, *, iterations: int = 1_000, retention_records: int = 32
) -> dict[str, Any]:
    """Run fast deterministic FSM, recovery, recorder-pressure, and retention checks."""
    if iterations < 20:
        raise ValueError("iterations must be at least 20")
    if retention_records < 1:
        raise ValueError("retention_records must be positive")
    if workdir is None:
        with tempfile.TemporaryDirectory(prefix="apriltag-accelerated-stress-") as directory:
            return _run_accelerated(Path(directory), iterations, retention_records)
    target = Path(workdir)
    target.mkdir(parents=True, exist_ok=True)
    return _run_accelerated(target, iterations, retention_records)


def _run_accelerated(workdir: Path, iterations: int, retention_records: int) -> dict[str, Any]:
    engine = _stress_engine()
    sequence = 0
    unsafe_empty = 0
    transitions = 0
    previous = "UNKNOWN"
    now = 0.0
    for index in range(iterations):
        # Churn visible/missing cycles, with deterministic camera fault/recovery.
        visible = False
        if index % 37 == 0:
            state = engine.camera_unhealthy("synthetic-cam", healthy_camera_ids=(), now=now)[
                0
            ].current
        else:
            sequence += 1
            visible = index % 6 in (0, 1, 4, 5)
            state = engine.record(
                SlotObservation(
                    "A01",
                    4,
                    "synthetic-cam",
                    visible,
                    80.0 if visible else None,
                    0.0,
                    now,
                    now,
                    sequence,
                    0.0,
                ),
                healthy_camera_ids=("synthetic-cam",),
            )
        if (
            previous in {"OCCUPIED", "UNKNOWN", "FAULT"}
            and state.stable_state == "EMPTY"
            and not visible
        ):
            # Empty without current positive evidence would violate the invariant.
            unsafe_empty += 1
        if state.stable_state != previous:
            transitions += 1
        previous = state.stable_state
        now += 0.01
    path = workdir / "accelerated-events.jsonl"
    recorder = EventRecorder(
        path,
        config=EventRecorderConfig(
            enabled=True,
            queue_size=512,
            max_records=retention_records,
            max_bytes=1_000_000,
            shutdown_timeout_s=5.0,
        ),
    )
    for index in range(iterations):
        recorder.record(
            "SLOT_STATE_TRANSITION",
            slot_id="A01",
            previous_state="UNKNOWN",
            current_state="OCCUPIED",
        )
    recorder.close()
    retained = len(recorder.query(limit=iterations + 1))
    pressure = EventRecorder(
        workdir / "pressure-events.jsonl",
        config=EventRecorderConfig(enabled=True, queue_size=1, shutdown_timeout_s=2.0),
    )
    started, release = threading.Event(), threading.Event()

    def blocked_append(event: dict[str, Any]) -> None:
        del event
        started.set()
        release.wait(timeout=1.0)

    pressure._append = blocked_append  # type: ignore[method-assign]
    pressure.record("CAMERA_FAULT", camera_id="synthetic-cam")
    started.wait(timeout=1.0)
    pressure.record("CAMERA_FAULT", camera_id="synthetic-cam")
    pressure.record("CAMERA_FAULT", camera_id="synthetic-cam")
    release.set()
    pressure.close()
    pressure_summary = pressure.summary()
    bounded = retained <= retention_records
    report = {
        "kind": "accelerated_deterministic_stress",
        "mode": "accelerated-deterministic-stress",
        "passed": unsafe_empty == 0 and bounded and pressure_summary["dropped_queue_full"] > 0,
        "iterations": iterations,
        "fsm_transitions": transitions,
        "unsafe_empty_transitions": unsafe_empty,
        "event_recorder": {
            "retained_records": retained,
            "retention_limit": retention_records,
            "bounded": bounded,
            "queue_pressure_drops": pressure_summary["dropped_queue_full"],
        },
        "local_only": True,
        "physical_qualification_required": True,
    }
    return report

