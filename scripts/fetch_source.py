#!/usr/bin/env python3
"""Universal public-source intake for Jarvis build laboratories.

Accepts public Git URLs and downloadable ZIP/TAR source archives. Provider
shortcuts cover SourceForge file pages, Dropbox shared links and public
Google Drive file links. Credentials are read only from an optional secret
and are never persisted into the checkout.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tarfile, tempfile, urllib.error, urllib.parse, urllib.request, zipfile
from email.message import Message
from pathlib import Path, PurePosixPath

MAX_BYTES = 6 * 1024 * 1024 * 1024
UA = "Jarvis-Universal-Builder/1.0"

def die(message: str) -> None:
    print("SOURCE ERROR: " + message, file=sys.stderr)
    raise SystemExit(2)

def safe_url(value: str) -> urllib.parse.SplitResult:
    try:
        u = urllib.parse.urlsplit(value.strip())
        port = u.port
    except Exception:
        die("That link does not look like a valid URL.")
    if u.scheme.lower() != "https" or not u.hostname or u.username or u.password or u.fragment:
        die("Use a public HTTPS link. Login-only pages, embedded credentials and URL fragments are not supported.")
    if port not in (None, 443):
        die("Only standard HTTPS links are accepted.")
    if u.hostname.lower() in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        die("Local and private-network links are not accepted by the remote builder.")
    return u

def headers_for(host: str) -> dict[str, str]:
    token = os.environ.get("SOURCE_ACCESS_TOKEN", "").strip()
    if not token:
        return {}
    h = host.lower()
    if h in {"github.com", "api.github.com", "codeload.github.com"}:
        return {"Authorization": "Bearer " + token}
    if h == "gitlab.com":
        return {"PRIVATE-TOKEN": token}
    return {}

def git_env(url: str) -> dict[str, str]:
    env = os.environ.copy()
    token = os.environ.get("SOURCE_ACCESS_TOKEN", "").strip()
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if token and host in {"github.com", "gitlab.com"}:
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "http.extraHeader"
        env["GIT_CONFIG_VALUE_0"] = "Authorization: Bearer " + token
    return env

def normalize_download_url(raw: str) -> tuple[str, str | None]:
    u = safe_url(raw)
    host = (u.hostname or "").lower()
    path, query = u.path, u.query
    if host == "sourceforge.net":
        m = re.match(r"^/projects/[^/]+/files/.+", path)
        if m and not path.endswith("/download"):
            path = path.rstrip("/") + "/download"
    if host.endswith("dropbox.com"):
        q = urllib.parse.parse_qs(query, keep_blank_values=True)
        q["dl"] = ["1"]
        query = urllib.parse.urlencode(q, doseq=True)
    drive_id = None
    if host in {"drive.google.com", "docs.google.com"}:
        m = re.search(r"/file/d/([A-Za-z0-9_-]+)", path)
        if m:
            drive_id = m.group(1)
        else:
            drive_id = urllib.parse.parse_qs(query).get("id", [None])[0]
        if drive_id:
            return "https://drive.google.com/uc?export=download&id=" + urllib.parse.quote(drive_id), "google-drive"
    url = urllib.parse.urlunsplit((u.scheme, u.netloc, path, query, ""))
    return url, None

class RedirectPolicy(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = safe_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def open_url(url: str, timeout: int = 90):
    opener = urllib.request.build_opener(RedirectPolicy())
    host = urllib.parse.urlsplit(url).hostname or ""
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **headers_for(host)})
    return opener.open(request, timeout=timeout)

def download_google_drive(url: str, target: Path) -> str:
    with open_url(url) as response:
        data = response.read(2 * 1024 * 1024)
        final_url = response.geturl()
        content_type = response.headers.get("Content-Type", "")
        if "text/html" in content_type.lower():
            html = data.decode("utf-8", "ignore")
            m = re.search(r"confirm=([0-9A-Za-z_-]+)", html)
            if not m:
                m = re.search(r"name=""confirm""\s+value=""([^""]+)", html)
            if not m:
                die("Google Drive returned a login/permission or virus-scan page. Set the file to anyone-with-the-link or use a direct download URL.")
            parsed = urllib.parse.urlsplit(final_url)
            q = urllib.parse.parse_qs(parsed.query)
            q["confirm"] = [m.group(1)]
            next_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(q, doseq=True), ""))
            with open_url(next_url) as second:
                return save_response(second, target)
            return ""
        with target.open("wb") as f:
            f.write(data)
            total = len(data)
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    die("The source archive is larger than the 6 GB remote-runner intake limit.")
                f.write(chunk)
    return "Google Drive public file"

def save_response(response, target: Path) -> str:
    total = 0
    limit = response.headers.get("Content-Length")
    if limit and limit.isdigit() and int(limit) > MAX_BYTES:
        die("The source archive is larger than the 6 GB remote-runner intake limit.")
    with target.open("wb") as f:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > MAX_BYTES:
                die("The source archive is larger than the 6 GB remote-runner intake limit.")
            f.write(block)
    if total < 100:
        die("The downloaded file is empty or too small to be a source archive.")
    return response.headers.get_filename() or Path(urllib.parse.urlsplit(response.geturl()).path).name or "source-archive"

def try_mediafire(url: str) -> str | None:
    if "mediafire.com" not in (urllib.parse.urlsplit(url).hostname or ""):
        return None
    with open_url(url) as r:
        html = r.read(4 * 1024 * 1024).decode("utf-8", "ignore")
    patterns = [
        r'id=["\\']downloadButton["\\'][^>]*href=["\\']([^"\\']+)',
        r'href=["\\'](https?://download[^"\\']+mediafire\\.com/[^"\\']+)["\\']',
        r'aria-label=["\\']Download file["\\'][^>]*href=["\\']([^"\\']+)'
    ]
    for pattern in patterns:
        m = re.search(pattern, html, re.I)
        if m:
            return urllib.parse.urljoin(url, m.group(1).replace("&amp;", "&"))
    die("MediaFire did not expose a public direct-download link. Use its direct download URL instead.")

def git_checkout(url: str, ref: str, dest: Path) -> tuple[bool, str]:
    env = git_env(url)
    try:
        probe = subprocess.run(["git", "ls-remote", "--symref", url, "HEAD"], capture_output=True, text=True, timeout=35, env=env)
        if probe.returncode != 0 or not probe.stdout.strip():
            return False, ""
        if ref and re.fullmatch(r"[0-9a-fA-F]{40,64}", ref):
            subprocess.run(["git", "init", str(dest)], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "remote", "add", "origin", url], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "fetch", "--depth=1", "origin", ref], check=True, capture_output=True, text=True, timeout=240, env=env)
            subprocess.run(["git", "-C", str(dest), "checkout", "--detach", "FETCH_HEAD"], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "submodule", "update", "--init", "--depth=1"], check=False, capture_output=True, text=True, timeout=240, env=env)
        else:
            cmd = ["git", "clone", "--depth=1", "--recurse-submodules", "--shallow-submodules", "--single-branch"]
            if ref:
                cmd += ["--branch", ref]
            cmd += [url, str(dest)]
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=480, env=env)
        revision = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        return True, "git:" + revision
    except subprocess.TimeoutExpired:
        die("The source host timed out while resolving or cloning this Git repository.")
    except subprocess.CalledProcessError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        return False, ""

def safe_extract(archive: Path, dest: Path) -> str:
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for item in z.infolist():
                p = PurePosixPath(item.filename)
                mode = (item.external_attr >> 16) & 0o170000
                if p.is_absolute() or ".." in p.parts or mode == 0o120000:
                    die("The ZIP contains an unsafe path or symbolic link and was not extracted.")
            z.extractall(dest)
        return "zip"
    try:
        with tarfile.open(archive, "r:*") as tf:
            members = tf.getmembers()
            for item in members:
                p = PurePosixPath(item.name)
                if p.is_absolute() or ".." in p.parts:
                    die("The TAR contains an unsafe path.")
            tf.extractall(dest, members=members, filter="data")
        return "tar"
    except tarfile.ReadError:
        die("This link did not return a supported ZIP/TAR source archive. Use a direct .zip, .tar, .tar.gz, .tgz, .tar.xz or .tar.bz2 link.")
    return "unknown"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--ref", default="")
    ap.add_argument("--dest", required=True)
    ap.add_argument("--metadata", required=True)
    args = ap.parse_args()
    original = args.url.strip()
    safe_url(original)
    dest = Path(args.dest).resolve()
    meta_path = Path(args.metadata).resolve()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    ref = args.ref.strip()
    source_kind, revision, label = "", "", ""

    ok, git_revision = git_checkout(original, ref, dest)
    if ok:
        source_kind, revision, label = "git", git_revision, "Git repository"
    else:
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        download_url, provider = normalize_download_url(original)
        mediafire = try_mediafire(download_url)
        if mediafire:
            download_url = mediafire
        if provider == "google-drive":
            archive_path = Path(tempfile.mkstemp(prefix="jarvis-source-")[1])
            label = download_google_drive(download_url, archive_path)
        else:
            archive_path = Path(tempfile.mkstemp(prefix="jarvis-source-")[1])
            try:
                with open_url(download_url) as response:
                    label = save_response(response, archive_path)
            except urllib.error.HTTPError as exc:
                die("The link could not be downloaded (HTTP " + str(exc.code) + "). Use a public direct download link.")
            except urllib.error.URLError as exc:
                die("The source host could not be reached: " + str(exc.reason))
        if ref:
            print("NOTE: source_ref is ignored for a source archive; archive content has no Git branch or commit.")
        archive_kind = safe_extract(archive_path, dest)
        digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        archive_path.unlink(missing_ok=True)
        source_kind, revision = "archive", archive_kind + "-sha256:" + digest
    data = {
        "source_kind": source_kind,
        "source_label": label,
        "source_revision_or_digest": revision,
        "source_url_redacted": re.sub(r"\?.*$", "?[redacted]", original),
        "source_ref_requested": ref or None,
        "source_root": str(dest),
    }
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data, indent=2))
if __name__ == "__main__":
    main()
