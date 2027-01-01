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


def branch_version(full_name: str, branch: str, token: str = "") -> tuple[int, int, int] | None:
    try:
        contents = api_json(
            f"{API}/repos/{full_name}/contents/Makefile?ref={urllib.parse.quote(branch, safe='')}", token)
        return makefile_version(str(contents.get("content", "")))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, AttributeError):
        return None


def branch_head(full_name: str, branch: str, token: str = "") -> str:
    # A branch name is still a valid clone ref when branch metadata is unavailable.
    try:
        info = api_json(f"{API}/repos/{full_name}/branches/{urllib.parse.quote(branch, safe='')}", token)
        return str((info.get("commit") or {}).get("sha") or "")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, AttributeError):
        return ""


def rom_series_branch(full_name: str, default_branch: str, rom_versions: list[tuple[int, int, int]],
                      token: str = "") -> tuple[str, tuple[int, int, int] | None]:
    """Pick the branch carrying the kernel series the ROM runs: the default one when it fits."""
    version = branch_version(full_name, default_branch, token)
    wanted = {value[:2] for value in rom_versions}
    if not wanted or (version and version[:2] in wanted):
        return default_branch, version
    try:
        listed = api_json(f"{API}/repos/{full_name}/branches?per_page=100", token)
        names = [str(item.get("name") or "") for item in listed]
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, AttributeError, TypeError):
        return default_branch, version
    series = {f"{major}.{minor}" for major, minor in wanted}
    names.sort(key=lambda name: not any(item in name for item in series))
    matches = []
    for name in [item for item in names if item and item != default_branch][:30]:
        candidate = branch_version(full_name, name, token)
        if candidate and candidate[:2] in wanted:
            matches.append((candidate in rom_versions, candidate, name))
    if not matches:
        return default_branch, version
    _, version, branch = max(matches)
    return branch, version


def resolve_source(org: str, releases: list[str], device: str = "", token: str = "",
                   preferred_repository: str = "") -> dict:
    """Resolve an exact ROM Git suffix; otherwise use the live device-repo head."""
    hints = extract_revision_hints(releases)
    if preferred_repository:
        try:
            repository = api_json(f"{API}/repos/{preferred_repository}", token)
            repositories = [repository] if isinstance(repository, dict) else []
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            return {
                "status": "profile-default-branch-fallback",
                "source_revision_hints": hints,
                "kernel_repositories_checked": [preferred_repository],
                "recommended_source": {
                    "repository": f"https://github.com/{preferred_repository}.git",
                    "repository_name": preferred_repository,
                    "ref": "",
                    "commit": "",
                    "profile": "device-profile",
                    "match": "profile-repository-default-branch",
                    "confidence": "low",
                    "resolution": "default-branch-api-unavailable",
                    "auto_build_allowed": True,
                    "source_org": org,
                    "rom_kernel_versions": [".".join(map(str, value)) for value in
                                            filter(None, map(parse_kernel_version, releases))],
                    "reason": "GitHub metadata lookup was unavailable. Jarvis will clone the configured device repository's live default branch instead of blocking on missing ROM kernel data.",
                },
                "warnings": [f"Live repository metadata lookup failed: {str(exc)[:400]}. Git clone will resolve the default branch."],
            }
    else:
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

    # A hardware profile deliberately prefers the provider's live default
    # branch on every run. The ROM Git suffix is retained as provenance, but
    # does not freeze upgrades at the ROM's historical kernel commit.
    if preferred_repository and len(repositories) == 1:
        repository = repositories[0]
        full_name = repository.get("full_name") or preferred_repository
        default_branch = str(repository.get("default_branch") or "")
        if default_branch:
            rom_versions = [parse_kernel_version(release) for release in releases]
            rom_versions = [value for value in rom_versions if value]
            branch, version = rom_series_branch(full_name, default_branch, rom_versions, token)
            head_sha = branch_head(full_name, branch, token)
            mismatch = bool(version and rom_versions and version not in rom_versions)
            exact_matches = sorted({item["commit"] for item in exact})
            switched = branch != default_branch
            if switched:
                warning = (
                    f"ROM kernel version(s) {rom_versions} are not the series on the default branch {default_branch}. "
                    f"Branch {branch} (Makefile {version}) is selected to match the ROM."
                )
            elif mismatch:
                warning = (
                    f"ROM kernel version(s) {rom_versions} differ from the live ZeroOne-OS branch Makefile {version}. "
                    "The current provider branch is selected anyway; boot/module compatibility is reported for review."
                )
            elif not rom_versions:
                warning = "No usable ROM kernel version was extracted. The current device-provider default branch is selected."
            else:
                warning = "The current device-provider default branch is selected so routine source upgrades are not pinned to the ROM's build commit."
            selected = {
                "repository": f"https://github.com/{full_name}.git",
                "repository_name": full_name,
                "ref": head_sha or branch,
                "commit": head_sha,
                "branch": branch,
                "profile": "device-profile",
                "match": "device-profile-rom-series-branch" if switched else "device-profile-current-default-branch",
                "confidence": "high",
                "resolution": "live-rom-series-branch" if switched else "live-default-branch-preferred",
                "auto_build_allowed": True,
                "provider_kernel_version": ".".join(map(str, version)) if version else None,
                "rom_kernel_versions": [".".join(map(str, value)) for value in rom_versions],
                "version_mismatch": mismatch,
                "rom_fingerprint_matches": exact_matches,
                "source_org": org,
                "default_branch": default_branch,
                "default_branch_head": head_sha if head_sha and not switched else None,
                "reason": warning,
            }
            return {
                "status": "live-branch-selected",
                "source_revision_hints": hints,
                "kernel_repositories_checked": [full_name],
                "recommended_source": selected,
                "warnings": [warning],
            }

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
        default_branch = str(repository.get("default_branch") or "")
        if default_branch:
            rom_versions = [parse_kernel_version(release) for release in releases]
            rom_versions = [value for value in rom_versions if value]
            branch, version = rom_series_branch(full_name, default_branch, rom_versions, token)
            head_sha = branch_head(full_name, branch, token)
            mismatch = bool(version and rom_versions and version not in rom_versions)
            switched = branch != default_branch
            warning = (
                f"ROM kernel version(s) {rom_versions} are not the series on the default branch {default_branch}. "
                f"Branch {branch} (Makefile {version}) is selected to match the ROM."
                if switched else
                f"ROM kernel version(s) {rom_versions} differ from the current provider branch Makefile {version}. "
                "Compilation is allowed, but boot/module compatibility must be reviewed."
                if mismatch else
                "No exact embedded Git revision was resolved. Using the only kernel repository in the configured source organization at its current default branch."
            )
            selected = {
                "repository": f"https://github.com/{full_name}.git",
                "repository_name": full_name,
                "ref": head_sha or branch,
                "commit": head_sha,
                "branch": branch,
                "profile": "device-profile" if preferred_repository else "dynamic-source-org",
                "match": "single-repository-rom-series-branch" if switched else "single-repository-default-branch",
                "confidence": "medium",
                "resolution": "latest-branch-fallback",
                "auto_build_allowed": True,
                "provider_kernel_version": ".".join(map(str, version)) if version else None,
                "rom_kernel_versions": [".".join(map(str, value)) for value in rom_versions],
                "version_mismatch": mismatch,
                "source_org": org,
                "default_branch_head": head_sha if head_sha and not switched else None,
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
    parser.add_argument("--org", default="")
    parser.add_argument("--device", default="")
    parser.add_argument("--profile", default="", help="Version-agnostic hardware profile JSON.")
    parser.add_argument("--repository", default="", help="Optional owner/repository override.")
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    releases = report.get("kernel_release_candidates", [])
    token = os.environ.get("GITHUB_TOKEN", "")
    preferred_repository = args.repository.strip()
    if args.profile:
        profile_data = json.loads(Path(args.profile).read_text(encoding="utf-8"))
        devices = profile_data.get("devices", {})
        wanted = re.sub(r"[^a-z0-9]+", "", args.device.lower())
        for key, device_profile in devices.items():
            names = [key, device_profile.get("codename", "")]
            names.extend(device_profile.get("aliases", []))
            if any(re.sub(r"[^a-z0-9]+", "", str(name).lower()) == wanted for name in names):
                providers = sorted(device_profile.get("source_providers", []),
                                   key=lambda item: int(item.get("priority", 0)), reverse=True)
                if providers and not preferred_repository:
                    preferred_repository = str(providers[0].get("repository", "")).strip()
                break
    profile_org = preferred_repository.split("/", 1)[0] if "/" in preferred_repository else ""
    org = (args.org or os.environ.get("JARVIS_SOURCE_ORG", "") or profile_org or "ZeroOne-OS").strip()
    try:
        result = resolve_source(org, releases, args.device, token, preferred_repository)
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        fallback = None
        if preferred_repository:
            fallback = {
                "repository": f"https://github.com/{preferred_repository}.git",
                "repository_name": preferred_repository,
                "ref": "",
                "commit": "",
                "profile": "device-profile",
                "match": "profile-repository-default-branch",
                "confidence": "low",
                "resolution": "default-branch-api-unavailable",
                "auto_build_allowed": True,
                "source_org": org,
                "rom_kernel_versions": [".".join(map(str, value)) for value in
                                        filter(None, map(parse_kernel_version, releases))],
                "reason": "Live source discovery failed; attempt the configured device repository's current default branch. ROM kernel version or fingerprint mismatch is not a compile blocker.",
            }
        result = {
            "status": "profile-default-branch-fallback" if fallback else "source-discovery-unavailable",
            "source_revision_hints": extract_revision_hints(releases),
            "kernel_repositories_checked": [preferred_repository] if preferred_repository else [],
            "recommended_source": fallback,
            "warnings": [f"Live source discovery could not complete: {str(exc)[:500]}"],
        }
    report["source_revision_hints"] = result.get("source_revision_hints", [])
    report["source_discovery"] = {
        "source_org": org,
        "device_hint": args.device,
        "preferred_repository": preferred_repository or None,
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
