#!/usr/bin/env python3
"""Explainable, source-detected SUSFS feature profiles and manual Kconfig selection.

The selected manager's live Kconfig is the source of truth. A feature missing
from that tree is never invented or silently mapped to a similarly named flag.
"""
from __future__ import annotations
import json, re
from pathlib import Path

CORE = {
    "SUS_PATH", "SUS_MOUNT", "SUS_KSTAT", "SPOOF_UNAME",
    "HIDE_KSU_SUSFS_SYMBOLS",
}
RECOMMENDED = CORE | {
    "SUS_OVERLAYFS", "AUTO_ADD_SUS_KSU_DEFAULT_MOUNT",
    "AUTO_ADD_SUS_BIND_MOUNT",
}
MAGIC_MOUNT_DEPENDENTS = {
    "AUTO_ADD_SUS_KSU_DEFAULT_MOUNT", "AUTO_ADD_SUS_BIND_MOUNT",
    "AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT",
}
CAPABILITY_SYMBOLS = {"HAS_MAGIC_MOUNT"}
LEGACY_OR_REMOVED = {"SUS_MAPS", "SUS_PROC_FD_LINK", "SUS_MEMFD"}

INFO = {
    "SUS_PATH": {
        "label": "SUS_PATH · selected path visibility",
        "what": "Marks specific configured filesystem paths as hidden from eligible non-root process path lookups. The runtime module must still supply the exact paths; compile-time enablement alone hides nothing.",
        "recommendation": "CORE · enable",
        "why": "Fundamental path-hiding primitive. Useful only when configured with precise manager/tool paths.",
        "consequence": "Incorrect entries can make legitimate paths appear missing to apps or diagnostic tools. Broad or storage-wide entries can cause file-picker/media-provider oddities.",
        "risk": "medium",
        "when": "Enable for the normal hiding profile; add only narrowly scoped paths at runtime.",
    },
    "SUS_MOUNT": {
        "label": "SUS_MOUNT · mount visibility and IDs",
        "what": "Adjusts the mount information exposed to eligible processes, including SUSFS mount bookkeeping and mount-ID handling where supported by the selected patch.",
        "recommendation": "CORE · enable",
        "why": "A main mount-hiding surface, especially for systemless manager mounts.",
        "consequence": "Mount namespace and ID handling is kernel-sensitive. A bad patch/manager pairing may cause inconsistent mount views, module visibility problems or, on affected older/non-GKI combinations, boot instability.",
        "risk": "medium-high",
        "when": "Enable only after the exact kernel patch set is verified. Test namespaces, module mounting and boot on the target device.",
    },
    "SUS_KSTAT": {
        "label": "SUS_KSTAT · selected file metadata",
        "what": "Provides configured stat/statfs-style metadata normalization for selected paths, so selected file metadata is presented consistently.",
        "recommendation": "CORE · enable",
        "why": "Complements path and mount handling for systemless files.",
        "consequence": "Wrong path rules or metadata can confuse file managers, integrity checks, update tools and software that depends on real inode/device/timestamp data.",
        "risk": "medium",
        "when": "Enable for the normal profile; keep runtime target lists precise and test file access/update flows.",
    },
    "SPOOF_UNAME": {
        "label": "SPOOF_UNAME · kernel identity string",
        "what": "Allows configured uname/release identity output to be substituted for eligible callers. It does not change the actual kernel binary or ABI.",
        "recommendation": "CORE · enable, configure only when needed",
        "why": "Useful when a check reads the reported kernel release rather than the actual kernel behavior.",
        "consequence": "A spoofed release may disagree with module ABI, kernel features, security patch level or device build. Apps and support tools can make incorrect compatibility decisions.",
        "risk": "medium",
        "when": "Enable the capability but keep runtime spoof values truthful/compatible with the real kernel unless a specific compatibility requirement justifies a change.",
    },
    "HIDE_KSU_SUSFS_SYMBOLS": {
        "label": "HIDE_KSU_SUSFS_SYMBOLS · kallsyms visibility",
        "what": "Hides selected KernelSU/SUSFS symbol names from /proc/kallsyms where the patch supports it.",
        "recommendation": "CORE · enable",
        "why": "A core visibility feature for a hiding-oriented configuration.",
        "consequence": "Kernel debugging, crash analysis, symbol lookup and diagnostics become less informative. Keep a known-good unhidden debug build or symbol files.",
        "risk": "low-medium",
        "when": "Enable for the normal profile; retain build symbols and logs outside the device.",
    },
    "SUS_OVERLAYFS": {
        "label": "SUS_OVERLAYFS · overlay metadata normalization",
        "what": "Normalizes selected stat/statfs reporting for overlay-backed files and directories using original metadata where supported.",
        "recommendation": "RECOMMENDED · enable when overlays are used",
        "why": "Useful for systemless modules and manager setups that create overlay-backed views.",
        "consequence": "Overlay metadata may no longer reflect the actual overlay filesystem. Filesystem tools and apps that rely on real overlay statistics can report different values.",
        "risk": "medium",
        "when": "Enable for a typical root/module setup using OverlayFS or equivalent overlay mounts. Leave off only when no overlay-backed paths are used or the manager/kernel combination is known to conflict.",
    },
    "AUTO_ADD_SUS_KSU_DEFAULT_MOUNT": {
        "label": "AUTO_ADD_SUS_KSU_DEFAULT_MOUNT · manager default mounts",
        "what": "Automatically registers the manager's supported default mount points with SUSFS.",
        "recommendation": "RECOMMENDED · Magic Mount required",
        "why": "Reduces the need to maintain every default manager mount manually.",
        "consequence": "New or changed manager mount points may be hidden automatically, including one that you need to inspect while debugging. It is not a substitute for confirming manager support.",
        "risk": "medium",
        "when": "Enable only when the selected manager uses the supported Magic Mount path and KSU_SUSFS_HAS_MAGIC_MOUNT is present/enabled.",
    },
    "AUTO_ADD_SUS_BIND_MOUNT": {
        "label": "AUTO_ADD_SUS_BIND_MOUNT · bind mounts",
        "what": "Automatically registers supported bind mounts for SUSFS handling.",
        "recommendation": "RECOMMENDED · Magic Mount required",
        "why": "Keeps manager-created bind mounts aligned with the SUSFS mount view.",
        "consequence": "Automatically hidden bind mounts can make real mount debugging harder and may affect tools expecting to inspect the underlying bind mount.",
        "risk": "medium",
        "when": "Enable only with a verified Magic Mount-capable manager. Validate the mount table and all systemless modules.",
    },
    "AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT": {
        "label": "AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT · automatic unmount handling",
        "what": "Automatically associates supported bind mounts with SUSFS try-umount handling.",
        "recommendation": "ADVANCED · disabled by default",
        "why": "Can handle selected bind-mount cases, but changes mount visibility/handling more aggressively than automatic registration alone.",
        "consequence": "An unexpected unmount or namespace mismatch can make module-provided paths disappear, break dependent services or cause a boot-time failure. The behavior is highly mount-layout dependent.",
        "risk": "high",
        "when": "Enable only for a reproduced bind-mount problem, with matching Magic Mount support and a tested recovery image.",
    },
    "SPOOF_BOOTCONFIG": {
        "label": "SPOOF_BOOTCONFIG · bootconfig view",
        "what": "Allows selected bootconfig values to be presented from a configured source rather than the live bootconfig.",
        "recommendation": "ADVANCED · disabled by default",
        "why": "Only useful when a specific check reads a bootconfig value that needs a compatible alternate view.",
        "consequence": "Incorrect values can misrepresent hardware, boot state, verified-boot configuration or feature flags. Device services may behave differently or fail compatibility checks.",
        "risk": "high",
        "when": "Enable only for a known bootconfig comparison and use a captured, device-matched reference. Never guess values.",
    },
    "SPOOF_PROC_CMDLINE": {
        "label": "SPOOF_PROC_CMDLINE · kernel command line",
        "what": "Allows /proc/cmdline output to be sourced from a configured replacement.",
        "recommendation": "ADVANCED · disabled by default",
        "why": "A specialized compatibility surface, not needed for ordinary SUSFS use.",
        "consequence": "A fabricated or stale command line can conflict with the real boot arguments, device tree, slot, console and verified-boot state. It can confuse debugging and boot services.",
        "risk": "very high",
        "when": "Leave off unless a specific test requires it and the replacement is captured from the same device/build.",
    },
    "SUS_SU": {
        "label": "SUS_SU · alternate su/kprobe mode",
        "what": "Legacy/experimental path that can alter KernelSU's su/kprobe-hook behavior and use the SUS-SU helper path on compatible configurations.",
        "recommendation": "SPECIAL CASE · disabled by default",
        "why": "Not a general extra hiding switch. Upstream documentation deprecates the old helper path in some setups; non-kprobe KSU integrations must not enable it.",
        "consequence": "Can conflict with non-kprobe hooks, fail to compile because expected hook symbols are absent, or change root-shell behavior. On some Xiaomi builds the legacy sus_su module path has a known detection/overlay limitation.",
        "risk": "very high",
        "when": "Only enable when the exact manager, kernel hook model and matching SUSFS userspace helper explicitly require it. Otherwise leave disabled.",
    },
    "OPEN_REDIRECT": {
        "label": "OPEN_REDIRECT · path-open redirection",
        "what": "Experimental facility to redirect selected open-path requests to a configured alternate path.",
        "recommendation": "EXPERIMENTAL · disabled by default",
        "why": "Not required by core SUSFS path/mount/stat features.",
        "consequence": "Only applies to a restricted process range in documented variants, and a process able to access both paths may detect the redirect. Wrong mappings can open the wrong file or break app behavior.",
        "risk": "high",
        "when": "Enable only for a specific, reproduced path-compatibility requirement. Do not use as a broad default.",
    },
    "ENABLE_LOG": {
        "label": "ENABLE_LOG · kernel diagnostic logging",
        "what": "Compiles SUSFS diagnostic logging support into the kernel.",
        "recommendation": "DEBUG ONLY · usually disabled in final build",
        "why": "Useful while bringing up a new patch set or diagnosing why a rule was not applied.",
        "consequence": "Extra log traffic/noise and potentially sensitive path/operation details in kernel logs. It also makes debugging traces easier to inspect.",
        "risk": "low functional risk, medium privacy/observability cost",
        "when": "Temporarily enable for a diagnostic build; disable after verification unless you have a continuing logging need.",
    },
    "TRY_UMOUNT": {
        "label": "TRY_UMOUNT · manual unmount helper",
        "what": "Provides the SUSFS try-umount support used by explicitly configured runtime rules.",
        "recommendation": "CONDITIONAL · disabled unless the runtime module uses it",
        "why": "Do not compile extra unmount behavior without a corresponding runtime rule/use case.",
        "consequence": "Incorrect rules can unmount a path a module or system component expects, causing missing files or services.",
        "risk": "high",
        "when": "Enable only when the selected SUSFS module template/config explicitly uses try_umount and the kernel supports the corresponding mount behavior.",
    },
    "HAS_MAGIC_MOUNT": {
        "label": "HAS_MAGIC_MOUNT · manager capability flag",
        "what": "Declares compatibility with the manager's Magic Mount implementation so AUTO_ADD_* helpers can be used.",
        "recommendation": "CAPABILITY · do not force",
        "why": "This describes the selected manager/patch integration; it is not a generic hiding feature.",
        "consequence": "Claiming support when the manager does not use the expected Magic Mount implementation can make automatic mount helpers behave incorrectly.",
        "risk": "high if misdeclared",
        "when": "Set only when source inspection or manager metadata verifies Magic Mount support. Jarvis never invents this flag.",
    },
    "SUS_MAPS": {
        "label": "SUS_MAPS · legacy/removed option",
        "what": "Older SUSFS trees exposed maps-view spoofing options under this family.",
        "recommendation": "LEGACY · disabled by default",
        "why": "The official project changelog says SUS_MAPS was removed because it was not improving hiding.",
        "consequence": "Old forks may retain incompatible semantics or obsolete userspace commands.",
        "risk": "high compatibility uncertainty",
        "when": "Do not enable on a current baseline. Only use when a pinned fork explicitly documents its own maintained implementation.",
    },
    "SUS_PROC_FD_LINK": {
        "label": "SUS_PROC_FD_LINK · legacy/removed option",
        "what": "Older builds attempted to spoof /proc file-descriptor symlink paths.",
        "recommendation": "LEGACY · disabled by default",
        "why": "Removed from the official branch; no current default recommendation.",
        "consequence": "May depend on obsolete userspace commands and patch logic.",
        "risk": "high compatibility uncertainty",
        "when": "Leave disabled unless using a pinned fork that documents and tests it.",
    },
    "SUS_MEMFD": {
        "label": "SUS_MEMFD · legacy/removed option",
        "what": "Older builds attempted to alter suspicious memfd-name visibility.",
        "recommendation": "LEGACY · disabled by default",
        "why": "Removed from the official branch; do not assume current SUSFS tools support it.",
        "consequence": "Obsolete config/runtime interfaces may silently do nothing or conflict with a newer userspace module.",
        "risk": "high compatibility uncertainty",
        "when": "Leave disabled unless a maintained fork explicitly requires it.",
    },
}

def _feature_key(symbol: str) -> str:
    return re.sub(r"^CONFIG_", "", symbol).removeprefix("KSU_SUSFS_")

def _is_enabled_config(config_text: str, symbol: str) -> bool:
    return bool(re.search(r"(?m)^CONFIG_" + re.escape(symbol.removeprefix("CONFIG_")) + r"=y$", config_text or ""))

def build_feature_plan(
    symbols: list[str],
    profile: str = "recommended",
    custom: str = "",
    config_text: str = "",
) -> dict:
    normalized = {str(s).removeprefix("CONFIG_") for s in symbols}
    available = sorted(s for s in normalized if s.startswith("KSU_SUSFS_") and s != "KSU_SUSFS")
    keys = {_feature_key(s): s for s in available}
    profile = (profile or "recommended").lower().strip()
    if profile not in {"core", "recommended", "all", "custom"}:
        raise ValueError("SUSFS profile must be core, recommended, all or custom.")
    requested_tokens = [x.strip() for x in re.split(r"[,;\n]", custom or "") if x.strip()]

    magic_symbol = keys.get("HAS_MAGIC_MOUNT")
    magic_mount_available = bool(magic_symbol)
    magic_mount_enabled = _is_enabled_config(config_text, "KSU_SUSFS_HAS_MAGIC_MOUNT")

    if profile == "all":
        requested = set(available)
    elif profile == "core":
        requested = {keys[k] for k in CORE if k in keys}
    elif profile == "recommended":
        requested = {keys[k] for k in RECOMMENDED if k in keys}
    else:
        if not requested_tokens:
            raise ValueError("Custom SUSFS profile needs a comma-separated list of features from the detected manager Kconfig.")
        requested = set()
        for token in requested_tokens:
            normalized_token = token.upper().removeprefix("CONFIG_")
            if not normalized_token.startswith("KSU_SUSFS_"):
                normalized_token = "KSU_SUSFS_" + normalized_token
            if normalized_token not in keys.values():
                raise ValueError(
                    "Requested SUSFS feature " + token + " is not present in this selected manager's Kconfig. "
                    "Available options: " + ", ".join(available)
                )
            requested.add(normalized_token)

    selected = set()
    skipped_dependencies = []
    for symbol in sorted(requested):
        key = _feature_key(symbol)
        if key not in INFO and profile != "custom":
            skipped_dependencies.append({
                "symbol": symbol,
                "reason": "This manager/fork-specific option has no verified feature description. Unknown options remain disabled even in All; use exact Custom selection only after checking the selected manager's source documentation.",
            })
            continue
        if key in CAPABILITY_SYMBOLS:
            skipped_dependencies.append({
                "symbol": symbol,
                "reason": "Capability declaration only. It must reflect the detected manager/source configuration and is never force-enabled as a user-facing hiding feature.",
            })
            if profile == "custom":
                raise ValueError(symbol + " is a manager capability flag, not a selectable hiding feature. Jarvis will only preserve it when the source config has it enabled.")
            continue
        if key == "SUS_SU":
            skipped_dependencies.append({
                "symbol": symbol,
                "dependency": "the exact manager hook model and matching SUSFS userspace implementation",
                "reason": "SUS_SU changes the manager's su/kprobe hook path. It is not a normal hiding toggle and must be reviewed as a separate integration.",
            })
            if profile == "custom":
                raise ValueError(
                    "SUS_SU is excluded from ordinary Custom selection because it changes the manager su/hook model. "
                    "It needs a separate audited integration path with a matching manager, kernel and userspace helper."
                )
            continue
        if key in MAGIC_MOUNT_DEPENDENTS and not magic_mount_enabled:
            skipped_dependencies.append({
                "symbol": symbol,
                "dependency": "CONFIG_KSU_SUSFS_HAS_MAGIC_MOUNT=y",
                "reason": "This automatic mount helper requires verified Magic Mount support. Jarvis will not turn the manager capability flag on speculatively.",
            })
            if profile == "custom":
                raise ValueError(symbol + " requires CONFIG_KSU_SUSFS_HAS_MAGIC_MOUNT=y, which is not verified in the selected source/config.")
            continue
        if key in LEGACY_OR_REMOVED and profile != "all":
            skipped_dependencies.append({
                "symbol": symbol,
                "reason": "Legacy option detected in an older/forked tree; it is not selected by the current SUSFS profiles.",
            })
            continue
        selected.add(symbol)

    missing_core = sorted(k for k in CORE if k not in keys)
    features = []
    for symbol in available:
        key = _feature_key(symbol)
        info = INFO.get(key, {
            "label": key.replace("_", " ").title(),
            "what": "This symbol exists in the selected manager Kconfig, but Jarvis has no verified upstream description for this exact fork/version.",
            "recommendation": "UNKNOWN · disabled by default",
            "why": "The exact feature semantics have not been verified.",
            "consequence": "Enabling an unknown fork-specific Kconfig option may change kernel or manager behavior unexpectedly.",
            "risk": "unknown",
            "when": "Leave disabled unless the pinned manager source documents the option and a concrete use case needs it.",
        })
        if key in CAPABILITY_SYMBOLS:
            selected_for_compile = False
        else:
            selected_for_compile = symbol in selected
        features.append({
            "symbol": symbol,
            "feature": key.lower(),
            **info,
            "selected": selected_for_compile,
            "profile_relevance": "core" if key in CORE else "recommended" if key in RECOMMENDED else "capability" if key in CAPABILITY_SYMBOLS else "advanced",
            "available": True,
            "requires_magic_mount": key in MAGIC_MOUNT_DEPENDENTS,
        })

    profile_summary = {
        "core": "Core hiding surface: path, mount, kstat, uname and symbol visibility.",
        "recommended": "Hiding-focused everyday baseline: Core plus overlay metadata and automatic manager/bind-mount registration only when Magic Mount support is verified.",
        "all": "Every source-detected SUSFS option except capability-only flags; high risk and not recommended for ordinary use.",
        "custom": "Only the manually selected, source-detected options, subject to dependency checks.",
    }[profile]
    return {
        "schema_version": 2,
        "profile": profile,
        "profile_summary": profile_summary,
        "available_symbols": available,
        "selected_symbols": sorted(selected),
        "disabled_symbols": sorted(set(available) - selected - {magic_symbol} if magic_symbol else set(available) - selected),
        "missing_core_features": missing_core,
        "magic_mount": {
            "symbol_available": magic_mount_available,
            "enabled_before_profile": magic_mount_enabled,
            "dependent_features": sorted(MAGIC_MOUNT_DEPENDENTS),
        },
        "skipped_or_blocked": skipped_dependencies,
        "features": features,
        "important_note": "SUSFS is experimental kernel/userspace integration, not a guarantee of undetectability or app compatibility. A selected Kconfig symbol only compiles capability; runtime rules and a matching SUSFS userspace/module package are still required.",
        "validation_checklist": [
            "Confirm a normal cold boot and at least two reboots.",
            "Confirm the selected root manager opens, grants/revokes root and updates modules normally.",
            "Confirm systemless modules and overlay-backed paths still work.",
            "Check mount namespaces and mountinfo from root and ordinary app contexts.",
            "Check file managers, document pickers, media providers, package installer and OTA/update flows.",
            "Check kernel logs for SUSFS, KSU, mount, VFS and SELinux errors.",
            "Keep a stock boot image and a known-good recovery route before testing a new kernel.",
        ],
    }

def write_feature_plan(path: str | Path, symbols: list[str], profile: str = "recommended", custom: str = "", config_text: str = "") -> dict:
    result = build_feature_plan(symbols, profile, custom, config_text)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
