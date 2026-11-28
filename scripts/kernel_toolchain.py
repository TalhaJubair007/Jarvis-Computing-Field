#!/usr/bin/env python3
"""Select a source-compatible ARM64 kernel toolchain without executing vendor scripts.

The resolver prefers a kernel tree's declared CLANG_PREBUILT_BIN/build.config,
then a bundled Android Clang toolchain, then the runner's Clang. GCC is selected
only when requested or explicitly declared by a source build config.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

SKIP_DIRS = {".git", ".repo", ".gradle", ".cache", "out", "build", "node_modules"}
CONFIG_KEYS = {
    "CLANG_PREBUILT_BIN", "CLANG_VERSION", "CROSS_COMPILE",
    "CROSS_COMPILE_ARM32", "CLANG_TRIPLE", "LLVM", "LLVM_IAS", "CC"
}


def _roots(source_root: Path, kbuild_root: Path) -> list[Path]:
    result = []
    for path in (source_root, kbuild_root, *list(source_root.parents)[:2]):
        path = path.resolve()
        if path.is_dir() and path not in result:
            result.append(path)
    return result


def read_build_config(source_root: Path, kbuild_root: Path) -> tuple[dict, list[str]]:
    values: dict[str, str] = {}
    seen: list[str] = []
    candidates: list[Path] = []
    for root in _roots(source_root, kbuild_root):
        candidates.extend(sorted(root.glob("build.config*")))
    for path in candidates:
        if not path.is_file() or path.stat().st_size > 512_000:
            continue
        seen.append(str(path))
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = re.match(r"^\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
            if not match or match.group(1) not in CONFIG_KEYS:
                continue
            key, value = match.group(1), match.group(2)
            if value.startswith(("'", '"')) and len(value) >= 2 and value[-1] == value[0]:
                value = value[1:-1]
            values[key] = value.strip()
    return values, seen


def _expand_config_path(raw: str, source_root: Path, kbuild_root: Path, config_files: list[str]) -> list[Path]:
    if not raw:
        return []
    value = raw.strip().strip("\"'")
    value = value.replace("\u0024{ROOT_DIR}", str(source_root)).replace("$ROOT_DIR", str(source_root))
    value = value.replace("\u0024{KERNEL_DIR}", str(kbuild_root)).replace("$KERNEL_DIR", str(kbuild_root))
    path = Path(os.path.expanduser(value))
    bases = [Path("/")] if path.is_absolute() else [source_root, kbuild_root]
    for config in config_files:
        bases.insert(0, Path(config).parent)
    found = []
    for base in bases:
        candidate = path if path.is_absolute() else base / path
        for option in (candidate, candidate / "bin"):
            if option.is_dir() and option not in found:
                found.append(option)
    return found


def _clang_in(directory: Path) -> Path | None:
    direct = directory / "clang"
    lld = directory / "ld.lld"
    if direct.is_file() and lld.exists():
        return direct.resolve()
    return None


def find_bundled_clang(source_root: Path, kbuild_root: Path, config_values: dict, config_files: list[str]) -> tuple[Path | None, str]:
    hinted = _expand_config_path(config_values.get("CLANG_PREBUILT_BIN", ""), source_root, kbuild_root, config_files)
    for directory in hinted:
        compiler = _clang_in(directory)
        if compiler:
            return compiler, "build.config:CLANG_PREBUILT_BIN"

    conventional = []
    for root in _roots(source_root, kbuild_root):
        conventional.extend([
            root / "prebuilts/clang/host/linux-x86/bin",
            root / "prebuilts/clang/host/linux-x86_64/bin",
            root / "toolchain/llvm/prebuilt/linux-x86_64/bin",
            root / "clang/bin",
        ])
    for directory in conventional:
        compiler = _clang_in(directory)
        if compiler:
            return compiler, "bundled-android-toolchain"

    candidates: list[Path] = []
    visited: set[Path] = set()
    for root in _roots(source_root, kbuild_root):
        for base, dirs, files in os.walk(root):
            current = Path(base)
            depth = len(current.relative_to(root).parts)
            dirs[:] = [name for name in dirs if name not in SKIP_DIRS and depth < 8]
            if "clang" in files and "ld.lld" in files:
                path = current / "clang"
                if path not in visited:
                    candidates.append(path)
                    visited.add(path)
    if candidates:
        candidates.sort(
            key=lambda path: (
                len(re.findall(r"\d+", str(path))),
                [int(n) for n in re.findall(r"\d+", str(path))],
                str(path)
            ),
            reverse=True
        )
        return candidates[0].resolve(), "bundled-versioned-android-toolchain"
    return None, ""


def _probe(command: list[str]) -> tuple[bool, str]:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
        output = (result.stdout or "") + (result.stderr or "")
        return result.returncode == 0, output.strip()[:1600]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def resolve_kernel_toolchain(source_root: Path, kbuild_root: Path, mode: str = "auto",
                             compiler_version: str = "", llvm_ias: str = "auto",
                             cross_compile: str = "") -> dict:
    source_root = source_root.resolve()
    kbuild_root = kbuild_root.resolve()
    if mode not in {"auto", "llvm", "gcc"}:
        raise ValueError("Kernel toolchain must be auto, llvm or gcc.")
    config, config_files = read_build_config(source_root, kbuild_root)
    requested_version = str(compiler_version or config.get("CLANG_VERSION","")).strip()
    if llvm_ias not in {"auto","true","false"}:
        raise ValueError("LLVM_IAS preference must be auto, true or false.")
    bundled, bundled_source = find_bundled_clang(source_root, kbuild_root, config, config_files)
    declared_gcc = config.get("LLVM", "").lower() in {"0", "false", "no"} or config.get("CC", "").endswith("gcc")
    system_clang = shutil.which("clang")
    selected_mode = mode
    if selected_mode == "auto":
        if declared_gcc and not bundled:
            selected_mode = "gcc"
        elif bundled or system_clang:
            selected_mode = "llvm"
        else:
            selected_mode = "gcc"

    requested_cross_compile=str(cross_compile or "").strip()
    if requested_cross_compile and not re.fullmatch(r"[A-Za-z0-9_./+-]{1,180}",requested_cross_compile):
        raise ValueError("Guided CROSS_COMPILE must be a compiler prefix using letters, numbers, slash, dot, underscore, plus or hyphen.")
    environment = {
        "ARCH": "arm64",
        "SUBARCH": "arm64",
        "CROSS_COMPILE": requested_cross_compile or config.get("CROSS_COMPILE") or "aarch64-linux-gnu-",
        "CROSS_COMPILE_ARM32": config.get("CROSS_COMPILE_ARM32") or "arm-linux-gnueabihf-",
    }
    report = {
        "requested_mode": mode,
        "requested_compiler_version": requested_version or "source-compatible-auto",
        "requested_llvm_ias": llvm_ias,
        "selected_mode": selected_mode,
        "guided_cross_compile": requested_cross_compile or "",
        "cross_compile_source": "guided-override" if requested_cross_compile else ("build.config" if config.get("CROSS_COMPILE") else "default"),
        "source_build_configs": config_files,
        "source_config_values": {key: value for key, value in config.items() if key in CONFIG_KEYS},
        "compiler_path": "",
        "compiler_version": "",
        "toolchain_source": "",
        "warnings": [],
        "environment": {},
    }

    if selected_mode == "llvm":
        compiler = bundled
        origin = bundled_source
        if compiler is None and system_clang:
            compiler = Path(system_clang).resolve()
            origin = "runner-clang"
        if compiler is None:
            raise RuntimeError("LLVM was requested, but no usable Clang/LLD pair exists in the source or on the runner.")
        bin_dir = compiler.parent
        ok, version = _probe([str(compiler), "--version"])
        if not ok:
            raise RuntimeError("The selected kernel Clang compiler could not run: " + version)
        if requested_version:
            version_numbers = re.findall(r"\d+(?:\.\d+){0,2}", version)
            path_version = " ".join(re.findall(r"\d+(?:\.\d+){0,2}", str(compiler.parent)))
            if requested_version not in version and requested_version not in path_version:
                raise RuntimeError(
                    "The selected source-compatible Clang is " + (version_numbers[0] if version_numbers else version[:120]) +
                    ", but the requested compiler version is " + requested_version +
                    ". Jarvis will not silently substitute another compiler. Select Auto or provide a matching bundled/compiler source."
                )
        report.update({"compiler_path": str(compiler), "compiler_version": version, "toolchain_source": origin})
        if origin == "runner-clang":
            environment["LLVM"] = "1"
        else:
            environment["LLVM"] = str(bin_dir) + "/"
            environment["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
        environment["LLVM_IAS"] = config.get("LLVM_IAS", "1") if llvm_ias == "auto" else ("1" if llvm_ias == "true" else "0")
        environment["CLANG_TRIPLE"] = config.get("CLANG_TRIPLE", "aarch64-linux-gnu-")
        if config.get("CC"):
            report["warnings"].append("build.config declares CC=" + config["CC"] + "; confirm it matches the selected LLVM toolchain.")
    else:
        cross = environment["CROSS_COMPILE"]
        gcc = shutil.which(cross + "gcc")
        if not gcc:
            raise RuntimeError("GCC mode was selected, but " + cross + "gcc was not found. Install the matching cross-compiler or select LLVM.")
        ok, version = _probe([gcc, "--version"])
        if not ok:
            raise RuntimeError("The selected ARM64 cross-GCC could not run: " + version)
        environment["CC"] = gcc
        report.update({"compiler_path": gcc, "compiler_version": version, "toolchain_source": "runner-or-source-cross-gcc"})
        if config.get("LLVM_IAS"):
            report["warnings"].append("The source build config declares LLVM_IAS but GCC mode was selected; the GCC path will not use LLVM's integrated assembler.")

    report["environment"] = environment
    return {"environment": environment, "report": report}


def diagnose_failure(log_path: Path) -> str:
    try:
        content = log_path.read_text(encoding="utf-8", errors="replace")[-120_000:]
    except OSError:
        return "Compiler diagnosis unavailable: the build log could not be read."
    lower = content.lower()
    if not content.strip():
        return "No compiler output was captured. Check whether the build step started and whether the source/configuration stage failed first."
    if re.search(r"(clang|gcc|ld\.lld|llvm-[a-z]+): (fatal )?error:.*(not found|no such file)|command not found", lower):
        return "Toolchain executable missing. Use the source-provided CLANG_PREBUILT_BIN/build.config or install the matching LLVM/GCC cross-toolchain."
    if "unknown argument" in lower or "unknown warning option" in lower or "unsupported option" in lower:
        return "Compiler flag/version mismatch is likely. Compare the selected compiler version with the kernel's build.config and use that source-pinned toolchain rather than the runner default."
    if "llvm error:" in lower or "clang frontend command failed" in lower:
        return "Clang/LLVM crashed or rejected this translation unit. Check the Clang revision required by the source build config and the last compiler invocation in this log."
    if "unrecognized option" in lower and ("as:" in lower or "assembler" in lower):
        return "Assembler mismatch is likely. Verify LLVM_IAS versus the kernel's supported GNU assembler and use the matching source toolchain."
    if "no rule to make target" in lower or "no rule to make file" in lower:
        return "This is probably a missing source/submodule/target path rather than a compiler-version problem. Check submodules and the selected defconfig/build target."
    if "fatal error:" in lower and "file not found" in lower:
        return "A required header or generated include is missing. Check the source archive/submodules and run the kernel's documented preparation steps."
    if "undefined reference" in lower or "undefined symbol" in lower or "ld.lld: error:" in lower:
        return "Link stage failed. Inspect the first undefined symbol and compare kernel config, LTO/CFI settings, module ABI and manager/SUSFS compatibility patches."
    if "error:" in lower or "error " in lower:
        return "Build errors were found, but the log does not match a safe automatic correction. Review the first error (not only the final make error) and use the exact source build recipe."
    return "The build stopped without a recognizable compiler diagnostic. Check the first failing command and its exit status in build.log."


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", default="")
    parser.add_argument("--kbuild-root", default="")
    parser.add_argument("--mode", choices=["auto", "llvm", "gcc"], default="auto")
    parser.add_argument("--compiler-version", default="")
    parser.add_argument("--llvm-ias", choices=["auto","true","false"], default="auto")
    parser.add_argument("--github-env", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--diagnose-log", default="")
    args = parser.parse_args()
    if args.diagnose_log:
        print(diagnose_failure(Path(args.diagnose_log)))
        return
    if not args.source_root or not args.kbuild_root:
        parser.error("--source-root and --kbuild-root are required unless --diagnose-log is used")
    result = resolve_kernel_toolchain(
        Path(args.source_root), Path(args.kbuild_root), args.mode,
        args.compiler_version, args.llvm_ias
    )
    if args.github_env:
        with Path(args.github_env).open("a", encoding="utf-8") as output:
            for key, value in result["environment"].items():
                if "\n" in str(value) or "\r" in str(value):
                    raise SystemExit("Refusing a newline in a toolchain environment value.")
                output.write(f"{key}={value}\n")
            output.write("JARVIS_TOOLCHAIN_MODE_AUTO=" + ("true" if args.mode == "auto" else "false") + "\n")
            pinned_ias = result["report"].get("source_config_values", {}).get("LLVM_IAS") not in (None, "")
            output.write("JARVIS_LLVM_IAS_PINNED=" + ("true" if pinned_ias else "false") + "\n")
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(result["report"], indent=2), encoding="utf-8")
    print(json.dumps(result["report"], indent=2))


if __name__ == "__main__":
    main()
