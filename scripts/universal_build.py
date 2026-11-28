#!/usr/bin/env python3
"""Auto-detect and build supported Android/kernel/module source trees for Jarvis."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, subprocess, sys, textwrap, zipfile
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
            "kernel": lambda p: (p / "Makefile").is_file() and ((p / "arch/arm64/configs").is_dir() or kleaf_signature(p)),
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
        ("kernel", lambda p: (p / "Makefile").is_file() and ((p / "arch/arm64/configs").is_dir() or kleaf_signature(p))),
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
    config_dir=src/"arch/arm64/configs"
    if not config_dir.is_dir():
        return kleaf_build(src,out,args,log,metadata)
    configs=sorted(p.relative_to(config_dir).as_posix() for p in config_dir.rglob("*") if p.is_file() and (p.name.endswith("_defconfig") or p.name=="defconfig"))
    if not configs:
        if kleaf_signature(src):
            return kleaf_build(src,out,args,log,metadata)
        raise RuntimeError("No ARM64 defconfig files were found and no Kleaf/Bazel workspace was detected.")
    (out/"defconfig-discovery.txt").write_text("ARM64 kernel defconfig candidates\n\n"+"\n".join(configs)+"\n",encoding="utf-8")
    target=args.target.strip()
    selected=""
    if target:
        selected=target.removeprefix("arch/arm64/configs/").strip("/")
    elif args.device:
        hits=[c for c in configs if args.device.lower() in Path(c).name.lower()]
        if len(hits)==1:
            selected=hits[0]
        elif len(hits)>1:
            print("More than one defconfig matches the device hint: "+", ".join(hits))
    elif len(configs)==1:
        selected=configs[0]
    if not selected:
        (out/"DISCOVERY-ONLY.txt").write_text(
            "Source inspection completed. No kernel was compiled because a unique device defconfig could not be selected safely.\n"
            "Architecture is ARM64.\n\nChoose one exact path from defconfig-discovery.txt, then run the same build again with Target set to that path. "
            "You can also supply a device codename when it uniquely matches one filename.\n",encoding="utf-8")
        print("DISCOVERY COMPLETE: " + str(len(configs)) + " ARM64 defconfigs found. No compile was started.")
        return {"build_state":"needs-device-config","architecture":"arm64","defconfigs_found":len(configs),"selected_defconfig":None}
    if selected not in configs:
        raise RuntimeError("The selected defconfig was not found. Pick an exact path from defconfig-discovery.txt.")
    if args.mode=="inspect":
        return {"build_state":"inspection-only","architecture":"arm64","defconfigs_found":len(configs),"selected_defconfig":selected}
    if selected.startswith("//"):
        raise RuntimeError("Kleaf/Bazel targets are not defconfig paths. Use a Kbuild source tree with an exact defconfig, or use the source's documented Kleaf workflow.")
    build_env=os.environ.copy()
    build_env.update({"ARCH":"arm64","SUBARCH":"arm64","LLVM":"1","LLVM_IAS":"1",
                      "CROSS_COMPILE":"aarch64-linux-gnu-","CROSS_COMPILE_ARM32":"arm-linux-gnueabihf-"})
    outdir=Path(os.environ.get("RUNNER_TEMP",str(out.parent)))/"kernel-out"
    outdir.mkdir(parents=True,exist_ok=True)
    run(["make","-C",src,"O="+str(outdir),selected],env=build_env,log=log)
    run(["make","-C",src,"O="+str(outdir),"-j"+str(args.jobs)],env=build_env,log=log)
    copied=[]
    for rel in ["arch/arm64/boot/Image","arch/arm64/boot/Image.gz","arch/arm64/boot/Image.lz4","arch/arm64/boot/dtbo.img"]:
        for base in (outdir,src):
            f=base/rel
            if f.exists():
                dest=out/"kernel-output"/rel
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(f,dest); copied.append(str(dest.relative_to(out))); break
    dts=outdir/"arch/arm64/boot/dts"
    if dts.exists():
        shutil.copytree(dts,out/"kernel-output/arch/arm64/boot/dts",dirs_exist_ok=True)
        copied.append("kernel-output/arch/arm64/boot/dts")
    for pattern in ("*.ko","vmlinux","System.map",".config"):
        for f in outdir.rglob(pattern):
            if f.is_file():
                dest=out/"kernel-output"/f.relative_to(outdir)
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(f,dest); copied.append(str(dest.relative_to(out)))
    if not copied:
        raise RuntimeError("Compilation exited successfully, but no recognized kernel output was found.")
    metadata.update({"build_state":"compiled","architecture":"arm64","selected_defconfig":selected,"output_files":copied})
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
    ap.add_argument("--run-tests",default="false")
    ap.add_argument("--output",required=True)
    args=ap.parse_args()
    src=Path(args.source).resolve()
    out=Path(args.output).resolve()
    if not src.is_dir(): raise SystemExit("Source directory does not exist.")
    if args.jobs not in {"1","2","3","4"}: raise SystemExit("Build jobs must be between 1 and 4.")
    out.mkdir(parents=True,exist_ok=True)
    (out/"build.log").write_text("",encoding="utf-8")
    task, project=detect_task(src,args.task)
    print("Detected build type:",task)
    print("Project root:",project)
    metadata={"requested_task":args.task,"detected_task":task,"project_root":str(project.relative_to(src)) if project!=src else ".","source_revision":os.environ.get("SOURCE_REVISION","unknown")}
    log=out/"build.log"
    if task=="kernel": metadata=kernel_build(project,out,args,log,metadata)
    elif task=="android-app": metadata=android_build(project,out,args,log,metadata)
    elif task=="zygisk": metadata=zygisk_build(project,out,args,log,metadata)
    elif task=="kpm": metadata=kpm_build(project,out,args,log,metadata)
    elif task=="module-zip": metadata=module_zip(project,out,args,log,metadata)
    findings=static_security_review(project,out)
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
