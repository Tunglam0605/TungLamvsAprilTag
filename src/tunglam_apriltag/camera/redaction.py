"""Safe formatting helpers for camera sources in logs and errors."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def redact_camera_source(source: str | int) -> str:
    """Return a camera source without RTSP credentials."""
    if not isinstance(source, str):
        return str(source)
    parsed = urlsplit(source)
    if parsed.scheme.lower() != "rtsp" or not parsed.netloc:
        return source
    host = parsed.hostname or ""
    if parsed.port is not None:
        host = f"{host}:{parsed.port}"
    return urlunsplit((parsed.scheme, host, parsed.path, parsed.query, parsed.fragment))

