#!/usr/bin/env python3
"""Live preflight of the selected KernelSU-Next SUSFS manager compatibility set.

This clones the current SUSFS-enabled KernelSU-Next fork into a temporary
workspace, resolves the latest compatible SUSFS release for Onyx's 6.6 line,
and applies the exact versioned manager patch set to a disposable checkout.
No repository source or device tree is modified.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kernel_adapt

KSU_REPOSITORY = "https://github.com/pershoot/KernelSU-Next.git"
KSU_BRANCH = "dev-susfs"
KERNEL_VERSION = "6.6.162"


def run(command: list[str], cwd: Path | None = None, timeout: int = 600) -> str:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        raise SystemExit(
            "LIVE SUSFS PREFLIGHT FAILED: "
            + " ".join(command)
            + "\n"
            + (result.stdout + result.stderr)[-5000:]
        )
    return result.stdout.strip()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="jarvis-live-susfs-manager-") as temp:
        root = Path(temp)
        discovery_path = root / "susfs-discovery.json"
        run([
            sys.executable,
            str(Path(__file__).with_name("feature_discovery.py")),
            "--feature", "susfs",
            "--kernel-version", KERNEL_VERSION,
            "--android-version", "",
            "--manager", "kernelsu-next",
            "--version", "latest",
            "--output", str(discovery_path),
        ], timeout=300)
        discovery = json.loads(discovery_path.read_text(encoding="utf-8"))

        selected = discovery.get("selected_version", "")
        branch = discovery.get("susfs_branch", "")
        if selected != "v2.4.0" or branch != "gki-android15-6.6":
            raise SystemExit(
                "LIVE SUSFS PREFLIGHT FAILED: Onyx 6.6 resolved an unexpected "
                f"compatibility target ({selected}, {branch})."
            )

        manager_root = root / "kernelsu-next-susfs"
        run([
            "git", "clone", "--filter=blob:none", "--no-checkout",
            KSU_REPOSITORY, str(manager_root),
        ], timeout=600)
        run([
            "git", "-C", str(manager_root), "fetch", "--depth=1",
            "origin", KSU_BRANCH,
        ], timeout=600)
        run([
            "git", "-C", str(manager_root), "checkout", "--detach", "FETCH_HEAD",
        ], timeout=120)
        manager_commit = run([
            "git", "-C", str(manager_root), "rev-parse", "HEAD",
        ], timeout=30)
        if len(manager_commit) != 40:
            raise SystemExit("LIVE SUSFS PREFLIGHT FAILED: manager fork did not resolve to an immutable SHA.")

        git_status_before = run([
            "git", "-C", str(manager_root), "status", "--porcelain",
        ], timeout=30)
        if git_status_before:
            raise SystemExit("LIVE SUSFS PREFLIGHT FAILED: fresh manager checkout is unexpectedly dirty.")

        result = kernel_adapt.apply_manager_compatibility_set(
            manager_root, discovery, root / "reports"
        )
        if result.get("status") != "native-susfs-integration-verified":
            raise SystemExit(
                "LIVE SUSFS PREFLIGHT FAILED: selected manager fork does not expose a complete "
                "native SUSFS integration and is not safe for the old compatibility overlay: "
                + json.dumps(result, indent=2)
            )

        required_checks = {
            "feature_kconfig", "feature_options", "kbuild_susfs_guards",
            "early_susfs_initialization", "zygote_setuid_integration",
            "exec_and_path_compatibility", "susfs_umount_path",
            "selinux_batch_sid_handling", "susfs_supercall_dispatch",
            "unified_toolkit_handler",
        }
        passed = set(result.get("checks", []))
        if passed != required_checks:
            raise SystemExit(
                "LIVE SUSFS PREFLIGHT FAILED: native integration checks are incomplete: "
                + json.dumps({"passed": sorted(passed), "expected": sorted(required_checks)}, indent=2)
            )

        git_status_after = run([
            "git", "-C", str(manager_root), "status", "--porcelain",
        ], timeout=30)
        if git_status_after:
            raise SystemExit(
                "LIVE SUSFS PREFLIGHT FAILED: native integration verification modified manager source unexpectedly."
            )

        print(json.dumps({
            "result": "passed",
            "manager_repository": KSU_REPOSITORY,
            "manager_branch": KSU_BRANCH,
            "manager_commit": manager_commit,
            "kernel_version": discovery["kernel_version"],
            "android_version": discovery["android_version"],
            "susfs_branch": branch,
            "susfs_version": selected,
            "susfs_source_commit": discovery["primary_source"]["commit"],
            "compatibility_repository": discovery["compatibility_source"]["repository"],
            "compatibility_commit": discovery["compatibility_commit"],
            "native_integration": result,
            "versioned_patch_overlay": "skipped because native integration was fully verified",
            "manager_source_clean": True,
        }, indent=2))

if __name__ == "__main__":
    main()
