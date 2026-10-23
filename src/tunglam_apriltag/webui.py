"""Command-line entrypoint for the AUBOT Vision multi-camera WebUI."""

from __future__ import annotations

import argparse
import hmac
import logging
import os
import sys

from tunglam_apriltag.camera.manager import ConfigurationRecoveryError, MonitoringConfig
from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler
from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE

LOGGER = logging.getLogger(__name__)

__all__ = [
    "LOGIN_PAGE",
    "PAGE",
    "WebUiApplication",
    "build_parser",
    "main",
    "make_handler",
    "webui_access_tokens",
]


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


def qualification_enabled_from_environment() -> bool:
    """Read the deliberately opt-in live qualification switch."""
    return os.environ.get("APRILTAG_QUALIFICATION_ENABLED", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def event_recorder_enabled_from_environment() -> bool:
    """Read the deliberately opt-in passive event-recorder switch."""
    return os.environ.get("APRILTAG_EVENT_RECORDER_ENABLED", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line interface for the standalone WebUI server."""
    parser = argparse.ArgumentParser(
        description="AprilTag multi-camera monitoring WebUI.",
    )
    parser.add_argument(
        "--config",
        default="config/monitoring.toml",
        help="Monitoring TOML path",
    )
    parser.add_argument(
        "--bind",
        default=None,
        help="Override webui.bind from TOML",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Override webui.port from TOML",
    )
    parser.add_argument(
        "--session-seconds",
        type=int,
        default=1800,
        help="Operator idle timeout and absolute admin lifetime (minimum: 60)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser


def main() -> int:
    """Load configuration, validate credentials and serve until interrupted."""
    args = build_parser().parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        token, camera_admin_token = webui_access_tokens()
        application = WebUiApplication(
            args.config,
            token,
            args.session_seconds,
            camera_admin_token,
            qualification_enabled=qualification_enabled_from_environment(),
            event_recorder_enabled=event_recorder_enabled_from_environment(),
        )
    except (ConfigurationRecoveryError, ValueError) as exc:
        LOGGER.error("%s", exc)
        return 2
    config: MonitoringConfig = application.manager.config
    bind = args.bind or config.bind
    port = args.port or config.port
    if not 1 <= port <= 65535:
        LOGGER.error("Port must be between 1 and 65535")
        application.close()
        return 2
    server = WebUiThreadingHTTPServer((bind, port), make_handler(application))
    application.start()
    LOGGER.info("AprilTag WebUI listening at http://%s:%d", bind, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Stopping WebUI")
    finally:
        server.shutdown()
        server.server_close()
        application.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

