"""AprilTag detector adapter with quality validation.

Wraps ``pupil_apriltags.Detector`` and applies the configured
minimum decision margin filter.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np
from pupil_apriltags import Detector

from tunglam_apriltag.models import FramePacket, TagDetection

LOGGER = logging.getLogger(__name__)


class AprilTagDetector:
    """AprilTag detection adapter.

    Parameters
    ----------
    family:
        Tag family string (e.g. ``"tag36h11"``).
    threads:
        Number of parallel detection threads.
    quad_decimate:
        Detection resolution decimation factor.
    refine_edges:
        Whether to refine edge positions.
    minimum_decision_margin:
        Minimum decision margin for a detection to be accepted.
    """

    def __init__(
        self,
        family: str = "tag36h11",
        threads: int = 4,
        quad_decimate: float = 1.0,
        refine_edges: bool = True,
        minimum_decision_margin: float = 35.0,
    ) -> None:
        self._family = family
        self._minimum_decision_margin = minimum_decision_margin

        self._detector = Detector(
            families=family,
            nthreads=threads,
            quad_decimate=quad_decimate,
            refine_edges=refine_edges,
        )

    def detect(self, frame: FramePacket) -> list[TagDetection]:
        """Run detection on a frame and return validated results.

        Parameters
        ----------
        frame:
            The captured frame packet.

        Returns
        -------
        List of validated ``TagDetection`` objects.  Empty list if no
        valid tags are found.
        """
        grayscale = _to_grayscale(frame.frame_bgr)

        raw = self._detector.detect(grayscale)

        results: list[TagDetection] = []
        for det in raw:
            if det.decision_margin < self._minimum_decision_margin:
                LOGGER.debug(
                    "Skipping id=%d decision_margin=%.2f < %.2f",
                    det.tag_id,
                    det.decision_margin,
                    self._minimum_decision_margin,
                )
                continue

            corners = det.corners.astype(np.float64)  # shape (4, 2)
            center = det.center.astype(np.float64)  # shape (2,)

            results.append(
                TagDetection(
                    family=self._family,
                    tag_id=det.tag_id,
                    corners_px=corners,
                    center_px=center,
                    hamming=det.hamming,
                    decision_margin=det.decision_margin,
                    captured_at_s=frame.captured_at_s,
                )
            )

        return results

    @property
    def family(self) -> str:
        return self._family


def _to_grayscale(frame_bgr: np.ndarray) -> np.ndarray:
    """Convert a BGR frame to grayscale (single channel, uint8)."""
    if frame_bgr.ndim == 2:
        return frame_bgr
    if frame_bgr.shape[2] == 1:
        return frame_bgr[:, :, 0]
    return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
