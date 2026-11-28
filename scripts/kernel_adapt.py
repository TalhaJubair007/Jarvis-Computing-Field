#!/usr/bin/env python3
"""Source-aware, additive Android kernel adaptation for Jarvis.

Rules:
- The supplied tree is the baseline and is never reset to a clean upstream tree.
- Existing KernelSU integrations are preserved.
- Requested patches are preflighted against the live tree before any patch is applied.
- SUSFS is idempotent: already-integrated features are detected and not duplicated.
- Unsupported/conflicting source layouts stop with a report instead of being overwritten.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

SKIP_DIRS = {".git", ".gradle", ".idea", "node_modules", "out", "build", ".repo", ".cache"}
KSU_REPO = "https://github.com/pershoot/KernelSU-Next.git"
KSU_BRANCH = "dev-susfs"
KSU_COMMIT = "479bc73f31564acf0941c25f6159e4194321a1bf"
SUSFS_REPO = os.environ.get("SUSFS_REPO", "https://gitlab.com/simonpunk/susfs4ksu.git")
SUSFS_BRANCHES = {
    "4.9": "kernel-4.9",
    "4.14": "kernel-4.14",
    "4.19": "kernel-4.19",
    "5.4": "kernel-5.4",
    "5.10": "gki-android12-5.10",
    "5.15": "gki-android13-5.15",
    "6.1": "gki-android14-6.1",
    "6.6": "gki-android15-6.6",
    "6.12": "gki-android16-6.12",
}

def die(message: str) -> None:
    raise SystemExit("KERNEL ADAPTATION ERROR: " + message)

def run(cmd: list[str], cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)

def read_small(path: Path, limit: int = 2_000_000) -> str:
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

def kernel_layout(root: Path) -> dict:
    configs = config_directories(root)
    kbuild = None
    for config in configs:
        relative = config.relative_to(root)
        if relative.parts and relative.parts[0] in {"common", "aosp", "kernel"}:
            candidate = root / relative.parts[0]
        else:
            candidate = root
        if (candidate / "Makefile").is_file():
            kbuild = candidate
            break
    if kbuild is None and (root / "Makefile").is_file():
        kbuild = root
    kleaf = (root / "tools/bazel").is_file() or (root / "MODULE.bazel").is_file() or (root / "WORKSPACE").is_file()
    return {"configs": configs, "kbuild_root": kbuild, "kleaf": kleaf}

def is_kernel_root(path: Path) -> bool:
    if not (path / "Makefile").is_file() or not parse_version(path):
        return False
    layout = kernel_layout(path)
    return bool(layout["configs"]) or ((path / "drivers/Kconfig").is_file() and (path / "init/Kconfig").is_file()) or layout["kleaf"]

def discover_kernel_root(source: Path) -> Path:
    candidates = []
    for base, dirs, _ in os.walk(source):
        rel = Path(base).relative_to(source)
        if len(rel.parts) > 7:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        path = Path(base)
        if is_kernel_root(path):
            layout = kernel_layout(path)
            score = 10 + (8 if layout["configs"] else 0) + (3 if (path / "drivers/Kconfig").is_file() else 0)
            if path == source:
                score += 2
            candidates.append((score, -len(rel.parts), path))
    if not candidates:
        die("The supplied input is not a Linux kernel source tree. A ROM ZIP, boot.img, vendor_boot.img, Image or AnyKernel ZIP contains prebuilt binaries, not the source needed to add SUSFS and rebuild. Supply the matching kernel source repository or source archive.")
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best = candidates[0]
    tied = [item[2] for item in candidates if item[:2] == best[:2]]
    if len(tied) > 1:
        die("More than one kernel root was detected: " + ", ".join(str(p.relative_to(source)) for p in tied) + ". No arbitrary tree was selected.")
    return best[2]

def driver_directory(root: Path) -> Path:
    layout = kernel_layout(root)
    roots = []
    if layout["kbuild_root"]:
        roots.append(layout["kbuild_root"])
    roots.extend([root, root / "common", root / "aosp", root / "kernel"])
    seen = set()
    for base in roots:
        if base in seen:
            continue
        seen.add(base)
        drivers = base / "drivers"
        if (drivers / "Makefile").is_file() and (drivers / "Kconfig").is_file():
            return drivers
    die("Kernel source has no compatible drivers/Makefile and drivers/Kconfig pair. Jarvis did not modify the tree.")

def find_kernelsu(root: Path) -> dict:
    layout = kernel_layout(root)
    bases = [root]
    if layout["kbuild_root"]:
        bases.insert(0, layout["kbuild_root"])
    bases.extend([root / "common", root / "aosp"])
    candidates = []
    for base in bases:
        candidates.extend([
            base / "drivers/kernelsu",
            base / "KernelSU-Next/kernel",
            base / "KernelSU/kernel",
            base / "KernelSU-Next",
            base / "KernelSU",
        ])
    seen = set()
    for candidate in candidates:
        if not candidate.exists():
            continue
        real = candidate.resolve()
        if real in seen:
            continue
        seen.add(real)
        kconfig = real / "Kconfig" if (real / "Kconfig").is_file() else real / "kernel/Kconfig"
        if not kconfig.is_file():
            continue
        text = read_small(kconfig)
        symbols = sorted(set(re.findall(r"(?m)^\s*config\s+(KSU_SUSFS[A-Z0-9_]*)\s*$", text)))
        has_susfs = bool(re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", text))
        return {
            "path": str(real),
            "kconfig": str(kconfig),
            "has_susfs": has_susfs,
            "variant": "KernelSU-Next" if "Next" in str(real) else "KernelSU/other",
            "config_symbols": symbols,
        }
    return {"path": "", "kconfig": "", "has_susfs": False, "variant": "none", "config_symbols": []}

def detect_requested_features(brief: str) -> dict:
    text = brief.lower()
    return {
        "susfs": bool(re.search(r"\bsus[\s_-]*fs\b|\bsusfs\b", text)),
        "kernelsu": bool(re.search(r"\b(kernel[\s_-]*su|ksu)\b", text)),
        "kpm": bool(re.search(r"\b(kpm|kernelpatch)\b", text)),
    }

def check_kernel_version(requested: str, detected: str) -> bool:
    if not requested or not detected:
        return True
    req = ".".join(requested.split(".")[:2])
    actual = ".".join(detected.split(".")[:2])
    return req == actual

def wire_kernelsu(root: Path, ksu_checkout: Path) -> dict:
    drivers = driver_directory(root)
    link = drivers / "kernelsu"
    target = ksu_checkout / "kernel"
    if not (target / "Kconfig").is_file() or not (target / "Makefile").is_file():
        die("The pinned KernelSU-Next SUSFS checkout is missing kernel/Kconfig or kernel/Makefile.")
    if link.exists() or link.is_symlink():
        if link.resolve() != target.resolve():
            die("A provider KernelSU integration already exists at " + str(link) + ". It was not replaced or redirected.")
    else:
        link.symlink_to(os.path.relpath(target, drivers), target_is_directory=True)

    makefile = drivers / "Makefile"
    make_text = read_small(makefile)
    rule = re.compile(r"(?m)^\s*obj-\$\(CONFIG_KSU\)\s*\+=\s*kernelsu/?\s*$")
    if not rule.search(make_text):
        if re.search(r"(?m)^\s*obj-\$\(CONFIG_[A-Z0-9_]+\)\s*\+=\s*kernelsu/?\s*$", make_text):
            die("drivers/Makefile already wires kernelsu/ through a different provider configuration. Existing integration preserved; no rewrite made.")
        with makefile.open("a", encoding="utf-8") as stream:
            stream.write("\nobj-$(CONFIG_KSU) += kernelsu/\n")

    kconfig = drivers / "Kconfig"
    ktext = read_small(kconfig)
    source_line = 'source "drivers/kernelsu/Kconfig"'
    if source_line not in ktext:
        end = ktext.rfind("endmenu")
        if end >= 0:
            ktext = ktext[:end] + source_line + "\n\n" + ktext[end:]
        else:
            ktext += "\n" + source_line + "\n"
        kconfig.write_text(ktext, encoding="utf-8")

    verify = read_small(link / "Kconfig")
    if not re.search(r"(?m)^\s*config\s+KSU\s*$", verify) or not re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", verify):
        die("KernelSU wiring completed, but KSU/KSU_SUSFS Kconfig symbols could not be verified.")
    return {"drivers_directory": str(drivers), "symlink": str(link), "target": str(target.resolve())}

def clone_pinned_ksu(root: Path) -> tuple[Path, dict]:
    checkout = root / "KernelSU-Next"
    if checkout.exists():
        die("A KernelSU-Next directory already exists but is not the selected SUSFS integration. It will not be overwritten.")
    result = run(["git", "clone", "--filter=blob:none", "--no-checkout", KSU_REPO, str(checkout)], timeout=180)
    if result.returncode:
        die("Could not fetch the SUSFS-enabled KernelSU-Next source: " + (result.stderr or result.stdout)[-1200:])
    result = run(["git", "-C", str(checkout), "fetch", "--depth=1", "origin", KSU_COMMIT], timeout=180)
    if result.returncode:
        die("Could not fetch pinned KernelSU-Next commit " + KSU_COMMIT + ": " + (result.stderr or result.stdout)[-1200:])
    result = run(["git", "-C", str(checkout), "checkout", "--detach", KSU_COMMIT], timeout=60)
    if result.returncode:
        die("Could not check out pinned KernelSU-Next source: " + (result.stderr or result.stdout)[-1200:])
    actual = run(["git", "-C", str(checkout), "rev-parse", "HEAD"], timeout=30)
    if actual.returncode or actual.stdout.strip() != KSU_COMMIT:
        die("KernelSU-Next source did not match the pinned commit; no integration was made.")
    return checkout, {"repository": KSU_REPO, "branch": KSU_BRANCH, "commit": KSU_COMMIT, "variant": "KernelSU-Next (SUSFS-enabled)"}

def susfs_branch_for(version: str) -> str:
    return SUSFS_BRANCHES.get(".".join(version.split(".")[:2]), "")

def patch_state(patch_file: Path, target: Path) -> str:
    forward = run(["patch", "--batch", "--forward", "--dry-run", "-p1", "-i", str(patch_file)], cwd=target, timeout=90)
    if forward.returncode == 0:
        return "applicable"
    reverse = run(["patch", "--batch", "--reverse", "--dry-run", "-p1", "-i", str(patch_file)], cwd=target, timeout=90)
    if reverse.returncode == 0:
        return "already-applied"
    details = (forward.stdout + forward.stderr + reverse.stdout + reverse.stderr)[-2400:]
    die("Patch " + patch_file.name + " does not apply to the supplied provider source and is not already applied. No patch was written. Details:\n" + details)

def copy_upstream_file(source: Path, target: Path) -> None:
    if target.exists():
        if target.is_file() and source.read_bytes() == target.read_bytes():
            return
        die("SUSFS needs " + str(target) + ", but the provider already has a different file there. It was preserved; refusing to overwrite it.")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)

def apply_susfs_to_existing_ksu(root: Path, current: dict, version: str) -> dict:
    branch = susfs_branch_for(version)
    if not branch:
        die("No version-matched SUSFS patch branch is registered for Linux " + version + ". The existing KernelSU tree was left untouched.")
    workspace = Path(tempfile.mkdtemp(prefix="jarvis-susfs-"))
    checkout = workspace / "susfs4ksu"
    result = run(["git", "clone", "--depth=1", "--branch", branch, SUSFS_REPO, str(checkout)], timeout=240)
    if result.returncode:
        die("Could not fetch SUSFS branch " + branch + ": " + (result.stderr or result.stdout)[-1600:])
    kp = checkout / "kernel_patches"
    if not kp.is_dir():
        die("The SUSFS repository does not contain kernel_patches/. Existing provider sources were not changed.")
    patch_candidates = list(kp.glob("50_add_susfs_in_*.patch"))
    if not patch_candidates:
        die("The version-matched SUSFS branch has no kernel integration patch.")
    kernel_patch = next((p for p in patch_candidates if branch in p.name), patch_candidates[0])
    ksu_patch = kp / "KernelSU/10_enable_susfs_for_ksu.patch"
    if not ksu_patch.is_file():
        die("The SUSFS branch does not include its KernelSU integration patch; provider KernelSU was left unchanged.")

    ksu_path = Path(current["path"])
    kconfig_path = Path(current["kconfig"])
    ksu_patch_root = kconfig_path.parent
    if kconfig_path.name == "Kconfig" and kconfig_path.parent.name == "kernel":
        ksu_patch_root = kconfig_path.parent

    kernel_state = patch_state(kernel_patch, root)
    ksu_state = patch_state(ksu_patch, ksu_patch_root)

    # Preflight all SUSFS source files before changing any provider file.
    fs_sources = sorted((kp / "fs").glob("*.c"))
    header_sources = sorted((kp / "include/linux").glob("*.h"))
    if not fs_sources or not header_sources:
        die("The SUSFS branch is missing its fs/ or include/linux/ source files.")
    targets = [(p, root / "fs" / p.name) for p in fs_sources]
    targets += [(p, root / "include/linux" / p.name) for p in header_sources]
    for source, target in targets:
        if target.exists() and (not target.is_file() or source.read_bytes() != target.read_bytes()):
            die("SUSFS source conflicts with an existing provider file: " + str(target) + ". No provider file was overwritten.")

    # All patch and file collision checks passed. Apply the additions.
    for source, target in targets:
        copy_upstream_file(source, target)
    if kernel_state == "applicable":
        result = run(["patch", "--batch", "--forward", "-p1", "-i", str(kernel_patch)], cwd=root, timeout=120)
        if result.returncode:
            die("Kernel SUSFS patch failed after a successful dry-run: " + (result.stdout + result.stderr)[-1800:])
    if ksu_state == "applicable":
        result = run(["patch", "--batch", "--forward", "-p1", "-i", str(ksu_patch)], cwd=ksu_patch_root, timeout=120)
        if result.returncode:
            die("KernelSU SUSFS patch failed after a successful dry-run: " + (result.stdout + result.stderr)[-1800:])
    after = find_kernelsu(root)
    if not after["has_susfs"]:
        die("SUSFS patch steps completed but the existing KernelSU Kconfig still does not declare CONFIG_KSU_SUSFS. Review required; no build was started.")
    return {
        "status": "integrated-into-existing-provider-kernelsu",
        "variant": current["variant"],
        "susfs_branch": branch,
        "kernel_patch": kernel_patch.name,
        "kernel_patch_state": kernel_state,
        "kernelsu_patch": ksu_patch.name,
        "kernelsu_patch_state": ksu_state,
        "kernel_susfs_files_added": [str(target.relative_to(root)) for _, target in targets if target.exists()],
        "message": "The provider KernelSU integration was retained. SUSFS was added only after both kernel and KernelSU patches passed a dry-run."
    }

def apply_susfs(root: Path, version: str) -> dict:
    current = find_kernelsu(root)
    if current["has_susfs"]:
        return {
            "status": "already-integrated",
            "variant": current["variant"],
            "path": current["path"],
            "config_symbols": current["config_symbols"],
            "message": "The provider's existing KernelSU already declares CONFIG_KSU_SUSFS; no duplicate source or root implementation was added."
        }
    if current["path"]:
        return apply_susfs_to_existing_ksu(root, current, version)

    checkout, ksu_meta = clone_pinned_ksu(root)
    wiring = wire_kernelsu(root, checkout)
    current = find_kernelsu(root)
    if not current["has_susfs"]:
        die("KernelSU-Next was integrated but CONFIG_KSU_SUSFS could not be verified.")
    return {
        "status": "added-kernelsu-susfs-to-provider-kernel",
        **ksu_meta,
        "path": current["path"],
        "config_symbols": current["config_symbols"],
        "wiring": wiring,
        "message": "No provider KernelSU integration existed. A pinned SUSFS-capable KernelSU-Next source was added alongside the original kernel tree."
    }

def adaptation_plan(source: Path, brief: str, device: str, requested_version: str) -> dict:
    root = discover_kernel_root(source)
    version = parse_version(root)
    layout = kernel_layout(root)
    actual_layout = "kleaf" if layout["kleaf"] and not layout["configs"] else "kbuild"
    features = detect_requested_features(brief)
    ksu = find_kernelsu(root)
    return {
        "source_root": str(root),
        "source_root_relative": str(root.relative_to(source)),
        "kernel_version_detected": version,
        "kernel_version_requested": requested_version or "",
        "kernel_version_match": check_kernel_version(requested_version, version),
        "android_base_detected": "",
        "device_hint": device,
        "build_system": actual_layout,
        "kbuild_root": str(layout["kbuild_root"]) if layout["kbuild_root"] else "",
        "arm64_config_directories": [str(p.relative_to(root)) for p in layout["configs"]],
        "requested_features": features,
        "kernelsu": ksu,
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
    report = {"tool": "Jarvis Kernel Adaptation", "version": "2.0", "requested_brief": args.brief[:4000]}
    plan = adaptation_plan(source, args.brief, args.device, args.kernel_version)
    report["inspection"] = plan
    report["changes"] = []
    if not plan["kernel_version_match"]:
        die("Requested kernel version " + args.kernel_version + " conflicts with the supplied tree's actual version " + plan["kernel_version_detected"] + ". The provider source was preserved; choose a matching source or correct the requested version.")
    if plan["requested_features"]["susfs"]:
        if args.apply:
            report["changes"].append(apply_susfs(Path(plan["source_root"]), plan["kernel_version_detected"]))
        else:
            report["changes"].append({"status": "planned", "feature": "SUSFS"})
    elif plan["requested_features"]["kernelsu"] and not plan["kernelsu"]["path"]:
        if args.apply:
            checkout, meta = clone_pinned_ksu(Path(plan["source_root"]))
            wiring = wire_kernelsu(Path(plan["source_root"]), checkout)
            report["changes"].append({"status": "kernelsu-added", **meta, "wiring": wiring})
        else:
            report["changes"].append({"status": "planned", "feature": "KernelSU"})
    report["result"] = "adapted" if any(x.get("status") in {"already-integrated","integrated-into-existing-provider-kernelsu","added-kernelsu-susfs-to-provider-kernel","kernelsu-added"} for x in report["changes"]) else "inspected"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
