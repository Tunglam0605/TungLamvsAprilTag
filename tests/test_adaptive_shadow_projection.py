"""Shadow-mode telemetry must reach API status, preview, and audit consumers."""
from __future__ import annotations

from tunglam_apriltag.camera.detection_diagnostics import (
    bit_match_debug_summary,
    bit_match_summary,
)
from tunglam_apriltag.detection.partial_tag_matcher import (
    SlotVisibilityEvidence,
    TagVisibilityResult,
)
from tunglam_apriltag.web.application import _bit_match_history_diagnostics


def test_shadow_only_match_is_auditable_but_not_visible() -> None:
    result = TagVisibilityResult(
        expected_tag_id=4,
        total_bits=36,
        readable_bits=18,
        matched_bits=10,
        mismatched_bits=8,
        unknown_bits=18,
        coverage_ratio=0.5,
        match_ratio=10 / 36,
        visibility_score=0.2,
        visible=False,
        matcher_latency_ms=2.0,
        visibility_source="missing",
        adaptive_shadow_match=True,
        empty_reference_similarity=0.97,
    )
    evidence = SlotVisibilityEvidence("R01C01", 4, result)
    compact = bit_match_summary(evidence)
    debug = bit_match_debug_summary(evidence, (480, 640, 3))
    historic = _bit_match_history_diagnostics(evidence)

    for view in (compact, debug, historic):
        assert view["visible"] is False
        assert view["adaptive_shadow_match"] is True
