"""Tests for the TOML compatibility layer."""

from __future__ import annotations

import pathlib

from tunglam_apriltag.compat.toml import load, loads


def test_toml_compat_loads_string() -> None:
    """The compatibility layer parses TOML strings on all supported Python versions."""
    parsed = loads("[camera]\nindex = 0\nwidth = 640\n")

    assert parsed["camera"]["index"] == 0
    assert parsed["camera"]["width"] == 640


def test_toml_compat_loads_file(tmp_path: pathlib.Path) -> None:
    """The compatibility layer parses binary TOML files."""
    config_path = tmp_path / "config.toml"
    config_path.write_text("[pose]\nenabled = true\n", encoding="utf-8")

    with open(config_path, "rb") as fh:
        parsed = load(fh)

    assert parsed["pose"]["enabled"] is True


def test_source_imports_toml_only_through_compat() -> None:
    """Source modules should not import tomli/tomllib directly."""
    src_root = pathlib.Path(__file__).resolve().parent.parent / "src" / "tunglam_apriltag"
    offenders: list[str] = []
    for path in src_root.rglob("*.py"):
        if path.parts[-2:] == ("compat", "toml.py"):
            continue
        text = path.read_text(encoding="utf-8")
        if "import tomli" in text or "from tomli" in text or "import tomllib" in text:
            offenders.append(str(path.relative_to(src_root)))

    assert offenders == []
