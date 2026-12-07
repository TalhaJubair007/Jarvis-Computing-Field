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

        compatibility_url, compatibility_commit = kernel_adapt.resolve_compatibility_source(discovery)
        patch_repo = kernel_adapt.git_checkout_commit(
            compatibility_url, compatibility_commit, root / "compatibility-patches"
        )
        prefix = discovery["compatibility_source"]["patch_prefix"] + selected + "/"
        patch_paths = [
            item for item in discovery["compatibility_source"]
                .get("compatibility_patch_files_by_version", {}).get(selected, [])
            if item.startswith(prefix)
            and item.endswith(".patch")
            and not item.endswith("fix_50_add_susfs_in_gki-android16-6.12.patch")
        ]
        if not patch_paths:
            raise SystemExit("LIVE SUSFS PREFLIGHT FAILED: no manager compatibility patches were registered.")

        # Diagnose the complete patch set in order on a disposable staging copy.
        # A conflict is recorded instead of stopping at the first file so the
        # report shows every incompatible/already-integrated patch.
        staging = root / "manager-patch-staging"
        import shutil
        shutil.copytree(
            manager_root, staging, symlinks=True,
            ignore=shutil.ignore_patterns(".git", ".repo", "out", "build", ".gradle")
        )
        patch_results = []
        for relative in patch_paths:
            patch_file = patch_repo / relative
            forward = kernel_adapt.run(
                ["patch", "--batch", "--forward", "--dry-run", "-p1", "-i", str(patch_file)],
                cwd=staging, timeout=120
            )
            if forward.returncode == 0:
                applied = kernel_adapt.run(
                    ["patch", "--batch", "--forward", "-p1", "-i", str(patch_file)],
                    cwd=staging, timeout=120
                )
                patch_results.append({
                    "patch": relative.rsplit("/", 1)[-1],
                    "status": "applicable-and-applied" if applied.returncode == 0 else "apply-failed",
                    "detail": (applied.stdout + applied.stderr)[-1600:],
                })
                continue

            reverse = kernel_adapt.run(
                ["patch", "--batch", "--reverse", "--dry-run", "-p1", "-i", str(patch_file)],
                cwd=staging, timeout=120
            )
            if reverse.returncode == 0:
                patch_results.append({
                    "patch": relative.rsplit("/", 1)[-1],
                    "status": "already-applied",
                    "detail": (reverse.stdout + reverse.stderr)[-1600:],
                })
            else:
                patch_results.append({
                    "patch": relative.rsplit("/", 1)[-1],
                    "status": "conflict-or-partially-applied",
                    "forward": (forward.stdout + forward.stderr)[-2000:],
                    "reverse": (reverse.stdout + reverse.stderr)[-2000:],
                })

        conflicts = [item for item in patch_results if item["status"] in {
            "apply-failed", "conflict-or-partially-applied"
        }]
        report = {
            "result": "failed" if conflicts else "passed",
            "manager_repository": KSU_REPOSITORY,
            "manager_branch": KSU_BRANCH,
            "manager_commit": manager_commit,
            "kernel_version": discovery["kernel_version"],
            "android_version": discovery["android_version"],
            "susfs_branch": branch,
            "susfs_version": selected,
            "susfs_source_commit": discovery["primary_source"]["commit"],
            "compatibility_repository": discovery["compatibility_source"]["repository"],
            "compatibility_commit": compatibility_commit,
            "patches": patch_results,
        }
        print(json.dumps(report, indent=2))
        if conflicts:
            raise SystemExit("LIVE SUSFS PREFLIGHT FAILED: one or more versioned manager patches conflict with the selected fork.")


if __name__ == "__main__":
    main()
