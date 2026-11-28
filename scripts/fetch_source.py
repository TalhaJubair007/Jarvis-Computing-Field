#!/usr/bin/env python3
"""Universal source intake for Jarvis: Git repositories and public archives."""
from __future__ import annotations
import argparse, hashlib, ipaddress, json, os, re, shutil, socket, subprocess, sys, tarfile, tempfile, urllib.error, urllib.parse, urllib.request, zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

MAX_BYTES = 6 * 1024 * 1024 * 1024
UA = "Jarvis-Universal-Builder/1.1"

def die(message: str) -> None:
    print("SOURCE ERROR: " + message, file=sys.stderr)
    raise SystemExit(2)

def check_public_url(value: str) -> urllib.parse.SplitResult:
    try:
        u = urllib.parse.urlsplit(value.strip())
        port = u.port
    except Exception:
        die("This does not look like a valid URL.")
    if u.scheme.lower() != "https" or not u.hostname or u.username or u.password or u.fragment:
        die("Use a public HTTPS link without embedded credentials or a fragment.")
    if port not in (None, 443):
        die("Only standard HTTPS links are supported.")
    host = u.hostname.rstrip(".").lower()
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
        if not literal.is_global:
            die("Private or local network URLs cannot be fetched by the remote builder.")
    except ValueError:
        try:
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            die("The source host could not be resolved: " + str(exc))
        if not addresses:
            die("The source hostname did not resolve.")
        for item in addresses:
            ip = ipaddress.ip_address(item[4][0].split("%")[0])
            if not ip.is_global:
                die("The source hostname resolves to a private or reserved network address.")
    return u

def request_headers(host: str) -> dict[str, str]:
    token = os.environ.get("SOURCE_ACCESS_TOKEN", "").strip()
    h = host.lower()
    if not token:
        return {}
    if h in {"github.com", "api.github.com", "codeload.github.com"}:
        return {"Authorization": "Bearer " + token}
    if h == "gitlab.com":
        return {"PRIVATE-TOKEN": token}
    return {}

def git_environment(url: str) -> dict[str, str]:
    env = os.environ.copy()
    token = os.environ.get("SOURCE_ACCESS_TOKEN", "").strip()
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if token and host in {"github.com", "gitlab.com"}:
        header = "Authorization: Bearer " + token
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "http.https://" + host + "/.extraHeader"
        env["GIT_CONFIG_VALUE_0"] = header
    return env

def normalize_download_url(raw: str) -> str:
    u = check_public_url(raw)
    host, path, query = (u.hostname or "").lower(), u.path, u.query
    # A trailing slash under /files/ is a folder listing, not a file.
    # SourceForge's /download endpoint exists for files only. Folder resolution
    # happens later in resolve_sourceforge_folder().
    if host == "sourceforge.net":
        folder_match = re.match(r"^/projects/[^/]+/files(?:/.*)?/$", path)
        file_match = re.match(r"^/projects/[^/]+/files/.+", path)
        is_file_path = bool(Path(path.rstrip("/")).suffix) or path.endswith("/download")
        if file_match and not folder_match and is_file_path and not path.endswith("/download"):
            path = path.rstrip("/") + "/download"
    if host.endswith("dropbox.com"):
        q = urllib.parse.parse_qs(query, keep_blank_values=True)
        q["dl"] = ["1"]
        query = urllib.parse.urlencode(q, doseq=True)
    if host in {"1drv.ms", "onedrive.live.com"}:
        q = urllib.parse.parse_qs(query, keep_blank_values=True)
        q["download"] = ["1"]
        query = urllib.parse.urlencode(q, doseq=True)
    if host in {"drive.google.com", "docs.google.com"}:
        file_id = None
        match = re.search(r"/file/d/([A-Za-z0-9_-]+)", path)
        if match:
            file_id = match.group(1)
        if not file_id:
            file_id = urllib.parse.parse_qs(query).get("id", [None])[0]
        if file_id:
            return "https://drive.google.com/uc?export=download&id=" + urllib.parse.quote(file_id)
    return urllib.parse.urlunsplit((u.scheme, u.netloc, path, query, ""))

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def open_url(url: str, timeout: int = 90):
    check_public_url(url)
    opener = urllib.request.build_opener(SafeRedirect())
    host = urllib.parse.urlsplit(url).hostname or ""
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **request_headers(host)})
    return opener.open(request, timeout=timeout)

def stream_to_file(response, target: Path) -> str:
    length = response.headers.get("Content-Length", "")
    if length.isdigit() and int(length) > MAX_BYTES:
        die("The source archive exceeds the remote builder's 6 GB intake limit.")
    total = 0
    with target.open("wb") as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > MAX_BYTES:
                die("The source archive exceeds the remote builder's 6 GB intake limit.")
            output.write(block)
    if total < 100:
        die("The downloaded content is empty or too small to be a source archive.")
    return response.headers.get_filename() or Path(urllib.parse.urlsplit(response.geturl()).path).name or "downloaded-source"

def google_drive_download(url: str, target: Path) -> str:
    with open_url(url) as response:
        data = response.read(3 * 1024 * 1024)
        final_url = response.geturl()
        if "text/html" not in response.headers.get("Content-Type", "").lower():
            with target.open("wb") as output:
                output.write(data)
                total = len(data)
                while True:
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    total += len(block)
                    if total > MAX_BYTES:
                        die("The Google Drive file exceeds the 6 GB intake limit.")
                    output.write(block)
            return "Google Drive public download"
    html = data.decode("utf-8", "ignore")
    match = re.search(r"""confirm=([0-9A-Za-z_-]+)""", html)
    if not match:
        match = re.search(r"""name=["']confirm["']\s+value=["']([^"']+)""", html)
    if not match:
        die("Google Drive returned a login or permission page. Set sharing to Anyone with the link, or use a direct download link.")
    parsed = urllib.parse.urlsplit(final_url)
    query = urllib.parse.parse_qs(parsed.query)
    query["confirm"] = [match.group(1)]
    next_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query, doseq=True), ""))
    with open_url(next_url) as response:
        return stream_to_file(response, target)

def resolve_mediafire(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if "mediafire.com" not in host:
        return url
    with open_url(url) as response:
        html = response.read(4 * 1024 * 1024).decode("utf-8", "ignore")
        page_url = response.geturl()
    patterns = [
        r"""id=["']downloadButton["'][^>]*href=["']([^"']+)""",
        r"""href=["'](https?://download[^"']+mediafire\.com/[^"']+)["']""",
        r"""aria-label=["']Download file["'][^>]*href=["']([^"']+)"""
    ]
    for pattern in patterns:
        match = re.search(pattern, html, re.I)
        if match:
            resolved = urllib.parse.urljoin(page_url, match.group(1).replace("&amp;", "&"))
            check_public_url(resolved)
            return resolved
    die("MediaFire did not expose a public direct-download link. Use its direct download URL or another public file host.")

class SourceForgeLinks(HTMLParser):
    """Extract visible SourceForge folder/file links without running page JavaScript."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._active = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            values = dict(attrs)
            href = values.get("href", "")
            if href:
                self._active = {"href": href, "text": []}

    def handle_data(self, data):
        if self._active is not None:
            self._active["text"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._active is not None:
            self.links.append({
                "href": self._active["href"],
                "text": " ".join(" ".join(self._active["text"]).split())
            })
            self._active = None


def sourceforge_entry_path(url: str) -> tuple[str, bool]:
    """Return the underlying SourceForge path and whether it is a folder."""
    u = urllib.parse.urlsplit(url)
    path = urllib.parse.unquote(u.path)
    if path.endswith("/download"):
        path = path[:-len("/download")]
    return path, path.endswith("/")


def parse_sourceforge_listing(html: str, listing_url: str, base_url: str) -> tuple[list[dict], list[dict]]:
    """Parse direct children of a SourceForge folder listing."""
    parser = SourceForgeLinks()
    parser.feed(html)
    base = urllib.parse.urlsplit(base_url)
    base_path, _ = sourceforge_entry_path(base_url)
    if not base_path.endswith("/"):
        base_path += "/"
    directories, files = [], []
    seen = set()
    for item in parser.links:
        absolute = urllib.parse.urljoin(listing_url, item["href"])
        try:
            u = urllib.parse.urlsplit(absolute)
        except ValueError:
            continue
        if u.scheme != "https" or (u.hostname or "").lower() != "sourceforge.net":
            continue
        path, is_folder = sourceforge_entry_path(absolute)
        if not path.startswith(base_path) or path == base_path.rstrip("/"):
            continue
        relative = path[len(base_path):].strip("/")
        if not relative or "/" in relative:
            continue
        key = (path, is_folder)
        if key in seen:
            continue
        seen.add(key)
        name = relative.rsplit("/", 1)[-1]
        entry = {"name": name, "url": absolute, "text": item["text"]}
        if is_folder:
            directories.append(entry)
        elif name and name not in {"Parent folder", "parent"}:
            files.append(entry)
    return directories, files


def sourceforge_file_candidates(files: list[dict], purpose: str) -> list[dict]:
    archive_ext = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst")
    reject = ("derpfest", "evolution", "lineage", "rom-", "rom_", "official-stable",
              "official-beta", "boot.img", "vendor_boot", "recovery", "dtbo", "init_boot",
              "anykernel", "ota", "factory", "super.img")
    candidates = []
    for item in files:
        name = item["name"].lower()
        if not name.endswith(archive_ext):
            continue
        if purpose == "kernel":
            if any(token in name for token in reject):
                continue
            if not any(token in name for token in ("kernel", "source", "linux", "common")):
                continue
        candidates.append(item)
    return candidates


def resolve_sourceforge_folder(url: str, purpose: str = "auto", max_depth: int = 2) -> str:
    """Resolve a SourceForge folder to one unambiguous source archive.

    Never converts folder URLs to /download and never substitutes a ROM/boot
    image for kernel source. When no uniquely suitable kernel-source archive
    exists, fail with the listing evidence.
    """
    initial = urllib.parse.urlsplit(url)
    if (initial.hostname or "").lower() != "sourceforge.net":
        return url
    base_path, is_folder = sourceforge_entry_path(url)
    # SourceForge folder URLs sometimes omit the final slash. Extensionless
    # paths below /files/ are treated as folders; filenames retain their suffix.
    if not is_folder and not Path(base_path.rstrip("/")).suffix:
        base_path = base_path.rstrip("/") + "/"
        is_folder = True
    if not is_folder or not re.match(r"^/projects/[^/]+/files/", base_path):
        return url

    project_match = re.match(r"^/projects/([^/]+)/files/", base_path)
    if not project_match:
        return url
    project = project_match.group(1)
    normalized_folder_url = urllib.parse.urlunsplit(("https", "sourceforge.net", base_path, "", ""))
    queue = [(normalized_folder_url, 0)]
    visited, collected_files = set(), []
    folder_errors = []
    while queue:
        folder_url, depth = queue.pop(0)
        canonical = urllib.parse.urlunsplit((
            "https", "sourceforge.net", urllib.parse.urlsplit(folder_url).path, "", ""
        ))
        if canonical in visited:
            continue
        visited.add(canonical)
        try:
            with open_url(canonical) as response:
                html = response.read(8 * 1024 * 1024).decode("utf-8", "ignore")
                listing_url = response.geturl()
        except urllib.error.HTTPError as exc:
            folder_errors.append(f"{canonical} returned HTTP {exc.code}")
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            folder_errors.append(f"{canonical}: {exc}")
            continue
        directories, files = parse_sourceforge_listing(html, listing_url, canonical)
        collected_files.extend(files)
        if depth < max_depth:
            # Follow source-like folders first. Do not wander into arbitrary
            # image/recovery/ROM trees while searching for compilable source.
            priority = ("kernel", "source", "src", "linux", "common")
            directories.sort(key=lambda x: (0 if any(k in x["name"].lower() for k in priority) else 1, x["name"].lower()))
            for directory in directories[:20]:
                queue.append((directory["url"], depth + 1))

    candidates = sourceforge_file_candidates(collected_files, purpose)
    unique = {item["url"]: item for item in candidates}
    candidates = list(unique.values())
    if len(candidates) == 1:
        selected = candidates[0]["url"]
        print("SourceForge folder resolved to kernel/source archive: " + candidates[0]["name"])
        return selected
    if len(candidates) > 1:
        names = "\n".join(" - " + item["name"] for item in candidates[:20])
        die("SourceForge folder contains multiple possible source archives. No arbitrary file was selected:\n" + names)

    if folder_errors and not collected_files:
        die("SourceForge folder could not be opened. " + "; ".join(folder_errors[:4]))
    visible = sorted({item["name"] for item in collected_files})
    visible_text = "\n".join(" - " + name for name in visible[:24]) or " - (no direct files were visible)"
    if purpose == "kernel":
        die(
            "The SourceForge folder does not expose a clearly named kernel-source archive. "
            "It may contain prebuilt ROM/boot artifacts, which cannot be modified with SUSFS and recompiled. "
            "Provide the matching kernel Git repository or a source archive. Files visible in the folder:\n" + visible_text
        )
    die("No supported downloadable archive was found in this SourceForge folder.\n" + visible_text)


def git_checkout(url: str, ref: str, dest: Path) -> tuple[bool, str]:
    env = git_environment(url)
    try:
        probe = subprocess.run(["git", "ls-remote", "--symref", url, "HEAD"], capture_output=True, text=True, timeout=45, env=env)
        if probe.returncode != 0 or not probe.stdout.strip():
            return False, ""
        if ref and re.fullmatch(r"[0-9a-fA-F]{40,64}", ref):
            subprocess.run(["git", "init", str(dest)], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "remote", "add", "origin", url], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "fetch", "--depth=1", "origin", ref], check=True, capture_output=True, text=True, timeout=360, env=env)
            subprocess.run(["git", "-C", str(dest), "checkout", "--detach", "FETCH_HEAD"], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "submodule", "update", "--init", "--depth=1"], check=False, capture_output=True, text=True, timeout=360, env=env)
        else:
            command = ["git", "clone", "--depth=1", "--recurse-submodules", "--shallow-submodules", "--single-branch"]
            if ref:
                command += ["--branch", ref]
            command += [url, str(dest)]
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=600, env=env)
        revision = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        return True, "git:" + revision
    except subprocess.TimeoutExpired:
        die("The source host timed out while resolving or downloading the repository.")
    except subprocess.CalledProcessError:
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
                if p.is_absolute() or ".." in p.parts or item.issym() or item.islnk() or item.isdev():
                    die("The TAR contains an unsafe path, link or device entry.")
            tf.extractall(dest, members=members)
        return "tar"
    except tarfile.ReadError:
        die("The link did not return a supported source archive. Use a direct ZIP, TAR, TAR.GZ, TGZ, TAR.XZ or TAR.BZ2 download.")
    return "unknown"

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def main():
    global MAX_BYTES
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--ref", default="")
    parser.add_argument("--dest", required=True)
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--raw-output", default="", help="Save a public download exactly as received instead of unpacking it.")
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    parser.add_argument("--purpose", choices=["auto","kernel","android-app","zygisk","kpm","module-zip","apk"], default="auto")
    args = parser.parse_args()
    if args.max_bytes < 1024 or args.max_bytes > 6 * 1024 * 1024 * 1024:
        die("--max-bytes must be between 1 KiB and 6 GiB.")
    MAX_BYTES = args.max_bytes
    original = args.url.strip()
    check_public_url(original)
    ref = args.ref.strip()
    dest = Path(args.dest).resolve()
    metadata_path = Path(args.metadata).resolve()
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)

    if args.raw_output:
        download_url = resolve_mediafire(normalize_download_url(original))
        fd, temp_name = tempfile.mkstemp(prefix="jarvis-download-")
        os.close(fd)
        temp_file = Path(temp_name)
        try:
            if "drive.google.com" in (urllib.parse.urlsplit(download_url).hostname or ""):
                label = google_drive_download(download_url, temp_file)
            else:
                with open_url(download_url) as response:
                    label = stream_to_file(response, temp_file)
            raw_output = Path(args.raw_output).resolve()
            raw_output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(temp_file, raw_output)
            kind = "file"
            revision = "file-sha256:" + sha256_file(raw_output)
            if ref:
                print("NOTE: source_ref is ignored for direct file downloads.")
        finally:
            temp_file.unlink(missing_ok=True)
    else:
        source_url = resolve_sourceforge_folder(original, args.purpose)
        ok, revision = git_checkout(source_url, ref, dest)
        if ok:
            kind, label = "git", "Git repository"
        else:
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True, exist_ok=True)
            download_url = resolve_mediafire(normalize_download_url(source_url))
            fd, temp_name = tempfile.mkstemp(prefix="jarvis-source-")
            os.close(fd)
            archive = Path(temp_name)
            try:
                if "drive.google.com" in (urllib.parse.urlsplit(download_url).hostname or ""):
                    label = google_drive_download(download_url, archive)
                else:
                    with open_url(download_url) as response:
                        label = stream_to_file(response, archive)
                archive_type = safe_extract(archive, dest)
                revision = archive_type + "-sha256:" + sha256_file(archive)
                kind = "archive"
                if ref:
                    print("NOTE: source_ref is ignored for archive downloads; archives do not contain a selected Git branch or commit.")
            finally:
                archive.unlink(missing_ok=True)
    data = {
        "source_kind": kind,
        "source_label": label,
        "source_revision_or_digest": revision,
        "source_url_redacted": re.sub(r"\?.*$", "?[redacted]", original),
        "source_ref_requested": ref or None,
        "source_root": str(dest),
    }
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data, indent=2))

if __name__ == "__main__":
    main()
