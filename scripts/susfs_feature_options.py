#!/usr/bin/env python3
"""Discover the SUSFS feature switches exposed by the selected manager Kconfig.

No symbols are invented: the live Kconfig is the source of truth. The default
'recommended' profile selects only known baseline hiding features that actually
exist in that tree. Experimental/diagnostic features remain opt-in.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

FEATURE_GUIDANCE = {
    "SUS_PATH": {
        "title": "Hide selected filesystem paths",
        "purpose": "Core hiding surface: controls whether configured paths are concealed from supported path checks.",
        "recommendation": "recommended",
        "tradeoff": "Incorrect path rules can hide legitimate files from apps or troubleshooting tools."
    },
    "SUS_MOUNT": {
        "title": "Hide selected mount information",
        "purpose": "Core hiding surface: reduces visibility of selected mount records and mount-related metadata.",
        "recommendation": "recommended",
        "tradeoff": "Mount filtering can affect apps that legitimately inspect storage or mount state."
    },
    "SUS_KSTAT": {
        "title": "Conceal selected file metadata",
        "purpose": "Core hiding surface: addresses stat-style metadata exposed for configured paths.",
        "recommendation": "recommended",
        "tradeoff": "Metadata changes can create inconsistencies for file managers, backup tools and diagnostics."
    },
    "SUS_MAP": {
        "title": "Conceal selected memory-map entries",
        "purpose": "Hiding surface for selected mapped paths where the kernel/manager implementation supports it.",
        "recommendation": "recommended",
        "tradeoff": "Mapping filters are kernel-version sensitive and can affect process inspection or debuggers."
    },
    "SUS_MEMFD": {
        "title": "Handle selected memfd visibility",
        "purpose": "Optional hiding surface for implementations that expose a SUSFS memfd control.",
        "recommendation": "optional",
        "tradeoff": "Keep disabled unless the selected implementation documents the use case and tests pass."
    },
    "SPOOF_UNAME": {
        "title": "Spoof uname information",
        "purpose": "Changes selected kernel identity strings exposed by uname-style queries.",
        "recommendation": "optional",
        "tradeoff": "Identity mismatches can confuse diagnostics, compatibility checks and apps that compare kernel versions."
    },
    "HIDE_KSU_SUSFS_SYMBOLS": {
        "title": "Hide manager/SUSFS symbols",
        "purpose": "Conceals selected kernel symbols associated with the root manager or SUSFS.",
        "recommendation": "optional",
        "tradeoff": "Can make crash diagnosis and compatibility troubleshooting harder; use only when needed."
    },
    "SPOOF_CMDLINE_OR_BOOTCONFIG": {
        "title": "Spoof command-line / bootconfig values",
        "purpose": "Changes selected boot identity values visible to userspace.",
        "recommendation": "optional",
        "tradeoff": "Incorrect values can break device/ROM diagnostics or software that relies on genuine boot properties."
    },
    "OPEN_REDIRECT": {
        "title": "Enable open-path redirection",
        "purpose": "Provides a redirection mechanism for selected open-path lookups where supported.",
        "recommendation": "advanced",
        "tradeoff": "High compatibility sensitivity. Incorrect rules can redirect legitimate file access."
    },
    "ENABLE_LOG": {
        "title": "Enable SUSFS diagnostic logging",
        "purpose": "Useful while validating integration and diagnosing a test build.",
        "recommendation": "diagnostic",
        "tradeoff": "May add log noise and expose implementation details. Disable for normal daily use unless needed."
    },
}

CORE_SUFFIXES = {"SUS_PATH", "SUS_MOUNT", "SUS_KSTAT", "SUS_MAP"}


def parse_kconfig_symbols(kconfig_text: str) -> list[dict]:
    symbols = []
    lines = kconfig_text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^\s*config\s+(KSU_SUSFS_[A-Z0-9_]+)\s*$", line)
        if not match:
            continue
        name = match.group(1)
        block = []
        for candidate in lines[index + 1:]:
            if re.match(r"^\s*(?:config|menuconfig)\s+", candidate):
                break
            block.append(candidate)
        prompt = ""
        default = ""
        depends = []
        for candidate in block:
            p = re.search(r'\b(?:bool|tristate)\s+"([^"]+)"', candidate)
            if p and not prompt:
                prompt = p.group(1).strip()
            d = re.match(r"\s*default\s+([^\s#]+)", candidate)
            if d and not default:
                default = d.group(1)
            dep = re.match(r"\s*depends on\s+(.+)", candidate)
            if dep:
                depends.append(dep.group(1).strip())
        suffix = name.removeprefix("KSU_SUSFS_")
        guidance = FEATURE_GUIDANCE.get(suffix, {})
        symbols.append({
            "symbol": name,
            "suffix": suffix,
            "prompt": prompt or suffix.replace("_", " ").title(),
            "default": default,
            "depends_on": depends,
            "title": guidance.get("title", suffix.replace("_", " ").title()),
            "purpose": guidance.get("purpose", "Manager-defined SUSFS option. Review its Kconfig help and maintainer documentation before enabling."),
            "recommendation": guidance.get("recommendation", "review"),
            "tradeoff": guidance.get("tradeoff", "Feature-specific compatibility and runtime effects are not established by the symbol name alone."),
        })
    return symbols


def resolve_feature_selection(kconfig_text: str, requested: str = "recommended") -> dict:
    available = parse_kconfig_symbols(kconfig_text)
    by_name = {item["symbol"]: item for item in available}
    by_suffix = {item["suffix"].lower(): item["symbol"] for item in available}
    spec = (requested or "recommended").strip()
    lowered = spec.lower()
    if lowered in {"", "auto", "recommended", "core"}:
        selected = [item["symbol"] for item in available if item["suffix"] in CORE_SUFFIXES]
        profile = "recommended"
    elif lowered in {"all", "*"}:
        selected = [item["symbol"] for item in available]
        profile = "all"
    elif lowered in {"none", "off"}:
        selected = []
        profile = "none"
    else:
        selected = []
        profile = "custom"
        for raw in re.split(r"[,;\s]+", spec):
            token = raw.strip()
            if not token:
                continue
            enable = not token.startswith("-")
            token = token.lstrip("+-")
            symbol = token.upper()
            if not symbol.startswith("KSU_SUSFS_"):
                symbol = by_suffix.get(symbol.lower(), "")
            if symbol not in by_name:
                raise ValueError("Requested SUSFS option is not present in this manager Kconfig: " + raw)
            if enable and symbol not in selected:
                selected.append(symbol)
            if not enable and symbol in selected:
                selected.remove(symbol)
    return {
        "profile": profile,
        "requested": spec,
        "available_symbols": [item["symbol"] for item in available],
        "selected_symbols": selected,
        "not_selected_symbols": [item["symbol"] for item in available if item["symbol"] not in selected],
        "options": available,
        "recommendation_note": (
            "Recommended selects only detected baseline hiding controls. Optional spoofing, redirection, "
            "symbol-hiding and diagnostic options remain opt-in; no option is enabled merely because it exists."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kconfig", required=True)
    parser.add_argument("--features", default="recommended")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    text = Path(args.kconfig).read_text(encoding="utf-8", errors="replace")
    result = resolve_feature_selection(text, args.features)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
