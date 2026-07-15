"""Application orchestration skeleton.

Phase 0 provides the entry point, logging and config loading only.
No camera, detector or pose logic begins here.
"""

from __future__ import annotations

import argparse
import logging
import sys

from tunglam_apriltag import __version__
from tunglam_apriltag.config import load_config


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tunglam-apriltag",
        description="AprilTag detection and pose estimation pipeline.",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to TOML configuration file (default: config/default.toml)",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging verbosity (default: INFO)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"tunglam-apriltag {__version__}",
    )
    return parser


def run(config_path: str | None, log_level: str) -> int:
    """Run the application (skeleton for Phase 0)."""
    _setup_logging(log_level)
    logger = logging.getLogger(__name__)

    logger.info("TungLamvsAprilTag v%s starting", __version__)

    try:
        config = load_config(config_path)
    except FileNotFoundError as exc:
        logger.error("Config not found: %s", exc)
        return 1
    except Exception as exc:
        logger.error("Failed to load config: %s", exc)
        return 1

    logger.info("Config loaded successfully")
    logger.debug("AppConfig: %s", config)

    if config.display_enabled:
        logger.info(
            "Camera index: %d (%dx%d @ %d FPS)",
            config.camera_index,
            config.camera_width,
            config.camera_height,
            config.camera_fps,
        )
        logger.info("Tag family: %s", config.apriltag_family)
        if config.pose_enabled:
            logger.info("Pose estimation enabled (tag size: %.3f m)", config.pose_tag_size_m)
        else:
            logger.info("Pose estimation disabled (no calibration)")
        logger.info("Tracking timeout: %.2f s", config.tracking_lost_timeout_s)

    logger.info("Shutdown complete")
    return 0


def main() -> None:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args()
    sys.exit(run(args.config, args.log_level))
