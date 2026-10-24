"""Warehouse Vision WebUI entrypoint, bound by default to port 8081."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from tunglam_apriltag.runtime.engine import EngineController
from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.auth_config import webui_access_tokens
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler

LOGGER = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent warehouse vision WebUI (no live PTZ)")
    parser.add_argument("--config", default="config/warehouse.toml")
    parser.add_argument("--bind", default=None)
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--session-seconds", type=int, default=1800)
    parser.add_argument("--auto-start", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    logging.basicConfig(level=logging.INFO)
    if not Path(args.config).is_file():
        LOGGER.error("Warehouse config missing: run split-config migration first")
        return 2
    application = None
    try:
        operator, admin = webui_access_tokens()
        application = WebUiApplication(
            args.config,
            operator,
            args.session_seconds,
            admin,
            allowed_camera_role="warehouse_vision",
        )
        engine = EngineController(application.start, application.suspend)
        config = application.manager.config
        if not 1 <= args.port <= 65535:
            raise ValueError("Invalid warehouse HTTP port")
        server = WebUiThreadingHTTPServer(
            (args.bind or config.bind, args.port), make_handler(application, engine=engine)
        )
    except (OSError, ValueError) as exc:
        LOGGER.error("Cannot start Warehouse WebUI: %s", exc)
        if application is not None:
            application.close()
        return 2
    try:
        if args.auto_start:
            engine.start()
        LOGGER.info("Warehouse Vision WebUI: http://%s:%d", *(server.server_address[:2]))
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        application.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
