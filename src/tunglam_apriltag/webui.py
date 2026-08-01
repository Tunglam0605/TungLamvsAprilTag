"""Command-line entrypoint for the AUBOT Vision multi-camera WebUI."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from http.server import ThreadingHTTPServer

from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import make_handler
from tunglam_apriltag.web.monitoring import MonitoringConfig
from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE

LOGGER = logging.getLogger(__name__)

__all__ = [
    "LOGIN_PAGE",
    "PAGE",
    "WebUiApplication",
    "build_parser",
    "main",
    "make_handler",
]


def build_parser() -> argparse.ArgumentParser:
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
        help="Session lifetime (minimum: 60)",
    )
    parser.add_argument(
        "--database",
        default="data/warehouse.db",
        help="SQLite audit database for warehouse observations",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    token = os.environ.get("APRILTAG_WEBUI_TOKEN", "")
    output_token = os.environ.get("APRILTAG_OUTPUT_TOKEN") or token
    camera_admin_token = os.environ.get("APRILTAG_CAMERA_ADMIN_TOKEN") or token
    try:
        application = WebUiApplication(
            args.config,
            token,
            args.session_seconds,
            args.database,
            output_token,
            camera_admin_token,
        )
    except ValueError as exc:
        LOGGER.error("%s", exc)
        return 2
    config: MonitoringConfig = application.manager.config
    bind = args.bind or config.bind
    port = args.port or config.port
    if not 1 <= port <= 65535:
        LOGGER.error("Port must be between 1 and 65535")
        application.close()
        return 2
    server = ThreadingHTTPServer((bind, port), make_handler(application))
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
