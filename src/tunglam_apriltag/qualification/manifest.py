"""Append-only JSONL storage with validation and containment checks."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

from .models import RecognitionSample

MANIFEST_NAME = "manifest.jsonl"


class ManifestError(ValueError):
    pass


def safe_image_path(dataset_dir: Path, relative_path: str) -> Path:
    root = dataset_dir.resolve()
    candidate = (root / relative_path).resolve()
    if not relative_path or candidate == root or root not in candidate.parents:
        raise ManifestError(f"image_path escapes dataset root: {relative_path!r}")
    return candidate


def read_manifest(
    dataset_dir: str | Path, manifest_name: str = MANIFEST_NAME
) -> Iterator[RecognitionSample]:
    root = Path(dataset_dir)
    path = root / manifest_name
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
                if not isinstance(raw, dict):
                    raise ValueError("JSON value must be an object")
                sample = RecognitionSample.from_dict(raw)
                if sample.image_path:
                    safe_image_path(root, sample.image_path)
                yield sample
            except (json.JSONDecodeError, ValueError, TypeError) as exc:
                raise ManifestError(f"{path}: line {line_number}: {exc}") from exc


def append_sample(
    dataset_dir: str | Path, sample: RecognitionSample, manifest_name: str = MANIFEST_NAME
) -> None:
    root = Path(dataset_dir)
    root.mkdir(parents=True, exist_ok=True)
    if sample.image_path:
        safe_image_path(root, sample.image_path)
    encoded = json.dumps(
        sample.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    with (root / manifest_name).open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(encoded + "\n")
        stream.flush()
        os.fsync(stream.fileno())

