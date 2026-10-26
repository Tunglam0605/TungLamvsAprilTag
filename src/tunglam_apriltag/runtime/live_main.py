"""Live Monitor WebUI entrypoint, bound by default to port 8080."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from tunglam_apriltag.camera.config_persistence import load_monitoring_config
from tunglam_apriltag.runtime.live_monitor import LiveMonitorService
from tunglam_apriltag.runtime.live_web import LiveMonitorHTTPServer, make_live_handler
from tunglam_apriltag.web.auth_config import webui_access_tokens

LOGGER = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent Live Monitor (no warehouse/MQTT)")
    parser.add_argument("--config", default="config/live.toml")
    parser.add_argument("--bind", default=None)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--session-seconds", type=int, default=1800)
    parser.add_argument("--auto-start", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    logging.basicConfig(level=logging.INFO)
    if not Path(args.config).is_file():
        LOGGER.error("Live config missing: run split-config migration first")
        return 2
    try:
        operator, admin = webui_access_tokens()
        config = load_monitoring_config(args.config)
        service = LiveMonitorService(config, config_path=args.config)
        if not 1 <= args.port <= 65535:
            raise ValueError("Invalid live-monitor HTTP port")
        server = LiveMonitorHTTPServer(
            (args.bind or config.bind, args.port),
            make_live_handler(service, operator, admin, args.session_seconds),
        )
    except (OSError, ValueError) as exc:
        LOGGER.error("Cannot start Live Monitor WebUI: %s", exc)
        return 2
    try:
        if args.auto_start:
            service.start()
        LOGGER.info("Live Monitor WebUI: http://%s:%d", *(server.server_address[:2]))
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
