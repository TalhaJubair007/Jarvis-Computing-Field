#!/usr/bin/env python3
"""Inspect and adapt an Android kernel tree to a requested build brief.

The only currently automated source modification is SUSFS support through a
pinned KernelSU-Next SUSFS branch. It is applied only when the source does not
already provide a compatible KSU/SUSFS integration. Existing KSU trees are
never overwritten.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys
from pathlib import Path

SKIP_DIRS = {".git", ".gradle", ".idea", "node_modules", "out", "build", ".repo", ".cache"}
KSU_REPO = "https://github.com/pershoot/KernelSU-Next.git"
KSU_BRANCH = "dev-susfs"
KSU_COMMIT = "479bc73f31564acf0941c25f6159e4194321a1bf"

def die(message: str) -> None:
    raise SystemExit("KERNEL ADAPTATION ERROR: " + message)

def read_small(path: Path, limit: int = 1_000_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""

def parse_version(root: Path) -> str:
    text = read_small(root / "Makefile", 256_000)
    values = {}
    for key in ("VERSION", "PATCHLEVEL", "SUBLEVEL", "EXTRAVERSION"):
        match = re.search(r"(?m)^" + key + r"\s*=\s*(.*?)\s*$", text)
        if match:
            values[key] = match.group(1)
    if "VERSION" not in values or "PATCHLEVEL" not in values:
        return ""
    version = values["VERSION"] + "." + values["PATCHLEVEL"]
    if values.get("SUBLEVEL", "").isdigit():
        version += "." + values["SUBLEVEL"]
    return version

def config_directories(root: Path) -> list[Path]:
    candidates = [
        root / "arch/arm64/configs",
        root / "common/arch/arm64/configs",
        root / "aosp/arch/arm64/configs",
        root / "kernel/arch/arm64/configs",
    ]
    return [p for p in candidates if p.is_dir()]

def is_kernel_root(path: Path) -> bool:
    if not (path / "Makefile").is_file() or not parse_version(path):
        return False
    return (
        any(p.is_dir() for p in config_directories(path))
        or ((path / "drivers/Kconfig").is_file() and (path / "init/Kconfig").is_file())
        or (path / "tools/bazel").is_file() and (path / "WORKSPACE").exists()
    )

def discover_kernel_root(source: Path) -> Path:
    candidates = []
    for base, dirs, _ in os.walk(source):
        rel = Path(base).relative_to(source)
        if len(rel.parts) > 6:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        path = Path(base)
        if is_kernel_root(path):
            configs = config_directories(path)
            score = 10 + (6 if configs else 0) + (3 if (path / "drivers/Kconfig").is_file() else 0)
            if path == source:
                score += 2
            candidates.append((score, -len(rel.parts), path))
    if not candidates:
        die("The supplied source does not contain a recognizable Linux kernel tree. A ROM ZIP, boot.img, recovery.img, Image or AnyKernel ZIP is not kernel source; send the matching kernel Git repository or source archive.")
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best = candidates[0]
    tied = [item[2] for item in candidates if item[:2] == best[:2]]
    if len(tied) > 1:
        die("More than one kernel source root was detected: " + ", ".join(str(p.relative_to(source)) for p in tied) + ". The builder will not modify an arbitrary tree.")
    return best[2]

def discover_android_base(root: Path, brief: str) -> str:
    markers = set()
    paths = []
    for pattern in ("build.config*", "README*", "manifest.xml", "AndroidProducts.mk", "Makefile"):
        paths.extend(root.glob(pattern))
        paths.extend(root.glob("common/" + pattern))
    for path in paths[:100]:
        text = read_small(path, 256_000)
        for match in re.finditer(r"(?i)(android(?:version)?[\s_:=/-]*)(1[2-7])(?:[\s._/-]+6[.]6)?", text):
            markers.add("android" + match.group(2))
    for match in re.finditer(r"(?i)\bandroid[\s_-]*(1[2-7])\b", brief):
        markers.add("android" + match.group(1))
    if len(markers) == 1:
        return next(iter(markers))
    return ""

def find_kernelsu(root: Path) -> dict:
    candidates = [
        root / "drivers/kernelsu",
        root / "common/drivers/kernelsu",
        root / "KernelSU-Next/kernel",
        root / "KernelSU/kernel",
        root / "KernelSU-Next",
        root / "KernelSU",
    ]
    for candidate in candidates:
        if not candidate.exists():
            continue
        real = candidate.resolve()
        kconfig = real / "Kconfig" if (real / "Kconfig").is_file() else real / "kernel/Kconfig"
        if not kconfig.is_file():
            continue
        text = read_small(kconfig)
        has_susfs = bool(re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", text))
        return {
            "path": str(real),
            "kconfig": str(kconfig),
            "has_susfs": has_susfs,
            "variant": "KernelSU-Next" if "Next" in str(real) else "KernelSU/other",
            "config_symbols": sorted(set(re.findall(r"(?m)^\s*config\s+(KSU_SUSFS[A-Z0-9_]*)\s*$", text))),
        }
    return {"path": "", "kconfig": "", "has_susfs": False, "variant": "none", "config_symbols": []}

def driver_directory(root: Path) -> Path:
    for p in (root / "common/drivers", root / "aosp/drivers", root / "drivers"):
        if (p / "Makefile").is_file() and (p / "Kconfig").is_file():
            return p
    die("Kernel source has no usable drivers/Makefile and drivers/Kconfig pair. SUSFS/KernelSU cannot be integrated safely.")

def wire_kernelsu(root: Path, ksu_checkout: Path) -> dict:
    drivers = driver_directory(root)
    link = drivers / "kernelsu"
    target = ksu_checkout / "kernel"
    if not (target / "Kconfig").is_file() or not (target / "Makefile").is_file():
        die("The pinned KernelSU-Next SUSFS checkout is missing kernel/Kconfig or kernel/Makefile.")
    if link.exists() or link.is_symlink():
        existing = link.resolve()
        if existing == target.resolve():
            pass
        else:
            die("A drivers/kernelsu integration already exists at " + str(link) + ". It was not replaced; inspect the existing root implementation first.")
    else:
        rel = os.path.relpath(target, drivers)
        link.symlink_to(rel, target_is_directory=True)

    makefile = drivers / "Makefile"
    make_text = read_small(makefile)
    rule = re.compile(r"(?m)^\s*obj-\$\(CONFIG_KSU\)\s*\+=\s*kernelsu/?\s*$")
    if not rule.search(make_text):
        if re.search(r"(?m)^\s*obj-\$\(CONFIG_[A-Z0-9_]+\)\s*\+=\s*kernelsu/?\s*$", make_text):
            die("drivers/Makefile already wires a different KernelSU config to kernelsu/. Refusing to rewrite a vendor build rule.")
        with makefile.open("a", encoding="utf-8") as f:
            f.write("\nobj-$(CONFIG_KSU) += kernelsu/\n")

    kconfig = drivers / "Kconfig"
    kconfig_text = read_small(kconfig)
    source_line = 'source "drivers/kernelsu/Kconfig"'
    if source_line not in kconfig_text:
        end = kconfig_text.rfind("endmenu")
        if end >= 0:
            kconfig_text = kconfig_text[:end] + source_line + "\n\n" + kconfig_text[end:]
        else:
            kconfig_text += "\n" + source_line + "\n"
        kconfig.write_text(kconfig_text, encoding="utf-8")

    verify = read_small(link / "Kconfig")
    if not re.search(r"(?m)^\s*config\s+KSU\s*$", verify) or not re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", verify):
        die("KernelSU wiring completed, but KSU/KSU_SUSFS Kconfig symbols are not present.")
    return {"drivers_directory": str(drivers), "symlink": str(link), "target": str(target.resolve())}

def clone_pinned_ksu(root: Path) -> tuple[Path, dict]:
    checkout = root / "KernelSU-Next"
    if checkout.exists():
        existing = find_kernelsu(root)
        if existing["has_susfs"]:
            return Path(existing["path"]).parents[0], {
                "reused": True, "path": existing["path"], "branch": KSU_BRANCH,
                "commit": "", "variant": existing["variant"]
            }
        die("A KernelSU tree already exists but does not declare CONFIG_KSU_SUSFS. Jarvis will not overwrite or stack another KernelSU root on top of it. Select a SUSFS-capable KSU branch/source tree first.")
    result = subprocess.run(
        ["git", "clone", "--filter=blob:none", "--no-checkout", KSU_REPO, str(checkout)],
        capture_output=True, text=True, timeout=180
    )
    if result.returncode:
        die("Could not fetch the SUSFS-enabled KernelSU-Next foundation: " + (result.stderr or result.stdout)[-1400:])
    fetch = subprocess.run(
        ["git", "-C", str(checkout), "fetch", "--depth=1", "origin", KSU_COMMIT],
        capture_output=True, text=True, timeout=180
    )
    if fetch.returncode:
        die("Could not fetch pinned KernelSU-Next SUSFS commit " + KSU_COMMIT + ": " + (fetch.stderr or fetch.stdout)[-1200:])
    checkout_result = subprocess.run(
        ["git", "-C", str(checkout), "checkout", "--detach", KSU_COMMIT],
        capture_output=True, text=True, timeout=60
    )
    if checkout_result.returncode:
        die("Could not check out pinned KernelSU-Next SUSFS commit: " + checkout_result.stderr[-1200:])
    actual = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True
    ).stdout.strip()
    if actual != KSU_COMMIT:
        die("KernelSU-Next checkout does not match the pinned commit; refusing to integrate it.")
    return checkout, {"reused": False, "path": str(checkout / "kernel"), "branch": KSU_BRANCH, "commit": actual, "variant": "KernelSU-Next (SUSFS branch)"}

def adaptation_plan(source: Path, brief: str, device: str, requested_version: str) -> dict:
    root = discover_kernel_root(source)
    version = parse_version(root)
    configs = config_directories(root)
    android_base = discover_android_base(root, brief)
    susfs_requested = bool(re.search(r"(?i)\bsus[\s_-]*fs\b|\bsusfs\b", brief))
    ksu = find_kernelsu(root)
    return {
        "source_root": str(root),
        "source_root_relative": str(root.relative_to(source)),
        "kernel_version_detected": version,
        "kernel_version_requested": requested_version or "",
        "kernel_version_match": not requested_version or version == requested_version or version.startswith(requested_version.rsplit(".", 1)[0]),
        "android_base_detected": android_base,
        "device_hint": device,
        "build_system": "kbuild" if configs else "kleaf",
        "arm64_config_directories": [str(p.relative_to(root)) for p in configs],
        "requested_features": {"susfs": susfs_requested},
        "kernelsu": ksu,
    }

def apply_susfs(root: Path) -> dict:
    current = find_kernelsu(root)
    if current["has_susfs"]:
        return {
            "status": "already-integrated",
            "variant": current["variant"],
            "path": current["path"],
            "config_symbols": current["config_symbols"],
            "message": "Existing KernelSU tree already declares CONFIG_KSU_SUSFS; no duplicate source was added."
        }

    checkout, ksu_meta = clone_pinned_ksu(root)
    wiring = wire_kernelsu(root, checkout)
    current = find_kernelsu(root)
    if not current["has_susfs"]:
        die("KernelSU-Next was wired into the kernel tree, but CONFIG_KSU_SUSFS could not be verified.")
    return {
        "status": "integrated",
        "variant": "KernelSU-Next dev-susfs",
        "repository": KSU_REPO,
        "branch": KSU_BRANCH,
        "commit": ksu_meta.get("commit", ""),
        "path": str(checkout / "kernel"),
        "config_symbols": current["config_symbols"],
        "wiring": wiring,
        "message": "SUSFS-capable KernelSU-Next source is integrated. The kernel build will enable CONFIG_KSU and CONFIG_KSU_SUSFS in the generated .config and verify the final values."
    }

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--brief", default="")
    parser.add_argument("--device", default="")
    parser.add_argument("--kernel-version", default="")
    parser.add_argument("--output", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    source = Path(args.source).resolve()
    out = Path(args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    report = {"tool": "Jarvis Kernel Adaptation", "version": "1.0", "requested_brief": args.brief[:4000]}
    plan = adaptation_plan(source, args.brief, args.device, args.kernel_version)
    report["inspection"] = plan
    report["changes"] = []
    if plan["requested_features"]["susfs"]:
        if args.apply:
            change = apply_susfs(Path(plan["source_root"]))
            report["changes"].append(change)
        else:
            report["changes"].append({
                "status": "planned",
                "feature": "SUSFS",
                "message": "A SUSFS-capable KernelSU integration is required. Use --apply to add the pinned KernelSU-Next SUSFS source after confirming no conflicting root implementation exists."
            })
    report["result"] = "adapted" if report["changes"] and report["changes"][0]["status"] in {"integrated","already-integrated"} else "inspected"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
