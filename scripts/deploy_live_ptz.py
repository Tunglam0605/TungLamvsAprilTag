"""Apply a hash-checked overlay to the deployed live-monitor version.

Defaults to verification only. No SSH credentials are stored by this script.
The bundle is generated from the tested deployment snapshot, not local main.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import tempfile
from datetime import datetime

try:
    import tomllib
except ImportError:
    import tomli as tomllib


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def within(root: pathlib.Path, relative: str) -> pathlib.Path:
    path = (root / relative).resolve()
    if root not in path.parents:
        raise ValueError(f"Path outside requested root: {relative}")
    return path


def enable_camera(data: bytes, camera_id: str) -> bytes:
    text = data.decode("utf-8")
    original = tomllib.loads(text)
    camera = next((c for c in original.get("cameras", []) if c["id"] == camera_id), None)
    if camera is None or camera.get("role") != "live_monitor" or not camera.get("enabled", True):
        raise ValueError("Requested camera must be an enabled live-monitor camera")
    count = 0

    def replace(match: re.Match) -> str:
        nonlocal count
        block = match[0]
        entry = tomllib.loads(block)["cameras"][0]
        if entry.get("id") != camera_id:
            return block
        count += 1
        for name, value in (("ptz_enabled", "true"), ("onvif_port", str(camera.get("onvif_port", 80)))):
            pattern = rf"(?m)^{name}\s*=.*$"
            line = f"{name} = {value}"
            block = re.sub(pattern, line, block) if re.search(pattern, block) else block.rstrip() + "\n" + line + "\n\n"
        return block

    updated = re.sub(r"(?ms)^\[\[cameras\]\]\s*\n.*?(?=^\[|\Z)", replace, text)
    if count != 1:
        raise ValueError("Expected exactly one camera block")
    expected = tomllib.loads(text)
    selected = next(c for c in expected["cameras"] if c["id"] == camera_id)
    selected.update(ptz_enabled=True, onvif_port=camera.get("onvif_port", 80))
    if tomllib.loads(updated) != expected:
        raise ValueError("Config update changed unrelated settings")
    return updated.encode("utf-8")


def atomic_write(path: pathlib.Path, data: bytes, mode: int) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".ptz-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path("/opt/tunglam-apriltag"))
    parser.add_argument("--bundle", type=pathlib.Path, required=True)
    parser.add_argument("--config-root", type=pathlib.Path,
                        help="Root holding config/monitoring.toml if different from source root")
    parser.add_argument("--enable-camera")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    root, bundle = args.root.resolve(), args.bundle.resolve()
    config_root = args.config_root.resolve() if args.config_root else root
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    pending = []
    for item in manifest["files"]:
        destination = within(root, item["path"])
        source = within(bundle, item["path"])
        data = source.read_bytes()
        if digest(data) != item["after_sha256"]:
            raise ValueError(f"Bundle checksum mismatch: {item['path']}")
        before = destination.read_bytes() if destination.exists() else None
        if (digest(before) if before is not None else None) != item["before_sha256"]:
            raise ValueError(f"Production changed since snapshot: {item['path']}")
        if source.suffix == ".py":
            compile(data, item["path"], "exec")
        pending.append((item["path"], destination, data))
    if args.enable_camera:
        relative = "config/monitoring.toml"
        path = within(config_root, relative)
        pending.append((relative, path, enable_camera(path.read_bytes(), args.enable_camera)))
    print(f"Verified {len(manifest['files'])} source files and configuration constraints")
    if not args.apply:
        print("Dry run complete; no production files changed")
        return

    backup = root / "ptz-backups" / datetime.now().strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.chmod(backup, 0o700)
    saved = []
    for relative, path, _ in pending:
        saved.append({"path": relative, "absolute_path": str(path), "existed": path.exists()})
        if path.exists():
            copy = within(backup, relative)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy)
    (backup / "restore-manifest.json").write_text(json.dumps(saved, indent=2), encoding="utf-8")
    try:
        for _, path, data in pending:
            mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
            atomic_write(path, data, mode)
    except Exception:
        for item in saved:
            path = pathlib.Path(item["absolute_path"])
            if item["existed"]:
                old = within(backup, item["path"])
                atomic_write(path, old.read_bytes(), old.stat().st_mode & 0o777)
            elif path.exists():
                path.unlink()
        raise
    print(f"Applied overlay; backup: {backup}")
    print("Restart tunglam-apriltag.service, then verify service and authenticated PTZ capabilities")


if __name__ == "__main__":
    main()
