"""Allow-listed static assets exposed by the WebUI HTTP layer."""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
from pathlib import Path

WEB_ASSETS_DIR = Path(__file__).resolve().parents[1] / "web_assets"
WEB_ASSETS = {
    "api.js": "text/javascript; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "camera-directory.js": "text/javascript; charset=utf-8",
    "camera-detail.js": "text/javascript; charset=utf-8",
    "detection-overlay.js": "text/javascript; charset=utf-8",
    "ptz-controls.js": "text/javascript; charset=utf-8",
    "ptz-motion.js": "text/javascript; charset=utf-8",
    "camera-stream.js": "text/javascript; charset=utf-8",
    "camera-access.js": "text/javascript; charset=utf-8",
    "apriltag-families.png": "image/png",
    "apriltag-sample-tag16h5.png": "image/png",
    "apriltag-sample-tag25h9.png": "image/png",
    "apriltag-sample-tag36h11.png": "image/png",
    "apriltag-sample-tagCircle21h7.png": "image/png",
    "apriltag-sample-tagCircle49h12.png": "image/png",
    "apriltag-sample-tagCustom48h12.png": "image/png",
    "apriltag-sample-tagStandard41h12.png": "image/png",
    "apriltag-sample-tagStandard52h13.png": "image/png",
    "company-logo.png": "image/png",
    "company-logo-light.jpg": "image/jpeg",
    "i18n.js": "text/javascript; charset=utf-8",
    "integration.js": "text/javascript; charset=utf-8",
    "login.css": "text/css; charset=utf-8",
    "login.js": "text/javascript; charset=utf-8",
    "overview-camera-view.js": "text/javascript; charset=utf-8",
    "public-history.css": "text/css; charset=utf-8",
    "public-history.js": "text/javascript; charset=utf-8",
    "qualification.js": "text/javascript; charset=utf-8",
    "roi-geometry.js": "text/javascript; charset=utf-8",
    "roi-assignments.js": "text/javascript; charset=utf-8",
    "route-status.js": "text/javascript; charset=utf-8",
    "runtime-toggle.js": "text/javascript; charset=utf-8",
    "warehouse.js": "text/javascript; charset=utf-8",
}


@dataclasses.dataclass(frozen=True)
class WebAsset:
    body: bytes
    gzip_body: bytes
    content_type: str
    etag: str


_CACHED_ASSETS: dict[str, WebAsset] = {}


def load_asset(name: str) -> tuple[bytes, str] | None:
    """Return an allow-listed asset only; arbitrary filesystem paths are never served."""
    asset = get_asset(name)
    if asset is None:
        return None
    return asset.body, asset.content_type


def get_asset(name: str) -> WebAsset | None:
    """Return an allow-listed asset with precomputed gzip and etag from cache."""
    content_type = WEB_ASSETS.get(name)
    if content_type is None:
        return None
    cached = _CACHED_ASSETS.get(name)
    if cached is not None:
        return cached
    path = WEB_ASSETS_DIR / name
    if not path.is_file():
        return None
    body = path.read_bytes()
    gzip_body = gzip.compress(body, compresslevel=6)
    etag = f'"{hashlib.sha256(body).hexdigest()[:16]}"'
    asset = WebAsset(
        body=body,
        gzip_body=gzip_body,
        content_type=content_type,
        etag=etag,
    )
    _CACHED_ASSETS[name] = asset
    return asset

