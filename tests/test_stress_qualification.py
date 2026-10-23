"""Stress and fail-closed real-time soak evidence qualification tests."""

from __future__ import annotations

from tunglam_apriltag.qualification.stress import (
    SoakPolicy,
    analyze_soak_checkpoints,
    run_accelerated_stress,
)


def _checkpoint(elapsed_s: float, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "timestamp": 1_700_000_000 + elapsed_s,
        "elapsed_s": elapsed_s,
        "evidence_valid": True,
        "monitor_errors": [],
        "process_restarts": 0,
        "service_restarts": 0,
        "crash": False,
        "oom": False,
        "memory_rss_bytes": 100_000_000,
        "memory_peak_rss_bytes": 110_000_000,
        "camera_health": {
            "active": 2,
            "healthy": 2,
            "reconnects": 0,
            "isolation_preserved": True,
            "cameras": {
                "cam-1": {
                    "enabled": True, "state": "online", "reconnect_count": 0,
                    "capture_thread_alive": True, "processing_thread_alive": True,
                },
                "cam-2": {
                    "enabled": True, "state": "online", "reconnect_count": 0,
                    "capture_thread_alive": True, "processing_thread_alive": True,
                },
            },
        },
        "required_camera_ids": ["cam-1", "cam-2"],
        "safety_counters": {"unsafe_empty_transitions": 0},
        "event_recorder": {"drops": 0, "failures": 0, "retention_failures": 0},
    }
    row.update(overrides)
    return row


def _camera(*, reconnect_count: int = 0, state: str = "online") -> dict[str, object]:
    return {
        "enabled": True,
        "state": state,
        "reconnect_count": reconnect_count,
        "capture_thread_alive": state == "online",
        "processing_thread_alive": True,
    }


def _continuous(duration_s: int, interval_s: int = 60, **last: object) -> list[dict[str, object]]:
    return [
        _checkpoint(t, **(last if t == duration_s else {}))
        for t in range(0, duration_s + 1, interval_s)
    ]


def _report(duration_s: int, rows: list[dict[str, object]], **kwargs: object):
    return analyze_soak_checkpoints(rows, SoakPolicy(duration_s, **kwargs))


def test_stable_continuous_run_passes() -> None:
    report = _report(600, _continuous(600))
    assert report["status"] == "PASS"
    assert report["continuity"]["coverage_ratio"] == 1


def test_two_points_72h_apart_and_long_gap_do_not_pass() -> None:
    report = _report(72 * 3600, [_checkpoint(0), _checkpoint(72 * 3600)])
    assert report["status"] == "FAIL"
    assert not report["gates"]["checkpoint_continuity"]
    report = _report(3600, [_checkpoint(0), _checkpoint(60), _checkpoint(600), _checkpoint(3600)])
    assert report["status"] == "FAIL"
    assert not report["gates"]["monitoring_coverage"]


def test_duplicate_timestamps_elapsed_and_coverage_inflation_are_invalid() -> None:
    duplicate_timestamp = [_checkpoint(0), _checkpoint(60), _checkpoint(60)]
    assert _report(60, duplicate_timestamp)["status"] == "INVALID"
    repeated_elapsed = _checkpoint(60)
    repeated_elapsed["elapsed_s"] = 0
    duplicate_elapsed = [_checkpoint(0), repeated_elapsed]
    assert _report(60, duplicate_elapsed)["status"] == "INVALID"

    unique = [_checkpoint(t) for t in range(0, 3601, 120)]
    inflated = []
    for index, row in enumerate(unique):
        inflated.append(row)
        if index < len(unique) - 1:
            inflated.append(dict(row))
    report = _report(3600, inflated)
    assert report["status"] == "INVALID"
    assert not report["passed"]


def test_non_finite_numeric_evidence_is_insufficient_not_an_exception() -> None:
    for field, value in (
        ("timestamp", float("nan")),
        ("timestamp", float("inf")),
        ("elapsed_s", float("nan")),
        ("memory_rss_bytes", float("inf")),
    ):
        malformed = _checkpoint(60)
        malformed[field] = value
        report = _report(60, [_checkpoint(0), malformed])
        assert report["status"] == "INSUFFICIENT"
        assert not report["passed"]


def test_missing_safety_or_interrupted_collector_is_insufficient() -> None:
    missing = _checkpoint(60)
    missing["safety_counters"] = {}
    assert _report(60, [_checkpoint(0), missing])["status"] == "INSUFFICIENT"
    bad = _checkpoint(60, evidence_valid=False, monitor_errors=["journal_read_failed"])
    assert _report(60, [_checkpoint(0), bad])["status"] == "INSUFFICIENT"


def test_restart_oom_unsafe_and_reconnect_storm_fail() -> None:
    for changed in (
        {"process_restarts": 1},
        {"oom": True},
        {"safety_counters": {"unsafe_empty_transitions": 1}},
    ):
        assert _report(600, _continuous(600, **changed))["status"] == "FAIL"
    storm = _continuous(600)
    storm[-1]["camera_health"] = {
        **storm[-1]["camera_health"],
        "cameras": {
            "cam-1": _camera(reconnect_count=2),
            "cam-2": _camera(),
        },
    }
    report = _report(600, storm, max_reconnects_per_hour=1)
    assert report["status"] == "FAIL"
    assert not report["gates"]["reconnects_within_policy"]


def test_required_camera_health_coverage_and_clock_regression() -> None:
    rows = _continuous(600)
    rows[-1]["camera_health"] = {
        **rows[-1]["camera_health"],
        "cameras": {
            "cam-1": _camera(),
            "cam-2": _camera(state="fault"),
        },
    }
    assert not _report(600, rows)["gates"]["required_camera_health_coverage"]
    report = _report(60, [_checkpoint(0), _checkpoint(60, timestamp=1)])
    assert report["status"] == "INVALID"


def test_required_camera_scope_is_stable_and_ignores_unrelated_camera_fault() -> None:
    rows = _continuous(600)
    for row in rows:
        row["camera_health"]["active"] = 3
        row["camera_health"]["cameras"]["test-camera"] = _camera(state="fault")
    assert _report(600, rows)["status"] == "PASS"

    rows[-1]["required_camera_ids"] = ["cam-1"]
    report = _report(600, rows)
    assert report["status"] == "FAIL"
    assert not report["gates"]["required_camera_health_coverage"]


def test_explicit_camera_policy_overrides_checkpoint_warehouse_scope() -> None:
    rows = _continuous(600)
    for row in rows:
        row["camera_health"]["cameras"]["cam-2"] = _camera(state="fault")
    assert _report(600, rows)["status"] == "FAIL"
    assert _report(600, rows, required_camera_ids=("cam-1",))["status"] == "PASS"


def test_recorder_retention_failure_fails_policy_gate() -> None:
    report = _report(600, _continuous(600, event_recorder={
        "drops": 0, "failures": 0, "retention_failures": 1
    }))
    assert report["status"] == "FAIL"
    assert not report["gates"]["recorder_within_policy"]


def test_accelerated_stress_has_no_unsafe_empty_and_bounded_storage(tmp_path) -> None:
    report = run_accelerated_stress(tmp_path, iterations=100, retention_records=8)
    assert report["passed"] and report["unsafe_empty_transitions"] == 0
    assert report["event_recorder"]["bounded"]
