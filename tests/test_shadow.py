from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tunglam_apriltag.qualification.models import (
    GroundTruthState,
    PredictionState,
    RecognitionSample,
)
from tunglam_apriltag.qualification.shadow import (
    FullAprilTagMarginPolicy,
    RecordedPredictionPolicy,
    compare_policies,
    score_policy,
)


def sample(**changes: object) -> RecognitionSample:
    values: dict[str, object] = {
        "camera_id": "cam-a", "slot_id": "slot-1", "timestamp": "2026-01-01T00:00:00Z",
        "ground_truth": GroundTruthState.EMPTY, "prediction": PredictionState.UNKNOWN,
        "expected_tag_id": 7, "detected_tag_id": 7, "decision_margin": 40.0,
        "capture_metadata": {"cohort": "tuning"}, "scenario": "nominal_empty",
    }
    values.update(changes)
    return RecognitionSample(**values)


def cohorts(records: list[RecognitionSample]) -> list[RecognitionSample]:
    return records + [
        RecognitionSample.from_dict({
            **record.to_dict(), "timestamp": "2026-01-02T00:00:00Z",
            "capture_metadata": {"cohort": "validation"},
        })
        for record in records
    ]


def test_better_recall_candidate_with_false_empty_is_rejected() -> None:
    report = compare_policies(
        cohorts(
            [
                sample(),
                sample(
                    ground_truth=GroundTruthState.OCCUPIED,
                    slot_id="slot-2",
                    scenario="nominal_occupied",
                ),
            ]
        ),
        FullAprilTagMarginPolicy(50, name="baseline"),
        [FullAprilTagMarginPolicy(30, name="unsafe-recall")],
    )
    result = report["comparisons"][0]
    assert result["validation"]["delta"]["correct"] > 0
    assert result["status"] == "REJECTED"
    assert report["recommendation"]["status"] == "REJECTED"


def test_safe_better_candidate_is_eligible_and_has_group_deltas() -> None:
    report = compare_policies(
        cohorts([sample()]), FullAprilTagMarginPolicy(50, name="baseline"),
        [FullAprilTagMarginPolicy(30, name="safe-recall")],
    )
    comparison = report["comparisons"][0]
    assert comparison["status"] == "ELIGIBLE_FOR_OPERATOR_REVIEW"
    assert comparison["validation"]["delta"]["correct"] == 1
    assert comparison["per_camera"]["cam-a"]["delta"]["correct"] == 2
    assert comparison["per_slot"]["slot-1"]["delta"]["correct"] == 2
    assert comparison["per_scenario"]["nominal_empty"]["delta"]["correct"] == 2
    assert report["recommendation"]["policy"]["name"] == "safe-recall"


def test_exact_tie_uses_policy_name_deterministically() -> None:
    report = compare_policies(
        cohorts([sample(decision_margin=80.0)]), FullAprilTagMarginPolicy(50, name="baseline"),
        [FullAprilTagMarginPolicy(30, name="zeta"), FullAprilTagMarginPolicy(30, name="alpha")],
    )
    assert report["recommendation"]["policy"]["name"] == "alpha"


def test_unknown_ground_truth_does_not_create_safety_error() -> None:
    report = compare_policies(
        cohorts([sample(ground_truth=GroundTruthState.UNKNOWN)]),
        FullAprilTagMarginPolicy(50, name="baseline"),
        [FullAprilTagMarginPolicy(30, name="candidate")],
    )
    metrics = report["comparisons"][0]["validation"]["candidate"]
    assert metrics["truth_unknown"] == 1 and metrics["false_empty"] == 0
    assert report["recommendation"]["status"] == "ELIGIBLE_FOR_OPERATOR_REVIEW"


def test_shared_session_across_manifest_cohorts_is_insufficient_evidence() -> None:
    tuning = sample(capture_metadata={"cohort": "tuning", "session_id": "same"})
    validation = RecognitionSample.from_dict(
        {
            **tuning.to_dict(),
            "timestamp": "2026-01-02T00:00:00Z",
            "capture_metadata": {"cohort": "validation", "session_id": "same"},
        }
    )
    report = compare_policies(
        [tuning, validation],
        FullAprilTagMarginPolicy(50, name="baseline"),
        [FullAprilTagMarginPolicy(30, name="candidate")],
    )
    assert report["cohorts"]["leakage_risk"]
    assert report["recommendation"]["status"] == "INSUFFICIENT_EVIDENCE"


def test_wrong_tag_accepted_by_generic_manifest_policy_is_rejected() -> None:
    records = cohorts(
        [sample(prediction=PredictionState.EMPTY, detected_tag_id=99, decision_margin=None)]
    )
    report = compare_policies(
        records, FullAprilTagMarginPolicy(50, name="baseline"),
        [RecordedPredictionPolicy(name="unsafe-recorded")],
    )
    assert report["comparisons"][0]["validation"]["candidate"]["wrong_tag_accepted"] == 1
    assert report["recommendation"]["status"] == "REJECTED"


def test_shadow_never_mutates_samples_or_production_configuration() -> None:
    record = sample()
    before = record.to_dict()
    report = compare_policies(
        cohorts([record]), FullAprilTagMarginPolicy(50, name="baseline"),
        [FullAprilTagMarginPolicy(30, name="candidate")],
    )
    assert record.to_dict() == before
    assert report["offline_only"] and not report["production_config_mutated"]


def test_schema_v1_and_v2_samples_are_compatible_with_shadow_scoring() -> None:
    legacy = sample().to_dict()
    legacy["schema_version"] = 1
    records = [RecognitionSample.from_dict(legacy), RecognitionSample.from_dict(sample().to_dict())]
    assert score_policy(records, FullAprilTagMarginPolicy(30))["correct"] == 2


def test_shadow_cli_writes_an_offline_report(tmp_path: Path) -> None:
    records = cohorts([sample()])
    (tmp_path / "manifest.jsonl").write_text(
        "".join(json.dumps(record.to_dict()) + "\n" for record in records), encoding="utf-8"
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "shadow",
            str(tmp_path),
            "--baseline-margin",
            "50",
            "--candidate-margin",
            "30",
            "--json",
        ],
        capture_output=True,
        check=True,
        cwd=Path.cwd(),
        env=dict(os.environ, PYTHONPATH=str(Path.cwd() / "src")),
        text=True,
    )
    assert json.loads(completed.stdout)["offline_only"]
