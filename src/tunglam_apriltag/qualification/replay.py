"""Offline full-detector replay. It never feeds the live occupancy FSM."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import cv2

from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.models import FramePacket

from .manifest import safe_image_path
from .models import PredictionState, RecognitionSample


def replay_samples(
    dataset_dir: str | Path,
    samples: Iterable[RecognitionSample],
    *,
    family: str = "tagStandard41h12",
    minimum_decision_margin: float = 35.0,
    threads: int = 4,
    quad_decimate: float = 1.0,
    missing_tag_policy: str = "unknown",
) -> list[RecognitionSample]:
    """Replay saved images; missing expected tags remain UNKNOWN by default."""
    if missing_tag_policy not in {"unknown", "occupied"}:
        raise ValueError("missing_tag_policy must be 'unknown' or 'occupied'")
    root = Path(dataset_dir)
    output = []
    with AprilTagDetector(
        family, threads, quad_decimate, minimum_decision_margin=minimum_decision_margin
    ) as detector:
        for sample in samples:
            if not sample.image_path or sample.expected_tag_id is None:
                output.append(replace(sample, prediction=PredictionState.UNKNOWN))
                continue
            image = cv2.imread(str(safe_image_path(root, sample.image_path)), cv2.IMREAD_UNCHANGED)
            if image is None:
                output.append(
                    replace(
                        sample, prediction=PredictionState.FAULT, notes="replay image unreadable"
                    )
                )
                continue
            detections = detector.detect(FramePacket(image, 0.0, 0))
            expected = next(
                (det for det in detections if det.tag_id == sample.expected_tag_id), None
            )
            other = next((det for det in detections if det.tag_id != sample.expected_tag_id), None)
            selected = expected or other
            if expected:
                prediction = PredictionState.EMPTY
            elif missing_tag_policy == "occupied":
                prediction = PredictionState.OCCUPIED
            else:
                prediction = PredictionState.UNKNOWN
            output.append(
                replace(
                    sample,
                    prediction=prediction,
                    detected_tag_id=selected.tag_id if selected else None,
                    decision_margin=selected.decision_margin if selected else None,
                    hamming=selected.hamming if selected else None,
                )
            )
    return output

