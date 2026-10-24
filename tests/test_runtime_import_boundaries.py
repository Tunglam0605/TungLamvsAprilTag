"""Process import boundaries: Live must not load Warehouse WebUI at import time."""

from __future__ import annotations

import subprocess
import sys


def test_importing_live_entrypoint_does_not_load_warehouse_web_application() -> None:
    code = (
        "import tunglam_apriltag.runtime.live_main; "
        "import sys; "
        "assert 'tunglam_apriltag.web.application' not in sys.modules"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=12,
    )
    assert result.returncode == 0, result.stderr


def test_legacy_auth_config_import_remains_compatible(monkeypatch) -> None:
    from tunglam_apriltag.web.auth_config import webui_access_tokens
    from tunglam_apriltag.webui import webui_access_tokens as legacy_tokens

    assert legacy_tokens is webui_access_tokens
    monkeypatch.setenv("APRILTAG_WEBUI_TOKEN", "operator-test")
    monkeypatch.setenv("APRILTAG_CAMERA_ADMIN_TOKEN", "admin-test")
    assert legacy_tokens() == ("operator-test", "admin-test")
