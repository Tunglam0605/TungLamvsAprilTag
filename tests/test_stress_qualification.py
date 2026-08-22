"""Phase 8 local stress and real-time soak evidence qualification tests."""

from __future__ import annotations

from tunglam_apriltag.qualification.stress import (
    SoakPolicy,
    analyze_soak_checkpoints,
    run_accelerated_stress,
)


def _checkpoint(elapsed_s: float, **overrides: object) -> dict[str, object]:
    checkpoint: dict[str, object] = {
        "timestamp": 1_700_000_000 + elapsed_s,
        "elapsed_s": elapsed_s,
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
        },
        "unsafe_empty": 0,
        "false_transitions": 0,
        "event_recorder": {"drops": 0, "failures": 0},
        "notes": "operator checkpoint",
    }
    checkpoint.update(overrides)
    return checkpoint


def _report(hours: float, checkpoints: list[dict[str, object]]):
    return analyze_soak_checkpoints(checkpoints, SoakPolicy(hours * 60 * 60))


def test_24h_cannot_pass_with_2359_evidence() -> None:
    report = _report(24, [_checkpoint(0), _checkpoint(23 * 3600 + 59 * 60)])
    assert report["status"] == "FAIL"
    assert not report["gates"]["duration"]


def test_24h_passes_only_with_valid_evidence() -> None:
    report = _report(24, [_checkpoint(0), _checkpoint(12 * 3600), _checkpoint(24 * 3600)])
    assert report["status"] == "PASS"
    assert report["passed"]


def test_48_and_72_hour_thresholds_are_exact() -> None:
    assert _report(48, [_checkpoint(0), _checkpoint(48 * 3600)])["passed"]
    assert _report(72, [_checkpoint(0), _checkpoint(72 * 3600)])["passed"]
    assert not _report(72, [_checkpoint(0), _checkpoint(48 * 3600)])["passed"]


def test_restart_oom_and_unsafe_transition_fail() -> None:
    duration = 24 * 3600
    for changed in (
        {"process_restarts": 1},
        {"oom": True},
        {"unsafe_empty": 1},
    ):
        report = _report(24, [_checkpoint(0), _checkpoint(duration, **changed)])
        assert report["status"] == "FAIL"


def test_monotonic_memory_growth_beyond_tolerance_fails() -> None:
    policy = SoakPolicy(24 * 3600, memory_growth_tolerance_bytes=100)
    report = analyze_soak_checkpoints(
        [
            _checkpoint(0, memory_rss_bytes=100),
            _checkpoint(12 * 3600, memory_rss_bytes=250),
            _checkpoint(24 * 3600, memory_rss_bytes=400),
        ],
        policy,
    )
    assert report["status"] == "FAIL"
    assert not report["gates"]["memory_bounded"]


def test_missing_metrics_are_insufficient_not_zero() -> None:
    missing = _checkpoint(24 * 3600)
    del missing["event_recorder"]
    report = _report(24, [_checkpoint(0), missing])
    assert report["status"] == "INSUFFICIENT"
    assert not report["passed"]


def test_clock_regression_is_invalid() -> None:
    report = _report(24, [_checkpoint(0), _checkpoint(24 * 3600, timestamp=1)])
    assert report["status"] == "INVALID"
    assert "regression" in report["reasons"][0]


def test_accelerated_stress_has_no_unsafe_empty_and_bounded_storage(tmp_path) -> None:
    report = run_accelerated_stress(tmp_path, iterations=100, retention_records=8)
    assert report["passed"]
    assert report["unsafe_empty_transitions"] == 0
    assert report["event_recorder"]["bounded"]
    assert report["event_recorder"]["retained_records"] <= 8
    assert report["event_recorder"]["queue_pressure_drops"] > 0
