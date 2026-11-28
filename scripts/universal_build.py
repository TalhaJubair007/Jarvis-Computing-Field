#!/usr/bin/env python3
"""Auto-detect and build supported Android/kernel/module source trees for Jarvis."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, subprocess, sys, textwrap, zipfile
from pathlib import Path
try:
    from kernel_toolchain import resolve_kernel_toolchain, diagnose_failure
    from recovery_engine import run_recoverable, validate_artifacts
    from susfs_options import build_feature_plan as build_susfs_feature_plan
except ModuleNotFoundError:
    from scripts.kernel_toolchain import resolve_kernel_toolchain, diagnose_failure
    from scripts.recovery_engine import run_recoverable, validate_artifacts
    from scripts.susfs_options import build_feature_plan as build_susfs_feature_plan

SKIP = {".git", ".gradle", ".idea", "node_modules", "out", "build", ".repo", ".cache"}
def run(cmd, cwd=None, env=None, log=None, check=True):
    """Run every build subprocess through Jarvis's mandatory recovery engine."""
    command = list(map(str, cmd))
    executable = Path(command[0]).name.lower() if command else "unknown"
    context = {
        "make": "kernel-kbuild", "gmake": "kernel-kbuild",
        "gradle": "android-gradle", "gradlew": "android-gradle",
        "cmake": "native-cmake", "ninja": "native-ninja",
        "ndk-build": "zygisk-ndk", "bash": "maintainer-script",
        "zip": "artifact-package"
    }.get(executable, "build-" + executable)
    log_path = Path(log) if log else None
    report_path = (log_path.parent / ("recovery-" + re.sub(r"[^a-z0-9-]+", "-", context) + ".json")) if log_path else None
    return run_recoverable(command, cwd=cwd, env=env, log=log, check=check,
                           context=context, report_path=report_path, retries=2)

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

def kernel_build(src: Path, out: Path, args, log: Path, metadata):
    """Build from the provider's live tree/configuration, then add requested config changes."""
    advanced = getattr(args, "advanced_options_data", {}) or {}
    requested_system = advanced.get("kernel_build_system", "auto")
    requested_toolchain = advanced.get("kernel_toolchain", getattr(args, "toolchain", "auto"))
    requested_compiler = advanced.get("kernel_compiler_version", "")
    requested_llvm_ias = advanced.get("kernel_llvm_ias", "auto")
    jobs = int(advanced.get("kernel_jobs", args.jobs))
    make_args = advanced.get("kernel_make_args", [])
    config_dirs = [
        src / "arch/arm64/configs",
        src / "common/arch/arm64/configs",
        src / "aosp/arch/arm64/configs",
        src / "kernel/arch/arm64/configs",
    ]
    config_dir = next((p for p in config_dirs if p.is_dir()), None)
    detected_kleaf = config_dir is None and kleaf_signature(src)
    if requested_system in {"kleaf","bazel"}:
        if not kleaf_signature(src):
            raise RuntimeError("Guided build-system override requested "+requested_system+", but this source does not contain a recognized Kleaf/Bazel kernel workspace.")
        kleaf = True
    elif requested_system == "kbuild":
        if config_dir is None:
            raise RuntimeError("Guided build-system override requested Kbuild, but no ARM64 Kbuild config directory was found.")
        kleaf = False
    elif requested_system == "custom":
        script = advanced.get("kernel_build_script", "")
        allow = advanced.get("allow_maintainer_build_script", False)
        if not script or not allow:
            raise RuntimeError("Custom kernel build scripts require both kernel_build_script and allow_maintainer_build_script=true. No maintainer script was executed.")
        script_path = (src / script).resolve()
        if src.resolve() not in script_path.parents or not script_path.is_file():
            raise RuntimeError("The selected custom build script is missing or outside the source tree.")
        if args.mode == "inspect":
            return {"build_state":"inspection-only","build_system":"custom","script":script}
        env = os.environ.copy()
        env["ARCH"] = "arm64"
        env["SUBARCH"] = "arm64"
        run(["bash",str(script_path)],cwd=src,env=env,log=log)
        files = [p for p in src.rglob("*") if p.is_file() and (p.name in {"Image","Image.gz","Image.lz4","boot.img","dtbo.img"} or p.suffix==".zip")]
        if not files:
            raise RuntimeError("The custom maintainer build script completed but no recognized kernel artifacts were found.")
        dest=out/"kernel-output"
        dest.mkdir(parents=True,exist_ok=True)
        copied=[]
        for item in files:
            if any(part in SKIP for part in item.parts): continue
            target=item.relative_to(src)
            (dest/target).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(item,dest/target)
            copied.append(str(target))
        return {"build_state":"compiled","build_system":"custom","script":script,"output_files":copied}
    else:
        kleaf = detected_kleaf
    if config_dir is None and not kleaf:
        nested = [p for p in src.glob("*/arch/arm64/configs") if p.is_dir()]
        if len(nested) == 1:
            config_dir = nested[0]
        elif len(nested) > 1:
            raise RuntimeError("Multiple ARM64 kernel roots were found. Jarvis did not choose one arbitrarily.")
        else:
            raise RuntimeError("No ARM64 Kbuild config directory or Kleaf workspace was detected.")

    adaptation = {}
    adaptation_path = Path(args.adaptation_report) if getattr(args, "adaptation_report", "") else None
    if adaptation_path and adaptation_path.is_file():
        try: adaptation = json.loads(adaptation_path.read_text(encoding="utf-8"))
        except Exception: adaptation = {}
    susfs_requested = bool(adaptation.get("inspection", {}).get("requested_features", {}).get("susfs")) or bool(
        re.search(r"(?i)\bsus[\s_-]*fs\b|\bsusfs\b", getattr(args, "brief", "")))

    susfs_feature_plan = None
    if susfs_requested:
        ksu_report = adaptation.get("inspection", {}).get("kernelsu", {})
        preferred_kconfig = str(ksu_report.get("kconfig", "") or "")
        susfs_feature_plan = build_susfs_feature_plan(
            src,
            preferred_kconfig=preferred_kconfig,
            profile=str(advanced.get("susfs_profile", "auto-hide") or "auto-hide"),
            feature_overrides=advanced.get("susfs_features", {}) or {},
            allow_experimental=bool(advanced.get("susfs_allow_experimental", False)),
        )
        (out / "susfs-feature-selection.json").write_text(
            json.dumps(susfs_feature_plan, indent=2), encoding="utf-8"
        )
        (out / "susfs-config.fragment").write_text(
            "".join("CONFIG_" + symbol + "=" + value + "\n"
                    for symbol, value in susfs_feature_plan["config"].items()),
            encoding="utf-8",
        )

    if kleaf:
        if advanced.get("kernel_bazel_target"):
            args.target = advanced["kernel_bazel_target"]
        if susfs_requested and args.mode != "inspect":
            raise RuntimeError(
                "SUSFS feature selection was discovered and saved, but this Kleaf/Bazel source does not expose a verified config-fragment merge path. "
                "Compilation was stopped rather than silently building with different SUSFS features. "
                "Use the repository's documented Kleaf config-fragment input and rerun, or select a verified Kbuild source path."
            )
        result = kleaf_build(src, out, args, log, metadata)
        if susfs_requested:
            result["requested_feature_state"] = "planned-not-applied-kleaf-inspection"
            result["susfs_feature_selection"] = str(out / "susfs-feature-selection.json")
        return result

    kbuild_root = config_dir.parents[2]
    if not (kbuild_root / "Makefile").is_file():
        kbuild_root = src if (src / "Makefile").is_file() else config_dir.parents[2]
    toolchain_selection = resolve_kernel_toolchain(
        src, kbuild_root, requested_toolchain, requested_compiler, requested_llvm_ias,
        cross_compile=str(advanced.get("kernel_cross_compile","") or "")
    )
    toolchain_report = toolchain_selection["report"]
    (out / "kernel-toolchain-report.json").write_text(
        json.dumps(toolchain_report, indent=2), encoding="utf-8"
    )
    configs = sorted(
        p.relative_to(config_dir).as_posix()
        for p in config_dir.rglob("*")
        if p.is_file() and (p.name.endswith("_defconfig") or p.name == "defconfig")
    )
    (out / "defconfig-discovery.txt").write_text(
        "ARM64 defconfig candidates\n\n" + ("\n".join(configs) if configs else "(none)") + "\n",
        encoding="utf-8")

    target_input = advanced.get("kernel_defconfig", args.target)
    target = str(target_input or "").strip().replace("\\", "/")
    target = target.removeprefix("arch/arm64/configs/").strip("/")
    selected = ""
    built_in_defconfig = target == "defconfig"
    if target and not built_in_defconfig:
        selected = target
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
    elif not target and len(configs) == 1:
        selected = configs[0]

    source_configs = [
        kbuild_root / ".config",
        src / ".config",
        kbuild_root / "out/.config",
        src / "out/.config",
    ]
    config_policy = advanced.get("kernel_config_policy","auto")
    fragment_files = advanced.get("kernel_config_fragments",[])
    config_overrides = dict(advanced.get("config_overrides",{}))
    original_config = next((p for p in source_configs if p.is_file() and p.stat().st_size > 0), None)
    if config_policy == "defconfig":
        original_config = None
    elif config_policy == "fragment" and not fragment_files:
        raise RuntimeError("kernel_config_policy=fragment requires at least one kernel_config_fragments entry.")
    elif config_policy == "merge" and not (fragment_files or config_overrides):
        raise RuntimeError("kernel_config_policy=merge requires at least one Kconfig override or config fragment.")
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
                "build_system":"kbuild",
                "defconfigs_found": len(configs), "selected_defconfig": selected or ("defconfig" if built_in_defconfig else None),
                "provider_config_preserved": bool(original_config), "kbuild_root": str(kbuild_root),
                "kernel_toolchain": toolchain_report,"advanced_options":advanced,
                "susfs_feature_selection": susfs_feature_plan}

    build_env = os.environ.copy()
    build_env.update(toolchain_selection["environment"])
    build_env["JARVIS_TOOLCHAIN_MODE_AUTO"] = "true" if requested_toolchain == "auto" else "false"
    build_env["JARVIS_LLVM_IAS_PINNED"] = "true" if toolchain_report.get("source_config_values",{}).get("LLVM_IAS") not in (None,"") else "false"
    if advanced.get("kernel_cross_compile"):
        build_env["CROSS_COMPILE"] = advanced["kernel_cross_compile"]
    if advanced.get("kernel_cross_compile_arm32"):
        build_env["CROSS_COMPILE_ARM32"] = advanced["kernel_cross_compile_arm32"]
    for assignment in advanced.get("kernel_extra_env",[]):
        key,value=assignment.split("=",1)
        if key not in {"PATH","HOME","GITHUB_ENV","RUNNER_TEMP","LD_PRELOAD","PYTHONPATH"}:
            build_env[key]=value
    if advanced.get("kernel_ccache"):
        ccache = shutil.which("ccache")
        compiler_name = "clang" if toolchain_selection["report"]["selected_mode"]=="llvm" else build_env.get("CC","")
        if ccache and compiler_name:
            build_env["CC"] = ccache + " " + (compiler_name if os.path.isabs(compiler_name) else str(Path(toolchain_selection["report"]["compiler_path"])))
            report = (out/"kernel-toolchain-report.json")
            toolchain_report.setdefault("warnings",[]).append("ccache enabled for the selected C compiler.")
            report.write_text(json.dumps(toolchain_report,indent=2),encoding="utf-8")
        else:
            toolchain_report.setdefault("warnings",[]).append("ccache was requested but is unavailable or the selected compiler cannot be wrapped; proceeding without it.")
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
    before_config_hash = hashlib.sha256(config_file.read_bytes()).hexdigest()

    feature_flags = adaptation.get("inspection", {}).get("requested_features", {})
    susfs_requested = bool(feature_flags.get("susfs")) or susfs_requested
    explicit_configs = re.findall(r"\b(CONFIG_[A-Z0-9_]+)\s*=\s*(y|m|n|[0-9]+)\b", getattr(args, "brief", ""))
    config_script = kbuild_root / "scripts/config"
    if not config_script.is_file():
        raise RuntimeError("Kernel source is missing scripts/config; Jarvis will not edit .config with fragile text substitutions.")

    # Guided Kconfig choices are applied through scripts/config, never by text replacement.
    for symbol, value in config_overrides.items():
        action = "--enable" if value=="y" else "--module" if value=="m" else "--disable" if value=="n" else "--set-val"
        command = [str(config_script), "--file", str(config_file), action, symbol.removeprefix("CONFIG_")]
        if action=="--set-val": command.append(value)
        run(command,env=build_env,log=log)

    lto = advanced.get("kernel_lto","auto")
    if lto != "auto":
        choices = {
            "none":{"LTO_NONE":"y","LTO_CLANG":"n","LTO_CLANG_THIN":"n","LTO_CLANG_FULL":"n"},
            "thin":{"LTO_NONE":"n","LTO_CLANG":"y","LTO_CLANG_THIN":"y","LTO_CLANG_FULL":"n"},
            "full":{"LTO_NONE":"n","LTO_CLANG":"y","LTO_CLANG_THIN":"n","LTO_CLANG_FULL":"y"},
        }[lto]
        for symbol,value in choices.items():
            action = "--enable" if value=="y" else "--disable"
            run([str(config_script),"--file",str(config_file),action,symbol],env=build_env,log=log)

    for rel in fragment_files:
        fragment = (src/rel).resolve()
        if src.resolve() not in fragment.parents or not fragment.is_file():
            raise RuntimeError("Kernel config fragment is missing or outside the source tree: "+rel)
        for line in fragment.read_text(encoding="utf-8",errors="replace").splitlines():
            stripped=line.strip()
            match=re.fullmatch(r"(?:CONFIG_)?([A-Z0-9_]+)=(y|m|n|-?[0-9]+)",stripped)
            unset=re.fullmatch(r"# (?:CONFIG_)?([A-Z0-9_]+) is not set",stripped)
            if match:
                symbol,value=match.group(1),match.group(2)
            elif unset:
                symbol,value=unset.group(1),"n"
            else:
                continue
            action="--enable" if value=="y" else "--module" if value=="m" else "--disable" if value=="n" else "--set-val"
            command=[str(config_script),"--file",str(config_file),action,symbol]
            if action=="--set-val": command.append(value)
            run(command,env=build_env,log=log)

    if susfs_requested:
        ksu_report = adaptation.get("inspection", {}).get("kernelsu", {})
        changes = adaptation.get("changes", [])
        integrated = ksu_report.get("has_susfs") or any(
            item.get("status") in {
                "already-integrated", "integrated-into-existing-provider-kernelsu",
                "added-kernelsu-susfs-to-provider-kernel", "integrated-into-provider-kernel"
            }
            for item in changes
        )
        if not integrated:
            raise RuntimeError("SUSFS was requested, but the source adaptation did not verify a SUSFS-capable manager tree. No clean-kernel fallback was substituted.")
        if not susfs_feature_plan:
            raise RuntimeError("SUSFS feature selection report is missing. Compilation was blocked.")
        # Apply exactly the feature plan discovered from the active manager Kconfig.
        # Unselected feature symbols are explicitly disabled instead of inheriting
        # arbitrary upstream defaults from a different build config.
        for symbol, value in susfs_feature_plan["config"].items():
            action = "--enable" if value == "y" else "--disable"
            run([str(config_script), "--file", str(config_file), action, symbol], env=build_env, log=log)

    for name, value in explicit_configs:
        action = "--enable" if value == "y" else "--module" if value == "m" else "--disable" if value == "n" else "--set-val"
        command = [str(config_script), "--file", str(config_file), action, name.removeprefix("CONFIG_")]
        if action == "--set-val":
            command.append(value)
        run(command, env=build_env, log=log)

    run(["make", "-C", kbuild_root, "O=" + str(outdir), "olddefconfig"], env=build_env, log=log)
    final_config = config_file.read_text(encoding="utf-8", errors="ignore")
    if susfs_requested:
        for symbol in ("CONFIG_KSU", "CONFIG_KSU_SUSFS"):
            if not re.search(r"(?m)^" + symbol + r"=y$", final_config):
                raise RuntimeError(symbol + " did not survive olddefconfig. SUSFS is not enabled; compilation was not started.")

        feature_state = {}
        for symbol in susfs_feature_plan["selected_features"]:
            actual = re.search(r"(?m)^CONFIG_" + re.escape(symbol) + r"=([ym])$", final_config)
            feature_state[symbol] = {"requested": "y", "actual": actual.group(1) if actual else "n",
                                     "enabled": bool(actual)}
        for symbol in susfs_feature_plan["disabled_features"]:
            actual = re.search(r"(?m)^CONFIG_" + re.escape(symbol) + r"=([ym])$", final_config)
            feature_state[symbol] = {"requested": "n", "actual": actual.group(1) if actual else "n",
                                     "enabled": bool(actual)}

        missing = [symbol for symbol, state in feature_state.items()
                   if state["requested"] == "y" and not state["enabled"]]
        unexpectedly_enabled = [symbol for symbol, state in feature_state.items()
                                 if state["requested"] == "n" and state["enabled"]]
        verification = {
            "tool": "Jarvis SUSFS final .config verification",
            "status": "passed" if not missing and not unexpectedly_enabled else "failed",
            "selected_features": sorted(susfs_feature_plan["selected_features"]),
            "disabled_features": sorted(susfs_feature_plan["disabled_features"]),
            "feature_state": feature_state,
            "not_survived_olddefconfig": missing,
            "unexpectedly_enabled": unexpectedly_enabled,
            "config_sha256": hashlib.sha256(config_file.read_bytes()).hexdigest(),
        }
        (out / "susfs-feature-verification.json").write_text(
            json.dumps(verification, indent=2), encoding="utf-8"
        )
        if missing or unexpectedly_enabled:
            raise RuntimeError(
                "SUSFS feature verification failed after olddefconfig. "
                "No compilation was started. Missing selected features: "
                + (", ".join(missing) or "none")
                + "; unexpectedly enabled features: "
                + (", ".join(unexpectedly_enabled) or "none")
                + ". Review susfs-feature-verification.json."
            )
    final_config_hash = hashlib.sha256(config_file.read_bytes()).hexdigest()

    try:
        run(["make", "-C", kbuild_root, "O=" + str(outdir), "-j" + str(jobs), *make_args], env=build_env, log=log)
    except RuntimeError as exc:
        raise RuntimeError(str(exc) + "\nKernel toolchain diagnosis: " + diagnose_failure(Path(log))) from exc
    copied = []
    image_names = ["Image", "Image.gz", "Image.lz4", "Image.gz-dtb", "Image-dtb", "Image.bz2", "Image.zst", "dtbo.img", "boot.img"]
    for name in image_names:
        for candidate in (outdir / "arch/arm64/boot" / name, kbuild_root / "arch/arm64/boot" / name):
            if candidate.is_file():
                dest = out / "kernel-output" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, dest)
                copied.append(str(dest.relative_to(out)))
                break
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
    if not copied:
        raise RuntimeError("Compilation exited successfully, but no recognized kernel output was found.")

    if build_env.get("JARVIS_RECOVERY_TOOLCHAIN") == "gcc-fallback":
        toolchain_report.setdefault("recoveries",[]).append("Automatically fell back from LLVM to the available ARM64 cross-GCC after an unsupported compiler flag diagnostic.")
        toolchain_report["selected_mode_after_recovery"] = "gcc"
    if build_env.get("LLVM_IAS") == "0" and requested_llvm_ias == "auto":
        toolchain_report.setdefault("recoveries",[]).append("Automatically switched to GNU assembler after LLVM integrated assembler diagnostics.")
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
        "verified_susfs_config": not susfs_requested or ("CONFIG_KSU=y" in final_config and "CONFIG_KSU_SUSFS=y" in final_config),
        "explicit_config_overrides": [{"symbol": name, "value": value} for name, value in explicit_configs],
        "output_files": copied,
        "kernel_toolchain": toolchain_report,
        "kernel_build_system":"kbuild",
        "kernel_jobs":jobs,
        "kernel_lto":lto,
        "kernel_ccache":bool(advanced.get("kernel_ccache")),
        "kernel_config_policy":config_policy,
        "kernel_config_fragments":fragment_files,
        "config_overrides":config_overrides,
    }
    metadata.update(result)

    # Reuse the provider's AnyKernel recipe; replace only matching kernel payload filenames.
    anykernel_candidates = [src / "AnyKernel3", src / "AnyKernel", src / "anykernel3"]
    anykernel = next((p for p in anykernel_candidates if (p / "anykernel.sh").is_file()), None)
    if anykernel:
        package = out / "AnyKernel3"
        shutil.copytree(anykernel, package, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "build", "out", "*.o", "*.ko"))
        replacements = 0
        for image in (out / "kernel-output").rglob("*"):
            if image.is_file() and image.name in {"Image", "Image.gz", "Image.lz4", "Image.gz-dtb", "Image-dtb"}:
                for candidate in package.rglob(image.name):
                    shutil.copy2(image, candidate)
                    replacements += 1
        if replacements:
            zip_path = out / "AnyKernel3-provider-preserved.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for file in package.rglob("*"):
                    if file.is_file():
                        archive.write(file, file.relative_to(package).as_posix())
            metadata["provider_anykernel_template_preserved"] = True
            metadata["anykernel_archive"] = zip_path.name
            metadata["anykernel_image_replacements"] = replacements
        else:
            (out / "ANYKERNEL-REVIEW.txt").write_text(
                "A provider AnyKernel3 template was found and preserved, but there was no filename-matched image to replace. No flashable ZIP was asserted.\n",
                encoding="utf-8")
    return metadata
def has_test_files(root: Path) -> bool:
    return root.is_dir() and any(p.is_file() for p in root.rglob("*"))


def connected_android_device() -> str:
    adb=shutil.which("adb")
    if not adb:
        return ""
    try:
        result=subprocess.run([adb,"devices"],capture_output=True,text=True,timeout=15,check=False)
        if result.returncode:
            return ""
        for line in result.stdout.splitlines()[1:]:
            fields=line.strip().split()
            if len(fields)>=2 and fields[1]=="device" and not fields[0].startswith("emulator-"):
                return fields[0]
        return ""
    except (OSError,subprocess.SubprocessError):
        return ""


def android_test_plan(src: Path, test_profile: str="auto", explicit_test_request: bool=False,
                      connected_device: str="") -> dict:
    unit_roots=[src/"src/test",src/"app/src/test",src/"library/src/test"]
    instrumentation_roots=[src/"src/androidTest",src/"app/src/androidTest",src/"library/src/androidTest"]
    has_unit=any(has_test_files(root) for root in unit_roots)
    has_instrumentation=any(has_test_files(root) for root in instrumentation_roots)
    profile=str(test_profile or "auto").lower()
    profile_requests=profile in {"smoke","unit","integration","full"}
    run_unit=bool(explicit_test_request or has_unit or profile_requests)
    run_instrumentation=bool(has_instrumentation and connected_device)
    if not run_unit and not has_instrumentation:
        status="not-configured"
    elif has_instrumentation and not run_instrumentation:
        status="pending-incomplete"
    else:
        status="pending"
    return {
        "has_unit_test_sources":has_unit,
        "has_instrumentation_test_sources":has_instrumentation,
        "run_unit_tests":run_unit,
        "run_instrumentation_tests":run_instrumentation,
        "connected_device":connected_device or "",
        "instrumentation_skip_reason":"no-connected-android-device" if has_instrumentation and not connected_device else "",
        "automated_tests_initial_status":status,
    }


def android_build(src: Path, out: Path, args, log: Path, metadata):
    wrapper=src/"gradlew"
    gradle="gradle"
    if wrapper.is_file():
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
    if wrapper.is_file():
        wrapper.chmod(wrapper.stat().st_mode | 0o111)
    advanced = getattr(args, "advanced_options_data", {}) or {}
    explicit_test_request = bool(advanced.get("run_tests",str(args.run_tests).lower() in {"true","1","yes"}))
    test_profile = advanced.get("test_profile","auto")
    device=connected_android_device()
    plan=android_test_plan(src,test_profile,explicit_test_request,device)
    unit_test_result="not-requested"
    instrumentation_test_result="not-present" if not plan["has_instrumentation_test_sources"] else "not-run-no-connected-device"
    if plan["run_unit_tests"]:
        run([gradle,"test","--no-daemon","--stacktrace"],cwd=src,log=log)
        unit_test_result="passed"
    if plan["run_instrumentation_tests"]:
        run([gradle,"connectedAndroidTest","--no-daemon","--stacktrace"],cwd=src,log=log)
        instrumentation_test_result="passed"
    if plan["has_instrumentation_test_sources"] and instrumentation_test_result!="passed":
        automated_tests="partially-passed" if unit_test_result=="passed" else "not-run"
    elif unit_test_result=="passed" or instrumentation_test_result=="passed":
        automated_tests="passed"
    else:
        automated_tests="not-configured"
    run([gradle,"assembleDebug","--no-daemon","--stacktrace"],cwd=src,log=log)
    apks=list(src.rglob("*.apk"))
    apks=[p for p in apks if "build" in p.parts]
    if not apks:
        raise RuntimeError("Gradle completed but no APK artifact was found. This project may not be an Android application or may require a custom Gradle task.")
    dest=out/"android-apks"
    dest.mkdir(parents=True,exist_ok=True)
    for apk in apks:
        shutil.copy2(apk,dest/apk.name)
    metadata.update({
        "build_state":"compiled",
        "apk_count":len(apks),
        "apk_files":[p.name for p in apks],
        "automated_tests":automated_tests,
        "unit_tests":unit_test_result,
        "instrumentation_tests":instrumentation_test_result,
        "test_profile_requested":test_profile,
        "project_unit_test_sources_detected":plan["has_unit_test_sources"],
        "project_instrumentation_test_sources_detected":plan["has_instrumentation_test_sources"],
        "instrumentation_skip_reason":plan["instrumentation_skip_reason"],
        "connected_android_device":device or None
    })
    if plan["has_instrumentation_test_sources"] and instrumentation_test_result!="passed":
        metadata.setdefault("build_warnings",[]).append(
            "Android instrumentation tests were discovered but not executed because no connected Android device/emulator was available. automated_tests is not reported as fully passed."
        )
    return metadata
def zygisk_build(src: Path, out: Path, args, log: Path, metadata):
    ndk=os.environ.get("ANDROID_NDK_HOME","")
    if not ndk or not Path(ndk).exists():
        raise RuntimeError("Android NDK was not prepared on the runner.")
    if not (src/"module.prop").is_file():
        raise RuntimeError("Zygisk project needs module.prop at its module root.")
    libs=out/"module/zygisk"
    libs.mkdir(parents=True,exist_ok=True)
    advanced = getattr(args, "advanced_options_data", {}) or {}
    selected_abis = advanced.get("zygisk_abis", args.abis.split(","))
    abis=[x.strip() for x in selected_abis if x.strip()]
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

def repair_generated_archives(task: str, out: Path, checks: dict) -> dict:
    """Rebuild only Jarvis-generated package ZIPs after an integrity check failure."""
    repaired=[]
    rebuildable={
        "module-install.zip": (out/"module" if task=="zygisk" else out/"module-files"),
        "AnyKernel3-provider-preserved.zip": out/"AnyKernel3",
    }
    for finding in checks.get("findings",[]):
        if finding.get("issue") not in {"invalid-zip","zip-crc-failure"}:
            continue
        name=Path(finding.get("file","")).name
        source=rebuildable.get(name)
        if not source or not source.is_dir():
            continue
        target=out/finding["file"]
        temporary=target.with_suffix(target.suffix+".recovery")
        try:
            with zipfile.ZipFile(temporary,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
                for item in source.rglob("*"):
                    if item.is_file() and not any(part in SKIP for part in item.parts):
                        archive.write(item,item.relative_to(source).as_posix())
            with zipfile.ZipFile(temporary) as archive:
                bad=archive.testzip()
                if bad:
                    raise RuntimeError("Rebuilt ZIP still has a CRC failure at "+bad)
            os.replace(temporary,target)
            repaired.append({"archive":str(target.relative_to(out)),"status":"rebuilt-from-generated-files"})
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            repaired.append({"archive":str(target.relative_to(out)),"status":"repair-failed","reason":str(exc)[:500]})
    return {"attempted":bool(repaired),"repairs":repaired}


def record_unapplied_guided_options(metadata: dict, advanced_options: dict) -> dict:
    unapplied=advanced_options.get("_unapplied_options",{}) if isinstance(advanced_options,dict) else {}
    if unapplied:
        metadata["guided_options_not_applied"]=unapplied
        metadata.setdefault("build_warnings",[]).append(
            "One or more guided settings were retained but not applied. See guided_options_not_applied for each value and reason; no unsupported override was silently assumed."
        )
        print("GUIDED OPTIONS NOT APPLIED:",json.dumps(unapplied,sort_keys=True))
    return metadata


def static_security_review(src: Path, out: Path):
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
    report=["Jarvis static security review","This is heuristic triage, not a penetration test or safety certification.",""]
    report += findings if findings else ["No matches for the limited high-risk patterns were found."]
    (out/"security-review.txt").write_text("\n".join(report)+"\n",encoding="utf-8")
    for p in src.rglob("*.sh"):
        if any(x in SKIP for x in p.parts) or p.stat().st_size>1_000_000: continue
        check=subprocess.run(["bash","-n",str(p)],capture_output=True,text=True)
        if check.returncode:
            raise RuntimeError("Shell syntax check failed for "+str(p.relative_to(src))+": "+check.stderr[:500])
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
    ap.add_argument("--toolchain", choices=["auto", "llvm", "gcc"], default="auto")
    ap.add_argument("--advanced-options",default="")
    ap.add_argument("--run-tests",default="false")
    ap.add_argument("--output",required=True)
    ap.add_argument("--brief",default="")
    ap.add_argument("--adaptation-report",default="")
    ap.add_argument("--source-metadata",default="")
    args=ap.parse_args()
    src=Path(args.source).resolve()
    out=Path(args.output).resolve()
    advanced_path = Path(args.advanced_options) if args.advanced_options else (
        Path(os.environ["JARVIS_ADVANCED_OPTIONS_FILE"]) if os.environ.get("JARVIS_ADVANCED_OPTIONS_FILE") else None
    )
    args.advanced_options_data = {}
    if advanced_path and advanced_path.is_file():
        try:
            args.advanced_options_data = json.loads(advanced_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError("Advanced options file could not be parsed: "+str(exc))
    source_subdirectory = args.advanced_options_data.get("source_subdirectory","")
    if source_subdirectory:
        nested = (src/source_subdirectory).resolve()
        if src not in nested.parents or not nested.is_dir():
            raise RuntimeError("Requested source_subdirectory is outside the source tree or missing.")
        src = nested
    if not src.is_dir(): raise SystemExit("Source directory does not exist.")
    if args.jobs not in {"1","2","3","4"}: raise SystemExit("Build jobs must be between 1 and 4.")
    out.mkdir(parents=True,exist_ok=True)
    (out/"build.log").write_text("",encoding="utf-8")
    source_meta={}
    if args.source_metadata and Path(args.source_metadata).is_file():
        try: source_meta=json.loads(Path(args.source_metadata).read_text(encoding="utf-8"))
        except Exception: source_meta={}
    if args.task == "kernel" and source_meta.get("source_kind") == "rom-package":
        rom_ref=src/"rom-reference"
        if rom_ref.is_dir():
            shutil.copytree(rom_ref,out/"rom-reference",dirs_exist_ok=True)
        metadata={
            "requested_task":"kernel","detected_task":"kernel",
            "build_state":"needs-matching-kernel-source",
            "source_kind":"rom-package","source_profile":"android-rom-package",
            "provider_rom_kernel_preserved":bool(list((out/"rom-reference").glob("*.img"))) if (out/"rom-reference").exists() else False,
            "compilation_started":False,
            "message":"The provider ROM was preserved as the baseline reference. It contains compiled boot/kernel images, not the complete Linux kernel source required to apply source patches and rebuild. No fresh generic kernel was substituted.",
            "source_revision":source_meta.get("source_revision_or_digest","unknown")
        }
        record_unapplied_guided_options(metadata,args.advanced_options_data)
        manifest=Path(args.source_metadata).parent/"rom-reference-manifest.json"
        if manifest.is_file(): shutil.copy2(manifest,out/"rom-reference-manifest.json")
        metadata["recovery_reports"] = [p.name for p in sorted(out.glob("recovery-*.json"))]
        metadata["recovery_mode"] = "mandatory"
        (out/"build-metadata.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
        archive=out.parent/"jarvis-build-output.zip"
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for p in out.rglob("*"):
                if p.is_file() and p != archive: z.write(p,p.relative_to(out.parent))
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        (out.parent/"jarvis-build-output.zip.sha256").write_text(digest+"  jarvis-build-output.zip\\n",encoding="utf-8")
        print("ROM baseline inspected and preserved. Kernel compilation is blocked until matching source is supplied.")
        print(json.dumps(metadata,indent=2))
        return
    task, project=detect_task(src,args.task)
    print("Detected build type:",task)
    print("Project root:",project)
    metadata={"requested_task":args.task,"detected_task":task,"project_root":str(project.relative_to(src)) if project!=src else ".","source_revision":os.environ.get("SOURCE_REVISION","unknown"),"advanced_options":args.advanced_options_data}
    record_unapplied_guided_options(metadata,args.advanced_options_data)
    log=out/"build.log"
    if task=="kernel": metadata=kernel_build(project,out,args,log,metadata)
    elif task=="android-app": metadata=android_build(project,out,args,log,metadata)
    elif task=="zygisk": metadata=zygisk_build(project,out,args,log,metadata)
    elif task=="kpm": metadata=kpm_build(project,out,args,log,metadata)
    elif task=="module-zip": metadata=module_zip(project,out,args,log,metadata)
    metadata["recovery_reports"] = [p.name for p in sorted(out.glob("recovery-*.json"))]
    metadata["recovery_mode"] = "mandatory"
    recovery_checks = validate_artifacts(task,out)
    archive_recovery = repair_generated_archives(task,out,recovery_checks)
    if archive_recovery["attempted"]:
        recovery_checks = validate_artifacts(task,out)
    recovery_checks["automatic_archive_recovery"] = archive_recovery
    (out/"artifact-self-check.json").write_text(json.dumps(recovery_checks,indent=2),encoding="utf-8")
    if recovery_checks["status"] != "passed":
        raise RuntimeError("Mandatory artifact self-check failed after safe archive recovery: " + json.dumps(recovery_checks["findings"][:20]))
    metadata["artifact_self_check"] = recovery_checks
    findings=static_security_review(project,out)
    metadata["static_review_findings"]=findings
    metadata["review_note"]="Mandatory heuristic source scan; this is not a full penetration test or device test."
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
