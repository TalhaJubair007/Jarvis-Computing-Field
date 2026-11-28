#!/usr/bin/env python3
"""Version-agnostic SUSFS feature profiles based only on symbols in the selected manager Kconfig."""
from __future__ import annotations
import json, re
from pathlib import Path

CORE = {
    "SUS_PATH", "SUS_MOUNT", "SUS_KSTAT", "SPOOF_UNAME", "HIDE_KSU_SUSFS_SYMBOLS"
}
RECOMMENDED = CORE | {
    "SUS_OVERLAYFS", "SPOOF_BOOTCONFIG", "AUTO_ADD_SUS_KSU_DEFAULT_MOUNT",
    "AUTO_ADD_SUS_BIND_MOUNT", "AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT"
}
INFO = {
    "SUS_PATH": ("Hide selected paths from relevant filesystem views", "Core hiding surface. Incorrect paths or policy can hide legitimate files from diagnostics."),
    "SUS_MOUNT": ("Hide or normalize selected mount information", "Core hiding surface. Mount handling is kernel-layout-sensitive and must be tested against the active mount namespace."),
    "SUS_KSTAT": ("Spoof selected file metadata/stat results", "Core hiding surface. Incorrect inode/device metadata can confuse applications or filesystem checks."),
    "SPOOF_UNAME": ("Spoof kernel identity strings", "Useful against version/build fingerprint checks; it does not change the actual running kernel."),
    "HIDE_KSU_SUSFS_SYMBOLS": ("Reduce exposure of KernelSU/SUSFS symbol names", "Useful for hiding-oriented setups, but makes debugging and symbol-based observability harder."),
    "SUS_OVERLAYFS": ("Normalize metadata for overlay-backed files", "Recommended when systemless overlays are used; may add filesystem-path complexity."),
    "SPOOF_BOOTCONFIG": ("Spoof selected bootconfig values", "Useful for boot identity checks; wrong values can break device-specific detection."),
    "AUTO_ADD_SUS_KSU_DEFAULT_MOUNT": ("Automatically register the manager's default mount points", "Convenience feature; review manager changes because mount layouts can change between releases."),
    "AUTO_ADD_SUS_BIND_MOUNT": ("Automatically register relevant bind mounts", "Can improve consistency but broad automatic registration can hide mounts needed for diagnosis."),
    "AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT": ("Automatically attempt configured unmount handling for bind mounts", "More invasive mount behavior; test modules and namespace behavior before relying on it."),
    "SUS_SU": ("Use the SUSFS alternative su path where supported", "Advanced behavior with manager/userspace dependencies; leave off unless the selected manager explicitly documents it."),
    "OPEN_REDIRECT": ("Redirect selected open-path lookups", "Advanced compatibility-sensitive behavior; enable only for a demonstrated app/path requirement."),
    "ENABLE_LOG": ("Enable SUSFS diagnostic logging", "Useful during bring-up; may expose operational details and add log noise. Prefer during testing, then review."),
}

def _feature_key(symbol: str) -> str:
    return re.sub(r"^CONFIG_", "", symbol).removeprefix("KSU_SUSFS_")

def build_feature_plan(symbols: list[str], profile: str = "recommended", custom: str = "") -> dict:
    available = sorted({str(s).removeprefix("CONFIG_") for s in symbols
                        if str(s).removeprefix("CONFIG_").startswith("KSU_SUSFS_")
                        and str(s).removeprefix("CONFIG_") != "KSU_SUSFS"})
    available_set = set(available)
    profile = (profile or "recommended").lower().strip()
    if profile not in {"core", "recommended", "all", "custom"}:
        raise ValueError("SUSFS profile must be core, recommended, all or custom.")
    requested_tokens = [x.strip() for x in re.split(r"[,;\n]", custom or "") if x.strip()]
    if profile == "all":
        selected = set(available)
    elif profile == "core":
        selected = {s for s in available if _feature_key(s) in CORE}
    elif profile == "recommended":
        selected = {s for s in available if _feature_key(s) in RECOMMENDED}
    else:
        if not requested_tokens:
            raise ValueError("Custom SUSFS profile needs a comma-separated feature list from the discovered Kconfig options.")
        selected = set()
        for token in requested_tokens:
            normalized = token.upper().removeprefix("CONFIG_")
            if not normalized.startswith("KSU_SUSFS_"):
                normalized = "KSU_SUSFS_" + normalized
            if normalized not in available_set:
                raise ValueError("Requested SUSFS feature " + token + " is not present in this selected manager's Kconfig. Available: " + ", ".join(available))
            selected.add(normalized)
    missing_core = sorted(x for x in CORE if not any(_feature_key(s) == x for s in available))
    features = []
    for symbol in available:
        key = _feature_key(symbol)
        label, impact = INFO.get(key, (key.replace("_", " ").title(), "No upstream-specific note is registered. Keep disabled unless the manager's documentation or the user's use case requires it."))
        features.append({
            "symbol": symbol,
            "feature": key.lower(),
            "label": label,
            "selected": symbol in selected,
            "profile_relevance": "core" if key in CORE else "recommended" if key in RECOMMENDED else "advanced",
            "tradeoff": impact,
        })
    return {
        "schema_version": 1,
        "profile": profile,
        "available_symbols": available,
        "selected_symbols": sorted(selected),
        "disabled_symbols": sorted(available_set - selected),
        "missing_core_features": missing_core,
        "features": features,
        "worker_guidance": (
            "SUSFS is a hiding/visibility layer, not a guarantee of undetectability. Start with the compatible core profile, "
            "add recommended mount/overlay helpers only when the device uses those paths, and leave advanced options off "
            "unless a concrete app check or manager requirement justifies them. Verify normal boot, root manager health, "
            "mount namespaces, file metadata and logs after each change."
        ),
    }

def write_feature_plan(path: str | Path, symbols: list[str], profile: str = "recommended", custom: str = "") -> dict:
    result = build_feature_plan(symbols, profile, custom)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
