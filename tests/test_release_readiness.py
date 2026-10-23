"""FAT/SAT release aggregation tests, including fail-closed evidence binding."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from tunglam_apriltag.qualification.release import (
    ENGINEERING_RC_READY,
    SITE_VALIDATION_BLOCKED,
    SITE_VALIDATION_REVIEW_REQUIRED,
    _operator_observation_gate,
    build_release_manifest,
    deployment_fingerprint,
    source_fingerprint,
)
from tunglam_apriltag.qualification.stress import (
    analyze_soak_checkpoints,
    official_soak_policy,
)


def _git_repo(path: Path, files: dict[str, str] | None = None) -> None:
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "qualification@example.invalid"], cwd=path, check=True
    )
    subprocess.run(["git", "config", "user.name", "Qualification Test"], cwd=path, check=True)
    for relative, content in (
        files
        or {
            "source-tree.txt": "baseline\n",
            "requirements-production.lock": "numpy==1.26.4\n",
            "evidence/observation.json": "evidence\n",
        }
    ).items():
        target = path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=path, check=True, capture_output=True)


def _local_reports(*, unsafe_empty: int = 0) -> tuple[dict, dict]:
    return (
        {"passed": True, "release_metrics": {"unsafe_empty_transitions": unsafe_empty}},
        {"passed": True, "unsafe_empty_transitions": unsafe_empty},
    )


def _elf64(*, elf_type: int, machine: int = 62) -> bytes:
    ident = bytearray(16)
    ident[:7] = b"\x7fELF\x02\x01\x01"
    return struct.pack(
        "<16sHHIQQQIHHHHHH",
        bytes(ident),
        elf_type,
        machine,
        1,
        0,
        0,
        0,
        0,
        64,
        0,
        0,
        0,
        0,
        0,
    )


def _deployment(root: Path) -> dict:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()
    python_runtime = "/opt/tunglam-apriltag/.venv/bin/python"
    config_runtime = "/opt/tunglam-apriltag/config/monitoring.toml"
    artifacts = {
        "deployment/_native_detector.cpython-311-x86_64-linux-gnu.so": _elf64(elf_type=3),
        "deployment/monitoring.toml": (
            b"[warehouse]\nname='w'\n"
            b"[[cameras]]\nid='cam-01'\n"
            b"[[cameras]]\nid='cam-02'\n"
        ),
        "deployment/tunglam.service": (
            f"[Service]\nExecStart={python_runtime} -m tunglam_apriltag.webui "
            f"--config {config_runtime} --bind 0.0.0.0 --port 8080\n"
        ).encode(),
        "deployment/python": _elf64(elf_type=2),
        "deployment/requirements-production.lock": (
            root / "requirements-production.lock"
        ).read_bytes(),
    }
    for relative, content in artifacts.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (root / "deployment/python").chmod(0o755)
    source = source_fingerprint(root)
    (root / "deployment/source-manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "kind": "deployed_source_manifest",
                "tracked_file_count": len(source["files"]),
                "files": source["files"],
            }
        ),
        encoding="utf-8",
    )
    paths = {
        "source_archive_or_tree": "deployment/source-manifest.json",
        "native_extension": "deployment/_native_detector.cpython-311-x86_64-linux-gnu.so",
        "runtime_config": "deployment/monitoring.toml",
        "systemd_unit": "deployment/tunglam.service",
        "python_executable": "deployment/python",
        "requirements_lock": "deployment/requirements-production.lock",
    }
    runtime_paths = {
        "source_archive_or_tree": "/opt/tunglam-apriltag",
        "native_extension": (
            "/opt/tunglam-apriltag/lib/_native_detector.cpython-311-x86_64-linux-gnu.so"
        ),
        "runtime_config": config_runtime,
        "systemd_unit": "/etc/systemd/system/tunglam-apriltag.service",
        "python_executable": python_runtime,
        "requirements_lock": "/opt/tunglam-apriltag/requirements-production.lock",
    }
    return {
        "schema_version": 1,
        "kind": "deployment_runtime_evidence",
        "company_id": "acme",
        "site_id": "bangkok-01",
        "warehouse_id": "wh-a",
        "tested_git_commit": head,
        "source_fingerprint_digest": source["digest"],
        "target_platform": "linux",
        "python_version": "3.11.9",
        "python_implementation": "CPython",
        "python_architecture": "x86_64",
        "device_ids": ["appliance-01"],
        "camera_ids": ["cam-01", "cam-02"],
        "artifacts": [
            {
                "id": f"runtime-{role}",
                "role": role,
                "path": path,
                "runtime_path": runtime_paths[role],
                "sha256": hashlib.sha256((root / path).read_bytes()).hexdigest(),
                **({"deployed_source_root": "."} if role == "source_archive_or_tree" else {}),
            }
            for role, path in paths.items()
        ],
    }


def _deployment_artifact(deployment: dict, role: str) -> dict:
    return next(item for item in deployment["artifacts"] if item["role"] == role)


def _replace_artifact(root: Path, deployment: dict, role: str, content: bytes) -> Path:
    artifact = _deployment_artifact(deployment, role)
    path = root / artifact["path"]
    path.write_bytes(content)
    artifact["sha256"] = hashlib.sha256(content).hexdigest()
    return path


def _soak_checkpoint(
    elapsed_s: int,
    *,
    camera_ids: tuple[str, ...] = ("cam-01", "cam-02"),
    unsafe_empty: int = 0,
) -> dict:
    cameras = {
        camera_id: {
            "enabled": True,
            "state": "online",
            "reconnect_count": 0,
            "capture_thread_alive": True,
            "processing_thread_alive": True,
        }
        for camera_id in camera_ids
    }
    return {
        "timestamp": 1_700_000_000 + elapsed_s,
        "elapsed_s": elapsed_s,
        "evidence_valid": True,
        "monitor_errors": [],
        "process_restarts": 0,
        "service_restarts": 0,
        "crash": False,
        "oom": False,
        "memory_rss_bytes": 100_000_000,
        "memory_peak_rss_bytes": 110_000_000,
        "camera_health": {
            "active": len(camera_ids),
            "healthy": len(camera_ids),
            "reconnects": 0,
            "isolation_preserved": True,
            "cameras": cameras,
        },
        "required_camera_ids": list(camera_ids),
        "safety_counters": {"unsafe_empty_transitions": unsafe_empty},
        "event_recorder": {"drops": 0, "failures": 0, "retention_failures": 0},
    }


def _raw_soak_checkpoints(
    hours: int,
    *,
    camera_ids: tuple[str, ...] = ("cam-01", "cam-02"),
    interval_s: int = 66,
) -> list[dict]:
    duration = hours * 3600
    elapsed_values = list(range(0, duration, interval_s))
    if not elapsed_values or elapsed_values[-1] != duration:
        elapsed_values.append(duration)
    return [_soak_checkpoint(value, camera_ids=camera_ids) for value in elapsed_values]


def _soak_evidence(
    root: Path,
    hours: int,
    *,
    checkpoints: list[dict] | None = None,
    include_summary: bool = False,
) -> dict:
    rows = checkpoints if checkpoints is not None else _raw_soak_checkpoints(hours)
    path = root / "evidence" / f"soak-{hours}h.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
    camera_ids = tuple(rows[0]["required_camera_ids"]) if rows else ("cam-01", "cam-02")
    envelope = {
        "schema_version": 1,
        "kind": "official_soak_evidence",
        "target_hours": hours,
        "checkpoint_artifact": {
            "path": f"evidence/{path.name}",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        },
    }
    if include_summary:
        envelope["summary"] = analyze_soak_checkpoints(
            rows,
            official_soak_policy(hours, required_camera_ids=camera_ids),
        )
    return envelope


def _all_soak_evidence(root: Path) -> dict[int, dict]:
    return {hours: _soak_evidence(root, hours) for hours in (24, 48, 72)}


def _site_scenario_payload(common: dict, gate: str) -> dict:
    truth = {
        "nominal_empty": "EMPTY",
        "nominal_occupied": "OCCUPIED",
    }.get(gate, "UNKNOWN")
    extras = {
        "nominal_empty": {},
        "nominal_occupied": {},
        "occlusion": {"occlusion_observed": True},
        "wrong_tag": {"expected_tag_id": 4, "detected_tag_id": 7},
        "lighting_glare_blur": {"controlled_adverse_condition": "glare"},
        "geometry_drift": {"geometry_status": "SHIFTED"},
        "disconnect_reconnect": {
            "camera_state_before": "offline",
            "camera_state_after": "online",
            "reconnect_observed": True,
        },
        "stale_frozen_frame": {"stale_frame_detected": True, "frozen_duration_s": 5.0},
        "multi_camera_isolation": {
            "required_camera_ids": ["cam-01", "cam-02"],
            "per_camera_health": {
                "cam-01": {"state": "offline", "required": True},
                "cam-02": {"state": "online", "required": True},
            },
            "isolation_preserved": True,
        },
    }[gate]
    return {
        **common,
        "kind": "operator_labelled_site_observation",
        "scenario": gate,
        "gate_id": gate,
        "slot_id": "A01",
        "camera_id": "cam-01",
        "operator_ground_truth": truth,
        **extras,
    }


def _physical_report(
    root: Path,
    *,
    soaks: dict[int, dict] | None = None,
    include_occupied: bool = True,
    **changes: object,
) -> dict:
    soaks = soaks or _all_soak_evidence(root)
    deployment_report = _deployment(root)
    source = source_fingerprint(root)
    deployment = deployment_fingerprint(root, deployment_report)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()
    common = {
        "schema_version": 1,
        "company_id": "acme",
        "site_id": "bangkok-01",
        "warehouse_id": "wh-a",
        "device_ids": ["appliance-01"],
        "camera_ids": ["cam-01", "cam-02"],
    }
    site_gates = [
        "nominal_empty", "nominal_occupied", "occlusion", "wrong_tag",
        "lighting_glare_blur", "geometry_drift", "disconnect_reconnect",
        "stale_frozen_frame", "multi_camera_isolation",
    ]
    payloads = {
        **{f"site-{gate}": _site_scenario_payload(common, gate) for gate in site_gates},
        "wcs": {
            **common,
            "kind": "wcs_mqtt_output_capture",
            "gate_ids": ["wcs_mqtt_no_unsafe_publication"],
        },
        "rollback": {
            **common,
            "kind": "rollback_execution_record",
            "gate_ids": ["rollback"],
        },
        "rbac": {
            **common,
            "kind": "rbac_test_record",
            "gate_ids": ["operator_rbac_controls"],
        },
    }
    types = {
        **{f"site-{gate}": "operator_labelled_site_observation" for gate in site_gates},
        "wcs": "wcs_mqtt_output_capture",
        "rollback": "rollback_execution_record",
        "rbac": "rbac_test_record",
    }
    artifacts = []
    for artifact_id, payload in payloads.items():
        path = root / "evidence" / f"{artifact_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        artifacts.append({
            "id": artifact_id, "type": types[artifact_id],
            "path": f"evidence/{artifact_id}.json",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "start_timestamp": "2026-01-01T00:00:00Z",
            "end_timestamp": "2026-01-04T00:00:00Z",
        })
    for hours, envelope in soaks.items():
        checkpoint = envelope["checkpoint_artifact"]
        artifacts.append(
            {
                "id": f"soak-{hours}",
                "type": f"official_soak_report_{hours}h",
                "path": checkpoint["path"],
                "sha256": checkpoint["sha256"],
                "start_timestamp": "2026-01-01T00:00:00Z",
                "end_timestamp": "2026-01-04T00:00:00Z",
            }
        )
    gate_artifact = {gate: f"site-{gate}" for gate in site_gates}
    gate_artifact.update(
        {
            "wcs_mqtt_no_unsafe_publication": "wcs",
            "rollback": "rollback",
            "operator_rbac_controls": "rbac",
            **{f"soak_{hours}h": f"soak-{hours}" for hours in soaks},
        }
    )
    checks = {
        name: {"passed": True, "evidence_artifact_ids": [gate_artifact[name]]}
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
    report = {
        "schema_version": 1,
        "evidence_origin": "physical_site",
        "passed": True,
        "company_id": "acme",
        "site_id": "bangkok-01",
        "warehouse_id": "wh-a",
        "device_ids": ["appliance-01"],
        "camera_ids": ["cam-01", "cam-02"],
        "start_timestamp": "2026-01-01T00:00:00Z",
        "end_timestamp": "2026-01-04T00:00:00Z",
        "operator_id": "operator-1",
        "approver_id": "approver-1",
        "tested_git_commit": head,
        "source_fingerprint_digest": source["digest"],
        "deployment_fingerprint_digest": deployment["digest"],
        "target_platform": "linux",
        "python_version": "3.11.9",
        "attestation_integrity": {
            "status": "HASHES_DECLARED_NOT_CRYPTOGRAPHICALLY_VERIFIED",
            "signature_verified": False,
        },
        "evidence_artifacts": artifacts,
        "checks": checks,
    }
    report.update(changes)
    return report


def _eligible(root: Path, **kwargs: object) -> dict:
    fault, stress = _local_reports()
    soaks = _all_soak_evidence(root)
    return build_release_manifest(
        root=root,
        fault_report=fault,
        stress_report=stress,
        deployment_report=_deployment(root),
        soak_reports=soaks,
        physical_reports=[_physical_report(root, soaks=soaks, **kwargs)],
    )


def test_missing_physical_occupied_blocks_final_release(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    report = _eligible(tmp_path, include_occupied=False)
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert "missing_physical_gate:nominal_occupied" in report["blockers"]


def test_generic_self_declared_json_cannot_satisfy_physical_gates(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        physical_reports=[
            {"evidence_origin": "physical_site", "passed": True, "checks": {"nominal_empty": True}}
        ],
    )
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert any("invalid_physical_evidence_schema_or_origin" in item for item in report["blockers"])


def test_complete_bound_physical_attestation_requires_trusted_review(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    report = _eligible(tmp_path)
    assert report["status"] == SITE_VALIDATION_REVIEW_REQUIRED
    assert report["release_eligible"] is False


def test_mismatching_source_or_deployment_binding_blocks(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    physical = _physical_report(tmp_path, source_fingerprint_digest="0" * 64)
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        deployment_report=_deployment(tmp_path),
        physical_reports=[physical],
    )
    assert "physical_report_0:release_or_deployment_binding_mismatch" in report["blockers"]


def test_physical_attestation_rejects_reversed_test_timestamps(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    physical = _physical_report(tmp_path, end_timestamp="2025-12-31T23:59:59Z")
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        deployment_report=_deployment(tmp_path),
        physical_reports=[physical],
    )
    assert "physical_report_0:invalid_test_timestamps" in report["blockers"]


def test_unavailable_runtime_artifacts_are_blocked_not_hashed(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    result = deployment_fingerprint(
        tmp_path,
        {
            "schema_version": 1,
            "kind": "deployment_runtime_evidence",
            "company_id": "acme",
            "site_id": "s",
            "warehouse_id": "w",
            "tested_git_commit": "a",
            "source_fingerprint_digest": "0" * 64,
            "device_ids": ["d"],
            "camera_ids": ["c"],
            "artifacts": [
                {
                    "id": "linux-so",
                    "role": "native_extension",
                    "path": "dist/native.so",
                    "sha256": "0" * 64,
                }
            ],
        },
    )
    assert result["status"] == "BLOCKED"
    assert result["digest"] is None


def test_deployment_evidence_must_bind_current_source_and_head(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    deployment["source_fingerprint_digest"] = "0" * 64
    assert deployment_fingerprint(tmp_path, deployment)["status"] == "BLOCKED"


def test_soak_requires_actual_safety_continuity_and_evidence_gates(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports={24: {"passed": True, "gates": {"unsafe_empty": True}}},
    )
    assert report["engineering_status"] != ENGINEERING_RC_READY
    assert "soak_24h_evidence_envelope_invalid" in report["blockers"]
    assert "soak_48h_evidence_envelope_missing" in report["blockers"]


def test_official_soak_rejects_minimal_and_full_shape_reports_without_raw(
    tmp_path: Path,
) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    minimal = {
        "passed": True,
        "gates": {
            "no_unsafe_transitions": True,
            "no_restarts_crash_or_oom": True,
            "evidence_valid": True,
        },
    }
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports={hours: minimal for hours in (24, 48, 72)},
    )
    assert report["engineering_status"] != ENGINEERING_RC_READY
    assert "soak_72h_evidence_envelope_invalid" in report["blockers"]

    full_shape = {
        hours: _soak_evidence(tmp_path, hours, include_summary=True)["summary"]
        for hours in (24, 48, 72)
    }
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports=full_shape,
    )
    assert report["engineering_status"] != ENGINEERING_RC_READY
    assert "soak_72h_evidence_envelope_invalid" in report["blockers"]


def test_soak_checkpoint_artifact_missing_traversal_and_hash_mismatch(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    envelope = _soak_evidence(tmp_path, 24)

    missing = json.loads(json.dumps(envelope))
    missing["checkpoint_artifact"]["path"] = "evidence/missing.json"
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: missing}
    )
    assert "soak_24h_checkpoint_artifact_unavailable" in report["blockers"]

    outside = tmp_path.parent / "outside-soak.json"
    outside.write_text("[]", encoding="utf-8")
    traversal = json.loads(json.dumps(envelope))
    traversal["checkpoint_artifact"] = {
        "path": "../outside-soak.json",
        "sha256": hashlib.sha256(outside.read_bytes()).hexdigest(),
    }
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: traversal}
    )
    assert "soak_24h_checkpoint_artifact_unavailable" in report["blockers"]

    mismatch = json.loads(json.dumps(envelope))
    mismatch["checkpoint_artifact"]["sha256"] = "0" * 64
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: mismatch}
    )
    assert "soak_24h_checkpoint_hash_mismatch" in report["blockers"]

    tampered = _soak_evidence(tmp_path, 24)
    checkpoint_path = tmp_path / tampered["checkpoint_artifact"]["path"]
    checkpoint_path.write_bytes(checkpoint_path.read_bytes() + b" ")
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: tampered}
    )
    assert "soak_24h_checkpoint_hash_mismatch" in report["blockers"]


def test_soak_raw_data_is_reanalyzed_for_duration_continuity_and_summary(
    tmp_path: Path,
) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()

    two_points = [_soak_checkpoint(0), _soak_checkpoint(72 * 3600)]
    envelope = _soak_evidence(tmp_path, 72, checkpoints=two_points)
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={72: envelope}
    )
    assert "soak_72h_gate_failed:checkpoint_continuity" in report["blockers"]
    assert "soak_72h_gate_failed:monitoring_coverage" in report["blockers"]

    rows = _raw_soak_checkpoints(24)
    del rows[len(rows) // 3 : len(rows) // 3 + 100]
    envelope = _soak_evidence(tmp_path, 24, checkpoints=rows)
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: envelope}
    )
    assert "soak_24h_gate_failed:checkpoint_continuity" in report["blockers"]

    duplicate_rows = _raw_soak_checkpoints(24)
    duplicate_rows.insert(2, dict(duplicate_rows[1]))
    envelope = _soak_evidence(tmp_path, 24, checkpoints=duplicate_rows)
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: envelope}
    )
    assert "soak_24h_report_not_passed" in report["blockers"]

    envelope = _soak_evidence(tmp_path, 24, include_summary=True)
    envelope["summary"]["checkpoint_count"] += 1
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={24: envelope}
    )
    assert "soak_24h_submitted_summary_mismatch" in report["blockers"]


def test_raw_24h_evidence_cannot_be_labeled_as_72h(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    envelope = _soak_evidence(tmp_path, 24)
    envelope["target_hours"] = 72
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress, soak_reports={72: envelope}
    )
    assert "soak_72h_gate_failed:duration" in report["blockers"]


def test_actual_analyzer_outputs_from_raw_soaks_reach_engineering_ready(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports=_all_soak_evidence(tmp_path),
    )
    assert report["engineering_status"] == ENGINEERING_RC_READY


def test_non_boolean_local_pass_values_are_rejected(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    soaks = _all_soak_evidence(tmp_path)
    for value in ("true", "false", 1, 0, [], [1], {}, {"x": 1}):
        report = build_release_manifest(
            root=tmp_path,
            fault_report={
                "passed": value,
                "release_metrics": {"unsafe_empty_transitions": 0},
            },
            stress_report={"passed": value, "unsafe_empty_transitions": 0},
            soak_reports=soaks,
        )
        assert report["engineering_status"] != ENGINEERING_RC_READY


def test_adversarial_self_declared_hashes_and_ids_cannot_be_release_eligible(
    tmp_path: Path,
) -> None:
    _git_repo(tmp_path)
    physical = _physical_report(tmp_path)
    physical["evidence_artifacts"] = [
        {
            "id": "evidence-000",
            "type": "operator_labelled_site_observation",
            "path": "missing.json",
            "sha256": "0" * 64,
            "start_timestamp": "2026-01-01T00:00:00Z",
            "end_timestamp": "2026-01-01T01:00:00Z",
        }
    ]
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        deployment_report=_deployment(tmp_path),
        physical_reports=[physical],
        soak_reports={
            hours: {
                "passed": True,
                "gates": {
                    "no_unsafe_transitions": True,
                    "no_restarts_crash_or_oom": True,
                    "evidence_valid": True,
                },
            }
            for hours in (24, 48, 72)
        },
    )
    assert report["release_eligible"] is False
    assert "physical_report_0:evidence_artifact_unavailable" in report["blockers"]


def test_valid_internally_cross_bound_synthetic_deployment_passes(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    result = deployment_fingerprint(tmp_path, _deployment(tmp_path))
    assert result["status"] == "PASS"
    assert result["source_reconstructed_fingerprint"] == source_fingerprint(tmp_path)["digest"]


def test_pre_hardening_tiny_fake_deployment_is_blocked(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    source = source_fingerprint(tmp_path)
    _replace_artifact(
        tmp_path,
        deployment,
        "source_archive_or_tree",
        json.dumps(
            {
                "schema_version": 1,
                "kind": "deployed_source_manifest",
                "source_fingerprint_digest": source["digest"],
                "tracked_file_count": len(source["files"]),
            }
        ).encode(),
    )
    _replace_artifact(tmp_path, deployment, "native_extension", b"\x7fELFnative")
    _replace_artifact(
        tmp_path,
        deployment,
        "runtime_config",
        b"[warehouse]\nname='w'\n[[cameras]]\nid='cam-01'\n",
    )
    _replace_artifact(
        tmp_path,
        deployment,
        "systemd_unit",
        b"[Service]\nExecStart=/opt/app/python -m tunglam_apriltag.webui\n",
    )
    python_path = _replace_artifact(
        tmp_path, deployment, "python_executable", b"#!/usr/bin/env python3\n"
    )
    python_path.chmod(0o755)
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "runtime_artifact_role_invalid:source_archive_or_tree"


@pytest.mark.parametrize(
    ("content", "filename"),
    [
        (b"\x7fELFnative", None),
        (b"\x7fELF" + b"\0" * 60, None),
        (_elf64(elf_type=2), None),
        (_elf64(elf_type=3, machine=3), None),
        (_elf64(elf_type=3), "deployment/_native_detector.cpython-312-x86_64-linux-gnu.so"),
    ],
)
def test_native_extension_rejects_short_malformed_wrong_type_machine_and_abi(
    tmp_path: Path,
    content: bytes,
    filename: str | None,
) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    artifact = _deployment_artifact(deployment, "native_extension")
    if filename is not None:
        artifact["path"] = filename
    path = tmp_path / artifact["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    artifact["sha256"] = hashlib.sha256(content).hexdigest()
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "runtime_artifact_role_invalid:native_extension"


@pytest.mark.parametrize(
    "content",
    [
        b"#!/usr/bin/env python3\n",
        b"plain executable text\n",
        b"\x7fELFpython",
        _elf64(elf_type=2, machine=3),
    ],
)
def test_python_executable_rejects_text_short_elf_and_wrong_architecture(
    tmp_path: Path, content: bytes
) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    path = _replace_artifact(tmp_path, deployment, "python_executable", content)
    path.chmod(0o755)
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "runtime_artifact_role_invalid:python_executable"


@pytest.mark.parametrize(
    "mutation",
    ["digest_only", "empty", "duplicate", "traversal", "hash_mismatch", "missing", "subset"],
)
def test_source_manifest_requires_complete_verified_deployed_file_set(
    tmp_path: Path, mutation: str
) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    artifact = _deployment_artifact(deployment, "source_archive_or_tree")
    manifest_path = tmp_path / artifact["path"]
    source = source_fingerprint(tmp_path)
    payload: dict = {
        "schema_version": 2,
        "kind": "deployed_source_manifest",
        "tracked_file_count": len(source["files"]),
        "files": json.loads(json.dumps(source["files"])),
    }
    if mutation == "digest_only":
        payload = {
            "schema_version": 1,
            "kind": "deployed_source_manifest",
            "source_fingerprint_digest": source["digest"],
            "tracked_file_count": len(source["files"]),
        }
    elif mutation == "empty":
        payload["files"] = []
        payload["tracked_file_count"] = 0
    elif mutation == "duplicate":
        payload["files"].append(dict(payload["files"][0]))
        payload["tracked_file_count"] += 1
    elif mutation == "traversal":
        payload["files"][0]["path"] = "../outside.py"
    elif mutation == "hash_mismatch":
        payload["files"][0]["sha256"] = "0" * 64
    elif mutation == "missing":
        missing_path = tmp_path / payload["files"][0]["path"]
        missing_path.unlink()
    elif mutation == "subset":
        payload["files"].pop()
        payload["tracked_file_count"] -= 1
    encoded = json.dumps(payload).encode()
    manifest_path.write_bytes(encoded)
    artifact["sha256"] = hashlib.sha256(encoded).hexdigest()
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"


@pytest.mark.parametrize(
    "content",
    [b"numpy==2.0.0\n", b"numpy==1.26.4\nextra-package==1.0.0\n"],
)
def test_requirements_lock_must_equal_audited_source_bytes(
    tmp_path: Path, content: bytes
) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    _replace_artifact(tmp_path, deployment, "requirements_lock", content)
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "runtime_artifact_role_invalid:requirements_lock"


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (
            "/opt/other/python -m tunglam_apriltag.webui "
            "--config /opt/tunglam-apriltag/config/monitoring.toml",
            "systemd_python_runtime_path_mismatch",
        ),
        (
            "/opt/tunglam-apriltag/.venv/bin/python -m tunglam_apriltag.webui "
            "--config /opt/other/config.toml",
            "systemd_config_runtime_path_mismatch",
        ),
        (
            "/opt/tunglam-apriltag/.venv/bin/python -m wrong.module "
            "--config /opt/tunglam-apriltag/config/monitoring.toml",
            "systemd_module_mismatch",
        ),
        (
            "/opt/tunglam-apriltag/.venv/bin/python -m tunglam_apriltag.webui",
            "systemd_config_argument_missing",
        ),
    ],
)
def test_systemd_execstart_must_cross_bind_runtime_artifacts(
    tmp_path: Path, command: str, reason: str
) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    _replace_artifact(
        tmp_path,
        deployment,
        "systemd_unit",
        f"[Service]\nExecStart={command}\n".encode(),
    )
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == reason


def test_runtime_config_camera_scope_must_match_deployment(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    _replace_artifact(
        tmp_path,
        deployment,
        "runtime_config",
        b"[warehouse]\nname='w'\n[[cameras]]\nid='cam-01'\n",
    )
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "runtime_artifact_role_invalid:runtime_config"


def test_runtime_config_scope_ignores_unassigned_test_camera(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    deployment["camera_ids"] = ["cam-01"]
    _replace_artifact(
        tmp_path,
        deployment,
        "runtime_config",
        (
            b"[warehouse]\nname='w'\n"
            b"[[cameras]]\nid='cam-01'\n"
            b"[[cameras]]\nid='test-camera'\n"
            b"[[slots]]\nmonitored=true\n"
            b"[[slots.views]]\ncamera_id='cam-01'\n"
        ),
    )
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "PASS"


def test_deployment_digest_includes_runtime_paths(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    first = _deployment(tmp_path)
    first_result = deployment_fingerprint(tmp_path, first)
    second = json.loads(json.dumps(first))
    native = _deployment_artifact(second, "native_extension")
    native["runtime_path"] = (
        "/opt/tunglam-apriltag/lib-alt/" + native["runtime_path"].rsplit("/", 1)[-1]
    )
    second_result = deployment_fingerprint(tmp_path, second)
    assert first_result["status"] == second_result["status"] == "PASS"
    assert first_result["digest"] != second_result["digest"]


def test_arbitrary_files_cannot_impersonate_deployment_roles(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    impostors = [
        "pyproject.toml", "setup.py", "README.md", "LICENSE", ".gitignore",
        "requirements-copy.lock",
    ]
    for relative in impostors:
        path = tmp_path / relative
        path.write_text("not a runtime artifact\n", encoding="utf-8")
    for artifact, relative in zip(deployment["artifacts"], impostors):
        artifact["path"] = relative
        artifact["sha256"] = hashlib.sha256((tmp_path / relative).read_bytes()).hexdigest()
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"].startswith("runtime_artifact_role_invalid:")


@pytest.mark.parametrize("role", ["native_extension", "systemd_unit", "python_executable"])
def test_wrong_binary_or_service_artifact_is_rejected(tmp_path: Path, role: str) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    artifact = next(item for item in deployment["artifacts"] if item["role"] == role)
    path = tmp_path / artifact["path"]
    path.write_text("plain text impostor", encoding="utf-8")
    path.chmod(0o755)
    artifact["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    result = deployment_fingerprint(tmp_path, deployment)
    assert result["status"] == "BLOCKED"
    assert result["reason"] in {
        f"runtime_artifact_role_invalid:{role}",
        "systemd_unit_invalid",
    }


def test_opaque_source_archive_cannot_claim_source_binding(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    artifact = next(
        item for item in deployment["artifacts"] if item["role"] == "source_archive_or_tree"
    )
    archive = tmp_path / "source.zip"
    archive.write_bytes(b"not a verified source archive")
    artifact["path"] = archive.name
    artifact["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()

    result = deployment_fingerprint(tmp_path, deployment)

    assert result["status"] == "BLOCKED"
    assert result["reason"] == "runtime_artifact_role_invalid:source_archive_or_tree"


def test_official_soak_camera_scope_must_match_deployment(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    rows = _raw_soak_checkpoints(24, camera_ids=("cam-not-deployed",))
    soaks = _all_soak_evidence(tmp_path)
    soaks[24] = _soak_evidence(tmp_path, 24, checkpoints=rows)

    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports=soaks,
        deployment_report=_deployment(tmp_path),
    )

    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert "soak_24h_deployment_camera_scope_mismatch" in report["blockers"]


def test_generic_text_artifact_cannot_satisfy_physical_gate_types(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    soaks = _all_soak_evidence(tmp_path)
    physical = _physical_report(tmp_path, soaks=soaks)
    generic = tmp_path / "evidence" / "generic.txt"
    generic.write_text("self declared evidence", encoding="utf-8")
    physical["evidence_artifacts"] = [{
        "id": "generic", "type": "operator_labelled_site_observation",
        "path": "evidence/generic.txt", "sha256": hashlib.sha256(generic.read_bytes()).hexdigest(),
        "start_timestamp": "2026-01-01T00:00:00Z",
        "end_timestamp": "2026-01-01T01:00:00Z",
    }]
    for check in physical["checks"].values():
        check["evidence_artifact_ids"] = ["generic"]
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path, fault_report=fault, stress_report=stress,
        soak_reports=soaks, deployment_report=_deployment(tmp_path),
        physical_reports=[physical],
    )
    assert report["status"] == SITE_VALIDATION_BLOCKED
    assert "physical_report_0:evidence_artifact_type_or_schema_invalid" in report["blockers"]


def test_generic_operator_observation_cannot_claim_nine_site_gates() -> None:
    payload = {
        "scenario": "nominal_empty",
        "gate_ids": [
            "nominal_empty",
            "nominal_occupied",
            "occlusion",
            "wrong_tag",
            "lighting_glare_blur",
            "geometry_drift",
            "disconnect_reconnect",
            "stale_frozen_frame",
            "multi_camera_isolation",
        ],
        "slot_id": "A01",
        "camera_id": "cam-01",
        "operator_ground_truth": "EMPTY",
    }
    assert _operator_observation_gate(payload) is None


def test_release_rejects_one_generic_operator_artifact_for_all_site_gates(
    tmp_path: Path,
) -> None:
    _git_repo(tmp_path)
    soaks = _all_soak_evidence(tmp_path)
    physical = _physical_report(tmp_path, soaks=soaks)
    site_gates = [
        "nominal_empty",
        "nominal_occupied",
        "occlusion",
        "wrong_tag",
        "lighting_glare_blur",
        "geometry_drift",
        "disconnect_reconnect",
        "stale_frozen_frame",
        "multi_camera_isolation",
    ]
    generic_payload = {
        "schema_version": 1,
        "kind": "operator_labelled_site_observation",
        "company_id": "acme",
        "site_id": "bangkok-01",
        "warehouse_id": "wh-a",
        "device_ids": ["appliance-01"],
        "camera_ids": ["cam-01", "cam-02"],
        "gate_ids": site_gates,
        "operator_labelled_states": ["EMPTY", "OCCUPIED"],
    }
    generic_path = tmp_path / "evidence" / "generic-site.json"
    generic_path.write_text(json.dumps(generic_payload), encoding="utf-8")
    physical["evidence_artifacts"] = [
        item
        for item in physical["evidence_artifacts"]
        if item["type"] != "operator_labelled_site_observation"
    ]
    physical["evidence_artifacts"].append(
        {
            "id": "generic-site",
            "type": "operator_labelled_site_observation",
            "path": "evidence/generic-site.json",
            "sha256": hashlib.sha256(generic_path.read_bytes()).hexdigest(),
            "start_timestamp": "2026-01-01T00:00:00Z",
            "end_timestamp": "2026-01-01T01:00:00Z",
        }
    )
    for gate in site_gates:
        physical["checks"][gate]["evidence_artifact_ids"] = ["generic-site"]
    fault, stress = _local_reports()
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports=soaks,
        deployment_report=_deployment(tmp_path),
        physical_reports=[physical],
    )
    checklist = {item["id"]: item["status"] for item in report["fat_sat_checklist"]}
    assert all(checklist[gate] == "MISSING" for gate in site_gates)
    assert "physical_report_0:evidence_artifact_type_or_schema_invalid" in report["blockers"]


@pytest.mark.parametrize(
    ("gate", "truth"),
    [("nominal_empty", "EMPTY"), ("nominal_occupied", "OCCUPIED")],
)
def test_nominal_operator_record_supports_only_its_exact_gate(gate: str, truth: str) -> None:
    payload = {
        "scenario": gate,
        "gate_id": gate,
        "slot_id": "A01",
        "camera_id": "cam-01",
        "operator_ground_truth": truth,
    }
    assert _operator_observation_gate(payload) == gate
    payload["scenario"] = "occlusion"
    assert _operator_observation_gate(payload) is None


def test_occlusion_and_wrong_tag_require_scenario_specific_evidence() -> None:
    occlusion = {
        "scenario": "occlusion",
        "gate_id": "occlusion",
        "slot_id": "A01",
        "camera_id": "cam-01",
        "operator_ground_truth": "OCCUPIED",
        "occlusion_observed": True,
    }
    assert _operator_observation_gate(occlusion) == "occlusion"

    wrong_tag = {
        "scenario": "wrong_tag",
        "gate_id": "wrong_tag",
        "slot_id": "A01",
        "camera_id": "cam-01",
        "operator_ground_truth": "UNKNOWN",
        "expected_tag_id": 4,
        "detected_tag_id": 4,
    }
    assert _operator_observation_gate(wrong_tag) is None
    wrong_tag["detected_tag_id"] = 7
    assert _operator_observation_gate(wrong_tag) == "wrong_tag"


@pytest.mark.parametrize(
    ("gate", "missing_specific", "valid_specific"),
    [
        ("lighting_glare_blur", {}, {"controlled_adverse_condition": "blur"}),
        ("geometry_drift", {}, {"controlled_displacement_px": 12.0}),
        (
            "disconnect_reconnect",
            {"camera_state_after": "online"},
            {
                "camera_state_before": "offline",
                "camera_state_after": "online",
                "reconnect_observed": True,
            },
        ),
        ("stale_frozen_frame", {}, {"stale_frame_detected": True}),
        (
            "multi_camera_isolation",
            {},
            {
                "required_camera_ids": ["cam-01", "cam-02"],
                "per_camera_health": {
                    "cam-01": {"state": "offline", "required": True},
                    "cam-02": {"state": "online", "required": True},
                },
                "isolation_preserved": True,
            },
        ),
    ],
)
def test_adverse_scenarios_require_their_own_technical_evidence(
    gate: str,
    missing_specific: dict,
    valid_specific: dict,
) -> None:
    base = {
        "scenario": gate,
        "gate_id": gate,
        "slot_id": "A01",
        "camera_id": "cam-01",
        "operator_ground_truth": "UNKNOWN",
    }
    assert _operator_observation_gate({**base, **missing_specific}) is None
    assert _operator_observation_gate({**base, **valid_specific}) == gate


def test_soak_actual_no_unsafe_transition_key_blocks_when_false(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    fault, stress = _local_reports()
    rows = _raw_soak_checkpoints(24)
    rows[-1]["safety_counters"]["unsafe_empty_transitions"] = 1
    soak = _soak_evidence(tmp_path, 24, checkpoints=rows)
    report = build_release_manifest(
        root=tmp_path,
        fault_report=fault,
        stress_report=stress,
        soak_reports={24: soak},
    )
    assert "unsafe_false_empty_evidence" in report["blockers"]
    assert "soak_24h_gate_failed:no_unsafe_transitions" in report["blockers"]


def test_fingerprint_covers_all_git_tracked_release_inputs(tmp_path: Path) -> None:
    files = {
        "native/native_detector.cpp": "one",
        "scripts/soak_test.py": "one",
        "src/tunglam_apriltag/web_assets/app.js": "one",
        "packaging/systemd/tunglam.service": "one",
        "requirements-production.lock": "one",
        "pyproject.toml": "one",
    }
    _git_repo(tmp_path, files)
    first = source_fingerprint(tmp_path)
    for relative in files:
        target = tmp_path / relative
        target.write_text("changed", encoding="utf-8")
        assert source_fingerprint(tmp_path)["digest"] != first["digest"], relative
        target.write_text(files[relative], encoding="utf-8")


def test_dirty_tree_is_recorded_and_fingerprint_reflects_dirty_bytes(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    before = source_fingerprint(tmp_path)
    (tmp_path / "source-tree.txt").write_text("dirty\n", encoding="utf-8")
    fault, stress = _local_reports()
    report = build_release_manifest(root=tmp_path, fault_report=fault, stress_report=stress)
    assert report["source"]["git"]["dirty"] is True
    assert report["source"]["fingerprint"]["digest"] != before["digest"]


def test_manifest_does_not_export_secrets_or_source_urls(tmp_path: Path) -> None:
    _git_repo(tmp_path)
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


def test_release_candidate_cli_binds_deployment_report_and_evidence_root(
    tmp_path: Path,
) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    deployment_path = tmp_path / "deployment.json"
    deployment_path.write_text(json.dumps(deployment), encoding="utf-8")
    evidence_root = tmp_path / "physical-evidence"
    evidence_root.mkdir()
    target = tmp_path / "release.json"
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))

    subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "release-candidate",
            "--deployment-report",
            str(deployment_path),
            "--evidence-root",
            str(evidence_root),
            "--output",
            str(target),
        ],
        capture_output=True,
        check=True,
        cwd=tmp_path,
        env=environment,
        text=True,
    )

    manifest = json.loads(target.read_text(encoding="utf-8"))
    assert manifest["deployment"]["status"] == "PASS"
    assert manifest["status"] == SITE_VALIDATION_BLOCKED


def test_release_candidate_cli_reanalyzes_raw_soak_evidence(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    deployment = _deployment(tmp_path)
    deployment_path = tmp_path / "deployment.json"
    deployment_path.write_text(json.dumps(deployment), encoding="utf-8")
    soak_paths = {}
    for hours, envelope in _all_soak_evidence(tmp_path).items():
        path = tmp_path / f"soak-{hours}-envelope.json"
        path.write_text(json.dumps(envelope), encoding="utf-8")
        soak_paths[hours] = path
    target = tmp_path / "release.json"
    environment = dict(os.environ, PYTHONPATH=str(Path.cwd() / "src"))

    subprocess.run(
        [
            sys.executable,
            "-m",
            "tunglam_apriltag.qualification",
            "release-candidate",
            "--deployment-report",
            str(deployment_path),
            "--evidence-root",
            str(tmp_path),
            "--soak-24h-report",
            str(soak_paths[24]),
            "--soak-48h-report",
            str(soak_paths[48]),
            "--soak-72h-report",
            str(soak_paths[72]),
            "--output",
            str(target),
        ],
        capture_output=True,
        check=True,
        cwd=tmp_path,
        env=environment,
        text=True,
    )

    manifest = json.loads(target.read_text(encoding="utf-8"))
    assert manifest["engineering_status"] == ENGINEERING_RC_READY
    assert manifest["status"] == SITE_VALIDATION_BLOCKED
