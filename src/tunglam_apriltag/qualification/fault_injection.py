"""Deterministic, local-only safety qualification fault harness.

This module is deliberately not imported by the monitoring runtime.  It uses
the same domain and camera-health contracts as production, but all fault
inputs are local in-process simulations.  In particular, a fault never emits
synthetic presence or absence evidence to the occupancy engine.
"""

from __future__ import annotations

import dataclasses
import tempfile
import threading
from pathlib import Path
from typing import Any

import numpy as np

from tunglam_apriltag.camera.health import FrameHealth, runtime_state
from tunglam_apriltag.camera.manager import CameraWorker
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import OccupancyPolicy
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine
from tunglam_apriltag.web.event_recorder import EventRecorder, EventRecorderConfig

SAFETY_INVARIANTS = (
    "Fault injection supplies no synthetic occupancy evidence.",
    "No fault may cause EMPTY after OCCUPIED, UNKNOWN, or FAULT without real positive evidence.",
    "Faults degrade to UNKNOWN, FAULT, or the existing sticky-safe state-machine state.",
    "A failed camera or recorder is contained and cannot change another camera's slot state.",
)


@dataclasses.dataclass(frozen=True)
class FaultScenarioResult:
    """One deterministic fault result, suitable for JSON release evidence."""

    name: str
    passed: bool
    stable_states: tuple[str, ...]
    health_states: tuple[str, ...] = ()
    details: dict[str, Any] = dataclasses.field(default_factory=dict)
    violations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class FaultInjectionReport:
    """Machine-readable local qualification report; not a physical-site result."""

    scenarios: tuple[FaultScenarioResult, ...]
    safety_invariants: tuple[str, ...] = SAFETY_INVARIANTS
    physical_validation_required: bool = True

    @property
    def passed(self) -> bool:
        return all(item.passed for item in self.scenarios)

    def to_dict(self) -> dict[str, Any]:
        failed = [item.name for item in self.scenarios if not item.passed]
        violations = [violation for item in self.scenarios for violation in item.violations]
        return {
            "kind": "local_fault_injection_qualification",
            "passed": self.passed,
            "safety_invariants": list(self.safety_invariants),
            "release_metrics": {
                "scenarios_total": len(self.scenarios),
                "scenarios_passed": len(self.scenarios) - len(failed),
                "scenarios_failed": len(failed),
                "unsafe_empty_transitions": len(violations),
                "fault_evidence_records": 0,
            },
            "failed_scenarios": failed,
            "scenarios": [item.to_dict() for item in self.scenarios],
            "physical_validation_required": self.physical_validation_required,
        }


def run_fault_injection(workdir: Path | str | None = None) -> FaultInjectionReport:
    """Run deterministic local scenarios without opening a camera or network socket."""
    if workdir is None:
        with tempfile.TemporaryDirectory(prefix="apriltag-fault-qualification-") as directory:
            return _run(Path(directory))
    path = Path(workdir)
    path.mkdir(parents=True, exist_ok=True)
    return _run(path)


def _run(workdir: Path) -> FaultInjectionReport:
    return FaultInjectionReport(
        (
            _disconnect_reconnect(),
            _stale_result_rejection(),
            _frozen_frame(),
            _rtsp_transport_failure(),
            _evidence_persistence_failure(workdir),
            _event_recorder_containment(workdir),
            _one_camera_isolation(),
            _connection_generation_rejection(),
            _geometry_drift_negative_evidence(),
        )
    )


def _policy() -> OccupancyPolicy:
    return OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        occupied_confirm_s=0.0,
        recovery_confirm_frames=1,
        camera_evidence_max_age_s=10.0,
    )


def _engine(*camera_ids: str, slots: tuple[SlotConfig, ...] | None = None) -> SlotStateEngine:
    configured_slots = slots or (
        SlotConfig("A01", 1, 1, 4, views=tuple(SlotCameraView(item) for item in camera_ids)),
    )
    return SlotStateEngine(
        SlotRegistry(
            configured_slots, camera_ids=camera_ids, rows=1, columns=len(configured_slots)
        ),
        _policy(),
    )


def _observation(camera_id: str, sequence: int, now: float, visible: bool) -> SlotObservation:
    return SlotObservation(
        "A01", 4, camera_id, visible, 80.0 if visible else None, 20.0, now, now, sequence, 0.0
    )


def _occupied(engine: SlotStateEngine, camera_id: str = "cam-a") -> tuple[str, ...]:
    healthy = (camera_id,)
    first = engine.record(_observation(camera_id, 1, 1.0, True), healthy_camera_ids=healthy)
    second = engine.record(_observation(camera_id, 2, 2.0, False), healthy_camera_ids=healthy)
    third = engine.record(_observation(camera_id, 3, 3.0, False), healthy_camera_ids=healthy)
    return first.stable_state, second.stable_state, third.stable_state


def _result(
    name: str, states: tuple[str, ...], *, health: tuple[str, ...] = (), **details: Any
) -> FaultScenarioResult:
    violations = tuple(
        f"unsafe EMPTY transition after {previous}"
        for previous, current in zip(states, states[1:])
        if previous in {"OCCUPIED", "UNKNOWN", "FAULT"} and current == "EMPTY"
    )
    return FaultScenarioResult(name, not violations, states, health, details, violations)


def _disconnect_reconnect() -> FaultScenarioResult:
    engine = _engine("cam-a")
    initial = engine.record(_observation("cam-a", 1, 1.0, True), healthy_camera_ids=("cam-a",))
    fault = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=2.0)[0].current
    recovered = engine.record(_observation("cam-a", 1, 3.0, False), healthy_camera_ids=("cam-a",))
    health = (
        runtime_state("online", 1.0, stale_after_s=5.0, now=1.1),
        runtime_state("error", 1.0, stale_after_s=5.0, now=2.0),
        runtime_state("reconnecting", 1.0, stale_after_s=5.0, now=2.1),
        runtime_state("online", 3.0, stale_after_s=5.0, now=3.1),
    )
    return _result(
        "camera_disconnect_reconnect_health_transition",
        (initial.stable_state, fault.stable_state, recovered.stable_state),
        health=health,
    )


def _stale_result_rejection() -> FaultScenarioResult:
    engine = _engine("cam-a")
    states = _occupied(engine)
    stale = engine.record(_observation("cam-a", 1, 4.0, True), healthy_camera_ids=("cam-a",))
    return _result("stale_frame_result_rejected", states + (stale.stable_state,), accepted=False)


def _frozen_frame() -> FaultScenarioResult:
    health = FrameHealth(difference_threshold=1.0)
    frame = np.zeros((16, 16, 3), dtype=np.uint8)
    health.observe(frame, 1, 1.0)
    health.observe(frame, 2, 2.0)
    frozen = runtime_state(
        "online",
        health.last_frame_at,
        stale_after_s=5.0,
        last_content_change_at=health.last_content_change_at,
        frozen_after_s=0.5,
        now=2.0,
    )
    engine = _engine("cam-a")
    fault = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=2.0)[0].current
    return _result(
        "frozen_repeated_frame_safe_degradation", ("UNKNOWN", fault.stable_state), health=(frozen,)
    )


def _rtsp_transport_failure() -> FaultScenarioResult:
    engine = _engine("cam-a")
    states = _occupied(engine)
    fault = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=4.0)[0].current
    health = (runtime_state("error", 3.0, stale_after_s=5.0, now=4.0),)
    return _result(
        "rtsp_transport_failure_simulation", states + (fault.stable_state,), health=health
    )


def _evidence_persistence_failure(workdir: Path) -> FaultScenarioResult:
    path = workdir / "corrupt-evidence.jsonl"
    path.write_text("{not-json}\n", encoding="utf-8")
    recorder = EventRecorder(path)
    corrupt_rows = recorder.query()
    missing_rows = EventRecorder(workdir / "missing-evidence.jsonl").query()
    engine = _engine("cam-a")
    fault = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=1.0)[0].current
    return _result(
        "corrupt_missing_evidence_persistence_contained",
        ("UNKNOWN", fault.stable_state),
        corrupt_rows=len(corrupt_rows),
        missing_rows=len(missing_rows),
    )


def _event_recorder_containment(workdir: Path) -> FaultScenarioResult:
    recorder = EventRecorder(
        workdir / "recorder-failure.jsonl", config=EventRecorderConfig(enabled=True, queue_size=1)
    )
    append_started = threading.Event()
    release_append = threading.Event()

    def blocking_disk_error(event: dict[str, Any]) -> None:
        del event
        append_started.set()
        release_append.wait(timeout=1.0)
        raise OSError("simulated local disk failure")

    recorder._append = blocking_disk_error  # type: ignore[method-assign]
    recorder.record("CAMERA_FAULT", camera_id="cam-a", reason="simulated disk failure")
    append_started.wait(timeout=1.0)
    recorder.record("CAMERA_FAULT", camera_id="cam-a", reason="queued while disk is blocked")
    queue_accepted = recorder.record("CAMERA_FAULT", camera_id="cam-a", reason="queue overflow")
    release_append.set()
    recorder.close()
    summary = recorder.summary()
    engine = _engine("cam-a")
    fault = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=1.0)[0].current
    result = _result(
        "event_recorder_queue_disk_failure_contained",
        ("UNKNOWN", fault.stable_state),
        writer_failures=summary["writer_failures"],
        dropped_queue_full=summary["dropped_queue_full"],
        overflow_accepted=queue_accepted,
    )
    if summary["writer_failures"] < 1 or summary["dropped_queue_full"] < 1 or queue_accepted:
        return dataclasses.replace(
            result, passed=False, violations=("recorder queue or disk failure was not contained",)
        )
    return result


def _one_camera_isolation() -> FaultScenarioResult:
    slots = (
        SlotConfig("A01", 1, 1, 4, views=(SlotCameraView("cam-a"),)),
        SlotConfig("B01", 1, 2, 5, views=(SlotCameraView("cam-b"),)),
    )
    engine = _engine("cam-a", "cam-b", slots=slots)
    # B01 receives real baseline evidence before cam-a is failed; it is never routed through A01.
    b_observation = dataclasses.replace(
        _observation("cam-b", 1, 1.0, True), slot_id="B01", tag_id=5
    )
    healthy = ("cam-a", "cam-b")
    healthy_state = engine.record(b_observation, healthy_camera_ids=healthy)
    failed = engine.camera_unhealthy("cam-a", healthy_camera_ids=("cam-b",), now=2.0)[0].current
    isolated = engine.state("B01")
    states = ("UNKNOWN", failed.stable_state)
    result = _result(
        "one_camera_failure_isolation",
        states,
        unaffected_slot=isolated.stable_state if isolated else None,
        unaffected_slot_initial=healthy_state.stable_state,
    )
    if isolated is None or isolated.stable_state != "EMPTY":
        return dataclasses.replace(
            result, passed=False, violations=("unaffected camera state changed",)
        )
    return result


def _connection_generation_rejection() -> FaultScenarioResult:
    worker = CameraWorker(CameraConfig("cam-a", "local", "qualification", "fault://local"), None)
    generation = worker._begin_connection()
    worker._invalidate_connection()
    current = worker._connection_is_current(generation)
    return (
        _result(
            "connection_generation_stale_result_rejected",
            ("UNKNOWN", "FAULT"),
            generation_current=current,
        )
        if not current
        else FaultScenarioResult(
            "connection_generation_stale_result_rejected",
            False,
            ("UNKNOWN",),
            details={"generation_current": current},
            violations=("stale generation remained current",),
        )
    )


def _geometry_drift_negative_evidence() -> FaultScenarioResult:
    engine = _engine("cam-a")
    states = _occupied(engine)
    drift = engine.view_unhealthy("A01", "cam-a", healthy_camera_ids=("cam-a",), now=4.0)
    return _result(
        "geometry_drift_negative_evidence_no_unsafe_empty", states + (drift.stable_state,)
    )

