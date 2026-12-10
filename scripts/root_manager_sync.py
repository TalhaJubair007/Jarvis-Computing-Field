#!/usr/bin/env python3
"""Synchronize and integrate Android root-manager implementations additively.

KSU-family implementations use a kernel-side Kconfig/Makefile integration.
APatch and Magisk are boot-image manager/tooling paths, not CONFIG_KSU drivers.
Custom setup scripts are parsed for source URLs; remote shell code is never run.
"""
from __future__ import annotations
import argparse, hashlib, html.parser, ipaddress, io, json, os, re, shutil, socket, subprocess, sys, tarfile, tempfile, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

MANAGERS = {
    "kernelsu-next": {
        "repo":"https://github.com/KernelSU-Next/KernelSU-Next.git",
        "api":"https://api.github.com/repos/KernelSU-Next/KernelSU-Next",
        "branch":"dev","kernel":"kernel","kind":"ksu",
        "susfs_repo":"https://github.com/pershoot/KernelSU-Next.git",
        "susfs_api":"https://api.github.com/repos/pershoot/KernelSU-Next",
        "susfs_branch":"dev-susfs",
        "ci_sources":["https://t.me/ksunext_ci"],
        "release_sources":["https://github.com/KernelSU-Next/KernelSU-Next/releases"],
        "community_queries":["KernelSU Next Android root manager XDA"]
    },
    "kernelsu": {
        "repo":"https://github.com/tiann/KernelSU.git","api":"https://api.github.com/repos/tiann/KernelSU",
        "branch":"main","kernel":"kernel","kind":"ksu",
        "ci_sources":["https://github.com/tiann/KernelSU/actions"],
        "release_sources":["https://github.com/tiann/KernelSU/releases"],
        "community_queries":["KernelSU Android kernel integration XDA"]
    },
    "bakasu": {
        "repo":"https://github.com/Baka-SU/BakaSU.git","api":"https://api.github.com/repos/Baka-SU/BakaSU",
        "branch":"main","kernel":"kernel","kind":"ksu","susfs":"native",
        "ci_sources":["https://github.com/Baka-SU/BakaSU/actions"],
        "release_sources":["https://nightly.link/Baka-SU/BakaSU/workflows"],
        "community_queries":["BakaSU root manager Android XDA"]
    },
    "sukisu-nova": {
        "repo":"https://github.com/SukiSU-Nova/SukiSU-Nova.git","api":"https://api.github.com/repos/SukiSU-Nova/SukiSU-Nova",
        "branch":"main","kernel":"kernel","kind":"ksu","susfs":"native",
        "ci_sources":["https://github.com/SukiSU-Nova/SukiSU-Nova/actions"],
        "release_sources":["https://github.com/SukiSU-Nova/SukiSU-Nova/releases"],
        "community_queries":["SukiSU Nova Android root manager XDA"]
    },
    "kowsu": {
        "repo":"https://github.com/KOWX712/KernelSU.git","api":"https://api.github.com/repos/KOWX712/KernelSU",
        "branch":"master","kernel":"kernel","kind":"ksu","susfs":"incompatible",
        "release_sources":["https://github.com/KOWX712/KernelSU/releases"],
        "community_queries":["KowSU Android kernel XDA"]
    },
    "finasu": {
        "repo":"https://github.com/LyraVoid/FinaSU.git","api":"https://api.github.com/repos/LyraVoid/FinaSU",
        "branch":"master","kernel":"kernel","kind":"ksu","susfs":"native",
        "ci_sources":["https://github.com/LyraVoid/FinaSU/actions","https://t.me/FinaSU"],
        "release_sources":["https://github.com/LyraVoid/FinaSU/releases"],
        "community_queries":["FinaSU Android root manager XDA"]
    },
    "kazesu": {
        "repo":"https://github.com/KazeSU/KazeSU.git","api":"https://api.github.com/repos/KazeSU/KazeSU",
        "branch":"main","kernel":"kernel","kind":"ksu","susfs":"source-preflight",
        "ci_sources":["https://github.com/KazeSU/KazeSU/actions","https://t.me/KazeKSU"],
        "release_sources":["https://github.com/KazeSU/KazeSU/releases"],
        "community_queries":["KazeSU Android root manager kernel source XDA","KazeSU SUSFS kernel integration"]
    },
    "apatch": {
        "repo":"https://github.com/bmax121/APatch.git","api":"https://api.github.com/repos/bmax121/APatch",
        "branch":"main","kernel":"","kind":"boot-image",
        "engine":"https://github.com/bmax121/KernelPatch.git","engine_api":"https://api.github.com/repos/bmax121/KernelPatch",
        "ci_sources":["https://github.com/bmax121/APatch/actions","https://t.me/APatchChannel"],
        "release_sources":["https://github.com/bmax121/APatch/releases"],
        "community_queries":["APatch Android root manager release XDA"]
    },
    "magisk": {
        "repo":"https://github.com/topjohnwu/Magisk.git","api":"https://api.github.com/repos/topjohnwu/Magisk",
        "branch":"master","kernel":"","kind":"boot-image",
        "release_sources":["https://github.com/topjohnwu/Magisk/releases"],
        "community_queries":["Magisk official Android root release XDA"]
    },
    "kernelpatch": {
        "repo":"https://github.com/bmax121/KernelPatch.git","api":"https://api.github.com/repos/bmax121/KernelPatch",
        "branch":"main","kernel":"","kind":"kpm-engine",
        "ci_sources":["https://github.com/bmax121/KernelPatch/actions"],
        "release_sources":["https://github.com/bmax121/KernelPatch/releases"],
        "community_queries":["KernelPatch KPM module development XDA"]
    },
}
ALIASES = {
    "next":"kernelsu-next","ksun":"kernelsu-next","kernel-su-next":"kernelsu-next",
    "ksu":"kernelsu","kernel-su":"kernelsu","sukisu":"sukisu-nova","sukisu-u":"sukisu-nova","sukisu-ultra":"sukisu-nova","sukisu-nova":"sukisu-nova",
    "baka-su":"bakasu","kow-su":"kowsu","kaze-su":"kazesu","kaze":"kazesu","kpatch":"kernelpatch","ap":"apatch"
}
KSU_FAMILIES = {key for key,val in MANAGERS.items() if val["kind"]=="ksu"}

def die(message: str) -> None:
    raise SystemExit("ROOT MANAGER ERROR: " + message)

def run(command: list[str], cwd: Path|None=None, timeout: int=240) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)

def read_json_url(url: str, limit: int=5*1024*1024) -> dict:
    headers={"User-Agent":"Jarvis-Builder/1.0","Accept":"application/vnd.github+json"}
    if (urllib.parse.urlsplit(url).hostname or "").lower()=="api.github.com" and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"]="Bearer "+os.environ["GITHUB_TOKEN"]
    req=urllib.request.Request(url,headers=headers)
    with urllib.request.urlopen(req,timeout=45) as response:
        data=response.read(limit+1)
    if len(data)>limit: die("Upstream metadata response exceeded its size limit.")
    return json.loads(data.decode("utf-8"))

def validate_public_url(value: str) -> str:
    try:
        u=urllib.parse.urlsplit(value.strip())
        port=u.port
    except Exception:
        die("The manager URL is malformed.")
    if u.scheme!="https" or not u.hostname or u.username or u.password or port not in (None,443):
        die("Manager links must use public HTTPS without embedded credentials.")
    host=u.hostname.rstrip(".").lower()
    try:
        ip=ipaddress.ip_address(host)
        if not ip.is_global: die("Private or reserved manager URLs are not allowed.")
    except ValueError:
        try:
            records=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
            if not records or any(not ipaddress.ip_address(x[4][0].split("%")[0]).is_global for x in records):
                die("Manager URL resolves to a private or reserved network.")
        except OSError as exc:
            die("Manager hostname could not be resolved: "+str(exc))
    return u.geturl()

def request_download(url: str, limit: int=256*1024*1024, extra_headers: dict|None=None) -> tuple[bytes,str]:
    url=validate_public_url(url)
    headers={"User-Agent":"Jarvis-Builder/1.0"}
    if extra_headers: headers.update(extra_headers)
    req=urllib.request.Request(url,headers=headers)
    try:
        with urllib.request.urlopen(req,timeout=90) as response:
            final=validate_public_url(response.geturl())
            data=response.read(limit+1)
    except (urllib.error.URLError,TimeoutError,OSError) as exc:
        die("Could not download manager file: "+str(exc))
    if len(data)>limit: die("Manager file exceeds the 256 MiB intake limit.")
    return data,final

def normalize_manager(name: str) -> str:
    key=re.sub(r"[^a-z0-9]+","-",name.lower()).strip("-")
    return ALIASES.get(key,key)


def validate_manager_susfs_compatibility(manager: str, susfs_requested: bool) -> None:
    if manager == "kazesu" and susfs_requested:
        die("KazeSU has its own manager-specific SUSFS ABI and mount engine. The classic KernelSU Next SUSFS patches/profiles are not interchangeable, and Jarvis has not verified a matching KazeSU kernel-side integration for this source. No source changes were made; build KazeSU without the classic SUSFS patch or select a verified compatible manager.")


def repo_from_url(value: str) -> tuple[str,str]:
    u=urllib.parse.urlsplit(validate_public_url(value))
    host=(u.hostname or "").lower()
    if host not in {"github.com","www.github.com","gitlab.com","codeberg.org","gitea.com"}:
        return "",""
    parts=[x for x in u.path.split("/") if x]
    if len(parts)<2:
        return "",""
    # Reject raw files, archives, releases and issue/commit pages as repo roots.
    if parts[0] in {"raw","releases","issues","pull","pulls","actions"}:
        return "",""
    owner=parts[0]
    repository=re.sub(r"\.git$","",parts[1])
    if not re.fullmatch(r"[A-Za-z0-9_.-]+",owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+",repository):
        return "",""
    ref=""
    if len(parts)>=4 and parts[2] in {"tree","commit","tag","branch"}:
        ref=parts[3]
    base="https://"+host+"/"+owner+"/"+repository
    git_url=base+".git"
    return owner+"/"+repository,git_url+("|"+ref if ref else "")

def parse_setup_helper(text: str) -> tuple[str,str]:
    if len(text)>1_000_000: die("The setup helper is too large to inspect.")
    patterns=[
        r"""git\s+clone\s+(?:--[^\s]+\s+)*["']?(https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?)[\"'\s]""",
        r"""git\s+clone\s+(?:--[^\s]+\s+)*["']?(https://gitlab\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?)[\"'\s]"""
    ]
    repo=""
    for pattern in patterns:
        m=re.search(pattern,text)
        if m: repo=m.group(1);break
    ref=""
    for pattern in (r"""git\s+checkout\s+["']?([A-Za-z0-9._/-]+)["']?""",r"""git\s+clone[^\n]*--branch\s+["']?([A-Za-z0-9._/-]+)"""):
        m=re.search(pattern,text)
        if m and ".." not in m.group(1) and m.group(1) not in {"HEAD","FETCH_HEAD"}:
            ref=m.group(1);break
    if not repo: die("The linked helper does not contain a recognizable manager Git repository. Jarvis will not execute an arbitrary remote setup.sh. Provide its repository or a patch/archive.")
    return repo,ref

def default_branch(repo_api: str, configured: str) -> str:
    if repo_api:
        try:
            return str(read_json_url(repo_api).get("default_branch") or configured)
        except Exception:
            pass
    return configured

def resolve_ref(repo_url: str, repo_api: str, configured_branch: str, requested_ref: str, mode: str) -> tuple[str,str,str]:
    if requested_ref:
        return requested_ref,"user-specified",""
    if mode=="latest-dev":
        return configured_branch,"latest-default-branch",""
    if repo_api and mode=="latest":
        try:
            release=read_json_url(repo_api.rstrip("/")+"/releases/latest")
            tag=str(release.get("tag_name") or "")
            if tag: return tag,"latest-stable-release",str(release.get("published_at") or "")
        except Exception:
            pass
    branch=default_branch(repo_api,configured_branch)
    return branch,"latest-default-branch",""

def repo_remote(repo_path: Path) -> str:
    p=run(["git","-C",str(repo_path),"remote","get-url","origin"],timeout=20)
    return p.stdout.strip() if p.returncode==0 else ""

def git_root_for(path: Path) -> Path|None:
    current=path.resolve()
    for parent in (current,*current.parents):
        if (parent/".git").exists(): return parent
    return None

def pin_requested_ref(repo_path: Path, repo_url: str, requested: str) -> str:
    fetch=run(["git","-C",str(repo_path),"fetch","--depth=1","origin",requested],timeout=300)
    if fetch.returncode:
        fail("Could not fetch requested immutable manager ref "+requested+": "+(fetch.stderr or fetch.stdout)[-1400:])
    resolved=run(["git","-C",str(repo_path),"rev-parse","FETCH_HEAD^{commit}"],timeout=30)
    if resolved.returncode or not re.fullmatch(r"[0-9a-f]{40}",resolved.stdout.strip()):
        fail("Requested manager ref did not resolve to an immutable commit: "+requested)
    commit=resolved.stdout.strip()
    update=run(["git","-C",str(repo_path),"update-ref","refs/jarvis/requested-manager",commit],timeout=30)
    if update.returncode:
        fail("Could not pin requested manager commit "+commit+" in the local checkout.")
    return commit


def sync_history_branch(repo_path: Path, remote: str, branch: str) -> dict:
    ref="refs/remotes/"+remote+"/"+branch
    refspec="refs/heads/"+branch+":"+ref
    args=["git","-C",str(repo_path),"fetch","--tags"]
    if (repo_path/".git/shallow").exists():
        args.append("--unshallow")
    args += [remote,refspec]
    fetch=run(args,timeout=900)
    if fetch.returncode:
        return {"status":"failed","remote":remote,"branch":branch,"error":(fetch.stderr or fetch.stdout)[-1400:]}
    if (repo_path/".git/shallow").exists():
        return {"status":"still-shallow","remote":remote,"branch":branch}
    return {"status":"ready","remote":remote,"branch":branch,
            "ref":ref,"commit":run(["git","-C",str(repo_path),"rev-parse",ref],timeout=30).stdout.strip()}


def inspect_susfs_next_fork(compare_url: str, fork_api: str, fork_branch: str) -> dict:
    """Compare the SUSFS fork with upstream and resolve its HEAD from the branch API.

    GitHub's compare response does not consistently include a top-level
    head_commit object. The branch endpoint is authoritative for the fork HEAD;
    the compare commits array is used as a consistency check when present.
    """
    comparison=read_json_url(compare_url,5*1024*1024)
    branch_url=fork_api.rstrip("/")+"/branches/"+urllib.parse.quote(fork_branch,safe="")
    fork_branch_record=read_json_url(branch_url,2*1024*1024)
    fork_commit=fork_branch_record.get("commit") or {}
    fork_head=str(fork_commit.get("sha") or "")

    merge_base_record=comparison.get("merge_base_commit")
    if not isinstance(merge_base_record,dict):
        merge_base_record=comparison.get("merge_base")
    if not isinstance(merge_base_record,dict):
        merge_base_record={}
    base_record=comparison.get("base_commit") or {}
    head_record=comparison.get("head_commit") or {}
    compare_commits=comparison.get("commits") or []
    compare_head=str(
        head_record.get("sha")
        or (compare_commits[-1].get("sha") if compare_commits and isinstance(compare_commits[-1],dict) else "")
        or ""
    )

    # A branch update between the comparison and branch lookup must not be
    # silently accepted as a coherent snapshot.
    if compare_head and fork_head and compare_head.lower()!=fork_head.lower():
        die(
            "The SUSFS fork branch moved while its upstream comparison was being read. "
            "Retry the comparison so the fork HEAD and ahead/behind counts refer to the same revision."
        )

    return {
        "upstream":"https://github.com/KernelSU-Next/KernelSU-Next/tree/dev",
        "fork":"https://github.com/pershoot/KernelSU-Next/tree/"+fork_branch,
        "status":comparison.get("status",""),
        "ahead_by":int(comparison.get("ahead_by",0) or 0),
        "behind_by":int(comparison.get("behind_by",0) or 0),
        "merge_base":merge_base_record.get("sha",""),
        "latest_upstream_head":base_record.get("sha",""),
        "fork_head":fork_head,
        "comparison_head":compare_head,
        "fork_branch_api":branch_url
    }


def sync_git_repo(repo_url: str, repo_api: str, branch: str, requested_ref: str, mode: str, destination: Path) -> dict:
    selected,source,published=resolve_ref(repo_url,repo_api,branch,requested_ref,mode)
    created=False
    if destination.exists():
        if not (destination/".git").exists():
            die("The manager destination exists but is not a Git checkout. It was preserved: "+str(destination))
        remote=repo_remote(destination)
        if re.sub(r"\.git$","",remote.rstrip("/"))!=re.sub(r"\.git$","",repo_url.rstrip("/")):
            die("The existing manager checkout points at "+remote+", not the requested upstream "+repo_url+". It was preserved.")
        status=run(["git","-C",str(destination),"status","--porcelain"],timeout=30)
        if status.returncode or status.stdout.strip():
            die("The existing manager checkout contains provider changes. They were preserved; automatic hard-reset is forbidden. A separate clean source checkout is required.")
    else:
        destination.parent.mkdir(parents=True,exist_ok=True)
        clone=run(["git","clone","--filter=blob:none","--no-checkout",repo_url,str(destination)],timeout=360)
        if clone.returncode:
            die("Could not clone manager source "+repo_url+": "+(clone.stderr or clone.stdout)[-1400:])
        created=True
    pin=pin_requested_ref(destination,repo_url,selected)
    branch_history=sync_history_branch(destination,"origin",branch)
    if branch_history["status"]!="ready":
        die("Could not obtain complete history for manager version calculation on "+branch+
            ": "+str(branch_history.get("error") or branch_history["status"]))
    checkout=run(["git","-C",str(destination),"checkout","--detach","refs/jarvis/requested-manager"],timeout=120)
    if checkout.returncode:
        die("Could not check out requested manager commit "+pin+": "+(checkout.stderr or checkout.stdout)[-1200:])
    actual=run(["git","-C",str(destination),"rev-parse","HEAD"],timeout=30).stdout.strip()
    if actual!=pin:
        die("Manager checkout differs from requested commit: expected "+pin+", got "+actual)
    return {
        "path":str(destination),"ref":selected,"ref_source":source,
        "commit":actual,"published_at":published,"synced":True,
        "updated_existing_checkout":not created,
        "requested_commit_ref":"refs/jarvis/requested-manager",
        "history_branch":branch_history
    }



def find_kernel_root(source: Path) -> Path:
    candidates=[]
    for base,dirs,names in os.walk(source):
        rel=Path(base).relative_to(source)
        if len(rel.parts)>6: dirs[:]=[];continue
        dirs[:]=[d for d in dirs if d not in {".git",".repo","out","build","node_modules",".jarvis-root-managers"}]
        p=Path(base)
        if "Makefile" in names and any((p/x).is_dir() for x in ("arch/arm64/configs","common/arch/arm64/configs","aosp/arch/arm64/configs")):
            score=10+(5 if (p/"drivers/Kconfig").is_file() else 0)+(2 if p==source else 0)
            candidates.append((score,-len(rel.parts),p))
    if not candidates: die("No Android ARM64 kernel source root was found. A ROM/boot image is not kernel source.")
    candidates.sort(reverse=True,key=lambda x:(x[0],x[1]))
    top=candidates[0]
    if len([x for x in candidates if x[:2]==top[:2]])>1: die("Multiple kernel roots were found. No arbitrary root was selected.")
    return top[2]

def find_existing(root: Path) -> dict:
    for relative in ("common/drivers/kernelsu","drivers/kernelsu","aosp/drivers/kernelsu"):
        link=root/relative
        if not link.exists() and not link.is_symlink(): continue
        resolved=link.resolve()
        gitroot=git_root_for(resolved)
        remote=repo_remote(gitroot) if gitroot else ""
        identity=(str(resolved)+" "+remote).lower()
        manager="kernelsu-next" if "kernelsu-next" in identity else (
            "sukisu-nova" if ("sukisu" in identity or "sukisu-nova" in identity) else (
            "bakasu" if "bakasu" in identity else (
            "kowsu" if "kowsu" in identity else (
            "kazesu" if "kazesu" in identity else (
            "finasu" if "finasu" in identity else "kernelsu")))))
        return {"path":str(link),"resolved":str(resolved),"is_symlink":link.is_symlink(),"git_root":str(gitroot) if gitroot else "",
                "remote":remote,"manager":manager,"manager_commit":run(["git","-C",str(gitroot),"rev-parse","HEAD"]).stdout.strip() if gitroot else ""}
    return {"path":"","resolved":"","is_symlink":False,"git_root":"","remote":"","manager":"none","manager_commit":""}

def find_drivers(root: Path) -> Path:
    for relative in ("common/drivers","drivers","aosp/drivers"):
        p=root/relative
        if (p/"Makefile").is_file() and (p/"Kconfig").is_file(): return p
    die("Kernel source has no drivers/Makefile and drivers/Kconfig pair.")

def locate_manager_kernel(repo_path: Path, subdir: str) -> Path:
    if subdir:
        candidates=[repo_path/subdir,repo_path/"kernel",repo_path/"drivers/kernelsu"]
        for p in candidates:
            if (p/"Kconfig").is_file() and (p/"Makefile").is_file(): return p
    candidates=[]
    for p in repo_path.rglob("Kconfig"):
        if ".git" in p.parts or len(p.relative_to(repo_path).parts)>7: continue
        text=p.read_text(encoding="utf-8",errors="ignore")
        if re.search(r"(?m)^\s*config\s+KSU\s*$",text) and (p.parent/"Makefile").is_file():
            candidates.append(p.parent)
    if len(candidates)==1: return candidates[0]
    die("Manager source has no unique kernel Kconfig/Makefile integration. Provider source was preserved.")

def wire_kernel_manager(root: Path, kernel_source: Path, manager: str, allow_manager_switch: bool=False) -> dict:
    drivers=find_drivers(root)
    link=drivers/"kernelsu"
    previous={"state":"absent"}
    if link.is_symlink():
        previous={"state":"symlink","target":str(link.resolve())}
        if link.resolve()!=kernel_source.resolve():
            existing=link.resolve()
            # Only retarget Jarvis-managed links; provider-owned integration is preserved.
            if ".jarvis-root-managers" not in str(existing) and not allow_manager_switch:
                die("Provider already has a non-Jarvis KernelSU integration at "+str(link)+". It was preserved. An explicit manager selection is required to switch.")
            link.unlink()
            link.symlink_to(os.path.relpath(kernel_source,drivers),target_is_directory=True)
    elif link.exists():
        if not link.is_dir(): die("drivers/kernelsu is a file; it was preserved.")
        old_backup=root/".jarvis-root-manager-backups"/"provider-kernelsu"
        if old_backup.exists(): die("A provider manager backup already exists; refusing a second move.")
        old_backup.parent.mkdir(parents=True,exist_ok=True)
        shutil.move(str(link),str(old_backup))
        previous={"state":"provider-directory-backed-up","backup":str(old_backup.relative_to(root))}
        link.symlink_to(os.path.relpath(kernel_source,drivers),target_is_directory=True)
    else:
        link.symlink_to(os.path.relpath(kernel_source,drivers),target_is_directory=True)

    makefile=drivers/"Makefile"
    make_text=makefile.read_text(encoding="utf-8",errors="ignore")
    pattern=re.compile(r"(?m)^\s*obj-\$\(CONFIG_[A-Z0-9_]+\)\s*\+=\s*kernelsu/?\s*$")
    entries=pattern.findall(make_text)
    if entries and not any("CONFIG_KSU" in entry for entry in entries):
        die("Provider Makefile already wires kernelsu through a different config. Existing rule preserved.")
    if not entries:
        makefile.write_text(make_text.rstrip()+"\n\n# Jarvis root manager integration: "+manager+"\nobj-$(CONFIG_KSU) += kernelsu/\n",encoding="utf-8")

    kconfig=drivers/"Kconfig"
    text=kconfig.read_text(encoding="utf-8",errors="ignore")
    include='source "drivers/kernelsu/Kconfig"'
    if include not in text:
        if "endmenu" in text:
            pos=text.rfind("endmenu")
            text=text[:pos]+include+"\n\n"+text[pos:]
        else:
            text=text.rstrip()+"\n"+include+"\n"
        kconfig.write_text(text,encoding="utf-8")
    upstream=(kernel_source/"Kconfig").read_text(encoding="utf-8",errors="ignore")
    if not re.search(r"(?m)^\s*config\s+KSU\s*$",upstream):
        die("The selected manager source does not declare CONFIG_KSU. Integration refused.")
    return {"manager":manager,"drivers":str(drivers.relative_to(root)),"manager_kernel_source":str(kernel_source.relative_to(root)),
            "symlink":str(link.relative_to(root)),"previous_provider_integration":previous,"additive":True}

def stabilize_next_kbuild(kernel_source: Path) -> dict:
    """Avoid KernelSU-Next's pre-config parse-time error during mrproper."""
    path=kernel_source/"Kbuild"
    if not path.is_file(): return {"status":"not-needed","reason":"No Kbuild guard file."}
    content=path.read_text(encoding="utf-8",errors="ignore")
    error='$(error "KernelSU requires either CONFIG_KPROBES=y or CONFIG_KSU_SUSFS=y")'
    warning='$(warning "KernelSU requires either CONFIG_KPROBES=y or CONFIG_KSU_SUSFS=y")'
    if error in content:
        path.write_text(content.replace(error,warning),encoding="utf-8")
        return {"status":"adapted","change":"Demoted pre-config Kbuild guard from error to warning; final config verification remains mandatory."}
    return {"status":"not-needed","reason":"Upstream guard has changed or is absent."}

def compute_manager_version(repo_path: Path, manager: str, branch: str, remote: str="origin") -> dict:
    kbuild=repo_path/"kernel/Kbuild"
    if not kbuild.is_file() or "BASE_BRANCH" not in kbuild.read_text(encoding="utf-8",errors="ignore"):
        return {"status":"not-applicable"}
    history=sync_history_branch(repo_path,remote,branch)
    if history["status"]!="ready":
        return {"status":"unresolved-history","remote":remote,"branch":branch,"details":history}
    base_ref="refs/remotes/"+remote+"/"+branch
    base=run(["git","-C",str(repo_path),"merge-base","HEAD",base_ref],timeout=120)
    base_commit=base.stdout.strip() if base.returncode==0 else ""
    if not base_commit:
        return {"status":"unresolved-merge-base","remote":remote,"branch":branch}
    count=run(["git","-C",str(repo_path),"rev-list","--count",base_commit],timeout=120)
    if count.returncode or not count.stdout.strip().isdigit():
        return {"status":"unresolved-commit-count","base_commit":base_commit}
    version_code=30000+int(count.stdout.strip())
    version_tag=run(["git","-C",str(repo_path),"describe","--tags","--abbrev=0",base_commit],timeout=60)
    tag=version_tag.stdout.strip() if version_tag.returncode==0 else "unknown"
    contents=kbuild.read_text(encoding="utf-8",errors="ignore")
    marker="# CI: deterministic KSU_VERSION"
    if marker in contents:
        contents=re.sub(r"(?m)^KSU_VERSION := .*\n","",contents)
        contents=re.sub(r"(?m)^KSU_VERSION_TAG := .*\n","",contents)
        contents=contents.replace(marker+" (Jarvis root-manager sync)","")
        contents=contents.rstrip()+"\n"
    contents += "\n"+marker+" (Jarvis root-manager sync)\nKSU_VERSION := "+str(version_code)+"\nKSU_VERSION_TAG := \""+tag+"\"\n"
    kbuild.write_text(contents,encoding="utf-8")
    return {"status":"pinned","version_code":version_code,"base_commit":base_commit,"tag":tag,
            "upstream_branch":branch,"version_history_remote":remote,"history_commit":history["commit"]}

class TelegramChannelParser(html.parser.HTMLParser):
    """Parse Telegram's real nested public channel-message structure."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.posts=[]
        self.current=None
        self.div_stack=[]
        self.text_depth=0
        self.doc_depth=0
        self._content_tags=[]

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        classes=attrs.get("class","")
        # Telegram places data-post on the inner tgme_widget_message element,
        # not on its outer tgme_widget_message_wrap container.
        # Treat any Telegram div carrying data-post as a message root.
        # Telegram has changed wrapper class names several times; the stable
        # data-post attribute is the reliable message identifier.
        is_message_root=(tag=="div" and bool(attrs.get("data-post")) and "/" in attrs.get("data-post",""))
        if is_message_root:
            if self.current is not None:
                self.posts.append(self.current)
            self.current={
                "post":attrs.get("data-post",""),
                "text":[],"documents":[],"links":[],"date":"",
                "filename_candidates":[],"raw_text":[]
            }
            self.div_stack=["message"]
            self.text_depth=0
            self.doc_depth=0
            self._content_tags=[]
            return
        if self.current is None:
            return
        if tag=="div":
            self.div_stack.append("")
        if tag in {"div","span","a"}:
            if "tgme_widget_message_text" in classes or "js-message_text" in classes or "tgme_widget_message_caption" in classes:
                self.text_depth+=1
                self._content_tags.append((tag,"text"))
            elif "tgme_widget_message_document_name" in classes:
                self.doc_depth+=1
                self._content_tags.append((tag,"document"))
        if tag=="time" and attrs.get("datetime"):
            self.current["date"]=attrs["datetime"]
        if tag=="a" and attrs.get("href"):
            href=attrs["href"]
            self.current["links"].append(href)
            decoded=urllib.parse.unquote(href)
            file_name=decoded.rsplit("/",1)[-1].split("?",1)[0]
            if file_name.lower().endswith(".apk"):
                self.current["filename_candidates"].append(file_name)

    def handle_data(self,data):
        if self.current is None:
            return
        self.current["raw_text"].append(data)
        if self.text_depth:
            self.current["text"].append(data)
        if self.doc_depth:
            self.current["documents"].append(data)

    def handle_endtag(self,tag):
        if self.current is None:
            return
        for index in range(len(self._content_tags)-1,-1,-1):
            content_tag,kind=self._content_tags[index]
            if content_tag==tag:
                self._content_tags.pop(index)
                if kind=="text": self.text_depth=max(0,self.text_depth-1)
                elif kind=="document": self.doc_depth=max(0,self.doc_depth-1)
                break
        if tag=="div" and self.div_stack:
            marker=self.div_stack.pop()
            if marker=="message" or not self.div_stack:
                self.posts.append(self.current)
                self.current=None
                self.div_stack=[]
                self.text_depth=0
                self.doc_depth=0
                self._content_tags=[]

    def close(self):
        super().close()
        if self.current is not None:
            self.posts.append(self.current)
            self.current=None


class DiscoveryAnchorParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links=[]
        self.current=None
    def handle_starttag(self,tag,attrs):
        if tag=="a":
            a=dict(attrs)
            if a.get("href"):
                self.current={"url":a["href"],"text":[]}
    def handle_data(self,data):
        if self.current is not None:self.current["text"].append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self.current is not None:
            self.links.append({"url":self.current["url"],"title":" ".join(self.current["text"]).strip()})
            self.current=None


def discover_telegram_source(url: str, limit: int=5) -> dict:
    channel=urllib.parse.urlsplit(url).path.strip("/").split("/")[0]
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}",channel):
        return {"url":url,"status":"invalid-channel-link"}
    preview="https://t.me/s/"+channel
    try:
        req=urllib.request.Request(preview,headers={"User-Agent":"Mozilla/5.0 (compatible; JarvisBuilder/1.0)","Accept":"text/html"})
        with urllib.request.urlopen(req,timeout=35) as response:
            body=response.read(8*1024*1024+1)
        if len(body)>8*1024*1024:
            return {"url":preview,"status":"inspection-limit-exceeded"}
        parser=TelegramChannelParser()
        parser.feed(body.decode("utf-8","replace"))
        parser.close()
        posts=[]
        for post in parser.posts:
            text_value=" ".join(" ".join(post["text"]+post["documents"]).split())
            if not text_value:continue
            versions=re.findall(r"\bv?\d+\.\d+(?:\.\d+){0,2}\b",text_value)
            apk_names=re.findall(r"[A-Za-z0-9_.+-]+\.apk\b",text_value,re.I)
            posts.append({
                "post":post["post"],"date":post["date"],"versions":versions[:8],
                "apk_names":apk_names[:6],"links":post["links"][:12],"summary":text_value[:900]
            })
            if len(posts)>=limit:break
        return {"url":preview,"status":"read","latest_posts":posts}
    except Exception as exc:
        return {"url":preview,"status":"unavailable","error":str(exc)[:300]}


def discover_community_sources(query: str, limit: int=8) -> list[dict]:
    search_url="https://html.duckduckgo.com/html/?"+urllib.parse.urlencode({"q":query})
    try:
        req=urllib.request.Request(search_url,headers={"User-Agent":"Mozilla/5.0 (compatible; JarvisBuilder/1.0)","Accept":"text/html"})
        with urllib.request.urlopen(req,timeout=35) as response:
            body=response.read(4*1024*1024+1)
        if len(body)>4*1024*1024:return [{"search_url":search_url,"status":"inspection-limit-exceeded"}]
        parser=DiscoveryAnchorParser();parser.feed(body.decode("utf-8","replace"))
        found=[]
        for link in parser.links:
            href=link["url"]
            if "uddg=" in href:
                href=urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("uddg",[href])[0]
            host=(urllib.parse.urlsplit(href).hostname or "").lower()
            if host.endswith("xdaforums.com") or host.endswith("gitlab.com") or host.endswith("t.me"):
                found.append({"title":link["title"][:180],"url":href,"domain":host})
            if len(found)>=limit:break
        return found
    except Exception as exc:
        return [{"search_url":search_url,"status":"unavailable","error":str(exc)[:300]}]


def discover_manager_sources(manager: str, definition: dict) -> dict:
    evidence={
        "manager":manager,
        "primary_source":{"repository":definition.get("repo",""),"api":definition.get("api","")},
        "official_release_source":definition.get("release_sources",[]),
        "ci_or_update_sources":definition.get("ci_sources",[]),
        "community_queries":definition.get("community_queries",[]),
        "github_latest_release":{},
        "telegram_or_ci_posts":[],
        "community_discussions":[],
        "policy":"Compare maintainer Git/CI/release sources. XDA threads are corroborating evidence only; forum attachments are not applied as source code."
    }
    api=definition.get("api","")
    if api:
        try:
            release=read_json_url(api.rstrip("/")+"/releases/latest",6*1024*1024)
            evidence["github_latest_release"]={
                "tag":release.get("tag_name",""),
                "published_at":release.get("published_at",""),
                "url":release.get("html_url",""),
                "assets":[{"name":x.get("name",""),"digest":x.get("digest",""),"url":x.get("browser_download_url","")}
                          for x in release.get("assets",[])[:24]]
            }
        except Exception as exc:
            evidence["github_latest_release"]={"status":"unavailable","error":str(exc)[:300]}
    for source in definition.get("ci_sources",[]):
        if (urllib.parse.urlsplit(source).hostname or "").lower() in {"t.me","www.t.me"}:
            evidence["telegram_or_ci_posts"].append(discover_telegram_source(source,5))
        else:
            evidence["telegram_or_ci_posts"].append({"url":source,"status":"official-CI-source"})
    for query in definition.get("community_queries",[]):
        evidence["community_discussions"].append({"query":query,"results":discover_community_sources(query,5)})
    return evidence


def resolve_ksunext_actions_ci(variant: str) -> dict:
    """Fallback to the exact upstream Build Manager CI workflow if Telegram preview is unavailable."""
    if variant not in {"normal","spoofed"}:
        die("KernelSU Next CI variant must be normal or spoofed.")
    api="https://api.github.com/repos/KernelSU-Next/KernelSU-Next"
    try:
        payload=read_json_url(api+"/actions/runs?branch=dev&per_page=100",12*1024*1024)
    except Exception as exc:
        die("Neither Telegram preview nor the official KernelSU Next CI API could provide manager metadata: "+str(exc))
    runs=payload.get("workflow_runs",[])
    candidates=[]
    for run_info in runs:
        name=str(run_info.get("name","")).lower()
        path=str(run_info.get("path","")).lower()
        if not ("build manager ci" in name or path.endswith("build-manager-ci.yml")):
            continue
        if run_info.get("status")!="completed" or run_info.get("conclusion")!="success":
            continue
        if run_info.get("head_branch")!="dev":
            continue
        candidates.append(run_info)
    candidates.sort(key=lambda x:(str(x.get("created_at","")),int(x.get("run_number",0))),reverse=True)
    artifact_name="manager-spoofed" if variant=="spoofed" else "manager"
    for run_info in candidates:
        run_id=str(run_info.get("id",""))
        if not re.fullmatch(r"\d+",run_id):
            continue
        try:
            artifact_data=read_json_url(api+"/actions/runs/"+run_id+"/artifacts",6*1024*1024)
            names={str(item.get("name","")) for item in artifact_data.get("artifacts",[]) if not item.get("expired")}
        except Exception:
            continue
        # A run with both variants is ideal: the chosen APK and source are from
        # the same upstream build. A single matching artifact is still usable.
        if artifact_name not in names:
            continue
        commit=str(run_info.get("head_sha",""))
        if not re.fullmatch(r"[0-9a-f]{40}",commit):
            continue
        return {
            "post":"", "date":str(run_info.get("created_at","")),
            "variant":variant,"filename":"",
            "manager_build_number":str(run_info.get("run_number","")),
            "ci_id":"","commit":commit,
            "commit_url":"https://github.com/KernelSU-Next/KernelSU-Next/commit/"+commit,
            "workflow_run_id":run_id,
            "workflow_url":str(run_info.get("html_url","")),
            "text":"Official Build Manager CI workflow; variant artifact verified.",
            "source":"official-github-actions-ci-fallback",
            "channel_url":"https://t.me/ksunext_ci",
            "artifact_names":sorted(names),
            "upgrade_warning":"Spoofed builds use a different package identity; switching or updating spoofed releases may require uninstalling the previous spoofed manager first."
        }
    die("The official KernelSU Next Build Manager CI has no successful dev run with the required "+artifact_name+" artifact. No stable release or different variant was substituted.")


def resolve_ksunext_ci_run_for_commit(commit: str, variant: str) -> dict:
    """Find the successful Manager CI artifact produced by this exact source SHA."""
    if not re.fullmatch(r"[0-9a-fA-F]{40}",commit):
        die("KernelSU-Next Telegram release did not resolve to a complete immutable SHA.")
    api="https://api.github.com/repos/KernelSU-Next/KernelSU-Next"
    payload=read_json_url(api+"/actions/runs?branch=dev&per_page=100",12*1024*1024)
    expected="manager-spoofed" if variant=="spoofed" else "manager"
    candidates=[]
    for item in payload.get("workflow_runs",[]):
        name=str(item.get("name","")).lower()
        path=str(item.get("path","")).lower()
        if not ("build manager ci" in name or path.endswith("build-manager-ci.yml")):
            continue
        if item.get("status")!="completed" or item.get("conclusion")!="success":
            continue
        if str(item.get("head_branch") or "")!="dev":
            continue
        if str(item.get("head_sha") or "").lower()!=commit.lower():
            continue
        candidates.append(item)
    candidates.sort(key=lambda x:(str(x.get("created_at","")),int(x.get("run_number",0))),reverse=True)
    for item in candidates:
        run_id=str(item.get("id",""))
        if not re.fullmatch(r"\d+",run_id):
            continue
        try:
            artifact_data=read_json_url(api+"/actions/runs/"+run_id+"/artifacts",6*1024*1024)
        except Exception:
            continue
        artifact=next((x for x in artifact_data.get("artifacts",[])
                       if str(x.get("name","")).casefold()==expected.casefold()
                       and not x.get("expired") and x.get("archive_download_url")),None)
        if artifact:
            return {
                "workflow_run_id":run_id,
                "workflow_url":str(item.get("html_url","")),
                "commit":commit.lower(),
                "variant":variant,
                "artifact":expected,
                "artifact_id":artifact.get("id"),
                "date":str(item.get("created_at","")),
                "source":"exact-commit-manager-ci"
            }
    die("Telegram selected KernelSU-Next commit "+commit+
        " has no successful matching "+variant+" Manager CI artifact on the official dev branch. Jarvis will not substitute an APK built from a different source commit.")


def resolve_ksunext_ci(channel_url: str, variant: str) -> dict:
    variant=variant.lower().strip()
    if variant not in {"normal","spoofed"}:
        die("KernelSU Next has Normal and Spoofed builds. Choose one before syncing the manager.")
    parsed_channel=urllib.parse.urlsplit(channel_url)
    if (parsed_channel.hostname or "").lower() not in {"t.me","www.t.me","telegram.me","www.telegram.me"}:
        die("KernelSU Next CI source must be a public Telegram channel URL.")
    channel_parts=[part for part in parsed_channel.path.strip("/").split("/") if part]
    channel_name=channel_parts[1] if len(channel_parts)>1 and channel_parts[0].lower()=="s" else (channel_parts[0] if channel_parts else "")
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}",channel_name):
        die("Invalid KernelSU Next CI channel URL.")
    preview="https://t.me/s/"+channel_name
    all_posts=[]
    before=""
    pages=0
    # Telegram's public preview is paginated. Search up to eight batches so a
    # Normal release isn't missed merely because recent Spoofed posts filled
    # the first page (or vice versa).
    while pages<8:
        page_url=preview+("?before="+before if before else "")
        request=urllib.request.Request(page_url,headers={"User-Agent":"Mozilla/5.0 (compatible; JarvisBuilder/1.0)","Accept":"text/html"})
        try:
            with urllib.request.urlopen(request,timeout=45) as response:
                body=response.read(12*1024*1024+1)
        except (urllib.error.URLError,TimeoutError,OSError) as exc:
            if pages==0:die("Could not inspect KernelSU Next CI channel "+preview+": "+str(exc))
            break
        if len(body)>12*1024*1024:
            die("Telegram CI channel preview exceeded the 12 MiB inspection limit.")
        parser=TelegramChannelParser()
        parser.feed(body.decode("utf-8","replace"))
        parser.close()
        if not parser.posts:break
        all_posts.extend(parser.posts)
        ids=[]
        for post in parser.posts:
            match=re.search(r"/(\d+)$",str(post.get("post","")))
            if match:ids.append(int(match.group(1)))
        if not ids:break
        next_before=str(min(ids))
        if next_before==before:break
        before=next_before
        pages+=1
        # Stop once this variant has a complete post with an immutable commit
        # or workflow link. Older pages are only needed for a missing variant.
        found=False
        for post in parser.posts:
            combined=" ".join(post.get("raw_text",[])+post.get("text",[])+post.get("documents",[])+post.get("filename_candidates",[]))
            low=combined.lower()
            is_variant=("spoofed" in low) if variant=="spoofed" else ("spoofed" not in low and bool(re.search(r"(?i)normal|manager",low)))
            has_manager=bool(re.search(r"(?i)kernel.?su.?next|manager",low))
            has_link=any(re.search(r"github\.com/KernelSU-Next/KernelSU-Next/(?:commit|actions/runs)/",x,re.I) for x in post.get("links",[]))
            if is_variant and has_manager and has_link:
                found=True;break
        if found:break
    # Reuse the full parser result but preserve Telegram's newest-first order.
    parser_posts=all_posts
    matches=[]
    for post in parser_posts:
        text_value=" ".join(" ".join(post.get("raw_text",[])+post["text"]+post["documents"]+post.get("filename_candidates",[])).split())
        apk_candidates=re.findall(r"(?i)([A-Za-z0-9_.+-]*KernelSU[_-]Next[A-Za-z0-9_.+-]*\.apk|[A-Za-z0-9_.+-]*manager[A-Za-z0-9_.+-]*\.apk)",text_value)
        apk_match=re.search(r"(?i)(KernelSU_Next_[A-Za-z0-9._+-]+\.apk)",text_value)
        if not apk_match and not apk_candidates and not re.search(r"(?i)\bmanager\b|#ci[_\s-]?\d+",text_value):
            continue
        if re.search(r"(?i)spoofed",text_value) or any("spoofed" in x.lower() for x in apk_candidates):
            post_variant="spoofed"
        elif re.search(r"(?i)normal|release manager build|ci manager",text_value) or apk_candidates:
            post_variant="normal"
        else:
            continue
        if post_variant!=variant:continue
        links=post["links"]
        commit_url=next((x for x in links if re.search(r"github\.com/KernelSU-Next/KernelSU-Next/commit/[0-9a-f]{7,40}",x,re.I)),"")
        run_url=next((x for x in links if re.search(r"github\.com/KernelSU-Next/KernelSU-Next/actions/runs/\d+",x,re.I)),"")
        commit_match=re.search(r"/commit/([0-9a-f]{7,40})",commit_url,re.I)
        run_match=re.search(r"/actions/runs/(\d+)",run_url)
        run_id=run_match.group(1) if run_match else ""
        commit=commit_match.group(1) if commit_match else ""
        if run_id and len(commit)<40:
            try:
                run_info=read_json_url("https://api.github.com/repos/KernelSU-Next/KernelSU-Next/actions/runs/"+run_id,4*1024*1024)
                commit=str(run_info.get("head_sha") or commit)
            except Exception:
                pass
        if commit and len(commit)<40:
            try:
                commit_info=read_json_url("https://api.github.com/repos/KernelSU-Next/KernelSU-Next/commits/"+urllib.parse.quote(commit,safe=""),4*1024*1024)
                commit=str(commit_info.get("sha") or commit)
            except Exception:
                pass
        filename=apk_match.group(1) if apk_match else (apk_candidates[0] if apk_candidates else (post.get("filename_candidates") or [""])[0])
        build_match=re.search(r"_(\d+)-release\.apk",filename,re.I)
        ci_match=re.search(r"#ci[_\s-]?(\d+)",text_value,re.I)
        matches.append({
            "post":post["post"],"date":post["date"],"variant":variant,"filename":filename,
            "manager_build_number":build_match.group(1) if build_match else "",
            "ci_id":ci_match.group(1) if ci_match else "",
            "commit":commit,"commit_url":commit_url,"workflow_run_id":run_id,
            "workflow_url":run_url,"text":text_value[:2400]
        })
    selected=next((item for item in matches if re.fullmatch(r"[0-9a-fA-F]{40}",item.get("commit",""))),None)
    if selected is None:
        fallback=resolve_ksunext_actions_ci(variant)
        fallback["telegram_discovery"]={
            "channel_url":preview,
            "pages_searched":pages+1,
            "posts_parsed":len(all_posts),
            "matching_variant_posts":len(matches),
            "status":"public-preview-unavailable-or-unmatched"
        }
        return fallback
    if selected.get("workflow_run_id"):
        run_info=read_json_url("https://api.github.com/repos/KernelSU-Next/KernelSU-Next/actions/runs/"+selected["workflow_run_id"],4*1024*1024)
        run_sha=str(run_info.get("head_sha") or "").lower()
        if run_sha!=selected["commit"].lower():
            die("KernelSU-Next Telegram post links a workflow run whose source SHA differs from the Telegram commit. No mismatched manager APK will be packaged.")
        exact_artifact=resolve_ksunext_ci_run_for_commit(selected["commit"],variant)
        if exact_artifact["workflow_run_id"]!=selected["workflow_run_id"]:
            die("KernelSU-Next Telegram workflow and exact-commit artifact lookup disagree. No manager APK was selected.")
    else:
        exact_artifact=resolve_ksunext_ci_run_for_commit(selected["commit"],variant)
        selected["workflow_run_id"]=exact_artifact["workflow_run_id"]
        selected["workflow_url"]=exact_artifact["workflow_url"]
        selected["artifact_name"]=exact_artifact["artifact"]
    selected["source"]="telegram-ci"
    selected["channel_url"]=preview
    selected["pages_searched"]=pages+1
    selected["upgrade_warning"]="Spoofed builds use a different package identity; switching or updating spoofed releases may require uninstalling the previous spoofed manager first."
    return selected

def download_ksunext_ci_artifact(run_id: str, variant: str, artifact_dir: Path,
                                expected_commit: str="") -> dict:
    """Download the exact public upstream manager artifact without a cross-repo GITHUB_TOKEN.

    The workflow's GITHUB_TOKEN is scoped to Jarvis-Computing-Field and cannot
    authorize downloads from KernelSU-Next/KernelSU-Next. Public artifact bytes
    are therefore fetched through nightly.link's suite+artifact URL, after the
    official GitHub API has identified and verified the exact run and artifact.
    """
    api="https://api.github.com/repos/KernelSU-Next/KernelSU-Next"
    if not re.fullmatch(r"\d+",str(run_id or "")):
        return {"status":"not-available","reason":"The channel post did not expose a valid GitHub Actions run ID."}
    expected="manager-spoofed" if variant=="spoofed" else "manager"
    try:
        run_info=read_json_url(api+"/actions/runs/"+str(run_id),4*1024*1024)
        data=read_json_url(api+"/actions/runs/"+str(run_id)+"/artifacts",4*1024*1024)
    except Exception as exc:
        return {"status":"unavailable","reason":"Could not inspect the official manager CI run/artifacts: "+str(exc)}
    actual_commit=str(run_info.get("head_sha") or "").lower()
    if (str(run_info.get("id") or "")!=str(run_id)
            or run_info.get("head_branch")!="dev"
            or run_info.get("status")!="completed"
            or run_info.get("conclusion")!="success"):
        return {"status":"rejected","reason":"The manager artifact does not belong to a completed successful official dev run."}
    if expected_commit and actual_commit!=expected_commit.lower():
        return {"status":"rejected","reason":"The manager artifact run SHA differs from the selected immutable KernelSU-Next CI commit."}
    artifacts=[
        item for item in data.get("artifacts",[])
        if str(item.get("name","")).casefold()==expected.casefold()
        and not item.get("expired")
        and str((item.get("workflow_run") or {}).get("id") or run_id)==str(run_id)
    ]
    if not artifacts:
        return {"status":"not-available","reason":"The selected "+variant+" CI artifact is no longer retained upstream."}
    artifact=artifacts[0]
    artifact_id=str(artifact.get("id") or "")
    check_suite_id=str(run_info.get("check_suite_id") or "")
    if not re.fullmatch(r"\d+",artifact_id) or not re.fullmatch(r"\d+",check_suite_id):
        return {"status":"unavailable","reason":"GitHub did not expose a valid check-suite ID and artifact ID for the selected manager build."}

    # GitHub's artifact ZIP endpoint requires Actions: read on the *upstream*
    # repository. Jarvis's GITHUB_TOKEN belongs to this repository only.
    # nightly.link provides anonymous downloads for public repositories using
    # the exact GitHub check-suite and artifact IDs.
    download_url=(
        "https://nightly.link/KernelSU-Next/KernelSU-Next/suites/"
        +check_suite_id+"/artifacts/"+artifact_id
    )
    try:
        archive_data,final_url=request_download(download_url,160*1024*1024)
    except SystemExit as exc:
        # The manager APK is a companion artifact, not kernel source. A public
        # mirror outage must be reported, not allowed to abort a valid SUSFS
        # source integration. The caller still enforces KernelSU-Next + SUSFS.
        reason=str(exc)
        print("WARNING: KernelSU-Next manager APK could not be downloaded; kernel integration remains mandatory: "+reason,
              file=sys.stderr)
        return {"status":"unavailable","reason":reason,"download_url":download_url,
                "download_service":"nightly.link","upstream_run_id":run_id,
                "upstream_commit":actual_commit}
    try:
        temp=Path(tempfile.mkdtemp(prefix="jarvis-ksunext-artifact-"))
        extract_archive(archive_data,temp)
        apks=list(temp.rglob("*.apk"))
        if not apks:
            return {"status":"empty-artifact","reason":"The selected CI artifact contained no APK.",
                    "upstream_run_id":run_id,"upstream_commit":actual_commit}
        valid_apks=[]
        for candidate in apks:
            try:
                with zipfile.ZipFile(candidate) as archive:
                    if "AndroidManifest.xml" in archive.namelist():
                        valid_apks.append(candidate)
            except zipfile.BadZipFile:
                continue
        if not valid_apks:
            return {"status":"invalid-apk","reason":"The selected CI artifact contains no structurally valid Android APK.",
                    "upstream_run_id":run_id,"upstream_commit":actual_commit}
        valid_apks.sort(key=lambda path:(0 if "kernel" in path.name.lower() else 1,len(path.name),path.name.lower()))
        selected_apk=valid_apks[0]
        destination_dir=artifact_dir/"KernelSU-Next"
        destination_dir.mkdir(parents=True,exist_ok=True)
        destination=destination_dir/selected_apk.name
        shutil.copy2(selected_apk,destination)
        return {"status":"downloaded","variant":variant,"artifact":expected,"apk":destination.name,
                "sha256":hashlib.sha256(destination.read_bytes()).hexdigest(),"path":str(destination),
                "upstream_run_id":run_id,"upstream_commit":actual_commit,
                "download_service":"nightly.link","download_url":download_url,
                "resolved_url_host":urllib.parse.urlsplit(final_url).hostname}
    except SystemExit as exc:
        return {"status":"invalid-artifact","reason":str(exc),"upstream_run_id":run_id,
                "upstream_commit":actual_commit}
    except Exception as exc:
        return {"status":"unavailable","reason":"Could not inspect selected CI artifact: "+str(exc),
                "upstream_run_id":run_id,"upstream_commit":actual_commit}


def resolve_sukisu_manager_ci(repo_api: str) -> dict:
    """Resolve SukiSU Nova's rolling manager-ci release and exact source commit."""
    if not repo_api:
        die("SukiSU Nova CI requires its official GitHub API endpoint.")
    try:
        release=read_json_url(repo_api.rstrip("/")+"/releases/tags/manager-ci",8*1024*1024)
    except Exception as exc:
        die("Could not inspect SukiSU Nova's official manager-ci release: "+str(exc))
    commit=str(release.get("target_commitish") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{40}",commit):
        die("SukiSU Nova manager-ci did not expose an immutable 40-character source commit.")
    assets=release.get("assets",[])
    matches=[x for x in assets if "arm64-v8a" in str(x.get("name","")).lower()
             and str(x.get("name","")).lower().endswith(".apk") and x.get("browser_download_url")]
    if not matches:
        die("SukiSU Nova manager-ci does not publish an ARM64 manager APK.")
    asset=matches[0]
    digest=str(asset.get("digest") or "")
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}",digest):
        die("SukiSU Nova manager-ci APK has no upstream SHA-256 digest; refusing to package it.")
    return {
        "source":"official-manager-ci-release",
        "tag":str(release.get("tag_name") or "manager-ci"),
        "published_at":str(release.get("published_at") or ""),
        "release_url":str(release.get("html_url") or ""),
        "commit":commit,
        "commit_url":"https://github.com/SukiSU-Nova/SukiSU-Nova/commit/"+commit,
        "asset":asset,
        "variant":"release",
        "channel":"rolling manager-ci",
    }


def download_verified_release_asset(asset: dict, artifact_dir: Path, manager: str, release_tag: str) -> dict:
    digest=str(asset.get("digest") or "")
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}",digest):
        return {"status":"skipped-unverified","asset":asset.get("name",""),
                "reason":"The upstream asset did not publish a SHA-256 digest."}
    data,final=request_download(str(asset["browser_download_url"]),120*1024*1024)
    actual=hashlib.sha256(data).hexdigest()
    if actual.lower()!=digest.split(":",1)[1].lower():
        die(manager+" manager APK checksum mismatch.")
    if not zipfile.is_zipfile(io.BytesIO(data)):
        die(manager+" manager asset is not a valid APK/ZIP archive.")
    target_dir=artifact_dir/manager
    target_dir.mkdir(parents=True,exist_ok=True)
    target=target_dir/Path(str(asset.get("name") or (manager+"-manager.apk"))).name
    target.write_bytes(data)
    return {"status":"verified","release":release_tag,"asset":target.name,
            "sha256":actual,"path":str(target),"source_url":final}


def resolve_actions_manager_ci(repo_api: str, branch: str, artifact_name: str,
                               variant: str, manager: str) -> dict:
    """Find a successful official manager CI run with the exact requested artifact."""
    api=repo_api.rstrip("/")
    try:
        payload=read_json_url(api+"/actions/runs?branch="+urllib.parse.quote(branch)+"&per_page=100",12*1024*1024)
    except Exception as exc:
        die("Could not inspect "+manager+" official manager CI runs: "+str(exc))
    candidates=[]
    for item in payload.get("workflow_runs",[]):
        name=str(item.get("name") or "").lower()
        path=str(item.get("path") or "").lower()
        if "build manager" not in name and not path.endswith(("build-manager.yml","build.yml")):
            continue
        if item.get("status")!="completed" or item.get("conclusion")!="success":
            continue
        if str(item.get("head_branch") or "")!=branch:
            continue
        candidates.append(item)
    candidates.sort(key=lambda x:(str(x.get("created_at") or ""),int(x.get("run_number") or 0)),reverse=True)
    for run_info in candidates:
        run_id=str(run_info.get("id") or "")
        commit=str(run_info.get("head_sha") or "").lower()
        if not re.fullmatch(r"\d+",run_id) or not re.fullmatch(r"[0-9a-f]{40}",commit):
            continue
        try:
            artifact_data=read_json_url(api+"/actions/runs/"+run_id+"/artifacts",8*1024*1024)
        except Exception:
            continue
        found=next((x for x in artifact_data.get("artifacts",[])
                    if str(x.get("name","")).casefold()==artifact_name.casefold() and not x.get("expired")
                    and x.get("archive_download_url")),None)
        if not found:
            continue
        repo_path=api.removeprefix("https://api.github.com/repos/")
        return {
            "source":"official-github-actions-ci",
            "manager":manager,"variant":variant,"artifact":artifact_name,
            "workflow_run_id":run_id,"workflow_url":str(run_info.get("html_url") or ""),
            "date":str(run_info.get("created_at") or ""),
            "commit":commit,"commit_url":"https://github.com/"+repo_path+"/commit/"+commit,
            "artifact_id":found.get("id"),"archive_download_url":found["archive_download_url"],
            "artifact_size":found.get("size_in_bytes"),
        }
    die("No successful "+manager+" manager CI run has the requested "+artifact_name+
        " artifact on "+branch+". No other build type or release was substituted.")


def download_actions_manager_ci_artifact(ci_metadata: dict, artifact_dir: Path, manager: str) -> dict:
    url=str(ci_metadata.get("archive_download_url") or "")
    if not url:
        return {"status":"not-available","reason":"The CI run did not expose an artifact download URL."}
    try:
        headers={}
        if os.environ.get("GITHUB_TOKEN"):
            headers={"Authorization":"Bearer "+os.environ["GITHUB_TOKEN"],
                     "Accept":"application/vnd.github+json"}
        archive_data,_=request_download(url,160*1024*1024,headers)
        temp=Path(tempfile.mkdtemp(prefix="jarvis-"+manager+"-manager-ci-"))
        extract_archive(archive_data,temp)
        apks=[p for p in temp.rglob("*.apk") if p.is_file()]
        if not apks:
            return {"status":"empty-artifact","artifact":ci_metadata.get("artifact"),
                    "reason":"The official CI artifact contained no APK."}
        apks.sort(key=lambda p:(0 if "arm64" in p.name.lower() or "arm64" in str(p).lower() else 1,
                                len(p.name),p.name.lower()))
        selected=apks[0]
        try:
            with zipfile.ZipFile(selected) as apk:
                if "AndroidManifest.xml" not in apk.namelist():
                    return {"status":"invalid-apk","reason":"The selected artifact lacks AndroidManifest.xml."}
        except zipfile.BadZipFile:
            return {"status":"invalid-apk","reason":"The selected CI artifact is not a valid APK archive."}
        destination_dir=artifact_dir/manager
        destination_dir.mkdir(parents=True,exist_ok=True)
        destination=destination_dir/selected.name
        shutil.copy2(selected,destination)
        return {"status":"downloaded-ci-artifact","variant":ci_metadata.get("variant",""),
                "artifact":ci_metadata.get("artifact"),"apk":destination.name,
                "sha256":hashlib.sha256(destination.read_bytes()).hexdigest(),
                "path":str(destination),"upstream_run_id":ci_metadata.get("workflow_run_id"),
                "upstream_commit":ci_metadata.get("commit"),
                "workflow_url":ci_metadata.get("workflow_url")}
    except Exception as exc:
        return {"status":"unavailable","reason":"Could not download the selected official CI artifact: "+str(exc)}


def download_release_apk(repo_api: str, artifact_dir: Path, manager: str, variant: str = "") -> dict:
    if not repo_api: return {"status":"no-release-api"}
    try: release=read_json_url(repo_api.rstrip("/")+"/releases/latest")
    except Exception as exc: return {"status":"release-unavailable","reason":str(exc)}
    assets=release.get("assets",[])
    candidates=[a for a in assets if str(a.get("name","")).lower().endswith(".apk")
                and "debug" not in str(a.get("name","")).lower()
                and "symbols" not in str(a.get("name","")).lower()]
    if not candidates: return {"status":"no-apk-asset","release":release.get("tag_name","")}
    if manager=="kazesu":
        arm64=[a for a in candidates if re.search(r"arm64-v8a-release\.apk$",str(a.get("name","")),re.I)]
        if len(arm64)!=1:
            die("KazeSU latest release did not expose exactly one official arm64-v8a release APK. Available release APKs: "+", ".join(str(a.get("name","")) for a in candidates))
        candidates=arm64
    if variant:
        exact=[a for a in candidates if str(a.get("name",""))==variant or str(a.get("name",""))==variant.removeprefix("asset:")]
        if not exact:
            die("The requested manager APK asset was not found. Available APKs: "+", ".join(str(a.get("name","")) for a in candidates))
        candidates=exact
    if len(candidates)>1:
        named=[a for a in candidates if "manager" in str(a.get("name","")).lower()]
        if len(named)==1: candidates=named
        else:
            die("Multiple installable manager APK assets were detected for "+manager+". Choose an exact asset: "+", ".join(str(a.get("name","")) for a in candidates[:20]))
    asset=candidates[0]
    digest=str(asset.get("digest",""))
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}",digest):
        return {"status":"skipped-unverified","asset":asset.get("name",""),"reason":"No upstream SHA-256 digest was published; APK was not bundled."}
    data,_=request_download(asset["browser_download_url"],120*1024*1024)
    actual=hashlib.sha256(data).hexdigest()
    if actual.lower()!=digest.split(":",1)[1].lower(): die("Manager APK checksum mismatch.")
    artifact_dir.mkdir(parents=True,exist_ok=True)
    target=artifact_dir/Path(asset["name"]).name
    target.write_bytes(data)
    return {"status":"verified","release":release.get("tag_name",""),"asset":target.name,"sha256":actual,"path":str(target)}

def extract_archive(data: bytes, destination: Path) -> None:
    destination.mkdir(parents=True,exist_ok=True)
    root=destination.resolve()
    def safe_target(name: str) -> Path:
        p=Path(name)
        if p.is_absolute() or ".." in p.parts: die("Manager archive contains an unsafe path.")
        target=(destination/p).resolve()
        if target!=root and root not in target.parents: die("Manager archive escapes its extraction root.")
        return target
    bio=io.BytesIO(data)
    if zipfile.is_zipfile(bio):
        bio.seek(0)
        with zipfile.ZipFile(bio) as z:
            for item in z.infolist():
                target=safe_target(item.filename)
                if item.is_dir(): target.mkdir(parents=True,exist_ok=True);continue
                target.parent.mkdir(parents=True,exist_ok=True)
                with z.open(item) as src,target.open("wb") as out: shutil.copyfileobj(src,out,1024*1024)
        return
    bio.seek(0)
    try:
        with tarfile.open(fileobj=bio,mode="r:*") as tar:
            for item in tar.getmembers():
                target=safe_target(item.name)
                if item.isdir(): target.mkdir(parents=True,exist_ok=True);continue
                if not item.isfile(): die("Manager archive contains a link or special file; extraction was refused.")
                source=tar.extractfile(item)
                if source is None: continue
                target.parent.mkdir(parents=True,exist_ok=True)
                with source,target.open("wb") as out: shutil.copyfileobj(source,out,1024*1024)
    except tarfile.TarError:
        die("The linked manager file is not a supported ZIP/TAR archive.")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",required=True)
    p.add_argument("--brief",default="")
    p.add_argument("--manager",default="auto",choices=["auto","none",*MANAGERS.keys(),"custom"])
    p.add_argument("--manager-url",default="")
    p.add_argument("--manager-ref",default="")
    p.add_argument("--manager-mode",default="latest",choices=["latest","latest-dev","ci-latest"])
    p.add_argument("--manager-variant",default="",choices=["","normal","spoofed","release","debug"])
    p.add_argument("--ksunext-ci-channel",default="https://t.me/ksunext_ci")
    p.add_argument("--manager-file",default="")
    p.add_argument("--artifact-dir",default="")
    p.add_argument("--output",required=True)
    p.add_argument("--allow-manager-switch",action="store_true")
    p.add_argument("--susfs-enabled",action="store_true")
    a=p.parse_args()
    source=Path(a.source).resolve()
    if not source.is_dir(): die("Kernel source directory does not exist.")
    report_path=Path(a.output).resolve()
    report_path.parent.mkdir(parents=True,exist_ok=True)
    artifact_dir=Path(a.artifact_dir).resolve() if a.artifact_dir else report_path.parent/"root-managers"
    report={"tool":"Jarvis Root Manager Synchronizer","schema_version":2,"provider_source_preserved":True,
            "requested_manager":a.manager,"requested_ref":a.manager_ref or a.manager_mode,"manager":{},
            "integration":{},"manager_apk":{},"notes":[]}
    root=find_kernel_root(source)
    report["kernel_root"]=str(root.relative_to(source))
    existing=find_existing(root)
    report["existing_provider_manager"]=existing
    selected=normalize_manager(a.manager) if a.manager not in {"auto","none"} else a.manager
    custom_repo=""
    custom_ref=""
    helper_path=a.manager_file
    supplied_apk=None
    custom_channel_override=""
    if a.manager_url:
        url=validate_public_url(a.manager_url)
        parsed_manager_url=urllib.parse.urlsplit(url)
        manager_host=(parsed_manager_url.hostname or "").lower()
        channel_name=parsed_manager_url.path.strip("/").split("/")[0]
        if manager_host in {"t.me","www.t.me"}:
            custom_channel_override=url
            if selected in {"auto","none"}:
                selected = "kernelsu-next" if "ksunext" in channel_name.lower() else (
                    "apatch" if "apatch" in channel_name.lower() else (
                    "finasu" if "finasu" in channel_name.lower() else "custom"))
            if selected=="kernelsu-next":
                a.ksunext_ci_channel=url
                if a.manager_mode=="latest": a.manager_mode="ci-latest"
            a.manager_url=""
        else:
            path=parsed_manager_url.path.lower()
            guessed,repo_url=repo_from_url(url)
        if manager_host in {"t.me","www.t.me"}:
            path=""
            guessed,repo_url="",""
        elif path.endswith(".apk"):
            if selected in {"auto","none","custom"}:
                die("An APK is a manager installation package, not its kernel source integration. Name the manager as well so Jarvis can sync its matching kernel implementation.")
            data,final=request_download(url,120*1024*1024)
            if not zipfile.is_zipfile(io.BytesIO(data)):
                die("The custom manager APK URL did not return a valid APK/ZIP archive.")
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as apk:
                    if "AndroidManifest.xml" not in apk.namelist():
                        die("The custom manager APK is missing AndroidManifest.xml.")
            except zipfile.BadZipFile:
                die("The custom manager APK archive is corrupt.")
            artifact_dir.mkdir(parents=True,exist_ok=True)
            apk_name=Path(parsed_manager_url.path).name or (selected+"-manager.apk")
            supplied_apk=artifact_dir/apk_name
            supplied_apk.write_bytes(data)
            report["manager_apk"]={"status":"user-provided-companion","variant":"user-supplied","asset":apk_name,
                "sha256":hashlib.sha256(data).hexdigest(),"path":str(supplied_apk),
                "source_url":re.sub(r"\?.*$","?[redacted]",url)}
            a.manager_url=""
            path=""
            guessed,repo_url="",""
        else:
            path=parsed_manager_url.path.lower()
            guessed,repo_url=repo_from_url(url)
        is_archive=path.endswith((".zip",".tar",".tar.gz",".tgz",".tar.xz",".tar.bz2"))
        if path.endswith(".patch"):
            data,_=request_download(url,8*1024*1024)
            patch_dir=source/".jarvis-root-manager-patches"
            patch_dir.mkdir(parents=True,exist_ok=True)
            patch_file=patch_dir/"user-root-manager.patch"
            patch_file.write_bytes(data)
            forward=run(["patch","--batch","--forward","--dry-run","-p1","-i",str(patch_file)],cwd=root,timeout=90)
            if forward.returncode:
                reverse=run(["patch","--batch","--reverse","--dry-run","-p1","-i",str(patch_file)],cwd=root,timeout=90)
                if reverse.returncode: die("The linked manager patch conflicts with this provider kernel. It was not applied.")
                report["integration"]={"status":"already-applied","patch":patch_file.name}
            else:
                apply=run(["patch","--batch","--forward","-p1","-i",str(patch_file)],cwd=root,timeout=120)
                if apply.returncode: die("Manager patch passed dry-run but failed to apply: "+apply.stderr[-1000:])
                report["integration"]={"status":"applied","patch":patch_file.name}
            report["manager"]={"id":"custom-patch","source_url":re.sub(r"\?.*$","?[redacted]",url)}
            report["result"]=report["integration"]["status"]
            report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
            print(json.dumps(report,indent=2));return
        elif supplied_apk is not None or custom_channel_override:
            # APKs are manager app companions; Telegram channel links are release
            # discovery sources. Neither is treated as kernel source/archive.
            pass
        elif is_archive:
            data,final=request_download(url)
            tmp=Path(tempfile.mkdtemp(prefix="jarvis-manager-archive-"))
            extract_archive(data,tmp)
            alternatives=[f.parent for f in tmp.rglob("Kconfig") if f.name=="Kconfig" and (f.parent/"Makefile").is_file() and re.search(r"(?m)^\s*config\s+KSU\s*$",f.read_text(encoding="utf-8",errors="ignore"))]
            if len(alternatives)!=1: die("Manager archive does not expose one unique KSU kernel integration directory.")
            selected=selected if selected not in {"auto","none"} else "custom"
            stage=source/".jarvis-root-managers"/"custom-archive"
            if stage.exists(): shutil.rmtree(stage)
            shutil.copytree(tmp,stage,symlinks=False)
            staged_kernel=alternatives[0].relative_to(tmp)
            custom_repo="archive:"+str(stage/staged_kernel)
            report["notes"].append("The linked manager archive was safely extracted under the source tree and will be retained in the build artifact.")
        elif path.endswith((".sh",".bash")) or (urllib.parse.urlsplit(url).hostname or "").lower()=="raw.githubusercontent.com":
            data,final=request_download(url,2*1024*1024)
            custom_repo,custom_ref=parse_setup_helper(data.decode("utf-8","replace"))
            guessed,repo_url=repo_from_url(custom_repo)
            if guessed:
                custom_repo=repo_url.split("|")[0]
                if not a.manager_ref: a.manager_ref=custom_ref
            if selected in {"auto","none","custom"}:
                low=custom_repo.lower()
                selected=next((x for x in MANAGERS if x in low), "custom")
            report["notes"].append("The linked setup helper was parsed for its repository/ref; its shell code was never executed.")
        elif guessed:
            custom_repo=repo_url.split("|")[0]
            if "|" in repo_url and not a.manager_ref: a.manager_ref=repo_url.split("|")[1]
            if selected in {"auto","none"}:
                low=guessed.lower()
                selected=next((x for x in MANAGERS if x in low), "custom")
        else:
            if guessed:
                custom_repo=repo_url.split("|")[0]
                if "|" in repo_url and not a.manager_ref: a.manager_ref=repo_url.split("|",1)[1]
                if selected in {"auto","none"}:
                    low=guessed.lower()
                    selected=next((x for x in MANAGERS if x in low), "custom")
            elif url.endswith(".git"):
                custom_repo=url
                selected=selected if selected not in {"auto","none"} else "custom"
            else:
                data,final=request_download(url)
                tmp=Path(tempfile.mkdtemp(prefix="jarvis-manager-"))
                extract_archive(data,tmp)
                alternatives=[f.parent for f in tmp.rglob("Kconfig") if f.name=="Kconfig" and (f.parent/"Makefile").is_file() and re.search(r"(?m)^\s*config\s+KSU\s*$",f.read_text(encoding="utf-8",errors="ignore"))]
                if len(alternatives)!=1: die("Manager archive does not expose one unique KSU kernel integration directory.")
                selected=selected if selected not in {"auto","none"} else "custom"
                stage=source/".jarvis-root-managers"/"custom-archive"
                if stage.exists(): shutil.rmtree(stage)
                shutil.copytree(tmp,stage,symlinks=False)
                staged_kernel=alternatives[0].relative_to(tmp)
                custom_repo="archive:"+str(stage/staged_kernel)
                report["notes"].append("The linked manager source archive was safely extracted under the source tree and retained in the build artifact.")
    if helper_path:
        helper=Path(helper_path)
        if not helper.is_file(): die("The specified manager helper file does not exist.")
        if helper.suffix.lower()==".patch":
            patch_dir=source/".jarvis-root-manager-patches";patch_dir.mkdir(parents=True,exist_ok=True)
            target=patch_dir/helper.name;shutil.copy2(helper,target)
            forward=run(["patch","--batch","--forward","--dry-run","-p1","-i",str(target)],cwd=root,timeout=90)
            if forward.returncode:
                reverse=run(["patch","--batch","--reverse","--dry-run","-p1","-i",str(target)],cwd=root,timeout=90)
                if reverse.returncode:die("Local manager patch conflicts; provider files were not changed.")
                state="already-applied"
            else:
                apply=run(["patch","--batch","--forward","-p1","-i",str(target)],cwd=root,timeout=120)
                if apply.returncode:die("Local manager patch failed to apply.")
                state="applied"
            report["integration"]={"status":state,"patch":helper.name}
            report["result"]=state
            report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
            print(json.dumps(report,indent=2));return
        if helper.suffix.lower() in {".sh",".bash"}:
            custom_repo,custom_ref=parse_setup_helper(helper.read_text(encoding="utf-8",errors="replace"))
            if not a.manager_ref:a.manager_ref=custom_ref
            selected=selected if selected not in {"auto","none"} else "custom"

    susfs_requested = a.susfs_enabled or bool(re.search(r"(?i)\bsus[\s_-]*fs\b|\bsusfs\b",a.brief))
    validate_manager_susfs_compatibility(selected, susfs_requested)
    if susfs_requested and selected != "kernelsu-next":
        # SUSFS is the primary requested feature, not an optional extra.
        # Use the maintained KernelSU-Next SUSFS source path even if the UI
        # carried "none", "auto", or a non-KSU manager from an earlier choice.
        report["notes"].append(
            "SUSFS was requested. KernelSU Next is required for this build; "
            "the incompatible root-manager selection " + str(selected) + " was overridden."
        )
        selected = "kernelsu-next"
    if selected=="auto":
        selected=existing["manager"] if existing["manager"]!="none" else ("kernelsu-next" if susfs_requested else "none")
        if selected=="none":
            report["manager"]={"id":"none","status":"no-manager-requested-and-none-found"}
            report["result"]="unchanged"
            report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
            print(json.dumps(report,indent=2));return
    if selected=="none":
        report["manager"]={"id":"none","status":"none-requested"}
        report["notes"].append("Existing provider root integration was retained; Jarvis never silently removes a provider manager.")
        report["result"]="preserved"
        report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps(report,indent=2));return

    definition=MANAGERS.get(selected)
    if definition and custom_channel_override:
        definition=dict(definition)
        definition["ci_sources"]=list(definition.get("ci_sources",[]))+[custom_channel_override]
    if selected=="custom" and not custom_repo: die("Custom manager mode requires a Git repository URL, archive, setup helper or patch.")
    repo_url=custom_repo or (definition["repo"] if definition else "")
    repo_api=definition["api"] if definition and not custom_repo else ""
    branch=definition.get("branch","main") if definition else "main"
    kernel_subdir=definition.get("kernel","kernel") if definition else "kernel"
    kind=definition.get("kind","ksu") if definition else "ksu"
    if repo_url.startswith("archive:"):
        manager_path=Path(repo_url.split(":",1)[1])
        sync={"path":str(manager_path),"ref":"user-archive","commit":"","synced":True,"updated_existing_checkout":False}
    elif kind=="boot-image" or kind=="kpm-engine":
        effective_ref=a.manager_ref
        effective_mode=a.manager_mode
        ci_metadata={}
        if selected=="apatch" and a.manager_mode=="ci-latest":
            variant=a.manager_variant or "release"
            if variant not in {"release","debug"}:
                die("APatch CI provides Release or Debug manager APK artifacts.")
            ci_metadata=resolve_actions_manager_ci(repo_api,branch,"APatch-"+variant.capitalize(),variant,selected)
            effective_ref=ci_metadata["commit"]
            effective_mode="latest-dev"
        repo_path=source/".jarvis-root-managers"/selected
        sync=sync_git_repo(repo_url,repo_api,branch,effective_ref,effective_mode,repo_path)
        report["manager"]={"id":selected,"kind":kind,"repository":repo_url,**sync}
        report["source_evidence"]=discover_manager_sources(selected,definition or {})
        if kind=="boot-image":
            if supplied_apk is None:
                if ci_metadata:
                    report["manager"]["ci_channel"]=ci_metadata
                    report["manager_apk"]=download_actions_manager_ci_artifact(ci_metadata,artifact_dir,selected)
                else:
                    report["manager_apk"]=download_release_apk(repo_api,artifact_dir,selected)
            report["notes"].append("This manager operates through boot/init_boot image patching; it is not injected as a CONFIG_KSU kernel driver. Its matching APK is packaged only when its source commit and selected official release/CI artifact can be verified.")
        else:
            report["notes"].append("KernelPatch is the engine used for KPM modules; it is not a CONFIG_KSU root manager.")
        report["result"]="synced-tooling"
        report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps(report,indent=2));return
    else:
        ci_metadata={}
        effective_ref=a.manager_ref
        effective_mode=a.manager_mode
        sync_repo_url=repo_url
        sync_repo_api=repo_api
        sync_branch=branch
        manager_source_role="official-upstream"
        susfs_fork_comparison={}
        if selected=="kernelsu-next" and a.manager_mode=="ci-latest":
            variant=a.manager_variant or "normal"
            if variant not in {"normal","spoofed"}:
                die("KernelSU Next CI supports Normal or Spoofed manager APKs.")
            ci_metadata=resolve_ksunext_ci(a.ksunext_ci_channel,variant)
            effective_mode="latest-dev"
            if not (a.susfs_enabled and not a.manager_url and not a.manager_ref):
                effective_ref=ci_metadata["commit"]
        elif selected=="sukisu-nova" and a.manager_mode=="ci-latest":
            if a.manager_variant not in {"","release"}:
                die("SukiSU Nova manager-ci publishes a Release manager APK only; there is no Normal/Spoofed flavour.")
            ci_metadata=resolve_sukisu_manager_ci(repo_api)
            effective_ref=ci_metadata["commit"]
            effective_mode="latest-dev"
        elif selected=="bakasu" and a.manager_mode=="ci-latest":
            variant=a.manager_variant or "release"
            if variant not in {"release","debug"}:
                die("BakaSU CI provides Release or Debug manager APK artifacts.")
            ci_metadata=resolve_actions_manager_ci(repo_api,branch,"Manager-"+variant,variant,selected)
            effective_ref=ci_metadata["commit"]
            effective_mode="latest-dev"
        if selected=="kernelsu-next" and a.susfs_enabled and not a.manager_url and not a.manager_ref:
            sync_repo_url=definition.get("susfs_repo",sync_repo_url)
            sync_repo_api=definition.get("susfs_api",sync_repo_api)
            sync_branch=definition.get("susfs_branch","dev-susfs")
            effective_ref=a.manager_ref
            effective_mode="latest-dev"
            manager_source_role="SUSFS-enabled KernelSU Next fork, checked against current upstream dev"
            compare_url="https://api.github.com/repos/KernelSU-Next/KernelSU-Next/compare/dev...pershoot:dev-susfs"
            try:
                susfs_fork_comparison=inspect_susfs_next_fork(
                    compare_url,sync_repo_api,sync_branch
                )
            except Exception as exc:
                die("Could not compare the SUSFS-enabled KernelSU Next fork with the official current dev branch: "+str(exc))
            comparison_refs_valid=all(
                re.fullmatch(r"[0-9a-fA-F]{40}",str(susfs_fork_comparison.get(key) or "")) is not None
                for key in ("merge_base","latest_upstream_head","fork_head")
            )
            if (susfs_fork_comparison["status"]!="ahead"
                    or susfs_fork_comparison["ahead_by"]<1
                    or susfs_fork_comparison["behind_by"]!=0
                    or not comparison_refs_valid):
                die(
                    "The SUSFS-enabled KernelSU Next fork must contain SUSFS-specific commits, "
                    "be fully caught up with official dev, and have a valid Git merge base. "
                    "Comparison: "+json.dumps(susfs_fork_comparison,sort_keys=True)+
                    ". No older manager source was substituted."
                )
            report["notes"].append("Kernel source uses the SUSFS-enabled KernelSU Next fork because official dev does not expose CONFIG_KSU_SUSFS. The fork is "+str(susfs_fork_comparison["ahead_by"])+" commits ahead and zero commits behind current official dev; the Normal/Spoofed manager APK is still resolved independently from the user's Telegram CI channel.")
        if sync_repo_url!=repo_url:
            repo_path=source/".jarvis-root-managers"/(selected+"-susfs")
        elif existing["manager"]==selected and existing.get("git_root"):
            current_checkout=Path(existing["git_root"])
            status=run(["git","-C",str(current_checkout),"status","--porcelain"],timeout=30)
            current_remote=repo_remote(current_checkout)
            if status.returncode==0 and not status.stdout.strip() and re.sub(r"\.git$","",current_remote.rstrip("/"))==re.sub(r"\.git$","",sync_repo_url.rstrip("/")):
                repo_path=current_checkout
            else:
                suffix=(effective_ref[:10] if effective_ref else sync_branch)
                repo_path=source/".jarvis-root-managers"/(selected+"-synced-"+suffix)
                report["notes"].append("The existing provider manager checkout was preserved. The requested manager source was synchronized into a separate checkout.")
        else:
            repo_path=source/".jarvis-root-managers"/selected
        sync=sync_git_repo(sync_repo_url,sync_repo_api,sync_branch,effective_ref,effective_mode,repo_path)
        version_remote="origin"
        version_branch=sync_branch
        if selected=="kernelsu-next" and sync_repo_url!=repo_url:
            upstream_url=definition["repo"]
            remote_add=run(["git","-C",str(repo_path),"remote","add","upstream",upstream_url],timeout=30)
            if remote_add.returncode and "already exists" not in (remote_add.stderr or "").lower():
                die("Could not add official KernelSU Next upstream remote: "+(remote_add.stderr or remote_add.stdout)[-700:])
            version_remote="upstream"
            version_branch=definition.get("branch","dev")
        manager_kernel=locate_manager_kernel(repo_path,kernel_subdir)
        if selected=="kernelsu-next":
            tweak=stabilize_next_kbuild(manager_kernel)
            report["manager"]["kernelsu_next_build_compatibility"]=tweak
        if selected=="bakasu":
            kbuild=manager_kernel/"Kbuild"
            if kbuild.is_file():
                content=kbuild.read_text(encoding="utf-8",errors="ignore")
                marker="$(error You should use $(REPO_NAME) as a git submodule instead of copying code directly)"
                if marker in content:
                    kbuild.write_text(content.replace(marker,"$(warning You should use $(REPO_NAME) as a git submodule instead of copying code directly)"),encoding="utf-8")
                    report["manager"]["bakasu_build_compatibility"]="Demoted repository-copy guard to a warning for archive-based source builds."
            if a.susfs_enabled:
                compat=repo_path/"kernel/tools/susfs_compat.mk"
                if compat.is_file():
                    text=compat.read_text(encoding="utf-8",errors="ignore")
                    anchor="susfs has NOT update with latest KernelSU source"
                    if anchor in text:
                        lines=text.splitlines()
                        index=next(i for i,line in enumerate(lines) if anchor in line)
                        compat.write_text("\n".join(lines[:index]).rstrip()+"\n",encoding="utf-8")
                        report["manager"]["bakasu_susfs_compatibility"]="Removed obsolete post-compatibility hard stop while preserving the earlier feature-detection logic."
        driver=wire_kernel_manager(root,manager_kernel,selected,a.allow_manager_switch or existing["manager"]==selected)
        version=compute_manager_version(repo_path,selected,version_branch,version_remote)
        if selected=="kernelsu-next" and version.get("status")!="pinned":
            die("KernelSU Next's deterministic version could not be computed against official upstream "+version_branch+". No guessed or shallow-history version will be compiled.")
        report["integration"]=driver
        report["manager"]={"id":selected,"kind":"KSU-family","repository":sync_repo_url,
                           "source_role":manager_source_role,**sync,"kernel_source":str(manager_kernel.relative_to(repo_path)),
                           "version_metadata":version,"susfs_support":"detected-by-feature-adapter",
                           "upstream_comparison":susfs_fork_comparison}
        report["source_evidence"]=discover_manager_sources(selected,definition or {})
        if ci_metadata:
            report["manager"]["ci_channel"]=ci_metadata
            if supplied_apk is None:
                if selected=="kernelsu-next":
                    report["manager_apk"]=download_ksunext_ci_artifact(
                        ci_metadata.get("workflow_run_id",""),
                        ci_metadata.get("variant",a.manager_variant or "normal"),
                        artifact_dir,ci_metadata.get("commit","")
                    )
                elif selected=="sukisu-nova":
                    report["manager_apk"]=download_verified_release_asset(ci_metadata["asset"],artifact_dir,selected,ci_metadata.get("tag","manager-ci"))
                elif selected=="bakasu":
                    report["manager_apk"]=download_actions_manager_ci_artifact(ci_metadata,artifact_dir,selected)
        elif supplied_apk is None:
            report["manager_apk"]=download_release_apk(repo_api,artifact_dir,selected)
        if selected=="kowsu" and a.susfs_enabled:
            die("KowSU is incompatible with SUSFS in the maintained helper matrix. No SUSFS patch was applied.")
        if selected=="finasu" and not a.susfs_enabled:
            die("FinaSU requires SUSFS. Enable SUSFS or choose another root implementation; the provider tree was preserved.")
        if selected=="finasu":
            apk_path=Path(report["manager_apk"].get("path",""))
            if report["manager_apk"].get("status")!="verified" or not apk_path.is_file():
                die("FinaSU's latest manager APK did not include a verifiable SHA-256 release digest. The FinaSU manager certificate cannot be pinned safely.")
            cert_script=Path(__file__).with_name("extract_manager_cert.py")
            if not cert_script.is_file(): die("The FinaSU manager certificate extractor is missing.")
            cert=run([sys.executable,str(cert_script),str(apk_path)],timeout=60)
            if cert.returncode: die("Could not derive FinaSU manager certificate from its APK: "+cert.stderr[-800:])
            cert_info=cert.stdout.strip().splitlines()[0].split()
            if len(cert_info)!=2 or not re.fullmatch(r"0x[0-9a-fA-F]+",cert_info[0]) or not re.fullmatch(r"[0-9a-fA-F]{64}",cert_info[1]):
                die("FinaSU manager certificate output was malformed.")
            finasu_kbuild=repo_path/"kernel/Kbuild"
            if finasu_kbuild.is_file():
                src_text=finasu_kbuild.read_text(encoding="utf-8",errors="ignore")
                replacements=[
                    ("KSU_EXPECTED_SIZE := 0x033b","KSU_EXPECTED_SIZE := "+cert_info[0]),
                    ("KSU_EXPECTED_HASH := c371061b19d8c7d7d6133c6a9bafe198fa944e50c1b31c9d8daa8d7f1fc2d2d6","KSU_EXPECTED_HASH := "+cert_info[1].lower()),
                    ("KSU_PRESET_MANAGER_MASK := 0xff","KSU_PRESET_MANAGER_MASK := 0x00")
                ]
                for old,new in replacements:
                    if old not in src_text:
                        if new not in src_text: die("FinaSU Kbuild trust anchor changed; manager certificate was not injected.")
                    else:
                        if src_text.count(old)!=1: die("FinaSU trust anchor was not unique; manager certificate was not injected.")
                        src_text=src_text.replace(old,new,1)
                finasu_kbuild.write_text(src_text,encoding="utf-8")
                report["manager"]["finasu_manager_certificate"]={"size":cert_info[0],"sha256":cert_info[1].lower(),"source":"verified latest release APK"}
            else: die("FinaSU kernel/Kbuild was not found; manager certificate was not injected.")
        if existing["manager"] not in {"none",selected}:
            report["notes"].append("The active root-manager link was explicitly switched to "+selected+". Previous provider manager source remains preserved at its original path or Jarvis backup.")
        report["result"]="synced-and-integrated"
    report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("ROOT MANAGER SYNC FAILED:",str(exc),file=sys.stderr)
        raise SystemExit(1)
