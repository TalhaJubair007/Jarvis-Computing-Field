#!/usr/bin/env python3
"""Jarvis mandatory stage recovery, self-checks and evidence logging.

Recovery is bounded and rule-based. It never runs shell strings, executes an
untrusted setup script, changes provider source files, or weakens security
checks. Unrecognized build failures are recorded for the specialist brain.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence


def _tail(lines: list[str], size: int = 18000) -> str:
    value = "".join(lines)
    return value[-size:]


def _append_log(path: Path | None, text: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", errors="replace") as stream:
        stream.write(text)
        if not text.endswith("\n"):
            stream.write("\n")


def _record(report: dict, stage: str, attempt: int, status: str, detail: str,
            command: Sequence[str], output: str = "") -> None:
    report.setdefault("events", []).append({
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "stage": stage, "attempt": attempt, "status": status,
        "detail": detail, "command": list(map(str, command)),
        "output_tail": output[-5000:] if output else ""
    })


def classify_failure(command: Sequence[str], output: str, env: dict[str, str],
                     context: str = "") -> str:
    lower = output.lower()
    executable = Path(str(command[0])).name.lower() if command else ""
    if any(x in lower for x in ("no space left on device", "errno 28")):
        return "disk-space"
    if any(x in lower for x in ("temporary failure in name resolution", "could not resolve host",
                                "connection reset", "connection timed out", "http 502",
                                "http 503", "http 504", "remote end closed connection")):
        return "transient-network"
    if "permission denied" in lower and (executable in {"gradlew", "gradle"} or "gradlew" in lower):
        return "gradle-wrapper-permission"
    if any(x in lower for x in ("could not resolve all files", "could not resolve ", "could not download",
                                "received status code 502", "received status code 503",
                                "unknownhostexception", "sockettimeoutexception")) and executable in {"gradle", "gradlew"}:
        return "gradle-dependency-network"
    if any(x in lower for x in ("daemon disappeared", "gradle daemon")) and executable in {"gradle", "gradlew"}:
        return "gradle-daemon"
    if any(x in lower for x in ("killed signal terminated program", "clang: error: unable to execute command: killed",
                                "out of memory", "oom-kill", "cannot allocate memory")):
        return "memory-pressure"
    if executable in {"make", "gmake"} and (
        "unknown argument" in lower or "unknown warning option" in lower or
        "unsupported option" in lower or "clang frontend command failed" in lower
    ):
        return "kernel-compiler-flags"
    if executable in {"make", "gmake"} and any(x in lower for x in (
        "integrated assembler", "llvm-mc: error", "unknown directive", "unsupported instruction"
    )):
        return "kernel-assembler"
    if executable in {"cmake", "ninja", "ndk-build", "make", "gmake"} and "cmakecache.txt" in lower and "different directory" in lower:
        return "stale-cmake-cache"
    if executable in {"git", "curl", "wget"} and any(x in lower for x in ("could not resolve", "connection reset", "timed out", "502 bad gateway", "503 service")):
        return "transient-network"
    if "no rule to make target" in lower or "no rule to make file" in lower:
        return "missing-build-target"
    if "fatal error:" in lower and "file not found" in lower:
        return "missing-header-or-submodule"
    if "undefined reference" in lower or "undefined symbol" in lower or "ld.lld: error:" in lower:
        return "link-or-configuration"
    if executable in {"jadx", "apktool", "apksigner", "aapt"} and ("timeout" in lower or "timed out" in lower):
        return "inspection-tool-timeout"
    return "unclassified"


def _safe_repair(command: list[str], cwd: Path | None, env: dict[str, str],
                 output: str, failure: str, attempt: int) -> tuple[list[str], dict[str, str], str] | None:
    """Return a modified retry command/environment only for low-risk repairs."""
    retry = list(command)
    updated = env.copy()
    executable = Path(str(retry[0])).name.lower() if retry else ""

    if failure == "disk-space" and attempt == 1:
        cleaned=[]
        home=Path.home().resolve()
        cache_paths=[
            home/".cache/pip",
            home/".cache/uv",
            home/".npm/_cacache",
            home/".cache/go-build",
            home/".cache/clangd",
        ]
        for cache in cache_paths:
            try:
                resolved=cache.resolve()
                if home in resolved.parents and resolved.is_dir():
                    shutil.rmtree(resolved)
                    cleaned.append(str(resolved))
            except OSError:
                continue
        sudo=shutil.which("sudo")
        apt=shutil.which("apt-get")
        if sudo and apt:
            try:
                result=subprocess.run([sudo,apt,"clean"],capture_output=True,text=True,timeout=30,check=False)
                if result.returncode==0:
                    cleaned.append("apt-package-cache")
            except (OSError,subprocess.SubprocessError):
                pass
        if cleaned:
            return retry,updated,"Reclaimed disposable package/build caches only ("+", ".join(cleaned)+"). Provider source, project dependencies recorded in manifests, build outputs and artifacts were preserved."
    if failure == "gradle-wrapper-permission" and attempt == 1 and cwd:
        wrapper = (cwd / retry[0]).resolve() if not Path(retry[0]).is_absolute() else Path(retry[0])
        if wrapper.is_file() and cwd.resolve() in wrapper.parents:
            wrapper.chmod(wrapper.stat().st_mode | 0o111)
            return retry, updated, "Restored executable permission on the project Gradle wrapper; source content was not changed."

    if failure == "gradle-dependency-network" and attempt == 1 and executable in {"gradle", "gradlew"}:
        if "--refresh-dependencies" not in retry:
            retry.append("--refresh-dependencies")
        if "--no-daemon" not in retry:
            retry.append("--no-daemon")
        return retry, updated, "Retried Gradle dependency resolution once with --refresh-dependencies and no persistent daemon."

    if failure == "gradle-daemon" and attempt == 1 and executable in {"gradle", "gradlew"}:
        if "--no-daemon" not in retry:
            retry.append("--no-daemon")
        if "--stacktrace" not in retry:
            retry.append("--stacktrace")
        return retry, updated, "Retried Gradle without a persistent daemon and with diagnostic stack traces."

    if failure == "kernel-assembler" and attempt == 1 and executable in {"make", "gmake"}:
        pinned = env.get("JARVIS_LLVM_IAS_PINNED", "false").lower() == "true"
        auto = env.get("JARVIS_TOOLCHAIN_MODE_AUTO", "false").lower() == "true"
        if auto and not pinned and updated.get("LLVM_IAS", "1") != "0":
            updated["LLVM_IAS"] = "0"
            return retry, updated, "Retried with GNU assembler because the source did not pin LLVM_IAS and the LLVM integrated assembler rejected this source."

    if failure == "kernel-compiler-flags" and attempt == 1 and executable in {"make", "gmake"}:
        auto = env.get("JARVIS_TOOLCHAIN_MODE_AUTO", "false").lower() == "true"
        cross = updated.get("CROSS_COMPILE", "aarch64-linux-gnu-")
        gcc = shutil.which(cross + "gcc")
        if auto and gcc:
            updated.pop("LLVM", None)
            updated.pop("LLVM_IAS", None)
            updated.pop("CC", None)
            updated["JARVIS_RECOVERY_TOOLCHAIN"] = "gcc-fallback"
            return retry, updated, "Retried with the installed ARM64 cross-GCC because the auto-selected LLVM compiler rejected source flags."

    if failure == "memory-pressure" and attempt == 1 and executable == "bash" and "AOSP_BUILD_JOBS" in updated:
        try:
            jobs=int(updated.get("AOSP_BUILD_JOBS","8"))
        except ValueError:
            jobs=0
        if jobs>1:
            next_jobs=max(1,jobs//2)
            updated["AOSP_BUILD_JOBS"]=str(next_jobs)
            return retry,updated,"Reduced AOSP parallel jobs from "+str(jobs)+" to "+str(next_jobs)+" after memory pressure."

    if failure == "memory-pressure" and attempt == 1 and executable in {"make", "gmake", "ndk-build", "ninja", "cmake", "gradle", "gradlew"}:
        jobs = 0
        for index, item in enumerate(retry):
            if item.startswith("-j") and item[2:].isdigit():
                jobs = int(item[2:])
                if jobs > 1:
                    retry[index] = "-j1"
                    break
            if item == "--parallel" and index+1 < len(retry) and retry[index+1].isdigit():
                jobs = int(retry[index+1])
                if jobs > 1:
                    retry[index+1] = "1"
                    break
            if item.startswith("--max-workers="):
                try: jobs = int(item.split("=",1)[1])
                except ValueError: jobs = 0
                if jobs > 1:
                    retry[index] = "--max-workers=1"
                    break
        if executable in {"gradle","gradlew"} and jobs == 0:
            retry.append("--max-workers=1")
            jobs = 2
        if executable in {"ninja","ndk-build"} and jobs == 0:
            retry.extend(["-j1"])
            jobs = 2
        if jobs > 1:
            return retry, updated, "Reduced parallel build concurrency to one after an out-of-memory diagnostic."

    if failure == "stale-cmake-cache" and attempt == 1 and executable == "cmake":
        try:
            build_index = retry.index("-B") + 1
            build_dir = Path(retry[build_index]).resolve()
            if cwd and cwd.resolve() in build_dir.parents and (build_dir / "CMakeCache.txt").is_file():
                shutil.rmtree(build_dir)
                return retry, updated, "Removed only the generated CMake build directory after a source-path cache mismatch."
        except (ValueError, IndexError, OSError):
            return None

    if failure == "transient-network" and attempt <= 2:
        return retry, updated, "Retried a transient network failure without changing source revisions or credentials."
    return None


def run_recoverable(command: Sequence[str], cwd: str | Path | None = None,
                    env: dict[str, str] | None = None, log: str | Path | None = None,
                    check: bool = True, context: str = "build-stage",
                    report_path: str | Path | None = None,
                    retries: int = 2) -> subprocess.CompletedProcess:
    command = list(map(str, command))
    workdir = Path(cwd).resolve() if cwd else None
    current_env = (env or os.environ).copy()
    log_path = Path(log) if log else None
    report_file = Path(report_path) if report_path else (log_path.parent / "recovery-report.json" if log_path else None)
    report: dict[str, Any] = {"schema_version":1,"stage":context,"status":"running","attempts":0,"events":[]}
    if report_file and report_file.is_file():
        try:
            prior = json.loads(report_file.read_text(encoding="utf-8"))
            if isinstance(prior,dict) and isinstance(prior.get("events"),list):
                report["events"].extend(prior["events"])
                report["previous_stage_status"] = prior.get("status","unknown")
        except (OSError,json.JSONDecodeError):
            report["previous_report_warning"] = "An earlier report could not be parsed and was preserved only in the build log."
    attempt = 0
    last_result: subprocess.CompletedProcess | None = None
    while attempt <= max(0, retries):
        attempt += 1
        report["attempts"] = attempt
        _append_log(log_path, "\n[JARVIS RECOVERY] " + context + " attempt " + str(attempt) + "/" + str(max(0,retries)+1) + "\n$ " + " ".join(command) + "\n")
        log_stream = None
        try:
            if log_path:
                log_path.parent.mkdir(parents=True,exist_ok=True)
                log_stream = log_path.open("a",encoding="utf-8",errors="replace")
            process = subprocess.Popen(
                command, cwd=workdir, env=current_env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                bufsize=1
            )
            assert process.stdout is not None
            tail_bytes = 0
            tail: list[str] = []
            for line in process.stdout:
                print(line, end="", flush=True)
                if log_stream:
                    log_stream.write(line)
                if len(line) > 120000:
                    line = line[-120000:]
                tail.append(line)
                tail_bytes += len(line)
                while tail_bytes > 180000 and tail:
                    tail_bytes -= len(tail.pop(0))
            code = process.wait()
            if log_stream:
                log_stream.flush()
            captured = "".join(tail)
            last_result = subprocess.CompletedProcess(command, code, stdout=captured)
        except OSError as exc:
            captured = str(exc)
            last_result = subprocess.CompletedProcess(command, 127, stdout=captured)
        finally:
            if log_stream:
                log_stream.close()
        if last_result.returncode == 0:
            _record(report, context, attempt, "passed", "Command completed successfully.", command, captured)
            report["status"] = "recovered" if attempt > 1 else "passed"
            report["final_command"] = command
            report["final_returncode"] = 0
            if report_file:
                report_file.parent.mkdir(parents=True,exist_ok=True)
                report_file.write_text(json.dumps(report,indent=2),encoding="utf-8")
            if isinstance(env,dict):
                env.clear()
                env.update(current_env)
            last_result.recovery_report = report
            last_result.recovery_environment = current_env
            return last_result

        failure = classify_failure(command, captured, current_env, context)
        repair = _safe_repair(command, workdir, current_env, captured, failure, attempt)
        if repair and attempt <= retries:
            command, current_env, action = repair
            _record(report, context, attempt, "repair-applied", action, command, captured)
            _append_log(log_path, "[JARVIS RECOVERY] Classification: " + failure + "\n[JARVIS RECOVERY] Action: " + action + "\n")
            if failure == "transient-network":
                time.sleep(min(4, attempt * 2))
            continue
        _record(report, context, attempt, "failed", failure + ": no further safe automatic repair is available.", command, captured)
        report["status"] = "failed"
        report["failure_class"] = failure
        report["diagnosis"] = failure.replace("-", " ")
        report["final_command"] = command
        report["final_returncode"] = last_result.returncode
        if report_file:
            report_file.parent.mkdir(parents=True,exist_ok=True)
            report_file.write_text(json.dumps(report,indent=2),encoding="utf-8")
        if isinstance(env,dict):
            env.clear()
            env.update(current_env)
        last_result.recovery_report = report
        last_result.recovery_environment = current_env
        if check:
            raise RuntimeError(
                "Stage failed after " + str(attempt) + " attempt(s). Recovery diagnosis: " +
                report["diagnosis"] + ". No safe automatic repair remains.\n" + captured[-12000:]
            )
        return last_result
    assert last_result is not None
    return last_result


def validate_artifacts(task: str, output_root: str | Path) -> dict:
    root = Path(output_root).resolve()
    findings: list[dict] = []
    checked = 0
    skipped_empty_diagnostics: list[str] = []
    artifacts = [p for p in root.rglob("*") if p.is_file()]
    for item in artifacts:
        if item.stat().st_size == 0:
            # Inspect-only runs intentionally create an empty build.log because
            # no compiler command was started. Empty diagnostic logs are not
            # distributable artifacts; all other zero-byte files remain errors.
            if item.suffix.lower() == ".log":
                skipped_empty_diagnostics.append(str(item.relative_to(root)))
                continue
            findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"empty-artifact"})
            continue
        checked += 1
        if item.suffix.lower() == ".zip":
            try:
                import zipfile
                with zipfile.ZipFile(item) as archive:
                    bad = archive.testzip()
                    if bad:
                        findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"zip-crc-failure","entry":bad})
            except Exception as exc:
                findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"invalid-zip","detail":str(exc)[:300]})
        if task == "android-app" and item.suffix.lower() == ".apk":
            try:
                import zipfile
                with zipfile.ZipFile(item) as archive:
                    names=set(archive.namelist())
                    if "AndroidManifest.xml" not in names:
                        findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"apk-manifest-missing"})
                    if not any(re.fullmatch(r"classes\d*\.dex",Path(name).name) for name in names):
                        findings.append({"severity":"warning","file":str(item.relative_to(root)),"issue":"apk-dex-missing"})
            except Exception as exc:
                findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"apk-unreadable","detail":str(exc)[:300]})
        if task == "module-zip" and item.name == "module-install.zip":
            try:
                import zipfile
                with zipfile.ZipFile(item) as archive:
                    if not any(Path(name).name=="module.prop" for name in archive.namelist()):
                        findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"module-prop-missing-from-package"})
            except Exception:
                pass
        if task == "kpm" and item.name.endswith(".kpm") and item.stat().st_size < 16:
            findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"kpm-output-too-small"})
        if task == "zygisk" and item.suffix.lower() == ".so":
            try:
                data=item.read_bytes()[:20]
                if len(data)<20 or data[:4]!=b"\x7fELF":
                    findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"invalid-elf-shared-library"})
                else:
                    # Android ABIs intentionally span ELF32 and ELF64.
                    # Match the class and e_machine against the ABI directory/name
                    # rather than requiring ELF64 for every Zygisk library.
                    expected={
                        "arm64-v8a":{"class":2,"machine":183},
                        "armeabi-v7a":{"class":1,"machine":40},
                        "x86":{"class":1,"machine":3},
                        "x86_64":{"class":2,"machine":62},
                    }
                    abi=next((part for part in item.parts if part in expected),item.stem)
                    spec=expected.get(abi)
                    if spec and data[4]!=spec["class"]:
                        findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"abi-elf-class-mismatch",
                                         "abi":abi,"expected":spec["class"],"actual":data[4]})
                    elif spec:
                        machine=int.from_bytes(data[18:20],"little")
                        if machine!=spec["machine"]:
                            findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"abi-machine-mismatch",
                                             "expected":spec["machine"],"actual":machine})
            except OSError as exc:
                findings.append({"severity":"error","file":str(item.relative_to(root)),"issue":"shared-library-unreadable","detail":str(exc)[:300]})
    result={"task":task,"artifact_count":len(artifacts),"artifacts_checked":checked,
            "skipped_empty_diagnostic_logs":skipped_empty_diagnostics,"findings":findings,
            "status":"passed" if not any(x["severity"]=="error" for x in findings) else "failed"}
    result["manifest"] = [
        {"path":str(p.relative_to(root)),"size":p.stat().st_size,
         "sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
        for p in artifacts if p.stat().st_size>0
    ]
    return result


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument("--log",default="")
    parser.add_argument("--report",default="")
    parser.add_argument("--context",default="workflow-stage")
    parser.add_argument("--retries",type=int,default=2)
    parser.add_argument("command",nargs=argparse.REMAINDER)
    args=parser.parse_args()
    command=args.command[1:] if args.command and args.command[0]=="--" else args.command
    if not command:
        parser.error("Provide a command after --.")
    try:
        result=run_recoverable(command,log=args.log or None,report_path=args.report or None,
                               context=args.context,retries=args.retries)
        raise SystemExit(result.returncode)
    except RuntimeError as exc:
        print("JARVIS RECOVERY STOPPED:",exc,file=sys.stderr)
        raise SystemExit(1)


if __name__=="__main__":
    main()
