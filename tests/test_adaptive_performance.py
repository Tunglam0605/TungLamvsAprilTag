"""Tests for process-wide automatic detector performance planning."""

from __future__ import annotations

import pytest

from tunglam_apriltag.camera.adaptive_performance import (
    AdaptivePerformanceController,
    CameraPerformanceProfile,
)


def _profile(camera_id: str, **changes: object) -> CameraPerformanceProfile:
    values: dict[str, object] = {
        "camera_id": camera_id,
        "source_width": 1920,
        "source_height": 1080,
        "target_fps": 15,
    }
    values.update(changes)
    return CameraPerformanceProfile(**values)  # type: ignore[arg-type]


def test_allocates_shared_threads_by_camera_detector_load() -> None:
    controller = AdaptivePerformanceController(
        logical_cpu_count=8,
        maximum_threads_per_camera=4,
    )

    plan = controller.plan(
        (
            _profile("large-roi"),
            _profile("small-roi", roi_width_ratio=0.5, roi_height_ratio=0.5),
        )
    )

    assert plan.derived_thread_budget == 6
    assert plan.allocated_threads == 6
    assert plan.for_camera("large-roi").threads == 4
    assert plan.for_camera("small-roi").threads == 2


def test_manual_settings_bypass_automatic_detector_tuning() -> None:
    controller = AdaptivePerformanceController(logical_cpu_count=8)

    decision = controller.plan(
        (
            _profile(
                "manual",
                current_threads=3,
                current_quad_decimate=2.0,
                observed_detector_latency_ms=300.0,
                manual_threads=3,
                manual_quad_decimate=2.0,
            ),
        )
    ).for_camera("manual")

    assert decision.threads == 3
    assert decision.quad_decimate == 2.0
    assert decision.reason == "manual_override"


def test_small_visible_tag_prevents_extra_decimation() -> None:
    controller = AdaptivePerformanceController(logical_cpu_count=8)

    decision = controller.plan(
        (
            _profile(
                "guarded",
                current_quad_decimate=2.0,
                observed_detector_latency_ms=250.0,
                observed_minimum_tag_edge_px=18.0,
                minimum_working_tag_edge_px=14.0,
            ),
        )
    ).for_camera("guarded")

    assert decision.quad_decimate == 1.0
    assert decision.reason == "tag_edge_guard"
    assert decision.tag_edge_guard_satisfied is True


def test_high_latency_requires_consecutive_samples_before_adjusting() -> None:
    controller = AdaptivePerformanceController(
        logical_cpu_count=8,
        slow_hysteresis_samples=2,
    )
    profile = _profile(
        "slow",
        current_quad_decimate=1.0,
        observed_detector_latency_ms=200.0,
        observed_minimum_tag_edge_px=100.0,
    )

    first = controller.plan((profile,)).for_camera("slow")
    second = controller.plan((profile,)).for_camera("slow")

    assert first.quad_decimate == 1.0
    assert first.reason == "hysteresis_latency_high"
    assert second.quad_decimate == 1.5
    assert second.reason == "latency_high"


def test_load_uses_multi_roi_total_area() -> None:
    """A multi-ROI camera reports its total covered area for thread budget."""
    profile = _profile(
        "multi",
        source_width=2000,
        source_height=1000,
        target_fps=15,
        roi_width_ratio=1.0,
        roi_height_ratio=1.0,
        roi_area_ratio=0.4,  # two 0.2-area ROIs
    )
    full = _profile("full", source_width=2000, source_height=1000, target_fps=15)
    assert profile.load < full.load
    assert profile.load == pytest.approx(2000 * 1000 * 0.4 * 15)
