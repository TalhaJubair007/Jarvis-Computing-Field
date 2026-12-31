#!/usr/bin/env python3
"""Fetch the Android clang that built the ROM's own kernel.

Drivers inside a ROM load only when the kernel exports symbols with the CRCs they
were built against, and some of those depend on the compiler. The revision is
read from the ROM kernel, so it follows every ROM upgrade.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ANDROID_CLANG = "https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86"
# Google keeps current releases on these branches. Other toolchain branches are tried after.
PREFERRED_BRANCHES = ["main-kernel", "main"]


def rom_compiler_revision(report: dict) -> str:
    """Return the newest Android clang revision (like r596125) named by the ROM's kernels."""
    found = [str(item.get("compiler_revision") or "") for item in report.get("kernel_candidates", [])]
    found = [name for name in found if re.fullmatch(r"r\d+[a-z]?", name)]
    return max(found, key=lambda name: (int(re.search(r"\d+", name).group()), name), default="")


def git(*words: str) -> str:
    return subprocess.run(["git", *words], check=True, capture_output=True, text=True).stdout


def fetch_android_clang(revision: str, dest: Path, remote: str = ANDROID_CLANG) -> Path:
    """Download only the clang-<revision> folder from Google's prebuilts and return it."""
    folder = "clang-" + revision
    dest.mkdir(parents=True, exist_ok=True)
    git("init", "-q", str(dest))
    git("-C", str(dest), "remote", "add", "origin", remote)
    listed = [line.split("refs/heads/", 1)[1]
              for line in git("ls-remote", "--heads", remote).splitlines() if "refs/heads/" in line]
    branches = [name for name in PREFERRED_BRANCHES if name in listed]
    branches += sorted((name for name in listed if name not in branches and re.search("llvm|clang|kernel", name)),
                       reverse=True)
    for branch in branches:
        git("-C", str(dest), "fetch", "-q", "--depth=1", "--filter=blob:none", "origin", "refs/heads/" + branch)
        if not git("-C", str(dest), "ls-tree", "--name-only", "FETCH_HEAD", folder).strip():
            continue
        print("Found " + folder + " on Google's " + branch + " branch; downloading it.", flush=True)
        git("-C", str(dest), "sparse-checkout", "set", folder)
        git("-C", str(dest), "checkout", "-q", "--detach", "FETCH_HEAD")
        return dest / folder
    raise RuntimeError(folder + " was not found on these branches: " + ", ".join(branches))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, help="rom-dissection-report.json, if a ROM was read.")
    parser.add_argument("--dest", required=True)
    parser.add_argument("--remote", default=ANDROID_CLANG)
    args = parser.parse_args()
    report_file = Path(args.report)
    report = json.loads(report_file.read_text(encoding="utf-8")) if report_file.is_file() else {}
    revision = rom_compiler_revision(report)
    if not revision:
        print("No Android clang revision was read from a ROM kernel; using the system compiler.")
        return 0
    print("The ROM's kernel was built with Android clang " + revision + ".", flush=True)
    clang = fetch_android_clang(revision, Path(args.dest).resolve(), args.remote)
    version = subprocess.run([str(clang / "bin/clang"), "--version"], check=True,
                             capture_output=True, text=True).stdout.splitlines()[0]
    print("Using " + version)
    for variable, line in (("GITHUB_PATH", str(clang / "bin")), ("GITHUB_ENV", "JARVIS_CLANG_DIR=" + str(clang))):
        if os.environ.get(variable):
            with open(os.environ[variable], "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or ""
        print("ERROR: The ROM's compiler could not be set up, so nothing was built: "
              + str(error) + " " + detail[-1000:], file=sys.stderr)
        raise SystemExit(1)
