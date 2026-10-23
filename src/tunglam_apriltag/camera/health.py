"""Frame freshness and optional frozen-stream health evaluation."""

from __future__ import annotations

import dataclasses
import time

import cv2
import numpy as np


@dataclasses.dataclass
class FrameHealth:
    """Lightweight per-camera evidence used by the runtime health gate."""

    difference_threshold: float
    frozen_detection_enabled: bool = True
    last_frame_at: float | None = None
    last_content_change_at: float | None = None
    _fingerprint: np.ndarray | None = None
    _last_sequence: int | None = None

    def reset(self) -> None:
        """Discard evidence from a previous capture connection."""
        self.last_frame_at = None
        self.last_content_change_at = None
        self._fingerprint = None
        self._last_sequence = None

    def observe(self, frame_bgr: np.ndarray, sequence: int, observed_at: float) -> None:
        """Record one source frame without comparing the full-resolution image."""
        if not self.frozen_detection_enabled:
            self.last_frame_at = observed_at
            self._last_sequence = sequence
            return

        fingerprint = _fingerprint(frame_bgr)
        sequence_advanced = self._last_sequence is None or sequence > self._last_sequence
        changed = (
            self._fingerprint is None
            or _difference(self._fingerprint, fingerprint) >= self.difference_threshold
        )
        self.last_frame_at = observed_at
        if sequence_advanced and changed:
            self.last_content_change_at = observed_at
        self._fingerprint = fingerprint
        self._last_sequence = sequence


def runtime_state(
    state: str,
    last_frame_at: float | None,
    *,
    stale_after_s: float,
    last_content_change_at: float | None = None,
    frozen_after_s: float = 0.0,
    last_processed_frame_at: float | None = None,
    processing_stale_after_s: float = 0.0,
    processing_thread_alive: bool = True,
    now: float | None = None,
) -> str:
    """Prioritise errors, then stale/frozen evidence, then online state.

    Frozen detection is opt-in: a non-positive ``frozen_after_s`` disables it
    because a legitimately static warehouse scene can otherwise be ambiguous.
    """
    if state in {"disabled", "stopped", "error", "reconnecting", "starting"}:
        return state
    current_time = time.time() if now is None else now
    if last_frame_at is None or current_time - last_frame_at > stale_after_s:
        return "stale"
    if not processing_thread_alive:
        return "processing_stale"
    if processing_stale_after_s > 0.0:
        if last_processed_frame_at is None:
            if current_time - last_frame_at > processing_stale_after_s:
                return "processing_stale"
        elif (
            last_frame_at > last_processed_frame_at
            and current_time - last_processed_frame_at > processing_stale_after_s
        ):
            return "processing_stale"
    if (
        frozen_after_s > 0.0
        and last_content_change_at is not None
        and current_time - last_content_change_at > frozen_after_s
    ):
        return "frozen"
    return "online"


def _fingerprint(frame: np.ndarray) -> np.ndarray:
    thumbnail = cv2.resize(frame, (32, 18), interpolation=cv2.INTER_AREA)
    if thumbnail.ndim == 2:
        return thumbnail
    return cv2.cvtColor(thumbnail, cv2.COLOR_BGR2GRAY)


def _difference(previous: np.ndarray, current: np.ndarray) -> float:
    return float(
        np.mean(np.abs(previous.astype(np.int16) - current.astype(np.int16)))
    )

