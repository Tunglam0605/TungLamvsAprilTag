"""Per-slot evidence emitted by camera processing cycles."""

from __future__ import annotations

import dataclasses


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
