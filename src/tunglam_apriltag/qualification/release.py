"""Evidence-only FAT/SAT and release-candidate readiness aggregation.

This module is intentionally separate from the monitoring runtime.  It can
summarize local engineering evidence, but only an explicit, supplied physical
site attestation may satisfy a mandatory FAT/SAT gate.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from .audit import audit_samples
from .fault_injection import run_fault_injection
from .manifest import ManifestError, read_manifest
from .stress import run_accelerated_stress

RELEASE_MANIFEST_VERSION = 1
ENGINEERING_RC_READY = "ENGINEERING_RC_READY"
SITE_VALIDATION_BLOCKED = "SITE_VALIDATION_BLOCKED"
RELEASE_ELIGIBLE = "RELEASE_ELIGIBLE"
SAFE_EVIDENCE_STATUSES = {
    "PASS",
    "FAIL",
    "INSUFFICIENT",
    "INVALID",
    "NOT_PROVIDED",
    "REJECTED",
    "RECOMMENDED",
}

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


def _safe_git(root: Path) -> dict[str, Any]:
    def run(*args: str) -> str | None:
        try:
            return (
                subprocess.run(
                    ["git", *args], cwd=root, check=True, capture_output=True, text=True
                ).stdout.strip()
                or None
            )
        except (OSError, subprocess.CalledProcessError):
            return None

    branch, head = run("branch", "--show-current"), run("rev-parse", "HEAD")
    dirty = run("status", "--porcelain")
    return {"available": head is not None, "branch": branch, "head": head, "dirty": bool(dirty)}


def source_fingerprint(root: str | Path) -> dict[str, Any]:
    """Hash relevant source/docs/config bytes without exporting their contents."""
    base = Path(root).resolve()
    files: list[Path] = []
    for directory, patterns in (
        ("src", ("*.py",)),
        ("docs", ("*.md",)),
        ("", ("*.toml", "*.yaml", "*.yml")),
    ):
        target = base / directory
        if not target.is_dir():
            continue
        for pattern in patterns:
            files.extend(path for path in target.rglob(pattern) if path.is_file())
    # JSON is deliberately excluded: it commonly holds captured evidence and may contain secrets.
    files = sorted(set(files), key=lambda path: path.relative_to(base).as_posix())
    digest = hashlib.sha256()
    entries = []
    for path in files:
        relative = path.relative_to(base).as_posix()
        content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        digest.update(relative.encode("utf-8") + b"\0" + content_hash.encode("ascii") + b"\n")
        entries.append({"path": relative, "sha256": content_hash})
    return {"algorithm": "sha256", "digest": digest.hexdigest(), "files": entries}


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
    """Keep a status summary, never copying untrusted evidence text into exports."""
    if report is None:
        return {"status": default, "passed": False}
    reasons = report.get("reasons", [])
    status = report.get("status")
    status = status if isinstance(status, str) and status in SAFE_EVIDENCE_STATUSES else None
    return {
        "status": status or ("PASS" if report.get("passed") is True else "FAIL"),
        "passed": report.get("passed") is True,
        "reason_count": len(reasons) if isinstance(reasons, list) else 0,
    }


def _physical_checks(reports: list[dict[str, Any]]) -> set[str]:
    """Return only explicitly attested physical checks; local reports never qualify."""
    completed: set[str] = set()
    valid = {name for name, _ in FAT_SAT_GATES}
    for report in reports:
        if report.get("evidence_origin") != "physical_site" or report.get("passed") is not True:
            continue
        checks = report.get("checks")
        if not isinstance(checks, dict):
            continue
        for name, item in checks.items():
            if name in valid and (
                item is True or isinstance(item, dict) and item.get("passed") is True
            ):
                completed.add(name)
    return completed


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
) -> dict[str, Any]:
    """Build a machine-readable local readiness decision, never inventing site evidence."""
    repo = Path(root).resolve()
    audit = _dataset_audit(dataset_dir)
    fault = fault_report or run_fault_injection().to_dict()
    stress = stress_report or run_accelerated_stress(iterations=100)
    soaks = soak_reports or {}
    physical_done = _physical_checks(physical_reports or [])
    checklist = [
        {
            "id": name,
            "label": label,
            "mandatory_physical": True,
            "status": "PASS" if name in physical_done else "MISSING",
        }
        for name, label in FAT_SAT_GATES
    ]
    metrics = audit.get("release_gate_metrics", {})
    unsafe_empty = (
        metrics.get("false_empty", 0) > 0
        or fault.get("release_metrics", {}).get("unsafe_empty_transitions", 0) > 0
        or stress.get("unsafe_empty_transitions", 0) > 0
        or any(report.get("gates", {}).get("unsafe_empty") is False for report in soaks.values())
    )
    local_ok = bool(fault.get("passed")) and bool(stress.get("passed")) and not unsafe_empty
    engineering_status = ENGINEERING_RC_READY if local_ok else "ENGINEERING_RC_BLOCKED"
    blockers: list[str] = []
    if unsafe_empty:
        blockers.append("unsafe_false_empty_evidence")
    if not fault.get("passed"):
        blockers.append("phase6_fault_injection_failed")
    if not stress.get("passed"):
        blockers.append("phase8_accelerated_stress_failed")
    for item in checklist:
        if item["status"] != "PASS":
            blockers.append(f"missing_physical_gate:{item['id']}")
    status = RELEASE_ELIGIBLE if local_ok and not blockers else SITE_VALIDATION_BLOCKED
    acceptance = [
        "phase6_local_fault_injection_passed" if fault.get("passed") else "phase6_not_accepted",
        "phase8_accelerated_stress_passed" if stress.get("passed") else "phase8_not_accepted",
    ]
    if audit.get("qualification_readiness_gate", {}).get("passed"):
        acceptance.append("dataset_readiness_gate_passed")
    if shadow_report is not None:
        acceptance.append("phase7_shadow_evidence_provided")
    return {
        "schema_version": RELEASE_MANIFEST_VERSION,
        "kind": "fat_sat_release_candidate_manifest",
        "status": status,
        "engineering_status": engineering_status,
        "release_eligible": status == RELEASE_ELIGIBLE,
        "release_semantics": (
            "RELEASE_ELIGIBLE requires every mandatory physical FAT/SAT gate; local or "
            "synthetic evidence cannot satisfy one."
        ),
        "acceptance_reasons": acceptance,
        "blockers": blockers,
        "dataset_audit": audit,
        "evidence": {
            "phase6_fault_injection": _report_summary(fault),
            "phase7_shadow": _report_summary(shadow_report, default="NOT_PROVIDED"),
            "phase8_accelerated_stress": _report_summary(stress),
            "real_time_soaks": {
                str(hours): _report_summary(soaks.get(hours)) for hours in (24, 48, 72)
            },
        },
        "fat_sat_checklist": checklist,
        "source": {"fingerprint": source_fingerprint(repo), "git": _safe_git(repo)},
    }


def export_release_manifest(path: str | Path, manifest: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
