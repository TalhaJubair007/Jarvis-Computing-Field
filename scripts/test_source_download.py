#!/usr/bin/env python3
"""Regression tests for single-pass and resumable public source downloads."""
from __future__ import annotations

import tempfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import discover_kernel_source as discover
import fetch_source as fetch
import restore_kernel_source as restore


class FakeResponse:
    def __init__(self, data: bytes, url: str, status: int = 200, headers: dict[str, str] | None = None,
                 fail_after: int | None = None):
        self.data = data
        self.url = url
        self.status = status
        self.position = 0
        self.fail_after = fail_after
        self.failed = False
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = value

    def geturl(self):
        return self.url

    def getcode(self):
        return self.status

    def read(self, size=-1):
        if self.fail_after is not None and not self.failed and self.position >= self.fail_after:
            self.failed = True
            raise TimeoutError("simulated SourceForge read stall")
        end = len(self.data) if size < 0 else min(len(self.data), self.position + size)
        if self.fail_after is not None and not self.failed:
            end = min(end, self.fail_after)
        chunk = self.data[self.position:end]
        self.position = end
        return chunk

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_resume_after_read_timeout():
    payload = bytes((i % 251 for i in range(512 * 1024 + 731)))
    url = "https://downloads.example.invalid/rom.zip"
    first = FakeResponse(payload, url, 200, {"Content-Length": str(len(payload))}, fail_after=180_000)
    requested_headers = []

    def fake_open(request_url, timeout=0, extra_headers=None):
        requested_headers.append(extra_headers or {})
        range_value = (extra_headers or {}).get("Range")
        assert range_value == "bytes=180000-" or range_value == "bytes=180224-", requested_headers
        offset = int(range_value.split("=")[1].split("-")[0])
        remaining = payload[offset:]
        return FakeResponse(
            remaining, url, 206,
            {
                "Content-Length": str(len(remaining)),
                "Content-Range": f"bytes {offset}-{len(payload)-1}/{len(payload)}",
            },
        )

    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "rom.zip"
        with patch.object(fetch, "open_url", side_effect=fake_open):
            fetch.stream_to_file(first, target)
        assert target.read_bytes() == payload
        assert len(requested_headers) == 1, requested_headers


def test_server_ignoring_range_restarts_cleanly():
    payload = b"full-file-content-" * 4096
    url = "https://downloads.example.invalid/archive.zip"
    first = FakeResponse(payload, url, 200, {"Content-Length": str(len(payload))}, fail_after=4096)
    requests = []

    def fake_open(request_url, timeout=0, extra_headers=None):
        requests.append(extra_headers or {})
        assert (extra_headers or {}).get("Range") == "bytes=4096-"
        # A valid but non-resumable host ignores Range and returns the full file.
        return FakeResponse(payload, url, 200, {"Content-Length": str(len(payload))})

    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "archive.zip"
        with patch.object(fetch, "open_url", side_effect=fake_open):
            fetch.stream_to_file(first, target)
        assert target.read_bytes() == payload
        assert len(requests) == 1


def test_redirect_resolution_precedes_single_asset_transfer():
    payload = b"verified-rom-asset-" * 256
    source_url = "https://sourceforge.net/projects/demo/files/rom.zip/download"
    direct_url = "https://downloads.example.invalid/rom.zip"
    opened = []

    def fake_open(url, timeout=0, extra_headers=None):
        opened.append(url)
        return FakeResponse(payload, direct_url, 200, {"Content-Length": str(len(payload))})

    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "rom.zip"
        with patch.object(fetch, "normalize_download_url", return_value=source_url), \
             patch.object(fetch, "resolve_mediafire", return_value=source_url), \
             patch.object(fetch, "resolve_public_download_page", return_value=direct_url), \
             patch.object(fetch, "open_url", side_effect=fake_open):
            fetch.download_public_asset(source_url, target, "kernel")
        assert opened == [direct_url], opened
        assert target.read_bytes() == payload


def test_zeroone_track_selects_newest_version_and_same_folder_images():
    releases = [
        {
            "name": "ZeroOne-v17-20261203-onyx-OFFICIAL-a1b9db0bcd.zip",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261203/ZeroOne-v17-20261203-onyx-OFFICIAL-a1b9db0bcd.zip",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261203/ZeroOne-v17-20261203-onyx-OFFICIAL-a1b9db0bcd.zip/download",
            "pub_date": "Sun, 06 Dec 2026 08:00:00 +0000",
        },
        {
            "name": "ZeroOne-v17-20261206-onyx-OFFICIAL-4919f6ea96.zip",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261206/ZeroOne-v17-20261206-onyx-OFFICIAL-4919f6ea96.zip",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261206/ZeroOne-v17-20261206-onyx-OFFICIAL-4919f6ea96.zip/download",
            "pub_date": "Mon, 07 Dec 2026 03:00:00 +0000",
        },
        {
            "name": "ZeroOne-v18-20261207-onyx-OFFICIAL-f18e123456.zip",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/ZeroOne-v18-20261207-onyx-OFFICIAL-f18e123456.zip",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/ZeroOne-v18-20261207-onyx-OFFICIAL-f18e123456.zip/download",
            "pub_date": "Tue, 08 Dec 2026 03:00:00 +0000",
        },
        {
            "name": "boot-20261207.img",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/boot-20261207.img",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/boot-20261207.img/download",
            "pub_date": "Tue, 08 Dec 2026 02:00:00 +0000",
        },
        {
            "name": "init_boot-20261207.img",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/init_boot-20261207.img",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/init_boot-20261207.img/download",
            "pub_date": "Tue, 08 Dec 2026 02:01:00 +0000",
        },
        {
            "name": "init_boot-20261206.img",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261206/init_boot-20261206.img",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261206/init_boot-20261206.img/download",
            "pub_date": "Mon, 07 Dec 2026 02:00:00 +0000",
        },
    ]
    selected = fetch.resolve_latest_zeroone_release(
        releases, "/projects/fakhrads-builds/files/onyx/ZeroOne"
    )
    assert selected["rom_version"] == "v18", selected
    assert selected["build_date"] == "20261207", selected
    assert selected["package_name"] == "ZeroOne-v18-20261207-onyx-OFFICIAL-f18e123456.zip", selected
    paired = {item["role"]: item["name"] for item in selected["matching_reference_assets"]}
    assert paired == {
        "boot": "boot-20261207.img",
        "init_boot": "init_boot-20261207.img",
    }, paired


def test_zeroone_track_moves_to_new_build_within_same_rom_version():
    releases = [
        {
            "name": "ZeroOne-v17-20261203-onyx-OFFICIAL-a1b9db0bcd.zip",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261203/ZeroOne-v17-20261203-onyx-OFFICIAL-a1b9db0bcd.zip",
            "url": "https://sourceforge.net/old.zip",
            "pub_date": "Sun, 06 Dec 2026 08:00:00 +0000",
        },
        {
            "name": "ZeroOne-v17-20261206-onyx-OFFICIAL-4919f6ea96.zip",
            "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261206/ZeroOne-v17-20261206-onyx-OFFICIAL-4919f6ea96.zip",
            "url": "https://sourceforge.net/new.zip",
            "pub_date": "Mon, 07 Dec 2026 03:00:00 +0000",
        },
    ]
    selected = fetch.resolve_latest_zeroone_release(
        releases, "/projects/fakhrads-builds/files/onyx/ZeroOne"
    )
    assert selected["rom_version"] == "v17", selected
    assert selected["build_date"] == "20261206", selected
    assert selected["package_url"] == "https://sourceforge.net/new.zip", selected


def test_zeroone_release_takes_the_stock_boot_images_over_patched_variants():
    folder = "/projects/fakhrads-builds/files/onyx/ZeroOne/17/20261212/"
    names = [
        "ZeroOne-v17-20261212-onyx-OFFICIAL-f697648a16.zip",
        "boot-20261212.img",
        "init_boot-ksun-v3.4.2-20261212.img",
        "init_boot-20261212.img",
    ]
    files = [
        {"name": name, "path": folder + name, "url": "https://sourceforge.net/" + name,
         "pub_date": "Sat, 12 Dec 2026 12:00:00 +0000"}
        for name in names
    ]
    selected = fetch.resolve_latest_zeroone_release(files, "/projects/fakhrads-builds/files/onyx/ZeroOne")
    paired = {item["role"]: item["name"] for item in selected["matching_reference_assets"]}
    assert paired == {"boot": "boot-20261212.img", "init_boot": "init_boot-20261212.img"}, paired

    # Without a stock image there is still nothing safe to guess between.
    patched_only = [item for item in files if item["name"] != "init_boot-20261212.img"]
    patched_only.append({**files[2], "name": "init_boot-other-20261212.img",
                         "path": folder + "init_boot-other-20261212.img"})
    try:
        with patch.object(fetch, "die", side_effect=RuntimeError) as fail:
            fetch.resolve_latest_zeroone_release(patched_only, "/projects/fakhrads-builds/files/onyx/ZeroOne")
    except RuntimeError:
        assert "ambiguous matching boot images" in fail.call_args.args[0], fail.call_args
    else:
        raise AssertionError("Two patched variants and no stock image must be rejected.")


def test_zeroone_track_rejects_ambiguous_latest_builds():
    base = {
        "path": "/projects/fakhrads-builds/files/onyx/ZeroOne/18/20261207/",
        "pub_date": "Tue, 08 Dec 2026 03:00:00 +0000",
    }
    files = [
        {
            **base,
            "name": "ZeroOne-v18-20261207-onyx-OFFICIAL-aaaaaaaaaa.zip",
            "url": "https://sourceforge.net/a.zip",
            "path": base["path"] + "ZeroOne-v18-20261207-onyx-OFFICIAL-aaaaaaaaaa.zip",
        },
        {
            **base,
            "name": "ZeroOne-v18-20261207-onyx-OFFICIAL-bbbbbbbbbb.zip",
            "url": "https://sourceforge.net/b.zip",
            "path": base["path"] + "ZeroOne-v18-20261207-onyx-OFFICIAL-bbbbbbbbbb.zip",
        },
    ]
    try:
        with patch.object(fetch, "die", side_effect=RuntimeError) as fail:
            fetch.resolve_latest_zeroone_release(files, "/projects/fakhrads-builds/files/onyx/ZeroOne")
    except RuntimeError:
        assert "multiple equally ranked packages" in fail.call_args.args[0], fail.call_args
    else:
        raise AssertionError("Ambiguous latest ROMs must be rejected rather than guessed.")


def test_source_deadline_is_finite_and_http_timeout_is_clamped():
    with (
        patch.object(fetch, "SOURCE_STALL_TIMEOUT_SECONDS", 20),
        patch.object(fetch, "SOURCE_INTAKE_DEADLINE_AT", 40),
        patch.object(fetch.time, "monotonic", return_value=10),
    ):
        assert fetch.source_http_timeout(240, "test download") == 20
    with (
        patch.object(fetch, "SOURCE_INTAKE_DEADLINE_AT", 12),
        patch.object(fetch.time, "monotonic", return_value=10),
    ):
        assert fetch.source_http_timeout(240, "test download") == 2
    with (
        patch.object(fetch, "SOURCE_INTAKE_DEADLINE_AT", 9),
        patch.object(fetch.time, "monotonic", return_value=10),
    ):
        try:
            fetch.source_deadline_remaining("archive extraction")
        except SystemExit:
            pass
        else:
            raise AssertionError("An expired source-intake deadline must stop the operation.")

def test_no_progress_stall_is_reported_with_host_and_bytes():
    with patch.object(fetch, "SOURCE_STALL_TIMEOUT_SECONDS", 5):
        try:
            fetch.ensure_source_stall(10, "Archive download", "mirror.example", 12345, now=16)
        except SystemExit:
            pass
        else:
            raise AssertionError("A transfer with no progress beyond the stall limit must stop.")


def test_unknown_length_download_reports_progress_and_completion():
    payload = b"x" * (2 * 1024 * 1024 + 123)
    response = FakeResponse(payload, "https://downloads.example.invalid/source.zip")
    class FakeClock:
        def __init__(self):
            self.value = 0

        def __call__(self):
            self.value += 6
            return self.value

    clock = FakeClock()
    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "source.zip"
        with patch.object(fetch.time, "monotonic", side_effect=clock):
            from contextlib import redirect_stdout
            from io import StringIO
            output = StringIO()
            with redirect_stdout(output):
                fetch.stream_to_file(response, target)
        assert target.read_bytes() == payload
        assert "SOURCE PROGRESS:" in output.getvalue(), output.getvalue()
        assert "total size unknown" in output.getvalue(), output.getvalue()
        assert "SOURCE COMPLETE:" in output.getvalue(), output.getvalue()


def test_archive_extraction_emits_progress_and_respects_safe_paths():
    import io
    import zipfile
    payload = b"jarvis-archive-fixture-" * 2048
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        archive = root / "safe.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("project/src/main.txt", payload)
        dest = root / "out"
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with redirect_stdout(output):
            kind = fetch.safe_extract(archive, dest)
        assert kind == "ZIP"
        assert (dest / "project/src/main.txt").read_bytes() == payload
        assert "SOURCE EXTRACTION:" in output.getvalue()
        assert "SOURCE EXTRACTION COMPLETE:" in output.getvalue()

        malicious = root / "unsafe.zip"
        with zipfile.ZipFile(malicious, "w") as z:
            z.writestr("../escape.txt", b"no")
        try:
            fetch.safe_extract(malicious, root / "bad-out")
        except SystemExit:
            pass
        else:
            raise AssertionError("ZIP path traversal must be rejected.")


def test_sourceforge_html_download_page_resolves_to_direct_mirror():
    page = "https://sourceforge.net/projects/demo/files/kernel.zip/download"
    mirror = "https://downloads.sourceforge.net/project/demo/kernel.zip"
    html = (
        '<html><body><a href="' + mirror + '">Download kernel source.zip</a></body></html>'
    ).encode()
    response = FakeResponse(
        html, page, 200, {"Content-Type": "text/html", "Content-Length": str(len(html))}
    )
    with (
        patch.object(fetch, "check_public_url", side_effect=lambda value: __import__("urllib.parse").parse.urlsplit(value)),
        patch.object(fetch, "open_url", return_value=response),
    ):
        resolved = fetch.resolve_public_download_page(page, "kernel")
    assert resolved == mirror, resolved


def test_sourceforge_bounded_rss_listing_uses_deadline_aware_reader():
    import urllib.parse
    page = "https://sourceforge.net/projects/demo/files/"
    payload = (
        '<rss><channel><item><title>kernel-source.zip</title>'
        '<link>https://sourceforge.net/projects/demo/files/kernel-source.zip/download</link>'
        '</item></channel></rss>'
    ).encode()
    response = FakeResponse(
        payload, page, 200, {"Content-Type": "application/rss+xml", "Content-Length": str(len(payload))}
    )
    with (
        patch.object(fetch, "check_public_url", side_effect=urllib.parse.urlsplit),
        patch.object(fetch, "open_url", return_value=response),
    ):
        files, feed = fetch.sourceforge_rss_files(page)
    assert files and files[0]["name"] == "kernel-source.zip", files
    assert feed.startswith("https://sourceforge.net/projects/demo/rss"), feed

def test_typed_source_ref_wins_for_rom_links():
    original = {"source_kind": "rom-package",
                "source_discovery": {"repository": "https://github.com/example/kernel.git", "ref": "default-head"}}
    link = "https://sourceforge.net/projects/x/files/onyx/"
    assert restore.resolve_source_selection(original, link, "  stock-commit  ", Path("unused.json"), "onyx") == (
        "https://github.com/example/kernel.git", "stock-commit")
    assert restore.resolve_source_selection(original, link, "", Path("unused.json"), "onyx") == (
        "https://github.com/example/kernel.git", "default-head")


def test_download_page_with_a_rom_and_its_images_takes_the_rom():
    import urllib.parse
    base = "https://cdn.example.org/onyx/17/20261231/"
    package = base + "ZeroOne-v17-20261231-onyx-OFFICIAL-311274770c.zip"
    names = ["boot-20261231.img", "dtbo-20261231.img", "init_boot-20261231.img", "vendor_boot-20261231.img",
             "recovery-20261231.img", "init_boot-ksun-v3.4.2-20261231.img"]
    html = ('<!doctype html><html><body><a href="%s">ROM</a>' % package
            + "".join('<a href="%s">Kernel %s</a>' % (base + name, name) for name in names)
            + '<a href="#install">How to install</a></body></html>').encode()
    page = "https://zerooneos.example.org/download/onyx/"
    response = FakeResponse(html, page, 200, {"Content-Type": "text/html"})

    def check(url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.fragment:
            raise SystemExit(2)
        return parsed

    fetch.SOURCEFORGE_RELEASE_SELECTION = {}
    with (patch.object(fetch, "check_public_url", side_effect=check),
          patch.object(fetch, "open_url", return_value=response)):
        chosen = fetch.resolve_public_download_page(page, "kernel")
    assert chosen == package, chosen
    paired = {item["role"]: item["url"] for item in fetch.SOURCEFORGE_RELEASE_SELECTION["matching_reference_assets"]}
    assert paired == {"boot": base + "boot-20261231.img", "init_boot": base + "init_boot-20261231.img"}, paired
    assert fetch.SOURCEFORGE_RELEASE_SELECTION["provider"] == "zerooneos.example.org"
    fetch.SOURCEFORGE_RELEASE_SELECTION = {}


def _maker_api(branches, default):
    """Fake GitHub API for one kernel repository: {branch: (sha, "x.y.z")}."""
    import base64, urllib.error, urllib.parse

    def api_json(url, token=""):
        path = url.split("api.github.com", 1)[1]
        root = "/repos/Maker/kernel"
        if path == root:
            return {"full_name": "Maker/kernel", "default_branch": default}
        if path.startswith(root + "/branches?"):
            return [{"name": name, "commit": {"sha": sha}} for name, (sha, _) in branches.items()]
        if path.startswith(root + "/branches/"):
            name = urllib.parse.unquote(path[len(root + "/branches/"):])
            return {"commit": {"sha": branches[name][0]}}
        if path.startswith(root + "/contents/Makefile?ref="):
            version, patch_level, sub = branches[urllib.parse.unquote(path.split("ref=", 1)[1])][1].split(".")
            makefile = f"VERSION = {version}\nPATCHLEVEL = {patch_level}\nSUBLEVEL = {sub}\n"
            return {"content": base64.b64encode(makefile.encode()).decode()}
        raise urllib.error.HTTPError(url, 404, "not found", None, None)

    return api_json


MAKER_BRANCHES = {"6.12.y": ("a" * 40, "6.12.123"), "7.3.y": ("b" * 40, "7.3.6"), "sm8735-17": ("c" * 40, "6.6.118")}


def test_discovery_takes_the_branch_that_matches_the_rom_kernel():
    with patch.object(discover, "api_json", side_effect=_maker_api(MAKER_BRANCHES, "6.12.y")):
        chosen = discover.resolve_source("Maker", ["7.3.6-android18-0-ZeroKernel"],
                                         preferred_repository="Maker/kernel")["recommended_source"]
    assert chosen["ref"] == "b" * 40, chosen
    assert chosen["provider_kernel_version"] == "7.3.6" and chosen["version_mismatch"] is False, chosen


def test_discovery_keeps_the_default_branch_when_it_matches_the_rom():
    for releases in (["6.12.120-android16-5"], []):
        with patch.object(discover, "api_json", side_effect=_maker_api(MAKER_BRANCHES, "6.12.y")):
            chosen = discover.resolve_source("Maker", releases,
                                             preferred_repository="Maker/kernel")["recommended_source"]
        assert chosen["ref"] == "a" * 40, (releases, chosen)


def _restore_rom_build(makefile_series, source_ref):
    import json, subprocess

    def fake_fetch(command, **_):
        dest = Path(command[command.index("--dest") + 1])
        (dest / "arch/arm64/configs").mkdir(parents=True)
        version, patch_level = makefile_series.split(".")
        (dest / "Makefile").write_text(f"VERSION = {version}\nPATCHLEVEL = {patch_level}\nSUBLEVEL = 1\n")
        Path(command[command.index("--metadata") + 1]).write_text(json.dumps({"source_kind": "git"}))
        return subprocess.CompletedProcess(command, 0, "", "")

    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        meta = work / "meta.json"
        meta.write_text(json.dumps({"source_kind": "rom-package", "source_discovery": {
            "repository": "https://github.com/Maker/kernel.git", "ref": "d" * 40,
            "rom_kernel_versions": ["7.3.6"]}}))
        argv = ["restore", "--metadata", str(meta), "--source-ref", source_ref, "--device", "onyx",
                "--fetch-script", str(Path(__file__).resolve().parent / "fetch_source.py"),
                "--output", str(work / "src"), "--checkout-metadata", str(work / "checkout.json"),
                "--report", str(work / "report.json")]
        with patch.object(restore.subprocess, "run", side_effect=fake_fetch), patch.object(sys, "argv", argv):
            code = restore.main()
        return code, json.loads(meta.read_text())


def test_restore_refuses_a_kernel_series_the_rom_does_not_run():
    code, meta = _restore_rom_build("6.12", "")
    assert code != 0 and meta["kernel_source_ready"] is False, (code, meta)
    assert _restore_rom_build("7.3", "")[0] == 0
    # A branch or commit the user typed is their own choice.
    assert _restore_rom_build("6.12", "my-branch")[0] == 0


if __name__ == "__main__":

    test_archive_extraction_emits_progress_and_respects_safe_paths()
    test_sourceforge_html_download_page_resolves_to_direct_mirror()
    test_sourceforge_bounded_rss_listing_uses_deadline_aware_reader()
    test_source_deadline_is_finite_and_http_timeout_is_clamped()
    test_no_progress_stall_is_reported_with_host_and_bytes()
    test_unknown_length_download_reports_progress_and_completion()
    test_resume_after_read_timeout()
    test_server_ignoring_range_restarts_cleanly()
    test_redirect_resolution_precedes_single_asset_transfer()
    test_zeroone_track_selects_newest_version_and_same_folder_images()
    test_zeroone_track_moves_to_new_build_within_same_rom_version()
    test_zeroone_release_takes_the_stock_boot_images_over_patched_variants()
    test_zeroone_track_rejects_ambiguous_latest_builds()
    test_typed_source_ref_wins_for_rom_links()
    test_download_page_with_a_rom_and_its_images_takes_the_rom()
    test_discovery_takes_the_branch_that_matches_the_rom_kernel()
    test_discovery_keeps_the_default_branch_when_it_matches_the_rom()
    test_restore_refuses_a_kernel_series_the_rom_does_not_run()
    print("Source download regression tests passed: resumable transfer, safe redirect, and dynamic ZeroOne release selection.")
