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
import argparse, html, html.parser, json, os, re, subprocess, sys, urllib.error, urllib.parse, urllib.request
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
    headers={"Accept":"application/json"}
    if (urllib.parse.urlsplit(url).hostname or "").lower()=="api.github.com":
        token=os.environ.get("GITHUB_TOKEN","").strip()
        if token:
            headers["Authorization"]="Bearer "+token
    data,_=request(url,limit,headers)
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
def gitlab_commit_info(branch: str, commit: str) -> dict:
    """Read SUSFS implementation from the exact commit pinned by the GKI release matrix."""
    result={"source":SUSFS_GITLAB,"branch":branch,"commit":commit,
            "branch_url":SUSFS_GITLAB+"/-/tree/"+branch,
            "commit_url":SUSFS_GITLAB+"/-/commit/"+commit,
            "header_version":"","kernel_patch_available":False}
    try:
        commit_info=get_json(SUSFS_GITLAB_API+"/repository/commits/"+urllib.parse.quote(commit,safe=""),4*1024*1024)
        result["commit_date"]=str(commit_info.get("committed_date",""))
        result["commit_title"]=str(commit_info.get("title",""))
    except Exception as exc:
        result["commit_lookup_error"]=str(exc)
    raw_base=SUSFS_GITLAB+"/-/raw/"+urllib.parse.quote(commit,safe="")
    try:
        raw,_=request(raw_base+"/kernel_patches/include/linux/susfs.h",1024*1024,{"Accept":"text/plain"})
        result["header_version"]=parse_susfs_header(raw.decode("utf-8","replace"))
    except Exception as exc:
        result["header_lookup_error"]=str(exc)
    patch_path="kernel_patches/50_add_susfs_in_"+branch+".patch"
    result["kernel_patch_url"]=raw_base+"/"+patch_path
    try:
        patch_data,_=request(result["kernel_patch_url"],4*1024*1024,{"Accept":"text/plain"})
        result["kernel_patch_available"]=bool(patch_data.strip())
        result["kernel_patch_bytes"]=len(patch_data)
    except Exception as exc:
        result["kernel_patch_error"]=str(exc)
    return result


def parse_matrix_rows(body: str, branch: str) -> list[dict]:
    """Extract exact SUSFS version and immutable GitLab commit for one GKI branch."""
    rows=[]
    pattern=re.compile(
        r"(?im)^\|\s*"+re.escape(branch)+
        r"\s*\|(?P<next>.*?)\|(?P<ksu>.*?)\|(?P<baka>.*?)\|\s*$"
    )
    for match in pattern.finditer(body):
        cells=[match.group("next"),match.group("ksu"),match.group("baka")]
        # The release matrix names the root-manager family columns separately.
        # Pick the first non-empty cell for that branch but keep all variants.
        variants={}
        labels=("kernelsu-next","kernelsu","bakasu")
        for label,cell in zip(labels,cells):
            version_match=re.search(r"\bv?(\d+\.\d+\.\d+)\b",cell)
            commit_match=re.search(r"gitlab\.com/simonpunk/susfs4ksu/-/commit/([0-9a-f]{40})",cell,re.I)
            if version_match:
                variants[label]={
                    "version":"v"+version_match.group(1),
                    "commit":commit_match.group(1) if commit_match else ""
                }
        rows.append({"branch":branch,"variants":variants})
    return rows


def susfs_release_matrix(branch: str, manager: str, requested_version: str="latest") -> dict:
    """Compare the newest maintained GKI releases to find the exact branch/version pin."""
    url="https://api.github.com/repos/"+SUSFS_MATRIX_REPO+"/releases?per_page=30"
    releases=get_json(url,15*1024*1024)
    if not isinstance(releases,list):
        fail("The GKI integration matrix did not return a release list.")
    supported_columns={"kernelsu-next","kernelsu","bakasu"}
    if manager not in supported_columns:
        fail(
            "The maintained SUSFS release matrix has no exact manager column for " + manager + ". "
            "Jarvis will not substitute KernelSU Next compatibility patches for a different manager. "
            "Keep the provider integration unchanged or choose a manager with a verified matrix entry."
        )
    wanted=manager
    exact=requested_version.lower().removeprefix("v")
    records=[]
    for release in releases:
        body=str(release.get("body",""))
        rows=parse_matrix_rows(body,branch)
        if not rows:
            continue
        variants=rows[0]["variants"]
        candidate=variants.get(wanted)
        if not candidate:
            # A manager-specific column may be absent for a historical release.
            continue
        records.append({
            "tag":str(release.get("tag_name","")),
            "published_at":str(release.get("published_at","")),
            "url":str(release.get("html_url","")),
            "version":candidate["version"],
            "commit":candidate["commit"],
            "variants":variants,
            "matrix_branch":branch
        })
    if not records:
        fail("No maintained release matrix pins an SUSFS source commit for "+branch+" and "+wanted+".")
    records.sort(key=lambda item:(item["published_at"],version_key(item["version"])),reverse=True)
    if requested_version.lower() in {"latest","latest-compatible","auto",""}:
        selected=records[0]
        method="newest dated GKI matrix release with an exact branch commit"
    else:
        target="v"+exact
        matching=[item for item in records if item["version"]==target]
        if not matching:
            available=sorted({item["version"] for item in records},key=version_key)
            fail("No maintained GKI matrix release pins "+target+" for "+branch+" / "+wanted+
                 ". Available versions: "+", ".join(available))
        selected=matching[0]
        method="user-pinned version, newest matching release matrix"
    if not selected.get("commit") or not re.fullmatch(r"[0-9a-f]{40}",selected["commit"]):
        fail("The matrix mentions "+selected["version"]+" but does not expose a full immutable GitLab commit for "+branch+".")
    return {
        "repository":SUSFS_MATRIX_REPO,
        "release_tag":selected["tag"],
        "published_at":selected["published_at"],
        "release_url":selected["url"],
        "branch":branch,
        "manager":wanted,
        "version":selected["version"],
        "commit":selected["commit"],
        "variants":selected["variants"],
        "selection_method":method,
        "source_role":"release-to-commit compatibility matrix"
    }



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
def userspace_release_key(value: str) -> tuple[str, int | None]:
    """Normalize display names and release tags such as v1.5.2+ Revision 28 / v1.5.2-r28."""
    text=str(value or "").strip()
    match=re.search(
        r"v?(\d+)\.(\d+)\.(\d+)(?:.*?(?:revision|rev|[-+_]r)[\s._+-]*(\d+))?",
        text,re.I
    )
    if not match:
        return "",None
    base=".".join(match.group(i) for i in (1,2,3))
    revision=int(match.group(4)) if match.group(4) is not None else None
    return base,revision


def resolve_userspace_release(repository: str, requested: str) -> tuple[dict,str]:
    """Resolve a display-version pin against real release names and tags."""
    api="https://api.github.com/repos/"+repository
    pinned_key=userspace_release_key(requested)
    if not pinned_key[0]:
        fail("The pinned SUSFS userspace version is not recognizable: "+requested)
    matches=[]
    # Release display names and Git tags are not guaranteed to use identical
    # spellings. Search bounded release pages and compare normalized versions.
    for page in range(1,6):
        releases=get_json(api+"/releases?per_page=100&page="+str(page),8*1024*1024)
        if not isinstance(releases,list):
            fail("The SUSFS userspace release list returned an unexpected response.")
        for release in releases:
            if not isinstance(release,dict) or release.get("draft"):
                continue
            tag=str(release.get("tag_name",""))
            name=str(release.get("name","") or tag)
            keys=[userspace_release_key(tag),userspace_release_key(name)]
            valid=[key for key in keys if key[0]==pinned_key[0]]
            if not valid:
                continue
            revision_values=[key[1] for key in valid if key[1] is not None]
            actual_revision=max(revision_values) if revision_values else 0
            if pinned_key[1] is not None and actual_revision!=pinned_key[1]:
                continue
            matches.append((actual_revision,str(release.get("published_at","") or release.get("created_at","")),release))
        if len(releases)<100:
            break
    if not matches:
        fail("The SUSFS userspace repository has no published release matching "+requested+
             ". Jarvis will not substitute a different companion version.")
    # A base-version pin without a revision selects the newest published
    # revision of that base; an explicit revision must match exactly.
    matches.sort(key=lambda item:(item[0],item[1]),reverse=True)
    return matches[0][2], "user-pinned release display version"


def discover_susfs_userspace(requested_version: str="latest", output: str="") -> dict:
    """Resolve the separate SUSFS userspace module release and optionally download it."""
    repository="sidex15/susfs4ksu-module"
    api="https://api.github.com/repos/"+repository
    requested=(requested_version or "latest").strip()
    if requested.lower() in {"latest","auto","latest-compatible"}:
        release=get_json(api+"/releases/latest",8*1024*1024)
        selection="latest published stable release"
    else:
        release,selection=resolve_userspace_release(repository,requested)
    tag=str(release.get("tag_name",""))
    release_name=str(release.get("name","") or tag)
    version_match=re.search(r"v?\d+\.\d+\.\d+\+?(?:[_ -]?(?:Revision|R)\s*\d+)?",release_name,re.I)
    version=version_match.group(0) if version_match else tag
    assets=[asset for asset in release.get("assets",[])
            if str(asset.get("name","")).lower().endswith(".zip")
            and "source code" not in str(asset.get("name","")).lower()
            and "debug" not in str(asset.get("name","")).lower()]
    assets.sort(key=lambda asset:("ksu_module_susfs" not in str(asset.get("name","")).lower(),len(str(asset.get("name","")))))
    if not assets:
        fail("The SUSFS userspace release "+tag+" did not publish a stable module ZIP asset.")
    asset=assets[0]
    url=str(asset.get("browser_download_url",""))
    if not url.startswith("https://"):
        fail("The SUSFS userspace release has no verified HTTPS download URL.")
    result={
        "feature":"SUSFS userspace module",
        "repository":repository,
        "repository_url":"https://github.com/"+repository,
        "release_tag":tag,
        "release_name":release_name,
        "version":version,
        "selection_method":selection,
        "published_at":release.get("published_at",""),
        "asset":asset.get("name",""),
        "asset_url":re.sub(r"\\?.*$","?[redacted]",url),
        "published_digest":asset.get("digest",""),
        "kernel_patch_required":True,
        "compatibility_note":"This is the separate KernelSU userspace companion. It does not add kernel patches by itself and must be installed only with a compatible SUSFS-patched KernelSU kernel."
    }
    if output:
        data,final=request(url,160*1024*1024,{"Accept":"application/octet-stream"})
        actual=__import__("hashlib").sha256(data).hexdigest()
        digest=str(asset.get("digest",""))
        if digest.startswith("sha256:") and actual.lower()!=digest.split(":",1)[1].lower():
            fail("The SUSFS userspace module failed the upstream SHA-256 digest check.")
        target=Path(output)
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
        result.update({
            "downloaded":True,"path":str(target),"sha256":actual,
            "published_digest_verified":digest.startswith("sha256:"),
            "downloaded_bytes":len(data)
        })
    return result


def discover_susfs(kernel_version: str, android_version: str, manager: str,
                   requested_version: str="latest") -> dict:
    branch=branch_for(android_version,kernel_version)
    if not branch:
        fail("No registered SUSFS GKI branch matches Android "+(android_version or "unknown")+
             " and kernel "+kernel_version+". The resolver will not reuse another Android/kernel branch.")
    manager="kernelsu-next" if manager in {"auto","kernelsu-next","next"} else manager
    matrix=integration_versions(manager)
    available=matrix["available_compatibility_patch_versions"]
    if not available:
        fail("No versioned manager compatibility patch sets were found for "+manager+".")
    matrix_pin=susfs_release_matrix(branch,manager,requested_version)
    selected=matrix_pin["version"]
    if selected not in available:
        fail("The maintained GKI release matrix pins "+selected+" for "+branch+
             " but no matching manager compatibility patch-set directory exists. No fallback version was selected.")
    upstream=gitlab_commit_info(branch,matrix_pin["commit"])
    result={
        "feature":"SUSFS","requested_version":requested_version,"selected_version":selected,
        "selection_method":matrix_pin["selection_method"],"manager":manager,
        "kernel_version":kernel_version,"android_version":android_version,
        "susfs_branch":branch,"primary_source":upstream,
        "compatibility_source":matrix,
        "release_matrix_pin":matrix_pin,
        "cross_source_evidence":{
            "matrix_source_commit":matrix_pin["commit"],
            "gitlab_commit_matches_matrix":upstream.get("commit")==matrix_pin["commit"],
            "gitlab_header_version":upstream.get("header_version",""),
            "matrix_and_source_version_agree":upstream.get("header_version")==selected,
            "exact_kernel_patch_available":upstream.get("kernel_patch_available",False),
        },
        "community_sources":community_search("SUSFS "+selected+" "+branch+" KernelSU "+manager+" XDA Telegram",8),
        "manager_sources":MANAGER_CATALOG.get(manager,{}),
        "source_policy":{
            "gitlab_role":"Primary feature implementation and kernel patch source, pinned to the exact commit in the maintained release matrix.",
            "github_role":"Maintained versioned manager compatibility patches and release-to-commit integration matrix.",
            "telegram_role":"Root-manager CI build and variant/source-commit evidence, not assumed SUSFS source of truth.",
            "xda_role":"Compatibility corroboration and maintainer context only; downloads are never auto-applied from forum posts."
        }
    }
    if upstream.get("header_version")!=selected:
        fail("SUSFS source mismatch: the latest maintained GKI matrix pins "+selected+
             " at GitLab commit "+matrix_pin["commit"]+
             ", but the header at that exact commit reports "+(upstream.get("header_version") or "no version marker")+
             ". The build is blocked; Jarvis will not substitute the stale branch head or a different feature version.")
    if not upstream.get("kernel_patch_available"):
        fail("The GitLab commit pinned by the release matrix has no matching "+branch+
             " kernel integration patch. No other branch or older patch was substituted.")
    return result
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--feature",required=True,choices=["susfs","susfs-userspace"])
    p.add_argument("--kernel-version",default="")
    p.add_argument("--android-version",default="")
    p.add_argument("--manager",default="kernelsu-next")
    p.add_argument("--version",default="latest")
    p.add_argument("--userspace-version",default="latest")
    p.add_argument("--userspace-output",default="")
    p.add_argument("--output",required=True)
    a=p.parse_args()
    if a.feature=="susfs":
        result=discover_susfs(a.kernel_version,a.android_version,a.manager,a.version)
    elif a.feature=="susfs-userspace":
        result=discover_susfs_userspace(a.userspace_version,a.userspace_output)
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
