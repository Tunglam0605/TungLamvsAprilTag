"""Deterministic, offline-only recognition policy comparison.

This module consumes immutable qualification samples and returns a report.  It
does not import runtime configuration, camera workers, MQTT, or the occupancy
FSM, and it deliberately has no facility for writing a selected policy back to
production.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from .metrics import evaluate
from .models import PredictionState, RecognitionSample


@dataclass(frozen=True)
class RecordedPredictionPolicy:
    """Score the prediction already stored in a manifest (the baseline)."""

    name: str = "recorded_prediction"
    kind: str = "recorded_prediction"

    def predict(self, sample: RecognitionSample) -> PredictionState:
        return sample.prediction

    def describe(self) -> dict[str, object]:
        return {"name": self.name, "kind": self.kind}


@dataclass(frozen=True)
class FullAprilTagMarginPolicy:
    """Offline full-AprilTag margin candidate based on stored detector evidence."""

    minimum_decision_margin: float
    name: str | None = None
    kind: str = "full_apriltag_minimum_decision_margin"

    def __post_init__(self) -> None:
        if self.minimum_decision_margin < 0:
            raise ValueError("minimum_decision_margin must be non-negative")
        if self.name is None:
            object.__setattr__(self, "name", f"full_margin_{self.minimum_decision_margin:g}")

    def predict(self, sample: RecognitionSample) -> PredictionState:
        # No detector evidence means this candidate makes no new assertion.
        if sample.expected_tag_id is None or sample.detected_tag_id is None:
            return sample.prediction
        if sample.detected_tag_id != sample.expected_tag_id:
            return PredictionState.UNKNOWN
        if sample.decision_margin is None:
            return PredictionState.UNKNOWN
        return (
            PredictionState.EMPTY
            if sample.decision_margin >= self.minimum_decision_margin
            else PredictionState.UNKNOWN
        )

    def describe(self) -> dict[str, object]:
        return {
            "name": self.name,
            "kind": self.kind,
            "minimum_decision_margin": self.minimum_decision_margin,
        }


@dataclass(frozen=True)
class PartialTagThresholdPolicy:
    """Metadata-only partial-bit candidate; never an operational threshold change."""

    minimum_matched_bits: int
    name: str | None = None
    kind: str = "partial_tag_minimum_matched_bits_metadata_only"

    def __post_init__(self) -> None:
        if self.minimum_matched_bits < 0:
            raise ValueError("minimum_matched_bits must be non-negative")
        if self.name is None:
            object.__setattr__(self, "name", f"partial_bits_{self.minimum_matched_bits}")

    def predict(self, sample: RecognitionSample) -> PredictionState:
        evidence = (sample.readable_bits, sample.matched_bits, sample.mismatched_bits)
        if any(value is None for value in evidence):
            return sample.prediction
        assert sample.readable_bits is not None
        assert sample.matched_bits is not None
        assert sample.mismatched_bits is not None
        if (
            sample.readable_bits >= self.minimum_matched_bits
            and sample.matched_bits >= self.minimum_matched_bits
            and sample.mismatched_bits == 0
        ):
            return PredictionState.EMPTY
        return PredictionState.UNKNOWN

    def describe(self) -> dict[str, object]:
        return {
            "name": self.name,
            "kind": self.kind,
            "minimum_matched_bits": self.minimum_matched_bits,
            "metadata_only": True,
        }


def _policy_name(policy: object) -> str:
    name = getattr(policy, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError("every shadow policy needs a non-empty name")
    return name


def _policy_description(policy: object) -> dict[str, object]:
    describe = getattr(policy, "describe", None)
    if callable(describe):
        return dict(describe())
    return {"name": _policy_name(policy), "kind": type(policy).__name__}


def _prediction(policy: object, sample: RecognitionSample) -> PredictionState:
    predict = getattr(policy, "predict", None)
    if not callable(predict):
        raise ValueError("shadow policy must provide predict(sample)")
    prediction = predict(sample)
    if not isinstance(prediction, PredictionState):
        raise ValueError("shadow policy predict(sample) must return PredictionState")
    return prediction


def score_policy(samples: Iterable[RecognitionSample], policy: object) -> dict[str, object]:
    """Score a policy against labels without altering the supplied samples."""
    scored = [replace(sample, prediction=_prediction(policy, sample)) for sample in samples]
    return evaluate(scored)


def _delta(baseline: dict[str, object], candidate: dict[str, object]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key in (
        "total",
        "decisive_total",
        "correct",
        "false_empty",
        "false_occupied",
        "truth_unknown",
        "prediction_unknown",
        "prediction_fault",
        "wrong_tag_accepted",
        "accuracy_decisive",
    ):
        before, after = baseline.get(key), candidate.get(key)
        result[key] = after - before if before is not None and after is not None else None
    return result


def _comparison(baseline: dict[str, object], candidate: dict[str, object]) -> dict[str, object]:
    return {"baseline": baseline, "candidate": candidate, "delta": _delta(baseline, candidate)}


def _by_attribute(
    samples: Sequence[RecognitionSample], baseline: object, candidate: object, attribute: str
) -> dict[str, object]:
    groups: dict[str, list[RecognitionSample]] = {}
    for sample in samples:
        value = getattr(sample, attribute)
        name = str(value) if value not in (None, "") else "UNSPECIFIED"
        groups.setdefault(name, []).append(sample)
    return {
        name: _comparison(score_policy(group, baseline), score_policy(group, candidate))
        for name, group in sorted(groups.items())
    }


def _metadata_value(sample: RecognitionSample, keys: tuple[str, ...]) -> str | None:
    for source in (sample.capture_metadata, sample.extra):
        if not isinstance(source, dict):
            continue
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _cohort_partition(
    samples: Sequence[RecognitionSample],
    tuning_sessions: Sequence[str],
    validation_sessions: Sequence[str],
) -> tuple[list[RecognitionSample], list[RecognitionSample], dict[str, object]]:
    tuning_requested = set(tuning_sessions)
    validation_requested = set(validation_sessions)
    overlap = sorted(tuning_requested & validation_requested)
    sessions = [
        _metadata_value(sample, ("qualification_session_id", "capture_session_id", "session_id"))
        for sample in samples
    ]
    cohorts = [_metadata_value(sample, ("qualification_cohort", "cohort")) for sample in samples]
    if tuning_requested or validation_requested:
        tuning = [
            sample for sample, session in zip(samples, sessions) if session in tuning_requested
        ]
        validation = [
            sample for sample, session in zip(samples, sessions) if session in validation_requested
        ]
        mode = "explicit_sessions"
        tuning_session_values = tuning_requested
        validation_session_values = validation_requested
    else:
        tuning = [
            sample
            for sample, cohort in zip(samples, cohorts)
            if cohort is not None and cohort.lower() == "tuning"
        ]
        validation = [
            sample
            for sample, cohort in zip(samples, cohorts)
            if cohort is not None and cohort.lower() == "validation"
        ]
        mode = "manifest_cohorts"
        tuning_session_values = {
            session
            for cohort, session in zip(cohorts, sessions)
            if cohort is not None and cohort.lower() == "tuning" and session is not None
        }
        validation_session_values = {
            session
            for cohort, session in zip(cohorts, sessions)
            if cohort is not None and cohort.lower() == "validation" and session is not None
        }
    shared_ids = sorted(tuning_session_values & validation_session_values)
    reasons: list[str] = []
    if overlap or shared_ids:
        reasons.append("tuning_validation_session_overlap")
    if not tuning:
        reasons.append("missing_tuning_cohort")
    if not validation:
        reasons.append("missing_validation_cohort")
    return tuning, validation, {
        "mode": mode,
        "tuning_samples": len(tuning),
        "validation_samples": len(validation),
        "tuning_sessions": sorted(tuning_session_values),
        "validation_sessions": sorted(validation_session_values),
        "leakage_risk": bool(overlap or shared_ids),
        "reasons": reasons,
    }


def _rank(metrics: dict[str, object], name: str) -> tuple[object, ...]:
    accuracy = metrics["accuracy_decisive"]
    return (
        metrics["false_occupied"],
        metrics["prediction_unknown"],
        metrics["prediction_fault"],
        -(accuracy if accuracy is not None else -1.0),
        -metrics["decisive_total"],
        name,
    )


def compare_policies(
    samples: Iterable[RecognitionSample],
    baseline: object,
    candidates: Iterable[object],
    *,
    tuning_sessions: Sequence[str] = (),
    validation_sessions: Sequence[str] = (),
) -> dict[str, object]:
    """Compare offline policies and return an operator-review recommendation.

    Candidate selection is evaluated on the validation cohort only.  A missing
    or overlapping tuning/validation cohort makes every otherwise-safe result
    insufficient evidence; no threshold is written or applied.
    """
    items = list(samples)
    candidate_list = sorted(list(candidates), key=_policy_name)
    names = [_policy_name(policy) for policy in candidate_list]
    if len(set(names)) != len(names):
        raise ValueError("shadow policy names must be unique")
    tuning, validation, cohort_info = _cohort_partition(
        items, tuning_sessions, validation_sessions
    )
    baseline_all = score_policy(items, baseline)
    baseline_tuning = score_policy(tuning, baseline)
    baseline_validation = score_policy(validation, baseline)
    comparisons = []
    for candidate in candidate_list:
        candidate_all = score_policy(items, candidate)
        candidate_tuning = score_policy(tuning, candidate)
        candidate_validation = score_policy(validation, candidate)
        # A safety failure anywhere in the retained evidence rejects a candidate;
        # validation is used for ranking only after that hard gate has passed.
        unsafe = (
            candidate_all["false_empty"] != 0
            or candidate_all["wrong_tag_accepted"] != 0
        )
        ranking_metrics = candidate_validation if validation else candidate_all
        if unsafe:
            status = "REJECTED"
            reasons = ["false_empty_or_wrong_tag_accepted"]
        elif cohort_info["reasons"]:
            status = "INSUFFICIENT_EVIDENCE"
            reasons = list(cohort_info["reasons"])
        else:
            status = "ELIGIBLE_FOR_OPERATOR_REVIEW"
            reasons = ["offline_shadow_result_only_no_production_change"]
        comparisons.append(
            {
                "policy": _policy_description(candidate),
                "status": status,
                "reasons": reasons,
                "overall": _comparison(baseline_all, candidate_all),
                "tuning": _comparison(baseline_tuning, candidate_tuning),
                "validation": _comparison(baseline_validation, candidate_validation),
                "per_camera": _by_attribute(items, baseline, candidate, "camera_id"),
                "per_slot": _by_attribute(items, baseline, candidate, "slot_id"),
                "per_scenario": _by_attribute(items, baseline, candidate, "scenario"),
                "_rank": _rank(ranking_metrics, _policy_name(candidate)),
            }
        )
    eligible = [item for item in comparisons if item["status"] == "ELIGIBLE_FOR_OPERATOR_REVIEW"]
    safe_insufficient = [item for item in comparisons if item["status"] == "INSUFFICIENT_EVIDENCE"]
    selected = min(
        eligible or safe_insufficient or comparisons,
        key=lambda item: item["_rank"],
        default=None,
    )
    if selected is None:
        recommendation = {
            "status": "INSUFFICIENT_EVIDENCE",
            "reasons": ["no_candidate_policies"],
            "policy": None,
        }
    else:
        recommendation = {
            "status": selected["status"],
            "reasons": selected["reasons"],
            "policy": selected["policy"],
            "ranking": {
                "objective": [
                    "false_occupied",
                    "prediction_unknown",
                    "prediction_fault",
                    "accuracy_decisive_desc",
                    "decisive_coverage_desc",
                    "policy_name_asc",
                ],
                "deterministic_rank": list(selected["_rank"]),
            },
        }
    for item in comparisons:
        item.pop("_rank")
    return {
        "offline_only": True,
        "production_config_mutated": False,
        "baseline_policy": _policy_description(baseline),
        "cohorts": cohort_info,
        "comparisons": comparisons,
        "recommendation": recommendation,
    }

