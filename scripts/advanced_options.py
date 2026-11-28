#!/usr/bin/env python3
"""Validate and normalize Jarvis's optional guided-build settings.

Autopilot remains the default. Unknown options are preserved and reported as
unapplied instead of being silently discarded. This file never executes a
user-supplied command or maintainer script.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

MANAGERS = {"auto","none","kernelsu-next","kernelsu","bakasu","sukisu-nova","kowsu","finasu","apatch","magisk","kernelpatch","custom"}
ENUMS = {
    "builder_mode": {"autopilot","guided","hybrid"},
    "profile": {"auto","compatibility","performance","features-first","debug","reproducible"},
    "source_strategy": {"auto","search","upload-first","link-first","preserve","from-zero"},
    "source_provider": {"auto","github","gitlab","googlesource","sourceforge","telegram","xda","official","direct"},
    "source_ref_type": {"auto","branch","tag","commit"},
    "kernel_build_system": {"auto","kbuild","kleaf","bazel","custom"},
    "kernel_config_policy": {"auto","preserve","defconfig","fragment","merge"},
    "kernel_toolchain": {"auto","llvm","gcc"},
    "kernel_lto": {"auto","none","thin","full"},
    "kernel_llvm_ias": {"auto","true","false"},
    "root_manager": MANAGERS,
    "root_manager_mode": {"latest","latest-dev","ci-latest"},
    "root_manager_variant": {"auto","normal","spoofed"},
    "root_manager_switch_policy": {"preserve","additive","replace","never-switch"},
    "susfs_method": {"auto","native","patch","overlay"},
    "susfs_profile": {"auto","auto-hide","hide-core","balanced","minimal","all-compatible","custom"},
    "app_framework": {"auto","gradle","cmake","ndk","maven"},
    "app_language": {"auto","kotlin","java","c","cpp","rust"},
    "dependency_policy": {"auto","locked","refresh","update"},
    "test_profile": {"auto","smoke","unit","integration","full"},
    "security_profile": {"auto","source","apk","web","local-lab"},
    "security_depth": {"quick","standard","deep","forensic"},
    "security_network_policy": {"offline","low-impact-authorized","disabled"},
    "artifact_format": {"auto","zip","tar.gz","raw"},
}
BOOLS = {
    "preserve_provider_source","preserve_provider_config","preserve_existing_integration",
    "allow_manager_switch","allow_maintainer_build_script","prefer_uploaded_files","search_all_relevant_sources",
    "kernel_ccache","run_tests","security_decompile",
    "security_dependency_scan","security_secret_scan","security_android_manifest",
    "security_web_headers","security_tls_check","security_include_evidence",
    "generate_checksums","reproducible_build","clean_build","package_manager_apk",
    "package_susfs_userspace_module","susfs_enabled","susfs_allow_experimental",
}
STRINGS = {
    "device","source_subdirectory","source_digest","source_url","source_ref",
    "kernel_defconfig","kernel_bazel_target","kernel_build_script","kernel_compiler_version",
    "kernel_compiler_url","kernel_compiler_sha256","kernel_cross_compile","kernel_cross_compile_arm32",
    "root_manager_ref","root_manager_variant_id","root_manager_source_url","root_manager_apk_url",
    "root_manager_ci_channel","susfs_kernel_version","susfs_userspace_version","susfs_android_version",
    "susfs_branch","susfs_source_url","susfs_source_ref","susfs_compatibility_repo",
    "susfs_userspace_repo","app_min_sdk","app_target_sdk","app_gradle_version","app_ndk_version",
    "custom_artifact_name","report_format",
}
LISTS = {"source_provider_order","kernel_config_fragments","kernel_make_args","kernel_extra_env","zygisk_abis"}
MAX_JSON = 24000

DEFERRED_OPTIONS = {
    "profile": "The requested profile label is retained for the specialist planner, but no separate fixed optimization preset is forced onto an existing provider project.",
    "source_ref_type": "The source fetcher resolves the supplied branch/tag/commit string directly; a separate ref-type switch is not currently needed by its checkout path.",
    "source_digest": "Source integrity is recorded from the fetched commit or archive SHA-256. A user-supplied expected digest is not yet used as an intake override.",
    "kernel_compiler_url": "Custom compiler bundle installation is not wired yet. The source-pinned compiler or explicit compiler version remains authoritative.",
    "kernel_compiler_sha256": "No custom compiler bundle is downloaded until a matching verified compiler installer is available.",
    "root_manager_apk_url": "The synchronizer obtains manager APKs from verified CI/release assets or a single manager URL; a separate companion APK URL is not yet wired.",
    "root_manager_variant_id": "Only the currently verified Normal/Spoofed KernelSU Next variants are selectable. Other unverified variant identifiers are not applied.",
    "susfs_method": "SUSFS is applied only through the versioned kernel/manager compatibility matrix; arbitrary alternate patch methods are not substituted.",
    "susfs_branch": "The SUSFS branch is derived from the detected kernel and Android GKI version. Manual branch overrides are not applied across compatibility boundaries.",
    "susfs_source_url": "SUSFS feature source is pinned to the maintained release-matrix commit and authoritative GitLab implementation.",
    "susfs_source_ref": "SUSFS feature source is pinned to the immutable commit in the maintained release matrix.",
    "susfs_compatibility_repo": "Manager-specific compatibility patches are selected from the maintained versioned compatibility repository.",
    "susfs_userspace_repo": "The userspace companion is resolved from its maintained upstream release source; custom repositories are not substituted.",
    "dependency_policy": "Existing dependency declarations and lockfiles are preserved. No blind dependency upgrades are performed.",
    "artifact_format": "The current pipelines emit their verified ZIP artifacts and checksums. Alternate package formats are not yet selected.",
    "custom_artifact_name": "Artifact names remain workflow-owned to preserve predictable download and delivery paths.",
    "reproducible_build": "Build metadata and hashes are retained, but deterministic toolchain/container pinning is not yet guaranteed for every specialist.",
    "clean_build": "The pipeline uses isolated output directories and preserves provider source/configuration; destructive clean behavior is not enabled by this switch."
}


def fail(message: str) -> None:
    raise SystemExit("ADVANCED OPTIONS ERROR: " + message)


def safe_relpath(value: str, label: str) -> str:
    value = value.replace("\\", "/").strip()
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        fail(label + " must be a non-empty relative path.")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        fail(label + " contains an unsafe path segment.")
    if len(value) > 240:
        fail(label + " is too long.")
    return value


def safe_url(value: str, label: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        fail(label + " must be an HTTPS URL without embedded credentials.")
    return value


def normalize(raw: str) -> dict:
    if len(raw.encode("utf-8")) > MAX_JSON:
        fail("The advanced options JSON exceeds 24 KB.")
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        fail("Invalid JSON at line " + str(exc.lineno) + ", column " + str(exc.colno) + ".")
    if not isinstance(value, dict):
        fail("The root value must be a JSON object.")

    # Accept readable grouped JSON and compact flat fields. These are the
    # same controls, not separate builder implementations.
    aliases = {
        "source": {
            "strategy":"source_strategy","provider":"source_provider",
            "provider_order":"source_provider_order","ref_type":"source_ref_type",
            "max_gb":"source_max_gb","subdirectory":"source_subdirectory",
            "url":"source_url","ref":"source_ref","prefer_uploads":"prefer_uploaded_files"
        },
        "kernel": {
            "build_system":"kernel_build_system","defconfig":"kernel_defconfig",
            "bazel_target":"kernel_bazel_target","build_script":"kernel_build_script",
            "config_fragments":"kernel_config_fragments","config_policy":"kernel_config_policy",
            "toolchain":"kernel_toolchain","compiler_version":"kernel_compiler_version",
            "compiler_url":"kernel_compiler_url","compiler_sha256":"kernel_compiler_sha256",
            "llvm_ias":"kernel_llvm_ias","lto":"kernel_lto","jobs":"kernel_jobs",
            "ccache":"kernel_ccache","make_args":"kernel_make_args",
            "cross_compile":"kernel_cross_compile","cross_compile_arm32":"kernel_cross_compile_arm32",
            "extra_env":"kernel_extra_env"
        },
        "manager": {
            "implementation":"root_manager","ref":"root_manager_ref","mode":"root_manager_mode",
            "variant":"root_manager_variant","variant_id":"root_manager_variant_id",
            "source_url":"root_manager_source_url","apk_url":"root_manager_apk_url",
            "ci_channel":"root_manager_ci_channel","switch_policy":"root_manager_switch_policy",
            "allow_switch":"allow_manager_switch","package_apk":"package_manager_apk"
        },
        "susfs": {
            "enabled":"susfs_enabled","kernel_version":"susfs_kernel_version",
            "userspace_version":"susfs_userspace_version","android_version":"susfs_android_version",
            "branch":"susfs_branch","method":"susfs_method","source_url":"susfs_source_url",
            "source_ref":"susfs_source_ref","compatibility_repo":"susfs_compatibility_repo",
            "userspace_repo":"susfs_userspace_repo","package_userspace_module":"package_susfs_userspace_module",
            "profile":"susfs_profile","features":"susfs_features","allow_experimental":"susfs_allow_experimental"
        },
        "android": {
            "framework":"app_framework","language":"app_language","min_sdk":"app_min_sdk",
            "target_sdk":"app_target_sdk","gradle_version":"app_gradle_version","ndk_version":"app_ndk_version"
        },
        "security": {
            "profile":"security_profile","depth":"security_depth","network_policy":"security_network_policy",
            "review":"security_review","decompile":"security_decompile","dependency_scan":"security_dependency_scan",
            "secret_scan":"security_secret_scan","android_manifest":"security_android_manifest",
            "web_headers":"security_web_headers","tls_check":"security_tls_check",
            "include_evidence":"security_include_evidence","max_files":"security_max_files",
            "max_file_mb":"security_max_file_mb","web_timeout_seconds":"web_timeout_seconds"
        }
    }
    expanded = {}
    for key, item in value.items():
        if key in aliases:
            if not isinstance(item, dict):
                fail(key + " settings must be a JSON object.")
            for child, child_value in item.items():
                flat = aliases[key].get(child)
                if not flat:
                    expanded.setdefault("_unknown_grouped", {}).setdefault(key, {})[child] = child_value
                    continue
                if flat in expanded and expanded[flat] != child_value:
                    fail("Conflicting values were supplied for " + flat + ".")
                expanded[flat] = child_value
        else:
            expanded[key] = item
    value = expanded
    normalized = {}
    unapplied = dict(value.pop("_unknown_grouped", {}))

    for key, item in value.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", str(key)):
            fail("Option names must use lowercase snake_case.")
        if key in ENUMS:
            selected = str(item).strip().lower()
            if selected not in ENUMS[key]:
                fail(key + " must be one of: " + ", ".join(sorted(ENUMS[key])) + ".")
            normalized[key] = selected
        elif key in BOOLS:
            if not isinstance(item, bool):
                fail(key + " must be true or false.")
            normalized[key] = item
        elif key in STRINGS:
            selected = str(item).strip()
            if len(selected) > 600:
                fail(key + " exceeds the 600 character limit.")
            if key in {"source_url","kernel_compiler_url","root_manager_source_url","root_manager_apk_url","root_manager_ci_channel","susfs_source_url"} and selected:
                safe_url(selected, key)
            if key == "kernel_compiler_sha256" and selected and not re.fullmatch(r"[a-fA-F0-9]{64}", selected):
                fail("kernel_compiler_sha256 must be 64 hexadecimal characters.")
            if key in {"source_subdirectory","kernel_build_script"} and selected:
                selected = safe_relpath(selected, key)
            if key == "kernel_defconfig" and selected:
                selected = safe_relpath(selected, key)
                if not (selected.endswith("_defconfig") or selected == "defconfig"):
                    fail("kernel_defconfig must end in _defconfig or be defconfig.")
            if key == "kernel_bazel_target" and selected:
                if not re.fullmatch(r"//[A-Za-z0-9_./:+-]{1,220}", selected) or ".." in selected.split("/"):
                    fail("kernel_bazel_target must be a safe Bazel label beginning with //.")
            if key == "kernel_compiler_version" and selected and not re.fullmatch(r"[A-Za-z0-9._+-]{1,48}", selected):
                fail("kernel_compiler_version contains unsupported characters.")
            if key in {"kernel_cross_compile","kernel_cross_compile_arm32"} and selected and not re.fullmatch(r"[A-Za-z0-9_./+-]{1,180}",selected):
                fail(key+" must be a safe compiler prefix without spaces or shell metacharacters.")
            if key == "susfs_kernel_version" and selected and selected.lower() not in {"auto","latest","latest-compatible"} and not re.fullmatch(r"v?\d+\.\d+\.\d+", selected):
                fail("susfs_kernel_version must be latest-compatible or a semantic version.")
            if key == "susfs_userspace_version" and selected and selected.lower() not in {"auto","latest","none","skip","disabled"} and not re.fullmatch(r"v?\d+\.\d+\.\d+\+?(?:[_ -]?(?:revision|r)\s*\d+)?", selected, re.I):
                fail("susfs_userspace_version must be latest or a version such as v1.5.2+ Revision 28.")
            if key == "root_manager_variant_id" and selected and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}", selected):
                fail("root_manager_variant_id contains unsupported characters.")
            normalized[key] = selected
        elif key in LISTS:
            if not isinstance(item, list) or len(item) > 32:
                fail(key + " must be an array with at most 32 entries.")
            result = []
            for entry in item:
                text = str(entry).strip()
                if not text or len(text) > 300 or "\n" in text or "\r" in text:
                    fail(key + " contains an empty, oversized or multiline entry.")
                if key == "source_provider_order" and text not in {"github","gitlab","googlesource","sourceforge","telegram","xda","official","direct"}:
                    fail("source_provider_order contains an unsupported provider.")
                if key == "kernel_config_fragments":
                    text = safe_relpath(text, key)
                if key == "zygisk_abis" and text not in {"arm64-v8a","armeabi-v7a","x86","x86_64"}:
                    fail("zygisk_abis contains an unsupported Android ABI.")
                if key == "kernel_make_args" and (text.startswith(("-C","O=","-j")) or "\x00" in text):
                    fail("kernel_make_args must not override the builder's output directory, working directory or parallel job count.")
                if key == "kernel_extra_env" and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}=[^\r\n]{0,300}", text):
                    fail("kernel_extra_env entries must use KEY=value with uppercase keys.")
                result.append(text)
            normalized[key] = result
        elif key in {"kernel_jobs","source_max_gb","security_max_files","security_max_file_mb","web_timeout_seconds"}:
            try:
                number = int(item)
            except (TypeError, ValueError):
                fail(key + " must be an integer.")
            limits = {
                "kernel_jobs":(1,4),"source_max_gb":(1,6),"security_max_files":(100,50000),
                "security_max_file_mb":(1,20),"web_timeout_seconds":(3,15)
            }
            low, high = limits[key]
            if number < low or number > high:
                fail(key + " must be between " + str(low) + " and " + str(high) + ".")
            normalized[key] = number
        elif key == "susfs_features":
            if not isinstance(item, dict) or len(item) > 100:
                fail("susfs_features must be an object with at most 100 Kconfig symbols.")
            cleaned = {}
            for symbol, setting in item.items():
                name = str(symbol).removeprefix("CONFIG_")
                if not re.fullmatch(r"KSU_SUSFS_[A-Z0-9_]{1,100}", name):
                    fail("Invalid SUSFS feature symbol: " + str(symbol))
                if not isinstance(setting, bool) and str(setting).lower() not in {"y","n","true","false","yes","no","1","0"}:
                    fail("SUSFS feature values must be boolean or y/n.")
                cleaned[name] = setting if isinstance(setting,bool) else str(setting).lower()
            normalized[key] = cleaned
        elif key in {"config_overrides"}:
            if not isinstance(item, dict) or len(item) > 160:
                fail("config_overrides must be an object with at most 160 Kconfig symbols.")
            cleaned = {}
            for symbol, setting in item.items():
                name = str(symbol).removeprefix("CONFIG_")
                value_text = str(setting).lower()
                if not re.fullmatch(r"[A-Z0-9_]{1,100}", name) or value_text not in {"y","m","n"} and not re.fullmatch(r"-?\d{1,12}", value_text):
                    fail("Invalid Kconfig override: " + str(symbol))
                cleaned[name] = value_text
            normalized[key] = cleaned
        else:
            # Preserve for future specialists and report that the current build
            # adapter did not consume it. This avoids silent loss of user choices.
            unapplied[key] = item

    if "root_manager" in normalized and normalized["root_manager"] not in MANAGERS:
        fail("Unsupported root_manager.")
    for key, reason in DEFERRED_OPTIONS.items():
        if key in normalized:
            requested = normalized.pop(key)
            unapplied[key] = {"requested":requested,"reason":reason}
    if normalized.get("preserve_provider_source") is False:
        unapplied["preserve_provider_source"] = {
            "requested":False,
            "reason":"Jarvis always preserves provider source trees as a safety invariant."
        }
    if normalized.get("preserve_provider_config") is False and normalized.get("kernel_config_policy","auto") != "defconfig":
        unapplied["preserve_provider_config"] = {
            "requested":False,
            "reason":"Use kernel_config_policy=defconfig to explicitly start from a discovered defconfig. Existing provider configuration is otherwise preserved by default."
        }
    if normalized.get("preserve_existing_integration") is False:
        unapplied["preserve_existing_integration"] = {
            "requested":False,
            "reason":"Use root_manager_switch_policy=replace/additive plus allow_manager_switch=true for an explicit manager migration."
        }
    if normalized.get("generate_checksums") is False:
        unapplied["generate_checksums"] = {
            "requested":False,
            "reason":"Artifact integrity checksums are mandatory and cannot be disabled."
        }
    normalized["_unapplied_options"] = unapplied
    normalized["_schema_version"] = 1
    return normalized


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=os.environ.get("ADVANCED_OPTIONS_JSON","{}"))
    parser.add_argument("--set", action="append", default=[], help="Override one guided option as key=JSON-value.")
    parser.add_argument("--output", required=True)
    parser.add_argument("--github-env", default="")
    args = parser.parse_args()
    try:
        raw = json.loads(args.json or "{}")
    except json.JSONDecodeError:
        fail("The supplied advanced options JSON is invalid.")
    if not isinstance(raw,dict):
        fail("The supplied advanced options root must be a JSON object.")
    for assignment in args.set:
        if "=" not in assignment:
            fail("--set entries must use key=value.")
        key, value_text = assignment.split("=",1)
        try:
            value = json.loads(value_text)
        except json.JSONDecodeError:
            value = value_text
        raw[key] = value
    result = normalize(json.dumps(raw))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if args.github_env:
        exports = {
            "builder_mode":"JARVIS_BUILDER_MODE",
            "source_strategy":"JARVIS_SOURCE_STRATEGY",
            "source_url":"JARVIS_SOURCE_URL",
            "source_ref":"JARVIS_SOURCE_REF",
            "source_provider":"JARVIS_SOURCE_PROVIDER",
            "source_provider_order":"JARVIS_SOURCE_PROVIDER_ORDER",
            "source_ref_type":"JARVIS_SOURCE_REF_TYPE",
            "source_max_gb":"JARVIS_SOURCE_MAX_GB",
            "source_subdirectory":"JARVIS_SOURCE_SUBDIRECTORY",
            "kernel_build_system":"JARVIS_KERNEL_BUILD_SYSTEM",
            "kernel_toolchain":"JARVIS_KERNEL_TOOLCHAIN",
            "kernel_compiler_version":"JARVIS_KERNEL_COMPILER_VERSION",
            "kernel_llvm_ias":"JARVIS_KERNEL_LLVM_IAS",
            "kernel_jobs":"JARVIS_KERNEL_JOBS",
            "kernel_lto":"JARVIS_KERNEL_LTO",
            "root_manager":"JARVIS_ROOT_MANAGER",
            "root_manager_source_url":"JARVIS_ROOT_MANAGER_URL",
            "root_manager_ref":"JARVIS_ROOT_MANAGER_REF",
            "root_manager_mode":"JARVIS_ROOT_MANAGER_MODE",
            "root_manager_variant":"JARVIS_ROOT_MANAGER_VARIANT",
            "root_manager_variant_id":"JARVIS_ROOT_MANAGER_VARIANT_ID",
            "root_manager_switch_policy":"JARVIS_ROOT_MANAGER_SWITCH_POLICY",
            "root_manager_ci_channel":"JARVIS_ROOT_MANAGER_CI_CHANNEL",
            "package_susfs_userspace_module":"JARVIS_PACKAGE_SUSFS_USERSPACE",
            "susfs_enabled":"JARVIS_SUSFS_ENABLED",
            "susfs_profile":"JARVIS_SUSFS_PROFILE",
            "susfs_features":"JARVIS_SUSFS_FEATURES",
            "susfs_allow_experimental":"JARVIS_SUSFS_ALLOW_EXPERIMENTAL",
            "susfs_kernel_version":"JARVIS_SUSFS_VERSION",
            "susfs_userspace_version":"JARVIS_SUSFS_USERSPACE_VERSION",
            "susfs_android_version":"JARVIS_SUSFS_ANDROID_VERSION",
            "susfs_branch":"JARVIS_SUSFS_BRANCH",
            "susfs_source_url":"JARVIS_SUSFS_SOURCE_URL",
            "susfs_source_ref":"JARVIS_SUSFS_SOURCE_REF",
            "security_depth":"JARVIS_SECURITY_DEPTH",
            "security_profile":"JARVIS_SECURITY_PROFILE",
            "security_max_files":"JARVIS_SECURITY_MAX_FILES",
            "security_max_file_mb":"JARVIS_SECURITY_MAX_FILE_MB",
            "security_decompile":"JARVIS_SECURITY_DECOMPILE",
            "security_dependency_scan":"JARVIS_SECURITY_DEPENDENCY_SCAN",
            "security_secret_scan":"JARVIS_SECURITY_SECRET_SCAN",
            "security_android_manifest":"JARVIS_SECURITY_ANDROID_MANIFEST",
            "security_web_headers":"JARVIS_SECURITY_WEB_HEADERS",
            "security_tls_check":"JARVIS_SECURITY_TLS_CHECK",
            "security_include_evidence":"JARVIS_SECURITY_INCLUDE_EVIDENCE",
            "security_network_policy":"JARVIS_SECURITY_NETWORK_POLICY",
            "web_timeout_seconds":"JARVIS_SECURITY_WEB_TIMEOUT",
        }
        with Path(args.github_env).open("a",encoding="utf-8") as env:
            env.write("JARVIS_ADVANCED_OPTIONS_FILE=" + str(out) + "\n")
            for key, name in exports.items():
                if key not in result:
                    continue
                value = result[key]
                text_value = json.dumps(value,separators=(",",":")) if isinstance(value,(list,dict)) else (str(value).lower() if isinstance(value,bool) else str(value))
                if "\n" in text_value or "\r" in text_value:
                    fail("Refusing a multiline GitHub environment value for " + key + ".")
                env.write(name + "=" + text_value + "\n")
    print(json.dumps({
        "schema_version":result["_schema_version"],
        "recognized_options":sorted(k for k in result if not k.startswith("_")),
        "unapplied_options":sorted(result["_unapplied_options"]),
        "mode":result.get("builder_mode","autopilot"),
        "profile":result.get("profile","auto")
    },indent=2))


if __name__ == "__main__":
    main()
