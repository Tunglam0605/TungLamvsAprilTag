"""Unit tests for the fast JPEG encoding subsystem."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from tunglam_apriltag.compat.fast_jpeg import encode_jpeg


def test_encode_jpeg_handles_valid_bgr_image() -> None:
    # 640x480 random image
    image = np.random.randint(0, 256, (480, 640, 3), dtype=np.uint8)
    jpeg = encode_jpeg(image, quality=80)
    assert jpeg is not None
    assert isinstance(jpeg, bytes)
    assert len(jpeg) > 0
    # Standard JPEG header starts with 0xFF 0xD8
    assert jpeg[:2] == b"\xff\xd8"
    # Standard JPEG footer ends with 0xFF 0xD9
    assert jpeg[-2:] == b"\xff\xd9"


def test_encode_jpeg_handles_grayscale_image() -> None:
    image = np.zeros((200, 300), dtype=np.uint8)
    jpeg = encode_jpeg(image, quality=75)
    assert jpeg is not None
    assert isinstance(jpeg, bytes)
    assert jpeg[:2] == b"\xff\xd8"


def test_encode_jpeg_handles_invalid_or_empty_input() -> None:
    assert encode_jpeg(None) is None  # type: ignore[arg-type]
    assert encode_jpeg(np.zeros((0, 0, 3), dtype=np.uint8)) is None


def test_encode_jpeg_clamps_quality_boundaries() -> None:
    image = np.ones((50, 50, 3), dtype=np.uint8) * 128
    jpeg_low = encode_jpeg(image, quality=-10)
    jpeg_high = encode_jpeg(image, quality=150)
    assert jpeg_low is not None
    assert jpeg_high is not None


def test_encode_jpeg_fallback_when_turbojpeg_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenTurbo:
        def encode(self, *args: object, **kwargs: object) -> bytes:
            raise RuntimeError("SIMD hardware fault")

    import tunglam_apriltag.compat.fast_jpeg as fast_jpeg_module

    monkeypatch.setattr(fast_jpeg_module, "_TURBO_JPEG_INSTANCE", BrokenTurbo())
    monkeypatch.setattr(fast_jpeg_module, "_TURBO_JPEG_CHECKED", True)

    image = np.zeros((100, 100, 3), dtype=np.uint8)
    jpeg = fast_jpeg_module.encode_jpeg(image, quality=80)
    assert jpeg is not None
    assert jpeg[:2] == b"\xff\xd8"


@pytest.mark.parametrize(
    ("clock", "expected"),
    [
        ([0.0, 0.006, 0.006, 0.016], True),
        ([0.0, 0.010, 0.010, 0.019], False),
    ],
)
def test_encoder_probe_requires_meaningful_turbo_advantage(
    monkeypatch: pytest.MonkeyPatch,
    clock: list[float],
    expected: bool,
) -> None:
    import tunglam_apriltag.compat.fast_jpeg as fast_jpeg_module

    class FakeTurbo:
        def encode(self, *_args: object, **_kwargs: object) -> bytes:
            return b"jpeg"

    monkeypatch.setitem(
        sys.modules,
        "turbojpeg",
        SimpleNamespace(TJFLAG_FASTDCT=1, TJSAMP_420=2),
    )
    monkeypatch.setattr(
        fast_jpeg_module,
        "_opencv_encode",
        lambda *_args, **_kwargs: b"jpeg",
    )
    times = iter(clock)
    monkeypatch.setattr(fast_jpeg_module.time, "perf_counter", lambda: next(times))

    assert fast_jpeg_module._select_faster_backend(FakeTurbo(), 1) is expected
