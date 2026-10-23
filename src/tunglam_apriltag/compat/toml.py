"""TOML reader compatibility layer.

Python 3.11+ provides ``tomllib`` in the standard library. Python 3.9/3.10
need the third-party ``tomli`` package. Source modules should import TOML
helpers from this file instead of depending on one implementation directly.
"""

from __future__ import annotations

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # Python 3.9/3.10
    import tomli as tomllib  # type: ignore[no-redef]

TOMLDecodeError = tomllib.TOMLDecodeError
load = tomllib.load
loads = tomllib.loads


