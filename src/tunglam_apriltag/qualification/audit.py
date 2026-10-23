"""Coverage audit for operator-labeled qualification datasets.

This module only describes the evidence present in a manifest. It never infers
ground truth, quality, fault results, or scenario labels from detector metadata.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from .metrics import evaluate, report_dict
from .models import RecognitionSample

# These are documented, opt-in operator labels, not schema-enforced values.
# Exact matching keeps an audit from silently reclassifying site evidence.
MINIMUM_SCENARIOS = (
    "nominal_empty",
    "nominal_occupied",
    "occlusion",
    "lighting_glare_blur",
    "wrong_tag",
    "geometry_drift",
    "disconnect_reconnect",
    "stale_frozen_frame",
    "soak_24h",
    "soak_48h",
    "soak_72h",
)


def _counts(values: Iterable[str | None], missing_name: str) -> dict[str, int]:
    """Return stable output buckets without changing source-record labels."""
    counts = Counter(value if value not in (None, "") else missing_name for value in values)
    return dict(sorted(counts.items()))


def audit_samples(samples: Iterable[RecognitionSample]) -> dict[str, Any]:
    """Summarize manifest coverage and existing safety metrics.

    A scenario is covered only when an operator supplied its exact documented
    label. Unlabeled samples remain visible as ``UNSPECIFIED``.
    """
    items = list(samples)
    scenario_counts = _counts((sample.scenario for sample in items), "UNSPECIFIED")
    required = {
        scenario: {
            "count": scenario_counts.get(scenario, 0),
            "minimum": 1,
            "covered": scenario_counts.get(scenario, 0) >= 1,
        }
        for scenario in MINIMUM_SCENARIOS
    }
    missing = [scenario for scenario, status in required.items() if not status["covered"]]
    safety_release_gate = report_dict(evaluate(items))
    reasons: list[str] = []
    ground_truth_counts = _counts((sample.ground_truth.value for sample in items), "UNSPECIFIED")
    if ground_truth_counts.get("EMPTY", 0) == 0:
        reasons.append("missing_ground_truth_empty")
    if ground_truth_counts.get("OCCUPIED", 0) == 0:
        reasons.append("missing_ground_truth_occupied")
    reasons.extend(f"missing_scenario:{scenario}" for scenario in missing)
    if not safety_release_gate["release_gate"]["passed"]:
        reasons.append("safety_release_gate_failed")
    return {
        "total": len(items),
        "by_ground_truth": ground_truth_counts,
        "by_camera": _counts((sample.camera_id for sample in items), "UNSPECIFIED"),
        "by_slot": _counts((sample.slot_id for sample in items), "UNSPECIFIED"),
        "by_scenario": scenario_counts,
        "by_image_quality_status": _counts(
            (sample.image_quality_status for sample in items), "UNSPECIFIED"
        ),
        "minimum_scenario_coverage": required,
        "missing_minimum_scenario_coverage": missing,
        # Compatibility safety sub-gate; this alone is not qualification readiness.
        "release_gate_metrics": safety_release_gate,
        "qualification_readiness_gate": {"passed": not reasons, "reasons": reasons},
    }

