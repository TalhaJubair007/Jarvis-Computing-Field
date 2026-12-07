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

        report_root = root / "reports"
        report_root.mkdir()
        result = kernel_adapt.apply_manager_compatibility_set(
            manager_root, discovery, report_root
        )
        patches = result.get("patches", [])
        if result.get("status") != "applied-or-already-present" or not patches:
            raise SystemExit(
                "LIVE SUSFS PREFLIGHT FAILED: no versioned manager patch set was applied: "
                + json.dumps(result, indent=2)
            )
        if any(item.get("status") not in {"applicable", "already-applied"} for item in patches):
            raise SystemExit("LIVE SUSFS PREFLIGHT FAILED: an unexpected patch status was reported.")

        # Re-run against the same disposable checkout to verify no patch gets
        # duplicated and every selected patch is recognized as already applied.
        second_report_root = root / "reports-second-pass"
        second_report_root.mkdir()
        second = kernel_adapt.apply_manager_compatibility_set(
            manager_root, discovery, second_report_root
        )
        second_patches = second.get("patches", [])
        if not second_patches or any(item.get("status") != "already-applied" for item in second_patches):
            raise SystemExit(
                "LIVE SUSFS PREFLIGHT FAILED: manager patch set is not idempotent: "
                + json.dumps(second, indent=2)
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
            "patches": patches,
            "second_pass": second_patches,
        }, indent=2))


if __name__ == "__main__":
    main()
