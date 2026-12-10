#!/usr/bin/env python3
"""Shared deterministic build-failure diagnosis and bounded recovery policy."""
from __future__ import annotations
import re
from typing import Any

RULES = (
    ("resource-exhaustion", re.compile(r"out of memory|oom-kill|killed signal terminated program|fatal error: killed|exit code 137|return code 137|cannot allocate memory", re.I),
     "Retry the same Kbuild target once with -j1. Do not clean the provider source tree.", True),
    ("missing-host-tool", re.compile(r"(?:/bin/)?(?:clang|ld\.lld|llvm-[a-z0-9_-]+|aarch64-linux-gnu-gcc|bc|bison|flex|pahole|dtc): (?:command )?not found|no such file or directory", re.I),
     "Install the specifically missing host package in the build runner, then rerun the same pinned source revision.", False),
    ("toolchain-mismatch", re.compile(r"unsupported option|unknown argument|unable to execute command|clang: error:|ld\.lld: error:", re.I),
     "Capture the selected compiler and linker versions. Select a toolchain supported by this kernel tree; do not silently substitute another compiler.", False),
    ("kernel-config", re.compile(r"no rule to make target .*defconfig|olddefconfig|kconfig.*warning|not in the .config|configuration .* not found", re.I),
     "Re-inspect the provider .config and available defconfigs. Keep the existing config; never replace it with a generic defconfig automatically.", False),
    ("source-compile-error", re.compile(r"(?:^|\n)(?:[^:\n]+:\d+:\d+: )?(?:fatal )?error:|make\[[0-9]+\]: \*\*\*", re.I),
     "Preserve the complete first compiler diagnostic and its include/command context. Propose a minimal source patch only after identifying the exact failing translation unit.", False),
    ("patch-conflict", re.compile(r"FAILED \(.*\.rej\)|Hunk .* FAILED|malformed patch|patch does not apply", re.I),
     "Stop and retain the source snapshot. Re-discover a patch set matching the exact kernel and manager commits; do not force-apply.", False),
    ("source-intake", re.compile(r"repository not found|could not resolve host|authentication failed|permission denied|source archive.*not found|prepared source snapshot is missing", re.I),
     "Re-check the supplied repository/file/share link, access method and immutable ref. Do not substitute an unrelated source.", False),
)

def diagnose(output: str, returncode: int | None = None) -> dict[str, Any]:
    text = str(output or "")
    category = "unknown"
    advice = "Keep the build log and source revision. No automatic source mutation is safe until the first actionable diagnostic is identified."
    retry = False
    for name, pattern, message, may_retry in RULES:
        if pattern.search(text):
            category, advice, retry = name, message, may_retry
            break
    if returncode in (137, -9) and category == "unknown":
        category, advice, retry = "resource-exhaustion", RULES[0][2], True
    lines = [line.strip() for line in text.splitlines() if re.search(r"error:|fatal:|undefined reference|No rule to make|Killed|not found|FAILED|Error [0-9]", line, re.I)]
    return {
        "category": category,
        "returncode": returncode,
        "safe_retry": "make-j1" if retry else "none",
        "automatic_fix_applied": False,
        "recommended_action": advice,
        "diagnostic_lines": lines[-30:],
        "output_tail": "\n".join(text.splitlines()[-100:])[-16000:],
    }

def retry_command(command: list[str], diagnosis: dict[str, Any]) -> list[str] | None:
    if diagnosis.get("safe_retry") != "make-j1":
        return None
    if not command or command[0] not in {"make", "gmake"}:
        return None
    changed = list(command)
    for i, item in enumerate(changed):
        match = re.fullmatch(r"-j(\d+)", str(item))
        if match and int(match.group(1)) > 1:
            changed[i] = "-j1"
            return changed
        if str(item).startswith("-j") and str(item)[2:].isdigit() and int(str(item)[2:]) > 1:
            changed[i] = "-j1"
            return changed
    return None
