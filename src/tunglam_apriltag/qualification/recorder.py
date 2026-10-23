"""Dataset recorder; deliberately independent from camera runtime objects."""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from .manifest import append_sample
from .models import RecognitionSample


class QualificationRecorder:
    def __init__(self, dataset_dir: str | Path) -> None:
        self.dataset_dir = Path(dataset_dir)
        self._lock = threading.Lock()

    def append(self, sample: RecognitionSample) -> None:
        with self._lock:
            append_sample(self.dataset_dir, sample)

    def record_frame(
        self, sample: RecognitionSample, frame: np.ndarray, extension: str = ".png"
    ) -> RecognitionSample:
        if frame.ndim not in (2, 3) or frame.dtype != np.uint8:
            raise ValueError("frame must be uint8 grayscale or BGR image")
        if frame.ndim == 3 and frame.shape[2] not in (1, 3):
            raise ValueError("frame must be grayscale or BGR image")
        if extension.lower() not in {".png", ".jpg", ".jpeg"}:
            raise ValueError("extension must be .png, .jpg, or .jpeg")
        filename = f"{sample.camera_id}-{sample.slot_id}-{uuid.uuid4().hex}{extension.lower()}"
        relative = (Path("images") / filename).as_posix()
        target = self.dataset_dir / relative
        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        saved = replace(sample, image_path=relative)
        with self._lock:
            target.parent.mkdir(parents=True, exist_ok=True)
            ok, encoded = cv2.imencode(extension, frame)
            if not ok:
                raise OSError("OpenCV could not encode qualification image")
            try:
                with temp.open("xb") as stream:
                    stream.write(encoded.tobytes())
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, target)
                append_sample(self.dataset_dir, saved)
            except Exception:
                temp.unlink(missing_ok=True)
                if not target.exists():
                    raise
                # Image persistence succeeded but manifest did not: never append a partial record.
                raise
        return saved

