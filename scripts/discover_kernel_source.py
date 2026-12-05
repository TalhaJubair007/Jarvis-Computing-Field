#!/usr/bin/env python3
"""Resolve a device kernel source from live source-org repositories and ROM build fingerprints.

No kernel-version table or fixed commit list is maintained here. A release's embedded
Git hash is checked against current repositories in the configured source organization.
If no hash is present/matchable, a sole kernel repository may be used at its current
default branch with an explicit compatibility warning.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.github.com"
REPO_PREFIX = "android_kernel_"
EXCLUDED_SUFFIXES = ("-modules", "-devicetrees", "-dt", "-device-trees")


def api_json(url: str, token: str = "") -> dict | list:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Jarvis-Kernel-Source-Resolver",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode("utf-8"))


def list_kernel_repositories(org: str, token: str = "") -> list[dict]:
    results: list[dict] = []
    page = 1
    while page <= 10:
        url = f"{API}/orgs/{urllib.parse.quote(org, safe='')}/repos?type=public&per_page=100&page={page}&sort=updated"
        batch = api_json(url, token)
        if not isinstance(batch, list) or not batch:
            break
        for repo in batch:
            name = str(repo.get("name", ""))
            lowered = name.lower()
            if lowered.startswith(REPO_PREFIX) and not lowered.endswith(EXCLUDED_SUFFIXES):
                results.append(repo)
        if len(batch) < 100:
            break
        page += 1
    return results


def extract_revision_hints(releases: list[str]) -> list[str]:
    hints: list[str] = []
    seen: set[str] = set()
    for release in releases:
        for match in re.finditer(r"(?:^|[-])g([0-9a-f]{7,40})(?=$|[-+])", str(release), re.I):
            value = match.group(1).lower()
            if value not in seen:
                seen.add(value)
                hints.append(value)
    return hints


def parse_kernel_version(value: str) -> tuple[int, int, int] | None:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", value or "")
    return tuple(map(int, match.groups())) if match else None


def makefile_version(encoded_content: str) -> tuple[int, int, int] | None:
    try:
        source = base64.b64decode(encoded_content).decode("utf-8", "replace")
    except Exception:
        return None
    values = {}
    for key in ("VERSION", "PATCHLEVEL", "SUBLEVEL"):
        match = re.search(rf"(?m)^\s*{key}\s*=\s*(\d+)", source)
        if not match:
            return None
        values[key] = int(match.group(1))
    return values["VERSION"], values["PATCHLEVEL"], values["SUBLEVEL"]


def resolve_source(org: str, releases: list[str], device: str = "", token: str = "") -> dict:
    hints = extract_revision_hints(releases)
    repositories = list_kernel_repositories(org, token)
    checked: list[dict] = []
    exact: list[dict] = []

    for repository in repositories:
        full_name = repository.get("full_name") or f"{org}/{repository.get('name','')}"
        base = f"{API}/repos/{full_name}"
        for hint in hints:
            try:
                commit = api_json(base + "/commits/" + urllib.parse.quote(hint, safe=""), token)
                sha = str(commit.get("sha", "")).lower()
                if sha.startswith(hint):
                    exact.append({
                        "repository": f"https://github.com/{full_name}.git",
                        "repository_name": full_name,
                        "ref": sha,
                        "commit": sha,
                        "profile": "dynamic-source-org",
                        "match": "embedded-git-revision",
                        "confidence": "high",
                        "resolution": "exact-commit",
                        "auto_build_allowed": True,
                        "reason": f"ROM kernel release embeds Git revision {hint}; GitHub resolved it to this exact commit.",
                        "default_branch": repository.get("default_branch", ""),
                    })
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
                continue

    if len(exact) == 1:
        selected = exact[0]
        selected["source_org"] = org
        return {
            "status": "exact-match",
            "source_revision_hints": hints,
            "kernel_repositories_checked": [r.get("full_name") for r in repositories],
            "recommended_source": selected,
            "warnings": [],
        }
    if len(exact) > 1:
        unique = {(item["repository_name"], item["commit"]): item for item in exact}
        if len(unique) == 1:
            selected = next(iter(unique.values()))
            selected["source_org"] = org
            return {
                "status": "exact-match",
                "source_revision_hints": hints,
                "kernel_repositories_checked": [r.get("full_name") for r in repositories],
                "recommended_source": selected,
                "warnings": [],
            }
        return {
            "status": "ambiguous-exact-match",
            "source_revision_hints": hints,
            "kernel_repositories_checked": [r.get("full_name") for r in repositories],
            "recommended_source": None,
            "warnings": ["The embedded revision resolves in multiple kernel repositories; Jarvis will not guess."],
        }

    if len(repositories) == 1:
        repository = repositories[0]
        full_name = repository.get("full_name") or f"{org}/{repository.get('name','')}"
        branch = str(repository.get("default_branch") or "")
        if branch:
            version = None
            try:
                contents = api_json(
                    f"{API}/repos/{full_name}/contents/Makefile?ref={urllib.parse.quote(branch, safe='')}",
                    token,
                )
                version = makefile_version(str(contents.get("content", "")))
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
                pass
            rom_versions = [parse_kernel_version(release) for release in releases]
            rom_versions = [value for value in rom_versions if value]
            mismatch = bool(version and rom_versions and version not in rom_versions)
            warning = (
                f"ROM kernel version(s) {rom_versions} differ from the current provider branch Makefile {version}. "
                "Compilation is allowed, but boot/module compatibility must be reviewed."
                if mismatch else
                "No exact embedded Git revision was resolved. Using the only kernel repository in the configured source organization at its current default branch."
            )
            selected = {
                "repository": f"https://github.com/{full_name}.git",
                "repository_name": full_name,
                "ref": branch,
                "commit": "",
                "profile": "dynamic-source-org",
                "match": "single-repository-default-branch",
                "confidence": "medium",
                "resolution": "latest-branch-fallback",
                "auto_build_allowed": True,
                "provider_kernel_version": ".".join(map(str, version)) if version else None,
                "rom_kernel_versions": [".".join(map(str, value)) for value in rom_versions],
                "version_mismatch": mismatch,
                "source_org": org,
                "reason": warning,
            }
            return {
                "status": "latest-branch-fallback",
                "source_revision_hints": hints,
                "kernel_repositories_checked": [full_name],
                "recommended_source": selected,
                "warnings": [warning],
            }

    if not repositories:
        warning = f"No public {REPO_PREFIX}* repository was found in {org}."
    else:
        warning = (
            f"No exact revision match was found and {len(repositories)} kernel repositories are available in {org}. "
            "An explicit source URL or narrower source organization is needed to avoid selecting the wrong device tree."
        )
    return {
        "status": "source-not-resolved",
        "source_revision_hints": hints,
        "kernel_repositories_checked": [r.get("full_name") for r in repositories],
        "recommended_source": None,
        "warnings": [warning],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, help="rom-dissection-report.json")
    parser.add_argument("--org", default=os.environ.get("JARVIS_SOURCE_ORG", "ZeroOne-OS"))
    parser.add_argument("--device", default="")
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    releases = report.get("kernel_release_candidates", [])
    token = os.environ.get("GITHUB_TOKEN", "")
    try:
        result = resolve_source(args.org, releases, args.device, token)
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        result = {
            "status": "source-discovery-unavailable",
            "source_revision_hints": extract_revision_hints(releases),
            "kernel_repositories_checked": [],
            "recommended_source": None,
            "warnings": [f"Live source discovery could not complete: {str(exc)[:500]}"],
        }
    report["source_revision_hints"] = result.get("source_revision_hints", [])
    report["source_discovery"] = {
        "source_org": args.org,
        "device_hint": args.device,
        "status": result["status"],
        "kernel_repositories_checked": result.get("kernel_repositories_checked", []),
        "warnings": result.get("warnings", []),
    }
    report["source_candidates"] = [result["recommended_source"]] if result.get("recommended_source") else []
    report["recommended_source"] = result.get("recommended_source")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, json.JSONDecodeError) as exc:
        print("SOURCE DISCOVERY WARNING:", str(exc), file=sys.stderr)
        raise SystemExit(0)
