from __future__ import annotations

import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from tunglam_apriltag.qualification.image_quality import (
    FrozenFrameTracker,
    ImageQualityGate,
    ImageQualityStatus,
    ImageQualityThresholds,
    assess_image_quality,
)
from tunglam_apriltag.qualification.live_tap import (
    LiveQualificationTap,
    LiveQualificationTapConfig,
)
from tunglam_apriltag.qualification.manifest import read_manifest
from tunglam_apriltag.qualification.models import GroundTruthState
from tunglam_apriltag.qualification.recorder import QualificationRecorder


def textured_frame() -> np.ndarray:
    image = np.full((96, 96), 128, dtype=np.uint8)
    cv2.rectangle(image, (16, 16), (80, 80), 40, 2)
    cv2.line(image, (16, 80), (80, 16), 220, 2)
    return image


def test_quality_good_and_gray_bgr_equivalence() -> None:
    gray = textured_frame()
    bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    gray_result = assess_image_quality(gray)
    bgr_result = assess_image_quality(bgr)
    assert gray_result.status == bgr_result.status == ImageQualityStatus.GOOD
    assert gray_result.metrics_dict() == bgr_result.metrics_dict()
    assert ImageQualityGate().assess(gray) == gray_result


def test_quality_boundary_and_bad_dark_blur_glare_cases() -> None:
    limits = ImageQualityThresholds(min_luma=100, max_luma=200, bad_min_luma=50, bad_max_luma=230)
    dim = textured_frame() // 2
    assert assess_image_quality(dim, thresholds=limits).status == ImageQualityStatus.DEGRADED
    assert assess_image_quality(np.zeros((32, 32), dtype=np.uint8)).status == ImageQualityStatus.BAD
    blurry = cv2.GaussianBlur(textured_frame(), (31, 31), 8)
    assert "very_blurry" in assess_image_quality(blurry).reasons
    glare = np.full((32, 32), 255, dtype=np.uint8)
    glare_result = assess_image_quality(glare)
    assert glare_result.status == ImageQualityStatus.BAD
    assert "severe_clipping" in glare_result.reasons


def test_quality_rejects_malformed_and_detects_frozen_frames() -> None:
    assert assess_image_quality(np.zeros((2, 2, 4), dtype=np.uint8)).reasons == ("malformed_frame",)
    assert assess_image_quality(np.zeros((2, 2), dtype=np.float32)).status == ImageQualityStatus.BAD
    tracker = FrozenFrameTracker()
    frame = textured_frame()
    assert "frozen_frame" not in assess_image_quality(frame, frozen_tracker=tracker).reasons
    assert "frozen_frame" not in assess_image_quality(frame, frozen_tracker=tracker).reasons
    assert "frozen_frame" in assess_image_quality(frame, frozen_tracker=tracker).reasons


@pytest.mark.parametrize(
    "changes",
    [
        {"bad_min_luma": 36},
        {"min_luma": 221},
        {"max_luma": 34},
        {"bad_max_luma": 219},
        {"bad_min_contrast": -1},
        {"bad_min_contrast": 19},
        {"bad_min_sharpness": 26},
        {"frozen_mean_abs_delta": -0.1},
        {"max_highlight_fraction": 0.5},
    ],
)
def test_image_quality_thresholds_reject_invalid_ordering(changes: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        ImageQualityThresholds(**changes)


class SlowRecorder(QualificationRecorder):
    def __init__(self, dataset_dir: Path, started: threading.Event) -> None:
        super().__init__(dataset_dir)
        self.started = started

    def record_frame(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.started.set()
        time.sleep(0.15)
        return super().record_frame(*args, **kwargs)


def test_live_tap_nonblocking_bounded_drop_and_close_drains(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started = threading.Event()
    tap = LiveQualificationTap(
        SlowRecorder(tmp_path, started),
        config=LiveQualificationTapConfig(
                enabled=True, max_queue_size=1, max_records_per_second=1
            ),
        )
    monkeypatch.setattr(
        "tunglam_apriltag.qualification.live_tap.monotonic", iter((0.0, 2.0, 4.0)).__next__
    )
    frame = textured_frame()
    start = time.monotonic()
    tap.observe(frame, camera_id="cam", slot_id="slot")
    assert started.wait(1)
    tap.observe(frame, camera_id="cam", slot_id="slot")
    tap.observe(frame, camera_id="cam", slot_id="slot")
    assert time.monotonic() - start < 0.1
    assert tap.counters.queue_full >= 1
    tap.close()
    assert tap.counters.written == tap.counters.submitted
    assert not any(t.name == "qualification-writer" and t.is_alive() for t in threading.enumerate())


def test_live_tap_rate_limit_counter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tap = LiveQualificationTap(
        QualificationRecorder(tmp_path),
        config=LiveQualificationTapConfig(enabled=True, max_records_per_second=1),
    )
    monkeypatch.setattr(
        "tunglam_apriltag.qualification.live_tap.monotonic", iter((0.0, 0.1)).__next__
    )
    tap.observe(textured_frame(), camera_id="cam", slot_id="slot")
    tap.observe(textured_frame(), camera_id="cam", slot_id="slot")
    tap.close()
    assert tap.counters.rate_limited == 1


def test_live_tap_defaults_disabled_unknown_truth_and_no_input_mutation(tmp_path: Path) -> None:
    disabled = LiveQualificationTap(QualificationRecorder(tmp_path))
    assert disabled.observe(textured_frame(), camera_id="cam", slot_id="slot") is None
    assert disabled.counters.disabled == 1
    evidence = {"tag_id": 7}
    snapshot = {"state": "EMPTY"}
    enabled = LiveQualificationTap(
        QualificationRecorder(tmp_path),
        config=LiveQualificationTapConfig(enabled=True, max_records_per_second=1_000_000_000),
    )
    enabled.observe(
        textured_frame(),
        camera_id="cam",
        slot_id="slot",
        recognition_evidence=evidence,
        state_snapshot=snapshot,
    )
    enabled.close()
    record = list(read_manifest(tmp_path))[0]
    assert record.ground_truth == GroundTruthState.UNKNOWN
    assert record.capture_metadata is not None
    assert record.capture_metadata["recognition_evidence"] == evidence
    assert evidence == {"tag_id": 7} and snapshot == {"state": "EMPTY"}


def test_live_tap_frozen_detection_is_opt_in_or_uses_explicit_tracker() -> None:
    frame = textured_frame()
    default_tap = LiveQualificationTap(config=LiveQualificationTapConfig(enabled=True))
    for _ in range(3):
        result = default_tap.observe(frame, camera_id="cam", slot_id="slot")
        assert result is not None and "frozen_frame" not in result.reasons
    default_tap.close()

    enabled_tap = LiveQualificationTap(
        config=LiveQualificationTapConfig(enabled=True, frozen_detection_enabled=True)
    )
    for _ in range(2):
        enabled_tap.observe(frame, camera_id="cam", slot_id="slot")
    enabled_result = enabled_tap.observe(frame, camera_id="cam", slot_id="slot")
    assert enabled_result is not None and "frozen_frame" in enabled_result.reasons
    enabled_tap.close()

    custom_tap = LiveQualificationTap(
        config=LiveQualificationTapConfig(enabled=True), frozen_tracker=FrozenFrameTracker()
    )
    for _ in range(2):
        custom_tap.observe(frame, camera_id="cam", slot_id="slot")
    custom_result = custom_tap.observe(frame, camera_id="cam", slot_id="slot")
    assert custom_result is not None and "frozen_frame" in custom_result.reasons
    custom_tap.close()


def test_live_tap_assesses_requested_roi(tmp_path: Path) -> None:
    frame = np.full((100, 100), 255, dtype=np.uint8)
    frame[25:75, 25:75] = textured_frame()[23:73, 23:73]
    tap = LiveQualificationTap(
        QualificationRecorder(tmp_path),
        config=LiveQualificationTapConfig(enabled=True, max_records_per_second=1_000_000_000),
    )
    result = tap.observe(frame, camera_id="cam", slot_id="slot", roi=(25, 25, 50, 50))
    tap.close()
    assert result is not None and result.status != ImageQualityStatus.BAD
