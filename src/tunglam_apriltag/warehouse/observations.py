"""Per-slot evidence emitted by camera processing cycles."""

from __future__ import annotations

import dataclasses
import math
from typing import Any

FRAME_AGE_CONSISTENCY_TOLERANCE_MS = 1e-3


@dataclasses.dataclass(frozen=True)
class SlotObservation:
    """Normalized evidence that one camera produced for one configured slot."""
    slot_id: str
    tag_id: int
    camera_id: str
    visible: bool
    decision_margin: float | None
    pixel_size: float | None
    captured_at: float
    processed_at: float
    frame_sequence: int
    frame_age_ms: float
    visibility_score: float | None = None
    diagnostics: dict[str, Any] | None = None

    def is_trustworthy(self, maximum_age_s: float) -> bool:
        """Validate timing evidence before this observation can reach the FSM.

        ``frame_age_ms`` is diagnostic input supplied by the caller, so it is
        cross-checked against the two monotonic timestamps instead of trusted
        independently.  The one-microsecond absolute tolerance only absorbs
        floating-point round-off; it never extends the configured age limit.
        """
        values = (self.captured_at, self.processed_at, self.frame_age_ms)
        if any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            for value in values
        ):
            return False
        if (
            not isinstance(maximum_age_s, (int, float))
            or isinstance(maximum_age_s, bool)
            or not math.isfinite(float(maximum_age_s))
            or maximum_age_s < 0
        ):
            return False
        captured_at = float(self.captured_at)
        processed_at = float(self.processed_at)
        declared_age_ms = float(self.frame_age_ms)
        measured_age_s = processed_at - captured_at
        if (
            measured_age_s < 0
            or measured_age_s > maximum_age_s
            or declared_age_ms < 0
            or declared_age_ms > maximum_age_s * 1000.0
        ):
            return False
        return math.isclose(
            declared_age_ms,
            measured_age_s * 1000.0,
            rel_tol=1e-9,
            abs_tol=FRAME_AGE_CONSISTENCY_TOLERANCE_MS,
        )

    def qualified_visible(self, minimum_decision_margin: float) -> bool:
        """Apply the correct confidence gate for legacy or bit-match evidence."""
        if not self.visible:
            return False
        if self.visibility_score is not None:
            # PartialTagMatcher already applied its configurable visibility
            # threshold. Do not reinterpret the normalized score as an
            # AprilTag-specific decision margin.
            return True
        return (
            self.decision_margin is not None
            and self.decision_margin >= minimum_decision_margin
        )

