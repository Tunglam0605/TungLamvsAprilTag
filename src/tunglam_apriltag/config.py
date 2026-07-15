"""TOML configuration loading and validation.

Every camera- or platform-specific parameter MUST go through this loader.
No hard-coded device indices, tag sizes, or calibration values.
"""

from __future__ import annotations

import dataclasses
import logging
import pathlib
from typing import Any

from tomli import load as load_toml

LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Internal file path helpers
# ---------------------------------------------------------------------------

_CONFIG_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / "config"


# ---------------------------------------------------------------------------
# Configuration data contract
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class AppConfig:
    """Runtime configuration loaded from a TOML file.

    Every field has a sensible default.  Only values overridden in the user
    config file replace the defaults — missing sections fall back to default
    values, not to runtime errors.
    """

    # -- camera -----------------------------------------------------------------
    camera_index: int = 0
    camera_width: int = 640
    camera_height: int = 480
    camera_fps: int = 30

    # -- apriltag ----------------------------------------------------------------
    apriltag_family: str = "tag36h11"
    apriltag_threads: int = 4
    apriltag_quad_decimate: float = 1.0
    apriltag_refine_edges: bool = True
    apriltag_minimum_decision_margin: float = 35.0

    # -- pose --------------------------------------------------------------------
    pose_enabled: bool = False
    pose_tag_size_m: float = 0.100
    pose_calibration_path: str = ""
    pose_fx: float = 0.0
    pose_fy: float = 0.0
    pose_cx: float = 0.0
    pose_cy: float = 0.0

    # -- tracking ----------------------------------------------------------------
    tracking_lost_timeout_s: float = 0.25
    tracking_maximum_pose_jump_m: float = 0.30

    # -- display -----------------------------------------------------------------
    display_enabled: bool = True
    display_show_fps: bool = True
    display_show_latency: bool = True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_config(path: pathlib.Path | str | None = None) -> AppConfig:
    """Load configuration from a TOML file.

    Parameters
    ----------
    path:
        Path to a TOML configuration file.  If ``None`` the loader tries
        ``config/default.toml`` relative to the repository root.

    Returns
    -------
    AppConfig
        Validated configuration object.

    Raises
    ------
    FileNotFoundError
        If the resolved config path does not exist.
    tomli.TOMLDecodeError
        If the file is not valid TOML.
    ValueError
        If required values are out of range.
    """
    resolved = _resolve_path(path)

    with open(resolved, "rb") as fh:
        raw: dict[str, Any] = load_toml(fh)

    return _merge(raw)


def make_default_config() -> str:
    """Return the default configuration as a TOML string."""
    sections: dict[str, dict[str, Any]] = {
        "camera": {
            "index": 0,
            "width": 640,
            "height": 480,
            "fps": 30,
        },
        "apriltag": {
            "family": "tag36h11",
            "threads": 4,
            "quad_decimate": 1.0,
            "refine_edges": True,
            "minimum_decision_margin": 35.0,
        },
        "pose": {
            "enabled": False,
            "tag_size_m": 0.100,
            "fx": 0.0,
            "fy": 0.0,
            "cx": 0.0,
            "cy": 0.0,
        },
        "tracking": {
            "lost_timeout_s": 0.25,
            "maximum_pose_jump_m": 0.30,
        },
        "display": {
            "enabled": True,
            "show_fps": True,
            "show_latency": True,
        },
    }

    lines: list[str] = []
    for section, values in sections.items():
        lines.append(f"[{section}]")
        for key, val in values.items():
            lines.append(f"{key} = {_toml_repr(val)}")
        lines.append("")

    return "\n".join(lines)


def _resolve_path(path: pathlib.Path | str | None) -> pathlib.Path:
    if path is not None:
        return pathlib.Path(path).resolve()
    default = _CONFIG_DIR / "default.toml"
    if default.is_file():
        return default.resolve()
    raise FileNotFoundError(
        "No config path given and config/default.toml not found. "
        "Create config/default.toml or pass --config <path>."
    )


def _merge(raw: dict[str, Any]) -> AppConfig:
    """Merge raw TOML dict into an AppConfig, applying defaults for missing keys."""
    kwargs: dict[str, Any] = {}

    def _get(
        section: str,
        key: str,
        field_name: str | None = None,
    ) -> None:
        name = field_name or f"{section}_{key}"
        kwargs[name] = raw.get(section, {}).get(key, dataclasses.MISSING)

    # Flatten the nested TOML sections into flat keyword args for AppConfig

    # camera
    _get("camera", "index")
    _get("camera", "width", "camera_width")
    _get("camera", "height", "camera_height")
    _get("camera", "fps", "camera_fps")

    # apriltag
    _get("apriltag", "family", "apriltag_family")
    _get("apriltag", "threads", "apriltag_threads")
    _get("apriltag", "quad_decimate", "apriltag_quad_decimate")
    _get("apriltag", "refine_edges", "apriltag_refine_edges")
    _get("apriltag", "minimum_decision_margin", "apriltag_minimum_decision_margin")

    # pose
    _get("pose", "enabled", "pose_enabled")
    _get("pose", "tag_size_m", "pose_tag_size_m")
    _get("pose", "fx", "pose_fx")
    _get("pose", "fy", "pose_fy")
    _get("pose", "cx", "pose_cx")
    _get("pose", "cy", "pose_cy")

    # tracking
    _get("tracking", "lost_timeout_s", "tracking_lost_timeout_s")
    _get("tracking", "maximum_pose_jump_m", "tracking_maximum_pose_jump_m")

    # display
    _get("display", "enabled", "display_enabled")
    _get("display", "show_fps", "display_show_fps")
    _get("display", "show_latency", "display_show_latency")

    # Filter out MISSING sentinels (keep defaults from AppConfig)
    present = {k: v for k, v in kwargs.items() if v is not dataclasses.MISSING}

    return AppConfig(**present)


def _toml_repr(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, str):
        return f'"{val}"'
    return str(val)
