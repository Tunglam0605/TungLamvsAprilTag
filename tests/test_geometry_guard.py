"""Geometry drift diagnostics must remain conservative and deterministic."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from tunglam_apriltag.detection.geometry_guard import GeometryGuard

FRAME_SHAPE = (1000, 1000, 3)
REFERENCE = ((0.3, 0.6), (0.6, 0.6), (0.6, 0.3), (0.3, 0.3))
ROI = (0.2, 0.2, 0.5, 0.5)


def _corners() -> np.ndarray:
    return np.asarray(REFERENCE, dtype=np.float64) * 1000.0


def _observe(guard: GeometryGuard, corners: np.ndarray, count: int = 3):
    result = None
    for _index in range(count):
        result = guard.observe(
            corners,
            FRAME_SHAPE,
            decision_margin=80.0,
            hamming=0,
        )
    return result


def test_stable_geometry_requires_clean_confirmation() -> None:
    guard = GeometryGuard(REFERENCE, ROI)

    first = _observe(guard, _corners(), 1)
    stable = _observe(guard, _corners(), 4)

    assert first.status == "UNVERIFIED"
    assert first.observed_status == "OK"
    assert stable.status == "OK"
    assert stable.center_shift_ratio == pytest.approx(0.0)
    assert stable.rotation_delta_deg == pytest.approx(0.0)
    assert stable.scale_ratio == pytest.approx(1.0)
    assert stable.roi_coverage_ratio == pytest.approx(1.0)


def test_large_translation_is_confirmed_as_changed() -> None:
    guard = GeometryGuard(REFERENCE, ROI)
    _observe(guard, _corners(), 5)
    moved = _corners() + np.asarray([110.0, 0.0])

    transient = _observe(guard, moved, 1)
    changed = _observe(guard, moved, 2)

    assert transient.status == "OK"
    assert transient.observed_status == "CHANGED"
    assert changed.status == "CHANGED"
    assert changed.reason in {"center_shift", "outside_roi"}


def test_rotation_and_scale_are_measured_independently() -> None:
    guard = GeometryGuard(REFERENCE, ROI)
    corners = _corners()
    center = np.mean(corners, axis=0)
    transform = cv2.getRotationMatrix2D(tuple(center), 12.0, 1.25)
    changed = cv2.transform(corners[None, :, :].astype(np.float32), transform)[0]

    result = _observe(guard, changed)

    assert result.status == "CHANGED"
    assert result.rotation_delta_deg == pytest.approx(12.0, abs=0.2)
    assert result.scale_ratio == pytest.approx(1.25, abs=0.02)


def test_missing_geometry_never_claims_a_physical_change() -> None:
    guard = GeometryGuard(REFERENCE, ROI)

    results = [guard.observe_missing() for _index in range(3)]

    assert results[-1].status == "UNVERIFIABLE"
    assert results[-1].observed_status == "UNVERIFIABLE"
    assert not results[-1].verified
    assert results[-1].reason == "tag_not_verified"


def test_one_normal_sample_does_not_clear_confirmed_alarm() -> None:
    guard = GeometryGuard(REFERENCE, ROI)
    _observe(guard, _corners(), 5)
    _observe(guard, _corners() + np.asarray([110.0, 0.0]), 3)

    result = _observe(guard, _corners(), 1)

    assert result.status == "CHANGED"
    assert result.observed_status == "OK"


def test_confirmed_change_remains_a_missing_evidence_guard_when_tag_disappears() -> None:
    guard = GeometryGuard(REFERENCE, ROI)
    _observe(guard, _corners(), 5)
    changed = _observe(guard, _corners() + np.asarray([110.0, 0.0]), 3)
    missing = [guard.observe_missing() for _index in range(4)][-1]

    assert changed.status == "CHANGED"
    assert missing.status == "UNVERIFIABLE"
    assert missing.last_verified_status == "CHANGED"
    assert missing.blocks_missing_evidence
