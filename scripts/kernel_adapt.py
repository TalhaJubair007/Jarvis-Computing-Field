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

SUSFS_FEATURE_TO_CONFIG = {
    "SUS_PATH": "KSU_SUSFS_SUS_PATH",
    "SUS_MOUNT": "KSU_SUSFS_SUS_MOUNT",
    "SUS_KSTAT": "KSU_SUSFS_SUS_KSTAT",
    "SPOOF_UNAME": "KSU_SUSFS_SPOOF_UNAME",
    "ENABLE_LOG": "KSU_SUSFS_ENABLE_LOG",
    "HIDE_KSU_SUSFS_SYMBOLS": "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
    "SPOOF_CMDLINE_OR_BOOTCONFIG": "KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG",
    "SUS_MAP": "KSU_SUSFS_SUS_MAP",
    "OPEN_REDIRECT": "KSU_SUSFS_OPEN_REDIRECT",
}
SUSFS_FEATURE_PROFILES = {
    "core": ["SUS_PATH", "SUS_MOUNT", "SUS_KSTAT"],
    "recommended": ["SUS_PATH", "SUS_MOUNT", "SUS_KSTAT", "HIDE_KSU_SUSFS_SYMBOLS", "SUS_MAP"],
    "all": list(SUSFS_FEATURE_TO_CONFIG),
}

def die(message: str) -> None:
    raise SystemExit("KERNEL ADAPTATION ERROR: " + message)

def run(cmd: list[str], cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)

def parse_susfs_header(text: str) -> str:
    match=re.search(r'(?m)^\s*#\s*define\s+SUSFS_VERSION\s+"?v?([0-9]+(?:\.[0-9]+){1,3})"?',text)
    return "v"+match.group(1) if match else ""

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
        die("The selected KernelSU-Next SUSFS checkout is missing kernel/Kconfig or kernel/Makefile.")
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

def clone_live_ksu(root: Path) -> tuple[Path, dict]:
    """Fetch the current SUSFS-enabled KernelSU-Next integration branch and record its SHA."""
    checkout = root / "KernelSU-Next"
    if checkout.exists():
        die("A KernelSU-Next directory already exists but is not the selected SUSFS integration. It will not be overwritten.")
    result = run(["git", "clone", "--filter=blob:none", "--no-checkout", KSU_REPO, str(checkout)], timeout=180)
    if result.returncode:
        die("Could not fetch the SUSFS-enabled KernelSU-Next source: " + (result.stderr or result.stdout)[-1200:])
    result = run(["git", "-C", str(checkout), "fetch", "--depth=1", "origin", KSU_BRANCH], timeout=180)
    if result.returncode:
        die("Could not fetch the current KernelSU-Next SUSFS branch " + KSU_BRANCH + ": " + (result.stderr or result.stdout)[-1200:])
    result = run(["git", "-C", str(checkout), "checkout", "--detach", "FETCH_HEAD"], timeout=60)
    if result.returncode:
        die("Could not check out the current KernelSU-Next SUSFS branch: " + (result.stderr or result.stdout)[-1200:])
    actual = run(["git", "-C", str(checkout), "rev-parse", "HEAD"], timeout=30)
    commit = actual.stdout.strip()
    if actual.returncode or not re.fullmatch(r"[0-9a-f]{40}", commit):
        die("KernelSU-Next SUSFS source did not resolve to an immutable commit.")
    return checkout, {"repository": KSU_REPO, "branch": KSU_BRANCH, "commit": commit, "variant": "KernelSU-Next (SUSFS-enabled)", "resolution": "current-branch-head"}

def susfs_branch_for(version: str, android_version: str = "") -> str:
    from feature_discovery import branch_for
    return branch_for(android_version, version)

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

def git_checkout_commit(repo_url: str, commit: str, dest: Path) -> Path:
    if dest.exists():
        shutil.rmtree(dest)
    result=run(["git","clone","--filter=blob:none","--no-checkout",repo_url,str(dest)],timeout=300)
    if result.returncode:
        die("Could not fetch authoritative feature source "+repo_url+": "+(result.stderr or result.stdout)[-1400:])
    result=run(["git","-C",str(dest),"fetch","--depth=1","origin",commit],timeout=240)
    if result.returncode:
        die("Could not fetch pinned feature commit "+commit+": "+(result.stderr or result.stdout)[-1200:])
    result=run(["git","-C",str(dest),"checkout","--detach","FETCH_HEAD"],timeout=90)
    if result.returncode:
        die("Could not check out feature commit "+commit+": "+(result.stderr or result.stdout)[-1200:])
    actual=run(["git","-C",str(dest),"rev-parse","HEAD"],timeout=30)
    if actual.returncode or actual.stdout.strip()!=commit:
        die("Feature source checkout does not match the discovered immutable commit.")
    return dest


def kernel_build_root(root: Path) -> Path:
    layout=kernel_layout(root)
    candidate=layout["kbuild_root"]
    if candidate and (candidate/"Makefile").is_file() and (candidate/"drivers/Kconfig").is_file():
        return candidate
    die("Could not identify the active Kbuild source root (for GKI this is usually common/). No files were modified.")


def manager_repository_root(current: dict) -> Path:
    resolved=Path(current["path"]).resolve()
    for parent in (resolved,*resolved.parents):
        if (parent/".git").exists():
            return parent
    # drivers/kernelsu usually resolves to <manager-repo>/kernel.
    if resolved.name=="kernel" and (resolved.parent/"kernel/Kconfig").is_file():
        return resolved.parent
    die("The active root manager is not backed by a verifiable source checkout. SUSFS manager patches cannot be applied safely to an opaque embedded directory.")


def resolve_compatibility_source(discovery: dict) -> tuple[str, str]:
    """Resolve the immutable compatibility-patch repository commit across report schemas.

    New reports expose compatibility_commit at the top level; older reports
    stored the same GitHub tree HEAD as compatibility_source.commit.
    """
    source=discovery.get("compatibility_source")
    if not isinstance(source,dict):
        die("SUSFS discovery report has no compatibility_source object.")
    repository=str(source.get("repository") or "").strip()
    commit=str(discovery.get("compatibility_commit") or source.get("commit") or "").strip().lower()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repository):
        die("SUSFS compatibility repository name is missing or invalid.")
    if not re.fullmatch(r"[0-9a-f]{40}",commit):
        die("SUSFS compatibility repository did not resolve to a full immutable Git commit. The manager patch set was not applied.")
    return "https://github.com/"+repository+".git",commit


def inspect_native_susfs_manager(manager_root: Path) -> dict:
    """Verify an already-SUSFS-enabled KernelSU manager tree without overlaying stale patches."""
    paths = {
        "kconfig": manager_root / "kernel/Kconfig",
        "kbuild": manager_root / "kernel/Kbuild",
        "init": manager_root / "kernel/core/init.c",
        "setuid": manager_root / "kernel/hook/setuid_hook.c",
        "sucompat": manager_root / "kernel/feature/sucompat.c",
        "kernel_umount": manager_root / "kernel/feature/kernel_umount.c",
        "selinux_rules": manager_root / "kernel/selinux/rules.c",
        "dispatch": manager_root / "kernel/supercall/dispatch.c",
        "supercall": manager_root / "kernel/supercall/supercall.c",
    }
    contents = {name: read_small(path) for name, path in paths.items()}
    kconfig = contents["kconfig"]
    if not re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", kconfig):
        return {"status": "not-native-susfs", "checks": []}

    checks = {
        "feature_kconfig": bool(re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$", kconfig)),
        "feature_options": all(re.search(r"(?m)^\s*config\s+" + symbol + r"\s*$", kconfig) for symbol in (
            "KSU_SUSFS_SUS_PATH", "KSU_SUSFS_SUS_MOUNT", "KSU_SUSFS_SUS_KSTAT",
            "KSU_SUSFS_SPOOF_UNAME", "KSU_SUSFS_ENABLE_LOG",
            "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
            "KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG", "KSU_SUSFS_OPEN_REDIRECT",
            "KSU_SUSFS_SUS_MAP",
        )),
        "kbuild_susfs_guards": (
            "# Hooks (excluded for SuSFS)" in contents["kbuild"]
            and "ifneq ($(strip $(CONFIG_KSU_SUSFS)),y)" in contents["kbuild"]
            and "SUSFS_VERSION" in contents["kbuild"]
        ),
        "early_susfs_initialization": (
            "#ifdef CONFIG_KSU_SUSFS" in contents["init"]
            and "susfs_init();" in contents["init"]
        ),
        "zygote_setuid_integration": (
            "susfs_set_current_proc_no_su" in contents["setuid"]
            and "handle_zygote_next_setresuid" in contents["setuid"]
            and "susfs_zygote_sid" in contents["setuid"]
        ),
        "exec_and_path_compatibility": (
            "ksu_handle_execveat_init" in contents["sucompat"]
            and "ksu_handle_faccessat" in contents["sucompat"]
            and "ksu_handle_stat" in contents["sucompat"]
            and "ksu_compat_sulog" in contents["sucompat"]
        ),
        "susfs_umount_path": "#ifndef CONFIG_KSU_SUSFS" in contents["kernel_umount"],
        "selinux_batch_sid_handling": "susfs_set_batch_sid" in contents["selinux_rules"],
        "susfs_supercall_dispatch": (
            "SUSFS_MAGIC" in contents["dispatch"]
            and "CMD_SUSFS_ADD_SUS_PATH" in contents["dispatch"]
            and "CMD_SUSFS_SET_PRIORITY_UID_FILTER" in contents["dispatch"]
        ),
        "unified_toolkit_handler": (
            "ksu_handle_toolkit_reboot" in contents["dispatch"]
            and "ksu_handle_toolkit_reboot" in contents["supercall"]
        ),
    }
    missing = [name for name, passed in checks.items() if not passed]
    if missing:
        die(
            "The manager declares CONFIG_KSU_SUSFS but its native integration is incomplete or unknown. "
            "Missing verification: " + ", ".join(missing) +
            ". Jarvis will not apply an older compatibility patch bundle over this tree."
        )
    return {
        "status": "native-susfs-integration-verified",
        "checks": sorted(checks),
        "check_results": checks,
        "manager_source": "manager-provided SUSFS integration",
        "overlay_policy": "skipped-versioned-manager-patch-bundle-to-avoid-duplicating-or-conflicting-with-native-SUSFS",
    }


def apply_manager_compatibility_set(manager_root: Path, discovery: dict, report_root: Path) -> dict:
    native = inspect_native_susfs_manager(manager_root)
    if native["status"] == "native-susfs-integration-verified":
        native.update({
            "version": discovery["selected_version"],
            "compatibility_repository": discovery["compatibility_source"]["repository"],
            "compatibility_commit": resolve_compatibility_source(discovery)[1],
            "patches": [],
            "changed_manager_files": [],
        })
        return native

    selected=discovery["selected_version"]
    source=discovery["compatibility_source"]
    prefix=source["patch_prefix"]+selected+"/"
    paths=source.get("compatibility_patch_files_by_version",{}).get(selected,[])
    manager_patches=[p for p in paths if p.startswith(prefix) and p.endswith(".patch")
                     and not p.endswith("fix_50_add_susfs_in_gki-android16-6.12.patch")]
    if not manager_patches:
        return {"status":"no-manager-fix-patches","version":selected,"message":"No manager-side patch files were registered for this version set."}

    compatibility_repository,compatibility_commit=resolve_compatibility_source(discovery)
    patch_repo=report_root/"susfs-compatibility-patches"
    git_checkout_commit(compatibility_repository,compatibility_commit,patch_repo)
    patch_files=[]
    for rel in manager_patches:
        patch_file=patch_repo/rel
        if not patch_file.is_file():
            die("Versioned manager compatibility patch is missing: "+rel)
        patch_files.append(patch_file)

    staging=report_root/"manager-patch-staging"
    if staging.exists():shutil.rmtree(staging)
    shutil.copytree(manager_root,staging,ignore=shutil.ignore_patterns(".git",".repo","out","build",".gradle"))
    states=[]
    for patch_file in patch_files:
        state=patch_state(patch_file,staging)
        if state=="applicable":
            result=run(["patch","--batch","--forward","-p1","-i",str(patch_file)],cwd=staging,timeout=150)
            if result.returncode:
                die("Versioned manager compatibility patch failed in staging: "+patch_file.name+" "+(result.stdout+result.stderr)[-1500:])
        states.append({"patch":patch_file.name,"status":state})

    copied=[]
    for staged in staging.rglob("*"):
        if not staged.is_file():
            continue
        rel=staged.relative_to(staging)
        if ".git" in rel.parts:
            continue
        destination=manager_root/rel
        data=staged.read_bytes()
        if destination.is_file() and destination.read_bytes()==data:
            continue
        if destination.exists() and not destination.is_file():
            die("A manager compatibility patch tried to replace a non-file provider path: "+str(rel))
        destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_bytes(data)
        copied.append(rel.as_posix())
    return {"status":"applied-or-already-present","version":selected,
            "compatibility_repository":source["repository"],
            "compatibility_commit":compatibility_commit,
            "patches":states,"changed_manager_files":copied}


def safely_upgrade_existing_susfs(root: Path, kbuild: Path, installed_version: str,
                                   target_discovery: dict, report_root: Path) -> dict:
    """Reverse only an exact, still-unmodified SUSFS integration and replace its managed files."""
    discovery_script=Path(__file__).with_name("feature_discovery.py")
    old_version=installed_version.lstrip("vV")
    old_report=report_root/"susfs-previous-version-discovery.json"
    result=run([
        sys.executable,str(discovery_script),"--feature","susfs",
        "--kernel-version",parse_version(root),
        "--android-version",str(target_discovery.get("android_version") or ""),
        "--manager",str(target_discovery.get("manager") or "kernelsu-next"),
        "--version",old_version,"--output",str(old_report)
    ],timeout=240)
    if result.returncode:
        die("The existing SUSFS header reports "+installed_version+
            ", but Jarvis could not resolve that exact historical release/patch. The provider source was preserved; no guessed downgrade or overwrite was attempted:\n"+
            (result.stdout+result.stderr)[-2400:])
    old_discovery=json.loads(old_report.read_text(encoding="utf-8"))
    if old_discovery.get("susfs_branch")!=target_discovery.get("susfs_branch"):
        die("The installed SUSFS version belongs to a different Android/GKI branch. Jarvis will not reverse a patch from another branch.")
    old_commit=old_discovery["primary_source"]["commit"]
    old_checkout=git_checkout_commit(
        "https://gitlab.com/simonpunk/susfs4ksu.git",old_commit,
        report_root/"susfs-previous-upstream"
    )
    old_kp=old_checkout/"kernel_patches"
    old_patch=old_kp/("50_add_susfs_in_"+old_discovery["susfs_branch"]+".patch")
    if not old_patch.is_file():
        die("The exact previous SUSFS version has no matching kernel integration patch. Existing source was preserved.")
    old_state=patch_state(old_patch,kbuild)
    if old_state!="already-applied":
        die("The SUSFS header reports "+installed_version+
            " but its exact upstream integration patch is not fully present in the supplied kernel tree. This may be a forked or locally modified integration. It was preserved; automatic replacement was blocked.")
    new_kp=report_root/"susfs-upstream"/"kernel_patches"
    new_sources={}
    for source in sorted((new_kp/"fs").glob("*.c")):
        new_sources[("fs",source.name)]=source
    for source in sorted((new_kp/"include/linux").glob("*.h")):
        new_sources[("include/linux",source.name)]=source
    old_sources={}
    for source in sorted((old_kp/"fs").glob("*.c")):
        old_sources[("fs",source.name)]=source
    for source in sorted((old_kp/"include/linux").glob("*.h")):
        old_sources[("include/linux",source.name)]=source
    if not old_sources or not new_sources:
        die("The previous or target SUSFS release lacks the managed source file inventory. No files were changed.")
    for rel,old_source in old_sources.items():
        target=kbuild/rel[0]/rel[1]
        new_source=new_sources.get(rel)
        if not target.exists():
            continue
        current=target.read_bytes()
        if current==old_source.read_bytes():
            continue
        if new_source is not None and current==new_source.read_bytes():
            continue
        die("SUSFS-managed file "+str(target.relative_to(kbuild))+
            " differs from both the exact previous upstream version and target version. It may contain local modifications; Jarvis preserved it and stopped.")
    for rel,new_source in new_sources.items():
        target=kbuild/rel[0]/rel[1]
        old_source=old_sources.get(rel)
        if target.exists() and target.read_bytes()!=new_source.read_bytes() and (
            old_source is None or target.read_bytes()!=old_source.read_bytes()
        ):
            die("Target SUSFS file "+str(target.relative_to(kbuild))+
                " already exists with unrelated content. It was preserved; upgrade stopped.")
    backup_root=report_root/"susfs-upgrade-backup"/installed_version.lstrip("vV")
    backed_up=[]
    for rel,old_source in old_sources.items():
        target=kbuild/rel[0]/rel[1]
        if target.is_file() and target.read_bytes()==old_source.read_bytes():
            backup=backup_root/rel[0]/rel[1]
            backup.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(target,backup)
            backed_up.append(str(target.relative_to(kbuild)))
    reverse=run(["patch","--batch","--reverse","--forward","-p1","-i",str(old_patch)],cwd=kbuild,timeout=180)
    if reverse.returncode:
        die("The exact previous SUSFS integration could not be reversed after its dry-run. No unrelated source was intentionally overwritten:\n"+
            (reverse.stdout+reverse.stderr)[-2000:])
    removed=[]
    replaced=[]
    for rel,old_source in old_sources.items():
        target=kbuild/rel[0]/rel[1]
        new_source=new_sources.get(rel)
        if not target.is_file():
            continue
        current=target.read_bytes()
        if new_source is not None and current==new_source.read_bytes():
            continue
        if current!=old_source.read_bytes():
            die("After reversing the previous integration, "+str(target.relative_to(kbuild))+
                " no longer matches its recorded old source. The uploaded baseline is unchanged; inspect the upgrade report.")
        if new_source is None:
            target.unlink()
            removed.append(str(target.relative_to(kbuild)))
        else:
            shutil.copy2(new_source,target)
            replaced.append(str(target.relative_to(kbuild)))
    new_patch=Path(target_discovery["primary_source"]["branch_url"])
    del new_patch
    new_patch_path=report_root/"susfs-upstream"/"kernel_patches"/("50_add_susfs_in_"+target_discovery["susfs_branch"]+".patch")
    new_state=patch_state(new_patch_path,kbuild)
    if new_state not in {"applicable","already-applied"}:
        die("The target SUSFS integration does not apply after removing the exact prior version. No version was silently substituted.")
    return {
        "status":"upgraded-existing-susfs",
        "from_version":installed_version,
        "to_version":target_discovery["selected_version"],
        "previous_gitlab_commit":old_commit,
        "target_gitlab_commit":target_discovery["primary_source"]["commit"],
        "previous_kernel_patch":old_patch.name,
        "target_kernel_patch":new_patch_path.name,
        "previous_patch_reversed":True,
        "replaced_or_preserved_files":backed_up,
        "removed_old_only_files":removed,
        "updated_existing_files":replaced,
        "backup_directory":str(backup_root),
        "target_patch_state_after_reverse":new_state
    }


def apply_susfs_to_existing_ksu(root: Path, current: dict, version: str,
                                android_version: str, requested_susfs_version: str,
                                manager: str, report_root: Path,
                                feature_report_path: Path) -> dict:
    discovery_script=Path(__file__).with_name("feature_discovery.py")
    if not discovery_script.is_file():
        die("The cross-source feature discovery helper is missing. SUSFS will not fall back to an unversioned patch.")
    feature_report_path.parent.mkdir(parents=True,exist_ok=True)
    discover=run([
        sys.executable,str(discovery_script),
        "--feature","susfs","--kernel-version",version,
        "--android-version",android_version,
        "--manager",manager,"--version",requested_susfs_version,
        "--output",str(feature_report_path)
    ],timeout=240)
    if discover.returncode:
        die("Cross-source SUSFS discovery did not find a matching version/branch. No patches were applied:\n"+(discover.stdout+discover.stderr)[-3000:])
    discovery=json.loads(feature_report_path.read_text(encoding="utf-8"))
    branch=discovery["susfs_branch"]
    upstream=discovery["primary_source"]
    feature_commit=upstream["commit"]

    workspace=report_root/"susfs-upstream"
    checkout=git_checkout_commit("https://gitlab.com/simonpunk/susfs4ksu.git",feature_commit,workspace)
    kp=checkout/"kernel_patches"
    kernel_patch=kp/("50_add_susfs_in_"+branch+".patch")
    if not kernel_patch.is_file():
        die("The discovered GitLab branch lacks its matching kernel integration patch: "+kernel_patch.name)

    kbuild=kernel_build_root(root)
    ksu_patch=kp/"KernelSU/10_enable_susfs_for_ksu.patch"
    ksu_path=Path(current["path"]).resolve()
    ksu_kconfig=Path(current["kconfig"]).resolve()
    has_manager_susfs=bool(re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$",read_small(ksu_kconfig)))
    manager_root=manager_repository_root(current)

    installed_susfs_version=parse_susfs_header(read_small(kbuild/"include/linux/susfs.h"))
    upgrade_report={}
    if installed_susfs_version and installed_susfs_version!=discovery["selected_version"]:
        installed_tuple=tuple(int(x) for x in re.findall(r"\\d+",installed_susfs_version))
        target_tuple=tuple(int(x) for x in re.findall(r"\\d+",discovery["selected_version"]))
        if installed_tuple>target_tuple:
            die("The uploaded source already contains SUSFS "+installed_susfs_version+
                ", which is newer than the latest compatible version currently verified by Jarvis ("+
                discovery["selected_version"]+"). Automatic downgrade is blocked. Keep the newer integration or select a verified newer compatibility matrix entry.")
        upgrade_report=safely_upgrade_existing_susfs(
            root,kbuild,installed_susfs_version,discovery,report_root
        )
    kernel_state=patch_state(kernel_patch,kbuild)
    ksu_state="already-integrated" if has_manager_susfs else "not-required"
    if not has_manager_susfs:
        if not ksu_patch.is_file():
            die("The selected KernelSU implementation has no verified SUSFS enable patch. The provider manager source was left untouched.")
        manager_kernel_root=manager_root
        ksu_state=patch_state(ksu_patch,manager_kernel_root)

    fs_sources=sorted((kp/"fs").glob("*.c"))
    header_sources=sorted((kp/"include/linux").glob("*.h"))
    if not fs_sources or not header_sources:
        die("The authoritative SUSFS branch is missing fs/ or include/linux/ source files.")

    targets=[(p,kbuild/"fs"/p.name) for p in fs_sources]
    targets += [(p,kbuild/"include/linux"/p.name) for p in header_sources]
    for source,target in targets:
        if target.exists() and (not target.is_file() or source.read_bytes()!=target.read_bytes()):
            die("SUSFS source conflicts with an existing provider file: "+str(target.relative_to(kbuild))+". It was preserved; no overwrite occurred.")

    # Stage and verify all versioned manager compatibility patches before
    # changing the provider kernel tree. A failed manager patch therefore cannot
    # leave half of the provider kernel modified.
    compat=apply_manager_compatibility_set(manager_root,discovery,report_root)

    # Apply the one kernel integration patch and the optional manager enable patch
    # only after all dry-runs and file-collision checks have succeeded.
    if kernel_state=="applicable":
        result=run(["patch","--batch","--forward","-p1","-i",str(kernel_patch)],cwd=kbuild,timeout=180)
        if result.returncode:
            die("Kernel SUSFS integration patch failed after dry-run: "+(result.stdout+result.stderr)[-2000:])
    if ksu_state=="applicable":
        result=run(["patch","--batch","--forward","-p1","-i",str(ksu_patch)],cwd=manager_root,timeout=180)
        if result.returncode:
            die("Manager SUSFS enable patch failed after dry-run: "+(result.stdout+result.stderr)[-2000:])
    for source,target in targets:
        copy_upstream_file(source,target)

    refreshed_kconfig=read_small(ksu_kconfig)
    if not re.search(r"(?m)^\s*config\s+KSU_SUSFS\s*$",refreshed_kconfig):
        die("The final manager source still does not declare CONFIG_KSU_SUSFS. The build was blocked.")
    susfs_header=read_small(kbuild/"include/linux/susfs.h")
    actual_version=parse_susfs_header(susfs_header)
    if actual_version and actual_version!=discovery["selected_version"]:
        die("The installed kernel header reports "+actual_version+" but the resolver selected "+discovery["selected_version"]+". The build was blocked.")
    return {
        "status":"integrated-into-provider-kernel",
        "feature_version":discovery["selected_version"],
        "kernel_version":version,
        "android_version":discovery["android_version"],
        "susfs_branch":branch,
        "gitlab_source_commit":feature_commit,
        "gitlab_source_url":upstream["branch_url"],
        "kernel_patch":kernel_patch.name,
        "kernel_patch_state":kernel_state,
        "manager_patch":ksu_patch.name if ksu_state in {"applicable","already-applied"} else "",
        "manager_patch_state":ksu_state,
        "manager_family":manager,
        "manager_source_path":str(ksu_path),
        "manager_compatibility":compat,
        "existing_version_upgrade":upgrade_report,
        "config_symbols":sorted(set(re.findall(r"(?m)^\s*config\s+(KSU_SUSFS[A-Z0-9_]*)\s*$",refreshed_kconfig))),
        "installed_header_version":actual_version or "version macro not found",
        "discovery_report":str(feature_report_path),
        "message":"The supplied kernel tree and active root manager were preserved. The exact SUSFS kernel branch and manager-specific compatibility patch set were applied additively after version and source checks."
    }

def apply_susfs(root: Path, version: str, android_version: str,
                requested_susfs_version: str, manager: str, feature_report_path: Path) -> dict:
    current=find_kernelsu(root)
    if not current["path"]:
        die("SUSFS was requested, but no root-manager kernel source is integrated. The manager sync stage must run first; no separate or stale manager was silently injected.")
    workspace=Path(tempfile.mkdtemp(prefix="jarvis-susfs-adapt-"))
    try:
        return apply_susfs_to_existing_ksu(
            root,current,version,android_version,requested_susfs_version,
            manager,workspace,feature_report_path
        )
    finally:
        shutil.rmtree(workspace,ignore_errors=True)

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
    parser.add_argument("--android-version", default="")
    parser.add_argument("--susfs-version", default="latest-compatible")
    parser.add_argument("--susfs-profile", default="recommended", choices=["core", "recommended", "all", "custom"])
    parser.add_argument("--susfs-features", default="")
    parser.add_argument("--susfs-enabled", action="store_true", help="Request SUSFS independently of text in the project brief.")
    parser.add_argument("--manager", default="kernelsu-next")
    parser.add_argument("--output", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    source = Path(args.source).resolve()
    out = Path(args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    report = {"tool": "Jarvis Kernel Adaptation", "version": "2.0", "requested_brief": args.brief[:4000]}
    plan = adaptation_plan(source, args.brief, args.device, args.kernel_version)
    if args.susfs_enabled:
        plan["requested_features"]["susfs"] = True
    susfs_requested = bool(plan["requested_features"].get("susfs"))
    if args.susfs_profile == "custom":
        selected_features = [x.strip().upper() for x in re.split(r"[,;]", args.susfs_features) if x.strip()]
        if not selected_features:
            die("Custom SUSFS profile requires at least one explicit feature key.")
    else:
        if args.susfs_features.strip():
            die("A manual SUSFS feature list is only valid with --susfs-profile custom.")
        selected_features = list(SUSFS_FEATURE_PROFILES[args.susfs_profile])
    unknown = sorted(set(selected_features) - set(SUSFS_FEATURE_TO_CONFIG))
    if unknown:
        die("Unknown SUSFS feature key(s): " + ", ".join(unknown) + ". Valid keys: " + ", ".join(SUSFS_FEATURE_TO_CONFIG))
    selected_features = list(dict.fromkeys(selected_features))
    report["inspection"] = plan
    report["susfs_configuration"] = {
        "requested": susfs_requested,
        "version_request": args.susfs_version,
        "android_branch_hint": args.android_version,
        "profile": args.susfs_profile,
        "selected_features": selected_features,
        "feature_to_kconfig": {name: SUSFS_FEATURE_TO_CONFIG[name] for name in selected_features},
        "configuration_stage": "final-kernel-.config",
    }
    report["changes"] = []
    if not plan["kernel_version_match"]:
        die("Requested kernel version " + args.kernel_version + " conflicts with the supplied tree's actual version " + plan["kernel_version_detected"] + ". The provider source was preserved; choose a matching source or correct the version.")
    if susfs_requested:
        if args.apply:
            manager = args.manager if args.manager != "auto" else (
                "kernelsu-next" if "next" in str(plan["kernelsu"].get("variant","")).lower() else "kernelsu"
            )
            change = apply_susfs(
                Path(plan["source_root"]), plan["kernel_version_detected"],
                args.android_version, args.susfs_version, manager,
                out.parent/"susfs-feature-discovery.json"
            )
            change["profile"] = args.susfs_profile
            change["selected_features"] = selected_features
            report["changes"].append(change)
        else:
            report["changes"].append({"status": "planned", "feature": "SUSFS"})
    elif plan["requested_features"]["kernelsu"] and not plan["kernelsu"]["path"]:
        die("A KernelSU-family manager was requested, but the Universal Builder did not synchronize an implementation first. The stale hard-coded manager fallback has been removed. Run the root-manager synchronization stage or specify a supported manager source.")
    report["result"] = "adapted" if any(x.get("status") in {"already-integrated","integrated-into-existing-provider-kernelsu","added-kernelsu-susfs-to-provider-kernel","kernelsu-added","integrated-into-provider-kernel"} for x in report["changes"]) else "inspected"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
