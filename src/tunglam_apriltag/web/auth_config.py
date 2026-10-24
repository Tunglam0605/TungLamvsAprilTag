"""Shared credential configuration for both independent HTTP runtimes.

No Warehouse application, camera driver or HTTP server may be imported here.
"""

from __future__ import annotations

import hmac
import os


def webui_access_tokens() -> tuple[str, str]:
    """Load two mandatory, distinct role credentials from the environment."""
    operator_token = os.environ.get("APRILTAG_WEBUI_TOKEN", "")
    admin_token = os.environ.get("APRILTAG_CAMERA_ADMIN_TOKEN", "")
    if not operator_token:
        raise ValueError("APRILTAG_WEBUI_TOKEN must not be empty")
    if not admin_token:
        raise ValueError("APRILTAG_CAMERA_ADMIN_TOKEN must not be empty")
    if hmac.compare_digest(operator_token, admin_token):
        raise ValueError(
            "APRILTAG_CAMERA_ADMIN_TOKEN must be different from "
            "APRILTAG_WEBUI_TOKEN"
        )
    return operator_token, admin_token
