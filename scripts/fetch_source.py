#!/usr/bin/env python3
"""Universal source intake for Jarvis: Git repositories and public archives."""
from __future__ import annotations
import argparse, bz2, gzip, hashlib, ipaddress, json, lzma, os, re, shutil, socket, subprocess, sys, tarfile, tempfile, urllib.error, urllib.parse, urllib.request, zipfile, xml.etree.ElementTree as ET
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

def sourceforge_file_candidates(files: list[dict], purpose: str) -> list[dict]:
    archive_ext = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2",
                   ".tar.zst", ".tar.lz4", ".7z", ".rar")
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
    archive_ext = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tar.lz4", ".7z", ".rar")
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
    files, feed = sourceforge_rss_files(url)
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


def looks_like_git_repository(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower().rstrip("/")
    if path.endswith(".git"):
        return True
    if host in {"github.com", "gitlab.com", "android.googlesource.com"}:
        parts = [part for part in path.split("/") if part]
        if host == "github.com" and len(parts) == 2 and not any(part in {"archive", "releases", "raw"} for part in parts):
            return True
        if host == "gitlab.com" and len(parts) >= 2 and not any(part in {"-/archive", "-/raw", "-/releases"} for part in parts):
            return True
        if host == "android.googlesource.com" and len(parts) >= 1:
            return True
    return False


def git_checkout(url: str, ref: str, dest: Path) -> tuple[bool, str]:
    if not looks_like_git_repository(url):
        return False, ""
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
            if base in {"boot.img", "vendor_boot.img", "vendor_kernel_boot.img", "init_boot.img", "dtbo.img", "recovery.img", "vbmeta.img", "vbmeta_system.img", "vbmeta_vendor.img", "payload.bin"}:
                if info.file_size <= 0 or info.file_size > (MAX_BYTES if base == "payload.bin" else max_image):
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


def raw_android_profile(path: Path) -> str:
    """Classify common Android binary inputs from magic bytes, never filename alone."""
    with path.open("rb") as handle:
        head = handle.read(4096)
        handle.seek(1080)
        ext4_magic = handle.read(2)
    if head.startswith(b"ANDROID!"): return "android-boot-image"
    if head.startswith(b"VNDRBOOT"): return "android-vendor-boot-image"
    if head.startswith(b"CrAU"): return "android-ota-payload"
    if head.startswith(bytes([0x3a, 0xff, 0x26, 0xed])): return "android-sparse-image"
    if head.startswith(b"AVB0"): return "android-vbmeta"
    if ext4_magic == bytes([0x53, 0xef]): return "android-ext4-image"
    if head.startswith(bytes([0x7f]) + b"ELF"): return "elf-binary"
    if head.startswith(b"PK" + bytes([0x03, 0x04])): return "zip-container"
    if head.startswith(bytes([0x1f, 0x8b])): return "gzip-stream"
    if head.startswith(bytes([0xfd]) + b"7zXZ" + bytes([0x00])): return "xz-stream"
    if head.startswith(bytes([0x28, 0xb5, 0x2f, 0xfd])): return "zstd-stream"
    if head.startswith(bytes([0x04, 0x22, 0x4d, 0x18])): return "lz4-stream"
    if head.lstrip().lower().startswith((b"<!doctype html", b"<html", b"<head", b"<body")):
        return "html-error-page"
    return "unknown-binary"


def safe_source_name(value: str, fallback: str = "source-input.bin") -> str:
    name = Path(str(value or "")).name
    name = re.sub(r"[^A-Za-z0-9._()+ -]", "_", name).strip(" .")
    return name[:120] or fallback


def copy_raw_input(archive: Path, dest: Path, download_name: str, profile: str) -> str:
    source_dir = dest / "source-input"
    source_dir.mkdir(parents=True, exist_ok=True)
    name = safe_source_name(download_name)
    if profile == "android-boot-image" and not name.lower().endswith(".img"):
        name = "boot.img"
    elif profile == "android-vendor-boot-image" and not name.lower().endswith(".img"):
        name = "vendor_boot.img"
    elif profile == "android-ota-payload" and name.lower() != "payload.bin":
        name = "payload.bin"
    target = source_dir / name
    if target.exists():
        target = source_dir / (target.stem + "-" + sha256_file(archive)[:10] + target.suffix)
    shutil.copy2(archive, target)
    return str(target.relative_to(dest))


def decompress_single_file(archive: Path, dest: Path, download_name: str) -> str:
    """Unwrap a standalone gzip/xz/bzip2 file without confusing compressed TARs."""
    lower = download_name.lower()
    suffixes = ((".img.gz", gzip.open), (".bin.gz", gzip.open), (".gz", gzip.open),
                (".img.xz", lzma.open), (".bin.xz", lzma.open), (".xz", lzma.open),
                (".img.bz2", bz2.open), (".bin.bz2", bz2.open), (".bz2", bz2.open))
    opener = None
    output_name = download_name
    for suffix, candidate in suffixes:
        if lower.endswith(suffix):
            opener = candidate
            output_name = download_name[:-len(suffix)]
            break
    if opener is None:
        return ""
    source_dir = dest / "source-input"
    source_dir.mkdir(parents=True, exist_ok=True)
    target = source_dir / safe_source_name(output_name)
    total = 0
    with opener(archive, "rb") as source, target.open("wb") as output:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                die("The decompressed source file exceeds the 6 GB safety limit.")
            output.write(chunk)
    profile = raw_android_profile(target)
    if profile == "html-error-page":
        target.unlink(missing_ok=True)
        die("The host returned an HTML page instead of the requested file. Check the public download link/permissions.")
    return "android-image" if profile.startswith("android-") else "raw-file"


def extract_7z_archive(archive: Path, dest: Path) -> bool:
    tool = shutil.which("7zz") or shutil.which("7z")
    if not tool:
        return False
    listing = subprocess.run([tool, "l", "-slt", str(archive)], capture_output=True, text=True, timeout=120)
    if listing.returncode:
        return False
    blocks = listing.stdout.split(chr(10) * 2)
    for block in blocks:
        values = {}
        for line in block.splitlines():
            if " = " in line:
                key, value = line.split(" = ", 1)
                values[key.strip()] = value.strip()
        name = values.get("Path", "")
        if not name or name in {str(archive), archive.name}:
            continue
        p = PurePosixPath(name.replace(chr(92), "/"))
        attrs = values.get("Attributes", "")
        if p.is_absolute() or not p.parts or any(x in {"", ".", ".."} for x in p.parts) or "L" in attrs:
            die("The 7z/RAR archive contains an unsafe path or symbolic link; extraction was stopped.")
        if p.parts and ":" in p.parts[0]:
            die("The 7z/RAR archive contains a drive-qualified path; extraction was stopped.")
    result = subprocess.run([tool, "x", "-y", "-o" + str(dest), str(archive)],
                            capture_output=True, text=True, timeout=900)
    if result.returncode:
        die("The 7z/RAR archive could not be extracted: " + (result.stdout + result.stderr)[-1200:])
    return True


def extract_compressed_tar(archive: Path, dest: Path, download_name: str) -> bool:
    lower = download_name.lower()
    if lower.endswith(".tar.zst"):
        tool = shutil.which("zstd")
        command = [tool, "-d", "-q", "-f", "-o"] if tool else []
    elif lower.endswith(".tar.lz4"):
        tool = shutil.which("lz4")
        command = [tool, "-d", "-q", "-f"] if tool else []
    else:
        return False
    if not tool:
        die("This compressed TAR requires the zstd/lz4 utility, which is not installed on the runner.")
    fd, temp_name = tempfile.mkstemp(prefix="jarvis-decompressed-", suffix=".tar")
    os.close(fd)
    temporary = Path(temp_name)
    try:
        if lower.endswith(".tar.zst"):
            result = subprocess.run(command + [str(temporary), str(archive)], capture_output=True, text=True, timeout=900)
        else:
            result = subprocess.run(command + [str(archive), str(temporary)], capture_output=True, text=True, timeout=900)
        if result.returncode:
            die("Could not decompress the TAR container: " + (result.stdout + result.stderr)[-1000:])
        if temporary.stat().st_size > MAX_BYTES:
            die("The decompressed TAR exceeds the 6 GB extraction limit.")
        if safe_extract(temporary, dest, "source.tar") != "tar":
            die("The compressed TAR did not contain a valid TAR archive.")
        return True
    finally:
        temporary.unlink(missing_ok=True)


def decompress_single_file(archive: Path, dest: Path, download_name: str) -> str:
    """Unwrap standalone image files compressed with gzip/xz/bzip2/zstd/lz4."""
    lower = download_name.lower()
    suffixes = ((".img.gz", gzip.open), (".bin.gz", gzip.open), (".payload.gz", gzip.open), (".gz", gzip.open),
                (".img.xz", lzma.open), (".bin.xz", lzma.open), (".payload.xz", lzma.open), (".xz", lzma.open),
                (".img.bz2", bz2.open), (".bin.bz2", bz2.open), (".bz2", bz2.open))
    opener = None
    output_name = download_name
    for suffix, candidate in suffixes:
        if lower.endswith(suffix):
            opener = candidate
            output_name = download_name[:-len(suffix)]
            break
    source_dir = dest / "source-input"
    source_dir.mkdir(parents=True, exist_ok=True)
    target = source_dir / safe_source_name(output_name)
    if opener is not None:
        total = 0
        with opener(archive, "rb") as source, target.open("wb") as output:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    die("The decompressed source file exceeds the 6 GB safety limit.")
                output.write(chunk)
    elif lower.endswith((".img.zst", ".bin.zst", ".payload.zst", ".zst",
                         ".img.lz4", ".bin.lz4", ".payload.lz4", ".lz4")):
        is_zstd = lower.endswith(".zst")
        tool = shutil.which("zstd" if is_zstd else "lz4")
        if not tool:
            die("This compressed image requires the " + ("zstd" if is_zstd else "lz4") + " utility.")
        suffix = ".zst" if is_zstd else ".lz4"
        target = source_dir / safe_source_name(download_name[:-len(suffix)])
        command = ([tool, "-d", "-q", "-f", "-o", str(target), str(archive)] if is_zstd
                   else [tool, "-d", "-q", "-f", str(archive), str(target)])
        result = subprocess.run(command, capture_output=True, text=True, timeout=900)
        if result.returncode:
            die("Could not decompress the uploaded image: " + (result.stdout + result.stderr)[-900:])
        if target.stat().st_size > MAX_BYTES:
            target.unlink(missing_ok=True)
            die("The decompressed image exceeds the 6 GB intake limit.")
    else:
        return ""
    profile = raw_android_profile(target)
    if profile == "html-error-page":
        target.unlink(missing_ok=True)
        die("The host returned an HTML page instead of the requested file. Check the public download link/permissions.")
    return "android-image" if profile.startswith("android-") else "raw-file"


def extract_7z_archive(archive: Path, dest: Path) -> bool:
    tool = shutil.which("7zz") or shutil.which("7z")
    if not tool:
        return False
    listing = subprocess.run([tool, "l", "-slt", str(archive)], capture_output=True, text=True, timeout=120)
    if listing.returncode:
        return False
    blocks = listing.stdout.split(chr(10) * 2)
    for block in blocks:
        values = {}
        for line in block.splitlines():
            if " = " in line:
                key, value = line.split(" = ", 1)
                values[key.strip()] = value.strip()
        name = values.get("Path", "")
        if not name or name in {str(archive), archive.name}:
            continue
        p = PurePosixPath(name.replace(chr(92), "/"))
        attrs = values.get("Attributes", "")
        if p.is_absolute() or not p.parts or any(x in {"", ".", ".."} for x in p.parts) or "L" in attrs:
            die("The 7z/RAR archive contains an unsafe path or symbolic link; extraction was stopped.")
        if p.parts and ":" in p.parts[0]:
            die("The 7z/RAR archive contains a drive-qualified path; extraction was stopped.")
    result = subprocess.run([tool, "x", "-y", "-o" + str(dest), str(archive)],
                            capture_output=True, text=True, timeout=900)
    if result.returncode:
        die("The 7z/RAR archive could not be extracted: " + (result.stdout + result.stderr)[-1200:])
    return True


def safe_extract(archive: Path, dest: Path, download_name: str = "") -> str:
    dest.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            if len(infos) > 100000:
                die("The ZIP contains too many entries to inspect safely.")
            if sum(item.file_size for item in infos) > 12 * 1024 * 1024 * 1024:
                die("The ZIP expands beyond the 12 GB extraction safety limit.")
            for item in infos:
                p = PurePosixPath(item.filename.replace(chr(92), "/"))
                mode = (item.external_attr >> 16) & 0o170000
                if p.is_absolute() or ".." in p.parts or mode == 0o120000 or (p.parts and ":" in p.parts[0]):
                    die("The ZIP contains an unsafe path or symbolic link and was not extracted.")
            z.extractall(dest)
        return "zip"
    try:
        with tarfile.open(archive, "r:*") as tf:
            members = tf.getmembers()
            if len(members) > 100000 or sum(max(0, item.size) for item in members) > 12 * 1024 * 1024 * 1024:
                die("The TAR exceeds the entry-count or expanded-size safety limit.")
            for item in members:
                p = PurePosixPath(item.name.replace(chr(92), "/"))
                if p.is_absolute() or ".." in p.parts or item.issym() or item.islnk() or item.isdev() or (p.parts and ":" in p.parts[0]):
                    die("The TAR contains an unsafe path, link or device entry.")
            tf.extractall(dest, members=members)
        return "tar"
    except tarfile.ReadError:
        pass

    if download_name.lower().endswith((".tar.zst", ".tar.lz4")):
        extract_compressed_tar(archive, dest, download_name)
        return "tar"
    if download_name.lower().endswith((".7z", ".rar")) and extract_7z_archive(archive, dest):
        return "7z-or-rar"
    profile = raw_android_profile(archive)
    if profile == "html-error-page":
        with archive.open("rb") as handle:
            excerpt = handle.read(350).decode("utf-8", "replace")
        excerpt = excerpt.replace("<", " ").replace(">", " ")
        excerpt = " ".join(excerpt.split())[:220]
        die("The download host returned HTML instead of a file (likely a landing page, permission screen or anti-bot response). " + excerpt)
    compressed_kind = decompress_single_file(archive, dest, download_name)
    if compressed_kind:
        return compressed_kind
    copy_raw_input(archive, dest, download_name, profile)
    return "android-image" if profile.startswith("android-") else "raw-file"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def redact_source_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(str(value or ""))
    path = parsed.path
    if "/api/cloud-builder/source/" in path:
        path = "/api/cloud-builder/source/[temporary-upload]"
    query = "[redacted]" if parsed.query else ""
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, query, ""))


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
            profile = raw_android_profile(temp_file)
            if profile == "html-error-page":
                with temp_file.open("rb") as handle:
                    excerpt = " ".join(handle.read(350).decode("utf-8", "replace").replace("<", " ").replace(">", " ").split())[:220]
                die("The host returned an HTML landing/error page instead of the requested file. " + excerpt)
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
                zip_profile = inspect_zip_profile(archive)
                if zip_profile["profile"] == "android-rom-package" and args.purpose == "kernel":
                    rom_meta = preserve_rom_reference(archive, dest, zip_profile)
                    revision = "rom-reference-sha256:" + sha256_file(archive)
                    kind = "rom-package"
                    label = "Android ROM package (prebuilt baseline reference)"
                    (metadata_path.parent / "rom-reference-manifest.json").write_text(json.dumps(rom_meta, indent=2), encoding="utf-8")
                    print("ROM package recognized. Boot references were preserved; no kernel source was replaced and compilation requires the matching source tree.")
                else:
                    archive_type = safe_extract(archive, dest, label)
                    revision = archive_type + "-sha256:" + sha256_file(archive)
                    kind = archive_type if archive_type in {"raw-file", "android-image"} else "archive"
                    if kind == "android-image":
                        label = "Android image or OTA payload (baseline reference)"
                    elif kind == "raw-file":
                        label = "Single file preserved for source/image inspection"
                if ref:
                    print("NOTE: source_ref is ignored for archive downloads; archives do not contain a selected Git branch or commit.")
            finally:
                archive.unlink(missing_ok=True)
    data = {
        "source_kind": kind,
        "source_label": label,
        "source_profile": "android-rom-package" if kind == "rom-package" else ("android-image" if kind == "android-image" else ("kernel-source-archive" if kind == "archive" and "zip_profile" in locals() and zip_profile.get("profile") == "kernel-source-archive" else ("single-file" if kind == "raw-file" else "source"))),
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
