"""Phase 9 FAT/SAT release-candidate aggregation tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tunglam_apriltag.qualification.release import (
    ENGINEERING_RC_READY,
    RELEASE_ELIGIBLE,
    SITE_VALIDATION_BLOCKED,
    build_release_manifest,
    source_fingerprint,
)


def _local_reports(*, unsafe_empty: int = 0) -> tuple[dict, dict]:
    return (
        {"passed": True, "release_metrics": {"unsafe_empty_transitions": unsafe_empty}},
        {"passed": True, "unsafe_empty_transitions": unsafe_empty},
    )


def _physical_report(*, include_occupied: bool = True) -> dict:
    checks = {
        name: True
        for name in (
            "nominal_empty",
            "nominal_occupied",
            "occlusion",
            "wrong_tag",
            "lighting_glare_blur",
            "geometry_drift",
            "disconnect_reconnect",
            "stale_frozen_frame",
            "multi_camera_isolation",
            "wcs_mqtt_no_unsafe_publication",
            "rollback",
            "operator_rbac_controls",
            "soak_24h",
            "soak_48h",
            "soak_72h",
        )
    }
    if not include_occupied:
        del checks["nominal_occupied"]
    return {"evidence_origin": "physical_site", "passed": True, "checks": checks}


def test_missing_physical_occupied_blocks_final_release(tmp_path: Path) -> None:
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        physical_reports=[_physical_report(include_occupied=False)],
    )
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert "missing_physical_gate:nominal_occupied" in report["blockers"]


def test_missing_72h_blocks_final_release(tmp_path: Path) -> None:
    fault, stress = _local_reports()
    physical = _physical_report()
    del physical["checks"]["soak_72h"]
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, physical_reports=[physical]
    )
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert "missing_physical_gate:soak_72h" in report["blockers"]


def test_all_synthetic_local_gates_cannot_override_physical_requirements(tmp_path: Path) -> None:
    fault, stress = _local_reports()
    report = build_release_manifest(root=tmp_path, fault_report=fault, stress_report=stress)
    assert report["engineering_status"] == ENGINEERING_RC_READY
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert not report["release_eligible"]


def test_unsafe_false_empty_blocks_immediately(tmp_path: Path) -> None:
    fault, stress = _local_reports(unsafe_empty=1)
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        physical_reports=[_physical_report()],
    )
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert "unsafe_false_empty_evidence" in report["blockers"]


def test_dirty_tree_is_recorded_but_does_not_change_engineering_results(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "qualification@example.invalid"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Qualification Test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    tracked = tmp_path / "tracked.txt"
    tracked.write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True
    )
    tracked.write_text("dirty\n", encoding="utf-8")
    fault, stress = _local_reports()
    report = build_release_manifest(root=tmp_path, fault_report=fault, stress_report=stress)
    assert report["source"]["git"]["dirty"] is True
    assert report["engineering_status"] == ENGINEERING_RC_READY


def test_fingerprint_is_deterministic_and_changes_with_source(tmp_path: Path) -> None:
    source = tmp_path / "src" / "package"
    source.mkdir(parents=True)
    target = source / "module.py"
    target.write_text("answer = 1\n", encoding="utf-8")
    first, repeated = source_fingerprint(tmp_path), source_fingerprint(tmp_path)
    target.write_text("answer = 2\n", encoding="utf-8")
    assert first == repeated
    assert first["digest"] != source_fingerprint(tmp_path)["digest"]


def test_manifest_does_not_export_secrets_or_source_urls(tmp_path: Path) -> None:
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        shadow_report={"passed": False, "reasons": ["password=hidden https://private"]},
    )
    encoded = json.dumps(report)
    assert "password" not in encoded.lower()
    assert "http://" not in encoded and "https://" not in encoded


def test_v1_and_v2_dataset_manifests_are_accepted(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    base = {
        "camera_id": "cam",
        "slot_id": "slot",
        "timestamp": "2026-01-01T00:00:00Z",
        "ground_truth": "EMPTY",
    }
    (dataset / "manifest.jsonl").write_text(
        json.dumps({**base, "schema_version": 1})
        + "\n"
        + json.dumps({**base, "schema_version": 2})
        + "\n",
        encoding="utf-8",
    )
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path, dataset_dir=dataset, fault_report=fault, stress_report=stress
    )
    assert report["dataset_audit"]["total"] == 2


def test_release_candidate_cli_exports_json(tmp_path: Path) -> None:
    target = tmp_path / "release.json"
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "release-candidate",
            "--output",
            str(target),
        ],
        capture_output=True,
        check=True,
        cwd=Path.cwd(),
        env=environment,
        text=True,
    )
    assert "SITE_VALIDATION_BLOCKED" in completed.stdout
    assert json.loads(target.read_text(encoding="utf-8"))["status"] == SITE_VALIDATION_BLOCKED


def test_complete_explicit_physical_attestation_is_release_eligible(tmp_path: Path) -> None:
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        physical_reports=[_physical_report()],
    )
    assert report["status"] == RELEASE_ELIGIBLE
