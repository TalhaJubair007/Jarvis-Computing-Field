#!/usr/bin/env python3
"""Resolve a device kernel source from hardware identity and live ROM fingerprints.

Kernel/ROM release numbers are evidence, never static profile keys. If a ROM
fingerprint cannot be resolved in the upstream history, the current provider
default branch remains a valid device-source fallback.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

API_ROOT = "https://api.github.com"
USER_AGENT = "Jarvis-Kernel-Source-Resolver/1.0"


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def github_json(url: str, token: str = "") -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode("utf-8"))


def find_device(profiles: dict, requested: str) -> tuple[str, dict] | tuple[None, None]:
    wanted = normalize(requested)
    devices = profiles.get("devices", {})
    for codename, profile in devices.items():
        names = [codename, profile.get("codename", "")]
        names.extend(profile.get("aliases", []))
        if wanted and wanted in {normalize(item) for item in names}:
            return codename, profile
    return None, None


def rom_fingerprint(report: dict) -> dict:
    releases = [str(item) for item in report.get("kernel_release_candidates", []) if item]
    localversions = []
    for candidate in report.get("kernel_candidates", []):
        if not isinstance(candidate, dict):
            continue
        localversion = candidate.get("localversion")
        if localversion:
            localversions.append(str(localversion))
        for key in ("kernel_release_candidates", "release_candidates", "version_string"):
            value = candidate.get(key)
            if isinstance(value, (list, tuple)):
                releases.extend(str(item) for item in value if item)
            elif value:
                releases.append(str(value))

    # Some reports only contain the string inside the candidate's evidence.
    search_text = " ".join(releases + localversions)
    matches = re.findall(r"(?:^|[-_])g([0-9a-f]{7,40})(?=$|[-_])", search_text, flags=re.I)
    prefix = matches[0].lower() if matches else ""
    return {
        "kernel_releases": sorted(set(releases)),
        "localversions": sorted(set(localversions)),
        "commit_prefix": prefix,
        "fingerprint_present": bool(prefix),
    }


def repository_parts(value: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(value if "://" in value else "https://github.com/" + value)
    path = parsed.path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    parts = [part for part in path.split("/") if part]
    if parsed.hostname not in {"github.com", "www.github.com"} or len(parts) != 2:
        raise ValueError("A source provider must be a public GitHub owner/repository.")
    return parts[0], parts[1]


def resolve_provider(
    provider: dict,
    profile_id: str,
    profile: dict,
    fingerprint: dict,
    token: str = "",
    fetch: Callable[[str, str], dict] = github_json,
) -> dict:
    owner, name = repository_parts(str(provider.get("repository", "")))
    repository = owner + "/" + name
    api_repo = API_ROOT + "/repos/" + repository
    fallback_reason = ""
    try:
        repo_info = fetch(api_repo, token)
    except Exception as exc:
        # Git itself can still discover the provider's default branch. A blank
        # ref intentionally means "clone the current default branch" downstream.
        return {
            "status": "resolved",
            "profile_id": profile_id,
            "device_codename": profile.get("codename", profile_id),
            "provider_id": provider.get("id", repository),
            "repository": repository,
            "source_url": "https://github.com/" + repository + ".git",
            "branch": "remote-default",
            "ref": "",
            "commit": "",
            "match_method": "git-default-branch-fallback",
            "confidence": "hardware-provider",
            "used_fallback": True,
            "fallback_reason": "GitHub API metadata was unavailable; Git will resolve the repository default branch at checkout: " + str(exc)[:240],
            "rom_fingerprint": fingerprint,
            "device_build_profile": profile.get("build", {}),
        }

    if repo_info.get("archived"):
        return {
            "status": "unresolved",
            "profile_id": profile_id,
            "repository": repository,
            "reason": "The configured device source repository is archived.",
            "rom_fingerprint": fingerprint,
        }

    description = str(repo_info.get("description") or "")
    markers = [str(item).lower() for item in provider.get("identity_markers", []) if item]
    description_lower = description.lower()
    identity_confirmed = not markers or all(marker in description_lower for marker in markers)
    # The repository is explicitly configured in a device profile. A description
    # change is recorded, but does not disable a trusted source provider.
    if not identity_confirmed:
        fallback_reason = "The repository description no longer contains every configured identity marker; the explicit profile mapping was retained."

    default_branch = str(repo_info.get("default_branch") or "")
    if not default_branch:
        return {
            "status": "resolved",
            "profile_id": profile_id,
            "device_codename": profile.get("codename", profile_id),
            "provider_id": provider.get("id", repository),
            "repository": repository,
            "source_url": "https://github.com/" + repository + ".git",
            "branch": "remote-default",
            "ref": "",
            "commit": "",
            "match_method": "git-default-branch-fallback",
            "confidence": "hardware-provider",
            "used_fallback": True,
            "fallback_reason": "GitHub did not return a default branch; Git will select the provider's current HEAD.",
            "rom_fingerprint": fingerprint,
            "device_build_profile": profile.get("build", {}),
        }

    if fingerprint.get("commit_prefix"):
        prefix = str(fingerprint["commit_prefix"])
        try:
            commit_info = fetch(api_repo + "/commits/" + urllib.parse.quote(prefix, safe=""), token)
            sha = str((commit_info.get("sha") or "")).lower()
            if sha.startswith(prefix) and len(sha) == 40:
                return {
                    "status": "resolved",
                    "profile_id": profile_id,
                    "device_codename": profile.get("codename", profile_id),
                    "provider_id": provider.get("id", repository),
                    "repository": repository,
                    "source_url": "https://github.com/" + repository + ".git",
                    "branch": default_branch,
                    "ref": sha,
                    "commit": sha,
                    "match_method": "rom-localversion-commit-prefix",
                    "confidence": "exact",
                    "used_fallback": False,
                    "fallback_reason": "",
                    "repository_description": description,
                    "repository_identity_confirmed": identity_confirmed,
                    "rom_fingerprint": fingerprint,
                    "device_build_profile": profile.get("build", {}),
                }
        except Exception as exc:
            fallback_reason = "The ROM's embedded source commit was not resolvable in the current provider history: " + str(exc)[:240]

    # Do not compare or gate on VERSION.PATCHLEVEL. Those values change as the
    # OEM/provider rebases. The currently maintained device branch is the
    # explicit fallback whenever the ROM fingerprint is absent or unavailable.
    try:
        branch_info = fetch(api_repo + "/commits/" + urllib.parse.quote(default_branch, safe=""), token)
        head_sha = str(branch_info.get("sha") or "")
    except Exception as exc:
        head_sha = ""
        fallback_reason = (fallback_reason + " " if fallback_reason else "") + (
            "The branch head could not be queried; Git will clone the current default branch directly: " + str(exc)[:240]
        )

    return {
        "status": "resolved",
        "profile_id": profile_id,
        "device_codename": profile.get("codename", profile_id),
        "provider_id": provider.get("id", repository),
        "repository": repository,
        "source_url": "https://github.com/" + repository + ".git",
        "branch": default_branch,
        "ref": head_sha,
        "commit": head_sha,
        "match_method": "current-provider-default-branch",
        "confidence": "device-provider-fallback",
        "used_fallback": True,
        "fallback_reason": fallback_reason or (
            "The ROM does not expose a resolvable source commit. Using the currently maintained device-source branch."
        ),
        "repository_description": description,
        "repository_identity_confirmed": identity_confirmed,
        "rom_fingerprint": fingerprint,
        "device_build_profile": profile.get("build", {}),
    }


def resolve(
    profiles: dict,
    device: str,
    report: dict,
    token: str = "",
    source_url_override: str = "",
    source_ref_override: str = "",
    fetch: Callable[[str, str], dict] = github_json,
) -> dict:
    fingerprint = rom_fingerprint(report)
    profile_id, profile = find_device(profiles, device)
    if profile is None:
        return {
            "status": "unresolved",
            "requested_device": device,
            "reason": "No hardware profile matches this device. Inspection is retained; no unrelated kernel source will be selected.",
            "rom_fingerprint": fingerprint,
        }

    providers = sorted(
        profile.get("source_providers", []),
        key=lambda item: int(item.get("priority", 0)),
        reverse=True,
    )
    if source_url_override:
        try:
            owner, name = repository_parts(source_url_override)
            override_provider = {
                "id": "user-override",
                "repository": owner + "/" + name,
                "priority": 100000,
                "identity_markers": [],
            }
            result = resolve_provider(override_provider, profile_id, profile, fingerprint, token, fetch)
            result["match_method"] = "user-source-override"
            result["confidence"] = "user-selected"
            result["used_fallback"] = not bool(source_ref_override)
            if source_ref_override:
                result["ref"] = source_ref_override
                result["commit"] = source_ref_override if re.fullmatch(r"[0-9a-fA-F]{40}", source_ref_override) else ""
                result["branch"] = source_ref_override
            return result
        except Exception as exc:
            return {
                "status": "unresolved",
                "profile_id": profile_id,
                "reason": "The supplied source override could not be resolved: " + str(exc),
                "rom_fingerprint": fingerprint,
            }

    failures = []
    for provider in providers:
        try:
            result = resolve_provider(provider, profile_id, profile, fingerprint, token, fetch)
            if result.get("status") == "resolved":
                return result
            failures.append(str(result.get("reason", "provider unresolved")))
        except Exception as exc:
            failures.append(str(exc))
    return {
        "status": "unresolved",
        "profile_id": profile_id,
        "reason": "No configured source provider could be resolved: " + "; ".join(failures),
        "rom_fingerprint": fingerprint,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile-file", default="config/device-profiles.json")
    parser.add_argument("--device", required=True)
    parser.add_argument("--rom-report", default="")
    parser.add_argument("--source-url", default="")
    parser.add_argument("--source-ref", default="")
    parser.add_argument("--metadata", default="")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    profile_path = Path(args.profile_file)
    if not profile_path.is_file():
        result = {"status": "unresolved", "reason": "Device profile file is missing: " + str(profile_path)}
        report = {}
        profiles = {}
    else:
        profiles = json.loads(profile_path.read_text(encoding="utf-8"))
        report_path = Path(args.rom_report) if args.rom_report else None
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path and report_path.is_file() else {}
        token = os.environ.get("GITHUB_TOKEN", "").strip() or os.environ.get("SOURCE_ACCESS_TOKEN", "").strip()
        result = resolve(
            profiles,
            args.device,
            report,
            token,
            args.source_url.strip(),
            args.source_ref.strip(),
        )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    if args.metadata:
        metadata_path = Path(args.metadata)
        metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
        metadata["source_resolution"] = result
        if result.get("status") == "resolved":
            metadata["device_build_profile"] = result.get("device_build_profile", {})
        metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    print(json.dumps(result, indent=2))
    # A resolution miss is a recorded condition, not a preparation-stage crash.
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print("SOURCE RESOLUTION WARNING: " + str(exc), file=sys.stderr)
        raise SystemExit(0)
