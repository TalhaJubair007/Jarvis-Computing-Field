#!/usr/bin/env python3
"""Non-destructive build checkpoints, compiler diagnostics and bounded recovery."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_log(log: Path | None, text: str) -> None:
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8", errors="replace") as handle:
            handle.write(text.rstrip() + "\n")


def classify_failure(output: str, returncode: int | None = None) -> dict:
    text = str(output or "")
    lower = text.lower()
    if any(token in lower for token in (
        "no space left on device", "disk quota exceeded", "not enough space",
    )):
        kind = "disk-space"
        retryable = False
        diagnosis = "The runner or output filesystem ran out of space. A lower -j value will not fix storage exhaustion."
        actions = ["Preserve the failing log and source snapshot.", "Check runner free space and large build/output directories.", "Do not delete the supplied provider tree or its .git/manager metadata."]
    elif any(token in lower for token in (
        "killed signal terminated program", "fatal error: killed signal",
        "cannot allocate memory", "std::bad_alloc", "out of memory", "oom-kill",
    )) or returncode in {137, 143}:
        kind = "memory-pressure"
        retryable = True
        diagnosis = "The compiler process was killed or could not allocate memory. This is consistent with runner memory pressure."
        actions = ["Retry once with a single compile job (-j1).", "Keep the existing output directory and .config; do not run make clean.", "If the retry also fails, use a larger runner or a smaller debug/LTO configuration."]
    elif any(token in lower for token in (
        "clang: not found", "clang: command not found", "ld.lld: not found",
        "llvm-ar: not found", "no such file or directory: 'clang'",
    )):
        kind = "missing-toolchain"
        retryable = False
        diagnosis = "A required Clang/LLVM executable is missing from PATH or the selected toolchain."
        actions = ["Install or expose the exact required LLVM toolchain.", "Check PATH and the source's documented clang revision.", "Do not switch compilers or versions without checking the kernel's build requirements."]
    elif any(token in lower for token in (
        "fatal error:", "no such file or directory", "file not found",
        "implicit declaration of function", "unknown type name",
    )):
        kind = "source-or-header"
        retryable = False
        diagnosis = "The compiler could not resolve a source/header/declaration. This is usually a source, generated-header, config or dependency problem."
        actions = ["Inspect the first compiler error, not the final make exit line.", "Check generated headers, defconfig, include paths and vendor source completeness.", "Do not patch the final error line or substitute a clean upstream tree."]
    elif any(token in lower for token in (
        "undefined symbol", "undefined reference", "duplicate symbol",
        "multiple definition", "ld.lld:", "collect2: error",
    )):
        kind = "link-or-abi"
        retryable = False
        diagnosis = "The linker reported an unresolved, duplicate or incompatible symbol. Check manager/SUSFS patch compatibility and object configuration."
        actions = ["Compare the exact manager commit, SUSFS commit, kernel branch and enabled Kconfig symbols.", "Check whether the source tree contains mixed manager revisions.", "Do not apply unrelated linker flags as a blind workaround."]
    elif any(token in lower for token in (
        "unknown argument", "unsupported option", "unsupported clang",
        "clang version", "requires clang", "minimum clang",
    )):
        kind = "compiler-version"
        retryable = False
        diagnosis = "The selected Clang/LLVM version or compiler flags do not match this source tree's requirements."
        actions = ["Read the source's pinned toolchain/build.config requirement.", "Resolve the matching compiler version and verify its checksum where supplied.", "Do not blindly replace a vendor-pinned compiler with the runner default."]
    elif any(token in lower for token in (
        "error:", "error: ", "make: ***", "ninja: build stopped",
    )):
        kind = "compile-error"
        retryable = False
        diagnosis = "Compilation failed with a source/build-system error not safe to auto-repair without identifying the first causal diagnostic."
        actions = ["Group the first causal error with its preceding command and source file/line.", "Check generated config and manager/SUSFS source compatibility.", "Propose a minimal patch only after the cause is established."]
    else:
        kind = "unknown"
        retryable = False
        diagnosis = "The log does not match a safe automatic-recovery pattern."
        actions = ["Preserve the complete log and source revision.", "Inspect the earliest failing command and its exit status.", "Do not reset, clean or replace the supplied source as a generic recovery step."]
    return {
        "kind": kind,
        "returncode": returncode,
        "safe_retry_available": retryable,
        "diagnosis": diagnosis,
        "recommended_actions": actions,
        "log_tail": "\n".join(text.splitlines()[-100:])[-16000:],
    }


def record_checkpoint(log_path: str | Path | None, command, returncode: int, output: str = "") -> dict:
    log = Path(log_path) if log_path else None
    report_path = log.with_name("recovery-checkpoints.json") if log else None
    event = {
        "timestamp": _utc(),
        "command": [str(part) for part in command],
        "exit_code": int(returncode),
        "status": "passed" if returncode == 0 else "failed",
    }
    if returncode:
        event["diagnosis"] = classify_failure(output, returncode)
    if report_path:
        try:
            existing = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else []
        except Exception:
            existing = []
        if not isinstance(existing, list):
            existing = []
        existing.append(event)
        tmp = report_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(existing[-250:], indent=2), encoding="utf-8")
        tmp.replace(report_path)
    return event


def kernel_toolchain_preflight(env: dict[str, str], log_path: str | Path | None = None) -> dict:
    llvm_tools = ("clang", "ld.lld", "llvm-ar", "llvm-nm", "llvm-objcopy", "llvm-strip")
    found = {name: shutil.which(name) for name in llvm_tools}
    missing = [name for name, path in found.items() if not path]
    versions = {}
    for name in ("clang", "ld.lld"):
        path = found.get(name)
        if not path:
            continue
        try:
            result = subprocess.run([path, "--version"], text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=10)
            versions[name] = (result.stdout or "").splitlines()[0][:240]
        except Exception as exc:
            versions[name] = "version probe failed: " + str(exc)[:180]
    cross = {
        "aarch64_gcc": shutil.which(env.get("CROSS_COMPILE", "aarch64-linux-gnu-") + "gcc"),
        "arm32_gcc": shutil.which(env.get("CROSS_COMPILE_ARM32", "arm-linux-gnueabihf-") + "gcc"),
    }
    report = {
        "status": "ready" if not missing else "blocked",
        "llvm_tools": found,
        "missing_llvm_tools": missing,
        "versions": versions,
        "cross_compilers": cross,
        "environment": {key: env.get(key, "") for key in (
            "ARCH", "SUBARCH", "LLVM", "LLVM_IAS", "CROSS_COMPILE",
            "CROSS_COMPILE_ARM32", "CLANG_TRIPLE",
        )},
    }
    if log_path:
        _append_log(Path(log_path), "KERNEL TOOLCHAIN PREFLIGHT:\n" + json.dumps(report, indent=2))
    if missing:
        raise RuntimeError(
            "Kernel compiler preflight is blocked; missing required LLVM tools: "
            + ", ".join(missing)
            + ". Install/expose a compatible Clang/LLVM toolchain before compilation. "
              "The source and existing configuration were not changed."
        )
    return report


def run_kernel_compile(command, cwd, env, log_path, jobs: int = 2) -> dict:
    command = [str(part) for part in command]
    log = Path(log_path) if log_path else None
    _append_log(log, "$ " + " ".join(command))
    process = subprocess.run(command, cwd=cwd, env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    _append_log(log, process.stdout or "")
    record_checkpoint(log, command, process.returncode, process.stdout or "")
    first = classify_failure(process.stdout or "", process.returncode)
    recovery = {"attempted": False, "reason": "", "retry_exit_code": None}
    if process.returncode and first["safe_retry_available"] and jobs > 1:
        retry_command = [part for part in command if not re.fullmatch(r"-j\d+", part)]
        retry_command.append("-j1")
        recovery = {
            "attempted": True,
            "reason": "Detected probable compiler memory pressure; retrying the same source/config once at -j1.",
            "retry_exit_code": None,
            "retry_command": retry_command,
        }
        _append_log(log, "RECOVERY: " + recovery["reason"])
        _append_log(log, "$ " + " ".join(retry_command))
        retry = subprocess.run(retry_command, cwd=cwd, env=env, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        _append_log(log, retry.stdout or "")
        recovery["retry_exit_code"] = retry.returncode
        record_checkpoint(log, retry_command, retry.returncode, retry.stdout or "")
        if retry.returncode == 0:
            return {"status": "compiled-after-safe-retry", "recovery": recovery, "initial_diagnosis": first}
        final = classify_failure(retry.stdout or "", retry.returncode)
        raise RuntimeError(
            "Kernel build failed after a single non-destructive -j1 recovery retry. "
            + final["diagnosis"] + " See build.log and recovery-checkpoints.json."
        )
    if process.returncode:
        raise RuntimeError(
            "Kernel compiler exited with code " + str(process.returncode) + ". "
            + first["diagnosis"] + " See build.log and recovery-checkpoints.json."
        )
    return {"status": "compiled", "recovery": recovery, "initial_diagnosis": first}
