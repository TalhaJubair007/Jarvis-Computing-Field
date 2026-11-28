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
try:
    from recovery_engine import run_recoverable
except ImportError:
    from scripts.recovery_engine import run_recoverable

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


def manager_repository_root(current: dict, workspace_root: Path) -> Path:
    """Return a patch root for either a Git checkout or embedded provider KSU tree.

    Some kernel source archives intentionally contain drivers/kernelsu without the
    nested manager repository's .git directory. Versioned compatibility patches
    still target the manager's kernel/ subtree, so stage a virtual root whose
    kernel/ symlink points at the supplied provider tree. Patch dry-runs happen
    against a copied staging tree before any changes are written back.
    """
    resolved=Path(current["path"]).resolve()
    for parent in (resolved,*resolved.parents):
        if (parent/".git").exists():
            return parent

    # An extracted manager archive may preserve the conventional repository layout.
    if (resolved/"kernel/Kconfig").is_file() and (resolved/"kernel/Makefile").is_file():
        return resolved
    if resolved.name=="kernel" and (resolved/"Kconfig").is_file() and (resolved/"Makefile").is_file():
        return resolved.parent
    if resolved.name=="kernel" and (resolved.parent/"kernel/Kconfig").is_file():
        return resolved.parent

    # Embedded drivers/kernelsu trees usually expose Kconfig/Makefile directly.
    if (resolved/"Kconfig").is_file() and (resolved/"Makefile").is_file():
        virtual_root=workspace_root/"embedded-manager-root"
        virtual_root.mkdir(parents=True,exist_ok=True)
        kernel_link=virtual_root/"kernel"
        if kernel_link.is_symlink():
            if kernel_link.resolve()!=resolved:
                die("The embedded manager staging link points at a different provider tree. It was preserved.")
        elif kernel_link.exists():
            die("The embedded manager staging path already exists and is not a symlink. It was preserved.")
        else:
            kernel_link.symlink_to(resolved,target_is_directory=True)
        return virtual_root

    die("The active root manager has no verifiable Git root or recognizable embedded kernel/Kconfig/Makefile layout. SUSFS compatibility patches were not applied.")


def apply_manager_compatibility_set(manager_root: Path, discovery: dict, report_root: Path) -> dict:
    selected=discovery["selected_version"]
    prefix=discovery["compatibility_source"]["patch_prefix"]+selected+"/"
    paths=discovery["compatibility_source"].get("compatibility_patch_files_by_version",{}).get(selected,[])
    manager_patches=[p for p in paths if p.startswith(prefix) and p.endswith(".patch")
                     and not p.endswith("fix_50_add_susfs_in_gki-android16-6.12.patch")]
    if not manager_patches:
        return {"status":"no-manager-fix-patches","version":selected,"message":"No manager-side patch files were registered for this version set."}

    patch_repo=report_root/"susfs-compatibility-patches"
    git_checkout_commit("https://github.com/WildKernels/kernel_patches.git",
                        discovery["compatibility_commit"],patch_repo)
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
            "compatibility_repository":discovery["compatibility_source"]["repository"],
            "compatibility_commit":discovery["compatibility_commit"],
            "patches":states,"changed_manager_files":copied}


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
    manager_root=manager_repository_root(current,report_root)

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
    parser.add_argument("--susfs-version", default="latest")
    parser.add_argument("--userspace-version", default="latest")
    parser.add_argument("--manager", default="kernelsu-next")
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
            manager = args.manager if args.manager != "auto" else (
                "kernelsu-next" if "next" in str(plan["kernelsu"].get("variant","")).lower() else "kernelsu"
            )
            applied = apply_susfs(
                Path(plan["source_root"]), plan["kernel_version_detected"],
                args.android_version, args.susfs_version, manager,
                out.parent/"susfs-feature-discovery.json"
            )
            if args.userspace_version.lower() not in {"none","skip","disabled"}:
                if manager in {"kernelsu","kernelsu-next"}:
                    userspace_dir=out.parent/"susfs-userspace"
                    userspace_archive=userspace_dir/"ksu_module_susfs.zip"
                    userspace_report=userspace_dir/"userspace-discovery.json"
                    userspace_cmd=[
                        sys.executable,str(Path(__file__).with_name("feature_discovery.py")),
                        "--feature","susfs-userspace",
                        "--userspace-version",args.userspace_version,
                        "--userspace-output",str(userspace_archive),
                        "--output",str(userspace_report)
                    ]
                    try:
                        run_recoverable(
                            userspace_cmd,log=out.parent/"susfs-userspace-recovery.log",
                            report_path=out.parent/"recovery-susfs-userspace.json",
                            context="susfs-userspace-release",retries=2
                        )
                        userspace=json.loads(userspace_report.read_text(encoding="utf-8"))
                        applied["userspace_module"]={
                            "status":"downloaded-and-checksummed",
                            "version":userspace.get("version",""),
                            "release_tag":userspace.get("release_tag",""),
                            "asset":userspace.get("asset",""),
                            "path":str(userspace_archive.relative_to(out.parent)),
                            "sha256":userspace.get("sha256",""),
                            "published_digest_verified":userspace.get("published_digest_verified",False),
                            "note":"Companion ZIP is packaged only. It is not installed or flashed to a device."
                        }
                    except Exception as exc:
                        applied["userspace_module"]={
                            "status":"unavailable",
                            "requested_version":args.userspace_version,
                            "reason":str(exc)[-1600:],
                            "note":"Kernel SUSFS integration remains separate; no older userspace release was silently substituted."
                        }
                else:
                    applied["userspace_module"]={
                        "status":"not-packaged-for-selected-manager",
                        "manager":manager,
                        "reason":"The upstream SUSFS userspace companion documents KernelSU support; Jarvis will not package it as an APatch/Magisk-compatible module without verified support."
                    }
            else:
                applied["userspace_module"]={"status":"explicitly-skipped"}
            report["changes"].append(applied)
        else:
            report["changes"].append({"status": "planned", "feature": "SUSFS"})
    elif plan["requested_features"]["kernelsu"] and not plan["kernelsu"]["path"]:
        die("A KernelSU-family manager was requested, but the Universal Builder did not synchronize an implementation first. The stale hard-coded manager fallback has been removed. Run the root-manager synchronization stage or specify a supported manager source.")
    report["result"] = "adapted" if any(x.get("status") in {"already-integrated","integrated-into-existing-provider-kernelsu","added-kernelsu-susfs-to-provider-kernel","kernelsu-added","integrated-into-provider-kernel"} for x in report["changes"]) else "inspected"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
