from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_roi_assignment_frontend_contract() -> None:
    repository = pathlib.Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["node", "--test", str(repository / "tests" / "js" / "roi-assignments.test.mjs")],
        cwd=repository,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
