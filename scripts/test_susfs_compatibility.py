#!/usr/bin/env python3
"""Regression tests for the KernelSU-Next SUSFS compatibility patch handoff."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feature_discovery
import kernel_adapt


COMPAT_COMMIT = "0123456789abcdef0123456789abcdef01234567"
SUSFS_COMMIT = "89abcdef0123456789abcdef0123456789abcdef"
PATCH_PATH = "next/susfs_fix_patches/stable/v2.4.0/fix_manager_compat.patch"


def discovery_report() -> dict:
    return {
        "feature": "SUSFS",
        "requested_version": "latest",
        "selected_version": "v2.4.0",
        "manager": "kernelsu-next",
        "kernel_version": "6.6.162",
        "android_version": "android15",
        "susfs_branch": "gki-android15-6.6",
        "primary_source": {"commit": SUSFS_COMMIT, "header_version": "v2.4.0"},
        "compatibility_commit": COMPAT_COMMIT,
        "compatibility_source": {
            "repository": "WildKernels/kernel_patches",
            "branch": "main",
            "commit": COMPAT_COMMIT,
            "patch_prefix": "next/susfs_fix_patches/stable/",
            "available_compatibility_patch_versions": ["v2.4.0"],
            "compatibility_patch_files_by_version": {"v2.4.0": [PATCH_PATH]},
        },
    }


def test_discovery_emits_explicit_compatibility_commit():
    matrix = {
        "repository": "WildKernels/kernel_patches",
        "branch": "main",
        "commit": COMPAT_COMMIT,
        "patch_prefix": "next/susfs_fix_patches/stable/",
        "available_compatibility_patch_versions": ["v2.4.0"],
        "compatibility_patch_files_by_version": {"v2.4.0": [PATCH_PATH]},
    }
    release_pin = {
        "version": "v2.4.0",
        "commit": SUSFS_COMMIT,
        "selection_method": "fixture",
    }
    upstream = {
        "commit": SUSFS_COMMIT,
        "header_version": "v2.4.0",
        "kernel_patch_available": True,
        "branch_url": "https://gitlab.example/susfs",
    }
    with patch.object(feature_discovery, "integration_versions", return_value=matrix), \
         patch.object(feature_discovery, "susfs_release_matrix", return_value=release_pin), \
         patch.object(feature_discovery, "gitlab_commit_info", return_value=upstream), \
         patch.object(feature_discovery, "community_search", return_value=[]):
        report = feature_discovery.discover_susfs(
            "6.6.162", "", "kernelsu-next", "latest"
        )
    assert report["compatibility_commit"] == COMPAT_COMMIT, report
    assert report["compatibility_source"]["commit"] == COMPAT_COMMIT, report
    assert report["primary_source"]["commit"] == SUSFS_COMMIT, report


def test_consumer_accepts_both_compatibility_commit_locations():
    new_schema = discovery_report()
    url, commit = kernel_adapt.resolve_compatibility_source(new_schema)
    assert url == "https://github.com/WildKernels/kernel_patches.git", url
    assert commit == COMPAT_COMMIT, commit

    old_schema = discovery_report()
    old_schema.pop("compatibility_commit")
    url, commit = kernel_adapt.resolve_compatibility_source(old_schema)
    assert url == "https://github.com/WildKernels/kernel_patches.git", url
    assert commit == COMPAT_COMMIT, commit


def test_real_manager_compatibility_patch_application_uses_pinned_commit():
    patch_body = (
        "--- a/manager-compat.txt\n"
        "+++ b/manager-compat.txt\n"
        "@@ -1,1 +1,2 @@\n"
        " base\n"
        "+SUSFS compatibility applied\n"
    )
    with tempfile.TemporaryDirectory(prefix="jarvis-susfs-compat-test-") as temp:
        root = Path(temp)
        manager_root = root / "manager"
        report_root = root / "reports"
        manager_root.mkdir()
        (manager_root / ".git").mkdir()
        (manager_root / "manager-compat.txt").write_text("base\n", encoding="utf-8")
        report_root.mkdir()
        requested = {}

        def fake_checkout(repository_url: str, commit: str, destination: Path) -> Path:
            requested["repository_url"] = repository_url
            requested["commit"] = commit
            destination.mkdir(parents=True, exist_ok=True)
            patch_file = destination / PATCH_PATH
            patch_file.parent.mkdir(parents=True, exist_ok=True)
            patch_file.write_text(patch_body, encoding="utf-8")
            return destination

        with patch.object(kernel_adapt, "git_checkout_commit", side_effect=fake_checkout):
            result = kernel_adapt.apply_manager_compatibility_set(
                manager_root, discovery_report(), report_root
            )

        assert requested == {
            "repository_url": "https://github.com/WildKernels/kernel_patches.git",
            "commit": COMPAT_COMMIT,
        }, requested
        assert (manager_root / "manager-compat.txt").read_text(encoding="utf-8") == (
            "base\nSUSFS compatibility applied\n"
        )
        assert result["status"] == "applied-or-already-present", result
        assert result["compatibility_commit"] == COMPAT_COMMIT, result
        assert result["patches"] == [
            {"patch": "fix_manager_compat.patch", "status": "applicable"}
        ], result
        # Idempotent re-application must not duplicate the patch.
        with patch.object(kernel_adapt, "git_checkout_commit", side_effect=fake_checkout):
            second = kernel_adapt.apply_manager_compatibility_set(
                manager_root, discovery_report(), report_root
            )
        assert second["patches"] == [
            {"patch": "fix_manager_compat.patch", "status": "already-applied"}
        ], second
        assert (manager_root / "manager-compat.txt").read_text(encoding="utf-8") == (
            "base\nSUSFS compatibility applied\n"
        )


def test_missing_or_invalid_compatibility_sha_is_a_hard_stop():
    invalid = discovery_report()
    invalid["compatibility_commit"] = "main"
    invalid["compatibility_source"]["commit"] = ""
    try:
        kernel_adapt.resolve_compatibility_source(invalid)
    except SystemExit as exc:
        assert "full immutable Git commit" in str(exc), exc
    else:
        raise AssertionError("Missing immutable compatibility commit must stop SUSFS integration.")


if __name__ == "__main__":
    test_discovery_emits_explicit_compatibility_commit()
    test_consumer_accepts_both_compatibility_commit_locations()
    test_real_manager_compatibility_patch_application_uses_pinned_commit()
    test_missing_or_invalid_compatibility_sha_is_a_hard_stop()
    print("SUSFS compatibility handoff tests passed: schema, immutable checkout, actual patch application, and idempotence.")
