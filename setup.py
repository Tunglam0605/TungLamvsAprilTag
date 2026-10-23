"""Platform-specific native extension build configuration."""

from __future__ import annotations

import sys

from setuptools import Extension, setup


def native_extensions() -> list[Extension]:
    """Build the portable C++ bridge automatically on Linux production hosts."""
    if not sys.platform.startswith("linux"):
        return []
    return [
        Extension(
            "tunglam_apriltag.detection._native_detector",
            sources=["native/native_detector.cpp"],
            language="c++",
            libraries=["dl"],
            extra_compile_args=[
                "-std=c++17",
                "-O3",
                "-fvisibility=hidden",
                "-fno-exceptions",
                "-fno-rtti",
            ],
            define_macros=[("NDEBUG", "1")],
        )
    ]


setup(ext_modules=native_extensions())

