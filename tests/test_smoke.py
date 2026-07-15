"""Basic smoke tests for Phase 0 — Project Foundation."""

from __future__ import annotations

import pathlib

import pytest

from tunglam_apriltag import __version__
from tunglam_apriltag.app import build_parser, run
from tunglam_apriltag.config import AppConfig, load_config, make_default_config

# ---------------------------------------------------------------------------
# Package
# ---------------------------------------------------------------------------


class TestPackage:
    def test_version_is_string(self) -> None:
        assert isinstance(__version__, str)
        assert len(__version__) > 0


# ---------------------------------------------------------------------------
# CLI parser
# ---------------------------------------------------------------------------


class TestCliParser:
    def test_build_parser(self) -> None:
        parser = build_parser()
        assert parser.prog == "tunglam-apriltag"

    def test_parser_accepts_config(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--config", "my.toml"])
        assert args.config == "my.toml"
        assert args.log_level == "INFO"

    def test_parser_accepts_log_level(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--log-level", "DEBUG"])
        assert args.log_level == "DEBUG"
        assert args.config is None

    @pytest.mark.parametrize("flag", ["--version", "-V"])
    def test_parser_version(self, flag: str) -> None:
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args([flag])


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


class TestConfigLoader:
    def test_load_default_config(self) -> None:
        """Loading the shipped default.toml must succeed."""
        cfg_path = pathlib.Path(__file__).resolve().parent.parent / "config" / "default.toml"
        config = load_config(cfg_path)
        assert isinstance(config, AppConfig)
        assert config.camera_index == 0
        assert config.camera_width == 640
        assert config.camera_height == 480
        assert config.camera_fps == 30
        assert config.apriltag_family == "tag36h11"
        assert config.pose_enabled is False
        assert config.display_enabled is True

    def test_default_config_has_expected_fields(self) -> None:
        """Ensure all AppConfig fields are present in the TOML default."""
        cfg_path = pathlib.Path(__file__).resolve().parent.parent / "config" / "default.toml"
        config = load_config(cfg_path)
        # Mandatory fields
        assert config.apriltag_family == "tag36h11"
        assert config.tracking_lost_timeout_s == 0.25

    def test_missing_config_raises(self) -> None:
        """Loading a non-existent path must raise FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            load_config("/nonexistent/config.toml")

    def test_make_default_config_returns_valid_toml(self) -> None:
        """make_default_config() must produce valid TOML that can be loaded."""
        import tomli

        raw = make_default_config()
        parsed = tomli.loads(raw)
        assert "camera" in parsed
        assert parsed["camera"]["index"] == 0
        assert "apriltag" in parsed
        assert parsed["apriltag"]["family"] == "tag36h11"


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


class TestApp:
    def test_run_with_default_config(self, tmp_path: pathlib.Path) -> None:
        """Running the app skeleton must succeed when config exists."""
        rc = run(config_path=None, log_level="INFO")
        assert rc == 0

    def test_run_with_missing_config_returns_nonzero(self) -> None:
        """Running without config and without default.toml must fail."""
        rc = run(config_path="/nonexistent/config.toml", log_level="INFO")
        assert rc == 1

    def test_smoke_import(self) -> None:
        """All subpackages must import without error."""
        import tunglam_apriltag.camera  # noqa: F401
        import tunglam_apriltag.communication  # noqa: F401
        import tunglam_apriltag.detection  # noqa: F401
        import tunglam_apriltag.filtering  # noqa: F401
        import tunglam_apriltag.geometry  # noqa: F401
        import tunglam_apriltag.tracking  # noqa: F401
        import tunglam_apriltag.visualization  # noqa: F401
