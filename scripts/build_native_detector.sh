#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python_bin="${1:-${project_root}/.venv/bin/python}"

cd "${project_root}"
"${python_bin}" -m pip install --no-deps -e .
"${python_bin}" -c "from tunglam_apriltag.detection import _native_detector; print('Native detector import OK:', _native_detector.__file__)"
