#!/usr/bin/env python3
"""Inspect and safely unpack Android boot/OTA images found in any builder source.

This is an additive intake stage: it never flashes, boots, executes or patches an
uploaded image. It preserves the original image and emits an auditable manifest.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import lzma
import os
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

PAYLOAD_DUMPER_VERSION = "2.1.0"
PAYLOAD_DUMPER_URL = (
    "https://github.com/ssut/payload-dumper-go/releases/download/2.1.0/"
    "payload-dumper-go_2.1.0_linux_amd64.tar.gz"
)
PAYLOAD_DUMPER_SHA256 = "bbbb53a71955c69272afdef7bc7e83a1bb1770f453d0c21dcaf61a3ba0463c11"
MAX_INPUT_BYTES = 6 * 1024 * 1024 * 1024
MAX_IMAGE_BYTES = 1024 * 1024 * 1024
IMAGE_NAMES = {
    "boot.img", "init_boot.img", "vendor_boot.img", "vendor_kernel_boot.img",
    "recovery.img", "dtbo.img", "vbmeta.img", "vbmeta_system.img",
    "vbmeta_vendor.img", "super.img",
}
SKIP_DIRS = {".git", ".repo", "node_modules", "out", ".gradle", "build",
             ".jarvis-inspection", "vendor", "system", "product", "system_ext",
             "system_dlkm", "vendor_dlkm", "obj", "dist", "target"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def signature(path: Path) -> dict:
    size = path.stat().st_size
    with path.open("rb") as stream:
        head = stream.read(4096)
        stream.seek(1080)
        ext4_magic = stream.read(2)
    if head.startswith(b"ANDROID!"):
        kind = "android-boot-image"
    elif head.startswith(b"VNDRBOOT"):
        kind = "android-vendor-boot-image"
    elif head.startswith(b"CrAU"):
        kind = "android-ota-payload"
    elif head[:4] == b"\x3a\xff\x26\xed":
        kind = "android-sparse-image"
    elif ext4_magic == b"\x53\xef":
        kind = "ext4-filesystem-image"
    elif head.startswith(b"AVB0"):
        kind = "android-vbmeta"
    elif head.startswith(b"PK\x03\x04"):
        kind = "zip-container"
    elif head.startswith(b"\x7fELF"):
        kind = "elf-binary"
    elif head.startswith(b"\x1f\x8b"):
        kind = "gzip-stream"
    elif head.startswith(b"\x28\xb5\x2f\xfd"):
        kind = "zstd-stream"
    elif head.startswith(b"\x04\x22\x4d\x18"):
        kind = "lz4-frame"
    else:
        kind = "unknown-binary"
    return {"kind": kind, "size": size, "sha256": sha256_file(path)}


def safe_member_path(name: str) -> PurePosixPath:
    p = PurePosixPath(name.replace("\\", "/"))
    if p.is_absolute() or not p.parts or any(x in {"", ".", ".."} for x in p.parts):
        raise ValueError("unsafe archive path")
    return p


def list_archive_images(path: Path) -> list[str]:
    found = []
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                try:
                    safe_member_path(info.filename)
                except ValueError:
                    continue
                if info.filename.rsplit("/", 1)[-1].lower() in IMAGE_NAMES or info.filename.lower().endswith("/payload.bin"):
                    found.append(info.filename)
    elif tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as tf:
            for item in tf:
                try:
                    safe_member_path(item.name)
                except ValueError:
                    continue
                if item.isfile() and (item.name.rsplit("/", 1)[-1].lower() in IMAGE_NAMES or item.name.lower().endswith("/payload.bin")):
                    found.append(item.name)
    return found


def is_image_candidate_name(name: str) -> bool:
    lower = name.lower()
    suffixes = (".img", ".bin", ".payload", ".img.gz", ".img.xz", ".img.lz4",
                ".img.zst", ".bin.gz", ".bin.xz", ".bin.lz4", ".bin.zst",
                ".payload.gz", ".payload.xz", ".payload.lz4", ".payload.zst")
    if lower in IMAGE_NAMES or lower == "payload.bin":
        return True
    stripped = lower
    for suffix in (".gz", ".xz", ".lz4", ".zst"):
        if stripped.endswith(suffix):
            stripped = stripped[:-len(suffix)]
            break
    return stripped in IMAGE_NAMES or stripped == "payload.bin" or lower.endswith(suffixes)


def find_candidates(root: Path) -> list[Path]:
    results = []
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (Path(base) / d).is_symlink()]
        depth = len(Path(base).relative_to(root).parts)
        if depth > 14:
            dirs[:] = []
            continue
        for name in files:
            path = Path(base) / name
            if path.is_symlink() or not path.is_file() or not is_image_candidate_name(name):
                continue
            try:
                size = path.stat().st_size
                if 0 < size <= MAX_INPUT_BYTES:
                    results.append(path)
            except OSError:
                pass
            if len(results) >= 1000:
                return results
    return results


def decompress_image_candidate(path: Path, output: Path, tools: dict) -> tuple[Path, dict] | None:
    lower = path.name.lower()
    suffix = next((ext for ext in (".gz", ".xz", ".lz4", ".zst") if lower.endswith(ext)), "")
    if not suffix:
        return None
    stem = path.name[:-len(suffix)]
    target_dir = output / ("decompressed-" + hashlib.sha256(str(path).encode()).hexdigest()[:10])
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / stem
    if suffix == ".gz":
        opener = gzip.open
        total = 0
        with opener(path, "rb") as source, target.open("wb") as dest:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                limit = MAX_INPUT_BYTES if stem.lower() == "payload.bin" else MAX_IMAGE_BYTES
                if total > limit:
                    raise ValueError("decompressed image exceeds the configured safety limit")
                dest.write(chunk)
    elif suffix == ".xz":
        total = 0
        with lzma.open(path, "rb") as source, target.open("wb") as dest:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                limit = MAX_INPUT_BYTES if stem.lower() == "payload.bin" else MAX_IMAGE_BYTES
                if total > limit:
                    raise ValueError("decompressed image exceeds the configured safety limit")
                dest.write(chunk)
    else:
        tool = tools.get("zstd" if suffix == ".zst" else "lz4")
        if not tool:
            return None
        command = ([tool, "-d", "-q", "-f", "-o", str(target), str(path)] if suffix == ".zst"
                   else [tool, "-d", "-q", "-f", str(path), str(target)])
        run_checked(command, timeout=900)
        limit = MAX_INPUT_BYTES if stem.lower() == "payload.bin" else MAX_IMAGE_BYTES
        if target.stat().st_size > limit:
            target.unlink(missing_ok=True)
            raise ValueError("decompressed image exceeds the configured safety limit")
    info = signature(target)
    return target, {"source": str(path), "decompressed_to": str(target), "format": suffix,
                    "kind": info["kind"], "size": info["size"], "sha256": info["sha256"]}


def expand_nested_archives(root: Path, output: Path, max_archives: int = 20, max_depth: int = 5) -> list[dict]:
    """Extract nested ZIP/TAR containers to a bounded inspection tree, never over the source tree."""
    found = []
    visited = set()
    queue = [(root, 0)]
    while queue and len(visited) < max_archives:
        current, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        for base, dirs, files in os.walk(current, followlinks=False):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (Path(base) / d).is_symlink()]
            for name in files:
                path = Path(base) / name
                if path in visited or path.is_symlink() or not path.is_file():
                    continue
                lower = name.lower()
                if not (lower.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2"))):
                    continue
                visited.add(path)
                if len(visited) > max_archives:
                    break
                target = output / ("nested-" + hashlib.sha256(str(path).encode()).hexdigest()[:12])
                try:
                    if zipfile.is_zipfile(path):
                        with zipfile.ZipFile(path) as archive:
                            infos = archive.infolist()
                            if len(infos) > 50000 or sum(x.file_size for x in infos) > 3 * 1024 * 1024 * 1024:
                                raise ValueError("nested ZIP exceeds entry or expanded-size limits")
                            for item in infos:
                                rel = safe_member_path(item.filename)
                                mode = (item.external_attr >> 16) & 0o170000
                                if mode == stat.S_IFLNK:
                                    raise ValueError("nested ZIP contains a symbolic link")
                            target.mkdir(parents=True, exist_ok=True)
                            archive.extractall(target)
                    else:
                        with tarfile.open(path, "r:*") as archive:
                            members = archive.getmembers()
                            if len(members) > 50000 or sum(max(0, x.size) for x in members) > 3 * 1024 * 1024 * 1024:
                                raise ValueError("nested TAR exceeds entry or expanded-size limits")
                            for item in members:
                                safe_member_path(item.name)
                                if item.issym() or item.islnk() or item.isdev():
                                    raise ValueError("nested TAR contains a link or device")
                            target.mkdir(parents=True, exist_ok=True)
                            archive.extractall(target, members=members)
                    found.append({"archive": str(path), "status": "extracted", "output": str(target)})
                    queue.append((target, depth + 1))
                except Exception as exc:
                    found.append({"archive": str(path), "status": "skipped", "reason": str(exc)[:700]})
    return found


def run_checked(command: list[str], timeout: int = 900) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError((result.stdout + "\n" + result.stderr)[-2500:].strip() or
                           "command exited with status " + str(result.returncode))
    return (result.stdout + "\n" + result.stderr).strip()


def payload_dumper(cache: Path) -> Path:
    binary = cache / "payload-dumper-go"
    if binary.is_file() and os.access(binary, os.X_OK):
        return binary
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / "payload-dumper-go.tar.gz"
    request = urllib.request.Request(PAYLOAD_DUMPER_URL, headers={"User-Agent": "Jarvis-Android-Image-Intake/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as out:
        total = 0
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > 32 * 1024 * 1024:
                raise RuntimeError("Pinned payload-dumper-go release exceeded the expected download size.")
            out.write(block)
    actual = sha256_file(archive)
    if actual != PAYLOAD_DUMPER_SHA256:
        raise RuntimeError("payload-dumper-go checksum mismatch; refusing to execute the downloaded helper.")
    with tarfile.open(archive, "r:gz") as tf:
        members = [m for m in tf.getmembers() if Path(m.name).name == "payload-dumper-go" and m.isfile()]
        if len(members) != 1 or members[0].size > 32 * 1024 * 1024:
            raise RuntimeError("Pinned payload-dumper-go archive did not contain one expected executable.")
        member = members[0]
        source = tf.extractfile(member)
        if source is None:
            raise RuntimeError("Could not read the pinned payload-dumper-go executable.")
        with binary.open("wb") as out:
            shutil.copyfileobj(source, out, 1024 * 1024)
    binary.chmod(0o700)
    archive.unlink(missing_ok=True)
    return binary


def extract_newc(path: Path, output: Path) -> dict:
    """Extract only regular files and directories from a newc cpio archive."""
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("ramdisk archive exceeds the bounded extraction limit")
    data = path.read_bytes()
    offset = 0
    files, skipped = [], []
    output.mkdir(parents=True, exist_ok=True)
    while offset + 110 <= len(data):
        header = data[offset:offset + 110]
        if header[:6] not in (b"070701", b"070702"):
            break
        try:
            fields = [int(header[6 + i * 8:14 + i * 8], 16) for i in range(13)]
        except ValueError:
            break
        mode, filesize, namesize = fields[1], fields[6], fields[11]
        offset += 110
        if namesize <= 0 or namesize > 4096 or offset + namesize > len(data):
            break
        name = data[offset:offset + namesize - 1].decode("utf-8", "replace")
        offset = (offset + namesize + 3) & ~3
        if name == "TRAILER!!!":
            break
        if filesize > MAX_IMAGE_BYTES or offset + filesize > len(data):
            skipped.append({"path": name, "reason": "invalid or oversized entry"})
            break
        body = data[offset:offset + filesize]
        offset = (offset + filesize + 3) & ~3
        try:
            rel = safe_member_path(name)
        except ValueError:
            skipped.append({"path": name, "reason": "unsafe path"})
            continue
        target = output.joinpath(*rel.parts)
        file_type = stat.S_IFMT(mode)
        if file_type == stat.S_IFDIR:
            target.mkdir(parents=True, exist_ok=True)
        elif file_type == stat.S_IFREG:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            target.chmod(0o600)
            files.append({"path": str(rel), "size": len(body)})
        else:
            skipped.append({"path": name, "reason": "links/devices/special files are not extracted"})
    return {"files": files, "skipped": skipped}


def unpack_ramdisk(ramdisk: Path, output: Path, tools: dict) -> dict:
    raw = ramdisk
    header = raw.read_bytes()[:4]
    temp = None
    if header.startswith(b"\x1f\x8b"):
        temp = output / "ramdisk.cpio"
        with gzip.open(raw, "rb") as src, temp.open("wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
    elif header == b"\x04\x22\x4d\x18":
        if not tools.get("lz4"):
            return {"status": "lz4-tool-unavailable"}
        temp = output / "ramdisk.cpio"
        run_checked([tools["lz4"], "-d", "-f", str(raw), str(temp)])
    elif header in (b"\x02\x21\x4c\x18", b"\x03\x22\x4d\x18"):
        if not tools.get("lz4"):
            return {"status": "lz4-tool-unavailable"}
        temp = output / "ramdisk.cpio"
        run_checked([tools["lz4"], "-d", "-l", "-f", str(raw), str(temp)])
    else:
        # Some legacy ramdisks are plain cpio archives.
        temp = raw
    with temp.open("rb") as stream:
        magic = stream.read(6)
    if magic not in (b"070701", b"070702"):
        return {"status": "ramdisk-compression-or-format-not-recognized"}
    result = extract_newc(temp, output / "ramdisk-root")
    result["status"] = "extracted"
    if temp != raw:
        temp.unlink(missing_ok=True)
    return result


def inspect_boot_image(path: Path, output: Path, tools: dict) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    unpack = tools.get("unpack_bootimg")
    if not unpack:
        return {"status": "unpack_bootimg-not-installed", "original": str(path)}
    command = [unpack, "--boot_img", str(path), "--out", str(output)]
    details = run_checked(command, timeout=120)
    components = []
    for child in sorted(output.iterdir()):
        if child.is_file():
            components.append({"name": child.name, "size": child.stat().st_size,
                               "sha256": sha256_file(child)})
    ramdisk = output / "ramdisk"
    if not ramdisk.is_file():
        # Vendor boot header v4 exports multiple vendor_ramdiskNN fragments.
        ramdisk_candidates = sorted(output.glob("vendor_ramdisk*"))
        ramdisk_report = []
        for item in ramdisk_candidates:
            if item.is_file():
                ramdisk_report.append({"name": item.name,
                                       **unpack_ramdisk(item, output / (item.stem + "-expanded"), tools)})
    else:
        ramdisk_report = unpack_ramdisk(ramdisk, output, tools)
    return {"status": "unpacked", "details": details[-5000:],
            "components": components, "ramdisk": ramdisk_report}


def convert_sparse(path: Path, output: Path, tools: dict) -> dict:
    simg2img = tools.get("simg2img")
    if not simg2img:
        return {"status": "simg2img-not-installed"}
    output.mkdir(parents=True, exist_ok=True)
    converted = output / (path.stem + ".raw.img")
    run_checked([simg2img, str(path), str(converted)], timeout=900)
    return {"status": "converted", "raw_image": str(converted),
            "size": converted.stat().st_size, "sha256": sha256_file(converted)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--tools", default="/usr/bin")
    parser.add_argument("--max-files", type=int, default=1000)
    args = parser.parse_args()
    root = Path(args.root).resolve()
    output = Path(args.output).resolve()
    if not root.is_dir():
        raise SystemExit("SOURCE INTAKE ERROR: source root is not a directory.")
    output.mkdir(parents=True, exist_ok=True)
    tools_root = Path(args.tools)
    tool = lambda name: shutil.which(name) or (str(tools_root / name) if (tools_root / name).is_file() else "")
    tool_map = {"unpack_bootimg": tool("unpack_bootimg"), "simg2img": tool("simg2img"),
                "lz4": tool("lz4"), "zstd": tool("zstd")}
    nested_archives = expand_nested_archives(root, output / "nested-archives")
    # Extract supported compressed image files outside the original source tree.
    decompressed = []
    initial_candidates = find_candidates(root)
    for candidate in initial_candidates:
        try:
            item = decompress_image_candidate(candidate, output / "decompressed-images", tool_map)
            if item:
                decompressed.append(item[1])
        except Exception as exc:
            decompressed.append({"source": str(candidate), "status": "error", "error": str(exc)[:700]})
    candidates = (initial_candidates + find_candidates(output))[:max(1, min(args.max_files, 1000))]
    report = {"schema_version": 1, "source_root": str(root), "images": [],
              "payloads": [], "nested_archives": nested_archives,
              "decompressed_images": decompressed, "warnings": [],
              "build_state": "source-not-classified"}
    payloads = [p for p in candidates if p.name.lower() == "payload.bin" and signature(p)["kind"] == "android-ota-payload"]
    boot_images = [p for p in candidates if signature(p)["kind"] in {
        "android-boot-image", "android-vendor-boot-image"
    }]
    if payloads:
        try:
            dumper = payload_dumper(Path(tempfile.gettempdir()) / "jarvis-tools")
            for payload in payloads:
                target = output / ("payload-" + payload.parent.name)
                target.mkdir(parents=True, exist_ok=True)
                # Request only boot-chain partitions. Large system/vendor images are not needed for boot-image discovery.
                result = run_checked([str(dumper), "-q", "-o", str(target), "-p",
                                      "boot,init_boot,vendor_boot,vendor_kernel_boot,dtbo,recovery,vbmeta,vbmeta_system,vbmeta_vendor",
                                      str(payload)], timeout=1800)
                report["payloads"].append({"file": str(payload.relative_to(root)),
                                           "status": "extracted", "output": str(target),
                                           "details": result[-5000:]})
            boot_images.extend(p for p in target.rglob("*.img") if signature(p)["kind"] in {
                "android-boot-image", "android-vendor-boot-image"})
        except Exception as exc:
            report["warnings"].append("payload.bin extraction: " + str(exc)[:1200])
    unique = []
    seen = set()
    for image in boot_images:
        if image not in seen:
            seen.add(image)
            unique.append(image)
    for image in unique:
        sig = signature(image)
        name = image.name.lower()
        dest = output / (image.stem + "-" + sig["sha256"][:10])
        try:
            details = inspect_boot_image(image, dest, tool_map)
            report["images"].append({"file": str(image.relative_to(root)) if image.is_relative_to(root) else str(image),
                                     "partition_hint": name, **sig, "inspection": details})
        except Exception as exc:
            report["images"].append({"file": str(image), "partition_hint": name, **sig,
                                     "inspection": {"status": "inspection-error", "error": str(exc)[:1200]}})
    for path in candidates:
        sig = signature(path)
        if sig["kind"] == "android-sparse-image":
            try:
                report.setdefault("sparse_images", []).append({
                    "file": str(path.relative_to(root)),
                    **sig,
                    "conversion": convert_sparse(path, output / ("sparse-" + path.stem), tool_map)
                })
            except Exception as exc:
                report.setdefault("sparse_images", []).append({
                    "file": str(path), **sig, "conversion": {"status": "error", "error": str(exc)[:1000]}
                })
    if report["images"]:
        report["build_state"] = "boot-reference-images-found"
    elif report["payloads"]:
        report["build_state"] = "ota-partitions-extracted"
    elif candidates:
        report["build_state"] = "non-boot-binary-files-found"
    else:
        report["build_state"] = "no-android-image-found"
    manifest = output / "android-image-intake.json"
    manifest.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("SOURCE INTAKE ERROR: " + str(exc)[:1500], file=sys.stderr)
        raise SystemExit(2)
