#!/usr/bin/env python3
"""Universal source intake for Jarvis: Git repositories and public archives."""
from __future__ import annotations
import argparse, hashlib, ipaddress, json, os, re, shutil, socket, subprocess, sys, tarfile, tempfile, time, urllib.error, urllib.parse, urllib.request, zipfile, xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

MAX_BYTES = 6 * 1024 * 1024 * 1024
MAX_EXTRACTED_BYTES = 24 * 1024 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 250_000
MAX_COMPRESSION_RATIO = 500
UA = "Jarvis-Universal-Builder/1.2"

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
    # SourceForge's /download endpoint may redirect through a browser-facing
    # mirror-selection page. Convert a resolved file URL to the stable
    # downloads.sourceforge.net/project/<project>/<relative-path> form instead.
    # Folder URLs are intentionally left alone for RSS discovery below.
    if host == "sourceforge.net":
        decoded_path = urllib.parse.unquote(path)
        match = re.match(r"^/projects/([^/]+)/files/(.+)$", decoded_path)
        if match:
            project, relative = match.group(1), match.group(2).strip("/")
            if relative.endswith("/download"):
                relative = relative[:-len("/download")].rstrip("/")
            is_file_path = bool(Path(relative).suffix)
            is_folder_path = path.endswith("/")
            if relative and is_file_path and not is_folder_path:
                return "https://downloads.sourceforge.net/project/" + urllib.parse.quote(project, safe="") + "/" + urllib.parse.quote(relative, safe="/")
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

def is_archive_url(url: str) -> bool:
    """Return whether a URL clearly identifies a supported downloadable archive."""
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path).lower().rstrip("/")
    return path.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst"))


def open_url(url: str, timeout: int = 90):
    check_public_url(url)
    opener = urllib.request.build_opener(SafeRedirect())
    host = urllib.parse.urlsplit(url).hostname or ""
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **request_headers(host)})
    return opener.open(request, timeout=timeout)

def stream_to_file(response, target: Path) -> str:
    length = response.headers.get("Content-Length", "")
    expected = int(length) if length.isdigit() else 0
    if expected > MAX_BYTES:
        die("The source archive exceeds the remote builder's 6 GB intake limit.")
    total = 0
    started = last_report = time.monotonic()
    print("SOURCE INTAKE: downloading " + (f"{expected:,} bytes" if expected else "archive of unknown size") + ".", flush=True)
    with target.open("wb") as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > MAX_BYTES:
                die("The source archive exceeds the remote builder's 6 GB intake limit.")
            output.write(block)
            now = time.monotonic()
            if now - last_report >= 5:
                elapsed = max(now - started, 0.001)
                speed = total / elapsed / (1024 * 1024)
                progress = f"{total / expected * 100:.1f}%" if expected else "size unknown"
                print(f"SOURCE PROGRESS: {total:,} bytes · {progress} · {speed:.2f} MiB/s · {elapsed:.0f}s elapsed", flush=True)
                last_report = now
    elapsed = max(time.monotonic() - started, 0.001)
    speed = total / elapsed / (1024 * 1024)
    if total < 100:
        die("The downloaded content is empty or too small to be a source archive.")
    print(f"SOURCE COMPLETE: {total:,} bytes in {elapsed:.1f}s · average {speed:.2f} MiB/s.", flush=True)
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


def sourceforge_rss_files(url: str) -> tuple[list[dict], str]:
    parsed_url = urllib.parse.urlsplit(url)
    match = re.match(r"^/projects/([^/]+)/files(?:/(.*))?/?$", urllib.parse.unquote(parsed_url.path))
    if not match:
        die("The SourceForge URL is not a recognizable project file/folder link.")
    project = match.group(1)
    folder = "/" + (match.group(2) or "").strip("/")
    feed_url = "https://sourceforge.net/projects/" + project + "/rss?path=" + urllib.parse.quote(folder, safe="/")
    try:
        with open_url(feed_url, timeout=60) as response:
            data = response.read(8 * 1024 * 1024)
            final_url = response.geturl()
    except urllib.error.HTTPError as exc:
        die("SourceForge did not expose a listing for this folder (RSS HTTP " + str(exc.code) + "). Check the project and folder path.")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        die("Could not read the SourceForge folder listing: " + str(exc))
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        die("SourceForge returned a browser/login page instead of its folder RSS listing.")
    files, seen = [], set()
    archive_ext = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst")
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1].lower() != "item":
            continue
        fields = {}
        for child in item:
            key = child.tag.rsplit("}", 1)[-1].lower()
            if key in {"title", "link", "guid"}:
                fields[key] = (child.text or "").strip()
        title = fields.get("title", "")
        link = fields.get("link", "") or fields.get("guid", "")
        if not link:
            continue
        absolute = urllib.parse.urljoin(final_url, link)
        try:
            remote = urllib.parse.urlsplit(absolute)
        except ValueError:
            continue
        if remote.scheme != "https" or (remote.hostname or "").lower() != "sourceforge.net":
            continue
        remote_path = urllib.parse.unquote(remote.path)
        if remote_path.endswith("/download"):
            remote_path = remote_path[:-len("/download")]
        name = title.strip() or remote_path.rstrip("/").rsplit("/", 1)[-1]
        if not name.lower().endswith(archive_ext):
            name = remote_path.rstrip("/").rsplit("/", 1)[-1]
        if not name.lower().endswith(archive_ext) or (name, remote_path) in seen:
            continue
        seen.add((name, remote_path))
        download_path = remote_path.rstrip("/") + "/download"
        download_url = urllib.parse.urlunsplit((remote.scheme, remote.netloc, download_path, "", ""))
        files.append({"name": name, "url": download_url, "text": title})
    return files, feed_url


def sourceforge_rom_candidates(files: list[dict]) -> list[dict]:
    markers = ("derpfest", "evolution", "lineage", "crdroid", "pixelos", "rom", "aosp", "resurrection")
    return [item for item in files if item["name"].lower().endswith(".zip")
            and any(marker in item["name"].lower() for marker in markers)]


def resolve_sourceforge_folder(url: str, purpose: str = "auto", max_depth: int = 2) -> str:
    """Resolve a SourceForge directory using its project RSS listing.

    A ROM ZIP may be fetched as a kernel baseline reference, but archive
    inspection will not mistake prebuilt images for compilable source code.
    """
    u = urllib.parse.urlsplit(url)
    if (u.hostname or "").lower() != "sourceforge.net":
        return url
    path = urllib.parse.unquote(u.path)
    if not re.match(r"^/projects/[^/]+/files/", path) or path.endswith("/download"):
        return url
    if Path(path.rstrip("/")).suffix:
        return url
    print("SOURCE INTAKE: resolving SourceForge folder via its project file feed.", flush=True)
    files, feed = sourceforge_rss_files(url)
    print(f"SOURCE INTAKE: SourceForge listed {len(files)} downloadable archive candidate(s).", flush=True)
    candidates = sourceforge_file_candidates(files, purpose)
    if purpose == "kernel" and not candidates:
        roms = sourceforge_rom_candidates(files)
        if len(roms) == 1:
            print("SourceForge folder resolved to ROM package reference: " + roms[0]["name"])
            return roms[0]["url"]
        if len(roms) > 1:
            die("SourceForge folder contains multiple ROM packages. Select one exact ROM ZIP; it will be preserved as a reference, not compiled as kernel source: " +
                ", ".join(item["name"] for item in roms[:12]))
        if len(files) == 1:
            print("SourceForge folder has one archive; inspecting it before choosing a build path: " + files[0]["name"])
            return files[0]["url"]
    if len(candidates) == 1:
        print("SourceForge folder resolved to source archive: " + candidates[0]["name"] + " (RSS)")
        return candidates[0]["url"]
    if len(candidates) > 1:
        die("SourceForge folder contains multiple possible source archives; no arbitrary file was selected: " +
            ", ".join(item["name"] for item in candidates[:20]))
    visible = ", ".join(item["name"] for item in files[:24]) or "(no downloadable archives listed)"
    die("No unambiguous archive was found in the SourceForge folder. Listing: " + feed + ". Entries: " + visible)


def git_checkout(url: str, ref: str, dest: Path) -> tuple[bool, str]:
    env = git_environment(url)
    try:
        print("SOURCE INTAKE: checking Git repository refs (45-second limit).", flush=True)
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
            command = ["git", "clone", "--progress", "--depth=1", "--recurse-submodules", "--shallow-submodules", "--single-branch"]
            if ref:
                command += ["--branch", ref]
            command += [url, str(dest)]
            print("SOURCE INTAKE: cloning repository with bounded shallow submodules.", flush=True)
            subprocess.run(command, check=True, timeout=600, env=env)
        revision = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        return True, "git:" + revision
    except subprocess.TimeoutExpired:
        die("The source host timed out while resolving or downloading the repository.")
    except subprocess.CalledProcessError:
        shutil.rmtree(dest, ignore_errors=True)
        return False, ""

def inspect_zip_profile(archive: Path) -> dict:
    """Classify a ZIP by central-directory metadata without unpacking it."""
    result = {"profile": "unknown", "entries": 0, "rom_markers": [], "kernel_source_markers": []}
    if not zipfile.is_zipfile(archive):
        return result
    with zipfile.ZipFile(archive) as z:
        names = [item.filename.replace("\\", "/").lstrip("./").lower() for item in z.infolist()]
    result["entries"] = len(names)
    rom_tokens = ("payload.bin", "meta-inf/com/google/android/update-binary",
                  "meta-inf/com/android/metadata", "system.new.dat", "system.transfer.list",
                  "boot.img", "vendor_boot.img", "init_boot.img", "dtbo.img", "recovery.img")
    source_tokens = ("arch/arm64/configs/", "common/arch/arm64/configs/",
                     "include/linux/", "kernel/makefile", "common/makefile")
    result["rom_markers"] = sorted({token for token in rom_tokens if any(token in name for name in names)})
    result["kernel_source_markers"] = sorted({token for token in source_tokens if any(token in name for name in names)})
    if result["kernel_source_markers"]:
        result["profile"] = "kernel-source-archive"
    elif "payload.bin" in names or len(result["rom_markers"]) >= 2:
        result["profile"] = "android-rom-package"
    return result


def preserve_rom_reference(archive: Path, dest: Path, profile: dict) -> dict:
    """Extract only bounded boot reference images and small ROM metadata."""
    reference = dest / "rom-reference"
    reference.mkdir(parents=True, exist_ok=True)
    extracted = []
    max_image = 300 * 1024 * 1024
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            base = name.rsplit("/", 1)[-1].lower()
            if base in {"boot.img", "vendor_boot.img", "init_boot.img", "dtbo.img", "recovery.img"}:
                if info.file_size <= 0 or info.file_size > max_image:
                    continue
                target = reference / base
                with z.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024*1024)
                extracted.append({"name": base, "bytes": target.stat().st_size, "path": str(target.relative_to(dest))})
            elif base in {"build.prop", "metadata", "payload_properties.txt"} and info.file_size <= 1024*1024:
                target = reference / base
                with z.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=256*1024)
                extracted.append({"name": base, "bytes": target.stat().st_size, "path": str(target.relative_to(dest))})
    result = {
        "profile": "android-rom-package",
        "entries": profile.get("entries", 0),
        "rom_markers": profile.get("rom_markers", []),
        "kernel_source_markers": profile.get("kernel_source_markers", []),
        "extracted_reference_files": extracted,
        "build_state": "needs-matching-kernel-source",
        "message": "This ROM contains compiled boot/kernel images, not a complete Linux kernel source tree. Its boot images are preserved as baseline references. Jarvis will not replace them with an unrelated clean kernel. A matching kernel source tree and configuration are required to add patches and rebuild."
    }
    (reference / "rom-reference-manifest.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def safe_extract(archive: Path, dest: Path) -> str:
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            entries = z.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                die(f"The ZIP contains {len(entries):,} entries; the limit is {MAX_ARCHIVE_ENTRIES:,}.")
            expanded = sum(item.file_size for item in entries)
            if expanded > MAX_EXTRACTED_BYTES:
                die(f"The ZIP expands to {expanded / (1024 ** 3):.1f} GiB; the safety limit is {MAX_EXTRACTED_BYTES / (1024 ** 3):.0f} GiB.")
            for item in entries:
                p = PurePosixPath(item.filename)
                mode = (item.external_attr >> 16) & 0o170000
                if p.is_absolute() or ".." in p.parts or mode == 0o120000:
                    die("The ZIP contains an unsafe path or symbolic link and was not extracted.")
                if item.file_size and item.compress_size and item.file_size / item.compress_size > MAX_COMPRESSION_RATIO:
                    die(f"The ZIP entry {item.filename[:100]!r} exceeds the {MAX_COMPRESSION_RATIO}:1 compression-ratio limit.")
            print(f"SOURCE INTAKE: validated ZIP · {len(entries):,} entries · {expanded / (1024 ** 3):.2f} GiB expanded.", flush=True)
            for index, item in enumerate(entries, 1):
                z.extract(item, dest)
                if index == 1 or index % 1000 == 0 or index == len(entries):
                    print(f"SOURCE EXTRACT: {index:,}/{len(entries):,} ZIP entries.", flush=True)
        return "zip"
    try:
        with tarfile.open(archive, "r:*") as tf:
            members = tf.getmembers()
            if len(members) > MAX_ARCHIVE_ENTRIES:
                die(f"The TAR contains {len(members):,} entries; the limit is {MAX_ARCHIVE_ENTRIES:,}.")
            expanded = sum(item.size for item in members if item.isfile())
            if expanded > MAX_EXTRACTED_BYTES:
                die(f"The TAR expands to {expanded / (1024 ** 3):.1f} GiB; the safety limit is {MAX_EXTRACTED_BYTES / (1024 ** 3):.0f} GiB.")
            archive_size = max(archive.stat().st_size, 1)
            if expanded / archive_size > MAX_COMPRESSION_RATIO:
                die(f"The TAR has an aggregate compression ratio above {MAX_COMPRESSION_RATIO}:1.")
            for item in members:
                p = PurePosixPath(item.name)
                if p.is_absolute() or ".." in p.parts or item.issym() or item.islnk() or item.isdev():
                    die("The TAR contains an unsafe path, link or device entry.")
            print(f"SOURCE INTAKE: validated TAR · {len(members):,} entries · {expanded / (1024 ** 3):.2f} GiB expanded.", flush=True)
            for index, item in enumerate(members, 1):
                tf.extract(item, dest)
                if index == 1 or index % 1000 == 0 or index == len(members):
                    print(f"SOURCE EXTRACT: {index:,}/{len(members):,} TAR entries.", flush=True)
        return "tar"
    except tarfile.ReadError:
        with archive.open("rb") as source:
            prefix = source.read(512).lstrip().lower()
        if prefix.startswith((b"<!doctype html", b"<html", b"<?xml", b"{")):
            die("The host returned a web/login/error page instead of an archive. Jarvis validated the link but did not receive file bytes; use its direct mirror/download URL or upload the archive manually.")
        die("The downloaded bytes are not a supported source archive (ZIP/TAR). The host may have returned an interstitial or an expired download page; check the resolved download URL and try again.")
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
        download_url = resolve_mediafire(normalize_download_url(source_url))
        archive_source = is_archive_url(download_url)
        if archive_source:
            print("SOURCE INTAKE: resolved source is a file archive; skipping Git remote probing.", flush=True)
            ok, revision = False, ""
        else:
            ok, revision = git_checkout(source_url, ref, dest)
        if ok:
            kind, label = "git", "Git repository"
        else:
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True, exist_ok=True)
            if not archive_source:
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
                zip_profile = inspect_zip_profile(archive)
                if zip_profile["profile"] == "android-rom-package" and args.purpose == "kernel":
                    rom_meta = preserve_rom_reference(archive, dest, zip_profile)
                    revision = "rom-reference-sha256:" + sha256_file(archive)
                    kind = "rom-package"
                    label = "Android ROM package (prebuilt baseline reference)"
                    (metadata_path.parent / "rom-reference-manifest.json").write_text(json.dumps(rom_meta, indent=2), encoding="utf-8")
                    print("ROM package recognized. Boot references were preserved; no kernel source was replaced and compilation requires the matching source tree.")
                else:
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
        "source_profile": "android-rom-package" if kind == "rom-package" else ("kernel-source-archive" if kind == "archive" and "zip_profile" in locals() and zip_profile.get("profile") == "kernel-source-archive" else "source"),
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
