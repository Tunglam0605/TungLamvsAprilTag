"""Fast JPEG encoding with optional libjpeg-turbo / PyTurboJPEG acceleration."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import cv2
import numpy as np

LOGGER = logging.getLogger(__name__)

_TURBO_JPEG_INSTANCE: Any = None
_TURBO_JPEG_CHECKED = False
_TURBO_JPEG_LOCK = threading.Lock()


def _opencv_encode(image: np.ndarray, quality: int) -> bytes | None:
    """Encode one image with the low-latency OpenCV settings."""
    flags = [
        cv2.IMWRITE_JPEG_QUALITY,
        quality,
        cv2.IMWRITE_JPEG_OPTIMIZE,
        0,
    ]
    ok, encoded_mat = cv2.imencode(".jpg", image, flags)
    return bytes(encoded_mat) if ok else None


def _select_faster_backend(instance: Any, pixel_format: int) -> bool:
    """Return true only when TurboJPEG measurably beats this OpenCV build."""
    from turbojpeg import TJFLAG_FASTDCT, TJSAMP_420

    height, width = 720, 1280
    y, x = np.indices((height, width), dtype=np.uint16)
    sample = np.empty((height, width, 3), dtype=np.uint8)
    sample[..., 0] = (x + y) % 256
    sample[..., 1] = (x * 3 + y * 5) % 256
    sample[..., 2] = (x * 7 + y * 11) % 256

    def turbo_encode() -> bytes:
        return instance.encode(
            sample,
            quality=82,
            pixel_format=pixel_format,
            jpeg_subsample=TJSAMP_420,
            flags=TJFLAG_FASTDCT,
        )

    turbo_encode()
    _opencv_encode(sample, 82)
    turbo_started = time.perf_counter()
    for _ in range(4):
        turbo_encode()
    turbo_elapsed = time.perf_counter() - turbo_started
    opencv_started = time.perf_counter()
    for _ in range(4):
        _opencv_encode(sample, 82)
    opencv_elapsed = time.perf_counter() - opencv_started
    LOGGER.info(
        "JPEG encoder probe: TurboJPEG %.2f ms, OpenCV %.2f ms",
        turbo_elapsed * 250.0,
        opencv_elapsed * 250.0,
    )
    # Small differences are normally measurement noise. Prefer the built-in
    # OpenCV path unless TurboJPEG has a useful, repeatable advantage.
    return turbo_elapsed < opencv_elapsed * 0.97


def _get_turbo_jpeg() -> Any:
    global _TURBO_JPEG_INSTANCE, _TURBO_JPEG_CHECKED
    if _TURBO_JPEG_CHECKED:
        return _TURBO_JPEG_INSTANCE
    with _TURBO_JPEG_LOCK:
        if _TURBO_JPEG_CHECKED:
            return _TURBO_JPEG_INSTANCE
        try:
            from turbojpeg import TJPF_BGR, TurboJPEG

            instance = TurboJPEG()
            if _select_faster_backend(instance, TJPF_BGR):
                _TURBO_JPEG_INSTANCE = instance
                LOGGER.info("Fast JPEG encoding selected TurboJPEG SIMD acceleration")
            else:
                _TURBO_JPEG_INSTANCE = None
                LOGGER.info("Fast JPEG encoding selected the faster OpenCV backend")
        except Exception:
            _TURBO_JPEG_INSTANCE = None
            LOGGER.debug("TurboJPEG not available; using optimized OpenCV imencode")
        _TURBO_JPEG_CHECKED = True
        return _TURBO_JPEG_INSTANCE


def encode_jpeg(
    image: np.ndarray,
    quality: int = 80,
    *,
    fast_mode: bool = True,
) -> bytes | None:
    """Encode an image (BGR24 or Grayscale) to JPEG bytes with TurboJPEG acceleration."""
    if image is None or image.size == 0:
        return None

    clamped_quality = max(1, min(100, int(quality)))

    # Attempt TurboJPEG encoding for 3-channel BGR images
    if image.ndim == 3 and image.shape[2] == 3 and image.dtype == np.uint8:
        turbo = _get_turbo_jpeg()
        if turbo is not None:
            try:
                from turbojpeg import TJFLAG_FASTDCT, TJPF_BGR, TJSAMP_420

                encoded: bytes = turbo.encode(
                    image,
                    quality=clamped_quality,
                    pixel_format=TJPF_BGR,
                    jpeg_subsample=TJSAMP_420,
                    flags=TJFLAG_FASTDCT,
                )
                return encoded
            except Exception:
                pass

    # OpenCV fallback
    try:
        if fast_mode:
            return _opencv_encode(image, clamped_quality)
        ok, encoded_mat = cv2.imencode(
            ".jpg",
            image,
            [cv2.IMWRITE_JPEG_QUALITY, clamped_quality],
        )
        return bytes(encoded_mat) if ok else None
    except Exception as exc:
        LOGGER.warning("JPEG encode failed: %s", exc)
        return None

