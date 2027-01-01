#!/usr/bin/env python3
"""Auto-detect and build supported Android/kernel/module source trees for Jarvis."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, subprocess, sys, textwrap, urllib.request, zipfile
from pathlib import Path

SKIP = {".git", ".gradle", ".idea", "node_modules", "out", "build", ".repo", ".cache"}
def run(cmd, cwd=None, env=None, log=None, check=True):
    print("+", " ".join(map(str, cmd)), flush=True)
    p = subprocess.run(list(map(str, cmd)), cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if log:
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8", errors="replace") as f:
            f.write("$ " + " ".join(map(str, cmd)) + "\n" + (p.stdout or "") + "\n")
    print(p.stdout or "", end="", flush=True)
    if check and p.returncode:
        raise RuntimeError("Command failed with exit code " + str(p.returncode) + ": " + " ".join(map(str, cmd)))
    return p

def files_under(root: Path, names=None, max_depth=7):
    found=[]
    for base, dirs, files in os.walk(root):
        rel=Path(base).relative_to(root)
        depth=len(rel.parts)
        dirs[:] = [d for d in dirs if d not in SKIP and depth < max_depth]
        if names is None or any(n in files for n in names):
            found.append(Path(base))
    return found

def locate(root: Path, predicate):
    for p in files_under(root):
        try:
            if predicate(p):
                return p
        except OSError:
            continue
    return None

def kleaf_signature(path: Path) -> bool:
    """Identify a Kleaf/Bazel Android kernel workspace without confusing generic Bazel repos."""
    build_files = [path / "BUILD.bazel", path / "BUILD", path / "common/BUILD.bazel", path / "common/BUILD"]
    has_bazel = any(p.is_file() for p in build_files) and any((path / marker).exists() for marker in ("WORKSPACE", "WORKSPACE.bazel", "MODULE.bazel", ".bazelversion", "tools/bazel"))
    kleaf_tree = (path / "build/kernel/kleaf").is_dir() or (path / "kleaf").is_dir() or (path / "tools/bazel").is_file()
    return has_bazel and kleaf_tree

def detect_task(root: Path, requested: str) -> tuple[str, Path]:
    if requested != "auto":
        selectors = {
            "kernel": lambda p: (p / "Makefile").is_file() and (any((p / n).is_dir() for n in ("arch/arm64/configs","common/arch/arm64/configs","aosp/arch/arm64/configs","kernel/arch/arm64/configs")) or kleaf_signature(p)),
            "android-app": lambda p: any((p / n).exists() for n in ("settings.gradle", "settings.gradle.kts")) and any((p / n).exists() for n in ("build.gradle", "build.gradle.kts")),
            "zygisk": lambda p: (p / "module.prop").is_file() and any((p / n).exists() for n in ("Android.mk", "jni/Android.mk", "CMakeLists.txt")),
            "kpm": lambda p: (p / "kpms").is_dir() and any(x.is_file() for x in (p / "kpms").rglob("Makefile")),
            "module-zip": lambda p: (p / "module.prop").is_file(),
        }
        root_found = locate(root, selectors[requested])
        if requested == "kpm" and not root_found:
            root_found = locate(root, lambda p: (p / "Makefile").is_file() and p.name.lower() in {"kpms", "kpm"})
        if not root_found:
            raise RuntimeError("The source was downloaded, but no supported " + requested + " project layout was found. Check that you supplied the source archive/repository, not a release notes or browser page.")
        return requested, root_found
    candidates = [
        ("kernel", lambda p: (p / "Makefile").is_file() and (any((p / n).is_dir() for n in ("arch/arm64/configs","common/arch/arm64/configs","aosp/arch/arm64/configs","kernel/arch/arm64/configs")) or kleaf_signature(p))),
        ("android-app", lambda p: any((p / n).exists() for n in ("settings.gradle", "settings.gradle.kts")) and any((p / n).exists() for n in ("build.gradle", "build.gradle.kts"))),
        ("zygisk", lambda p: (p / "module.prop").is_file() and any((p / n).exists() for n in ("Android.mk", "jni/Android.mk", "CMakeLists.txt"))),
        ("kpm", lambda p: (p / "kpms").is_dir() and any(x.is_file() for x in (p / "kpms").rglob("Makefile"))),
        ("module-zip", lambda p: (p / "module.prop").is_file()),
    ]
    matches=[]
    for name, pred in candidates:
        p=locate(root, pred)
        if p:
            matches.append((name,p))
    if not matches:
        raise RuntimeError("Jarvis could not identify the project type automatically. Choose Android app, Kernel, Zygisk, KPM or Module ZIP explicitly.")
    if len(matches)>1:
        prefer=[x for x in matches if x[0] in {"kernel","android-app","zygisk","kpm"}]
        if len(prefer)==1:
            return prefer[0]
        raise RuntimeError("This source contains multiple buildable projects: " + ", ".join(x[0] for x in matches) + ". Choose the intended build type.")
    return matches[0]

def copy_files(paths, output: Path, root: Path):
    for source in paths:
        if not source.exists() or not source.is_file():
            continue
        rel = source.name if source.parent == root else source.relative_to(root)
        target = output / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

def kleaf_build(src: Path, out: Path, args, log: Path, metadata):
    """Compile an Android kernel using the repository's own Kleaf/Bazel launcher."""
    candidates=[]
    for build_file in list(src.rglob("BUILD")) + list(src.rglob("BUILD.bazel")):
        if any(part in SKIP for part in build_file.parts) or build_file.stat().st_size>2_000_000:
            continue
        try: text=build_file.read_text(encoding="utf-8",errors="ignore")
        except OSError: continue
        if re.search(r'name\s*=\s*["\']kernel_aarch64_dist["\']',text):
            rel=build_file.parent.relative_to(src).as_posix()
            label="//"+(rel if rel!="." else "")+":kernel_aarch64_dist"
            candidates.append(label)
    candidates=sorted(set(candidates))
    target=args.target.strip()
    if target and target.startswith("//"):
        selected=target
    elif len(candidates)==1:
        selected=candidates[0]
    elif len(candidates)>1:
        (out/"kleaf-target-discovery.txt").write_text("Kleaf dist targets found:\n"+"\n".join(candidates)+"\n",encoding="utf-8")
        raise RuntimeError("More than one Kleaf dist target was found. Jarvis saved kleaf-target-discovery.txt; the build was not guessed.")
    else:
        raise RuntimeError("This looks like a Bazel kernel workspace, but Jarvis could not find a unique kernel_aarch64_dist target. Check the workspace BUILD files.")
    if not selected.startswith("//") or ".." in selected:
        raise RuntimeError("Invalid Kleaf target. Use an exact //package:target label discovered from the source.")
    launcher=src/"tools/bazel"
    if launcher.is_file():
        launcher.chmod(launcher.stat().st_mode | 0o111)
        command=[str(launcher)]
    elif shutil.which("bazel"):
        command=[shutil.which("bazel")]
    else:
        raise RuntimeError("Kleaf workspace detected but no tools/bazel wrapper or Bazel executable is available on the runner.")
    if args.mode=="inspect":
        (out/"kleaf-target-discovery.txt").write_text("Selected Kleaf dist target: "+selected+"\nLauncher: "+str(launcher if launcher.is_file() else command[0])+"\n",encoding="utf-8")
        return {"build_state":"inspection-only","build_system":"kleaf-bazel","target":selected}
    dest=Path(os.environ.get("RUNNER_TEMP",str(out.parent)))/"kleaf-dist"
    dest.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy()
    env.update({"KLEAF_DOWNLOAD_BUILD_TOOLS":"1"})
    run(command+["run",selected,"--","--destdir="+str(dest)],cwd=src,env=env,log=log)
    files=[p for p in dest.rglob("*") if p.is_file()]
    if not files:
        raise RuntimeError("Kleaf completed but produced no distribution files in "+str(dest))
    copied=[]
    for item in files:
        rel=item.relative_to(dest)
        target_file=out/"kernel-output"/rel
        target_file.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(item,target_file)
        copied.append(str(rel))
    metadata.update({"build_state":"compiled","build_system":"kleaf-bazel","architecture":"arm64","kleaf_target":selected,"output_files":copied})
    return metadata

RUST_GATES = re.compile(
    r"(?m)^(?:# )?CONFIG_(?:CC_VERSION_TEXT|HAVE_RUST|RUST|RUST_IS_AVAILABLE|RUSTC_VERSION|RUSTC_LLVM_VERSION|"
    r"RUSTC_SUPPORTS_ARM64|MODVERSIONS|GENDWARFKSYMS|CFI_CLANG|HAVE_CFI_ICALL_NORMALIZE_INTEGERS_RUSTC|"
    r"KASAN\w*|GCOV_KERNEL|DEBUG_INFO_BTF|PAHOLE_VERSION|PAHOLE_HAS_LANG_EXCLUDE|LTO_NONE|LTO_CLANG\w*|"
    r"SHADOW_CALL_STACK|UNWIND_PATCH_PAC_INTO_SCS|RANDSTRUCT\w*|CALL_PADDING)\b.*$"
)


def report_rust_state(config_file: Path, stage: str) -> None:
    """Say after each config stage whether Rust is still on, so a drop can be traced."""
    text = config_file.read_text(encoding="utf-8", errors="ignore") if config_file.is_file() else ""
    state = "on" if re.search(r"(?m)^CONFIG_RUST=y$", text) else "off"
    print("Rust support after " + stage + ": " + state, flush=True)


def require_rust_if_provider_does(defconfig: Path, final_config: str) -> None:
    """Stop when olddefconfig silently dropped the Rust support the provider enables.

    That happens when rustc, bindgen or rust-src is missing. The build would
    still finish, but without the Rust drivers the ROM expects.
    """
    if not defconfig.is_file():
        return
    wanted = re.search(r"(?m)^CONFIG_RUST=y$", defconfig.read_text(encoding="utf-8", errors="ignore"))
    if wanted and not re.search(r"(?m)^CONFIG_RUST=y$", final_config):
        raise RuntimeError(
            "This kernel enables CONFIG_RUST, but it did not survive olddefconfig, so compilation "
            "was not started. The Rust settings and toolchain check printed above show which "
            "requirement failed."
        )


def kernel_make_environment(profile_build: dict, environ) -> dict:
    """Return the variables kernel make runs with for this device profile."""
    env = dict(environ)
    # The workflow's TARGET input names a defconfig or folder. bindgen reads TARGET
    # as a compiler target triple, fails on it, and Rust support is silently dropped.
    env.pop("TARGET", None)
    env.update({
        "ARCH": "arm64", "SUBARCH": "arm64",
        "LLVM": "1" if profile_build.get("llvm", True) else "0",
        "LLVM_IAS": "1" if profile_build.get("llvm", True) else "0",
        "CROSS_COMPILE": str(profile_build.get("cross_compile") or "aarch64-linux-gnu-"),
        "CROSS_COMPILE_ARM32": str(profile_build.get("cross_compile_arm32") or "arm-linux-gnueabihf-"),
    })
    if profile_build.get("msm_arch"):
        env["MSM_ARCH"] = str(profile_build["msm_arch"])
    if profile_build.get("variant"):
        env["VARIANT"] = str(profile_build["variant"])
    kernel_cflags = [str(flag).strip() for flag in profile_build.get("kernel_cflags", []) if str(flag).strip()]
    if kernel_cflags:
        env["KCFLAGS"] = " ".join(x for x in [env.get("KCFLAGS", "").strip(), *kernel_cflags] if x)
    return env


def rom_config_fragments(board_file: str) -> list[str]:
    """Return the .config files a ROM's BoardConfig.mk merges on top of its defconfig, in order."""
    names: list[str] = []
    for operator, block in re.findall(r"(?m)^TARGET_KERNEL_CONFIG[ \t]*(\+?:?=)((?:.*\\\n)*.*)", board_file):
        if operator != "+=":
            names = []
        names += [word for word in block.replace("\\\n", " ").split() if word.endswith(".config") and "$" not in word]
    return ["arch/arm64/configs/" + name for name in names]


def read_url(url: str) -> str:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read().decode("utf-8", errors="replace")


def device_config_fragments(profile_build: dict, fetch=read_url) -> tuple[list[str], bool]:
    """Return the fragments to merge and whether they came from the ROM's own board file.

    The ROM decides which files make up its kernel config, and that list changes
    with upgrades. The profile's list is only used when it cannot be read.
    """
    url = str(profile_build.get("rom_board_config") or "")
    if url.startswith("https://"):
        try:
            fragments = rom_config_fragments(fetch(url))
        except OSError as error:
            fragments = []
            print("WARNING: Could not read the ROM's board file: " + str(error))
        if fragments:
            print("Config files taken from the ROM's board file: " + ", ".join(fragments))
            return fragments, True
        print("WARNING: Using the config file list saved in the device profile.")
    return [str(name) for name in profile_build.get("config_fragments", [])], False


def compare_frozen_abi(kbuild_root: Path, outdir: Path) -> dict:
    """Compare exported symbol CRCs with the tree's frozen Android module ABI.

    Vendor modules already on the phone load only when these match. Report only:
    a vendor tree may change its ABI on purpose and ship modules to suit.
    """
    # Linux 6.12 keeps the list under gki/, Linux 6.6 under android/.
    candidates = [kbuild_root / "gki/aarch64/abi.stg", kbuild_root / "android/abi_gki_aarch64.stg"]
    frozen_file = next((path for path in candidates if path.is_file()), None)
    built_file = outdir / "vmlinux.symvers"
    if frozen_file is None or not built_file.is_file():
        return {"status": "not-compared", "reason": "No frozen module ABI or symbol list to compare."}
    frozen = {}
    for block in re.findall(r"^elf_symbol \{$(.*?)^\}$", frozen_file.read_text(errors="replace"), re.M | re.S):
        name = re.search(r'^\s*name: "([^"]+)"', block, re.M)
        crc = re.search(r"^\s*crc: (0x[0-9a-fA-F]+)", block, re.M)
        if name and crc:
            frozen[name.group(1)] = int(crc.group(1), 16)
    built = {}
    for line in built_file.read_text(errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) > 1:
            built[fields[1]] = int(fields[0], 16)
    shared = sorted(set(frozen) & set(built))
    mismatched = [name for name in shared if frozen[name] != built[name]]
    status = "not-compared" if not shared else "mismatch" if mismatched else "match"
    return {"status": status, "compared": len(shared), "mismatched_count": len(mismatched), "mismatched": mismatched[:50]}


def compare_rom_modules(abi_file: Path, outdir: Path) -> dict:
    """Check the built kernel against the drivers inside the ROM itself.

    Every symbol a ROM module takes from the kernel has to be exported with the
    same CRC. Report only, like the frozen ABI comparison.
    """
    built_file = outdir / "vmlinux.symvers"
    if not abi_file.is_file() or not built_file.is_file():
        return {"status": "not-compared", "reason": "No ROM drivers were read for this build."}
    rom = json.loads(abi_file.read_text(encoding="utf-8"))
    imports = rom.get("imports", {})
    built = {}
    for line in built_file.read_text(errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) > 1:
            built[fields[1]] = int(fields[0], 16)
    # Symbols one ROM driver provides to another do not come from the kernel.
    from_modules = set(rom.get("exports", []))
    mismatched = sorted(name for name, crcs in imports.items() if name in built and crcs != [built[name]])
    missing = sorted(name for name in imports if name not in built and name not in from_modules)
    status = "not-compared" if not imports else "mismatch" if mismatched or missing else "match"
    release_file = outdir / "include/config/kernel.release"
    built_for = rom.get("built_for", [])
    if imports and built_for and release_file.is_file():
        series = release_file.read_text().split(".")[:2]
        if all(version.split(".")[:2] != series for version in built_for):
            status = "other-kernel"
    return {
        "status": status, "modules": rom.get("modules", 0), "built_for": built_for,
        "symbols_checked": len(imports),
        "mismatched_count": len(mismatched), "mismatched": mismatched[:50],
        "missing_count": len(missing), "missing": missing[:50],
    }


def kernel_build(src: Path, out: Path, args, log: Path, metadata):
    """Build from the provider's live tree/configuration, then add requested config changes."""
    config_dirs = [
        src / "arch/arm64/configs",
        src / "common/arch/arm64/configs",
        src / "aosp/arch/arm64/configs",
        src / "kernel/arch/arm64/configs",
    ]
    config_dir = next((p for p in config_dirs if p.is_dir()), None)
    kleaf = config_dir is None and kleaf_signature(src)
    if config_dir is None and not kleaf:
        nested = [p for p in src.glob("*/arch/arm64/configs") if p.is_dir()]
        if len(nested) == 1:
            config_dir = nested[0]
        elif len(nested) > 1:
            raise RuntimeError("Multiple ARM64 kernel roots were found. Jarvis did not choose one arbitrarily.")
        else:
            raise RuntimeError("No ARM64 Kbuild config directory or Kleaf workspace was detected.")

    profile_build = metadata.get("device_build_profile", {}) if isinstance(metadata.get("device_build_profile", {}), dict) else {}
    adaptation = {}
    adaptation_path = Path(args.adaptation_report) if getattr(args, "adaptation_report", "") else None
    if adaptation_path and adaptation_path.is_file():
        try: adaptation = json.loads(adaptation_path.read_text(encoding="utf-8"))
        except Exception: adaptation = {}
    susfs_requested = bool(adaptation.get("inspection", {}).get("requested_features", {}).get("susfs")) or bool(
        re.search(r"(?i)\bsus[\s_-]*fs\b|\bsusfs\b", getattr(args, "brief", "")))

    if kleaf:
        if susfs_requested:
            raise RuntimeError(
                "SUSFS is a required build feature, but this source uses Kleaf/Bazel and Jarvis "
                "does not yet have a verified KernelSU-Next + SUSFS configuration path for it. "
                "Compilation is blocked; a plain kernel will not be produced as a SUSFS build."
            )
        return kleaf_build(src, out, args, log, metadata)

    kbuild_root = config_dir.parents[2]
    if not (kbuild_root / "Makefile").is_file():
        kbuild_root = src if (src / "Makefile").is_file() else config_dir.parents[2]
    configs = sorted(
        p.relative_to(config_dir).as_posix()
        for p in config_dir.rglob("*")
        if p.is_file() and (p.name.endswith("_defconfig") or p.name == "defconfig")
    )
    (out / "defconfig-discovery.txt").write_text(
        "ARM64 defconfig candidates\n\n" + ("\n".join(configs) if configs else "(none)") + "\n",
        encoding="utf-8")

    target = args.target.strip().replace("\\", "/")
    target = target.removeprefix("arch/arm64/configs/").strip("/")
    selected = ""
    built_in_defconfig = target == "defconfig"
    provider_default = ""
    profile_build = metadata.get("device_build_profile", {}) if isinstance(metadata.get("device_build_profile", {}), dict) else {}
    # Android common/GKI source packages declare their own intended defconfig
    # in build.config.gki. Respect that provider declaration before guessing
    # from a device codename (for example Onyx ships a GKI kernel, not an onyx_defconfig).
    for build_config in (
        src / "build.config.gki.aarch64", src / "build.config.gki",
        kbuild_root / "build.config.gki.aarch64", kbuild_root / "build.config.gki",
    ):
        if not build_config.is_file():
            continue
        text_config = build_config.read_text(encoding="utf-8", errors="ignore")
        match = re.search(r"(?m)^\s*DEFCONFIG\s*=\s*['\"]?([A-Za-z0-9_./-]+)", text_config)
        if match:
            candidate = match.group(1).removeprefix("arch/arm64/configs/").strip("/")
            if candidate in configs:
                provider_default = candidate
                break
    profile_defconfig = str(profile_build.get("defconfig") or "").removeprefix("arch/arm64/configs/").strip("/")
    if profile_defconfig and profile_defconfig in configs:
        provider_default = profile_defconfig
    if target and not built_in_defconfig:
        selected = target
    elif not target and provider_default:
        selected = provider_default
        metadata["provider_build_config"] = "provider-declared:" + provider_default
    elif not target and args.device:
        device = args.device.lower().strip()
        exact, partial = [], []
        for config in configs:
            stem = Path(config).name
            stem = stem[:-len("_defconfig")] if stem.endswith("_defconfig") else Path(config).stem
            if stem.lower() == device:
                exact.append(config)
            elif device in stem.lower():
                partial.append(config)
        hits = exact or partial
        if len(hits) == 1:
            selected = hits[0]
        elif len(hits) > 1:
            (out / "defconfig-discovery.txt").write_text(
                "Multiple configurations matched device " + args.device + ":\n\n" +
                "\n".join(hits) + "\n", encoding="utf-8")
        elif len(configs) == 1:
            # If upstream renames the device defconfig, the sole available
            # ARM64 defconfig is an unambiguous provider-owned fallback.
            selected = configs[0]
            metadata["provider_build_config"] = "single-available-defconfig-fallback:" + selected
    elif not target and len(configs) == 1:
        selected = configs[0]

    source_configs = [
        kbuild_root / ".config",
        src / ".config",
        kbuild_root / "out/.config",
        src / "out/.config",
    ]
    original_config = next((p for p in source_configs if p.is_file() and p.stat().st_size > 0), None)
    if not original_config and not selected and not built_in_defconfig:
        (out / "DISCOVERY-ONLY.txt").write_text(
            "Source inspection completed. No provider .config and no unique ARM64 defconfig could be selected.\n"
            "The source tree and provider changes were preserved. Jarvis did not reset to a generic defconfig.\n"
            "See defconfig-discovery.txt for available candidates. A device hint can select a unique match.\n",
            encoding="utf-8")
        print("DISCOVERY COMPLETE: " + str(len(configs)) + " defconfigs found; no config reset and no compilation.")
        return {"build_state": "needs-device-config", "architecture": "arm64",
                "defconfigs_found": len(configs), "selected_defconfig": None,
                "provider_config_preserved": False}

    if selected and selected not in configs:
        raise RuntimeError("The selected defconfig " + selected + " was not found in the supplied provider tree. See defconfig-discovery.txt; no fallback defconfig was substituted.")

    if args.mode == "inspect":
        return {"build_state": "inspection-only", "architecture": "arm64",
                "defconfigs_found": len(configs), "selected_defconfig": selected or ("defconfig" if built_in_defconfig else None),
                "provider_config_preserved": bool(original_config), "kbuild_root": str(kbuild_root)}

    build_env = kernel_make_environment(profile_build, os.environ)
    outdir = Path(os.environ.get("RUNNER_TEMP", str(out.parent))) / "kernel-out"
    outdir.mkdir(parents=True, exist_ok=True)

    if original_config:
        shutil.copy2(original_config, outdir / ".config")
        print("Preserving provider .config from " + str(original_config))
        run(["make", "-C", kbuild_root, "O=" + str(outdir), "olddefconfig"], env=build_env, log=log)
        config_origin = str(original_config.relative_to(src)) if src in original_config.parents else str(original_config)
    else:
        defconfig_target = "defconfig" if built_in_defconfig else selected
        run(["make", "-C", kbuild_root, "O=" + str(outdir), defconfig_target], env=build_env, log=log)
        config_origin = "provider-defconfig:" + defconfig_target

    config_file = outdir / ".config"
    if not config_file.is_file():
        raise RuntimeError("Provider config stage did not produce .config. The build stopped before compilation.")
    report_rust_state(config_file, "the provider config")

    # Hardware profile fragments are optional because upstream repositories can
    # rename or remove them on later rebases. Keep the provider defconfig and
    # continue when a fragment disappears rather than blocking compilation.
    applied_profile_fragments = []
    unavailable_profile_fragments = []
    available_profile_fragments = []
    fragment_names, from_rom = device_config_fragments(profile_build)
    for fragment_name in fragment_names:
        fragment = (src / str(fragment_name)).resolve()
        if src.resolve() not in fragment.parents:
            unavailable_profile_fragments.append({"path": str(fragment_name), "reason": "path-outside-source-tree"})
        elif not fragment.is_file():
            unavailable_profile_fragments.append({"path": str(fragment_name), "reason": "not-present-in-current-upstream"})
        else:
            available_profile_fragments.append(fragment)
    if from_rom and unavailable_profile_fragments:
        # A kernel missing part of the ROM's config cannot load the ROM's drivers.
        raise RuntimeError(
            "The ROM's board file names config files this kernel source does not have: "
            + ", ".join(item["path"] for item in unavailable_profile_fragments)
            + ". The source and the ROM do not belong together."
        )
    if available_profile_fragments:
        merge_script = kbuild_root / "scripts/kconfig/merge_config.sh"
        # The ROM's own files are never optional.
        optional_fragments = bool(profile_build.get("optional_config_fragments", False)) and not from_rom
        if merge_script.is_file():
            # Merge into a temporary config state. If an upstream rebase changes
            # this optional fragment, restore the provider defconfig and continue.
            base_config = outdir / ".jarvis-provider-base.config"
            shutil.copy2(config_file, base_config)
            merge_result = run(
                # The ROM lets a later file override an earlier one; -y would keep =y over =m.
                ["bash", merge_script, "-m", "-r", *([] if from_rom else ["-y"]), "-O", outdir, config_file, *available_profile_fragments],
                env=build_env, log=log, check=False
            )
            finalize_result = None
            if merge_result.returncode == 0:
                finalize_result = run(
                    ["make", "-C", kbuild_root, "O=" + str(outdir), "olddefconfig"],
                    env=build_env, log=log, check=False
                )
            if merge_result.returncode == 0 and finalize_result and finalize_result.returncode == 0:
                applied_profile_fragments = [str(path.relative_to(src)) for path in available_profile_fragments]
            else:
                shutil.copy2(base_config, config_file)
                reason = "merge-failed" if merge_result.returncode else "olddefconfig-failed"
                detail = (merge_result.stdout if merge_result.returncode else (finalize_result.stdout if finalize_result else ""))[-1200:]
                unavailable_profile_fragments.extend(
                    {"path": str(path.relative_to(src)), "reason": reason, "detail": detail}
                    for path in available_profile_fragments
                )
                if not optional_fragments:
                    raise RuntimeError("Required device config fragment could not be merged: " + reason + ". The provider defconfig was restored.")
            base_config.unlink(missing_ok=True)
        else:
            unavailable_profile_fragments.extend(
                {"path": str(path.relative_to(src)), "reason": "merge_config_script-missing"}
                for path in available_profile_fragments
            )
            if not optional_fragments:
                raise RuntimeError("Required device config fragment cannot be merged because scripts/kconfig/merge_config.sh is missing.")
    if unavailable_profile_fragments:
        print("WARNING: Optional device profile config fragments were unavailable; the provider defconfig remains active.")
    before_config_hash = hashlib.sha256(config_file.read_bytes()).hexdigest()

    feature_flags = adaptation.get("inspection", {}).get("requested_features", {})
    susfs_requested = bool(feature_flags.get("susfs")) or susfs_requested
    explicit_configs = re.findall(r"\b(CONFIG_[A-Z0-9_]+)\s*=\s*(y|m|n|[0-9]+)\b", getattr(args, "brief", ""))
    config_script = kbuild_root / "scripts/config"
    if not config_script.is_file():
        raise RuntimeError("Kernel source is missing scripts/config; Jarvis will not edit .config with fragile text substitutions.")

    susfs_validation = {
        "requested": bool(susfs_requested), "applied": False,
        "status": "not-requested" if not susfs_requested else "pending",
        "profile": "", "features": [], "feature_states": {}, "warnings": [],
    }
    if susfs_requested:
        ksu_report = adaptation.get("inspection", {}).get("kernelsu", {})
        changes = adaptation.get("changes", [])
        integrated = ksu_report.get("has_susfs") or any(
            item.get("status") in {"already-integrated", "integrated-into-existing-provider-kernelsu", "added-kernelsu-susfs-to-provider-kernel", "integrated-into-provider-kernel"}
            for item in changes
        )
        susfs_options = adaptation.get("susfs_configuration", {})
        selected_features = susfs_options.get("selected_features") or ["SUS_PATH", "SUS_MOUNT", "SUS_KSTAT", "HIDE_KSU_SUSFS_SYMBOLS", "SUS_MAP"]
        feature_map = {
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
        warnings = []
        unknown = sorted(set(selected_features) - set(feature_map))
        if unknown:
            warnings.append("Unknown requested SUSFS feature keys were skipped: " + ", ".join(unknown))
            selected_features = [name for name in selected_features if name in feature_map]
        if not integrated:
            raise RuntimeError(
                "SUSFS was requested, but the source adaptation did not verify a SUSFS-capable "
                "KernelSU Next integration. The kernel build is blocked before compilation."
            )
        # Kconfig discovery reports bare symbol names (KSU_SUSFS_*), while
        # the final .config uses CONFIG_ prefixed names. Normalize both
        # representations once so the post-olddefconfig check actually tests
        # the symbols that the preflight check already verified.
        symbols = {
            str(symbol).removeprefix("CONFIG_")
            for symbol in ksu_report.get("config_symbols", [])
        }
        for change in changes:
            symbols.update(
                str(symbol).removeprefix("CONFIG_")
                for symbol in change.get("config_symbols", [])
            )
        missing = sorted(feature_map[name] for name in selected_features if feature_map[name] not in symbols)
        if missing:
            raise RuntimeError(
                "SUSFS integration is incomplete. Required Kconfig symbols are missing: "
                + ", ".join(missing) + ". The kernel build is blocked before compilation."
            )
        if not selected_features:
            raise RuntimeError("SUSFS was requested but no kernel features were selected. The kernel build is blocked.")
        command = [str(config_script), "--file", str(config_file), "--enable", "KSU", "--enable", "KSU_SUSFS"]
        for feature, symbol in feature_map.items():
            if symbol not in symbols:
                continue
            command += ["--enable" if feature in selected_features else "--disable", symbol]
        configured = run(command, env=build_env, log=log, check=False)
        if configured.returncode:
            raise RuntimeError(
                "SUSFS Kconfig setup failed. No plain-kernel fallback is permitted: "
                + (configured.stdout or "")[-1200:]
            )
        susfs_validation.update({
            "status": "configured-pending-olddefconfig",
            "profile": susfs_options.get("profile", "recommended"),
            "features": selected_features,
            "missing_features": [],
            "warnings": [],
        })
        susfs_validation["applied"] = True

    for name, value in explicit_configs:
        action = "--enable" if value == "y" else "--module" if value == "m" else "--disable" if value == "n" else "--set-val"
        command = [str(config_script), "--file", str(config_file), action, name.removeprefix("CONFIG_")]
        if action == "--set-val":
            command.append(value)
        run(command, env=build_env, log=log)

    run(["make", "-C", kbuild_root, "O=" + str(outdir), "olddefconfig"], env=build_env, log=log)
    final_config = config_file.read_text(encoding="utf-8", errors="ignore")
    report_rust_state(config_file, "the device fragments and root options")
    if selected:
        try:
            require_rust_if_provider_does(config_dir / selected, final_config)
        except RuntimeError:
            print("\n".join(m.group(0) for m in RUST_GATES.finditer(final_config)))
            run(["make", "-C", kbuild_root, "O=" + str(outdir), "rustavailable"], env=build_env, log=log, check=False)
            raise
    finasu_hook_validation = {"requested": False, "backend": "not-requested"}
    if susfs_requested and susfs_validation.get("status") == "configured-pending-olddefconfig":
        core_symbols = ("CONFIG_KSU=y", "CONFIG_KSU_SUSFS=y")
        core_ok = all(re.search(r"(?m)^" + re.escape(symbol) + r"$", final_config) for symbol in core_symbols)
        if not core_ok:
            raise RuntimeError(
                "KernelSU / SUSFS core configuration did not survive olddefconfig. "
                "Compilation is blocked rather than producing a kernel without SUSFS."
            )
        feature_map = {
            "SUS_PATH": "CONFIG_KSU_SUSFS_SUS_PATH",
            "SUS_MOUNT": "CONFIG_KSU_SUSFS_SUS_MOUNT",
            "SUS_KSTAT": "CONFIG_KSU_SUSFS_SUS_KSTAT",
            "SPOOF_UNAME": "CONFIG_KSU_SUSFS_SPOOF_UNAME",
            "ENABLE_LOG": "CONFIG_KSU_SUSFS_ENABLE_LOG",
            "HIDE_KSU_SUSFS_SYMBOLS": "CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
            "SPOOF_CMDLINE_OR_BOOTCONFIG": "CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG",
            "SUS_MAP": "CONFIG_KSU_SUSFS_SUS_MAP",
            "OPEN_REDIRECT": "CONFIG_KSU_SUSFS_OPEN_REDIRECT",
        }
        selected_features = susfs_validation.get("features", [])
        states = {}
        for feature, symbol in feature_map.items():
            if symbol.removeprefix("CONFIG_") not in symbols:
                continue
            enabled = bool(re.search(r"(?m)^" + re.escape(symbol) + r"=y$", final_config))
            states[feature] = "enabled" if enabled else "disabled"
        enabled_selected = [feature for feature in selected_features if states.get(feature) == "enabled"]
        disabled_selected = [feature for feature in selected_features if states.get(feature) != "enabled"]
        susfs_validation.update({
            "status": "applied" if core_ok and not disabled_selected else "partially-applied" if core_ok and enabled_selected else "not-applied",
            "applied": core_ok and bool(enabled_selected),
            "core_symbols_enabled": core_ok,
            "feature_states": states,
            "enabled_features": enabled_selected,
            "skipped_features": disabled_selected,
            "all_requested_features_enabled": core_ok and not disabled_selected and bool(selected_features),
            "unselected_supported_features_disabled": all(state == "disabled" for feature, state in states.items() if feature not in selected_features),
            "kernel_susfs_version": next((item.get("feature_version", "") for item in changes if item.get("feature_version")), ""),
            "kernel_susfs_commit": next((item.get("gitlab_source_commit", "") for item in changes if item.get("gitlab_source_commit")), ""),
        })
        if not susfs_validation["all_requested_features_enabled"]:
            (out / "susfs-config-validation.json").write_text(json.dumps(susfs_validation, indent=2), encoding="utf-8")
            raise RuntimeError(
                "Not every requested SUSFS feature survived olddefconfig: "
                + ", ".join(disabled_selected) + ". Compilation is blocked."
            )
        if not susfs_validation["unselected_supported_features_disabled"]:
            (out / "susfs-config-validation.json").write_text(json.dumps(susfs_validation, indent=2), encoding="utf-8")
            raise RuntimeError("An unselected SUSFS feature remained enabled. Compilation is blocked.")
        (out / "susfs-config-validation.json").write_text(json.dumps(susfs_validation, indent=2), encoding="utf-8")
    elif susfs_requested:
        raise RuntimeError(
            "SUSFS was requested but no verified integration reached the configuration stage. "
            "Compilation is blocked; Jarvis will not silently build a plain kernel."
        )

    finasu_match = re.search(r"(?m)^JARVIS_FINASU_HOOK_BACKEND=(tracepoint|susfs-inline)$", getattr(args, "brief", ""))
    if finasu_match:
        backend = finasu_match.group(1)
        expected = {
            "tracepoint": {
                "CONFIG_KSU_HOOK_TRACEPOINT": "y",
                "CONFIG_KSU_HOOK_SUSFS_INLINE": "n",
            },
            "susfs-inline": {
                "CONFIG_KSU_HOOK_TRACEPOINT": "n",
                "CONFIG_KSU_HOOK_SUSFS_INLINE": "y",
            },
        }[backend]
        states = {}
        for symbol, wanted in expected.items():
            match = re.search(r"(?m)^" + re.escape(symbol) + r"=([ymn])$", final_config)
            actual = match.group(1) if match else "n"
            states[symbol] = actual
            if actual != wanted:
                raise RuntimeError(
                    "FinaSU hook backend selection did not survive olddefconfig: "
                    + symbol + " expected " + wanted + ", got " + actual
                    + ". Compilation was not started."
                )
        if backend == "susfs-inline":
            for symbol in ("CONFIG_ARM64", "CONFIG_KSU", "CONFIG_KSU_SUSFS"):
                if not re.search(r"(?m)^" + re.escape(symbol) + r"=y$", final_config):
                    raise RuntimeError(
                        "FinaSU SUSFS Inline requires " + symbol
                        + "=y (ARM64, built-in KernelSU and SUSFS). Compilation was not started."
                    )
        finasu_hook_validation = {
            "requested": True,
            "backend": backend,
            "config_states": states,
            "built_in_ksu_required": backend == "susfs-inline",
            "arm64_required": backend == "susfs-inline",
            "susfs_required": backend == "susfs-inline",
        }
        (out / "finasu-hook-validation.json").write_text(
            json.dumps(finasu_hook_validation, indent=2), encoding="utf-8"
        )

    final_config_hash = hashlib.sha256(config_file.read_bytes()).hexdigest()

    make_targets = [str(item) for item in profile_build.get("make_targets", []) if str(item).strip()]
    make_command = ["make", "-C", kbuild_root, "O=" + str(outdir), "-j" + str(args.jobs)] + make_targets
    run(make_command, env=build_env, log=log)
    abi_report = compare_frozen_abi(kbuild_root, outdir)
    abi_report["rom_drivers"] = compare_rom_modules(Path(getattr(args, "rom_module_abi", "") or ""), outdir)
    print("ROM driver check: " + json.dumps(abi_report["rom_drivers"]))
    (out / "kmi-report.json").write_text(json.dumps(abi_report, indent=2), encoding="utf-8")
    print("Frozen module ABI check: " + json.dumps(abi_report))
    copied = []
    image_only = profile_build.get("artifact_scope") == "kernel-image-only"
    image_names = ["Image", "Image.gz", "Image.lz4", "Image.gz-dtb", "Image-dtb", "Image.bz2", "Image.zst"]
    if not image_only:
        image_names += ["dtbo.img", "boot.img"]
    for name in image_names:
        for candidate in (outdir / "arch/arm64/boot" / name, kbuild_root / "arch/arm64/boot" / name):
            if candidate.is_file():
                dest = out / "kernel-output" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, dest)
                copied.append(str(dest.relative_to(out)))
                break
    if not image_only:
        dts = outdir / "arch/arm64/boot/dts"
        if dts.is_dir():
            shutil.copytree(dts, out / "kernel-output/arch/arm64/boot/dts", dirs_exist_ok=True)
            copied.append("kernel-output/arch/arm64/boot/dts")
        for pattern in ("*.ko", "vmlinux", "System.map", ".config"):
            for file in outdir.rglob(pattern):
                if file.is_file():
                    dest = out / "kernel-output" / file.relative_to(outdir)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file, dest)
                    copied.append(str(dest.relative_to(out)))
    else:
        if not any(Path(item).name.startswith("Image") for item in copied):
            raise RuntimeError("The kernel build completed but did not produce an ARM64 Image. No Android system or unrelated artifact was packaged.")
    if not copied:
        raise RuntimeError("Compilation exited successfully, but no recognized kernel output was found.")

    result = {
        "build_state": "compiled", "architecture": "arm64",
        "kernel_version": adaptation.get("inspection", {}).get("kernel_version_detected", ""),
        "kbuild_root": str(kbuild_root.relative_to(src)) if kbuild_root != src else ".",
        "selected_defconfig": selected or ("defconfig" if built_in_defconfig else None),
        "provider_config_preserved": bool(original_config),
        "provider_config_origin": config_origin,
        "config_hash_before_requested_changes": before_config_hash,
        "config_hash_after_requested_changes": final_config_hash,
        "requested_susfs": susfs_requested,
        "verified_susfs_config": not susfs_requested or bool(susfs_validation.get("all_requested_features_enabled")) and (bool(susfs_validation.get("unselected_supported_features_disabled"))),
        "susfs_feature_validation": susfs_validation,
        "finasu_hook_validation": finasu_hook_validation,
        "explicit_config_overrides": [{"symbol": name, "value": value} for name, value in explicit_configs],
        "device_profile_fragments_applied": applied_profile_fragments,
        "device_profile_fragments_unavailable": unavailable_profile_fragments,
        "make_targets": make_targets,
        "artifact_scope": profile_build.get("artifact_scope", "full-kernel-build-output"),
        "output_files": copied,
    }
    metadata.update(result)

    return metadata
def android_build(src: Path, out: Path, args, log: Path, metadata):
    wrapper=src/"gradlew"
    gradle="gradle"
    if wrapper.is_file():
        wrapper.chmod(wrapper.stat().st_mode | 0o111)
        gradle="./gradlew"
    elif shutil.which("gradle"):
        gradle="gradle"
    else:
        raise RuntimeError("Gradle wrapper was not supplied and Gradle is not installed.")
    if args.mode=="inspect":
        info=[]
        for p in ("settings.gradle","settings.gradle.kts","build.gradle","build.gradle.kts","gradle/wrapper/gradle-wrapper.properties"):
            f=src/p
            if f.exists(): info.append(p+": "+f.read_text(encoding="utf-8",errors="ignore")[:1200])
        (out/"android-project-inspection.txt").write_text("\n\n".join(info),encoding="utf-8")
        return {"build_state":"inspection-only","gradle_entry":gradle}
    if str(args.run_tests).lower() in {"true", "1", "yes"}:
        run([gradle,"testDebugUnitTest","--no-daemon","--stacktrace"],cwd=src,log=log)
    run([gradle,"assembleDebug","--no-daemon","--stacktrace"],cwd=src,log=log)
    apks=list(src.rglob("*.apk"))
    apks=[p for p in apks if "build" in p.parts]
    if not apks:
        raise RuntimeError("Gradle completed but no APK artifact was found. This project may not be an Android application or may require a custom Gradle task.")
    dest=out/"android-apks"
    dest.mkdir(parents=True,exist_ok=True)
    for apk in apks:
        shutil.copy2(apk,dest/apk.name)
    metadata.update({"build_state":"compiled","apk_count":len(apks),"apk_files":[p.name for p in apks]})
    return metadata

def zygisk_build(src: Path, out: Path, args, log: Path, metadata):
    ndk=os.environ.get("ANDROID_NDK_HOME","")
    if not ndk or not Path(ndk).exists():
        raise RuntimeError("Android NDK was not prepared on the runner.")
    if not (src/"module.prop").is_file():
        raise RuntimeError("Zygisk project needs module.prop at its module root.")
    libs=out/"module/zygisk"
    libs.mkdir(parents=True,exist_ok=True)
    abis=[x.strip() for x in args.abis.split(",") if x.strip()]
    allowed={"arm64-v8a","armeabi-v7a","x86","x86_64"}
    if not abis or set(abis)-allowed:
        raise RuntimeError("Unsupported ABI list. Use arm64-v8a, armeabi-v7a, x86 or x86_64.")
    package_root=out/"module"
    package_root.mkdir(parents=True,exist_ok=True)
    shutil.copy2(src/"module.prop",package_root/"module.prop")
    # Copy only install-time payload; never ship source trees, Gradle files or developer tooling.
    for name in ("customize.sh","service.sh","post-fs-data.sh","uninstall.sh","sepolicy.rule","system","common","META-INF","zygisk","webroot"):
        item=src/name
        if not item.exists(): continue
        destination=package_root/name
        if item.is_dir():
            shutil.copytree(item,destination,dirs_exist_ok=True,ignore=shutil.ignore_patterns(".git","build","out","*.cpp","*.c","*.h","*.hpp","*.mk","Android.mk"))
        elif item.is_file():
            shutil.copy2(item,destination)
    if (src/"Android.mk").exists() or (src/"jni/Android.mk").exists():
        run([str(Path(ndk)/"ndk-build"),"APP_ABI="+",".join(abis),"-j"+str(args.jobs)],cwd=src,log=log)
        so_files=list(src.rglob("*.so"))
        for f in so_files:
            if any(x in SKIP for x in f.parts): continue
            abi=f.parent.name if f.parent.name in allowed else abis[0]
            shutil.copy2(f,libs/(abi+".so"))
    elif (src/"CMakeLists.txt").exists():
        for abi in abis:
            build=Path(os.environ["RUNNER_TEMP"])/("zygisk-cmake-"+abi)
            run(["cmake","-S",src,"-B",build,"-DCMAKE_TOOLCHAIN_FILE="+str(Path(ndk)/"build/cmake/android.toolchain.cmake"),
                 "-DANDROID_ABI="+abi,"-DANDROID_PLATFORM=android-23","-DCMAKE_BUILD_TYPE=Release"],log=log)
            run(["cmake","--build",build,"--parallel",str(args.jobs)],log=log)
            for f in build.rglob("*.so"):
                shutil.copy2(f,libs/(abi+".so"))
    else:
        raise RuntimeError("No Android.mk, jni/Android.mk or CMakeLists.txt was found.")
    produced=list(libs.glob("*.so"))
    if not produced:
        raise RuntimeError("Compilation completed without producing any .so libraries.")
    install_zip=out/"module-install.zip"
    with zipfile.ZipFile(install_zip,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for f in package_root.rglob("*"):
            if f.is_file(): z.write(f,f.relative_to(package_root).as_posix())
    metadata.update({"build_state":"compiled","abis":abis,"native_libraries":[p.name for p in produced],"installable_zip":"module-install.zip"})
    return metadata

def kpm_build(src: Path, out: Path, args, log: Path, metadata):
    tool=os.environ.get("KPM_TOOLCHAIN_BIN","")
    if not tool or not Path(tool).exists():
        raise RuntimeError("The APatch KPM cross-compiler was not prepared.")
    kpms=src/"kpms"
    candidates=sorted(p for p in kpms.iterdir() if p.is_dir() and (p/"Makefile").is_file()) if kpms.is_dir() else []
    if args.target:
        project=(src/args.target).resolve()
        if src.resolve() not in project.parents or not (project/"Makefile").is_file():
            raise RuntimeError("KPM target must be a valid project directory containing a Makefile.")
    elif len(candidates)==1:
        project=candidates[0]
    else:
        (out/"kpm-project-discovery.txt").write_text(
            "KPM projects found:\n"+"\n".join(str(p.relative_to(src)) for p in candidates)+"\n"
            if candidates else "No kpms/<project>/Makefile directory found.\n",encoding="utf-8")
        if args.mode=="inspect":
            return {"build_state":"inspection-only","kpm_projects_found":len(candidates)}
        raise RuntimeError("Jarvis found "+str(len(candidates))+" KPM project directories. Choose one exact directory in Target.")
    if args.mode=="inspect":
        return {"build_state":"inspection-only","kpm_project":str(project.relative_to(src))}
    env=os.environ.copy()
    env["PATH"]=tool+os.pathsep+env.get("PATH","")
    env["TARGET_COMPILE"]="aarch64-none-elf-"
    env["KP_DIR"]=str(src)
    run(["make","clean"],cwd=project,env=env,log=log,check=False)
    run(["make","-j"+str(args.jobs)],cwd=project,env=env,log=log)
    outputs=list(src.rglob("*.kpm"))
    if not outputs:
        raise RuntimeError("The KPM build finished but produced no .kpm file.")
    for f in outputs:
        shutil.copy2(f,out/f.name)
    metadata.update({"build_state":"compiled","kpm_project":str(project.relative_to(src)),"kpm_files":[p.name for p in outputs]})
    return metadata

def module_zip(src: Path, out: Path, args, log: Path, metadata):
    if args.mode=="inspect":
        files=[p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file() and not any(x in SKIP for x in p.parts)]
        (out/"module-file-list.txt").write_text("\n".join(files),encoding="utf-8")
        return {"build_state":"inspection-only","module_files":len(files)}
    module_root=out/"module-files"
    module_root.mkdir(parents=True,exist_ok=True)
    for p in src.rglob("*"):
        if any(x in SKIP for x in p.parts) or not p.is_file():
            continue
        rel=p.relative_to(src)
        dst=module_root/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(p,dst)
        if p.name.endswith(".sh"):
            test=subprocess.run(["bash","-n",str(p)],capture_output=True,text=True)
            if test.returncode:
                raise RuntimeError("Shell syntax error in "+str(rel)+": "+test.stderr[:1000])
    if not (module_root/"module.prop").is_file():
        raise RuntimeError("module.prop was not included in the packaged module.")
    install_zip=out/"module-install.zip"
    with zipfile.ZipFile(install_zip,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in module_root.rglob("*"):
            if p.is_file():
                z.write(p,p.relative_to(module_root).as_posix())
    metadata.update({"build_state":"packaged","module_files":sum(1 for p in module_root.rglob("*") if p.is_file()),"installable_zip":"module-install.zip"})
    return metadata


JARVIS_ROOT = Path(__file__).resolve().parent.parent


def profile_codename(device: str, profile_file: Path = JARVIS_ROOT / "config/device-profiles.json") -> str:
    """Return the real device codename for a name or alias, or "" when unknown.

    The flashing device gate compares against ro.product.device, so "POCO F7"
    has to become "onyx" before it is written into an installer.
    """
    wanted = re.sub(r"[^a-z0-9]+", "", (device or "").lower())
    if not wanted:
        return ""
    try:
        devices = json.loads(profile_file.read_text(encoding="utf-8")).get("devices", {})
    except (OSError, ValueError):
        return ""
    for key, profile in devices.items():
        names = [key, profile.get("codename", ""), *profile.get("aliases", [])]
        if any(re.sub(r"[^a-z0-9]+", "", str(name).lower()) == wanted for name in names):
            return str(profile.get("codename") or key)
    return ""


def image_kernel_series(image: Path) -> str:
    """Read "6.6" style series from the banner inside an uncompressed Image."""
    match = re.search(rb"Linux version (\d+)\.(\d+)\.\d+", image.read_bytes())
    return f"{match.group(1).decode()}.{match.group(2).decode()}" if match else ""


def package_anykernel3(src: Path, out: Path, args, metadata):
    """Create a device-scoped AnyKernel ZIP.

    A provider's own AnyKernel directory is always preferred. When the kernel
    source ships none, the Jarvis installer is combined with the AnyKernel3
    tools given by --anykernel-template, but only for a profiled device.
    """
    profile = metadata.get("device_build_profile", {}) if isinstance(metadata.get("device_build_profile", {}), dict) else {}
    requested_device = str(getattr(args, "device", "") or profile.get("device_codename") or "").strip()
    codename = profile_codename(requested_device)
    anykernel_candidates = [src / "AnyKernel3", src / "AnyKernel", src / "anykernel3", src / "anykernel"]
    anykernel = next((path for path in anykernel_candidates if (path / "anykernel.sh").is_file()), None)
    template = None
    if anykernel is None:
        template_value = str(getattr(args, "anykernel_template", "") or "")
        template = Path(template_value) if template_value else None
        if template is None or not (template / "tools/ak3-core.sh").is_file() or not codename:
            metadata["anykernel_package"] = {
                "available": False,
                "reason": "No provider AnyKernel3 installer was supplied and no verified template applies to this device; the compiled kernel Image remains available."
            }
            return metadata

    output_dir = out / "kernel-output"
    preferences = ("Image.gz-dtb", "Image.gz", "Image", "Image.lz4")
    kernel = next((output_dir / name for name in preferences if (output_dir / name).is_file()), None)
    if kernel is None:
        metadata["anykernel_package"] = {
            "available": False,
            "reason": "No recognized compiled ARM64 kernel image was found."
        }
        return metadata

    device_slug = codename or re.sub(r"[^a-z0-9]+", "_", requested_device.lower()).strip("_")
    package = out / "anykernel3-package"
    shutil.rmtree(package, ignore_errors=True)
    if template is None:
        shutil.copytree(anykernel, package, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", ".github", "README*", "*.md", "build", "out", "*.o", "*.ko"))
    else:
        series = image_kernel_series(kernel)
        if not series:
            metadata["anykernel_package"] = {
                "available": False,
                "reason": "The compiled Image carries no readable Linux version banner, so a series-guarded installer was not created."
            }
            return metadata
        package.mkdir(parents=True)
        for part in ("META-INF", "tools"):
            shutil.copytree(template / part, package / part, symlinks=True)
        if (template / "LICENSE").is_file():
            shutil.copy2(template / "LICENSE", package / "LICENSE")
        text = (JARVIS_ROOT / "config/anykernel3/anykernel.sh").read_text(encoding="utf-8")
        (package / "anykernel.sh").write_text(text.replace("@KERNEL_SERIES@", series), encoding="utf-8")

    installer = package / "anykernel.sh"
    installer_text = installer.read_text(encoding="utf-8", errors="ignore")
    device_fields = list(re.finditer(r"(?m)^device\.name[1-5]=.*$", installer_text))
    device_gate_applied = False
    if device_slug and device_fields:
        installer_text = re.sub(r"(?m)^do\.devicecheck=.*$", "do.devicecheck=1", installer_text, count=1)
        if "do.devicecheck=1" not in installer_text:
            installer_text = re.sub(r"(?m)^", "do.devicecheck=1\n", installer_text, count=1)
        for index in range(1, 6):
            value = device_slug if index == 1 else ""
            pattern = rf"(?m)^device\.name{index}=.*$"
            replacement = "device.name" + str(index) + "=" + value
            if re.search(pattern, installer_text):
                installer_text = re.sub(pattern, replacement, installer_text, count=1)
        device_gate_applied = True
    installer.write_text(installer_text, encoding="utf-8")
    syntax = subprocess.run(["bash", "-n", str(installer)], capture_output=True, text=True)
    if syntax.returncode:
        raise RuntimeError("Provider AnyKernel3 installer failed bash syntax validation: " + syntax.stderr[:1200])

    for name in preferences:
        target = package / name
        if target.exists():
            target.unlink()
    shutil.copy2(kernel, package / kernel.name)
    archive_name = "AnyKernel3-" + (device_slug or "provider") + ".zip"
    archive = out / archive_name
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for item in package.rglob("*"):
            if item.is_file():
                z.write(item, item.relative_to(package).as_posix())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (out / (archive_name + ".sha256")).write_text(
        digest + "  " + archive_name + "\n", encoding="utf-8"
    )
    metadata["anykernel_package"] = {
        "available": True,
        "file": archive.name,
        "sha256": digest,
        "kernel_image": kernel.name,
        "device_gate": [device_slug] if device_gate_applied else [],
        "device_gate_applied": device_gate_applied,
        "provider_template_directory": str(anykernel.relative_to(src)) if template is None else "",
        "installer": ("Provider AnyKernel installer with original boot/init_boot flashing logic retained"
                      if template is None else
                      "Jarvis GKI installer on AnyKernel3 tools: replaces only the kernel inside boot, keeps the ramdisk"),
        "flashes_automatically": False,
        "note": "Flashable recovery ZIP only. The raw Image is also preserved separately."
    }
    return metadata

def static_security_review(src: Path, out: Path, strict_shell: bool = True):
    """Heuristic scan of a source tree.

    strict_shell stops the build on a script that does not parse, which is right
    when the project's scripts are what gets shipped. A kernel tree carries
    hundreds of upstream helper and test scripts that are never shipped, so for
    kernels the same failures are reported without discarding a compiled build.
    """
    findings=[]
    patterns=[
        ("pipe-to-shell",re.compile(r"\b(curl|wget)\b[^\n|]*\|\s*(sh|bash)\b",re.I)),
        ("world-writable-permissions",re.compile(r"\bchmod\s+(-R\s+)?777\b",re.I)),
        ("raw-block-device-write",re.compile(r"(/dev/block/|/dev/(mmcblk|sd[a-z]))",re.I)),
        ("destructive-root-delete",re.compile(r"\brm\s+-rf\s+/(?:\s|$)",re.I)),
        ("selinux-disable",re.compile(r"\bsetenforce\s+0\b",re.I)),
    ]
    count=0
    for p in src.rglob("*"):
        if not p.is_file() or any(x in SKIP for x in p.parts) or p.stat().st_size>2_000_000:
            continue
        if p.suffix.lower() not in {".sh",".prop",".rc",".service",".txt",".py",".mk",".bp"} and p.name not in {"module.prop","customize.sh","service.sh","post-fs-data.sh"}:
            continue
        try: text=p.read_text(encoding="utf-8",errors="ignore")
        except OSError: continue
        for no,line in enumerate(text.splitlines(),1):
            for label,regex in patterns:
                if regex.search(line):
                    findings.append(f"{label}: {p.relative_to(src)}:{no}: {line.strip()[:240]}")
                    count+=1
                    if count>=250: break
            if count>=250: break
        if count>=250: break

    shell_checked=[]
    shell_skipped=[]
    shell_failed=[]
    for p in src.rglob("*.sh"):
        if not p.is_file() or any(x in SKIP for x in p.parts) or p.stat().st_size>1_000_000:
            continue
        try:
            shebang=p.open("r",encoding="utf-8",errors="ignore").readline().strip()
        except OSError:
            shell_skipped.append(str(p.relative_to(src))+" (unreadable)")
            continue
        if not shebang.startswith("#!"):
            shell_skipped.append(str(p.relative_to(src))+" (no interpreter declared)")
            continue
        # Follow the script's declared shell. Enable Bash extglob before parsing:
        # Bash parses the entire file before executing a later "shopt -s extglob".
        tokens=shebang[2:].strip().split()
        names=[Path(token).name for token in tokens if not token.startswith("-")]
        if "bash" in names:
            command=["bash","-O","extglob","-n",str(p)]
        elif "dash" in names:
            command=["dash","-n",str(p)]
        elif "sh" in names or "ash" in names:
            command=["sh","-n",str(p)]
        else:
            shell_skipped.append(str(p.relative_to(src))+" (unsupported interpreter: "+shebang+")")
            continue
        check=subprocess.run(command,capture_output=True,text=True)
        if check.returncode:
            if strict_shell:
                raise RuntimeError(
                    "Shell syntax check failed for "+str(p.relative_to(src))
                    +" using "+command[0]+": "+check.stderr[:500]
                )
            shell_failed.append(str(p.relative_to(src))+" ("+command[0]+")")
            continue
        shell_checked.append(str(p.relative_to(src)))

    report=["Jarvis static security review",
            "This is heuristic triage, not a penetration test or safety certification.",""]
    report += findings if findings else ["No matches for the limited high-risk patterns were found."]
    report.append("")
    report.append("Shell syntax checks passed: "+str(len(shell_checked)))
    if shell_skipped:
        report.append("Shell syntax checks skipped (interpreter not safely identified): "+str(len(shell_skipped)))
        report.extend("  - "+item for item in shell_skipped[:30])
    if shell_failed:
        report.append("Shell syntax warnings in upstream scripts that are not part of the artifact: "+str(len(shell_failed)))
        report.extend("  - "+item for item in shell_failed[:30])
    (out/"security-review.txt").write_text("\n".join(report)+"\n",encoding="utf-8")
    return len(findings)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",required=True)
    ap.add_argument("--task",default="auto",choices=["auto","android-app","kernel","zygisk","kpm","module-zip"])
    ap.add_argument("--mode",default="auto",choices=["auto","inspect","build"])
    ap.add_argument("--device",default="")
    ap.add_argument("--target",default="")
    ap.add_argument("--abis",default="arm64-v8a")
    ap.add_argument("--jobs",default="2")
    ap.add_argument("--run-tests",default="false")
    ap.add_argument("--output",required=True)
    ap.add_argument("--brief",default="")
    ap.add_argument("--adaptation-report",default="")
    ap.add_argument("--rom-module-abi",default="")
    ap.add_argument("--source-metadata",default="")
    ap.add_argument("--anykernel-template",default="")
    args=ap.parse_args()
    src=Path(args.source).resolve()
    out=Path(args.output).resolve()
    if not src.is_dir(): raise SystemExit("Source directory does not exist.")
    if args.jobs not in {"1","2","3","4"}: raise SystemExit("Build jobs must be between 1 and 4.")
    out.mkdir(parents=True,exist_ok=True)
    (out/"build.log").write_text("",encoding="utf-8")
    source_meta={}
    if args.source_metadata and Path(args.source_metadata).is_file():
        try: source_meta=json.loads(Path(args.source_metadata).read_text(encoding="utf-8"))
        except Exception: source_meta={}
    source_restore_failed = source_meta.get("kernel_source_ready") is False
    binary_reference_only = source_meta.get("source_kind") in {"rom-package", "kernel-image", "opaque-input"}
    if args.task == "kernel" and (binary_reference_only or source_restore_failed):
        restore_report = source_meta.get("source_restore", {})
        metadata={
            "requested_task":"kernel","detected_task":"kernel",
            "build_state":"needs-kernel-source",
            "source_kind":source_meta.get("source_kind"),
            "source_profile":source_meta.get("source_profile", "binary-reference"),
            "provider_rom_kernel_preserved":(src/"rom-reference").is_dir(),
            "compilation_started":False,
            "kernel_source_ready":False,
            "source_resolution":source_meta.get("source_resolution", source_meta.get("source_discovery", {})),
            "source_restore":restore_report,
            "message":"No buildable kernel source tree was restored. ROM/kernel version mismatches do not block a resolved device provider branch; this report means no source was obtained or the fetched repository did not expose a recognized ARM64 Kbuild/Kleaf layout. No unrelated kernel was substituted.",
            "source_revision":source_meta.get("source_revision_or_digest","unknown")
        }
        (out/"build-metadata.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
        archive=out.parent/"jarvis-build-output.zip"
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for p in out.rglob("*"):
                if p.is_file() and p != archive: z.write(p,p.relative_to(out.parent))
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        (out.parent/"jarvis-build-output.zip.sha256").write_text(digest+"  jarvis-build-output.zip\n",encoding="utf-8")
        print("Kernel source was not resolved; compact ROM inspection evidence was retained without packaging the ROM into the build artifact.")
        print(json.dumps(metadata,indent=2))
        return
    task, project=detect_task(src,args.task)
    print("Detected build type:",task)
    print("Project root:",project)
    metadata={"requested_task":args.task,"detected_task":task,"project_root":str(project.relative_to(src)) if project!=src else ".","source_revision":os.environ.get("SOURCE_REVISION","unknown")}
    if source_meta.get("source_resolution"):
        metadata["source_resolution"] = source_meta["source_resolution"]
    if source_meta.get("device_build_profile"):
        metadata["device_build_profile"] = source_meta["device_build_profile"]
    log=out/"build.log"
    if task=="kernel":
        metadata=kernel_build(project,out,args,log,metadata)
        if metadata.get("build_state") == "compiled":
            metadata=package_anykernel3(project,out,args,metadata)
    elif task=="android-app": metadata=android_build(project,out,args,log,metadata)
    elif task=="zygisk": metadata=zygisk_build(project,out,args,log,metadata)
    elif task=="kpm": metadata=kpm_build(project,out,args,log,metadata)
    elif task=="module-zip": metadata=module_zip(project,out,args,log,metadata)
    findings=static_security_review(project,out,strict_shell=task!="kernel")
    metadata["static_review_findings"]=findings
    metadata["review_note"]="Heuristic source scan only; not a full security audit or device test."
    (out/"build-metadata.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
    # Package module or kernel outputs without nesting the archive inside itself.
    archive=out.parent/"jarvis-build-output.zip"
    with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in out.rglob("*"):
            if p.is_file() and p != archive:
                z.write(p,p.relative_to(out.parent))
    digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    (out.parent/"jarvis-build-output.zip.sha256").write_text(digest+"  jarvis-build-output.zip\n",encoding="utf-8")
    print("Build metadata:",json.dumps(metadata,indent=2))
    print("Artifact:",archive)
    print("SHA256:",digest)
if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("BUILD FAILED:",str(exc),file=sys.stderr)
        raise SystemExit(1)
