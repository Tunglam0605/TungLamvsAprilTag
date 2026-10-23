"""Phase 6 local fault-injection qualification tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tunglam_apriltag.qualification.fault_injection import (
    SAFETY_INVARIANTS,
    run_fault_injection,
)


def test_local_fault_injection_report_covers_all_required_faults(tmp_path: Path) -> None:
    report = run_fault_injection(tmp_path).to_dict()

    assert report["passed"]
    assert report["physical_validation_required"]
    assert report["release_metrics"]["unsafe_empty_transitions"] == 0
    assert report["release_metrics"]["fault_evidence_records"] == 0
    assert {item["name"] for item in report["scenarios"]} == {
        "camera_disconnect_reconnect_health_transition",
        "stale_frame_result_rejected",
        "frozen_repeated_frame_safe_degradation",
        "rtsp_transport_failure_simulation",
        "corrupt_missing_evidence_persistence_contained",
        "event_recorder_queue_disk_failure_contained",
        "one_camera_failure_isolation",
        "connection_generation_stale_result_rejected",
        "geometry_drift_negative_evidence_no_unsafe_empty",
    }


def test_fault_scenarios_use_only_safe_post_fault_states(tmp_path: Path) -> None:
    report = run_fault_injection(tmp_path)

    assert len(SAFETY_INVARIANTS) == 4
    for scenario in report.scenarios:
        assert scenario.passed
        assert not scenario.violations
    frozen = next(item for item in report.scenarios if item.name.startswith("frozen_"))
    assert frozen.health_states == ("frozen",)
    recorder = next(item for item in report.scenarios if item.name.startswith("event_recorder"))
    assert recorder.details["writer_failures"] >= 1
    assert recorder.details["dropped_queue_full"] >= 1
    assert not recorder.details["overflow_accepted"]


def test_fault_injection_cli_reports_local_only_json(tmp_path: Path) -> None:
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "fault-injection",
            "--workdir",
            str(tmp_path),
            "--json",
        ],
        capture_output=True,
        check=True,
        cwd=Path.cwd(),
        env=environment,
        text=True,
    )

    report = json.loads(completed.stdout)
    assert report["kind"] == "local_fault_injection_qualification"
    assert report["passed"]
    assert report["physical_validation_required"]
