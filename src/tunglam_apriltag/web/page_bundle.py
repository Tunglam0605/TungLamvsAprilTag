"""Load the package-owned HTML entrypoints for the WebUI."""

from __future__ import annotations

from tunglam_apriltag.web.assets import WEB_ASSETS_DIR


def load_page(name: str) -> str:
    """Load a package-owned page; callers never provide arbitrary names."""
    return (WEB_ASSETS_DIR / name).read_text(encoding="utf-8")


PAGE = load_page("app.html")
LOGIN_PAGE = load_page("login.html")
PUBLIC_HISTORY_PAGE = load_page("public-history.html")

