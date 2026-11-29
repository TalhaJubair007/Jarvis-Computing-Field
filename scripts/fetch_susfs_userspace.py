#!/usr/bin/env python3
"""Fetch a version-pinned SUSFS userspace companion without executing it."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

REPO = "sidex15/susfs4ksu-module"
API = "https://api.github.com/repos/" + REPO + "/releases?per_page=50"
SUPPORTED_MANAGERS = {"kernelsu", "kernelsu-next"}
MAX_BYTES = 120 * 1024 * 1024


def fail(message: str) -> None:
    raise SystemExit("SUSFS USERSPACE ERROR: " + message)


def request(url: str, limit: int = MAX_BYTES) -> tuple[bytes, str]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https:" or parsed.hostname not in {
        "api.github.com", "github.com", "release-assets.githubusercontent.com",
        "objects.githubusercontent.com"
    }:
        fail("Refusing an untrusted userspace download host: " + (parsed.hostname or "unknown"))
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "Jarvis-SUSFS-Userspace-Resolver/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            final = response.geturl()
            data = response.read(limit + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        fail("Upstream request failed: " + str(exc))
    if len(data) > limit:
        fail("The userspace archive exceeds the 120 MiB safety limit.")
    final_host = (urllib.parse.urlsplit(final).hostname or "").lower()
    if urllib.parse.urlsplit(final).scheme != "https:" or not (
        final_host in {"api.github.com", "github.com"} or final_host.endswith(".githubusercontent.com")
    ):
        fail("The release download redirected to an untrusted host.")
    return data, final


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manager", required=True)
    p.add_argument("--version", default="latest")
    p.add_argument("--output", required=True)
    p.add_argument("--report", required=True)
    p.add_argument("--kernel-version", default="latest-compatible")
    a = p.parse_args()

    manager = re.sub(r"[^a-z0-9-]", "", a.manager.lower())
    report = {
        "repository": REPO,
        "manager": manager,
        "requested_userspace_version": a.version or "latest",
        "requested_kernel_susfs_version": a.kernel_version,
        "status": "not-packaged",
        "executed": False,
    }
    if manager not in SUPPORTED_MANAGERS:
        report["reason"] = (
            "The maintained sidex15 companion release is validated here only for "
            "KernelSU and KernelSU-Next. No companion was guessed for " + manager + "."
        )
        Path(a.report).parent.mkdir(parents=True, exist_ok=True)
        Path(a.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return

    try:
        raw, _ = request(API, 8 * 1024 * 1024)
        releases = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, TypeError) as exc:
        fail("The GitHub release list was not valid JSON: " + str(exc))
    if not isinstance(releases, list):
        fail("The upstream release endpoint did not return a release list.")

    requested = (a.version or "latest").strip()
    if requested.lower() in {"latest", "latest-compatible", "auto", "newest"}:
        candidates = [r for r in releases if not r.get("draft") and not r.get("prerelease")]
        candidates.sort(key=lambda r: str(r.get("published_at") or ""), reverse=True)
        selected = candidates[0] if candidates else None
        selection = "newest published stable release"
    else:
        selected = next((r for r in releases if requested in {
            str(r.get("tag_name") or ""), str(r.get("name") or "")
        }), None)
        selection = "exact requested release tag/name"
    if not selected:
        available = [str(r.get("tag_name") or "") for r in releases[:12]]
        fail("No matching SUSFS userspace release was found. Recent tags: " + ", ".join(available))

    assets = selected.get("assets") or []
    matches = [
        item for item in assets
        if str(item.get("name", "")).lower().endswith(".zip")
        and str(item.get("name", "")).lower().startswith("ksu_module_susfs")
        and item.get("browser_download_url")
    ]
    if not matches:
        fail("The selected upstream release has no ksu_module_susfs ZIP asset.")
    asset = matches[0]
    data, final_url = request(str(asset["browser_download_url"]))
    if not data.startswith(b"PK"):
        fail("The downloaded userspace asset is not a ZIP archive.")
    output = Path(a.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    report.update({
        "status": "packaged",
        "release_tag": str(selected.get("tag_name") or ""),
        "release_name": str(selected.get("name") or ""),
        "published_at": str(selected.get("published_at") or ""),
        "release_url": str(selected.get("html_url") or ""),
        "selection_method": selection,
        "asset": str(asset.get("name") or ""),
        "asset_size_bytes": len(data),
        "asset_sha256": sha,
        "download_final_host": urllib.parse.urlsplit(final_url).hostname,
        "output": output.name,
        "executed": False,
        "install_note": "Flash/install this ZIP from the matching root manager after the matching kernel is installed, then reboot. Jarvis does not install or flash it.",
    })
    with zipfile.ZipFile(output) as archive:
        names = set(archive.namelist())
        module_prop = next((n for n in names if n == "module.prop" or n.endswith("/module.prop")), "")
        if not module_prop:
            output.unlink(missing_ok=True)
            fail("The upstream ZIP did not contain a module.prop; it was not packaged.")
        info = archive.getinfo(module_prop)
        if info.file_size > 64 * 1024:
            output.unlink(missing_ok=True)
            fail("The module metadata exceeded the inspection limit.")
        report["module_prop_path"] = module_prop
        report["module_prop"] = archive.read(module_prop).decode("utf-8", "replace")[:4000]
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
