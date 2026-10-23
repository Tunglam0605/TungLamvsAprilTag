"""One-time, non-overwriting migration from combined to independent configs."""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from tunglam_apriltag.camera.config_persistence import (
    load_monitoring_config,
    save_monitoring_config,
)
from tunglam_apriltag.runtime.role_scope import scope_monitoring_config


def split_config_files(source: Path | str, destination: Path | str) -> tuple[Path, Path]:
    """Create two validated files without modifying or replacing the source."""
    source_path, output_dir = Path(source).resolve(), Path(destination).resolve()
    live_path = output_dir / "live.toml"
    warehouse_path = output_dir / "warehouse.toml"
    if not source_path.is_file():
        raise FileNotFoundError("Combined monitoring config does not exist")
    if live_path.exists() or warehouse_path.exists():
        raise FileExistsError("Split config output already exists; refusing overwrite")
    original = load_monitoring_config(source_path)
    live = dataclasses.replace(scope_monitoring_config(original, "live_monitor"), port=8080)
    warehouse = dataclasses.replace(
        scope_monitoring_config(original, "warehouse_vision"), port=8081
    )
    save_monitoring_config(live_path, live)
    save_monitoring_config(warehouse_path, warehouse)
    return live_path, warehouse_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stage disjoint Live/Warehouse TOML config files")
    parser.add_argument("--source", default="config/monitoring.toml")
    parser.add_argument("--output-dir", default="config")
    parser.add_argument(
        "--write", action="store_true", help="Create files after an explicit review"
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    source, destination = Path(args.source).resolve(), Path(args.output_dir).resolve()
    if not args.write:
        print("Dry run: no files changed. Review source and run with --write to stage split.")
        print(f"Source: {source}")
        print(f"Outputs: {destination / 'live.toml'}, {destination / 'warehouse.toml'}")
        return 0
    try:
        live_path, warehouse_path = split_config_files(source, destination)
    except (OSError, TypeError, ValueError) as exc:
        print(f"Migration aborted: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"Created: {live_path}, {warehouse_path}; original is unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
