"""Camera source protocol and abstract interface.

All camera implementations MUST conform to this protocol.
"""

from __future__ import annotations

import abc
from collections.abc import Iterator

import numpy as np


class CameraSource(abc.ABC):
    """Abstract camera source providing frames via context manager and iteration."""

    @abc.abstractmethod
    def open(self) -> None:
        """Open the camera device. Called automatically by __enter__."""

    @abc.abstractmethod
    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        """Read the next frame.

        Returns
        -------
        (frame_bgr, captured_at_s) on success, or (None, None) on failure.
        *frame_bgr* has shape (H, W, 3) in BGR order.
        *captured_at_s* is a monotonic clock timestamp.
        """

    @abc.abstractmethod
    def release(self) -> None:
        """Release the camera device. Called automatically by __exit__."""

    # -- Context manager support ------------------------------------------------

    def __enter__(self) -> CameraSource:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()

    # -- Iteration support (for simple loops) -----------------------------------

    def __iter__(self) -> Iterator[tuple[np.ndarray, float]]:
        while True:
            frame, ts = self.read()
            if frame is None:
                break
            yield frame, ts
