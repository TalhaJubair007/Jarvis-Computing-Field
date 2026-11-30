#!/usr/bin/env python3
"""Upload a generated ROM cache into Jarvis private storage using a short-lived signed URL."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CHUNK_BYTES = 10 * 1024 * 1024


def request_json(url: str, payload: dict | None = None, data: bytes | None = None) -> dict:
    headers = {"Accept": "application/json", "User-Agent": "Jarvis-ROM-Cache-Uploader/1.0"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    else:
        headers["Content-Type"] = "application/octet-stream"
        body = data or b""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            raw = response.read(2 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        raise RuntimeError(f"Private ROM cache endpoint returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Could not reach Jarvis private ROM cache endpoint: {exc}") from exc
    try:
        result = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise RuntimeError("Jarvis ROM cache endpoint returned a non-JSON response.") from exc
    if not isinstance(result, dict) or result.get("error"):
        raise RuntimeError(str(result.get("error") if isinstance(result, dict) else result))
    return result


def path_url(base: str, action: str, part: int | None = None) -> str:
    parsed = urllib.parse.urlsplit(base)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if part is not None:
        query.append(("part", str(part)))
    return urllib.parse.urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path.rstrip("/") + "/" + action,
        urllib.parse.urlencode(query), ""
    ))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True)
    parser.add_argument("--url", required=True, help="Short-lived signed Jarvis cache endpoint; never logged.")
    args = parser.parse_args()
    path = Path(args.file)
    base = args.url.strip()
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.path.startswith("/rom-cache-upload/"):
        raise SystemExit("A valid HTTPS Jarvis signed ROM cache endpoint is required.")
    size = path.stat().st_size
    if size <= 0 or size > 700 * 1024 * 1024:
        raise SystemExit("Generated ROM cache must be between 1 byte and 700 MiB.")
    session = request_json(path_url(base, "session"), {
        "filename": path.name,
        "size": size,
        "sha256": sha256(path),
    })
    if session.get("finalized"):
        print(json.dumps({"status": "already-saved", "id": session.get("id"), "filename": path.name}))
        return 0
    upload_id = session.get("id")
    chunk_bytes = int(session.get("chunkBytes") or CHUNK_BYTES)
    parts = session.get("parts") or []
    if not upload_id or chunk_bytes != CHUNK_BYTES or len(parts) != (size + CHUNK_BYTES - 1) // CHUNK_BYTES:
        raise RuntimeError("Jarvis returned an invalid ROM cache upload manifest.")
    with path.open("rb") as source:
        for part in parts:
            number = int(part["partNumber"])
            amount = int(part["size"])
            source.seek(number * CHUNK_BYTES)
            chunk = source.read(amount)
            if len(chunk) != amount:
                raise RuntimeError(f"ROM cache changed while reading chunk {number}.")
            digest = hashlib.sha256(chunk).hexdigest()
            if part.get("completed"):
                if not part.get("sha256") or part["sha256"] != digest:
                    raise RuntimeError(f"Saved ROM cache chunk {number} differs from this retry. The existing archive was left untouched.")
                continue
            reply = request_json(path_url(base, "chunk", number), data=chunk)
            if not reply.get("uploaded") or reply.get("sha256") != digest:
                raise RuntimeError(f"Jarvis did not confirm SHA-256 for ROM cache chunk {number}.")
            print(f"Verified private cache chunk {number + 1}/{len(parts)}")
    saved = request_json(path_url(base, "finalize"), {"id": upload_id})
    if not saved.get("finalized") or saved.get("id") != upload_id:
        raise RuntimeError("Jarvis did not finalize the private ROM cache.")
    print(json.dumps({
        "status": "saved",
        "id": upload_id,
        "filename": saved.get("filename", path.name),
        "size": saved.get("size", size),
        "checksum": saved.get("checksum", ""),
        "file_sha256": sha256(path),
    }, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("ROM CACHE SAVE ERROR: " + str(exc), file=sys.stderr)
        raise SystemExit(2)
