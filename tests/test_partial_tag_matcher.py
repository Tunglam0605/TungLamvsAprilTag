"""Deterministic codeword and partial-visibility matcher tests."""

from __future__ import annotations

import dataclasses

import cv2
import numpy as np
import pytest

from tunglam_apriltag.detection import partial_tag_matcher as partial_matcher_module
from tunglam_apriltag.detection.families import TAG_FAMILIES
from tunglam_apriltag.detection.geometry_guard import GeometryAssessment
from tunglam_apriltag.detection.partial_tag_matcher import (
    AdaptiveEmptyReferenceSnapshot,
    CellReading,
    PartialTagMatcher,
    SlotVisibilityEvidence,
    TagVisibilityResult,
    _matched_bits_are_visible,
)
from tunglam_apriltag.detection.tag_reference import get_expected_pattern


def _clean_fixture() -> tuple[np.ndarray, PartialTagMatcher, tuple[int, int, int, int]]:
    pattern = get_expected_pattern("tagStandard41h12", 17)
    cell = 24
    tag_size = pattern.total_width * cell
    tag = np.full((tag_size, tag_size), 255, dtype=np.uint8)
    minimum = pattern.minimum_coordinate
    for bit, (bit_x, bit_y) in zip(pattern.expected_bits, pattern.bit_coordinates):
        x0 = (bit_x - minimum) * cell
        y0 = (bit_y - minimum) * cell
        tag[y0 : y0 + cell, x0 : x0 + cell] = 255 if bit == "1" else 0

    frame = np.full((360, 360), 127, dtype=np.uint8)
    left = top = 72
    frame[top : top + tag_size, left : left + tag_size] = tag
    offset = -minimum * cell
    border = pattern.width_at_border * cell
    corners = (
        ((left + offset) / 360, (top + offset + border) / 360),
        ((left + offset + border) / 360, (top + offset + border) / 360),
        ((left + offset + border) / 360, (top + offset) / 360),
        ((left + offset) / 360, (top + offset) / 360),
    )
    return frame, PartialTagMatcher(pattern, corners, visible_threshold=0.5), (
        left,
        top,
        tag_size,
        cell,
    )


def _erase(frame: np.ndarray, box: tuple[int, int, int, int], value: int = 127) -> np.ndarray:
    result = frame.copy()
    x0, y0, x1, y1 = box
    result[y0:y1, x0:x1] = value
    return result


def test_expected_pattern_comes_from_family_codeword_metadata() -> None:
    pattern = get_expected_pattern("tagStandard41h12", 17)

    assert pattern.tag_id == 17
    assert pattern.total_bits == 41
    assert len(pattern.bit_coordinates) == 41
    assert pattern.total_width == 9
    assert pattern.width_at_border == 5
    assert set(pattern.expected_bits) == {"0", "1"}
    assert set(pattern.expected_cells) == {"BLACK", "WHITE"}
    assert any(x < 0 or y < 0 for x, y in pattern.bit_coordinates)
    assert get_expected_pattern("tagStandard41h12", 17) is pattern


@pytest.mark.parametrize("family", [item.name for item in TAG_FAMILIES])
def test_expected_pattern_supports_every_configurable_family(family: str) -> None:
    pattern = get_expected_pattern(family, 0)

    assert pattern.family == family
    assert pattern.total_bits > 0
    assert len(pattern.bit_coordinates) == pattern.total_bits
    assert len(pattern.expected_cells) == pattern.total_bits


def test_clean_tag_has_complete_matching_evidence() -> None:
    frame, matcher, _geometry = _clean_fixture()

    result = matcher.match(frame)

    assert result.visible
    assert result.coverage_ratio == pytest.approx(1.0)
    assert result.match_ratio == pytest.approx(1.0)
    assert result.visibility_score == pytest.approx(1.0)
    assert result.visibility_score == pytest.approx(
        result.coverage_ratio
        * result.match_ratio**3
        * result.contrast_quality
        * result.sharpness_quality
    )
    assert result.readable_bits == result.total_bits == 41
    assert set(result.readings) == {CellReading.BLACK, CellReading.WHITE}
    assert result.alignment_offset_x_px == 0.0
    assert result.alignment_offset_y_px == 0.0
    assert not result.alignment_searched


@pytest.mark.parametrize("occluded_fraction", [0.0, 0.2, 0.3, 0.9])
def test_gray8_and_bgr24_transport_produce_identical_occupancy_evidence(
    occluded_fraction: float,
) -> None:
    gray, reference, (left, top, size, _cell) = _clean_fixture()
    if occluded_fraction:
        gray = _erase(
            gray,
            (left, top, left + round(size * occluded_fraction), top + size),
        )
    corners = tuple(
        tuple(float(value) for value in point)
        for point in reference.normalized_corners
    )
    gray_matcher = PartialTagMatcher(reference.pattern, corners)
    bgr_matcher = PartialTagMatcher(reference.pattern, corners)

    gray_result = gray_matcher.match(gray)
    bgr_result = bgr_matcher.match(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))

    assert gray_result.visible is bgr_result.visible
    assert gray_result.matched_bits == bgr_result.matched_bits
    assert gray_result.readable_bits == bgr_result.readable_bits
    assert gray_result.mismatched_bits == bgr_result.mismatched_bits
    assert gray_result.unknown_bits == bgr_result.unknown_bits
    assert gray_result.readings == bgr_result.readings
    assert gray_result.visibility_score == pytest.approx(bgr_result.visibility_score)


def test_small_camera_translation_is_reacquired_and_tracked() -> None:
    frame, matcher, _geometry = _clean_fixture()
    shifted = cv2.warpAffine(
        frame,
        np.float32([[1.0, 0.0, 12.0], [0.0, 1.0, 9.0]]),
        (frame.shape[1], frame.shape[0]),
        borderValue=127,
    )

    reacquired = matcher.match(shifted)
    tracked = matcher.match(shifted)

    assert reacquired.visible
    assert reacquired.matched_bits >= 38
    assert reacquired.alignment_searched
    assert reacquired.alignment_offset_x_px == pytest.approx(12.0, abs=4.0)
    assert reacquired.alignment_offset_y_px == pytest.approx(9.0, abs=4.0)
    assert tracked.visible
    assert tracked.matched_bits >= 38
    assert not tracked.alignment_searched
    assert tracked.matcher_latency_ms < reacquired.matcher_latency_ms


def test_alignment_returns_when_camera_moves_back() -> None:
    frame, matcher, _geometry = _clean_fixture()
    shifted = cv2.warpAffine(
        frame,
        np.float32([[1.0, 0.0, 12.0], [0.0, 1.0, 0.0]]),
        (frame.shape[1], frame.shape[0]),
        borderValue=127,
    )
    assert matcher.match(shifted).visible

    returned = matcher.match(frame)

    assert returned.visible
    assert returned.matched_bits >= 38
    assert abs(returned.alignment_offset_x_px) <= 4.0
    assert abs(returned.alignment_offset_y_px) <= 4.0


def test_fully_missing_tag_freezes_last_trusted_alignment() -> None:
    """Goods covering the tag must not start a search for a look-alike patch."""
    frame, matcher, (left, top, size, _cell) = _clean_fixture()
    assert matcher.match(frame).visible
    covered = _erase(frame, (left, top, left + size, top + size), 90)

    missing = matcher.match(covered)

    assert not missing.visible
    assert not missing.alignment_searched
    assert missing.alignment_offset_x_px == 0.0
    assert missing.alignment_offset_y_px == 0.0


def test_learned_empty_reference_recovers_same_tag_under_very_low_contrast() -> None:
    """A learned empty appearance should rescue a tag whose bits turn unreadable."""
    frame, original, _geometry = _clean_fixture()
    matcher = PartialTagMatcher(
        original.pattern,
        tuple(tuple(point) for point in original.normalized_corners),
        minimum_matched_bits=28,
    )
    learned = None
    for _index in range(5):
        learned = matcher.match(frame)
    assert learned is not None
    assert learned.adaptive_reference_ready

    low_contrast = cv2.convertScaleAbs(frame, alpha=0.05, beta=120)
    recovered = matcher.match(low_contrast)

    assert recovered.matched_bits < recovered.required_matched_bits
    assert recovered.visible
    assert recovered.visibility_source == "adaptive_empty_reference"
    assert recovered.empty_reference_similarity is not None
    assert recovered.empty_reference_similarity >= 0.96
    assert not recovered.alignment_searched


def test_learned_empty_reference_can_be_restored_after_matcher_restart() -> None:
    frame, original, _geometry = _clean_fixture()
    learned_matcher = PartialTagMatcher(
        original.pattern,
        tuple(tuple(point) for point in original.normalized_corners),
        minimum_matched_bits=28,
    )
    for _index in range(5):
        assert learned_matcher.match(frame).visible
    snapshot = learned_matcher.adaptive_empty_snapshot()
    assert snapshot is not None

    restarted_matcher = PartialTagMatcher(
        original.pattern,
        tuple(tuple(point) for point in original.normalized_corners),
        minimum_matched_bits=28,
    )
    assert restarted_matcher.restore_adaptive_empty_snapshot(snapshot)
    low_contrast = cv2.convertScaleAbs(frame, alpha=0.05, beta=120)

    restored = restarted_matcher.match(low_contrast)

    assert restored.visible
    assert restored.visibility_source == "adaptive_empty_reference"
    assert restored.adaptive_reference_ready


def test_trusted_adaptive_reference_keeps_five_initial_and_five_recent_samples(
    monkeypatch,
) -> None:
    """Reference evidence keeps provenance without continuously writing every strong frame."""
    frame, original, _geometry = _clean_fixture()
    saved: list[AdaptiveEmptyReferenceSnapshot] = []
    clock = [1_700_000_000.0]
    monkeypatch.setattr(partial_matcher_module.time, "time", lambda: clock[0])
    matcher = PartialTagMatcher(
        original.pattern,
        tuple(tuple(point) for point in original.normalized_corners),
        adaptive_empty_ready_callback=saved.append,
    )

    for _index in range(5):
        assert matcher.match(frame).visible

    assert len(saved) == 1
    snapshot = saved[0]
    assert snapshot.samples == 5
    assert snapshot.updated_at is not None
    assert len(snapshot.initial_thumbnails) == 5
    assert snapshot.recent_thumbnails == ()
    assert all(
        cv2.imdecode(np.frombuffer(thumbnail, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        is not None
        for thumbnail in snapshot.initial_thumbnails
    )

    # Strong frames update the in-memory signature but do not trigger disk I/O
    # until this camera/slot reaches the five-minute persistence interval.
    clock[0] += 299.0
    matcher.match(frame)
    assert len(saved) == 1

    for _index in range(6):
        clock[0] += 300.0
        matcher.match(frame)

    assert len(saved) == 7
    assert len(saved[-1].initial_thumbnails) == 5
    assert len(saved[-1].recent_thumbnails) == 5


@pytest.mark.parametrize(
    "snapshot",
    (
        AdaptiveEmptyReferenceSnapshot((), 5),
        AdaptiveEmptyReferenceSnapshot((float("nan"),) * 41, 5),
        AdaptiveEmptyReferenceSnapshot((1.0,) * 41, 1),
    ),
)
def test_invalid_adaptive_empty_snapshot_is_rejected(
    snapshot: AdaptiveEmptyReferenceSnapshot,
) -> None:
    _frame, matcher, _geometry = _clean_fixture()

    assert not matcher.restore_adaptive_empty_snapshot(snapshot)
    assert matcher.adaptive_empty_snapshot() is None


def test_missing_frames_never_poison_the_learned_empty_reference() -> None:
    """Only direct strong bit evidence may update the online empty model."""
    frame, matcher, (left, top, size, _cell) = _clean_fixture()
    learned = None
    for _index in range(5):
        learned = matcher.match(frame)
    assert learned is not None
    baseline_samples = learned.adaptive_reference_samples
    covered = _erase(frame, (left, top, left + size, top + size), 90)

    for _index in range(20):
        missing = matcher.match(covered)

    assert not missing.visible
    assert missing.visibility_source == "missing"
    assert missing.adaptive_reference_samples == baseline_samples
    assert missing.empty_reference_similarity is None


def test_learned_empty_reference_rejects_a_different_codeword() -> None:
    """Adaptive appearance must not weaken the expected AprilTag identity check."""
    frame, original, (left, top, _size, cell) = _clean_fixture()
    matcher = PartialTagMatcher(
        original.pattern,
        tuple(tuple(point) for point in original.normalized_corners),
        minimum_matched_bits=29,
    )
    for _index in range(5):
        assert matcher.match(frame).visible
    wrong_pattern = get_expected_pattern("tagStandard41h12", 18)
    minimum = wrong_pattern.minimum_coordinate
    for bit, (bit_x, bit_y) in zip(
        wrong_pattern.expected_bits, wrong_pattern.bit_coordinates
    ):
        x0 = left + (bit_x - minimum) * cell
        y0 = top + (bit_y - minimum) * cell
        frame[y0 : y0 + cell, x0 : x0 + cell] = 255 if bit == "1" else 0

    wrong = matcher.match(frame)

    assert not wrong.visible
    assert wrong.visibility_source == "missing"
    assert wrong.empty_reference_similarity is not None
    assert wrong.empty_reference_similarity < 0.96


def test_visible_but_degraded_translation_is_periodically_realigned() -> None:
    frame, matcher, _geometry = _clean_fixture()
    # Build up the low-cost periodic-search counter on stable frames.
    for _index in range(8):
        assert matcher.match(frame).matched_bits == 41
    shifted = cv2.warpAffine(
        frame,
        np.float32([[1.0, 0.0, 9.0], [0.0, 1.0, 0.0]]),
        (frame.shape[1], frame.shape[0]),
        borderValue=127,
    )

    result = matcher.match(shifted)

    assert result.visible
    assert result.matched_bits >= 38
    assert result.alignment_searched
    assert result.alignment_offset_x_px == pytest.approx(9.0, abs=3.0)


def test_clean_tag_can_be_relocated_anywhere_inside_fixed_roi() -> None:
    frame, matcher, _geometry = _clean_fixture()
    assert matcher.match(frame).matched_bits == 41
    original_roi = matcher.normalized_roi
    shifted = cv2.warpAffine(
        frame,
        np.float32([[1.0, 0.0, 54.0], [0.0, 1.0, 36.0]]),
        (frame.shape[1], frame.shape[0]),
        borderValue=127,
    )

    relocated = matcher.match(shifted)

    assert relocated.visible
    assert relocated.matched_bits >= 38
    assert relocated.alignment_searched
    assert relocated.alignment_offset_x_px == pytest.approx(54.0, abs=4.0)
    assert relocated.alignment_offset_y_px == pytest.approx(36.0, abs=4.0)
    assert matcher.normalized_roi == original_roi


def test_relocated_tag_is_found_after_cold_start() -> None:
    frame, matcher, _geometry = _clean_fixture()
    shifted = cv2.warpAffine(
        frame,
        np.float32([[1.0, 0.0, 54.0], [0.0, 1.0, 36.0]]),
        (frame.shape[1], frame.shape[0]),
        borderValue=127,
    )

    first_result = matcher.match(shifted)

    assert first_result.visible
    assert first_result.matched_bits >= 38
    assert first_result.alignment_offset_x_px == pytest.approx(54.0, abs=4.0)
    assert first_result.alignment_offset_y_px == pytest.approx(36.0, abs=4.0)


def test_relocated_partially_occluded_tag_uses_same_matched_bit_rule() -> None:
    frame, matcher, (left, top, size, _cell) = _clean_fixture()
    assert matcher.match(frame).matched_bits == 41
    shifted = cv2.warpAffine(
        frame,
        np.float32([[1.0, 0.0, 54.0], [0.0, 1.0, 36.0]]),
        (frame.shape[1], frame.shape[0]),
        borderValue=127,
    )
    shifted = _erase(
        shifted,
        (
            left + 54,
            top + 36,
            left + 54 + round(size * 0.35),
            top + 36 + size,
        ),
    )

    relocated = matcher.match(shifted)

    assert relocated.visible
    assert relocated.matched_bits >= relocated.required_matched_bits == 18
    assert relocated.unknown_bits > 0
    assert relocated.alignment_offset_x_px == pytest.approx(54.0, abs=4.0)
    assert relocated.alignment_offset_y_px == pytest.approx(36.0, abs=4.0)


def test_matched_bit_presence_threshold_changes_at_eighteen() -> None:
    assert not _matched_bits_are_visible(17, 36, 18)
    assert _matched_bits_are_visible(18, 36, 18)
    assert _matched_bits_are_visible(36, 36, 18)
    # A smaller family cannot supply 18 cells, so all its cells are required.
    assert not _matched_bits_are_visible(15, 16, 18)
    assert _matched_bits_are_visible(16, 16, 18)


def test_confirmed_geometry_change_blocks_only_negative_evidence() -> None:
    result = TagVisibilityResult(5, 36, 0, 0, 0, 36, 0.0, 0.0, 0.0, False, 0.2)
    changed = GeometryAssessment(
        status="CHANGED",
        observed_status="UNVERIFIABLE",
        last_verified_status="CHANGED",
    )

    blocked = SlotVisibilityEvidence("A01", 5, result, geometry=changed)
    positive = SlotVisibilityEvidence(
        "A01",
        5,
        dataclasses.replace(result, visible=True, matched_bits=18),
        geometry=changed,
    )
    normal_missing = SlotVisibilityEvidence(
        "A01",
        5,
        result,
        geometry=GeometryAssessment(status="OK", last_verified_status="OK"),
    )

    assert not blocked.safe_for_missing_evidence
    assert positive.safe_for_missing_evidence
    assert normal_missing.safe_for_missing_evidence


def test_configured_roi_crop_preserves_reference_geometry() -> None:
    frame, matcher, (left, top, size, _cell) = _clean_fixture()
    cropped_matcher = PartialTagMatcher(
        matcher.pattern,
        tuple(tuple(point) for point in matcher.normalized_corners),
        normalized_roi=(left / 360, top / 360, size / 360, size / 360),
    )

    result = cropped_matcher.match(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR))

    assert result.visible
    assert result.visibility_score == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("degradation", "minimum_visibility"),
    [
        ("corner", 0.55),
        ("edge", 0.50),
        ("glare", 0.50),
        ("center", 0.50),
        ("blur", 0.65),
        ("low_contrast", 0.80),
        ("brightness_shift", 0.80),
        ("occlusion_20", 0.55),
    ],
)
def test_partial_degradation_remains_visible(
    degradation: str, minimum_visibility: float
) -> None:
    frame, matcher, (left, top, size, cell) = _clean_fixture()
    if degradation == "corner":
        frame = _erase(frame, (left, top, left + size // 3, top + size // 3))
    elif degradation == "edge":
        frame = _erase(frame, (left, top, left + size, top + 2 * cell))
    elif degradation == "glare":
        frame = _erase(frame, (left, top, left + size // 3, top + size // 3), 255)
    elif degradation == "center":
        frame = _erase(
            frame,
            (
                left + size // 3,
                top + size // 3,
                left + 2 * size // 3,
                top + 2 * size // 3,
            ),
        )
    elif degradation == "blur":
        frame = cv2.GaussianBlur(frame, (9, 9), 2.0)
    elif degradation == "low_contrast":
        frame = cv2.convertScaleAbs(frame, alpha=0.32, beta=86)
    elif degradation == "brightness_shift":
        frame = cv2.convertScaleAbs(frame, alpha=0.75, beta=38)
    elif degradation == "occlusion_20":
        frame = _erase(frame, (left, top, left + round(size * 0.2), top + size))

    result = matcher.match(frame)

    assert result.visible
    assert result.visibility_score >= minimum_visibility
    if degradation in {"blur", "low_contrast"}:
        assert result.visibility_score < 0.99
    if degradation in {"corner", "edge", "glare", "center", "occlusion_20"}:
        assert result.unknown_bits > 0


def test_thirty_percent_occlusion_is_decided_by_matched_bit_threshold() -> None:
    frame, matcher, (left, top, size, _cell) = _clean_fixture()
    degraded = _erase(frame, (left, top, left + round(size * 0.3), top + size))

    result = matcher.match(degraded)
    strict = PartialTagMatcher(
        matcher.pattern,
        tuple(tuple(point) for point in matcher.normalized_corners),
        minimum_matched_bits=result.matched_bits + 1,
    ).match(degraded)
    permissive = PartialTagMatcher(
        matcher.pattern,
        tuple(tuple(point) for point in matcher.normalized_corners),
        minimum_matched_bits=result.matched_bits,
    ).match(degraded)

    assert 0.25 < result.visibility_score < 0.9
    assert not strict.visible
    assert permissive.visible


def test_nearly_complete_occlusion_is_not_visible() -> None:
    frame, matcher, (left, top, size, cell) = _clean_fixture()
    degraded = _erase(
        frame,
        (left, top, left + size - cell, top + size),
    )

    result = matcher.match(degraded)

    assert not result.visible
    assert result.visibility_score < 0.25
    assert result.unknown_bits > result.readable_bits


def test_wrong_codeword_is_not_mistaken_for_expected_tag() -> None:
    frame, _matcher, geometry = _clean_fixture()
    wrong_pattern = get_expected_pattern("tagStandard41h12", 18)
    left, top, size, cell = geometry
    minimum = wrong_pattern.minimum_coordinate
    for bit, (bit_x, bit_y) in zip(
        wrong_pattern.expected_bits, wrong_pattern.bit_coordinates
    ):
        x0 = left + (bit_x - minimum) * cell
        y0 = top + (bit_y - minimum) * cell
        frame[y0 : y0 + cell, x0 : x0 + cell] = 255 if bit == "1" else 0
    expected = get_expected_pattern("tagStandard41h12", 17)
    offset = -minimum * cell
    border = expected.width_at_border * cell
    corners = (
        ((left + offset) / 360, (top + offset + border) / 360),
        ((left + offset + border) / 360, (top + offset + border) / 360),
        ((left + offset + border) / 360, (top + offset) / 360),
        ((left + offset) / 360, (top + offset) / 360),
    )

    result = PartialTagMatcher(expected, corners).match(frame)
    assert result.mismatched_bits + result.unknown_bits >= 12
    assert result.visible is (result.matched_bits >= 18)


def test_matcher_accepts_precomputed_grayscale_matching_bgr_result() -> None:
    frame_bgr = np.zeros((360, 360, 3), dtype=np.uint8)
    clean_frame, matcher, (left, top, size, _cell) = _clean_fixture()
    frame_bgr[:, :, 0] = clean_frame
    frame_bgr[:, :, 1] = clean_frame
    frame_bgr[:, :, 2] = clean_frame

    # Baseline call without precomputed grayscale
    res_bgr = matcher.match(frame_bgr)
    assert res_bgr.visible

    # Call with precomputed full-frame grayscale
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    res_gray = matcher.match(frame_bgr, grayscale=gray)

    assert res_gray.visible == res_bgr.visible
    assert res_gray.matched_bits == res_bgr.matched_bits
    assert res_gray.readable_bits == res_bgr.readable_bits
    assert res_gray.visibility_score == pytest.approx(res_bgr.visibility_score)


def test_persistent_occlusion_freezes_the_observed_tag_alignment() -> None:
    clean_frame, matcher, (left, top, size, _cell) = _clean_fixture()
    # First frame clean
    res_clean = matcher.match(clean_frame)
    assert res_clean.visible

    # Completely occluded frame
    occluded = _erase(clean_frame, (left, top, left + size, top + size))

    # A clean observed template exists now.  Goods covering the tag must not
    # trigger relocation toward a look-alike ROI patch.
    res1 = matcher.match(occluded)
    assert not res1.visible
    assert not res1.alignment_searched

    # Subsequent missing frames remain frozen as well.
    res2 = matcher.match(occluded)
    assert not res2.visible
    assert not res2.alignment_searched

    # Persistent occlusion never searches alignment from missing evidence.
    searched_flags = []
    for _ in range(15):
        r = matcher.match(occluded)
        assert not r.visible
        searched_flags.append(r.alignment_searched)

    assert not any(searched_flags)


def test_occluded_tag_recovering_is_detected_immediately_without_search_delay() -> None:
    clean_frame, matcher, (left, top, size, _cell) = _clean_fixture()
    occluded = _erase(clean_frame, (left, top, left + size, top + size))

    # Run several missing frames to put matcher into backoff
    for _ in range(3):
        res = matcher.match(occluded)
        assert not res.visible

    # Next frame is clean again (e.g. goods removed):
    # Must be detected immediately on the very next frame!
    recovered = matcher.match(clean_frame)
    assert recovered.visible
    assert recovered.matched_bits >= 18



def test_adaptive_shadow_keeps_learning_but_never_vetoes_bit_match_safety() -> None:
    """A plausible learned pattern is diagnostic only until operator acceptance."""
    frame, original, _ = _clean_fixture()
    matcher = PartialTagMatcher(
        original.pattern,
        tuple(tuple(point) for point in original.normalized_corners),
        minimum_matched_bits=28,
        adaptive_empty_mode="shadow",
    )
    for _ in range(5):
        assert matcher.match(frame).visible
    low_contrast = cv2.convertScaleAbs(frame, alpha=0.05, beta=120)
    result = matcher.match(low_contrast)

    assert result.adaptive_reference_ready
    assert result.matched_bits < result.required_matched_bits
    assert result.empty_reference_similarity is not None
    assert result.empty_reference_similarity >= 0.96
    assert result.adaptive_shadow_match is True
    assert result.visible is False
    assert result.visibility_source == "missing"


def test_adaptive_mode_rejects_unknown_policy() -> None:
    frame, original, _ = _clean_fixture()
    with pytest.raises(ValueError, match="adaptive_empty_mode"):
        PartialTagMatcher(
            original.pattern,
            tuple(tuple(point) for point in original.normalized_corners),
            adaptive_empty_mode="unsafe",
        )
