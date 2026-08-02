"""Evaluate runtime camera health from the latest processed frame."""

from __future__ import annotations

import time


def runtime_state(
    state: str,
    last_frame_at: float | None,
    *,
    stale_after_s: float,
    now: float | None = None,
) -> str:
    """Return ``stale`` when an apparently online camera stops producing frames."""
    if state != "online":
        return state
    current_time = time.time() if now is None else now
    if last_frame_at is None or current_time - last_frame_at > stale_after_s:
        return "stale"
    return "online"
