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
) -> CameraSource:
    """Create a source without adding a second reconnect loop."""
    if (
        isinstance(source, str)
        and source.lower().startswith("rtsp://")
        and shutil.which("ffmpeg") is not None
    ):
        return FfmpegRtspSource(source, width=width, height=height, fps=fps)
    return OpenCvCameraSource(source, width=width, height=height, fps=fps)
