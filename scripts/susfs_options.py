#!/usr/bin/env python3
"""Discover and select SUSFS Kconfig features from the active provider manager.

The helper never guesses symbols from a fixed version list. It reads the exact
Kconfig in the supplied kernel tree, emits a reviewable feature report and a
config fragment, and fails closed when a requested option is absent or unsafe.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

SKIP_DIRS = {".git", ".repo", "out", "build", ".cache", ".gradle", "node_modules"}
FEATURE_PREFIX = "KSU_SUSFS_"
BASE_SYMBOLS = {"KSU", "KSU_SUSFS"}


def _read_text(path: Path, limit: int = 2_000_000) -> str:
    try:
        if not path.is_file() or path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def discover_kconfig(source: Path, preferred: str = "") -> Path:
    """Choose the active manager Kconfig, preferring the path recorded by adaptation."""
    root = source.resolve()
    candidates: list[Path] = []
    if preferred:
        candidate = Path(preferred)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            resolved = candidate.resolve()
            if root == resolved or root in resolved.parents:
                text = _read_text(resolved)
                if re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", text):
                    return resolved
        except OSError:
            pass

    seen: set[Path] = set()
    for base, dirs, files in os.walk(root):
        current = Path(base)
        depth = len(current.relative_to(root).parts)
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS and depth < 10]
        if "Kconfig" not in files:
            continue
        path = current / "Kconfig"
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        text = _read_text(resolved)
        if re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", text):
            candidates.append(resolved)

    if not candidates:
        raise RuntimeError("No active manager Kconfig declaring CONFIG_KSU_SUSFS was found in the supplied source.")
    if len(candidates) == 1:
        return candidates[0]

    def score(path: Path) -> tuple[int, int, str]:
        parts = [part.lower() for part in path.parts]
        value = 0
        if "drivers" in parts and "kernelsu" in parts:
            value += 100
        if any("kernelsu" in part or part in {"ksu", "root-manager"} for part in parts):
            value += 30
        if "kernel" in parts:
            value += 5
        return value, -len(parts), str(path)

    candidates.sort(key=score, reverse=True)
    best = score(candidates[0])[:2]
    tied = [path for path in candidates if score(path)[:2] == best]
    if len(tied) != 1:
        raise RuntimeError(
            "Multiple SUSFS-capable manager Kconfig files were found. "
            "The active manager path must be identified before feature selection: "
            + ", ".join(str(path.relative_to(root)) for path in tied[:8])
        )
    return candidates[0]


def parse_kconfig(text: str) -> list[dict[str, Any]]:
    """Parse the KSU_SUSFS menu and retain each option's actual upstream help."""
    lines = text.splitlines()
    blocks: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        match = re.match(r"^\s*config\s+(KSU_SUSFS_[A-Z0-9_]+)\s*$", lines[i])
        if not match:
            i += 1
            continue
        symbol = match.group(1)
        start = i + 1
        i += 1
        block: list[str] = []
        while i < len(lines) and not re.match(r"^\s*(?:config|menuconfig|menu|endmenu|choice|endchoice)\b", lines[i]):
            block.append(lines[i])
            i += 1

        prompt = ""
        option_type = ""
        default = ""
        depends: list[str] = []
        help_lines: list[str] = []
        in_help = False
        for line in block:
            stripped = line.strip()
            type_match = re.match(r'^(bool|tristate)\s+"([^"]*)"', stripped)
            if type_match:
                option_type, prompt = type_match.group(1), type_match.group(2)
                in_help = False
                continue
            default_match = re.match(r"^default\s+([ymn])\b", stripped)
            if default_match:
                default = default_match.group(1)
                in_help = False
                continue
            depends_match = re.match(r"^depends\s+on\s+(.+)$", stripped)
            if depends_match:
                depends.append(depends_match.group(1))
                in_help = False
                continue
            if stripped in {"help", "---help---"}:
                in_help = True
                continue
            if in_help:
                if stripped:
                    help_lines.append(stripped)
                elif help_lines:
                    help_lines.append(" ")

        help_text = " ".join(" ".join(help_lines).split())
        blocks.append({
            "symbol": symbol,
            "prompt": prompt or symbol.replace(FEATURE_PREFIX, "").replace("_", " ").title(),
            "type": option_type or "bool",
            "default": default or "unspecified",
            "depends_on": depends,
            "help": help_text,
            "kconfig_line": start,
        })
    return blocks


def classify_feature(option: dict[str, Any]) -> dict[str, Any]:
    symbol = option["symbol"]
    help_text = option.get("help", "")
    combined = (symbol + " " + option.get("prompt", "") + " " + help_text).lower()
    tags: list[str] = []
    if any(word in combined for word in ("experimental", "not recommended", "vulnerable", "side-channel")):
        tags.append("caution")
    if any(word in combined for word in ("performance loss", "performance overhead", "frequently modified")):
        tags.append("performance-impact")
    if "log" in symbol.lower() or "logging" in combined:
        tags.append("diagnostics")
    if "sus_path" in symbol.lower() or "hide suspicious path" in combined:
        tags.append("path-hiding")
    if "sus_mount" in symbol.lower() or "hide suspicious mounts" in combined:
        tags.append("mount-hiding")
    if "sus_kstat" in symbol.lower() or "spoof suspicious kstat" in combined:
        tags.append("metadata-hiding")
    if "sus_map" in symbol.lower() or "mmapped" in combined:
        tags.append("memory-map-hiding")
    if "spoof_uname" in symbol.lower() or "spoof uname" in combined:
        tags.append("system-identity")
    if "cmdline" in combined or "bootconfig" in combined:
        tags.append("boot-identity")
    if "hide" in symbol.lower() or "kallsyms" in combined or "symbol" in combined:
        tags.append("symbol-hiding")
    if "open_redirect" in symbol.lower() or "redirect" in combined:
        tags.append("path-redirection")
    if not tags:
        tags.append("other")
    caution = []
    if "caution" in tags:
        caution.append("Upstream Kconfig help contains a warning or experimental limitation.")
    if "performance-impact" in tags:
        caution.append("Upstream Kconfig help warns of possible performance impact.")
    if "diagnostics" in tags:
        caution.append("Diagnostic logging can expose feature activity in kernel logs; leave off for a minimal hiding profile.")
    return {
        "tags": tags,
        "risk_flags": caution,
        "hide_relevance": any(tag in tags for tag in (
            "path-hiding", "mount-hiding", "metadata-hiding", "memory-map-hiding",
            "system-identity", "boot-identity", "symbol-hiding"
        )),
    }


def recommend_profile(options: list[dict[str, Any]], profile: str, allow_experimental: bool) -> set[str]:
    available = {item["symbol"] for item in options}
    if profile in {"auto", "auto-hide", "hide-core"}:
        preferred = {
            "KSU_SUSFS_SUS_PATH",
            "KSU_SUSFS_SUS_MOUNT",
            "KSU_SUSFS_SUS_KSTAT",
            "KSU_SUSFS_SPOOF_UNAME",
            "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
            "KSU_SUSFS_SUS_MAP",
            "KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG",
        }
        return preferred & available
    if profile == "balanced":
        preferred = {
            "KSU_SUSFS_SUS_PATH",
            "KSU_SUSFS_SUS_MOUNT",
            "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
            "KSU_SUSFS_SUS_MAP",
        }
        return preferred & available
    if profile == "minimal":
        preferred = {"KSU_SUSFS_SUS_MOUNT", "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS"}
        return preferred & available
    if profile == "all-compatible":
        selected = set()
        for item in options:
            classification = classify_feature(item)
            if "diagnostics" in classification["tags"]:
                continue
            if "caution" in classification["tags"] and not allow_experimental:
                continue
            if item["symbol"] == "KSU_SUSFS_SUS_SU":
                continue
            selected.add(item["symbol"])
        return selected
    if profile == "custom":
        return set()
    raise ValueError("Unsupported SUSFS feature profile: " + profile)


def build_feature_plan(
    source: Path,
    preferred_kconfig: str = "",
    profile: str = "auto-hide",
    feature_overrides: dict[str, Any] | None = None,
    allow_experimental: bool = False,
) -> dict[str, Any]:
    if profile not in {"auto", "auto-hide", "hide-core", "balanced", "minimal", "all-compatible", "custom"}:
        raise ValueError("SUSFS profile must be auto-hide, hide-core, balanced, minimal, all-compatible or custom.")
    kconfig = discover_kconfig(source, preferred_kconfig)
    parsed = parse_kconfig(_read_text(kconfig))
    if not parsed:
        raise RuntimeError("The active SUSFS Kconfig declares the base feature but no selectable KSU_SUSFS_* options.")

    # KSU_SUSFS is mandatory for the feature family; individual feature options
    # are intentionally opt-in rather than inheriting every upstream default=y.
    selected = recommend_profile(parsed, profile, allow_experimental)
    overrides = feature_overrides or {}
    if not isinstance(overrides, dict):
        raise ValueError("SUSFS feature overrides must be a JSON object.")
    by_symbol = {item["symbol"]: item for item in parsed}
    normalized_overrides: dict[str, bool] = {}
    for raw_symbol, raw_value in overrides.items():
        symbol = str(raw_symbol).removeprefix("CONFIG_")
        if not re.fullmatch(r"KSU_SUSFS_[A-Z0-9_]{1,100}", symbol):
            raise ValueError("Invalid SUSFS feature symbol: " + str(raw_symbol))
        if symbol not in by_symbol:
            raise ValueError("Requested SUSFS feature " + symbol + " is not exposed by the active manager Kconfig.")
        if isinstance(raw_value, bool):
            enabled = raw_value
        elif str(raw_value).lower() in {"y", "yes", "true", "1"}:
            enabled = True
        elif str(raw_value).lower() in {"n", "no", "false", "0"}:
            enabled = False
        else:
            raise ValueError("SUSFS feature override for " + symbol + " must be boolean or y/n.")
        classification = classify_feature(by_symbol[symbol])
        if enabled and "caution" in classification["tags"] and not allow_experimental:
            raise ValueError(
                symbol + " is marked experimental or warned against in upstream Kconfig. "
                "Set susfs.allow_experimental=true to opt in explicitly."
            )
        if enabled:
            selected.add(symbol)
        else:
            selected.discard(symbol)
        normalized_overrides[symbol] = enabled

    config = {"KSU": "y", "KSU_SUSFS": "y"}
    for option in parsed:
        symbol = option["symbol"]
        config[symbol] = "y" if symbol in selected else "n"

    enriched = []
    for option in parsed:
        details = classify_feature(option)
        enriched.append({
            **option,
            **details,
            "recommended": option["symbol"] in recommend_profile(parsed, "hide-core", allow_experimental),
            "selected": option["symbol"] in selected,
            "selection_source": (
                "user-override" if option["symbol"] in normalized_overrides else
                "profile-recommendation" if option["symbol"] in recommend_profile(parsed, profile, allow_experimental) else
                "not-selected-by-profile"
            ),
        })
    return {
        "tool": "Jarvis SUSFS Feature Selector",
        "schema_version": 1,
        "status": "planned",
        "source_kconfig": str(kconfig),
        "profile": "hide-core" if profile in {"auto", "auto-hide"} else profile,
        "profile_description": {
            "hide-core": "Recommended hiding-focused baseline: path/mount concealment and selected identity/symbol/map features that exist in this kernel.",
            "balanced": "Hiding-focused, but more conservative about optional spoofing behaviours.",
            "minimal": "Small compatibility-focused hiding baseline.",
            "all-compatible": "All available non-diagnostic options without upstream caution flags; experimental choices need explicit opt-in.",
            "custom": "Only the explicit feature overrides are enabled.",
        }.get("hide-core" if profile in {"auto", "auto-hide"} else profile, ""),
        "manager_kconfig_feature_count": len(parsed),
        "feature_options": enriched,
        "selected_features": sorted(selected),
        "disabled_features": sorted(set(by_symbol) - selected),
        "config": config,
        "warnings": [
            "SUSFS feature availability is defined by the active manager Kconfig, not by a universal fixed list.",
            "The selected profile is a recommendation; the final .config is authoritative after olddefconfig.",
            "Some features can be limited by kernel version, hook mode, manager integration or their own Kconfig dependencies.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a SUSFS feature selection from the live manager Kconfig.")
    parser.add_argument("--source", required=True)
    parser.add_argument("--kconfig", default="")
    parser.add_argument("--profile", default="auto-hide")
    parser.add_argument("--features-json", default="{}")
    parser.add_argument("--allow-experimental", action="store_true")
    parser.add_argument("--output", required=True)
    parser.add_argument("--config-fragment", default="")
    args = parser.parse_args()
    try:
        overrides = json.loads(args.features_json or "{}")
    except json.JSONDecodeError as exc:
        raise SystemExit("SUSFS feature JSON is invalid: " + str(exc))
    result = build_feature_plan(Path(args.source), args.kconfig, args.profile, overrides, args.allow_experimental)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if args.config_fragment:
        fragment = Path(args.config_fragment)
        fragment.parent.mkdir(parents=True, exist_ok=True)
        fragment.write_text(
            "".join("CONFIG_" + symbol + "=" + value + "\n" for symbol, value in result["config"].items()),
            encoding="utf-8",
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
