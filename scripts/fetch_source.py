#!/usr/bin/env python3
"""Universal source intake for Jarvis: Git repositories and public archives."""
from __future__ import annotations
import argparse, http.client, time, bz2, gzip, hashlib, ipaddress, json, lzma, os, re, shutil, socket, struct, subprocess, sys, tarfile, tempfile, urllib.error, urllib.parse, urllib.request, zipfile, xml.etree.ElementTree as ET
from html.parser import HTMLParser
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath

MAX_BYTES = 6 * 1024 * 1024 * 1024
MAX_EXTRACTED_BYTES = 24 * 1024 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 250_000
MAX_COMPRESSION_RATIO = 500
DOWNLOAD_TIMEOUT = 240
DOWNLOAD_RETRIES = 8
DEFAULT_SOURCE_INTAKE_TIMEOUT_SECONDS = 90 * 60
DEFAULT_SOURCE_STALL_TIMEOUT_SECONDS = 180
SOURCE_INTAKE_STARTED_AT: float | None = None
SOURCE_INTAKE_DEADLINE_AT: float | None = None
SOURCE_STALL_TIMEOUT_SECONDS = DEFAULT_SOURCE_STALL_TIMEOUT_SECONDS
SOURCEFORGE_RELEASE_SELECTION: dict = {}
UA = "Jarvis-Universal-Builder/1.1"

def die(message: str) -> None:
    print("SOURCE ERROR: " + message, file=sys.stderr)
    raise SystemExit(2)


def source_elapsed(now: float | None = None) -> float:
    if SOURCE_INTAKE_STARTED_AT is None:
        return 0.0
    current = time.monotonic() if now is None else now
    return max(0.0, current - SOURCE_INTAKE_STARTED_AT)


def source_deadline_remaining(stage: str) -> float | None:
    if SOURCE_INTAKE_DEADLINE_AT is None:
        return None
    remaining = SOURCE_INTAKE_DEADLINE_AT - time.monotonic()
    if remaining <= 0:
        die(
            f"Overall source-intake deadline exceeded during {stage} after "
            f"{source_elapsed():.0f}s. Check the source host, network and selected archive, "
            "then retry with a fresh source link."
        )
    return remaining


def source_http_timeout(requested: float, stage: str) -> float:
    limits = [float(requested), float(SOURCE_STALL_TIMEOUT_SECONDS)]
    remaining = source_deadline_remaining(stage)
    if remaining is not None:
        limits.append(remaining)
    return max(1.0, min(limits))


def source_subprocess_timeout(requested: float, stage: str) -> float:
    remaining = source_deadline_remaining(stage)
    return max(1.0, min(float(requested), remaining)) if remaining is not None else float(requested)


def source_sleep(seconds: float, stage: str) -> None:
    remaining = source_deadline_remaining(stage)
    delay = max(0.0, float(seconds))
    if remaining is not None:
        delay = min(delay, remaining)
    if delay:
        time.sleep(delay)
    source_deadline_remaining(stage)


def ensure_source_stall(
    last_progress_at: float,
    stage: str,
    host: str,
    bytes_received: int,
    now: float | None = None,
) -> None:
    current = time.monotonic() if now is None else now
    stalled_for = max(0.0, current - last_progress_at)
    if stalled_for >= SOURCE_STALL_TIMEOUT_SECONDS:
        die(
            f"{stage} stalled: no bytes received for {stalled_for:.0f}s from {host or 'unknown host'}; "
            f"{bytes_received:,} bytes received after {source_elapsed(current):.0f}s total. "
            "Check the source link or mirror and retry."
        )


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

def read_bounded_response(response, max_bytes: int, stage: str, initial_data: bytes = b"") -> bytes:
    """Read a small response body in progress-aware chunks under the same deadline."""
    data = bytearray(initial_data)
    if len(data) > max_bytes:
        die(f"{stage} exceeded its {max_bytes:,}-byte safety limit.")
    reader = getattr(response, "read1", None) or response.read
    while len(data) <= max_bytes:
        source_deadline_remaining(stage)
        block = reader(min(64 * 1024, max_bytes + 1 - len(data)))
        source_deadline_remaining(stage)
        if not block:
            break
        data.extend(block)
        if len(data) > max_bytes:
            die(f"{stage} exceeded its {max_bytes:,}-byte safety limit.")
    return bytes(data)


def report_extraction_progress(stage: str, entries_done: int, entries_total: int, bytes_done: int, bytes_total: int, last_report_at: float) -> float:
    now = time.monotonic()
    if now - last_report_at >= 3 or entries_done >= entries_total:
        byte_label = f"{bytes_done:,}/{bytes_total:,} bytes" if bytes_total else f"{bytes_done:,} bytes"
        print(
            f"SOURCE EXTRACTION: {stage} · {entries_done}/{entries_total} entries · {byte_label} · "
            f"{source_elapsed(now):.0f}s total elapsed.",
            flush=True,
        )
        return now
    return last_report_at


def open_url(url: str, timeout: int = DOWNLOAD_TIMEOUT, extra_headers: dict[str, str] | None = None):
    host = urllib.parse.urlsplit(url).hostname or ""
    effective_timeout = source_http_timeout(timeout, "connection to " + host)
    check_public_url(url)
    opener = urllib.request.build_opener(SafeRedirect())
    headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        **request_headers(host),
        **(extra_headers or {}),
    }
    request = urllib.request.Request(url, headers=headers)
    return opener.open(request, timeout=effective_timeout)


def stream_to_file(response, target: Path, initial_data: bytes = b"") -> str:
    """Stream an HTTP response with bounded retries, progress and byte-range resume.

    A retry is accepted only when the server confirms the exact requested
    Content-Range. Each socket read is stall-bounded and the whole source intake
    shares one finite monotonic deadline.
    """
    download_url = response.geturl()
    host = urllib.parse.urlsplit(download_url).hostname or "unknown host"
    target.parent.mkdir(parents=True, exist_ok=True)
    expected_total = None
    filename = response.headers.get_filename() or Path(
        urllib.parse.urlsplit(download_url).path
    ).name or "downloaded-source"

    if initial_data:
        if len(initial_data) > MAX_BYTES:
            die("The downloaded content exceeds the remote builder's 6 GB intake limit.")
        target.write_bytes(initial_data)
    elif not target.exists():
        target.touch()

    active = response
    preserve_initial_prefix = bool(initial_data)
    attempts = 0
    transfer_started = time.monotonic()
    last_progress_at = transfer_started
    last_report_at = transfer_started
    initial_size = target.stat().st_size if target.exists() else 0
    last_report_size = initial_size
    print(
        "SOURCE INTAKE: downloading from " + host + " · "
        + (f"{expected_total:,} bytes expected" if expected_total else "total size unknown")
        + f" · stall limit {SOURCE_STALL_TIMEOUT_SECONDS}s.",
        flush=True,
    )

    while True:
        source_deadline_remaining("archive download")
        offset = target.stat().st_size if target.exists() else 0
        try:
            if active is None:
                range_headers = {"Range": f"bytes={offset}-"} if offset else {}
                active = open_url(download_url, timeout=DOWNLOAD_TIMEOUT, extra_headers=range_headers)

            status = int(getattr(active, "status", None) or active.getcode() or 200)
            content_length_text = active.headers.get("Content-Length", "")
            content_length = int(content_length_text) if str(content_length_text).isdigit() else None

            if status == 206:
                content_range = active.headers.get("Content-Range", "")
                match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range.strip(), re.I)
                if not match or int(match.group(1)) != offset or int(match.group(2)) < offset:
                    active.close()
                    active = None
                    target.write_bytes(b"")
                    expected_total = None
                    preserve_initial_prefix = False
                    raise ConnectionError("server returned an invalid Content-Range; restarting from byte zero")
                range_total = None if match.group(3) == "*" else int(match.group(3))
                if range_total is not None:
                    if range_total > MAX_BYTES:
                        die("The source archive exceeds the remote builder's 6 GB intake limit.")
                    if expected_total is not None and expected_total != range_total:
                        active.close()
                        active = None
                        target.write_bytes(b"")
                        expected_total = None
                        preserve_initial_prefix = False
                        raise ConnectionError("download mirror changed the asset size; restarting safely")
                    expected_total = range_total
            elif status == 200:
                if offset and not preserve_initial_prefix:
                    target.write_bytes(b"")
                    offset = 0
                    expected_total = None
                if content_length is not None:
                    if content_length > MAX_BYTES:
                        die("The source archive exceeds the remote builder's 6 GB intake limit.")
                    if expected_total is not None and expected_total != content_length:
                        expected_total = None
                    expected_total = content_length
            else:
                raise ConnectionError(f"unexpected download HTTP status {status}")

            if expected_total is not None and expected_total > MAX_BYTES:
                die("The source archive exceeds the remote builder's 6 GB intake limit.")

            expected_body_bytes = content_length
            if preserve_initial_prefix and status == 200 and content_length is not None:
                if len(initial_data) > content_length:
                    die("The download response length is smaller than its inspected prefix.")
                expected_body_bytes = content_length - len(initial_data)

            received = 0
            with target.open("ab" if offset else "wb") as output:
                while True:
                    source_deadline_remaining("archive download")
                    try:
                        reader = getattr(active, "read1", None) or active.read
                        block = reader(64 * 1024)
                    except http.client.IncompleteRead as exc:
                        if exc.partial:
                            received += len(exc.partial)
                            if offset + received > MAX_BYTES:
                                die("The source archive exceeds the remote builder's 6 GB intake limit.")
                            output.write(exc.partial)
                            output.flush()
                            last_progress_at = time.monotonic()
                        raise ConnectionError("server closed the response before the declared body was complete") from exc
                    source_deadline_remaining("archive download")
                    if not block:
                        break
                    received += len(block)
                    if offset + received > MAX_BYTES:
                        die("The source archive exceeds the remote builder's 6 GB intake limit.")
                    output.write(block)
                    output.flush()
                    now = time.monotonic()
                    last_progress_at = now
                    current_size = offset + received
                    if now - last_report_at >= 5:
                        elapsed = max(now - transfer_started, 0.001)
                        delta_seconds = max(now - last_report_at, 0.001)
                        speed = (current_size - last_report_size) / delta_seconds / (1024 * 1024)
                        average = max(current_size - initial_size, 0) / elapsed / (1024 * 1024)
                        if expected_total:
                            percent = f"{min(100.0, current_size / expected_total * 100):.1f}%"
                        else:
                            percent = "total size unknown"
                        print(
                            f"SOURCE PROGRESS: {current_size:,} bytes · {percent} · "
                            f"{speed:.2f} MiB/s recent · {average:.2f} MiB/s average · "
                            f"{elapsed:.0f}s elapsed · last progress 0s ago.",
                            flush=True,
                        )
                        last_report_at = now
                        last_report_size = current_size

            source_deadline_remaining("archive verification")
            if expected_body_bytes is not None and received != expected_body_bytes:
                raise ConnectionError(
                    f"incomplete response body ({received} of {expected_body_bytes} bytes received)"
                )

            actual_size = target.stat().st_size
            if expected_total is not None and actual_size != expected_total:
                raise ConnectionError(
                    f"incomplete download ({actual_size} of {expected_total} bytes received)"
                )
            if actual_size < 100:
                die("The downloaded content is empty or too small to be a source archive.")
            elapsed = max(time.monotonic() - transfer_started, 0.001)
            average = max(actual_size - initial_size, 0) / elapsed / (1024 * 1024)
            print(
                f"SOURCE COMPLETE: {actual_size:,} bytes received from {host} in {elapsed:.1f}s "
                f"· {average:.2f} MiB/s average."
                + (f" Expected {expected_total:,} bytes." if expected_total is not None else " Total size was unknown."),
                flush=True,
            )
            return filename

        except urllib.error.HTTPError as exc:
            try:
                exc.close()
            except Exception:
                pass
            range_total = None
            content_range = exc.headers.get("Content-Range", "") if exc.headers else ""
            match = re.fullmatch(r"bytes\s+\*/(\d+)", content_range.strip(), re.I)
            if match:
                range_total = int(match.group(1))
            if exc.code == 416 and offset >= 100 and (
                (expected_total is not None and offset == expected_total) or
                (range_total is not None and offset == range_total)
            ):
                return filename
            if exc.code not in {408, 425, 429, 500, 502, 503, 504} and exc.code != 416:
                die(f"The download server returned HTTP {exc.code}.")
            if exc.code == 416 and offset:
                target.write_bytes(b"")
                expected_total = None
                preserve_initial_prefix = False
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError,
                http.client.HTTPException, ConnectionError) as exc:
            now = time.monotonic()
            current_size = target.stat().st_size if target.exists() else 0
            ensure_source_stall(last_progress_at, "Download", host, current_size, now=now)
            source_deadline_remaining("download retry")
            if active is not None:
                try:
                    active.close()
                except Exception:
                    pass
            active = None
            preserve_initial_prefix = False
            retained = current_size
            if retained > MAX_BYTES:
                die("The source archive exceeds the remote builder's 6 GB intake limit.")
            if expected_total is not None and retained > expected_total:
                target.write_bytes(b"")
                retained = 0
                expected_total = None

            attempts += 1
            if attempts > DOWNLOAD_RETRIES:
                die(
                    f"Download interrupted after {DOWNLOAD_RETRIES} resume attempts; "
                    f"{retained / (1024 * 1024):.1f} MiB were retained from {host} after "
                    f"{source_elapsed(now):.0f}s. Last error: {exc}"
                )
            print(
                f"Download interrupted ({exc}); retaining {retained / (1024 * 1024):.1f} MiB "
                f"from {host}; retrying with HTTP Range ({attempts}/{DOWNLOAD_RETRIES}).",
                flush=True,
            )
            source_sleep(min(2 * attempts, 10), "download retry")
        finally:
            preserve_initial_prefix = False


def download_url_to_file(url: str, target: Path) -> str:
    """Open a public URL with bounded retries, then stream it resumably."""
    last_error = None
    for attempt in range(DOWNLOAD_RETRIES + 1):
        try:
            with open_url(url, timeout=DOWNLOAD_TIMEOUT) as response:
                return stream_to_file(response, target)
        except urllib.error.HTTPError as exc:
            if exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                die(f"The download server returned HTTP {exc.code}.")
            last_error = exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError,
                http.client.HTTPException) as exc:
            last_error = exc
        if attempt >= DOWNLOAD_RETRIES:
            die(f"Could not connect to the download host after {DOWNLOAD_RETRIES} retries: {last_error}")
        print(f"Download connection failed ({last_error}); retrying ({attempt + 1}/{DOWNLOAD_RETRIES}).", flush=True)
        source_sleep(min(2 * (attempt + 1), 10), "download connection retry")
    die("Download failed unexpectedly.")


def download_public_asset(url: str, target: Path, purpose: str) -> str:
    """Resolve a public page once, then download its final asset exactly once."""
    download_url = resolve_mediafire(normalize_download_url(url))
    host = (urllib.parse.urlsplit(download_url).hostname or "").lower()
    if "drive.google.com" in host:
        return google_drive_download(download_url, target)

    resolved_url = resolve_public_download_page(download_url, purpose)
    if resolved_url != download_url:
        print("Public page resolved to a direct asset URL; downloading that asset once.")
    return download_url_to_file(resolved_url, target)

def google_drive_download(url: str, target: Path) -> str:
    with open_url(url) as response:
        data = read_bounded_response(response, 3 * 1024 * 1024, "Google Drive download page")
        final_url = response.geturl()
        if "text/html" not in response.headers.get("Content-Type", "").lower():
            stream_to_file(response, target, initial_data=data)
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
    return download_url_to_file(next_url, target)

def resolve_mediafire(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if "mediafire.com" not in host:
        return url
    with open_url(url) as response:
        html = read_bounded_response(response, 4 * 1024 * 1024, "MediaFire download page").decode("utf-8", "ignore")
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


def sourceforge_rss_files(url: str, include_assets: bool = False) -> tuple[list[dict], str]:
    parsed_url = urllib.parse.urlsplit(url)
    match = re.match(r"^/projects/([^/]+)/files(?:/(.*))?/?$", urllib.parse.unquote(parsed_url.path))
    if not match:
        die("The SourceForge URL is not a recognizable project file/folder link.")
    project = match.group(1)
    folder = "/" + (match.group(2) or "").strip("/")
    feed_url = "https://sourceforge.net/projects/" + project + "/rss?path=" + urllib.parse.quote(folder, safe="/")
    try:
        with open_url(feed_url, timeout=60) as response:
            data = read_bounded_response(response, 8 * 1024 * 1024, "SourceForge folder listing")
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
    reference_ext = archive_ext + (".img", ".img.xz", ".img.gz", ".img.lz4", ".sha256", ".sha256sum", ".txt")
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1].lower() != "item":
            continue
        fields = {}
        for child in item:
            key = child.tag.rsplit("}", 1)[-1].lower()
            if key in {"title", "link", "guid", "pubdate", "date"}:
                fields[key] = (child.text or "").strip()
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
        name = remote_path.rstrip("/").rsplit("/", 1)[-1]
        if not name:
            name = fields.get("title", "").strip()
        suffixes = reference_ext if include_assets else archive_ext
        if not name.lower().endswith(suffixes):
            continue
        if (name, remote_path) in seen:
            continue
        seen.add((name, remote_path))
        download_path = remote_path.rstrip("/") + "/download"
        download_url = urllib.parse.urlunsplit((remote.scheme, remote.netloc, download_path, "", ""))
        files.append({
            "name": name,
            "url": download_url,
            "path": remote_path,
            "text": fields.get("title", ""),
            "pub_date": fields.get("pubdate", "") or fields.get("date", ""),
        })
    return files, feed_url


def _release_sort_date(value: str) -> float:
    if not value:
        return 0.0
    try:
        parsed = parsedate_to_datetime(value)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _release_version_key(value: str) -> tuple[int, ...]:
    parts = tuple(int(part) for part in value.split("."))
    while len(parts) > 1 and parts[-1] == 0:
        parts = parts[:-1]
    return parts


def resolve_latest_zeroone_release(files: list[dict], requested_path: str, provider: str = "SourceForge") -> dict:
    """Pick the newest ZeroOne Onyx ROM release across version/date folders.

    Selection order is ROM version, embedded build date, then SourceForge RSS
    publication time. Equal top-ranked builds are rejected rather than guessed.
    """
    global SOURCEFORGE_RELEASE_SELECTION
    SOURCEFORGE_RELEASE_SELECTION = {}

    normalized_root = urllib.parse.unquote(requested_path).rstrip("/")
    package_re = re.compile(
        r"^ZeroOne[-_]v(?P<version>\d+(?:\.\d+)*)[-_](?P<date>20\d{6})"
        r"[-_]onyx[-_]official(?:[-_](?P<build>[a-z0-9]+))?\.zip$",
        re.I,
    )
    candidates = []
    for item in files:
        match = package_re.fullmatch(item["name"])
        if not match:
            continue
        item_path = str(item.get("path", ""))
        if not item_path.startswith(normalized_root + "/"):
            continue
        version = match.group("version")
        build_date = match.group("date")
        candidates.append({
            **item,
            "version": version,
            "version_key": _release_version_key(version),
            "build_date": build_date,
            "build_id": match.group("build") or "",
            "published_at": _release_sort_date(item.get("pub_date", "")),
        })

    if not candidates:
        die(
            "No dated official ZeroOne Onyx ROM package was found under the selected release track. "
            "Use the stable SourceForge family folder (ending in /onyx/ZeroOne/), not a one-off download URL."
        )

    candidates.sort(
        key=lambda item: (
            item["version_key"],
            item["build_date"],
            item["published_at"],
            item["name"].lower(),
        ),
        reverse=True,
    )
    best = candidates[0]
    best_rank = (best["version_key"], best["build_date"], best["published_at"])
    tied = [
        item for item in candidates
        if (item["version_key"], item["build_date"], item["published_at"]) == best_rank
    ]
    if len(tied) > 1:
        die(
            "The newest ZeroOne release has multiple equally ranked packages. "
            "Jarvis will not guess between builds: " + ", ".join(item["name"] for item in tied[:8])
        )

    selected_folder = best["path"].rsplit("/", 1)[0]
    assets = []
    unresolved = []
    for role in ("boot", "init_boot"):
        role_re = re.compile(r"^" + re.escape(role) + r"(?:[-_].*)?\.img$", re.I)
        role_items = [
            item for item in files
            if item.get("path", "").rsplit("/", 1)[0] == selected_folder
            and role_re.fullmatch(item["name"])
        ]
        dated = [
            item for item in role_items
            if best["build_date"] in item["name"]
        ]
        choices = dated if dated else role_items
        # A release may also ship patched variants (for example
        # init_boot-ksun-v3.4.2-<date>.img). The plainly named image is the
        # stock one; a kernel with built-in root must be paired with that.
        stock_re = re.compile(re.escape(role) + r"(?:[-_]" + best["build_date"] + r")?\.img", re.I)
        stock = [item for item in choices if stock_re.fullmatch(item["name"])]
        if len(stock) == 1:
            choices = stock
        if len(choices) == 1:
            chosen = dict(choices[0])
            chosen["role"] = role
            assets.append(chosen)
        elif len(choices) > 1:
            unresolved.append({"role": role, "candidates": [item["name"] for item in choices]})

    if unresolved:
        details = "; ".join(
            item["role"] + ": " + ", ".join(item["candidates"])
            for item in unresolved
        )
        die("The selected ZeroOne ROM has ambiguous matching boot images; no image was guessed: " + details)

    SOURCEFORGE_RELEASE_SELECTION = {
        "provider": provider,
        "rom_family": "ZeroOne",
        "device": "onyx",
        "rom_version": "v" + best["version"],
        "build_date": best["build_date"],
        "build_id": best["build_id"],
        "package_name": best["name"],
        "package_path": best["path"],
        "package_url": best["url"],
        "matching_reference_assets": [
            {"role": item["role"], "name": item["name"], "path": item["path"], "url": item["url"]}
            for item in assets
        ],
        "selection_policy": "highest ROM version, then newest dated build, then newest SourceForge publication; sibling images must come from the exact package folder",
    }
    return SOURCEFORGE_RELEASE_SELECTION

def sourceforge_rom_candidates(files: list[dict]) -> list[dict]:
    markers = ("derpfest", "evolution", "lineage", "crdroid", "pixelos", "rom", "aosp", "resurrection")
    return [item for item in files if item["name"].lower().endswith(".zip")
            and any(marker in item["name"].lower() for marker in markers)]


def resolve_sourceforge_folder(url: str, purpose: str = "auto", max_depth: int = 2) -> str:
    """Resolve a SourceForge folder without pinning a dated ROM build."""
    u = urllib.parse.urlsplit(url)
    if (u.hostname or "").lower() != "sourceforge.net":
        return url
    path = urllib.parse.unquote(u.path)
    if not re.match(r"^/projects/[^/]+/files/", path) or path.endswith("/download"):
        return url
    if Path(path.rstrip("/")).suffix:
        return url

    is_zeroone_track = bool(
        purpose == "kernel"
        and re.search(r"/onyx/ZeroOne(?:/\d+)?/?$", path, re.I)
    )
    if is_zeroone_track:
        files, feed = sourceforge_rss_files(url, include_assets=True)
        selection = resolve_latest_zeroone_release(files, path.rstrip("/"))
        print(
            "SourceForge moving release track selected "
            + selection["rom_version"] + " build " + selection["build_date"]
            + ": " + selection["package_name"]
        )
        if selection["matching_reference_assets"]:
            print(
                "Matching same-folder reference images: "
                + ", ".join(item["name"] for item in selection["matching_reference_assets"])
            )
        else:
            print("No same-folder boot/init_boot files were listed; ROM-contained payload evidence will be inspected.")
        return selection["package_url"]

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

def git_checkout(url: str, ref: str, dest: Path) -> tuple[bool, str]:
    env = git_environment(url)
    try:
        source_deadline_remaining("Git remote probe")
        probe = subprocess.run(
            ["git", "ls-remote", "--symref", url, "HEAD"],
            capture_output=True, text=True,
            timeout=source_subprocess_timeout(45, "Git remote probe"), env=env
        )
        if probe.returncode != 0 or not probe.stdout.strip():
            return False, ""
        if ref and re.fullmatch(r"[0-9a-fA-F]{40,64}", ref):
            subprocess.run(["git", "init", str(dest)], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(dest), "remote", "add", "origin", url], check=True, capture_output=True, text=True)
            source_deadline_remaining("Git pinned commit fetch")
            subprocess.run(
                ["git", "-C", str(dest), "fetch", "--progress", "--depth=1", "origin", ref],
                check=True, timeout=source_subprocess_timeout(360, "Git pinned commit fetch"), env=env
            )
            subprocess.run(["git", "-C", str(dest), "checkout", "--detach", "FETCH_HEAD"], check=True, capture_output=True, text=True)
            source_deadline_remaining("Git submodule update")
            subprocess.run(
                ["git", "-C", str(dest), "submodule", "update", "--progress", "--init", "--depth=1"],
                check=False, timeout=source_subprocess_timeout(360, "Git submodule update"), env=env
            )
        else:
            command = ["git", "clone", "--progress", "--depth=1", "--recurse-submodules", "--shallow-submodules", "--single-branch"]
            if ref:
                command += ["--branch", ref]
            command += [url, str(dest)]
            source_deadline_remaining("Git clone")
            subprocess.run(
                command, check=True, timeout=source_subprocess_timeout(600, "Git clone"), env=env
            )
        source_deadline_remaining("Git revision capture")
        revision = subprocess.run(
            ["git", "-C", str(dest), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
            timeout=source_subprocess_timeout(30, "Git revision capture")
        ).stdout.strip()
        # Preserve the exact source revision for Kbuild's setlocalversion after
        # Git metadata is omitted from the inter-job source snapshot.
        if re.fullmatch(r"[0-9a-fA-F]{40,64}", revision):
            (dest / ".scmversion").write_text("-g" + revision[:12] + "\n", encoding="utf-8")
        return True, "git:" + revision
    except subprocess.TimeoutExpired as exc:
        host = urllib.parse.urlsplit(url).hostname or "unknown host"
        die(
            "Git source intake exceeded its operation or overall deadline for " + host
            + " after " + f"{source_elapsed():.0f}s"
            + ". Check repository availability and retry."
        )
    except subprocess.CalledProcessError:
        shutil.rmtree(dest, ignore_errors=True)
        return False, ""

def _rom_archive_names(archive: Path) -> tuple[list[dict], str]:
    """List archive members without extracting the package."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            return ([{"name":i.filename,"size":i.file_size,"type":"file",
                      "mode":(i.external_attr >> 16) & 0o170000} for i in z.infolist()], "zip")
    try:
        with tarfile.open(archive,"r:*") as tf:
            items=[]
            for m in tf.getmembers():
                items.append({"name":m.name,"size":m.size,
                              "type":"file" if m.isfile() else "dir" if m.isdir() else "other",
                              "mode":m.mode})
            return items,"tar"
    except (tarfile.ReadError,OSError,EOFError):
        pass
    tool=shutil.which("7z") or shutil.which("7zz")
    if tool:
        listing=subprocess.run([tool,"l","-slt",str(archive)],capture_output=True,text=True,timeout=120)
        if listing.returncode==0:
            items=[]
            current={}
            for line in listing.stdout.splitlines():
                if not line.strip():
                    if current.get("Path"): items.append(current)
                    current={}
                    continue
                if " = " in line:
                    key,value=line.split(" = ",1)
                    if key in {"Path","Size","Folder","Attributes"}: current[key]=value
            if current.get("Path"): items.append(current)
            result=[]
            for item in items:
                if item.get("Path") and item["Path"] != str(archive):
                    result.append({"name":item["Path"],"size":int(item.get("Size","0") or 0),
                                   "type":"dir" if item.get("Folder")=="+" else "file",
                                   "attributes":item.get("Attributes","")})
            return result,"7z"
    return [],"unknown"


def inspect_archive_profile(archive: Path) -> dict:
    """Detect kernel source bundles and Android ROMs across ZIP/TAR/7z by contents."""
    entries,kind=_rom_archive_names(archive)
    names=[str(x["name"]).replace("\\","/").lstrip("./").lower() for x in entries]
    basenames={name.rsplit("/",1)[-1] for name in names}
    rom_tokens={"payload.bin","super.img","boot.img","init_boot.img","vendor_boot.img",
                "vendor_kernel_boot.img","recovery.img","dtbo.img","dtb.img","vendor_dlkm.img",
                "system_dlkm.img","odm_dlkm.img","system.new.dat","system.transfer.list",
                "flash_all.sh","flash_all.bat","flash_all_lock.sh",
                ".jarvis-rom-cache.json","rom-dissection-report.json",
                "meta-inf/com/google/android/update-binary","meta-inf/com/android/metadata",
                "system.new.dat","system.new.dat.br","vendor.new.dat","vendor.new.dat.br",
                "product.new.dat","product.new.dat.br","system_ext.new.dat","system_ext.new.dat.br",
                "odm.new.dat","odm.new.dat.br","vendor_dlkm.new.dat","vendor_dlkm.new.dat.br",
                "system_dlkm.new.dat","system_dlkm.new.dat.br","odm_dlkm.new.dat","odm_dlkm.new.dat.br",
                "system.transfer.list","vendor.transfer.list","product.transfer.list","system_ext.transfer.list",
                "odm.transfer.list","vendor_dlkm.transfer.list","system_dlkm.transfer.list","odm_dlkm.transfer.list"}
    source_tokens=("arch/arm64/configs/","common/arch/arm64/configs/","include/linux/",
                   "kernel/makefile","common/makefile","build.config.gki")
    rom_markers=sorted({token for token in rom_tokens if token in basenames or any(name.endswith("/"+token) for name in names)})
    source_markers=sorted({token for token in source_tokens if any(token in name for name in names)})
    profile="unknown"
    if source_markers:
        profile="kernel-source-archive"
    elif ".jarvis-rom-cache.json" in basenames or "payload.bin" in basenames or "super.img" in basenames or len(rom_markers)>=2 or (
        any(x in basenames for x in ("flash_all.sh","flash_all.bat","flash_all_lock.sh")) and
        any(name.endswith(".img") for name in names)
    ):
        profile="android-rom-package"
    return {"profile":profile,"container":kind,"entries":len(entries),
            "rom_markers":rom_markers,"kernel_source_markers":source_markers,"members":entries}


def inspect_zip_profile(archive: Path) -> dict:
    """Backward-compatible ZIP classifier, now shared with other archive formats."""
    return inspect_archive_profile(archive)


def _safe_rom_member(name: str) -> str:
    normalized=name.replace("\\","/")
    pure=PurePosixPath(normalized)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise ValueError("Unsafe ROM archive member path: "+name)
    return pure.as_posix()


def _rom_member_kind(name: str) -> str:
    normalized=name.replace("\\","/")
    base=PurePosixPath(normalized).name.lower()
    if normalized.startswith("analysis/"):
        return "cache-evidence"
    if base=="payload.bin": return "payload"
    if base in {"super.img","boot.img","init_boot.img","vendor_boot.img","vendor_kernel_boot.img",
                "recovery.img","dtbo.img","dtb.img","vendor_dlkm.img","system_dlkm.img","odm_dlkm.img","vendor.img",
                "system.img","odm.img","product.img","vbmeta.img","vbmeta_system.img","vbmeta_vendor.img"}:
        return "partition"
    if re.fullmatch(r"(system|vendor|product|system_ext|odm|vendor_dlkm|system_dlkm|odm_dlkm)\.(?:new\.dat(?:\.br)?|transfer\.list|patch\.dat(?:\.br)?)",base):
        return "block-ota"
    if base in {".jarvis-rom-cache.json","rom-dissection-report.json","input-inspection.json","build.prop","metadata","payload_properties.txt","android-info.txt",
                "flash_all.sh","flash_all.bat","flash_all_lock.sh","flash_all_except_storage.sh"}:
        return "metadata"
    return ""


def preserve_rom_reference(archive: Path, dest: Path, profile: dict) -> dict:
    """Extract the ROM payload, super image and every kernel-relevant partition."""
    reference=dest/"rom-reference"
    reference.mkdir(parents=True,exist_ok=True)
    entries=profile.get("members") or _rom_archive_names(archive)[0]
    container=profile.get("container") or _rom_archive_names(archive)[1]
    extracted=[]
    skipped=[]
    total=0
    max_member=MAX_BYTES
    max_total=MAX_BYTES
    selected=[]
    source_deadline_remaining("ROM archive inventory")
    for item in entries:
        source_deadline_remaining("ROM archive inventory")
        name=str(item.get("name",""))
        kind=_rom_member_kind(name)
        if not kind or item.get("type") not in {"file"}:
            continue
        try: safe_name=_safe_rom_member(name)
        except ValueError:
            skipped.append({"name":name,"reason":"unsafe-path"})
            continue
        size=int(item.get("size",0) or 0)
        if size<=0 or size>max_member or total+size>max_total:
            skipped.append({"name":safe_name,"size":size,"reason":"member-or-total-size-limit"})
            continue
        selected.append((safe_name,kind,size))
        total+=size
    total=0
    extraction_started=time.monotonic()
    last_extraction_report=extraction_started
    selected_count=len(selected)
    print(
        f"SOURCE EXTRACTION: ROM reference inspection selected {selected_count:,} files "
        f"({sum(item[2] for item in selected):,} bytes) from {len(entries):,} archive entries.",
        flush=True,
    )

    cache_archive = ".jarvis-rom-cache.json" in set(profile.get("rom_markers", []))
    def write_member(name: str, kind: str, expected_size: int, reader):
        nonlocal total, last_extraction_report
        relative=PurePosixPath(name)
        # A Jarvis cache ZIP already contains a rom-reference/ root. Restore
        # that tree directly instead of nesting rom-reference/partitions twice.
        if cache_archive and relative.parts and relative.parts[0] == "rom-reference":
            relative=PurePosixPath(*relative.parts[1:])
            target=reference/relative
        elif kind=="partition":
            target=reference/"partitions"/relative
        elif kind=="payload":
            target=reference/"payload.bin"
        elif kind=="block-ota":
            target=reference/"block-ota"/relative
        elif kind=="cache-evidence":
            target=reference/"cache-evidence"/relative
        else:
            target=reference/"metadata"/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        written=0
        with target.open("wb") as output:
            while True:
                source_deadline_remaining("ROM reference extraction")
                chunk=reader.read(1024*1024)
                source_deadline_remaining("ROM reference extraction")
                if not chunk: break
                written+=len(chunk)
                if written>expected_size or written>max_member:
                    raise ValueError("Archive member expanded beyond its declared size: "+name)
                output.write(chunk)
                now=time.monotonic()
                if now-last_extraction_report >= 3:
                    last_extraction_report=report_extraction_progress(
                        "ROM reference",len(extracted),max(1,selected_count),
                        total+written,sum(item[2] for item in selected),last_extraction_report
                    )
        if written!=expected_size:
            target.unlink(missing_ok=True)
            raise ValueError("Archive member size mismatch: "+name)
        total+=written
        source_deadline_remaining("ROM reference hashing")
        extracted.append({"name":name,"kind":kind,"bytes":written,
                          "path":str(target.relative_to(dest)),"sha256":sha256_file(target)})
        last_extraction_report=report_extraction_progress(
            "ROM reference",len(extracted),max(1,selected_count),total,
            sum(item[2] for item in selected),last_extraction_report
        )

    if container=="zip":
        with zipfile.ZipFile(archive) as z:
            by_name={i.filename:i for i in z.infolist()}
            for name,kind,size in selected:
                source_deadline_remaining("ROM ZIP reference extraction")
                info=by_name.get(name)
                if not info: continue
                mode=(info.external_attr>>16)&0o170000
                if mode==0o120000:
                    skipped.append({"name":name,"reason":"symlink"})
                    continue
                with z.open(info) as source: write_member(name,kind,size,source)
    elif container=="tar":
        with tarfile.open(archive,"r:*") as tf:
            by_name={m.name:m for m in tf.getmembers()}
            for name,kind,size in selected:
                source_deadline_remaining("ROM TAR reference extraction")
                member=by_name.get(name)
                if not member or not member.isfile():
                    skipped.append({"name":name,"reason":"non-regular-tar-entry"})
                    continue
                source=tf.extractfile(member)
                if source:
                    with source: write_member(name,kind,size,source)
    elif container=="7z":
        tool=shutil.which("7z") or shutil.which("7zz")
        if not tool:
            skipped.append({"reason":"7z-tool-unavailable"})
        else:
            for name,kind,size in selected:
                source_deadline_remaining("ROM 7-Zip reference extraction")
                target=reference/("payload.bin" if kind=="payload" else ("partitions" if kind=="partition" else "metadata"))/PurePosixPath(name)
                target.parent.mkdir(parents=True,exist_ok=True)
                process=subprocess.Popen([tool,"x","-so",str(archive),name],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                written=0
                try:
                    with target.open("wb") as output:
                        while True:
                            source_deadline_remaining("ROM 7-Zip reference extraction")
                            chunk=process.stdout.read(1024*1024)
                            source_deadline_remaining("ROM 7-Zip reference extraction")
                            if not chunk: break
                            written+=len(chunk)
                            if written>size or written>max_member:
                                process.kill()
                                raise ValueError("7z member expanded beyond its declared size: "+name)
                            output.write(chunk)
                    stderr=process.stderr.read().decode("utf-8","replace") if process.stderr else ""
                    code=process.wait(timeout=source_subprocess_timeout(300,"ROM 7-Zip member extraction"))
                    if code!=0 or written!=size:
                        target.unlink(missing_ok=True)
                        skipped.append({"name":name,"reason":"7z-extract-failed","detail":stderr[-500:]})
                    else:
                        total+=written
                        extracted.append({"name":name,"kind":kind,"bytes":written,
                                          "path":str(target.relative_to(dest)),"sha256":sha256_file(target)})
                finally:
                    if process.poll() is None: process.kill()
    else:
        skipped.append({"reason":"unsupported-container","container":container})

    source_deadline_remaining("ROM reference manifest")
    print(
        f"SOURCE EXTRACTION COMPLETE: ROM reference · {len(extracted):,} files · "
        f"{total:,} bytes in {max(0.0,time.monotonic()-extraction_started):.1f}s.",
        flush=True,
    )
    result={
        "profile":"android-rom-package","container":container,"entries":profile.get("entries",0),
        "rom_markers":profile.get("rom_markers",[]),
        "kernel_source_markers":profile.get("kernel_source_markers",[]),
        "extracted_reference_files":extracted,"skipped_members":skipped[:500],
        "total_bytes_extracted":total,
        "build_state":"rom-dissection-required",
        "message":"The ROM's payload, super image and kernel-related partitions are preserved for recursive dissection. A prebuilt kernel is not kernel source; Jarvis will extract its build evidence and seek a matching source revision before source patches or recompilation."
    }
    (reference/"rom-reference-manifest.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result


def safe_extract(archive: Path, dest: Path) -> str:
    """Extract supported archives with path/link checks, expansion caps and live progress."""
    dest.mkdir(parents=True, exist_ok=True)

    def checked_target(name: str) -> Path:
        normalized = str(name).replace("\\", "/")
        path = PurePosixPath(normalized)
        if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
            die("The archive contains an unsafe path and was not extracted: " + str(name)[:180])
        target = dest.joinpath(*path.parts)
        try:
            target.resolve().relative_to(dest.resolve())
        except ValueError:
            die("The archive contains a path outside the extraction directory.")
        return target

    def extract_files(entries, open_member, kind: str) -> str:
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            die(f"The {kind} contains {len(entries):,} entries; the limit is {MAX_ARCHIVE_ENTRIES:,}.")
        planned_total = sum(max(0, int(item["size"])) for item in entries if item["type"] == "file")
        if planned_total > MAX_EXTRACTED_BYTES:
            die(f"The {kind} expands to more than the {MAX_EXTRACTED_BYTES / (1024 ** 3):.0f} GiB safety limit.")
        if archive.stat().st_size and planned_total / max(1, archive.stat().st_size) > MAX_COMPRESSION_RATIO:
            die(f"The {kind} compression ratio exceeds the {MAX_COMPRESSION_RATIO}:1 safety limit.")
        print(
            f"SOURCE EXTRACTION: starting {kind} · {len(entries):,} entries · "
            f"{planned_total:,} declared file bytes.",
            flush=True,
        )
        bytes_done = 0
        entries_done = 0
        last_report = time.monotonic()
        for item in entries:
            source_deadline_remaining(kind + " extraction")
            target = checked_target(item["name"])
            if item["type"] == "dir":
                target.mkdir(parents=True, exist_ok=True)
                entries_done += 1
                last_report = report_extraction_progress(kind, entries_done, len(entries), bytes_done, planned_total, last_report)
                continue
            if item["type"] != "file":
                die(f"The {kind} contains a link, device or unsupported entry: {str(item['name'])[:160]}")
            expected = int(item["size"])
            if expected < 0 or expected > MAX_EXTRACTED_BYTES or bytes_done + expected > MAX_EXTRACTED_BYTES:
                die(f"The {kind} exceeds the expanded-size safety limit.")
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            try:
                with open_member(item) as source, target.open("wb") as output:
                    while True:
                        source_deadline_remaining(kind + " extraction")
                        chunk = source.read(1024 * 1024)
                        source_deadline_remaining(kind + " extraction")
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > expected or written > MAX_EXTRACTED_BYTES or bytes_done + written > MAX_EXTRACTED_BYTES:
                            die(f"The {kind} entry expanded beyond its declared size: {str(item['name'])[:160]}")
                        output.write(chunk)
                        now = time.monotonic()
                        projected = bytes_done + written
                        last_report = report_extraction_progress(kind, entries_done, len(entries), projected, planned_total, last_report)
                if written != expected:
                    target.unlink(missing_ok=True)
                    die(f"The {kind} entry size did not match its archive metadata: {str(item['name'])[:160]}")
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            bytes_done += written
            entries_done += 1
            last_report = report_extraction_progress(kind, entries_done, len(entries), bytes_done, planned_total, last_report)
        print(f"SOURCE EXTRACTION COMPLETE: {kind} · {entries_done:,} entries · {bytes_done:,} bytes.", flush=True)
        return kind

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                die(f"The ZIP contains {len(infos):,} entries; the limit is {MAX_ARCHIVE_ENTRIES:,}.")
            entries = []
            for info in infos:
                source_deadline_remaining("ZIP archive inspection")
                mode = (info.external_attr >> 16) & 0o170000
                if mode not in {0, 0o040000, 0o100000}:
                    die("The ZIP contains a link, device or unsupported special entry and was not extracted.")
                if info.is_dir():
                    entries.append({"name": info.filename, "size": 0, "type": "dir", "info": info})
                else:
                    if info.file_size > MAX_EXTRACTED_BYTES:
                        die("A ZIP member exceeds the expanded-size safety limit.")
                    ratio = info.file_size / max(1, info.compress_size)
                    if ratio > MAX_COMPRESSION_RATIO:
                        die(f"A ZIP member exceeds the {MAX_COMPRESSION_RATIO}:1 compression-ratio limit.")
                    entries.append({"name": info.filename, "size": info.file_size, "type": "file", "info": info})
            return extract_files(entries, lambda item: z.open(item["info"]), "ZIP")
    try:
        with tarfile.open(archive, "r:*") as tf:
            members = tf.getmembers()
            entries = []
            for member in members:
                source_deadline_remaining("TAR archive inspection")
                if member.isdir():
                    entries.append({"name": member.name, "size": 0, "type": "dir", "member": member})
                elif member.isfile():
                    entries.append({"name": member.name, "size": member.size, "type": "file", "member": member})
                else:
                    die("The TAR contains an unsafe link, device or non-regular entry: " + member.name[:160])
            return extract_files(entries, lambda item: tf.extractfile(item["member"]), "TAR")
    except tarfile.ReadError:
        pass

    if shutil.which("bsdtar"):
        source_deadline_remaining("libarchive inventory")
        listing = subprocess.run(
            ["bsdtar", "-tf", str(archive)], capture_output=True, text=True,
            timeout=source_subprocess_timeout(90, "libarchive inventory")
        )
        if listing.returncode == 0:
            names = [line for line in listing.stdout.splitlines() if line]
            if len(names) > MAX_ARCHIVE_ENTRIES:
                die("The archive exceeds the entry-count safety limit.")
            for name in names:
                checked_target(name)
            source_deadline_remaining("libarchive extraction")
            print(f"SOURCE EXTRACTION: libarchive is extracting {len(names):,} inspected entries.", flush=True)
            extracted = subprocess.run(
                ["bsdtar", "-xvf", str(archive), "-C", str(dest)],
                timeout=source_subprocess_timeout(600, "libarchive extraction")
            )
            if extracted.returncode == 0:
                source_deadline_remaining("libarchive extraction completion")
                print("SOURCE EXTRACTION COMPLETE: libarchive.", flush=True)
                return "libarchive"
            die("libarchive could not safely extract this archive (exit " + str(extracted.returncode) + ").")

    tool = shutil.which("7z") or shutil.which("7zz")
    if tool:
        source_deadline_remaining("7-Zip archive inventory")
        listing = subprocess.run(
            [tool, "l", "-slt", str(archive)], capture_output=True, text=True,
            timeout=source_subprocess_timeout(90, "7-Zip archive inventory")
        )
        if listing.returncode == 0:
            names = []
            for line in listing.stdout.splitlines():
                if line.startswith("Path = "):
                    name = line[7:]
                    checked_target(name)
                    names.append(name)
                if line.startswith("Symbolic Link = ") or line.startswith("Hard Link = "):
                    die("The archive contains links. Jarvis refuses to extract untrusted links.")
            if len(names) > MAX_ARCHIVE_ENTRIES:
                die("The archive exceeds the entry-count safety limit.")
            source_deadline_remaining("7-Zip extraction")
            print(f"SOURCE EXTRACTION: 7-Zip is extracting {len(names):,} inspected entries.", flush=True)
            extracted = subprocess.run(
                [tool, "x", "-y", "-bsp1", "-o" + str(dest), str(archive)],
                timeout=source_subprocess_timeout(600, "7-Zip extraction")
            )
            if extracted.returncode == 0:
                source_deadline_remaining("7-Zip extraction completion")
                print("SOURCE EXTRACTION COMPLETE: 7-Zip.", flush=True)
                return "7z"
            die("7-Zip could not safely extract this archive (exit " + str(extracted.returncode) + ").")
    die("This binary was stored and content-inspected, but no safe archive extractor recognized its container. Its bytes remain available in the input inspection report.")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def classify_kernel_input(path: Path) -> dict:
    """Identify useful kernel/Android inputs by bytes, never by filename extension."""
    info={"kind":"unknown-binary","format":"unknown","image_role":"","kernel_size":None,
          "ramdisk_size":None,"header_version":None,"magic":""}
    try:
        with path.open("rb") as stream:
            head=stream.read(8192)
    except OSError as exc:
        return {**info,"error":str(exc)}
    if len(head)>=8 and head[:8]==b"ANDROID!":
        info.update({"kind":"android-boot-image","format":"android-boot-image","magic":"ANDROID!"})
        if len(head)>=44:
            version=struct.unpack_from("<I",head,40)[0]
            if version in (3,4) and len(head)>=24:
                kernel_size,ramdisk_size,header_size=struct.unpack_from("<III",head,8)
                info.update({"kernel_size":kernel_size,"ramdisk_size":ramdisk_size,
                             "header_version":version,"header_size":header_size,"page_size":4096})
            elif version in (0,1,2) and len(head)>=40:
                kernel_size=struct.unpack_from("<I",head,8)[0]
                ramdisk_size=struct.unpack_from("<I",head,16)[0]
                page_size=struct.unpack_from("<I",head,36)[0]
                info.update({"kernel_size":kernel_size,"ramdisk_size":ramdisk_size,
                             "header_version":version,"page_size":page_size})
            else:
                info.update({"header_version":version})
        kernel_size=info.get("kernel_size")
        ramdisk_size=info.get("ramdisk_size")
        if kernel_size is not None and ramdisk_size is not None:
            if kernel_size>0:
                info["image_role"]="boot"
            elif ramdisk_size>0:
                info["image_role"]="init_boot"
            else:
                info["image_role"]="android-boot-unknown"
        return info
    if head.startswith(b"VNDRBOOT"):
        return {**info,"kind":"android-image","format":"android-vendor-boot",
                "image_role":"vendor_boot","magic":"VNDRBOOT"}
    if head[:4]==bytes.fromhex("3aff26ed"):
        return {**info,"kind":"android-image","format":"android-sparse-image",
                "image_role":"sparse-partition","magic":"3aff26ed"}
    if len(head)>=1082 and head[1080:1082]==b"\x53\xef":
        return {**info,"kind":"android-image","format":"ext4-filesystem",
                "image_role":"filesystem","magic":"ext4"}
    if len(head)>=4 and head[:4] in (bytes.fromhex("e2e1f5e0"),):
        return {**info,"kind":"android-image","format":"erofs-filesystem",
                "image_role":"filesystem","magic":head[:4].hex()}
    if head.startswith(b"PK\x03\x04") or zipfile.is_zipfile(path):
        return {**info,"kind":"archive","format":"zip","magic":"PK"}
    try:
        with tarfile.open(path,"r:*") as tf:
            tf.getmembers()
        return {**info,"kind":"archive","format":"tar"}
    except (tarfile.ReadError, OSError, EOFError):
        pass
    signatures=[
        (b"7z\xbc\xaf\x27\x1c","7z"),(b"Rar!\x1a\x07","rar"),
        (b"\x1f\x8b","gzip"),(b"BZh","bzip2"),(b"\xfd7zXZ\x00","xz"),
        (b"\x28\xb5\x2f\xfd","zstd"),(b"\x04\x22\x4d\x18","lz4-frame"),
        (b"\x02\x21\x4c\x18","lz4-legacy"),(b"070701","cpio-newc"),
        (b"070702","cpio-crc"),(b"hsqs","squashfs"),(b"\x7fELF","elf"),
        (b"AVB0","android-vbmeta"),(b"CrAU","android-ota-payload"),
        (b"ANDROID!","android-boot-image")
    ]
    for magic,label in signatures:
        if head.startswith(magic):
            kind="archive" if label in {"7z","rar","gzip","bzip2","xz","zstd","lz4-frame","lz4-legacy","cpio-newc","cpio-crc"} else "android-image"
            return {**info,"kind":kind,"format":label,"magic":magic.hex()}
    return info


def copy_unrecognized_input(path: Path, dest: Path, profile: dict, source_name: str = "") -> dict:
    """Keep an unknown binary inspectable and preserve its trusted original download basename."""
    folder=dest/"rom-reference"
    folder.mkdir(parents=True,exist_ok=True)
    suffix=path.suffix.lower()
    role=profile.get("image_role") or ("android-image" if profile.get("kind")=="android-image" else "binary-input")
    raw_name=Path(str(source_name or "")).name.strip()
    safe_name=re.sub(r"[^A-Za-z0-9._-]+","-",raw_name).strip(".-")
    if not safe_name or safe_name.lower() in {"download","downloaded-source","binary","file"}:
        safe_suffix=suffix if re.fullmatch(r"\.[a-z0-9]{1,12}",suffix) else ".bin"
        filename=role.replace("/","-")+safe_suffix
    else:
        filename=safe_name[:140]
    target=folder/filename
    if path.resolve()!=target.resolve():
        shutil.copy2(path,target)
    report={"kind":profile.get("kind"),"format":profile.get("format"),"image_role":profile.get("image_role") or role,
            "filename":filename,"size":target.stat().st_size,"sha256":sha256_file(target),
            "header_version":profile.get("header_version"),"kernel_size":profile.get("kernel_size"),
            "ramdisk_size":profile.get("ramdisk_size"),"magic":profile.get("magic"),
            "needs_source_for_kernel_rebuild":True}
    (folder/"input-inspection.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    return report



def infer_repository_ref_from_page(url: str) -> str:
    """Infer a branch/tag from common GitHub or GitLab tree/blob page URLs."""
    u=urllib.parse.urlsplit(url)
    host=(u.hostname or "").lower()
    parts=[urllib.parse.unquote(p) for p in u.path.split("/") if p]
    if host in {"github.com","www.github.com"} and len(parts)>=4 and parts[2] in {"tree","blob"}:
        return parts[3]
    if host in {"gitlab.com","www.gitlab.com"} and "-" in parts:
        marker=parts.index("-")
        if len(parts)>marker+2 and parts[marker+1] in {"tree","blob"}:
            return parts[marker+2]
    return ""

def resolve_repository_page(url: str, purpose: str) -> str:
    """Resolve common GitHub/GitLab tree/blob and public Telegram/XDA/release pages."""
    u=urllib.parse.urlsplit(url)
    host=(u.hostname or "").lower()
    path=urllib.parse.unquote(u.path)
    if host in {"github.com","www.github.com"}:
        parts=[p for p in path.split("/") if p]
        if len(parts)>=4 and parts[2]=="tree":
            return "https://github.com/"+parts[0]+"/"+parts[1]+".git"
        if len(parts)>=5 and parts[2]=="blob":
            raw="https://raw.githubusercontent.com/"+parts[0]+"/"+parts[1]+"/"+"/".join(parts[3:])
            return raw
    if host in {"gitlab.com","www.gitlab.com"}:
        parts=[p for p in path.split("/") if p]
        if len(parts)>=4 and parts[-2] in {"tree","blob"}:
            project_end=parts.index("-")
            project="/".join(parts[:project_end])
            if parts[project_end+1]=="tree":
                return "https://gitlab.com/"+project+".git"
            branch_and_file=parts[project_end+2:]
            return "https://gitlab.com/"+project+"/-/raw/"+"/".join(branch_and_file)
    return url


class PageLinks(HTMLParser):
    """Collect ordinary download anchors plus embedded media/attachment URLs."""
    def __init__(self):
        super().__init__()
        self.links=[]
        self.current=None

    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        tag=tag.lower()
        if tag=="a" and values.get("href"):
            self.current={"href":values["href"],"text":" ".join(
                str(values.get(k,"")) for k in ("aria-label","title","download","data-title","data-filename")
            )}
            self.links.append(self.current)
        else:
            for key in ("data-download-url","data-file-url","data-attachment-url","data-href","data-url"):
                value=values.get(key,"")
                if value:
                    self.links.append({"href":value,"text":" ".join(
                        str(values.get(k,"")) for k in ("aria-label","title","alt","download","data-title","data-filename")
                    )+" "+tag+" "+key})
            if tag in {"source","video","audio","iframe"}:
                value=values.get("src","")
                if value:
                    self.links.append({"href":value,"text":" ".join(
                        str(values.get(k,"")) for k in ("aria-label","title","alt","download")
                    )+" "+tag+" media"})
            if tag=="meta":
                value=values.get("content","")
                prop=(values.get("property","")+" "+values.get("name","")).lower()
                if value.startswith("http") and any(x in prop for x in ("og:video","og:audio","download","attachment")):
                    self.links.append({"href":value,"text":prop})

    def handle_data(self,data):
        if self.current:
            self.current["text"] += " "+data.strip()

    def handle_endtag(self,tag):
        if tag.lower()=="a":
            self.current=None


def zeroone_release_on_page(links: list[dict], page_url: str) -> str:
    """Pick the full ZeroOne package from a page that also links its own images.

    The images are parts of the package, and only the package carries the ROM's
    drivers. Returns "" when the page links no ZeroOne package.
    """
    files=[]
    for item in links:
        raw=urllib.parse.urljoin(page_url,item.get("href",""))
        try: parsed=check_public_url(raw)
        except SystemExit: continue
        path=urllib.parse.unquote(parsed.path)
        files.append({"name":path.rsplit("/",1)[-1],"path":"/"+(parsed.hostname or "")+path,"url":raw,"pub_date":""})
    if not any(re.match(r"ZeroOne[-_]v[\d.]+[-_]20\d{6}[-_]onyx[-_]official.*\.zip$",f["name"],re.I) for f in files):
        return ""
    unique=list({f["url"]:f for f in files}.values())
    release=resolve_latest_zeroone_release(unique,"",provider=urllib.parse.urlsplit(page_url).hostname or "")
    print("Download page release selected "+release["rom_version"]+" build "+release["build_date"]+": "+release["package_name"])
    return release["package_url"]


def resolve_public_download_page(url: str, purpose: str) -> str:
    """Resolve public release/forum/chat pages to their strongest direct asset link."""
    try:
        with open_url(url,timeout=45) as response:
            content_type=response.headers.get("Content-Type","").lower()
            preview=response.read(2048)
            if "html" not in content_type and "text" not in content_type:
                return response.geturl()
            if b"<html" not in preview.lower() and b"<!doctype" not in preview.lower() and "html" not in content_type:
                return response.geturl()
            html=read_bounded_response(response, 8*1024*1024, "public download page", initial_data=preview)
            html=html.decode("utf-8","ignore")
            page_url=response.geturl()
    except (urllib.error.URLError,TimeoutError,OSError) as exc:
        die("Could not inspect the supplied public release/forum/chat page: "+str(exc))
    parser=PageLinks()
    try: parser.feed(html)
    except Exception: pass
    if purpose=="kernel":
        release=zeroone_release_on_page(parser.links,page_url)
        if release: return release
    candidates=[]
    social_hosts={"t.me","www.t.me","telegram.me","www.telegram.me","web.telegram.org"}
    forum_hosts={"xdaforums.com","www.xdaforums.com"}
    asset_ext=(".img",".zip",".tar",".tgz",".gz",".xz",".bz2",".zst",".7z",".rar",".bin",
               ".apk",".jar",".iso",".payload",".patch",".diff",".img.xz",".img.gz")
    for item in parser.links:
        raw=urllib.parse.urljoin(page_url,item.get("href",""))
        try: parsed=check_public_url(raw)
        except SystemExit: continue
        link_host=(parsed.hostname or "").lower()
        link_path=parsed.path.lower()
        label=(item.get("text","")+" "+parsed.path+" "+parsed.query).lower()
        suffix_match=any(link_path.endswith(ext) for ext in asset_ext)
        attachment_path=any(token in link_path for token in ("/attachments/","/attachment/","/download","/downloads/","/file/","/files/","/dl/","/releases/download/"))
        attachment_query=any(key.lower() in {"attachmentid","attachment_id","file_id","download","id","do"} for key in urllib.parse.parse_qs(parsed.query))
        if link_host in social_hosts and not (suffix_match or "/file/" in link_path or "download" in label):
            continue
        if link_host in forum_hosts and not (suffix_match or attachment_path or attachment_query or "download" in label):
            continue
        score=0
        if any(x in label for x in ("download","download link","asset","attachment","kernel","boot","image","source","release","mirror","payload")):
            score+=3
        if suffix_match: score+=5
        if attachment_path: score+=3
        if attachment_query: score+=2
        if purpose=="kernel" and any(x in label for x in ("kernel","source","gki","onyx","sm8735","boot.img","init_boot")):
            score+=5
        if purpose=="kernel" and any(x in label for x in ("vendor_boot","init_boot","dtbo","recovery")):
            score-=1
        if purpose=="apk" and ".apk" in link_path: score+=10
        if link_host=="github.com" and len([x for x in link_path.split("/") if x])>=2 and any(x in label for x in ("source","kernel","repository")):
            score+=4
        if score>=3: candidates.append((score,raw))
    unique={}
    for score,raw in candidates: unique[raw]=max(score,unique.get(raw,0))
    ranked=sorted(((score,raw) for raw,score in unique.items()),reverse=True)
    if not ranked:
        die("The supplied public page did not expose a downloadable asset Jarvis could identify. Try a direct attachment/download link or paste the exact release asset URL.")
    top=ranked[0][0]
    winners=[raw for score,raw in ranked if score==top]
    if len(winners)>1:
        die("The page contains several equally plausible downloadable files. Jarvis will not guess between them: "+", ".join(winners[:10]))
    return winners[0]



def download_sourceforge_release_images(dest: Path) -> None:
    """Download only boot/init_boot siblings belonging to the chosen ROM package."""
    selection = SOURCEFORGE_RELEASE_SELECTION
    if not selection:
        return
    reference = dest / "rom-reference"
    reference.mkdir(parents=True, exist_ok=True)
    downloaded = []
    for item in selection.get("matching_reference_assets", []):
        role = item["role"]
        target = reference / (role + ".img")
        if target.exists() and target.stat().st_size >= 100:
            print("Keeping ROM-provided " + role + ".img; a same-folder duplicate was not downloaded.")
            continue
        print("Downloading " + item["name"] + " from the selected ROM's exact release folder.")
        download_public_asset(item["url"], target, "kernel")
        profile = classify_kernel_input(target)
        expected = {"boot": "android-boot-image", "init_boot": "android-boot-image"}.get(role)
        if target.stat().st_size < 100 or (expected and profile.get("format") != expected):
            target.unlink(missing_ok=True)
            die("The selected release's " + role + " reference image failed content validation.")
        downloaded.append({
            "role": role,
            "filename": target.name,
            "size": target.stat().st_size,
            "sha256": sha256_file(target),
            "source_name": item["name"],
            "source_path": item["path"],
        })
    selection["downloaded_reference_assets"] = downloaded
    report = reference / "sourceforge-release-selection.json"
    report.write_text(json.dumps(selection, indent=2), encoding="utf-8")
    print("Selected ROM release and matching reference image set:")
    print(json.dumps(selection, indent=2))

def main():
    global MAX_BYTES, SOURCE_INTAKE_STARTED_AT, SOURCE_INTAKE_DEADLINE_AT, SOURCE_STALL_TIMEOUT_SECONDS
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--ref", default="")
    parser.add_argument("--dest", required=True)
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--raw-output", default="", help="Save a public download exactly as received instead of unpacking it.")
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    parser.add_argument(
        "--intake-timeout-seconds", type=int,
        default=int(os.environ.get("JARVIS_SOURCE_INTAKE_TIMEOUT_SECONDS", str(DEFAULT_SOURCE_INTAKE_TIMEOUT_SECONDS))),
        help="Overall finite source-intake deadline; default 5400 seconds (90 minutes).",
    )
    parser.add_argument(
        "--stall-timeout-seconds", type=int,
        default=int(os.environ.get("JARVIS_SOURCE_STALL_TIMEOUT_SECONDS", str(DEFAULT_SOURCE_STALL_TIMEOUT_SECONDS))),
        help="Abort a transfer after this many seconds without socket progress; default 180 seconds.",
    )
    parser.add_argument("--purpose", choices=["auto","kernel","android-app","zygisk","kpm","module-zip","apk"], default="auto")
    args = parser.parse_args()
    if args.max_bytes < 1024 or args.max_bytes > 6 * 1024 * 1024 * 1024:
        die("--max-bytes must be between 1 KiB and 6 GiB.")
    if not 60 <= args.intake_timeout_seconds <= 4 * 60 * 60:
        die("--intake-timeout-seconds must be between 60 seconds and 4 hours.")
    if not 10 <= args.stall_timeout_seconds <= 15 * 60:
        die("--stall-timeout-seconds must be between 10 and 900 seconds.")
    MAX_BYTES = args.max_bytes
    SOURCE_STALL_TIMEOUT_SECONDS = args.stall_timeout_seconds
    SOURCE_INTAKE_STARTED_AT = time.monotonic()
    SOURCE_INTAKE_DEADLINE_AT = SOURCE_INTAKE_STARTED_AT + args.intake_timeout_seconds
    print(
        f"SOURCE INTAKE: started with a {args.intake_timeout_seconds // 60} minute overall deadline "
        f"and a {SOURCE_STALL_TIMEOUT_SECONDS}s no-progress timeout.",
        flush=True,
    )
    original = args.url.strip()
    source_deadline_remaining("URL validation / DNS")
    check_public_url(original)
    ref = args.ref.strip() or infer_repository_ref_from_page(original)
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
            label = download_public_asset(original, temp_file, args.purpose)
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
        source_url = resolve_repository_page(source_url, args.purpose)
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
                label = download_public_asset(source_url, archive, args.purpose)
                source_deadline_remaining("archive inspection")
                archive_profile = inspect_archive_profile(archive)
                source_deadline_remaining("archive classification")
                raw_profile = classify_kernel_input(archive)
                if raw_profile["kind"] in {"android-boot-image","android-image","unknown-binary"} and args.purpose == "kernel":
                    rom_meta = copy_unrecognized_input(archive, dest, raw_profile, label)
                    revision = "input-sha256:" + sha256_file(archive)
                    kind = "kernel-image" if raw_profile["kind"] in {"android-boot-image","android-image"} else "opaque-input"
                    label = "Android image/binary input (content-inspected; preserved as reference)"
                    (metadata_path.parent / "kernel-input-inspection.json").write_text(json.dumps(rom_meta, indent=2), encoding="utf-8")
                    print("Binary input recognized and preserved. A boot/init_boot image is not compiled as source; matching source and boot layout are resolved separately.")
                elif archive_profile["profile"] == "android-rom-package" and args.purpose == "kernel":
                    source_deadline_remaining("ROM package extraction")
                    rom_meta = preserve_rom_reference(archive, dest, archive_profile)
                    source_deadline_remaining("ROM reference completion")
                    download_sourceforge_release_images(dest)
                    revision = "rom-reference-sha256:" + sha256_file(archive)
                    kind = "rom-package"
                    label = "Android ROM package (prebuilt baseline reference)"
                    (metadata_path.parent / "rom-reference-manifest.json").write_text(json.dumps(rom_meta, indent=2), encoding="utf-8")
                    print("ROM package recognized. Boot references were preserved; no kernel source was replaced and compilation requires the matching source tree.")
                else:
                    source_deadline_remaining("archive extraction")
                    archive_type = safe_extract(archive, dest)
                    source_deadline_remaining("archive extraction verification")
                    revision = archive_type + "-sha256:" + sha256_file(archive)
                    kind = "archive"
                if ref:
                    print("NOTE: source_ref is ignored for archive downloads; archives do not contain a selected Git branch or commit.")
            finally:
                archive.unlink(missing_ok=True)
    data = {
        "source_kind": kind,
        "source_label": label,
        "source_profile": "android-rom-package" if kind == "rom-package" else ("kernel-source-archive" if kind == "archive" and "archive_profile" in locals() and archive_profile.get("profile") == "kernel-source-archive" else "source"),
        "source_revision_or_digest": revision,
        "source_url_redacted": re.sub(r"\?.*$", "?[redacted]", original),
        "source_ref_requested": ref or None,
        "source_root": str(dest),
    }
    if SOURCEFORGE_RELEASE_SELECTION:
        data["source_release_selection"] = SOURCEFORGE_RELEASE_SELECTION
        selection_report = metadata_path.parent / "sourceforge-release-selection.json"
        selection_report.write_text(json.dumps(SOURCEFORGE_RELEASE_SELECTION, indent=2), encoding="utf-8")
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data, indent=2))

if __name__ == "__main__":
    main()
