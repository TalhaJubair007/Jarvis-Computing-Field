#!/usr/bin/env python3
"""Regression tests for the environment the universal builder hands to kernel make."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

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


def test_rust_toolchain_script_picks_a_compiler_the_tree_builds_with():
    # ".u1" marks Android's patched rustc. Upstream has those features one release later.
    script = Path(__file__).resolve().parent / "kernel_rust_toolchain.sh"
    for named, expected in (("1.81.0.u1", "1.82.0"), ("1.83.0", "1.83.0")):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tree, tools = root / "tree", root / "bin"
            (tree / "arch/arm64/configs").mkdir(parents=True)
            (tree / "scripts").mkdir()
            tools.mkdir()
            (tree / "arch/arm64/configs/gki_defconfig").write_text("CONFIG_RUST=y\n")
            (tree / "build.config.constants").write_text("RUSTC_VERSION=" + named + "\n")
            (tree / "scripts/min-tool-version.sh").write_text('echo 0.65.1\n')
            for tool in ("rustup", "cargo"):
                stub = tools / tool
                stub.write_text('#!/bin/sh\necho "' + tool + ' $*" >> "' + str(root / "calls") + '"\n')
                stub.chmod(0o755)
            env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"], GITHUB_ENV=str(root / "env"))
            subprocess.run(["bash", str(script), str(tree)], env=env, check=True, capture_output=True)
            calls = (root / "calls").read_text()
            assert "rustup toolchain install " + expected + " " in calls, calls
            assert "rust-src" in calls
            assert "cargo +" + expected + " install bindgen-cli --version 0.65.1" in calls, calls
            assert (root / "env").read_text() == "RUSTUP_TOOLCHAIN=" + expected + "\n"


if __name__ == "__main__":
    test_workflow_target_input_does_not_reach_make()
    test_device_profile_settings_reach_make()
    test_rust_toolchain_script_picks_a_compiler_the_tree_builds_with()
    print("Universal builder environment tests passed.")
