"""Command line interface for offline qualification datasets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .audit import audit_samples
from .fault_injection import run_fault_injection
from .manifest import MANIFEST_NAME, append_sample, read_manifest
from .metrics import evaluate, report_dict
from .release import build_release_manifest, export_release_manifest
from .replay import replay_samples
from .shadow import FullAprilTagMarginPolicy, compare_policies
from .stress import (
    DEFAULT_MEMORY_GROWTH_TOLERANCE_BYTES,
    OFFICIAL_MAX_RECONNECTS_PER_HOUR,
    analyze_soak_checkpoints,
    official_soak_policy,
    read_checkpoints,
    run_accelerated_stress,
)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tunglam_apriltag.qualification")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("summary", "replay", "audit", "shadow"):
        command = sub.add_parser(name)
        command.add_argument("dataset_dir")
        command.add_argument("--json", action="store_true")
    replay = sub.choices["replay"]
    replay.add_argument("--family", default="tagStandard41h12")
    replay.add_argument("--minimum-decision-margin", type=float, default=35.0)
    replay.add_argument("--threads", type=int, default=4)
    replay.add_argument("--quad-decimate", type=float, default=1.0)
    replay.add_argument("--missing-tag-policy", choices=("unknown", "occupied"), default="unknown")
    replay.add_argument(
        "--output-manifest", help="new JSONL filename; source manifest is never overwritten"
    )
    shadow = sub.choices["shadow"]
    shadow.add_argument(
        "--baseline-margin",
        type=float,
        default=35.0,
        help="offline baseline full-AprilTag margin (default: 35)",
    )
    shadow.add_argument(
        "--candidate-margin",
        type=float,
        action="append",
        required=True,
        help="offline candidate full-AprilTag margin; repeat for alternatives",
    )
    shadow.add_argument("--tuning-session", action="append", default=[])
    shadow.add_argument("--validation-session", action="append", default=[])
    faults = sub.add_parser("fault-injection", help="run local deterministic safety fault tests")
    faults.add_argument(
        "--workdir", help="optional local directory for disposable recorder artifacts"
    )
    faults.add_argument("--json", action="store_true")
    stress = sub.add_parser("stress", help="run local accelerated deterministic stress only")
    stress.add_argument("--workdir", help="optional local directory for disposable artifacts")
    stress.add_argument("--iterations", type=int, default=1_000)
    stress.add_argument("--retention-records", type=int, default=32)
    stress.add_argument("--json", action="store_true")
    soak = sub.add_parser("soak-analyze", help="analyze timestamped real-time soak checkpoints")
    soak.add_argument("checkpoints", help="JSON array or JSONL checkpoint evidence file")
    soak.add_argument("--target-hours", type=float, required=True, choices=(24.0, 48.0, 72.0))
    soak.add_argument("--memory-growth-tolerance-bytes", type=int, default=64 * 1024 * 1024)
    soak.add_argument("--max-recorder-drops", type=int, default=0)
    soak.add_argument("--max-recorder-failures", type=int, default=0)
    soak.add_argument("--max-recorder-retention-failures", type=int, default=0)
    soak.add_argument(
        "--max-reconnects-per-hour",
        type=float,
        default=2.0,
        help="maximum required-camera reconnect rate (default: 2/hour)",
    )
    soak.add_argument(
        "--required-camera-id",
        action="append",
        default=None,
        help="override checkpoint warehouse camera scope; repeat per camera",
    )
    soak.add_argument("--json", action="store_true")
    release = sub.add_parser(
        "release-candidate", help="export evidence-only FAT/SAT release readiness JSON"
    )
    release.add_argument(
        "--dataset-dir",
        default="data/qualification/live",
        help="current real qualification dataset (default: data/qualification/live)",
    )
    release.add_argument("--fault-report", help="Phase 6 JSON report (defaults to a local run)")
    release.add_argument("--shadow-report", help="optional Phase 7 JSON report")
    release.add_argument("--stress-report", help="Phase 8 JSON report (defaults to a local run)")
    release.add_argument("--soak-24h-report")
    release.add_argument("--soak-48h-report")
    release.add_argument("--soak-72h-report")
    release.add_argument(
        "--physical-evidence",
        action="append",
        default=[],
        help="explicit physical-site FAT/SAT attestation JSON; repeat as needed",
    )
    release.add_argument(
        "--deployment-report",
        help="deployment runtime evidence JSON bound to the current source tree",
    )
    release.add_argument(
        "--evidence-root",
        help="trusted local root containing referenced physical evidence artifacts",
    )
    release.add_argument("--output", required=True, help="release-candidate manifest JSON output")
    args = parser.parse_args()
    if args.command == "release-candidate":

        def read_report(path: str | None):
            if path is None:
                return None
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                parser.error(f"evidence report must be a JSON object: {path}")
            return payload

        manifest = build_release_manifest(
            dataset_dir=args.dataset_dir,
            fault_report=read_report(args.fault_report),
            shadow_report=read_report(args.shadow_report),
            stress_report=read_report(args.stress_report),
            soak_reports={
                hours: report
                for hours, path in (
                    (24, args.soak_24h_report),
                    (48, args.soak_48h_report),
                    (72, args.soak_72h_report),
                )
                if (report := read_report(path)) is not None
            },
            physical_reports=[read_report(path) for path in args.physical_evidence],
            deployment_report=read_report(args.deployment_report),
            evidence_root=args.evidence_root,
        )
        export_release_manifest(args.output, manifest)
        print(
            "release candidate: "
            f"{manifest['status']}; engineering: {manifest['engineering_status']}"
        )
        print(f"manifest: {args.output}")
        return
    if args.command == "fault-injection":
        report = run_fault_injection(args.workdir).to_dict()
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            metrics = report["release_metrics"]
            print(
                "local fault injection: "
                + ("PASS" if report["passed"] else "FAIL")
                + f"; scenarios: {metrics['scenarios_passed']}/{metrics['scenarios_total']}"
            )
            print("physical validation remains required")
        return
    if args.command == "stress":
        report = run_accelerated_stress(
            args.workdir, iterations=args.iterations, retention_records=args.retention_records
        )
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(
                "accelerated deterministic stress: "
                + ("PASS" if report["passed"] else "FAIL")
                + f"; iterations: {report['iterations']}"
            )
            print("local CI stress only; it is not a 24/48/72-hour soak result")
        return
    if args.command == "soak-analyze":
        if (
            args.memory_growth_tolerance_bytes != DEFAULT_MEMORY_GROWTH_TOLERANCE_BYTES
            or args.max_recorder_drops != 0
            or args.max_recorder_failures != 0
            or args.max_recorder_retention_failures != 0
            or args.max_reconnects_per_hour != OFFICIAL_MAX_RECONNECTS_PER_HOUR
        ):
            parser.error("official soak policy cannot be weakened or overridden")
        report = analyze_soak_checkpoints(
            read_checkpoints(args.checkpoints),
            official_soak_policy(
                int(args.target_hours),
                required_camera_ids=(
                    tuple(args.required_camera_id) if args.required_camera_id else None
                ),
            ),
        )
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(
                f"{args.target_hours:g}h real-time soak evidence: {report['status']}; "
                f"observed: {report['observed_duration_s']} s"
            )
            if report["reasons"]:
                print("reasons: " + ", ".join(report["reasons"]))
        return
    samples = list(read_manifest(args.dataset_dir))
    if args.command == "shadow":
        baseline = FullAprilTagMarginPolicy(args.baseline_margin, name="baseline_full_margin")
        candidates = [FullAprilTagMarginPolicy(value) for value in args.candidate_margin]
        report = compare_policies(
            samples,
            baseline,
            candidates,
            tuning_sessions=args.tuning_session,
            validation_sessions=args.validation_session,
        )
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            recommendation = report["recommendation"]
            print("offline shadow comparison; production was not changed")
            print(f"recommendation: {recommendation['status']}")
            if recommendation["policy"]:
                print(f"policy: {recommendation['policy']['name']}")
            print("reasons: " + ", ".join(recommendation["reasons"]))
        return
    if args.command == "audit":
        report = audit_samples(samples)
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            missing = report["missing_minimum_scenario_coverage"]
            print(f"samples: {report['total']}; missing minimum scenarios: {len(missing)}")
            if missing:
                print("missing: " + ", ".join(missing))
            readiness = report["qualification_readiness_gate"]
            print("qualification readiness gate: " + ("PASS" if readiness["passed"] else "FAIL"))
            if readiness["reasons"]:
                print("reasons: " + ", ".join(readiness["reasons"]))
            safety = report["release_gate_metrics"]["release_gate"]["passed"]
            print("safety release sub-gate: " + ("PASS" if safety else "FAIL"))
        return
    if args.command == "replay":
        samples = replay_samples(
            args.dataset_dir,
            samples,
            family=args.family,
            minimum_decision_margin=args.minimum_decision_margin,
            threads=args.threads,
            quad_decimate=args.quad_decimate,
            missing_tag_policy=args.missing_tag_policy,
        )
        if args.output_manifest:
            output = Path(args.output_manifest)
            if output.name == MANIFEST_NAME or output.is_absolute() or ".." in output.parts:
                parser.error(
                    "--output-manifest must be a new relative filename, not manifest.jsonl"
                )
            for sample in samples:
                append_sample(args.dataset_dir, sample, output.as_posix())
    report = report_dict(evaluate(samples))
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        summary = (
            f"samples: {report['total']}; correct: {report['correct']}; "
            f"false_empty: {report['false_empty']}; "
            f"false_occupied: {report['false_occupied']}"
        )
        print(summary)
        print(f"release gate: {'PASS' if report['release_gate']['passed'] else 'FAIL'}")


if __name__ == "__main__":
    main()

