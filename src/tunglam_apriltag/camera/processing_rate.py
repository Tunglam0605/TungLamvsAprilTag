"""Processing-loop rate estimation independent of detector and source lifecycle."""

from __future__ import annotations


class ProcessingFrameRateWindow:
    """Match the worker's one-second measured-FPS smoothing contract."""

    def __init__(self, *, started_at: float, smoothing_alpha: float) -> None:
        self._window_started = started_at
        self._smoothing_alpha = smoothing_alpha
        self._frame_count = 0
        self._measured_fps = 0.0

    def observe(self, now: float) -> float:
        """Count a processed attempt and return current/settled frame rate."""
        self._frame_count += 1
        elapsed = now - self._window_started
        current_fps = self._frame_count / elapsed if elapsed > 0.0 else 0.0

        if elapsed >= 1.0:
            if self._measured_fps <= 0.0:
                self._measured_fps = current_fps
            else:
                self._measured_fps += self._smoothing_alpha * (
                    current_fps - self._measured_fps
                )
            self._frame_count = 0
            self._window_started = now

        return self._measured_fps if self._measured_fps > 0.0 else current_fps
