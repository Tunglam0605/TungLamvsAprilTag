from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tunglam_apriltag.qualification.audit import MINIMUM_SCENARIOS, audit_samples
from tunglam_apriltag.qualification.manifest import ManifestError, read_manifest
from tunglam_apriltag.qualification.metrics import evaluate, release_gate
from tunglam_apriltag.qualification.models import (
    GroundTruthState,
    PredictionState,
    RecognitionSample,
)
from tunglam_apriltag.qualification.recorder import QualificationRecorder
from tunglam_apriltag.qualification.replay import replay_samples


def sample(**changes: object) -> RecognitionSample:
    values: dict[str, object] = dict(
        camera_id="cam-a",
        slot_id="slot-1",
        timestamp="2026-01-01T00:00:00Z",
        ground_truth=GroundTruthState.EMPTY,
    )
    values.update(changes)
    return RecognitionSample(**values)


def test_recorder_round_trip_and_metadata_only(tmp_path: Path) -> None:
    recorder = QualificationRecorder(tmp_path)
    saved = recorder.record_frame(sample(), np.zeros((8, 8, 3), dtype=np.uint8))
    recorder.append(sample(slot_id="slot-2", scenario="metadata"))
    records = list(read_manifest(tmp_path))
    assert records == [saved, sample(slot_id="slot-2", scenario="metadata")]
    assert (tmp_path / saved.image_path).is_file()


def test_image_write_failure_does_not_append(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorder = QualificationRecorder(tmp_path)
    monkeypatch.setattr(
        "tunglam_apriltag.qualification.recorder.cv2.imencode", lambda *_: (False, None)
    )
    with pytest.raises(OSError):
        recorder.record_frame(sample(), np.zeros((8, 8), dtype=np.uint8))
    assert not (tmp_path / "manifest.jsonl").exists()


def test_manifest_rejects_traversal_and_reports_malformed_line(tmp_path: Path) -> None:
    (tmp_path / "manifest.jsonl").write_text("{bad}\n", encoding="utf-8")
    with pytest.raises(ManifestError, match="line 1"):
        list(read_manifest(tmp_path))
    (tmp_path / "manifest.jsonl").write_text(
        json.dumps({**sample().to_dict(), "image_path": "../secret.png"}) + "\n", encoding="utf-8"
    )
    with pytest.raises(ManifestError, match="escapes"):
        list(read_manifest(tmp_path))


def test_safety_metrics_breakdown_and_gate() -> None:
    records = [
        sample(ground_truth=GroundTruthState.OCCUPIED, prediction=PredictionState.EMPTY),
        sample(camera_id="cam-b", prediction=PredictionState.OCCUPIED),
        sample(prediction=PredictionState.EMPTY),
    ]
    report = evaluate(records)
    assert report["false_empty"] == 1
    assert report["false_occupied"] == 1
    assert report["per_camera"]["cam-a"]["total"] == 2
    assert not release_gate(report).passed


def test_replay_missing_tag_is_unknown_by_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    image = tmp_path / "images" / "x.png"
    image.parent.mkdir()
    image.write_bytes(b"not-used")

    class Detector:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def detect(self, _: object) -> list[object]:
            return []

    monkeypatch.setattr("tunglam_apriltag.qualification.replay.AprilTagDetector", Detector)
    monkeypatch.setattr(
        "tunglam_apriltag.qualification.replay.cv2.imread",
        lambda *_: np.zeros((4, 4), dtype=np.uint8),
    )
    result = replay_samples(tmp_path, [sample(image_path="images/x.png", expected_tag_id=7)])
    assert result[0].prediction == PredictionState.UNKNOWN


def test_wrong_tag_is_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Detection:
        tag_id, decision_margin, hamming = 9, 55.0, 0

    class Detector:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def detect(self, _: object) -> list[object]:
            return [Detection()]

    monkeypatch.setattr("tunglam_apriltag.qualification.replay.AprilTagDetector", Detector)
    monkeypatch.setattr(
        "tunglam_apriltag.qualification.replay.cv2.imread",
        lambda *_: np.zeros((4, 4), dtype=np.uint8),
    )
    path = tmp_path / "images" / "x.png"
    path.parent.mkdir()
    path.write_bytes(b"x")
    record = replay_samples(tmp_path, [sample(image_path="images/x.png", expected_tag_id=7)])[0]
    assert record.detected_tag_id == 9 and evaluate([record])["wrong_tag_accepted"] == 0


def test_replay_recognizes_expected_tag(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Detection:
        tag_id, decision_margin, hamming = 7, 55.0, 0

    class Detector:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def detect(self, _: object) -> list[object]:
            return [Detection()]

    monkeypatch.setattr("tunglam_apriltag.qualification.replay.AprilTagDetector", Detector)
    monkeypatch.setattr(
        "tunglam_apriltag.qualification.replay.cv2.imread",
        lambda *_: np.zeros((4, 4), dtype=np.uint8),
    )
    path = tmp_path / "images" / "x.png"
    path.parent.mkdir()
    path.write_bytes(b"x")
    result = replay_samples(tmp_path, [sample(image_path="images/x.png", expected_tag_id=7)])
    assert result[0].prediction == PredictionState.EMPTY


def test_replay_detects_existing_expected_tag_fixture(tmp_path: Path) -> None:
    import cv2

    # Keep the tiny tag fixture inside the test so a clean Git archive does not
    # depend on the optional, deliberately ignored apriltag-imgs checkout.
    fixture_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAkAAAAJCAYAAADgkQYQAAAAOElEQVR4XmP4DwUMDAww"
        "JhyAxKAYzsCNYTqwAQyTsAGYOIoidA1YTcJJI3PQAYZJeDGyLmTdyGwADR65RztR+ssAAAAA"
        "SUVORK5CYII="
    )
    source = cv2.imdecode(np.frombuffer(fixture_png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    assert source is not None
    image = cv2.resize(source, None, fx=20, fy=20, interpolation=cv2.INTER_NEAREST)
    target = tmp_path / "images" / "tag.png"
    target.parent.mkdir()
    assert cv2.imwrite(str(target), image)
    result = replay_samples(
        tmp_path,
        [sample(image_path="images/tag.png", expected_tag_id=0)],
        minimum_decision_margin=1.0,
    )
    assert result[0].prediction == PredictionState.EMPTY
    assert result[0].detected_tag_id == 0


def test_cli_summary_smoke(tmp_path: Path) -> None:
    QualificationRecorder(tmp_path).append(sample())
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "summary",
            str(tmp_path),
            "--json",
        ],
        capture_output=True,
        check=True,
        cwd=Path.cwd(),
        env=environment,
        text=True,
    )
    assert json.loads(completed.stdout)["total"] == 1


def test_audit_reports_exact_label_coverage_and_existing_metrics() -> None:
    records = [
        sample(scenario="nominal_empty", image_quality_status="GOOD"),
        sample(
            camera_id="cam-b",
            slot_id="slot-2",
            ground_truth=GroundTruthState.OCCUPIED,
            prediction=PredictionState.EMPTY,
            scenario=None,
        ),
    ]
    report = audit_samples(records)
    assert report["by_ground_truth"] == {"EMPTY": 1, "OCCUPIED": 1}
    assert report["by_camera"] == {"cam-a": 1, "cam-b": 1}
    assert report["by_slot"] == {"slot-1": 1, "slot-2": 1}
    assert report["by_scenario"]["UNSPECIFIED"] == 1
    assert report["by_image_quality_status"] == {"GOOD": 1, "UNSPECIFIED": 1}
    assert report["minimum_scenario_coverage"]["nominal_empty"]["covered"]
    assert "nominal_occupied" in report["missing_minimum_scenario_coverage"]
    assert report["release_gate_metrics"]["false_empty"] == 1
    assert not report["qualification_readiness_gate"]["passed"]
    assert "missing_scenario:nominal_occupied" in report["qualification_readiness_gate"]["reasons"]
    assert "safety_release_gate_failed" in report["qualification_readiness_gate"]["reasons"]
    assert len(report["missing_minimum_scenario_coverage"]) == len(MINIMUM_SCENARIOS) - 1


def test_cli_audit_json_reads_schema_v1_and_reports_missing_coverage(tmp_path: Path) -> None:
    legacy = sample(scenario="nominal_empty").to_dict()
    legacy["schema_version"] = 1
    (tmp_path / "manifest.jsonl").write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "audit",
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
    assert report["by_image_quality_status"] == {"UNSPECIFIED": 1}
    assert "nominal_occupied" in report["missing_minimum_scenario_coverage"]
    assert not report["qualification_readiness_gate"]["passed"]
    assert "missing_ground_truth_occupied" in report["qualification_readiness_gate"]["reasons"]


def test_audit_unknown_only_safety_sub_gate_does_not_pass_readiness() -> None:
    report = audit_samples([sample(ground_truth=GroundTruthState.UNKNOWN)])
    assert report["release_gate_metrics"]["release_gate"]["passed"]
    assert not report["qualification_readiness_gate"]["passed"]
    assert report["qualification_readiness_gate"]["reasons"][:2] == [
        "missing_ground_truth_empty",
        "missing_ground_truth_occupied",
    ]


def test_audit_readiness_passes_with_truth_scenarios_and_safety_gate() -> None:
    records = [
        sample(
            ground_truth=(GroundTruthState.EMPTY if index % 2 else GroundTruthState.OCCUPIED),
            scenario=scenario,
        )
        for index, scenario in enumerate(MINIMUM_SCENARIOS)
    ]
    report = audit_samples(records)
    assert report["release_gate_metrics"]["release_gate"]["passed"]
    assert report["qualification_readiness_gate"] == {"passed": True, "reasons": []}


def test_cli_audit_text_reports_readiness_and_safety_sub_gate(tmp_path: Path) -> None:
    QualificationRecorder(tmp_path).append(sample(ground_truth=GroundTruthState.UNKNOWN))
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))
    completed = subprocess.run(
        [sys.executable, "-m", "tunglam_apriltag.qualification", "audit", str(tmp_path)],
        capture_output=True,
        check=True,
        cwd=Path.cwd(),
        env=environment,
        text=True,
    )
    assert "qualification readiness gate: FAIL" in completed.stdout
    assert "missing_ground_truth_empty" in completed.stdout
    assert "safety release sub-gate: PASS" in completed.stdout


def test_schema_v1_records_remain_readable_with_phase2_fields_absent(tmp_path: Path) -> None:
    legacy = sample().to_dict()
    legacy["schema_version"] = 1
    (tmp_path / "manifest.jsonl").write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    loaded = list(read_manifest(tmp_path))[0]
    assert loaded.schema_version == 1
    assert loaded.image_quality_status is None and loaded.capture_metadata is None
