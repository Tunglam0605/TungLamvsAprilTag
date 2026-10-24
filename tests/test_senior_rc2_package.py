"""Contract tests for a separately installable, rollback-safe RC2 package."""

from __future__ import annotations

import pathlib
import subprocess

DEPLOY = pathlib.Path(__file__).resolve().parents[1] / "deploy"
RELEASE = "/home/aubot/TungLamvsAprilTag-senior-rc2-20261024"
UNITS = ("tunglam-live-monitor.service", "tunglam-warehouse-vision.service")


def test_rc2_cutover_targets_new_immutable_release_without_rewriting_config() -> None:
    text = (DEPLOY / "senior-rc2-cutover-root.sh").read_text()
    assert f"RELEASE={RELEASE}" in text
    assert 'OVERRIDE="$RELEASE/deploy/senior-rc2-code-path.conf"' in text
    assert 'test -z "$(git -C "$RELEASE" status --porcelain)"' in text
    assert 'test ! -e "$LIVE_DROPIN"' in text
    assert 'test ! -e "$WAREHOUSE_DROPIN"' in text
    assert "sqlite3.connect(f\"file:{original}?mode=ro\", uri=True)" in text
    assert "source.backup(destination" in text
    assert "PRAGMA quick_check" in text
    assert "systemctl restart \"$LIVE_UNIT\"" in text
    assert "systemctl restart \"$WAREHOUSE_UNIT\"" in text
    assert "http_ready http://127.0.0.1:8080/" in text
    assert "http_ready http://127.0.0.1:8081/" in text
    for unit in UNITS:
        assert unit in text


def test_rc2_rollback_removes_only_matching_candidate_dropins() -> None:
    text = (DEPLOY / "senior-rc2-rollback-root.sh").read_text()
    assert f"SOURCE={RELEASE}/deploy/senior-rc2-code-path.conf" in text
    assert "cmp -s \"$SOURCE\" \"$target\"" in text
    assert 'rm -f -- "$LIVE_DROPIN"' in text
    assert 'rm -f -- "$WAREHOUSE_DROPIN"' in text
    for unit in UNITS:
        assert unit in text
    assert "data/" not in text
    assert "sqlite3.connect" not in text
    assert "PRAGMA" not in text


def test_rc2_override_points_only_to_candidate_code() -> None:
    content = (DEPLOY / "senior-rc2-code-path.conf").read_text()
    assert content.count("Environment=PYTHONPATH=") == 1
    assert f"Environment=PYTHONPATH={RELEASE}/src" in content
    assert "ExecStart=" not in content
    assert "WorkingDirectory=" not in content
    assert "EnvironmentFile=" not in content


def test_rc2_shell_scripts_parse_cleanly() -> None:
    for name in ("senior-rc2-cutover-root.sh", "senior-rc2-rollback-root.sh"):
        result = subprocess.run(["bash", "-n", str(DEPLOY / name)], capture_output=True)
        assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")


def test_rc2_operator_runbook_mentions_physical_and_mqtt_acceptance() -> None:
    guide = (DEPLOY / "README-senior-rc2.md").read_text()
    assert "senior-rc2-cutover-root.sh --check" in guide
    assert "senior-rc2-cutover-root.sh --apply" in guide
    assert "senior-rc2-rollback-root.sh" in guide
    assert "25" in guide
    assert "PTZ" in guide
    assert "MQTT" in guide
    assert "soak" in guide.lower()
