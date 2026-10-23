"""Durability and startup recovery tests for the production monitoring config."""

from __future__ import annotations

import dataclasses
import os

import pytest

from tunglam_apriltag.camera.config_persistence import (
    CONFIG_BACKUP_COUNT,
    ConfigurationRecoveryError,
    MonitoringConfig,
    load_monitoring_config,
    load_monitoring_config_resilient,
    save_monitoring_config,
)
from tunglam_apriltag.web.application import WebUiApplication


def _config(port: int) -> MonitoringConfig:
    return dataclasses.replace(MonitoringConfig(), port=port)


def _sidecar(path, suffix: str):
    return path.with_name(f"{path.name}.{suffix}")


def test_save_fsyncs_and_refreshes_last_known_good(tmp_path, monkeypatch) -> None:
    path = tmp_path / "monitoring.toml"
    calls: list[int] = []
    real_fsync = os.fsync

    def recording_fsync(descriptor: int) -> None:
        calls.append(descriptor)
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", recording_fsync)

    save_monitoring_config(path, _config(8123))

    assert calls
    assert load_monitoring_config(path).port == 8123
    last_known_good = _sidecar(path, "last-known-good")
    assert load_monitoring_config(last_known_good).port == 8123
    assert path.read_bytes() == last_known_good.read_bytes()


def test_save_rotates_five_previous_valid_configs_newest_first(tmp_path) -> None:
    path = tmp_path / "monitoring.toml"
    for port in range(8101, 8108):
        save_monitoring_config(path, _config(port))

    assert load_monitoring_config(path).port == 8107
    assert [
        load_monitoring_config(_sidecar(path, f"backup.{index}")).port
        for index in range(1, CONFIG_BACKUP_COUNT + 1)
    ] == [8106, 8105, 8104, 8103, 8102]
    assert not _sidecar(path, "backup.6").exists()


def test_startup_recovers_corrupt_primary_from_last_known_good(tmp_path) -> None:
    path = tmp_path / "monitoring.toml"
    save_monitoring_config(path, _config(8201))
    path.write_text("[webui\ninvalid", encoding="utf-8")

    result = load_monitoring_config_resilient(path)

    assert result.config.port == 8201
    assert result.state == "recovered"
    assert result.source == "last-known-good"
    assert result.primary_error
    assert load_monitoring_config(path).port == 8201
    assert _sidecar(path, "corrupt").read_text(encoding="utf-8") == "[webui\ninvalid"


def test_startup_uses_rotating_backup_when_primary_and_lkg_are_corrupt(tmp_path) -> None:
    path = tmp_path / "monitoring.toml"
    save_monitoring_config(path, _config(8301))
    save_monitoring_config(path, _config(8302))
    path.write_text("not = [valid", encoding="utf-8")
    _sidecar(path, "last-known-good").write_text("also = [invalid", encoding="utf-8")

    result = load_monitoring_config_resilient(path)

    assert result.config.port == 8301
    assert result.state == "recovered"
    assert result.source == "backup.1"
    assert load_monitoring_config(path).port == 8301
    assert load_monitoring_config(_sidecar(path, "last-known-good")).port == 8301


def test_missing_primary_is_restored_instead_of_starting_empty(tmp_path) -> None:
    path = tmp_path / "monitoring.toml"
    save_monitoring_config(path, _config(8401))
    path.unlink()

    result = load_monitoring_config_resilient(path)

    assert result.config.port == 8401
    assert result.state == "recovered"
    assert result.source == "last-known-good"
    assert path.exists()


def test_invalid_primary_without_valid_recovery_fails_closed(tmp_path) -> None:
    path = tmp_path / "monitoring.toml"
    path.write_text("broken = [toml", encoding="utf-8")

    with pytest.raises(ConfigurationRecoveryError, match="recovery failed"):
        load_monitoring_config_resilient(path)


def test_first_run_without_any_config_still_uses_empty_defaults(tmp_path) -> None:
    result = load_monitoring_config_resilient(tmp_path / "monitoring.toml")

    assert result.state == "first_run"
    assert result.source == "defaults"
    assert result.config == MonitoringConfig()


def test_admin_metrics_expose_redacted_recovery_status(tmp_path) -> None:
    path = tmp_path / "config" / "monitoring.toml"
    save_monitoring_config(path, _config(8501))
    path.write_text("bad = [toml", encoding="utf-8")

    application = WebUiApplication(path, "operator-token", camera_admin_token="admin-token")
    try:
        status = application.metrics()["configuration"]
    finally:
        application.close()

    assert status["state"] == "recovered"
    assert status["loaded_from"] == "last-known-good"
    assert status["recovered"] is True
    assert "8501" not in str(status)
