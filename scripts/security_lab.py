#!/usr/bin/env python3
"""Jarvis Security Lab: conservative, evidence-producing source/APK/web checks."""
from __future__ import annotations
import argparse, hashlib, json, os, re, socket, ssl, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_FILES = 20000
MAX_FILE = 5 * 1024 * 1024
SKIP = {".git", ".gradle", "node_modules", "vendor", "build", "dist", "out", ".repo", ".cache"}
TEXT_EXTS = {".py",".js",".jsx",".ts",".tsx",".java",".kt",".kts",".c",".cc",".cpp",".h",".hpp",".go",".rs",".php",".rb",".sh",".bash",".yml",".yaml",".json",".xml",".toml",".ini",".conf",".properties",".gradle",".mk",".bp",".sql",".html",".css"}
SECRETS = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("generic-secret-assignment", re.compile(r"(?i)\b(?:api[_-]?key|client[_-]?secret|access[_-]?token|password|passwd|secret)\b\s*[:=]\s*['\"][^'\"\s]{8,}['\"]")),
]
RULES = [
    ("critical", "tls-verification-disabled", re.compile(r"(?i)(verify\s*=\s*False|rejectUnauthorized\s*:\s*false|ALLOW_INVALID_CERTIFICATES\s*=\s*true)")),
    ("high", "dynamic-code-execution", re.compile(r"(?i)\b(eval|exec)\s*\(")),
    ("high", "unsafe-deserialization", re.compile(r"(?i)\b(pickle\.loads|yaml\.load)\s*\(")),
    ("high", "shell-execution", re.compile(r"(?i)(shell\s*=\s*True|os\.system\s*\(|Runtime\.getRuntime\(\)\.exec)")),
    ("medium", "weak-hash", re.compile(r"(?i)\b(md5|sha1)\s*\(")),
    ("medium", "wildcard-cors", re.compile(r"(?i)(Access-Control-Allow-Origin['\"]?\s*[:=]\s*['\"]\*|cors\(\s*\{\s*origin\s*:\s*['\"]\*)")),
    ("medium", "sql-string-concatenation", re.compile(r"(?i)(execute|query)\s*\([^)]*(?:\+\s*[a-zA-Z_$]|f['\"])")),
    ("medium", "debug-mode-enabled", re.compile(r"(?i)\b(debug|debuggable)\s*[:=]\s*(?:true|1)\b")),
]

def add(findings, severity, rule, file, line, evidence, remediation):
    findings.append({"severity":severity,"rule":rule,"location":f"{file}:{line}" if file else file,"evidence":evidence[:220],"remediation":remediation})

def safe_read(path: Path, max_file_bytes: int = MAX_FILE):
    try:
        if path.stat().st_size > max_file_bytes: return None
        return path.read_text(encoding="utf-8", errors="ignore")
    except (OSError, UnicodeError):
        return None

def dependency_manifest_review(root: Path, findings, max_file_bytes: int = MAX_FILE):
    """Check dependency pinning without reading manifests beyond the scan byte limit."""
    manifests = [
        root/"package.json", root/"requirements.txt", root/"pyproject.toml",
        root/"Cargo.toml", root/"go.mod", root/"build.gradle", root/"build.gradle.kts",
        root/"settings.gradle", root/"settings.gradle.kts"
    ]
    manifests = [p for p in manifests if p.is_file()]
    reviewed = 0
    unpinned = 0
    oversized = []

    def read_manifest(path: Path):
        try:
            size=path.stat().st_size
            if size>max_file_bytes:
                oversized.append({"path":path.relative_to(root).as_posix(),"size_bytes":size,"limit_bytes":max_file_bytes})
                return None
            return path.read_text(encoding="utf-8",errors="replace")
        except OSError:
            return None

    def note(path, line, name, version):
        nonlocal unpinned
        unpinned += 1
        add(findings,"low","dependency-version-not-exactly-pinned",
            path.relative_to(root).as_posix(),line,
            str(name)+": "+str(version)[:100],
            "Pin and lock the dependency to a reviewed immutable version. This heuristic does not check known CVEs.")

    package = root/"package.json"
    if package.is_file():
        raw=read_manifest(package)
        if raw is not None:
            try:
                data=json.loads(raw)
                for section in ("dependencies","devDependencies","optionalDependencies","peerDependencies"):
                    for name,version in (data.get(section,{}) or {}).items():
                        value=str(version).strip()
                        if value and not re.fullmatch(r"v?\\d+\\.\\d+\\.\\d+(?:[-+][A-Za-z0-9.-]+)?",value):
                            note(package,1,name,value)
                reviewed += 1
            except (ValueError,AttributeError,TypeError):
                pass

    requirements = root/"requirements.txt"
    if requirements.is_file():
        raw=read_manifest(requirements)
        if raw is not None:
            for number,line in enumerate(raw.splitlines(),1):
                item=line.strip()
                if not item or item.startswith(("#","-")) or item.startswith(("http://","https://")):
                    continue
                if "==" not in item and "===" not in item and "@ sha256:" not in item:
                    note(requirements,number,item.split(";",1)[0],item)
            reviewed += 1

    for name in ("build.gradle","build.gradle.kts","settings.gradle","settings.gradle.kts"):
        path=root/name
        if path.is_file():
            raw=read_manifest(path)
            if raw is None:
                continue
            for number,line in enumerate(raw.splitlines(),1):
                match=re.search(r"(?i)(?:implementation|api|compileOnly|runtimeOnly|classpath)\\s*\\(?\\s*['\\\"]([^'\\\"]+:([^'\\\"]+))['\\\"]",line)
                if match and re.search(r"(?:\\+|SNAPSHOT|latest|\\*)",match.group(2),re.I):
                    note(path,number,match.group(1),match.group(2))
            reviewed += 1
    return {
        "manifests_reviewed":reviewed,
        "unpinned_dependencies":unpinned,
        "oversized_manifests_skipped":oversized,
        "max_manifest_bytes":max_file_bytes,
        "note":"Version pinning heuristics only; this scan does not check known CVEs or query an external vulnerability database."
    }

def source_scan(root: Path, max_files: int = MAX_FILES, max_file_bytes: int = MAX_FILE,
                secret_scan: bool = True, android_manifest: bool = True,
                dependency_scan: bool = True):
    findings=[]; files=[]; scanned=0
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in names:
            path=Path(base)/name
            try: rel=path.relative_to(root).as_posix()
            except ValueError: continue
            files.append(rel)
            if len(files)>max_files: break
            if path.suffix.lower() not in TEXT_EXTS and name not in {"Dockerfile","Makefile","Jenkinsfile","module.prop"}: continue
            text=safe_read(path,max_file_bytes)
            if text is None: continue
            scanned += 1
            for number,line in enumerate(text.splitlines(),1):
                if secret_scan:
                    for rule,pattern in SECRETS:
                        if pattern.search(line):
                            add(findings,"critical" if rule=="private-key" else "high",rule,rel,number,"Potential credential detected; value redacted.","Remove it from source, rotate/revoke it, and load secrets from a protected secret store.")
                for severity,rule,pattern in RULES:
                    if pattern.search(line):
                        add(findings,severity,rule,rel,number,line.strip(),"Review the call site and use a safe API or validated input.")
        if len(files)>max_files: break
    manifest_files=[root/"package.json",root/"requirements.txt",root/"pyproject.toml",root/"Cargo.toml",root/"go.mod"]
    manifests=[p.relative_to(root).as_posix() for p in manifest_files if p.is_file()]
    dependency_findings = dependency_manifest_review(root,findings,max_file_bytes=max_file_bytes) if dependency_scan else {"manifests_reviewed":0,"unpinned_dependencies":0,"oversized_manifests_skipped":[],"max_manifest_bytes":max_file_bytes}
    if android_manifest:
      for p in root.rglob("AndroidManifest.xml"):
        if any(part in SKIP for part in p.parts): continue
        raw=safe_read(p,max_file_bytes)
        if not raw: continue
        try:
            tree=ET.fromstring(raw)
            android="{http://schemas.android.com/apk/res/android}"
            app=tree.find("application")
            if app is not None:
                if app.attrib.get(android+"debuggable","").lower()=="true":
                    add(findings,"high","android-debuggable","AndroidManifest.xml",1,"application android:debuggable=true","Disable debuggable in release builds.")
                if app.attrib.get(android+"usesCleartextTraffic","").lower()=="true":
                    add(findings,"medium","android-cleartext-traffic","AndroidManifest.xml",1,"usesCleartextTraffic=true","Disable cleartext traffic or scope it to a justified development-only domain.")
                for comp in list(app):
                    if comp.tag in {"activity","service","receiver","provider"} and comp.attrib.get(android+"exported","").lower()=="true":
                        add(findings,"info","android-exported-component","AndroidManifest.xml",1,comp.tag+" is exported; verify its permission and intent filters.","Restrict exported components and protect sensitive entry points with permissions.")
        except ET.ParseError:
            pass
    return findings, {"files_seen":len(files),"text_files_scanned":scanned,"manifests_found":manifests,
                      "truncated":len(files)>max_files,"secret_scan_enabled":secret_scan,
                      "android_manifest_checks_enabled":android_manifest,
                      "dependency_review":dependency_findings}

def which(name):
    import shutil
    return shutil.which(name)

def apk_scan(apk: Path, findings, report_dir: Path, decompile: bool = True):
    digest=hashlib.sha256()
    with apk.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""): digest.update(chunk)
    result={"apk":apk.name,"size_bytes":apk.stat().st_size,"sha256":digest.hexdigest(),"tools":{}}
    with zipfile.ZipFile(apk) as z:
        names=z.namelist()
        uncompressed=sum(x.file_size for x in z.infolist())
        result["entry_count"]=len(names)
        result["uncompressed_bytes"]=uncompressed
        result["native_abis"]=sorted({m.split("/")[1] for m in names if m.startswith("lib/") and len(m.split("/"))>2})
        result["dex_files"]=[n for n in names if re.fullmatch(r"classes\d*\.dex",Path(n).name)]
        result["has_android_manifest"]="AndroidManifest.xml" in names
        if len(names)>100000 or uncompressed>2*1024*1024*1024:
            result["decompilation"]={"status":"skipped","reason":"APK structure exceeds the configured decompilation safety limits."}
        if any(n.endswith("debug.keystore") for n in names):
            add(findings,"medium","debug-keystore-in-apk",apk.name,1,"A keystore-like file is bundled in the APK.","Remove development signing material from application packages.")
    for tool,args in [("apksigner",["verify","--verbose","--print-certs",str(apk)]),("aapt",["dump","permissions",str(apk)])]:
        exe=which(tool)
        if exe:
            p=subprocess.run([exe,*args],capture_output=True,text=True,timeout=45)
            result["tools"][tool]={"exit_code":p.returncode,"output":(p.stdout+p.stderr)[:5000]}
        else:
            result["tools"][tool]="not installed"
    if not decompile:
        result["decompilation"]={"status":"disabled-by-guided-option"}
    if decompile and not result.get("decompilation",{}).get("status")=="skipped":
        decompile_root=report_dir/"decompiled"
        decompile_root.mkdir(parents=True,exist_ok=True)
        decompilation={}
        jadx=which("jadx")
        if jadx:
            jadx_out=decompile_root/"jadx"
            try:
                p=subprocess.run([jadx,"-d",str(jadx_out),str(apk)],capture_output=True,text=True,timeout=240)
                decompilation["jadx"]={"exit_code":p.returncode,"summary":(p.stdout+p.stderr)[-2500:],
                    "source_files":sum(1 for _ in jadx_out.rglob("*.java")) if jadx_out.exists() else 0,
                    "output_directory":"decompiled/jadx"}
            except subprocess.TimeoutExpired:
                decompilation["jadx"]={"status":"timeout"}
        else:
            decompilation["jadx"]={"status":"not-installed"}
        apktool=which("apktool")
        if apktool:
            smali_out=decompile_root/"apktool"
            try:
                p=subprocess.run([apktool,"d","-f","-o",str(smali_out),str(apk)],capture_output=True,text=True,timeout=240)
                decompilation["apktool"]={"exit_code":p.returncode,"summary":(p.stdout+p.stderr)[-2500:],
                    "smali_files":sum(1 for _ in smali_out.rglob("*.smali")) if smali_out.exists() else 0,
                    "resource_files":sum(1 for _ in smali_out.rglob("*") if _.is_file()) if smali_out.exists() else 0,
                    "output_directory":"decompiled/apktool"}
            except subprocess.TimeoutExpired:
                decompilation["apktool"]={"status":"timeout"}
        else:
            decompilation["apktool"]={"status":"not-installed"}
        archive=report_dir/"apk-decompilation.zip"
        files=[p for p in decompile_root.rglob("*") if p.is_file()]
        total_output=sum(p.stat().st_size for p in files)
        if files and len(files)<=50000 and total_output<=1024*1024*1024:
            with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=5) as z:
                for item in files:
                    z.write(item,item.relative_to(report_dir).as_posix())
            archive_hash=hashlib.sha256()
            with archive.open("rb") as stream:
                for chunk in iter(lambda:stream.read(1024*1024),b""): archive_hash.update(chunk)
            decompilation["archive"]={"file":"apk-decompilation.zip","files":len(files),"input_bytes":total_output,"size_bytes":archive.stat().st_size,
                "sha256":archive_hash.hexdigest()}
        elif files:
            decompilation["archive"]={"status":"skipped","reason":"Decompilation output exceeded the configured archive safety limit.","files":len(files),"input_bytes":total_output}
        result["decompilation"]=decompilation
    return result

def public_host(host):
    import ipaddress
    infos=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not infos: raise ValueError("hostname did not resolve")
    for item in infos:
        ip=ipaddress.ip_address(item[4][0].split("%")[0])
        if not ip.is_global: raise ValueError("target resolves to private/reserved address")

class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, host): self.host=host
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u=urllib.parse.urlsplit(newurl)
        if u.scheme!="https" or (u.hostname or "").lower()!=self.host:
            raise urllib.error.HTTPError(newurl,403,"Cross-host redirect outside approved scope",headers,fp)
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def web_baseline(url, timeout: int = 20, check_headers: bool = True, check_tls: bool = True):
    u=urllib.parse.urlsplit(url)
    if u.scheme!="https" or not u.hostname or u.username or u.password or u.port not in (None,443):
        raise ValueError("Web baseline requires a public HTTPS origin URL.")
    host=u.hostname.lower()
    public_host(host)
    opener=urllib.request.build_opener(SameHostRedirect(host))
    tls_info={"status":"not-requested"}
    if check_tls:
        context=ssl.create_default_context()
        try:
            with socket.create_connection((host,u.port or 443),timeout=timeout) as raw_socket:
                with context.wrap_socket(raw_socket,server_hostname=host) as tls_socket:
                    cipher=tls_socket.cipher()
                    tls_info={"status":"validated","protocol":tls_socket.version(),
                              "cipher":cipher[0] if cipher else "",
                              "certificate_validation":"default trust-store verification enabled"}
        except (OSError,ssl.SSLError) as exc:
            tls_info={"status":"failed","error":str(exc)[:400]}
    req=urllib.request.Request(urllib.parse.urlunsplit((u.scheme,u.netloc,u.path or "/",u.query,"")),headers={"User-Agent":"Jarvis-Security-Lab/1.0","Accept":"text/html,application/xhtml+xml,*/*"})
    started=time.time()
    with opener.open(req,timeout=timeout) as response:
        headers={k.lower():v for k,v in response.headers.items()}
        body=response.read(65536)
        status=response.status
        final=response.geturl()
    findings=[]
    required={
        "strict-transport-security":("medium","Enable HSTS after confirming all subdomains are HTTPS."),
        "content-security-policy":("medium","Deploy a restrictive Content-Security-Policy appropriate to the application."),
        "x-content-type-options":("low","Set X-Content-Type-Options: nosniff."),
        "referrer-policy":("low","Set a privacy-conscious Referrer-Policy."),
        "permissions-policy":("info","Set Permissions-Policy to disable unused browser capabilities."),
    }
    if check_headers:
      for header,(severity,fix) in required.items():
        if not headers.get(header): add(findings,severity,"missing-"+header,host,1,"Response header absent",fix)
    if check_headers and headers.get("access-control-allow-origin")=="*":
        add(findings,"medium","wildcard-cors",host,1,"Access-Control-Allow-Origin: *","Restrict CORS to trusted origins, especially when credentials or private data are involved.")
    if check_headers and "set-cookie" in headers:
        cookie=headers["set-cookie"].lower()
        for flag in ("secure","httponly","samesite"):
            if flag not in cookie: add(findings,"low","cookie-missing-"+flag,host,1,"Set-Cookie missing "+flag,"Set Secure, HttpOnly and an appropriate SameSite attribute.")
    disclosure=headers.get("server","")
    if check_headers and disclosure and re.search(r"\d",disclosure):
        add(findings,"info","server-version-disclosure",host,1,"Server header exposes version metadata","Reduce unnecessary server/version disclosure.")
    if check_tls and tls_info.get("status")=="failed":
        add(findings,"high","tls-handshake-failed",host,1,tls_info.get("error","TLS handshake failed"),
            "Check certificate chain, hostname and supported TLS settings. Certificate validation was not bypassed.")
    return {"target":urllib.parse.urlunsplit((u.scheme,u.netloc,u.path or "/", "", "")),"status":status,
            "final_url":final,"elapsed_ms":round((time.time()-started)*1000),
            "headers_checked":(list(required)+["access-control-allow-origin","set-cookie","server"]) if check_headers else [],
            "tls":tls_info,"findings":findings,
            "scope":"Single HTTPS origin; one GET request; no crawling, fuzzing, exploitation or brute force.",
            "body_bytes_sampled":len(body)}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--mode",required=True,choices=["source","apk","web"])
    p.add_argument("--root",default="")
    p.add_argument("--apk",default="")
    p.add_argument("--url",default="")
    p.add_argument("--authorized",default="false")
    p.add_argument("--max-files",type=int,default=MAX_FILES)
    p.add_argument("--max-file-mb",type=int,default=MAX_FILE//(1024*1024))
    p.add_argument("--secret-scan",default="true")
    p.add_argument("--dependency-scan",default="true")
    p.add_argument("--android-manifest",default="true")
    p.add_argument("--decompile",default="true")
    p.add_argument("--web-headers",default="true")
    p.add_argument("--tls-check",default="true")
    p.add_argument("--include-evidence",default="true")
    p.add_argument("--web-timeout",type=int,default=20)
    p.add_argument("--output",required=True)
    a=p.parse_args()
    if not 100 <= a.max_files <= 50000: raise SystemExit("--max-files must be between 100 and 50000.")
    if not 1 <= a.max_file_mb <= 20: raise SystemExit("--max-file-mb must be between 1 and 20.")
    if not 3 <= a.web_timeout <= 30: raise SystemExit("--web-timeout must be between 3 and 30 seconds.")
    enabled=lambda value: str(value).lower() in {"true","1","yes","on"}
    secret_scan=enabled(a.secret_scan)
    dependency_scan=enabled(a.dependency_scan)
    android_manifest=enabled(a.android_manifest)
    decompile=enabled(a.decompile)
    web_headers=enabled(a.web_headers)
    tls_check=enabled(a.tls_check)
    include_evidence=enabled(a.include_evidence)
    out=Path(a.output)
    out.parent.mkdir(parents=True,exist_ok=True)
    findings=[]; meta={"mode":a.mode,"generated_at":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"scope":"Static review of supplied artifact/source."}
    if a.mode=="source":
        if not a.root: raise SystemExit("--root is required for source mode")
        root=Path(a.root).resolve()
        findings,stats=source_scan(
            root,max_files=a.max_files,max_file_bytes=a.max_file_mb*1024*1024,
            secret_scan=secret_scan,android_manifest=android_manifest,
            dependency_scan=dependency_scan
        )
        meta.update(stats)
        meta["scan_limits"]={"max_files":a.max_files,"max_file_mb":a.max_file_mb}
    elif a.mode=="apk":
        if not a.apk: raise SystemExit("--apk is required for APK mode")
        apk=Path(a.apk).resolve()
        meta["apk_analysis"]=apk_scan(apk,findings,out.parent,decompile=decompile)
        meta["decompilation_requested"]=decompile
    else:
        if a.authorized.lower()!="true": raise SystemExit("Web testing requires explicit confirmation that you own or are authorized to test this origin.")
        result=web_baseline(a.url,timeout=a.web_timeout,check_headers=web_headers,check_tls=tls_check)
        meta.update({k:v for k,v in result.items() if k!="findings"})
        findings=result["findings"]; meta["scope"]=result["scope"]
    if not include_evidence:
        for finding in findings:
            finding["evidence"]="Omitted by the guided evidence setting."
    counts={s:sum(1 for f in findings if f["severity"]==s) for s in ["critical","high","medium","low","info"]}
    report={"tool":"Jarvis Security Lab","version":"1.0","metadata":meta,"summary":{"total_findings":len(findings),"severity_counts":counts},"findings":findings,"limitations":["Heuristic static checks can produce false positives and false negatives.","No security certification or proof of exploitability is implied.","Web mode is a low-impact baseline check only; it does not attempt exploitation."]}
    out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    md=["# Jarvis Security Lab Report","",f"Mode: {a.mode}",f"Findings: {len(findings)}","","## Severity summary",""]
    md += [f"- {k.title()}: {v}" for k,v in counts.items()]
    md += ["","## Findings",""]
    if not findings: md.append("No matches were found by the enabled checks. This is not proof that the target is vulnerability-free.")
    for item in findings:
        md += [f"### [{item['severity'].upper()}] {item['rule']}",f"- Location: {item['location']}",f"- Evidence: {item['evidence']}",f"- Recommendation: {item['remediation']}",""]
    md += ["## Scope and limitations","",meta.get("scope","Static review only."),"",*["- "+x for x in report["limitations"]]]
    out.with_suffix(".md").write_text("\n".join(md)+"\n",encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    main()
