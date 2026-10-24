"""Long-lived MJPEG connections are bounded per camera."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from tunglam_apriltag.web.preview_stream_limit import PreviewStreamLimiter


def test_preview_stream_limiter_rejects_overflow_and_recovers_slots():
    limiter = PreviewStreamLimiter(max_clients_per_camera=2)
    assert limiter.acquire("cam-1")
    assert limiter.acquire("cam-1")
    assert not limiter.acquire("cam-1")
    assert limiter.acquire("cam-2")
    assert limiter.count("cam-1") == 2
    limiter.release("cam-1")
    assert limiter.acquire("cam-1")
    limiter.release("cam-1")
    limiter.release("cam-1")
    limiter.release("cam-1")
    assert limiter.count("cam-1") == 0


def test_preview_stream_limiter_is_thread_safe_under_parallel_open():
    limiter = PreviewStreamLimiter(max_clients_per_camera=4)
    barrier = threading.Barrier(20)

    def open_stream(_):
        barrier.wait()
        return limiter.acquire("same-camera")

    with ThreadPoolExecutor(max_workers=20) as pool:
        accepted = list(pool.map(open_stream, range(20)))
    assert sum(accepted) == 4
    assert limiter.count("same-camera") == 4


def test_preview_stream_limiter_rejects_zero_limit():
    with pytest.raises(ValueError):
        PreviewStreamLimiter(0)
