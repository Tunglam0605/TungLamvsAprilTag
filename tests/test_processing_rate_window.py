"""Characterize the worker's per-frame processing FPS window."""

from __future__ import annotations

import pytest


def test_processing_fps_window_uses_instant_rate_until_first_window_closes() -> None:
    from tunglam_apriltag.camera.processing_rate import ProcessingFrameRateWindow

    window = ProcessingFrameRateWindow(started_at=10.0, smoothing_alpha=0.2)
    assert window.observe(10.0) == 0.0
    assert window.observe(10.5) == 4.0
    assert window.observe(11.0) == 3.0


def test_processing_fps_window_smooths_subsequent_completed_windows() -> None:
    from tunglam_apriltag.camera.processing_rate import ProcessingFrameRateWindow

    window = ProcessingFrameRateWindow(started_at=0.0, smoothing_alpha=0.2)
    assert window.observe(0.25) == 4.0
    assert window.observe(0.5) == 4.0
    assert window.observe(1.0) == 3.0
    assert window.observe(1.2) == 3.0
    assert window.observe(2.0) == pytest.approx(2.8)


def test_processing_fps_window_starts_fresh_per_worker_process_loop() -> None:
    from tunglam_apriltag.camera.processing_rate import ProcessingFrameRateWindow

    old = ProcessingFrameRateWindow(started_at=0.0, smoothing_alpha=0.2)
    old.observe(1.0)
    new = ProcessingFrameRateWindow(started_at=5.0, smoothing_alpha=0.2)
    assert new.observe(5.0) == 0.0
    assert new.observe(5.5) == 4.0
