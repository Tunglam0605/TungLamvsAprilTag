"""Allow-listed static assets exposed by the WebUI HTTP layer."""

from __future__ import annotations

from pathlib import Path

WEB_ASSETS_DIR = Path(__file__).resolve().parents[1] / "web_assets"
WEB_ASSETS = {
    "api.js": "text/javascript; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "camera-directory.js": "text/javascript; charset=utf-8",
    "camera-detail.js": "text/javascript; charset=utf-8",
    "camera-stream.js": "text/javascript; charset=utf-8",
    "camera-access.js": "text/javascript; charset=utf-8",
    "company-logo.png": "image/png",
    "company-logo-light.jpg": "image/jpeg",
    "i18n.js": "text/javascript; charset=utf-8",
    "login.css": "text/css; charset=utf-8",
    "login.js": "text/javascript; charset=utf-8",
    "overview-camera-view.js": "text/javascript; charset=utf-8",
    "warehouse.js": "text/javascript; charset=utf-8",
}


def load_asset(name: str) -> tuple[bytes, str] | None:
    """Return an allow-listed asset only; arbitrary filesystem paths are never served."""
    content_type = WEB_ASSETS.get(name)
    if content_type is None:
        return None
    path = WEB_ASSETS_DIR / name
    if not path.is_file():
        return None
    return path.read_bytes(), content_type
