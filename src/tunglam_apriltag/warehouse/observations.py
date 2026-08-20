"""Per-slot evidence emitted by camera processing cycles."""

from __future__ import annotations

import dataclasses
from typing import Any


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
