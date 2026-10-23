"""Select a one-shot camera source; workers own reconnection."""

from __future__ import annotations

import shutil

from tunglam_apriltag.camera.base import CameraSource
from tunglam_apriltag.camera.ffmpeg_rtsp import FfmpegRtspSource
from tunglam_apriltag.camera.source import OpenCvCameraSource


def make_camera_source(
    source: str | int,
    *,
    width: int,
    height: int,
    fps: int,
    read_timeout_s: float = 5.0,
    prefer_native_resolution: bool = False,
    pixel_format: str = "bgr24",
    maximum_width: int | None = None,
    prefer_cached_resolution: bool = False,
    low_latency_start: bool = False,
    thread_budget: int | None = None,
) -> CameraSource:
    """Create a source without adding a second reconnect loop."""
    if (
        isinstance(source, str)
        and source.lower().startswith("rtsp://")
        and shutil.which("ffmpeg") is not None
    ):
        return FfmpegRtspSource(
            source,
            width=width,
            height=height,
            fps=fps,
            read_timeout_s=read_timeout_s,
            prefer_native_resolution=prefer_native_resolution,
            pixel_format=pixel_format,
            maximum_width=maximum_width,
            prefer_cached_resolution=prefer_cached_resolution,
            low_latency_start=low_latency_start,
            thread_budget=thread_budget,
        )
    if pixel_format != "bgr24":
        raise ValueError("grayscale capture requires an FFmpeg RTSP source")
    return OpenCvCameraSource(source, width=width, height=height, fps=fps)

