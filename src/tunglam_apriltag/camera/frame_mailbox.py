"""Bounded single-frame handoff between capture and recognition threads."""

from __future__ import annotations

import threading
import time

import numpy as np

LatestFrame = tuple[np.ndarray, float, int, int]


class LatestFrameMailbox:
    """One-slot, drop-oldest mailbox; the owner validates source generations.

    The capture loop owns session tokens and the camera handle. This mailbox
    owns only the latest frame, condition wakeups and capture completion.
    Recognition reads the original numpy array; calibration gets a copy.
    """

    def __init__(self) -> None:
        self.ready = threading.Condition()
        self.latest: LatestFrame | None = None
        self.finished = False

    def clear(self) -> None:
        """Discard the last session's frame and wake stale-frame waiters."""
        with self.ready:
            self.latest = None
            self.ready.notify_all()

    def publish(self, frame: LatestFrame) -> None:
        """Replace the sole frame without ever queuing previous captures."""
        with self.ready:
            self.latest = frame
            self.ready.notify()

    def finish(self) -> None:
        """Unblock processing even when the source closed before the first frame."""
        with self.ready:
            self.finished = True
            self.ready.notify_all()

    def next_after(
        self,
        last_sequence: int,
        stop_event: threading.Event,
    ) -> LatestFrame | None:
        """Wait for the newest sequence, or exit on shutdown/source completion."""
        with self.ready:
            while (
                not stop_event.is_set()
                and (self.latest is None or self.latest[2] == last_sequence)
                and not self.finished
            ):
                self.ready.wait(timeout=0.25)
            if stop_event.is_set():
                return None
            if self.latest is not None and self.latest[2] != last_sequence:
                return self.latest
            return None

    def copy_after(
        self,
        *,
        after_sequence: int | None,
        stop_event: threading.Event,
        timeout_s: float,
    ) -> tuple[np.ndarray, float, int] | None:
        """Return a defensive full-source frame copy for calibration."""
        deadline = time.monotonic() + max(0.0, timeout_s)
        with self.ready:
            while not stop_event.is_set():
                latest = self.latest
                if latest is not None and (
                    after_sequence is None or latest[2] != after_sequence
                ):
                    return latest[0].copy(), latest[1], latest[2]
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return None
                self.ready.wait(timeout=min(0.25, remaining))
        return None
