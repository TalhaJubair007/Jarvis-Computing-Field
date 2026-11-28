#!/usr/bin/env python3
"""Jarvis cross-source feature discovery and compatibility resolver.

Sources are ranked by relevance to the exact target, not by host popularity:
1. Feature maintainer GitLab repository/branch for actual kernel implementation.
2. Maintained integration matrix and version-specific patch-set repository.
3. Manager CI/release channel (Telegram or project-owned CI).
4. Community integration threads (XDA) as corroborating evidence only.

A forum post or search result is never applied as code by itself. Code is accepted
only from the selected upstream repository at a resolved commit and is checked
against the live provider tree before patch application.
"""
from __future__ import annotations
import argparse, html, html.parser, json, re, subprocess, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path

USER_AGENT = "Jarvis-Feature-Discovery/1.0"
SUSFS_GITLAB = "https://gitlab.com/simonpunk/susfs4ksu"
SUSFS_GITLAB_API = "https://gitlab.com/api/v4/projects/simonpunk%2Fsusfs4ksu"
SUSFS_PATCH_REPO = "WildKernels/kernel_patches"
SUSFS_MATRIX_REPO = "WildKernels/GKI_KernelSU_SUSFS"
KSUNEXT_CI = "https://t.me/ksunext_ci"
MANAGER_CATALOG = {
    "kernelsu-next": {
        "git": "https://github.com/KernelSU-Next/KernelSU-Next.git",
        "ci": [KSUNEXT_CI],
        "release": "https://github.com/KernelSU-Next/KernelSU-Next/releases",
        "forum_queries": ["KernelSU Next Android root manager integration"],
    },
    "kernelsu": {
        "git": "https://github.com/tiann/KernelSU.git",
        "ci": ["https://t.me/KernelSU"],
        "release": "https://github.com/tiann/KernelSU/releases",
        "forum_queries": ["KernelSU Android kernel integration XDA"],
    },
    "sukisu-nova": {
        "git": "https://github.com/SukiSU-Nova/SukiSU-Nova.git",
        "ci": ["https://github.com/SukiSU-Nova/SukiSU-Nova/actions"],
        "release": "https://github.com/SukiSU-Nova/SukiSU-Nova/releases",
        "forum_queries": ["SukiSU Nova kernel integration XDA"],
    },
    "apatch": {
        "git": "https://github.com/bmax121/APatch.git",
        "ci": ["https://t.me/APatchChannel", "https://github.com/bmax121/APatch/actions"],
        "release": "https://github.com/bmax121/APatch/releases",
        "forum_queries": ["APatch Android root manager release XDA"],
    },
    "bakasu": {
        "git": "https://github.com/Baka-SU/BakaSU.git",
        "ci": ["https://github.com/Baka-SU/BakaSU/actions"],
        "release": "https://nightly.link/Baka-SU/BakaSU/workflows",
        "forum_queries": ["BakaSU KernelSU root manager XDA"],
    },
    "finasu": {
        "git": "https://github.com/LyraVoid/FinaSU.git",
        "ci": ["https://t.me/FinaSU", "https://github.com/LyraVoid/FinaSU/actions"],
        "release": "https://github.com/LyraVoid/FinaSU/releases",
        "forum_queries": ["FinaSU KernelSU root manager XDA"],
    },
    "magisk": {
        "git": "https://github.com/topjohnwu/Magisk.git",
        "ci": ["https://t.me/Magisk"],
        "release": "https://github.com/topjohnwu/Magisk/releases",
        "forum_queries": ["Magisk Android root manager release XDA"],
    },
}
def fail(msg: str) -> None:
    raise SystemExit("FEATURE DISCOVERY ERROR: " + msg)
def request(url: str, limit: int = 8*1024*1024, headers: dict|None=None) -> tuple[bytes,str]:
    h={"User-Agent":USER_AGENT,"Accept":"*/*"}
    if headers: h.update(headers)
    req=urllib.request.Request(url,headers=h)
    try:
        with urllib.request.urlopen(req,timeout=40) as response:
            body=response.read(limit+1)
            final=response.geturl()
    except (urllib.error.URLError,TimeoutError,OSError) as exc:
        raise RuntimeError(str(exc))
    if len(body)>limit: raise RuntimeError("response exceeded inspection limit")
    return body,final
def get_json(url: str, limit: int=8*1024*1024) -> dict:
    data,_=request(url,limit,{"Accept":"application/json"})
    return json.loads(data.decode("utf-8","replace"))
def version_tuple(value: str) -> tuple[int,...]:
    nums=re.findall(r"\d+",value)
    return tuple(int(x) for x in nums) if nums else ()
def version_key(value: str) -> tuple[int,...]:
    return version_tuple(value)
def branch_for(android: str, kernel: str) -> str:
    k=".".join(kernel.split(".")[:2])
    if not android:
        default={"5.10":"android13","5.15":"android14","6.1":"android14","6.6":"android15","6.12":"android16","6.18":"android17"}
        android=default.get(k,"")
    if not re.fullmatch(r"android1[2-7]",android or ""):
        return ""
    if k=="5.10" and android not in {"android12","android13"}: return ""
    if k=="5.15" and android not in {"android13","android14"}: return ""
    if k=="6.1" and android!="android14": return ""
    if k=="6.6" and android!="android15": return ""
    if k=="6.12" and android!="android16": return ""
    if k=="6.18" and android!="android17": return ""
    return "gki-"+android+"-"+k
def parse_susfs_header(text: str) -> str:
    m=re.search(r'(?m)^\s*#\s*define\s+SUSFS_VERSION\s+"?v?([0-9]+(?:\.[0-9]+){1,3})"?',text)
    return "v"+m.group(1) if m else ""
def gitlab_branch_info(branch: str) -> dict:
    result={"source":SUSFS_GITLAB,"branch":branch,"commit":"","header_version":"","branch_url":SUSFS_GITLAB+"/-/tree/"+branch}
    encoded=urllib.parse.quote(branch,safe="")
    try:
        data=get_json(SUSFS_GITLAB_API+"/repository/branches/"+encoded,3*1024*1024)
        result["commit"]=str(data.get("commit",{}).get("id",""))
    except Exception as exc:
        result["branch_lookup_error"]=str(exc)
        return result
    file_path=urllib.parse.quote("kernel_patches/include/linux/susfs.h",safe="")
    try:
        raw,_=request(SUSFS_GITLAB+"/-/raw/"+branch+"/kernel_patches/include/linux/susfs.h",1024*1024,{"Accept":"text/plain"})
        result["header_version"]=parse_susfs_header(raw.decode("utf-8","replace"))
    except Exception as exc:
        result["header_lookup_error"]=str(exc)
    patch_path="kernel_patches/50_add_susfs_in_"+branch+".patch"
    result["kernel_patch_url"]=SUSFS_GITLAB+"/-/raw/"+branch+"/"+patch_path
    try:
        request(SUSFS_GITLAB+"/-/raw/"+branch+"/"+patch_path,2*1024*1024,{"Accept":"text/plain"})
        result["kernel_patch_available"]=True
    except Exception as exc:
        result["kernel_patch_available"]=False
        result["kernel_patch_error"]=str(exc)
    return result
def github_tree_info(repo: str, branch: str="main") -> dict:
    data=get_json("https://api.github.com/repos/"+repo+"/git/trees/"+urllib.parse.quote(branch,safe="") + "?recursive=1",15*1024*1024)
    head=get_json("https://api.github.com/repos/"+repo+"/branches/"+urllib.parse.quote(branch,safe=""),4*1024*1024)
    return {
        "commit":str(head.get("commit",{}).get("sha","")),
        "commit_date":str(head.get("commit",{}).get("commit",{}).get("committer",{}).get("date","")),
        "paths":[str(item.get("path","")) for item in data.get("tree",[]) if item.get("type")=="blob"]
    }
def github_tree(repo: str, branch: str="main") -> list[str]:
    return github_tree_info(repo,branch)["paths"]
def integration_versions(manager: str="kernelsu-next") -> dict:
    repo=SUSFS_PATCH_REPO
    tree=github_tree_info(repo,"main")
    paths=tree["paths"]
    prefix="next/susfs_fix_patches/stable/" if manager in {"kernelsu-next","sukisu-nova","bakasu","finasu"} else "ksu/susfs_fix_patches/"
    versions=set()
    for path in paths:
        if path.startswith(prefix):
            rest=path[len(prefix):].split("/",1)[0]
            if re.fullmatch(r"v\d+\.\d+\.\d+",rest): versions.add(rest)
    try:
        release=get_json("https://api.github.com/repos/"+SUSFS_MATRIX_REPO+"/releases/latest",8*1024*1024)
        body=str(release.get("body",""))
        matrix_versions=sorted(set(re.findall(r"v\d+\.\d+\.\d+",body)),key=version_key)
        release_info={"repository":SUSFS_MATRIX_REPO,"tag":release.get("tag_name",""),
                      "published_at":release.get("published_at",""),"url":release.get("html_url",""),
                      "versions":matrix_versions}
    except Exception as exc:
        release_info={"repository":SUSFS_MATRIX_REPO,"error":str(exc),"versions":[]}
    return {"repository":repo,"branch":"main","commit":tree["commit"],"commit_date":tree["commit_date"],
            "patch_prefix":prefix,"available_compatibility_patch_versions":sorted(versions,key=version_key),
            "latest_integration_matrix":release_info,
            "compatibility_patch_files_by_version":{
                version:[path for path in paths if path.startswith(prefix+version+"/")]
                for version in sorted(versions,key=version_key)
            },
            "tree_url":"https://github.com/"+repo+"/tree/main/"+prefix.rstrip("/")}
class SearchLinks(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.links=[];self._a=None
    def handle_starttag(self,tag,attrs):
        if tag=="a":
            a=dict(attrs);href=a.get("href","")
            if href:self._a={"href":href,"text":[],"class":a.get("class","")}
    def handle_data(self,data):
        if self._a is not None:self._a["text"].append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self._a is not None:
            self.links.append({"url":self._a["href"],"title":" ".join(self._a["text"]).strip(),"class":self._a["class"]})
            self._a=None
def community_search(query: str, limit: int=8) -> list[dict]:
    q=urllib.parse.urlencode({"q":query})
    url="https://html.duckduckgo.com/html/?"+q
    try:
        body,_=request(url,4*1024*1024,{"Accept":"text/html"})
        parser=SearchLinks();parser.feed(body.decode("utf-8","replace"))
        results=[]
        for item in parser.links:
            href=item["url"]
            if "uddg=" in href:
                href=urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("uddg",[href])[0]
            host=(urllib.parse.urlsplit(href).hostname or "").lower()
            if host.endswith("xdaforums.com") or host.endswith("gitlab.com") or host.endswith("t.me"):
                results.append({"title":item["title"][:220],"url":href,"domain":host})
            if len(results)>=limit: break
        return results
    except Exception as exc:
        return [{"search_url":url,"status":"unavailable","error":str(exc)}]
def discover_susfs(kernel_version: str, android_version: str, manager: str,
                   requested_version: str="latest") -> dict:
    branch=branch_for(android_version,kernel_version)
    if not branch:
        fail("No registered SUSFS GKI branch matches Android "+(android_version or "unknown")+
             " and kernel "+kernel_version+". The resolver will not reuse another Android/kernel branch.")
    manager="kernelsu-next" if manager in {"auto","kernelsu-next","next"} else manager
    matrix=integration_versions(manager)
    available=matrix["available_compatibility_patch_versions"]
    if not available: fail("No versioned compatibility patch sets were found for "+manager+".")
    if requested_version.lower() in {"latest","latest-compatible","auto",""}:
        selected=available[-1]
        selection_method="latest versioned compatibility set in the manager-specific patch repository"
    else:
        selected=requested_version if requested_version.startswith("v") else "v"+requested_version
        if selected not in available:
            fail("Requested SUSFS integration version "+selected+" was not found for "+manager+
                 ". Available versions: "+", ".join(available))
        selection_method="user-pinned exact version"
    upstream=gitlab_branch_info(branch)
    release_versions=matrix["latest_integration_matrix"].get("versions",[])
    matrix_confirms=selected in release_versions
    result={
        "feature":"SUSFS","requested_version":requested_version,"selected_version":selected,
        "selection_method":selection_method,"manager":manager,"kernel_version":kernel_version,
        "android_version":android_version,"susfs_branch":branch,
        "primary_source":upstream,"compatibility_source":matrix,
        "cross_source_evidence":{
            "integration_matrix_confirms_selected_version":matrix_confirms,
            "gitlab_branch_version":upstream.get("header_version",""),
            "version_agreement":(not upstream.get("header_version") or upstream.get("header_version")==selected),
        },
        "community_sources":community_search("SUSFS "+selected+" "+branch+" KernelSU "+manager+" XDA Telegram",8),
        "manager_sources":MANAGER_CATALOG.get(manager,{}),
        "source_policy":{
            "gitlab_role":"Primary feature implementation and exact kernel-family patch source.",
            "github_role":"Maintained versioned manager-specific compatibility patches and integration matrix.",
            "telegram_role":"Root-manager CI build and variant/source-commit evidence, not assumed SUSFS source of truth.",
            "xda_role":"Compatibility corroboration and maintainer context only; downloads are never auto-applied from forum posts."
        }
    }
    if not upstream.get("commit"):
        fail("Could not resolve the authoritative GitLab SUSFS branch commit for "+branch+". Community results are not a substitute.")
    if not upstream.get("kernel_patch_available"):
        fail("The GitLab branch "+branch+" does not expose its expected kernel integration patch. No other kernel branch will be substituted.")
    if upstream.get("header_version") and upstream["header_version"]!=selected:
        fail("SUSFS version disagreement: selected compatibility patch set "+selected+
             " but the live GitLab branch header reports "+upstream["header_version"]+
             ". No patches were applied. Reconcile the GitLab branch and integration matrix first.")
    if not matrix_confirms:
        result["cross_source_evidence"]["matrix_warning"]="Latest helper release did not explicitly list the selected version; exact patch folder exists but needs extra review."
    return result
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--feature",required=True,choices=["susfs"])
    p.add_argument("--kernel-version",required=True)
    p.add_argument("--android-version",default="")
    p.add_argument("--manager",default="kernelsu-next")
    p.add_argument("--version",default="latest")
    p.add_argument("--output",required=True)
    a=p.parse_args()
    if a.feature=="susfs":
        result=discover_susfs(a.kernel_version,a.android_version,a.manager,a.version)
    else:
        fail("Unsupported feature.")
    out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":
    try:main()
    except Exception as e:
        if isinstance(e,SystemExit):raise
        print("FEATURE DISCOVERY ERROR:",str(e),file=sys.stderr);raise SystemExit(1)
