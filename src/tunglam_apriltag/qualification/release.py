"""Evidence-only FAT/SAT and release-candidate readiness aggregation.

Local reports establish engineering readiness only.  Physical FAT/SAT evidence
is accepted only after its release, deployment, personnel, and artifact bindings
have been checked; recorded hashes are evidence links, not signatures.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import struct
import subprocess
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from ..compat.toml import TOMLDecodeError
from ..compat.toml import loads as load_toml_text
from .audit import audit_samples
from .fault_injection import run_fault_injection
from .manifest import ManifestError, read_manifest
from .stress import (
    OFFICIAL_SOAK_HOURS,
    SOAK_ANALYZER_VERSION,
    SOAK_REPORT_SCHEMA_VERSION,
    analyze_soak_checkpoints,
    official_soak_policy,
    parse_checkpoints,
    run_accelerated_stress,
)

RELEASE_MANIFEST_VERSION = 3
PHYSICAL_EVIDENCE_SCHEMA_VERSION = 1
DEPLOYMENT_EVIDENCE_SCHEMA_VERSION = 1
OFFICIAL_SOAK_EVIDENCE_SCHEMA_VERSION = 1
ENGINEERING_RC_READY = "ENGINEERING_RC_READY"
SITE_VALIDATION_BLOCKED = "SITE_VALIDATION_BLOCKED"
SITE_VALIDATION_REVIEW_REQUIRED = "SITE_VALIDATION_REVIEW_REQUIRED"
RELEASE_ELIGIBLE = "RELEASE_ELIGIBLE"
SAFE_EVIDENCE_STATUSES = {"PASS", "FAIL", "INSUFFICIENT", "INVALID", "NOT_PROVIDED", "REJECTED"}
ATTESTATION_INTEGRITY = "HASHES_DECLARED_NOT_CRYPTOGRAPHICALLY_VERIFIED"
REQUIRED_SOAK_GATES = (
    "evidence_valid",
    "duration",
    "checkpoint_continuity",
    "monitoring_coverage",
    "no_restarts_crash_or_oom",
    "no_unsafe_transitions",
    "memory_bounded",
    "recorder_within_policy",
    "required_camera_health_coverage",
    "reconnects_within_policy",
)
REQUIRED_DEPLOYMENT_ROLES = frozenset(
    {
        "source_archive_or_tree",
        "native_extension",
        "runtime_config",
        "systemd_unit",
        "python_executable",
        "requirements_lock",
    }
)

FAT_SAT_GATES = (
    ("nominal_empty", "Nominal EMPTY"),
    ("nominal_occupied", "Nominal OCCUPIED"),
    ("occlusion", "Occlusion"),
    ("wrong_tag", "Wrong tag"),
    ("lighting_glare_blur", "Lighting / glare / blur"),
    ("geometry_drift", "Geometry drift"),
    ("disconnect_reconnect", "Disconnect / reconnect"),
    ("stale_frozen_frame", "Stale / frozen frame"),
    ("multi_camera_isolation", "Multi-camera isolation"),
    ("wcs_mqtt_no_unsafe_publication", "WCS/MQTT: no unsafe publication"),
    ("rollback", "Rollback"),
    ("operator_rbac_controls", "Operator and RBAC controls"),
    ("soak_24h", "24-hour real-time soak"),
    ("soak_48h", "48-hour real-time soak"),
    ("soak_72h", "72-hour real-time soak"),
)


def _git(root: Path, *args: str) -> str | None:
    try:
        value = subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return value.strip() or None


def _safe_git(root: Path) -> dict[str, Any]:
    head = _git(root, "rev-parse", "HEAD")
    return {
        "available": head is not None,
        "branch": _git(root, "branch", "--show-current"),
        "head": head,
        "dirty": bool(_git(root, "status", "--porcelain")),
    }


def source_fingerprint(root: str | Path) -> dict[str, Any]:
    """Hash the bytes of every Git-tracked file, including unstaged edits.

    Git's tracked set deliberately includes native, packaging, web, and lock
    files while excluding ignored build/runtime artifacts.  If Git metadata is
    unavailable, no inferred subset is treated as a release fingerprint.
    """
    base = Path(root).resolve()
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"], cwd=base, check=True, capture_output=True
        )
        names = [name.decode("utf-8") for name in result.stdout.split(b"\0") if name]
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        return {
            "algorithm": "sha256",
            "digest": None,
            "files": [],
            "status": "BLOCKED",
            "reason": "git_tracked_files_unavailable",
        }
    digest, entries, missing = hashlib.sha256(), [], []
    for relative in sorted(names):
        path = base / relative
        if not path.is_file():
            missing.append(relative)
            digest.update(relative.encode("utf-8") + b"\0MISSING\n")
            continue
        content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        digest.update(relative.encode("utf-8") + b"\0" + content_hash.encode("ascii") + b"\n")
        entries.append({"path": relative, "sha256": content_hash})
    return {
        "algorithm": "sha256",
        "digest": digest.hexdigest(),
        "files": entries,
        "status": "PASS" if not missing else "BLOCKED",
        "missing_tracked_files": missing,
    }


def _read_json(path: str | Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"evidence report must be a JSON object: {path}")
    return payload


def _report_summary(
    report: dict[str, Any] | None, *, default: str = "NOT_PROVIDED"
) -> dict[str, Any]:
    if report is None:
        return {"status": default, "passed": False}
    reasons, status = report.get("reasons", []), report.get("status")
    return {
        "status": status
        if isinstance(status, str) and status in SAFE_EVIDENCE_STATUSES
        else ("PASS" if report.get("passed") is True else "FAIL"),
        "passed": report.get("passed") is True,
        "reason_count": len(reasons) if isinstance(reasons, list) else 0,
    }


def _sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value.lower())
    )


def _unique_nonempty_strings(value: Any, *, minimum: int = 1) -> bool:
    return (
        isinstance(value, list)
        and len(value) >= minimum
        and all(isinstance(item, str) and item for item in value)
        and len(value) == len(set(value))
    )


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else None


def _finite_number(value: Any) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


def _non_negative_integer(value: Any) -> int | None:
    numeric = _finite_number(value)
    if numeric is None or numeric < 0 or not numeric.is_integer():
        return None
    return int(numeric)


def _official_soak_errors(
    report: Any,
    hours: int,
    *,
    expected_required_camera_ids: list[str] | None = None,
) -> list[str]:
    """Validate the complete, versioned official soak analysis contract."""
    prefix = f"soak_{hours}h"
    if not isinstance(report, dict):
        return [f"{prefix}_report_not_passed"]
    expected = official_soak_policy(hours)
    errors: list[str] = []
    if (
        report.get("schema_version") != SOAK_REPORT_SCHEMA_VERSION
        or report.get("kind") != "real_time_soak_analysis"
        or report.get("analyzer_version") != SOAK_ANALYZER_VERSION
    ):
        errors.append(f"{prefix}_contract_invalid")
    if report.get("status") != "PASS" or report.get("passed") is not True:
        errors.append(f"{prefix}_report_not_passed")
    target = _finite_number(report.get("target_duration_s"))
    observed = _finite_number(report.get("observed_duration_s"))
    if target != expected.target_duration_s:
        errors.append(f"{prefix}_target_duration_mismatch")
    if observed is None or observed < expected.target_duration_s:
        errors.append(f"{prefix}_observed_duration_invalid")

    policy = report.get("policy")
    expected_policy = {
        "policy_id": expected.policy_id,
        "policy_version": expected.policy_version,
        "memory_growth_tolerance_bytes": expected.memory_growth_tolerance_bytes,
        "max_recorder_drops": expected.max_recorder_drops,
        "max_recorder_failures": expected.max_recorder_failures,
        "max_recorder_retention_failures": expected.max_recorder_retention_failures,
        "expected_interval_s": expected.expected_interval_s,
        "max_checkpoint_gap_factor": expected.max_checkpoint_gap_factor,
        "min_monitoring_coverage_ratio": expected.min_monitoring_coverage_ratio,
        "min_checkpoint_count": expected.min_checkpoint_count,
        "max_reconnects_per_hour": expected.max_reconnects_per_hour,
    }
    if not isinstance(policy, dict) or any(
        policy.get(name) != value for name, value in expected_policy.items()
    ):
        errors.append(f"{prefix}_official_policy_mismatch")

    required_ids = report.get("required_camera_ids")
    if not _unique_nonempty_strings(required_ids):
        errors.append(f"{prefix}_required_camera_ids_invalid")
        required_ids = []
    elif isinstance(policy, dict) and policy.get("required_camera_ids") not in (
        None,
        sorted(required_ids),
    ):
        errors.append(f"{prefix}_required_camera_policy_mismatch")
    if expected_required_camera_ids is not None and sorted(required_ids) != sorted(
        expected_required_camera_ids
    ):
        errors.append(f"{prefix}_deployment_camera_scope_mismatch")

    count = _non_negative_integer(report.get("checkpoint_count"))
    continuity = report.get("continuity")
    if count is None or count < expected.min_checkpoint_count or not isinstance(continuity, dict):
        errors.append(f"{prefix}_continuity_invalid")
    else:
        expected_count = _non_negative_integer(continuity.get("expected_checkpoint_count"))
        unique_count = _non_negative_integer(continuity.get("unique_checkpoint_count"))
        interval = _finite_number(continuity.get("expected_interval_s"))
        maximum_gap = _finite_number(continuity.get("max_checkpoint_gap_s"))
        observed_gap = _finite_number(continuity.get("max_checkpoint_gap_s_observed"))
        coverage = _finite_number(continuity.get("coverage_ratio"))
        if (
            expected_count is None
            or unique_count is None
            or unique_count != count
            or interval != expected.expected_interval_s
            or maximum_gap != expected.expected_interval_s * expected.max_checkpoint_gap_factor
            or observed_gap is None
            or observed_gap > maximum_gap
            or coverage is None
            or coverage < expected.min_monitoring_coverage_ratio
            or not math.isclose(coverage, unique_count / expected_count, rel_tol=1e-9)
        ):
            errors.append(f"{prefix}_continuity_invalid")

    gates = report.get("gates")
    if not isinstance(gates, dict):
        errors.append(f"{prefix}_required_gates_absent")
    else:
        for gate in REQUIRED_SOAK_GATES:
            if gate not in gates:
                errors.append(f"{prefix}_gate_absent:{gate}")
            elif gates[gate] is not True:
                errors.append(f"{prefix}_gate_failed:{gate}")

    safety = report.get("safety_counters")
    if not isinstance(safety, dict) or _non_negative_integer(
        safety.get("unsafe_empty_transitions_max")
    ) != 0:
        errors.append(f"{prefix}_safety_counters_invalid")
    restart = report.get("restart_summary")
    if (
        not isinstance(restart, dict)
        or _non_negative_integer(restart.get("process_restarts_max")) != 0
        or _non_negative_integer(restart.get("service_restarts_max")) != 0
        or restart.get("crash_detected") is not False
        or restart.get("oom_detected") is not False
    ):
        errors.append(f"{prefix}_restart_summary_invalid")
    recorder = report.get("recorder_summary")
    if not isinstance(recorder, dict) or any(
        _non_negative_integer(recorder.get(field)) != 0
        for field in ("drops_max", "writer_failures_max", "retention_failures_max")
    ):
        errors.append(f"{prefix}_recorder_summary_invalid")
    reconnects = report.get("reconnects")
    if (
        not isinstance(reconnects, dict)
        or reconnects.get("required_camera_ids") != sorted(required_ids)
        or _finite_number(reconnects.get("rate_per_hour")) is None
        or _finite_number(reconnects.get("rate_per_hour")) > expected.max_reconnects_per_hour
    ):
        errors.append(f"{prefix}_reconnect_summary_invalid")
    memory = report.get("memory")
    if not isinstance(memory, dict) or any(
        _finite_number(memory.get(field)) is None
        for field in ("rss_first", "rss_last", "rss_peak", "growth")
    ):
        errors.append(f"{prefix}_memory_summary_invalid")
    return list(dict.fromkeys(errors))


_ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
_CPYTHON_ABI = re.compile(r"(?:^|\.)cpython-(?P<major>\d)(?P<minor>\d{1,2})(?:-|\.)")


def _elf64_x86_64_valid(path: Path, *, allowed_types: set[int]) -> bool:
    """Validate the ELF64 header/table bounds needed for Linux x86_64 identity."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < _ELF_HEADER.size:
        return False
    try:
        (
            ident,
            elf_type,
            machine,
            version,
            _entry,
            program_offset,
            section_offset,
            _flags,
            header_size,
            program_entry_size,
            program_count,
            section_entry_size,
            section_count,
            section_name_index,
        ) = _ELF_HEADER.unpack_from(data)
    except struct.error:
        return False
    if (
        ident[:4] != b"\x7fELF"
        or ident[4] != 2
        or ident[5] != 1
        or ident[6] != 1
        or elf_type not in allowed_types
        or machine != 62
        or version != 1
        or header_size != _ELF_HEADER.size
    ):
        return False
    if program_count:
        if (
            program_entry_size < 56
            or program_offset < header_size
            or program_offset + program_entry_size * program_count > len(data)
        ):
            return False
    elif program_offset != 0:
        return False
    if section_count:
        if (
            section_entry_size < 64
            or section_offset < header_size
            or section_offset + section_entry_size * section_count > len(data)
            or section_name_index >= section_count
        ):
            return False
    elif section_offset != 0 or section_name_index != 0:
        return False
    return True


def _runtime_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    path = PurePosixPath(value)
    return path.is_absolute() and ".." not in path.parts and path.as_posix() == value


def _source_manifest_valid(
    path: Path,
    *,
    base: Path,
    deployed_source_root: str,
    audited_source: dict[str, Any],
) -> bool:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    root_value = PurePosixPath(deployed_source_root)
    if root_value.is_absolute() or ".." in root_value.parts or "\\" in deployed_source_root:
        return False
    deployed_root = (base / Path(*root_value.parts)).resolve()
    if deployed_root != base and base not in deployed_root.parents:
        return False
    files = payload.get("files") if isinstance(payload, dict) else None
    if (
        payload.get("schema_version") != 2
        or payload.get("kind") != "deployed_source_manifest"
        or not isinstance(files, list)
        or not files
        or payload.get("tracked_file_count") != len(files)
    ):
        return False
    audited_entries = audited_source.get("files")
    if not isinstance(audited_entries, list):
        return False
    expected = {item["path"]: item["sha256"] for item in audited_entries}
    observed: dict[str, str] = {}
    digest = hashlib.sha256()
    for item in files:
        if not isinstance(item, dict) or not _sha256(item.get("sha256")):
            return False
        relative = item.get("path")
        if not isinstance(relative, str) or not relative or "\\" in relative:
            return False
        relative_path = PurePosixPath(relative)
        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
            or relative_path.as_posix() != relative
            or relative in observed
        ):
            return False
        deployed_file = (deployed_root / Path(*relative_path.parts)).resolve()
        if deployed_root not in deployed_file.parents or not deployed_file.is_file():
            return False
        actual = hashlib.sha256(deployed_file.read_bytes()).hexdigest()
        if actual != item["sha256"].lower():
            return False
        observed[relative] = actual
    if observed != expected:
        return False
    for relative in sorted(observed):
        digest.update(relative.encode("utf-8") + b"\0" + observed[relative].encode("ascii") + b"\n")
    return digest.hexdigest() == audited_source.get("digest")


def _systemd_execstart(path: Path) -> list[str] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    logical_lines: list[str] = []
    pending = ""
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        pending += stripped[:-1].rstrip() + " " if stripped.endswith("\\") else stripped
        if not stripped.endswith("\\"):
            logical_lines.append(pending.strip())
            pending = ""
    starts = [line.partition("=")[2] for line in logical_lines if line.startswith("ExecStart=")]
    if len(starts) != 1 or "[Service]" not in text:
        return None
    try:
        return shlex.split(starts[0], posix=True)
    except ValueError:
        return None


def _config_camera_scope(config: dict[str, Any]) -> list[str] | None:
    """Use monitored slot views when present; otherwise use configured cameras."""
    cameras = config.get("cameras")
    configured = (
        [camera.get("id") for camera in cameras if isinstance(camera, dict)]
        if isinstance(cameras, list)
        else None
    )
    if not _unique_nonempty_strings(configured):
        return None
    slots = config.get("slots")
    required: list[str] = []
    if isinstance(slots, list):
        for slot in slots:
            if not isinstance(slot, dict) or slot.get("monitored", True) is not True:
                continue
            views = slot.get("views")
            if not isinstance(views, list):
                return None
            for view in views:
                camera_id = view.get("camera_id") if isinstance(view, dict) else None
                if not isinstance(camera_id, str) or camera_id not in configured:
                    return None
                if camera_id not in required:
                    required.append(camera_id)
    return required or configured


def deployment_fingerprint(root: str | Path, report: dict[str, Any] | None) -> dict[str, Any]:
    """Hash supplied deployment artifacts; never pretend unavailable artifacts exist."""
    if report is None:
        return {"status": "NOT_PROVIDED", "digest": None, "artifacts": []}
    if (
        report.get("schema_version") != DEPLOYMENT_EVIDENCE_SCHEMA_VERSION
        or report.get("kind") != "deployment_runtime_evidence"
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": [],
            "reason": "invalid_deployment_evidence_schema",
        }
    bindings = (
        "company_id",
        "site_id",
        "warehouse_id",
        "tested_git_commit",
        "source_fingerprint_digest",
        "target_platform",
        "python_version",
        "python_implementation",
        "python_architecture",
    )
    if any(not isinstance(report.get(field), str) or not report[field] for field in bindings):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": [],
            "reason": "missing_deployment_binding",
        }
    current_source, current_git = source_fingerprint(root), _safe_git(Path(root).resolve())
    if (
        current_source.get("status") != "PASS"
        or report["tested_git_commit"] != current_git.get("head")
        or report["source_fingerprint_digest"] != current_source.get("digest")
        or report["target_platform"] != "linux"
        or report["python_implementation"] != "CPython"
        or report["python_architecture"] != "x86_64"
        or re.fullmatch(r"\d+\.\d+\.\d+", report["python_version"]) is None
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": [],
            "reason": "deployment_source_binding_mismatch",
        }
    for field in ("device_ids", "camera_ids"):
        values = report.get(field)
        if not _unique_nonempty_strings(values):
            return {
                "status": "BLOCKED",
                "digest": None,
                "artifacts": [],
                "reason": f"invalid_deployment_{field}",
            }
    artifacts = report.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": [],
            "reason": "runtime_artifacts_not_provided",
        }
    base, digest, results, ids, roles = Path(root).resolve(), hashlib.sha256(), [], set(), set()
    records: dict[str, tuple[dict[str, Any], Path, str]] = {}
    for item in artifacts:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"]
            or not isinstance(item.get("role"), str)
            or not item["role"]
            or not isinstance(item.get("path"), str)
            or not item["path"]
            or not _runtime_path(item.get("runtime_path"))
            or item["id"] in ids
            or item["role"] in roles
        ):
            return {
                "status": "BLOCKED",
                "digest": None,
                "artifacts": results,
                "reason": "invalid_runtime_artifact",
            }
        path = (base / item["path"]).resolve()
        if base not in path.parents or not path.is_file():
            return {
                "status": "BLOCKED",
                "digest": None,
                "artifacts": results,
                "reason": "runtime_artifact_unavailable",
            }
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        declared = item.get("sha256")
        if not _sha256(declared) or declared.lower() != sha:
            return {
                "status": "BLOCKED",
                "digest": None,
                "artifacts": results,
                "reason": "runtime_artifact_hash_mismatch",
            }
        ids.add(item["id"])
        roles.add(item["role"])
        result = {
            "id": item["id"],
            "role": item["role"],
            "path": item["path"],
            "runtime_path": item["runtime_path"],
            "sha256": sha,
        }
        if "deployed_source_root" in item:
            result["deployed_source_root"] = item["deployed_source_root"]
        results.append(result)
        records[item["role"]] = (item, path, sha)
    if roles != REQUIRED_DEPLOYMENT_ROLES:
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": "required_runtime_artifact_roles_missing",
        }
    source_item, source_path, _source_sha = records["source_archive_or_tree"]
    if (
        source_path.suffix.lower() != ".json"
        or not isinstance(source_item.get("deployed_source_root"), str)
        or not _source_manifest_valid(
            source_path,
            base=base,
            deployed_source_root=source_item["deployed_source_root"],
            audited_source=current_source,
        )
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": "runtime_artifact_role_invalid:source_archive_or_tree",
        }
    native_item, native_path, _native_sha = records["native_extension"]
    version_match = re.fullmatch(r"(?P<major>\d+)\.(?P<minor>\d+)\.\d+", report["python_version"])
    abi_match = _CPYTHON_ABI.search(native_path.name)
    runtime_abi_match = _CPYTHON_ABI.search(PurePosixPath(native_item["runtime_path"]).name)
    if (
        version_match is None
        or abi_match is None
        or runtime_abi_match is None
        or int(abi_match.group("major")) != int(version_match.group("major"))
        or int(abi_match.group("minor")) != int(version_match.group("minor"))
        or runtime_abi_match.groups() != abi_match.groups()
        or not native_path.name.endswith(".so")
        or not _elf64_x86_64_valid(native_path, allowed_types={3})
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": "runtime_artifact_role_invalid:native_extension",
        }
    _python_item, python_path, _python_sha = records["python_executable"]
    if not os.access(python_path, os.X_OK) or not _elf64_x86_64_valid(
        python_path, allowed_types={2, 3}
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": "runtime_artifact_role_invalid:python_executable",
        }
    _config_item, config_path, _config_sha = records["runtime_config"]
    try:
        config = load_toml_text(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, TOMLDecodeError):
        config = None
    config_camera_ids = _config_camera_scope(config) if isinstance(config, dict) else None
    if (
        config_path.suffix.lower() != ".toml"
        or not isinstance(config, dict)
        or not isinstance(config.get("warehouse"), dict)
        or not _unique_nonempty_strings(config_camera_ids)
        or set(config_camera_ids) != set(report["camera_ids"])
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": "runtime_artifact_role_invalid:runtime_config",
        }
    _lock_item, lock_path, lock_sha = records["requirements_lock"]
    source_hashes = {
        item["path"]: item["sha256"] for item in current_source.get("files", [])
    }
    if (
        lock_path.name != "requirements-production.lock"
        or lock_sha != source_hashes.get("requirements-production.lock")
    ):
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": "runtime_artifact_role_invalid:requirements_lock",
        }
    _unit_item, unit_path, _unit_sha = records["systemd_unit"]
    command = _systemd_execstart(unit_path)
    python_runtime = records["python_executable"][0]["runtime_path"]
    config_runtime = records["runtime_config"][0]["runtime_path"]
    if unit_path.suffix != ".service" or not command:
        systemd_reason = "systemd_unit_invalid"
    elif command[0] != python_runtime:
        systemd_reason = "systemd_python_runtime_path_mismatch"
    elif len(command) < 3 or command[1:3] != ["-m", "tunglam_apriltag.webui"]:
        systemd_reason = "systemd_module_mismatch"
    elif command.count("--config") != 1:
        systemd_reason = "systemd_config_argument_missing"
    else:
        config_index = command.index("--config")
        systemd_reason = (
            "systemd_config_runtime_path_mismatch"
            if config_index + 1 >= len(command) or command[config_index + 1] != config_runtime
            else None
        )
    if systemd_reason is not None:
        return {
            "status": "BLOCKED",
            "digest": None,
            "artifacts": results,
            "reason": systemd_reason,
        }
    for field in (*bindings, "device_ids", "camera_ids"):
        value = json.dumps(report[field], separators=(",", ":"), sort_keys=True).encode()
        digest.update(field.encode("ascii") + b"\0" + value + b"\n")
    for item in sorted(results, key=lambda entry: entry["role"]):
        digest.update(json.dumps(item, separators=(",", ":"), sort_keys=True).encode() + b"\n")
    return {
        "status": "PASS",
        "algorithm": "sha256",
        "digest": digest.hexdigest(),
        "source_reconstructed_fingerprint": current_source["digest"],
        "artifacts": results,
        **{field: report[field] for field in (*bindings, "device_ids", "camera_ids")},
    }


def _verify_official_soak_evidence(
    evidence: dict[int, dict[str, Any]],
    *,
    evidence_root: Path,
    required_camera_ids: list[str] | None,
) -> tuple[dict[int, dict[str, Any]], list[str]]:
    """Re-analyze hash-bound raw checkpoints instead of trusting caller summaries."""
    analyzed: dict[int, dict[str, Any]] = {}
    blockers: list[str] = []
    for hours in OFFICIAL_SOAK_HOURS:
        prefix = f"soak_{hours}h"
        envelope = evidence.get(hours)
        if not isinstance(envelope, dict):
            blockers.append(f"{prefix}_evidence_envelope_missing")
            continue
        if (
            envelope.get("schema_version") != OFFICIAL_SOAK_EVIDENCE_SCHEMA_VERSION
            or envelope.get("kind") != "official_soak_evidence"
            or envelope.get("target_hours") != hours
            or isinstance(envelope.get("target_hours"), bool)
        ):
            blockers.append(f"{prefix}_evidence_envelope_invalid")
            continue
        artifact = envelope.get("checkpoint_artifact")
        if (
            not isinstance(artifact, dict)
            or not isinstance(artifact.get("path"), str)
            or not artifact["path"]
            or not _sha256(artifact.get("sha256"))
        ):
            blockers.append(f"{prefix}_checkpoint_artifact_invalid")
            continue
        path = (evidence_root / artifact["path"]).resolve()
        if evidence_root not in path.parents or not path.is_file():
            blockers.append(f"{prefix}_checkpoint_artifact_unavailable")
            continue
        try:
            content = path.read_bytes()
            content_hash = hashlib.sha256(content).hexdigest()
        except OSError:
            blockers.append(f"{prefix}_checkpoint_artifact_unavailable")
            continue
        if content_hash != artifact["sha256"].lower():
            blockers.append(f"{prefix}_checkpoint_hash_mismatch")
            continue
        try:
            checkpoints = parse_checkpoints(content.decode("utf-8"))
            if required_camera_ids is not None and any(
                not isinstance(checkpoint, dict)
                or not isinstance(checkpoint.get("required_camera_ids"), list)
                or sorted(checkpoint["required_camera_ids"]) != sorted(required_camera_ids)
                for checkpoint in checkpoints
            ):
                blockers.append(f"{prefix}_deployment_camera_scope_mismatch")
            report = analyze_soak_checkpoints(
                checkpoints,
                official_soak_policy(
                    hours,
                    required_camera_ids=(
                        tuple(required_camera_ids) if required_camera_ids is not None else None
                    ),
                ),
            )
        except (OSError, UnicodeDecodeError, ValueError, TypeError):
            blockers.append(f"{prefix}_checkpoint_evidence_invalid")
            continue
        analyzed[hours] = report
        report_errors = _official_soak_errors(
            report,
            hours,
            expected_required_camera_ids=required_camera_ids,
        )
        if report_errors:
            blockers.extend(report_errors)
        submitted_summary = envelope.get("summary")
        if submitted_summary is not None and submitted_summary != report:
            blockers.append(f"{prefix}_submitted_summary_mismatch")
    return analyzed, list(dict.fromkeys(blockers))


PHYSICAL_GATE_ARTIFACT_TYPES = {
    "nominal_empty": "operator_labelled_site_observation",
    "nominal_occupied": "operator_labelled_site_observation",
    "occlusion": "operator_labelled_site_observation",
    "wrong_tag": "operator_labelled_site_observation",
    "lighting_glare_blur": "operator_labelled_site_observation",
    "geometry_drift": "operator_labelled_site_observation",
    "disconnect_reconnect": "operator_labelled_site_observation",
    "stale_frozen_frame": "operator_labelled_site_observation",
    "multi_camera_isolation": "operator_labelled_site_observation",
    "wcs_mqtt_no_unsafe_publication": "wcs_mqtt_output_capture",
    "rollback": "rollback_execution_record",
    "operator_rbac_controls": "rbac_test_record",
    "soak_24h": "official_soak_report_24h",
    "soak_48h": "official_soak_report_48h",
    "soak_72h": "official_soak_report_72h",
}


def _operator_observation_gate(payload: dict[str, Any]) -> str | None:
    """Return the one gate supported by one independently validated site scenario."""
    gate = payload.get("gate_id")
    scenario = payload.get("scenario")
    slot_id = payload.get("slot_id")
    camera_id = payload.get("camera_id")
    truth = payload.get("operator_ground_truth")
    operator_gates = {
        name
        for name, artifact_type in PHYSICAL_GATE_ARTIFACT_TYPES.items()
        if artifact_type == "operator_labelled_site_observation"
    }
    if (
        gate not in operator_gates
        or scenario != gate
        or not isinstance(slot_id, str)
        or not slot_id
        or not isinstance(camera_id, str)
        or not camera_id
        or truth not in {"EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"}
    ):
        return None
    if gate == "nominal_empty":
        return gate if truth == "EMPTY" else None
    if gate == "nominal_occupied":
        return gate if truth == "OCCUPIED" else None
    if gate == "occlusion":
        return gate if payload.get("occlusion_observed") is True else None
    if gate == "wrong_tag":
        expected = _non_negative_integer(payload.get("expected_tag_id"))
        detected = _non_negative_integer(payload.get("detected_tag_id"))
        return (
            gate
            if expected is not None and detected is not None and expected != detected
            else None
        )
    if gate == "lighting_glare_blur":
        condition = payload.get("controlled_adverse_condition")
        return gate if condition in {"lighting", "glare", "blur"} else None
    if gate == "geometry_drift":
        status = payload.get("geometry_status")
        displacement = _finite_number(payload.get("controlled_displacement_px"))
        has_geometry_evidence = (
            isinstance(status, str) and status not in {"", "OK"}
        ) or (displacement is not None and displacement > 0)
        return gate if has_geometry_evidence else None
    if gate == "disconnect_reconnect":
        before = payload.get("camera_state_before")
        after = payload.get("camera_state_after")
        return (
            gate
            if isinstance(before, str)
            and before not in {"", "online"}
            and after == "online"
            and payload.get("reconnect_observed") is True
            else None
        )
    if gate == "stale_frozen_frame":
        duration = _finite_number(payload.get("frozen_duration_s"))
        return (
            gate
            if payload.get("stale_frame_detected") is True
            or duration is not None
            and duration > 0
            else None
        )
    if gate == "multi_camera_isolation":
        required = payload.get("required_camera_ids")
        health = payload.get("per_camera_health")
        if (
            not _unique_nonempty_strings(required, minimum=2)
            or not isinstance(health, dict)
            or set(health) != set(required)
            or payload.get("isolation_preserved") is not True
        ):
            return None
        if any(
            not isinstance(health.get(camera), dict)
            or not isinstance(health[camera].get("state"), str)
            or not isinstance(health[camera].get("required"), bool)
            for camera in required
        ):
            return None
        return gate
    return None


def _physical_artifact_supported_gates(
    item: dict[str, Any],
    path: Path,
    report: dict[str, Any],
    soaks: dict[int, dict[str, Any]],
    soak_evidence: dict[int, dict[str, Any]],
    evidence_root: Path,
) -> set[str] | None:
    """Validate typed evidence metadata/content and return only gates it can support."""
    artifact_type = item.get("type")
    start = _parse_timestamp(item.get("start_timestamp"))
    end = _parse_timestamp(item.get("end_timestamp"))
    if not isinstance(artifact_type, str) or start is None or end is None or end < start:
        return None
    if artifact_type.startswith("official_soak_report_"):
        try:
            hours = int(artifact_type.removeprefix("official_soak_report_").removesuffix("h"))
        except ValueError:
            return None
        envelope = soak_evidence.get(hours)
        checkpoint_artifact = (
            envelope.get("checkpoint_artifact") if isinstance(envelope, dict) else None
        )
        if (
            hours not in OFFICIAL_SOAK_HOURS
            or not isinstance(checkpoint_artifact, dict)
            or not isinstance(checkpoint_artifact.get("path"), str)
            or (evidence_root / checkpoint_artifact["path"]).resolve() != path
            or checkpoint_artifact.get("sha256") != item.get("sha256")
            or _official_soak_errors(
                soaks.get(hours),
                hours,
                expected_required_camera_ids=report["camera_ids"],
            )
        ):
            return None
        return {f"soak_{hours}h"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    device_ids = payload.get("device_ids")
    camera_ids = payload.get("camera_ids")
    if (
        payload.get("schema_version") != 1
        or payload.get("kind") != artifact_type
        or payload.get("company_id") != report["company_id"]
        or payload.get("site_id") != report["site_id"]
        or payload.get("warehouse_id") != report["warehouse_id"]
        or not _unique_nonempty_strings(device_ids)
        or not _unique_nonempty_strings(camera_ids)
        or set(device_ids) != set(report["device_ids"])
        or set(camera_ids) != set(report["camera_ids"])
    ):
        return None
    if artifact_type == "operator_labelled_site_observation":
        gate = _operator_observation_gate(payload)
        return {gate} if gate is not None else None
    gate_ids = payload.get("gate_ids")
    if (
        not isinstance(gate_ids, list)
        or not gate_ids
        or any(
            not isinstance(gate, str)
            or PHYSICAL_GATE_ARTIFACT_TYPES.get(gate) != artifact_type
            for gate in gate_ids
        )
    ):
        return None
    return set(gate_ids)


def _physical_checks(
    reports: list[dict[str, Any]],
    *,
    source: dict[str, Any],
    git: dict[str, Any],
    deployment: dict[str, Any],
    evidence_root: Path,
    soaks: dict[int, dict[str, Any]],
    soak_evidence: dict[int, dict[str, Any]],
) -> tuple[set[str], list[str]]:
    completed, invalid = set(), []
    valid_gates = {name for name, _ in FAT_SAT_GATES}
    for index, report in enumerate(reports):
        prefix = f"physical_report_{index}"
        fields = (
            "company_id",
            "site_id",
            "warehouse_id",
            "operator_id",
            "approver_id",
            "tested_git_commit",
            "source_fingerprint_digest",
            "deployment_fingerprint_digest",
            "target_platform",
            "python_version",
        )
        if (
            report.get("schema_version") != PHYSICAL_EVIDENCE_SCHEMA_VERSION
            or report.get("evidence_origin") != "physical_site"
            or report.get("passed") is not True
        ):
            invalid.append(f"{prefix}:invalid_physical_evidence_schema_or_origin")
            continue
        if any(not isinstance(report.get(field), str) or not report[field] for field in fields):
            invalid.append(f"{prefix}:missing_binding_field")
            continue
        if not _unique_nonempty_strings(report.get("device_ids")) or not _unique_nonempty_strings(
            report.get("camera_ids")
        ):
            invalid.append(f"{prefix}:missing_device_or_camera_identifiers")
            continue
        start = _parse_timestamp(report.get("start_timestamp"))
        end = _parse_timestamp(report.get("end_timestamp"))
        if start is None or end is None or end < start:
            invalid.append(f"{prefix}:invalid_test_timestamps")
            continue
        if (
            report["tested_git_commit"] != git.get("head")
            or report["source_fingerprint_digest"] != source.get("digest")
            or report["deployment_fingerprint_digest"] != deployment.get("digest")
            or source.get("status") != "PASS"
            or deployment.get("status") != "PASS"
            or any(
                report[field] != deployment.get(field)
                for field in (
                    "company_id",
                    "site_id",
                    "warehouse_id",
                    "tested_git_commit",
                    "source_fingerprint_digest",
                    "target_platform",
                    "python_version",
                )
            )
            or set(report["device_ids"]) != set(deployment.get("device_ids", []))
            or set(report["camera_ids"]) != set(deployment.get("camera_ids", []))
        ):
            invalid.append(f"{prefix}:release_or_deployment_binding_mismatch")
            continue
        integrity = report.get("attestation_integrity")
        if (
            not isinstance(integrity, dict)
            or integrity.get("status") != ATTESTATION_INTEGRITY
            or integrity.get("signature_verified") is not False
        ):
            invalid.append(f"{prefix}:attestation_integrity_not_explicit")
            continue
        artifacts = report.get("evidence_artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            invalid.append(f"{prefix}:missing_evidence_artifacts")
            continue
        artifact_ids, artifact_error = set(), None
        supported_by_artifact: dict[str, set[str]] = {}
        for item in artifacts:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not item["id"]
                or item["id"] in artifact_ids
                or not isinstance(item.get("path"), str)
                or not item["path"]
                or not _sha256(item.get("sha256"))
                or not isinstance(item.get("type"), str)
                or not item["type"]
            ):
                artifact_error = "invalid_evidence_artifact"
                break
            path = (evidence_root / item["path"]).resolve()
            if evidence_root not in path.parents or not path.is_file():
                artifact_error = "evidence_artifact_unavailable"
                break
            if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"].lower():
                artifact_error = "evidence_artifact_hash_mismatch"
                break
            supported = _physical_artifact_supported_gates(
                item,
                path,
                report,
                soaks,
                soak_evidence,
                evidence_root,
            )
            if supported is None:
                artifact_error = "evidence_artifact_type_or_schema_invalid"
                break
            artifact_ids.add(item["id"])
            supported_by_artifact[item["id"]] = supported
        if artifact_error:
            invalid.append(f"{prefix}:{artifact_error}")
            continue
        checks = report.get("checks")
        if not isinstance(checks, dict):
            invalid.append(f"{prefix}:missing_explicit_gate_results")
            continue
        for name, item in checks.items():
            if (
                name in valid_gates
                and isinstance(item, dict)
                and item.get("passed") is True
                and isinstance(item.get("evidence_artifact_ids"), list)
                and item["evidence_artifact_ids"]
                and all(
                    isinstance(artifact_id, str) and artifact_id in artifact_ids
                    for artifact_id in item["evidence_artifact_ids"]
                )
                and any(
                    name in supported_by_artifact[artifact_id]
                    for artifact_id in item["evidence_artifact_ids"]
                )
            ):
                if name in {"soak_24h", "soak_48h", "soak_72h"}:
                    hours = int(name.split("_")[1][:-1])
                    soak = soaks.get(hours)
                    if _official_soak_errors(
                        soak,
                        hours,
                        expected_required_camera_ids=report["camera_ids"],
                    ):
                        continue
                completed.add(name)
    return completed, invalid


def _dataset_audit(dataset_dir: str | Path | None) -> dict[str, Any]:
    if dataset_dir is None:
        return {
            "status": "NOT_PROVIDED",
            "total": 0,
            "qualification_readiness_gate": {"passed": False, "reasons": ["dataset_not_provided"]},
        }
    try:
        report = audit_samples(read_manifest(dataset_dir))
    except (OSError, ManifestError):
        return {
            "status": "UNAVAILABLE",
            "total": 0,
            "qualification_readiness_gate": {"passed": False, "reasons": ["dataset_unavailable"]},
        }
    report["status"] = "AVAILABLE"
    return report


def build_release_manifest(
    *,
    root: str | Path = ".",
    dataset_dir: str | Path | None = None,
    fault_report: dict[str, Any] | None = None,
    shadow_report: dict[str, Any] | None = None,
    stress_report: dict[str, Any] | None = None,
    soak_reports: dict[int, dict[str, Any]] | None = None,
    physical_reports: list[dict[str, Any]] | None = None,
    deployment_report: dict[str, Any] | None = None,
    evidence_root: str | Path | None = None,
) -> dict[str, Any]:
    """Build a fail-closed readiness decision; it never invents site evidence."""
    repo, audit, fault = (
        Path(root).resolve(),
        _dataset_audit(dataset_dir),
        fault_report or run_fault_injection().to_dict(),
    )
    stress, submitted_soaks = (
        stress_report or run_accelerated_stress(iterations=100),
        soak_reports or {},
    )
    source, git = source_fingerprint(repo), _safe_git(repo)
    deployment = deployment_fingerprint(repo, deployment_report)
    resolved_evidence_root = Path(evidence_root if evidence_root is not None else repo).resolve()
    required_camera_ids = (
        deployment.get("camera_ids") if deployment.get("status") == "PASS" else None
    )
    soaks, soak_blockers = _verify_official_soak_evidence(
        submitted_soaks,
        evidence_root=resolved_evidence_root,
        required_camera_ids=required_camera_ids,
    )
    physical_done, physical_invalid = _physical_checks(
        physical_reports or [],
        source=source,
        git=git,
        deployment=deployment,
        evidence_root=resolved_evidence_root,
        soaks=soaks,
        soak_evidence=submitted_soaks,
    )
    soak_unsafe = any(
        isinstance(report.get("gates"), dict)
        and report["gates"].get("no_unsafe_transitions") is False
        for report in soaks.values()
    )
    metrics = audit.get("release_gate_metrics", {})
    dataset_false_empty = _non_negative_integer(metrics.get("false_empty", 0))
    fault_unsafe = _non_negative_integer(
        fault.get("release_metrics", {}).get("unsafe_empty_transitions")
        if isinstance(fault.get("release_metrics"), dict)
        else None
    )
    stress_unsafe = _non_negative_integer(stress.get("unsafe_empty_transitions"))
    local_report_errors = []
    if fault.get("passed") is not True or fault_unsafe is None:
        local_report_errors.append("phase6_fault_injection_report_invalid")
    if stress.get("passed") is not True or stress_unsafe is None:
        local_report_errors.append("phase8_accelerated_stress_report_invalid")
    if dataset_false_empty is None:
        local_report_errors.append("dataset_false_empty_metric_invalid")
    unsafe_empty = (
        (dataset_false_empty or 0) > 0
        or (fault_unsafe or 0) > 0
        or (stress_unsafe or 0) > 0
        or soak_unsafe
    )
    local_ok = (
        fault.get("passed") is True
        and stress.get("passed") is True
        and not unsafe_empty
        and not soak_blockers
        and not local_report_errors
    )
    checklist = [
        {
            "id": name,
            "label": label,
            "mandatory_physical": True,
            "status": "PASS" if name in physical_done else "MISSING",
        }
        for name, label in FAT_SAT_GATES
    ]
    blockers = (
        ([] if not unsafe_empty else ["unsafe_false_empty_evidence"])
        + ([] if fault.get("passed") is True else ["phase6_fault_injection_failed"])
        + ([] if stress.get("passed") is True else ["phase8_accelerated_stress_failed"])
        + soak_blockers
        + local_report_errors
        + physical_invalid
    )
    blockers.extend(
        f"missing_physical_gate:{item['id']}" for item in checklist if item["status"] != "PASS"
    )
    engineering_status = ENGINEERING_RC_READY if local_ok else "ENGINEERING_RC_BLOCKED"
    # This repository has no trusted identity/signature verifier.  A self-declared
    # JSON can establish only review readiness, never an automatic release approval.
    status = (
        SITE_VALIDATION_REVIEW_REQUIRED if local_ok and not blockers else SITE_VALIDATION_BLOCKED
    )
    return {
        "schema_version": RELEASE_MANIFEST_VERSION,
        "kind": "fat_sat_release_candidate_manifest",
        "status": status,
        "engineering_status": engineering_status,
        "release_eligible": False,
        "release_semantics": (
            "Bound evidence can reach SITE_VALIDATION_REVIEW_REQUIRED only; final "
            "trusted approval is external/manual until a verified approval mechanism exists."
        ),
        "attestation_integrity_semantics": (
            "Artifact hashes bind declared evidence but are not cryptographic "
            "signatures or proof of author identity."
        ),
        "blockers": blockers,
        "dataset_audit": audit,
        "evidence": {
            "phase6_fault_injection": _report_summary(fault),
            "phase7_shadow": _report_summary(shadow_report),
            "phase8_accelerated_stress": _report_summary(stress),
            "real_time_soaks": {
                str(hours): _report_summary(soaks.get(hours)) for hours in (24, 48, 72)
            },
        },
        "fat_sat_checklist": checklist,
        "source": {"fingerprint": source, "git": git},
        "deployment": deployment,
    }


def export_release_manifest(path: str | Path, manifest: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

