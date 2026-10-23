"""Disabled-by-default asynchronous capture tap for qualification datasets.

The tap deliberately has no dependency on camera workers or the warehouse FSM.
Its producer path evaluates a frame and uses ``put_nowait``; filesystem work only
happens on its owned writer thread.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from typing import Any

import numpy as np

from .image_quality import FrozenFrameTracker, ImageQualityResult, assess_image_quality
from .models import GroundTruthState, PredictionState, RecognitionSample
from .recorder import QualificationRecorder


@dataclass(frozen=True)
class LiveQualificationTapConfig:
    enabled: bool = False
    # Content similarity alone is not proof of a frozen RTSP transport.
    frozen_detection_enabled: bool = False
    max_queue_size: int = 64
    max_records_per_second: float = 1.0

    def __post_init__(self) -> None:
        if self.max_queue_size < 1 or self.max_records_per_second <= 0:
            raise ValueError("max_queue_size and max_records_per_second must be positive")


@dataclass(frozen=True)
class LiveQualificationTapCounters:
    observed: int = 0
    disabled: int = 0
    rate_limited: int = 0
    queue_full: int = 0
    submitted: int = 0
    written: int = 0
    write_errors: int = 0
    invalid_frame: int = 0
    closed: int = 0


class LiveQualificationTap:
    """An opt-in passive observer. ``close()`` drains accepted work by default."""

    def __init__(
        self,
        recorder: QualificationRecorder | None = None,
        *,
        config: LiveQualificationTapConfig | None = None,
        frozen_tracker: FrozenFrameTracker | None = None,
    ) -> None:
        self.config = config or LiveQualificationTapConfig()
        self.recorder = recorder
        self._tracker = frozen_tracker
        if self._tracker is None and self.config.frozen_detection_enabled:
            self._tracker = FrozenFrameTracker()
        self._queue: queue.Queue[tuple[RecognitionSample, np.ndarray] | None] = queue.Queue(
            self.config.max_queue_size
        )
        self._lock = threading.Lock()
        self._quality_lock = threading.Lock()
        self._accepting = True
        self._last_submission = float("-inf")
        names = LiveQualificationTapCounters.__dataclass_fields__
        self._counter_values: dict[str, int] = {name: 0 for name in names}
        self._thread: threading.Thread | None = None
        if self.config.enabled and self.recorder is not None:
            self._thread = threading.Thread(
                target=self._writer, name="qualification-writer", daemon=True
            )
            self._thread.start()

    @property
    def counters(self) -> LiveQualificationTapCounters:
        with self._lock:
            return LiveQualificationTapCounters(**self._counter_values)

    def observe(
        self,
        frame: object,
        *,
        camera_id: str,
        slot_id: str,
        recognition_evidence: Mapping[str, Any] | None = None,
        state_snapshot: Mapping[str, Any] | None = None,
        ground_truth: GroundTruthState = GroundTruthState.UNKNOWN,
        prediction: PredictionState = PredictionState.UNKNOWN,
        timestamp: str | None = None,
        roi: tuple[int, int, int, int] | None = None,
    ) -> ImageQualityResult | None:
        """Return quality evidence; never writes synchronously or alters caller objects."""
        if not self.config.enabled:
            with self._lock:
                self._counter_values["disabled"] += 1
            return None
        quality_frame = _roi_or_none(frame, roi) if roi is not None else frame
        # Temporal freeze evidence is one stream-local sequence, even if callers
        # invoke this passive observer from more than one recognition thread.
        with self._quality_lock:
            result = assess_image_quality(quality_frame, frozen_tracker=self._tracker)
        with self._lock:
            self._counter_values["observed"] += 1
            if not self._accepting:
                self._counter_values["closed"] += 1
                return result
        if (
            not isinstance(frame, np.ndarray)
            or frame.dtype != np.uint8
            or frame.ndim not in (2, 3)
            or (frame.ndim == 3 and frame.shape[2] not in (1, 3))
        ):
            with self._lock:
                self._counter_values["invalid_frame"] += 1
            return result
        now = monotonic()
        with self._lock:
            if not self._accepting:
                self._counter_values["closed"] += 1
                return result
            if now - self._last_submission < 1 / self.config.max_records_per_second:
                self._counter_values["rate_limited"] += 1
                return result
            self._last_submission = now
        metadata: dict[str, Any] = {
            "source": "live_qualification_tap",
            "image_quality": result.to_dict(),
        }
        if recognition_evidence is not None:
            metadata["recognition_evidence"] = dict(recognition_evidence)
        if state_snapshot is not None:
            metadata["state_snapshot"] = dict(state_snapshot)
        if roi is not None:
            metadata["roi"] = list(roi)
        sample = RecognitionSample(
            camera_id=camera_id,
            slot_id=slot_id,
            timestamp=timestamp or datetime.now(timezone.utc).isoformat(),
            ground_truth=ground_truth,
            prediction=prediction,
            image_quality_status=result.status.value,
            image_quality_metrics=result.metrics_dict(),
            image_quality_reasons=result.reasons,
            capture_metadata=metadata,
        )
        if self._thread is None:
            return result
        with self._lock:
            try:
                self._queue.put_nowait((sample, frame.copy()))
            except queue.Full:
                self._counter_values["queue_full"] += 1
            else:
                self._counter_values["submitted"] += 1
        return result

    def _writer(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                sample, frame = item
                assert self.recorder is not None
                self.recorder.record_frame(sample, frame)
                with self._lock:
                    self._counter_values["written"] += 1
            except Exception:
                with self._lock:
                    self._counter_values["write_errors"] += 1
            finally:
                self._queue.task_done()

    def close(self) -> None:
        """Stop acceptance, drain accepted records, and join the owned writer."""
        with self._lock:
            if not self._accepting:
                return
            self._accepting = False
        if self._thread is not None:
            self._queue.join()
            self._queue.put(None)
            self._thread.join()
            self._thread = None

    def __enter__(self) -> LiveQualificationTap:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _roi_or_none(frame: object, roi: tuple[int, int, int, int]) -> np.ndarray | None:
    """Return a bounded ROI without throwing into a recognition observer."""
    if not isinstance(frame, np.ndarray) or len(roi) != 4:
        return None
    x, y, width, height = roi
    if (
        not all(isinstance(value, int) for value in roi)
        or x < 0
        or y < 0
        or width <= 0
        or height <= 0
        or x + width > frame.shape[1]
        or y + height > frame.shape[0]
    ):
        return None
    return frame[y : y + height, x : x + width]

