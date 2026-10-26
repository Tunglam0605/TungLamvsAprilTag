"""Release-gate tests for the Warehouse-only RC3 cutover helper."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CUTOVER = ROOT / "deploy" / "warehouse-rc3-cutover-root.sh"
ROLLBACK = ROOT / "deploy" / "warehouse-rc3-rollback-root.sh"
STAGE = Path("/home/aubot/warehouse-webui-rc3-20261026/src")


def test_cutover_scripts_have_valid_shell_syntax_and_scope() -> None:
    for script in (CUTOVER, ROLLBACK):
        assert script.is_file(), script
        subprocess.run(["bash", "-n", str(script)], check=True, timeout=10)
        code = script.read_text()
        assert "tunglam-warehouse-vision.service" in code
        assert "systemctl restart tunglam-live-monitor.service" not in code
        assert "git reset" not in code
        assert "rm -rf" not in code
        assert "1231" not in code
        assert "123123" not in code


@pytest.mark.skipif(not STAGE.is_dir(), reason="RC3 test host not available")
def test_rc3_nonprivileged_preflight_preserves_services() -> None:
    proc = subprocess.run(
        ["bash", str(CUTOVER), "--check"],
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "WAREHOUSE_RC3_PREFLIGHT_OK" in proc.stdout
