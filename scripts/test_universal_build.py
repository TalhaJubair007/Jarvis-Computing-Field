#!/usr/bin/env python3
"""Regression tests for the environment the universal builder hands to kernel make."""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import universal_build as build


def test_workflow_target_input_does_not_reach_make():
    # bindgen reads TARGET as a compiler target triple. An empty one switched Rust off.
    for value in ("", "onyx_defconfig"):
        env = build.kernel_make_environment({}, {"TARGET": value, "PATH": "/usr/bin"})
        assert "TARGET" not in env
        assert (env["ARCH"], env["LLVM"], env["PATH"]) == ("arm64", "1", "/usr/bin")


def test_device_profile_settings_reach_make():
    profile = {"msm_arch": "sun", "variant": "perf", "kernel_cflags": ["-DX"]}
    env = build.kernel_make_environment(profile, {"KCFLAGS": "-O2"})
    assert (env["MSM_ARCH"], env["VARIANT"], env["KCFLAGS"]) == ("sun", "perf", "-O2 -DX")


if __name__ == "__main__":
    test_workflow_target_input_does_not_reach_make()
    test_device_profile_settings_reach_make()
    print("Universal builder environment tests passed.")
