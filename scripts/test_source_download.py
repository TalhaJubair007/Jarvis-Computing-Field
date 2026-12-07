#!/usr/bin/env python3
"""Regression tests for single-pass and resumable public source downloads."""
from __future__ import annotations

import tempfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_source as fetch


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


if __name__ == "__main__":
    test_resume_after_read_timeout()
    test_server_ignoring_range_restarts_cleanly()
    test_redirect_resolution_precedes_single_asset_transfer()
    print("Source download regression tests passed: resumable transfer, safe restart, single-pass redirect.")
