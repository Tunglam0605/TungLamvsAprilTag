"""Safety-oriented, descriptive qualification metrics (not confidence claims)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from statistics import median

from .models import GroundTruthState, PredictionState, RecognitionSample


@dataclass(frozen=True)
class ReleaseGate:
    passed: bool
    reasons: tuple[str, ...]


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * percentile / 100
    low, high = int(index), min(int(index) + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)


def _counts(items: list[RecognitionSample]) -> dict[str, object]:
    decisive = [
        (s.ground_truth, s.prediction)
        for s in items
        if s.ground_truth != GroundTruthState.UNKNOWN
        and s.prediction in {PredictionState.EMPTY, PredictionState.OCCUPIED}
    ]
    false_empty = sum(
        g == GroundTruthState.OCCUPIED and p == PredictionState.EMPTY for g, p in decisive
    )
    false_occupied = sum(
        g == GroundTruthState.EMPTY and p == PredictionState.OCCUPIED for g, p in decisive
    )
    correct = sum((g.value == p.value) for g, p in decisive)
    wrong_tag_accepted = sum(
        s.expected_tag_id is not None
        and s.detected_tag_id is not None
        and s.expected_tag_id != s.detected_tag_id
        and s.prediction == PredictionState.EMPTY
        for s in items
    )
    latencies = [float(s.latency_ms) for s in items if s.latency_ms is not None]
    return {
        "total": len(items),
        "decisive_total": len(decisive),
        "correct": correct,
        "false_empty": false_empty,
        "false_occupied": false_occupied,
        "truth_unknown": sum(s.ground_truth == GroundTruthState.UNKNOWN for s in items),
        "prediction_unknown": sum(s.prediction == PredictionState.UNKNOWN for s in items),
        "prediction_fault": sum(s.prediction == PredictionState.FAULT for s in items),
        "wrong_tag_accepted": wrong_tag_accepted,
        "accuracy_decisive": correct / len(decisive) if decisive else None,
        "latency_ms": {
            "count": len(latencies),
            "p50": median(latencies) if latencies else None,
            "p95": _percentile(latencies, 95),
            "max": max(latencies) if latencies else None,
        },
    }


def evaluate(samples: Iterable[RecognitionSample]) -> dict[str, object]:
    items = list(samples)
    result = _counts(items)
    for key, attribute in (("per_camera", "camera_id"), ("per_slot", "slot_id")):
        groups: dict[str, list[RecognitionSample]] = {}
        for sample in items:
            groups.setdefault(str(getattr(sample, attribute)), []).append(sample)
        result[key] = {name: _counts(group) for name, group in groups.items()}
    return result


def release_gate(report: dict[str, object]) -> ReleaseGate:
    reasons = []
    if report["false_empty"] != 0:
        reasons.append("false_empty must be zero")
    if report["wrong_tag_accepted"] != 0:
        reasons.append("wrong-tag accepted must be zero")
    return ReleaseGate(not reasons, tuple(reasons))


def report_dict(report: dict[str, object]) -> dict[str, object]:
    result = dict(report)
    result["release_gate"] = asdict(release_gate(report))
    return result

