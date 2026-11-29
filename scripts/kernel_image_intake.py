#!/usr/bin/env python3
"""Inspect Android boot-family images and safely replace only a GKI boot kernel."""
from __future__ import annotations
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

PAGE_SIZE_V3 = 4096
BOOT_MAGIC = b"ANDROID!"
VENDOR_BOOT_MAGIC = b"VNDRBOOT"

def align(value: int, boundary: int) -> int:
    return (value + boundary - 1) // boundary * boundary

def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def inspect(path: Path) -> dict:
    if not path.is_file():
        raise ValueError(f"Image does not exist: {path}")
    size = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(4096)
        stream.seek(max(0, size - 64))
        footer = stream.read(64)
    result = {
        "filename": path.name, "size": size, "sha256": sha256(path),
        "magic": header[:8].decode("ascii", "replace"), "format": "unknown",
        "role": "unknown", "header_version": None, "page_size": None,
        "kernel_size": None, "ramdisk_size": None, "boot_signature_size": None,
        "has_avb_footer": footer[:4] == b"AVBf",
    }
    if header.startswith(VENDOR_BOOT_MAGIC):
        result.update({"format": "android-vendor-boot", "role": "vendor_boot"})
        if len(header) >= 12:
            result["header_version"] = struct.unpack_from("<I", header, 8)[0]
            result["page_size"] = struct.unpack_from("<I", header, 12)[0]
        return result
    if not header.startswith(BOOT_MAGIC):
        magic = header[:16]
        if magic[:4] == bytes.fromhex("3aff26ed"):
            result.update({"format": "android-sparse", "role": "sparse-partition"})
        elif len(header) > 1082 and header[1080:1082] == b"\x53\xef":
            result.update({"format": "ext4", "role": "filesystem"})
        elif magic.startswith(b"CrAU"):
            result.update({"format": "android-ota-payload", "role": "ota-payload"})
        elif magic.startswith(b"\x7fELF"):
            result.update({"format": "elf", "role": "binary"})
        elif magic.startswith(b"\x1f\x8b"):
            result.update({"format": "gzip", "role": "compressed-input"})
        elif magic.startswith(b"\xfd7zXZ\x00"):
            result.update({"format": "xz", "role": "compressed-input"})
        elif magic.startswith(b"\x28\xb5\x2f\xfd"):
            result.update({"format": "zstd", "role": "compressed-input"})
        elif magic.startswith(b"PK\x03\x04"):
            result.update({"format": "zip", "role": "archive"})
        return result
    version = struct.unpack_from("<I", header, 40)[0] if len(header) >= 44 else None
    result["format"] = "android-boot-image"
    result["header_version"] = version
    if version in (3, 4):
        if len(header) < 24:
            raise ValueError("Truncated Android boot v3/v4 header.")
        kernel_size, ramdisk_size, os_version = struct.unpack_from("<III", header, 8)
        header_size = struct.unpack_from("<I", header, 20)[0]
        result.update({"page_size": PAGE_SIZE_V3, "kernel_size": kernel_size,
                       "ramdisk_size": ramdisk_size, "os_version": os_version,
                       "header_size": header_size})
        if version == 4 and len(header) >= 1584:
            result["boot_signature_size"] = struct.unpack_from("<I", header, 1580)[0]
        if kernel_size > 0:
            result["role"] = "boot"
        elif ramdisk_size > 0:
            result["role"] = "init_boot"
        else:
            result["role"] = "empty-boot-image"
    elif version in (0, 1, 2):
        if len(header) < 40:
            raise ValueError("Truncated Android boot v0/v1/v2 header.")
        kernel_size = struct.unpack_from("<I", header, 8)[0]
        ramdisk_size = struct.unpack_from("<I", header, 16)[0]
        page_size = struct.unpack_from("<I", header, 36)[0]
        result.update({"page_size": page_size, "kernel_size": kernel_size, "ramdisk_size": ramdisk_size})
        result["role"] = "boot" if kernel_size else ("init_boot" if ramdisk_size else "empty-boot-image")
    else:
        result["role"] = "android-boot-unknown"
    return result

def validate_role(info: dict, expected: str) -> None:
    if not expected or expected == "auto":
        return
    actual = info.get("role", "")
    aliases = {"recovery": {"boot", "recovery"}, "vendor_kernel_boot": {"boot", "vendor_kernel_boot"}}
    allowed = aliases.get(expected, {expected})
    if actual not in allowed:
        raise ValueError(
            f"Selected {expected}.img but image contents identify it as {actual} "
            f"({info.get('format')}, header v{info.get('header_version')}). "
            "The builder does not trust filenames over image headers."
        )

def unpack_kernel_payload(path: Path, info: dict, output: Path) -> None:
    if info.get("format") != "android-boot-image" or info.get("header_version") not in (3, 4):
        raise ValueError("Kernel extraction currently requires Android boot header v3/v4.")
    kernel_size = int(info.get("kernel_size") or 0)
    if kernel_size <= 0:
        raise ValueError("This is an init_boot-style ramdisk image. It has no kernel payload to extract.")
    page = int(info.get("page_size") or PAGE_SIZE_V3)
    offset, end = page, page + kernel_size
    if end > path.stat().st_size:
        raise ValueError("Kernel payload length exceeds the image size.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with path.open("rb") as source, output.open("wb") as target:
        source.seek(offset)
        remaining = kernel_size
        while remaining:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ValueError("Unexpected end of image while extracting its kernel.")
            target.write(chunk)
            remaining -= len(chunk)

def repack_v3_v4(boot_path: Path, kernel_path: Path, output_path: Path) -> dict:
    info = inspect(boot_path)
    if info["format"] != "android-boot-image" or info["header_version"] not in (3, 4):
        raise ValueError("Safe repacking is supported only for Android boot header v3/v4 GKI images.")
    if info["role"] != "boot" or int(info.get("kernel_size") or 0) <= 0:
        raise ValueError("The supplied image is not a kernel-bearing boot.img. init_boot.img contains the generic ramdisk, not the kernel.")
    if info.get("has_avb_footer"):
        raise ValueError("The stock boot image has an AVB footer. Repacking would invalidate OEM Verified Boot metadata; the original was preserved and the compiled kernel will be delivered separately.")
    signature_size = int(info.get("boot_signature_size") or 0)
    if signature_size:
        raise ValueError("The v4 GKI boot image contains a boot signature. The builder cannot recreate Google's GKI certification signature, so it will not emit a misleading signed image.")
    kernel = kernel_path.read_bytes()
    if not kernel:
        raise ValueError("The compiled kernel file is empty.")
    page = int(info["page_size"] or PAGE_SIZE_V3)
    original_kernel_size = int(info["kernel_size"])
    ramdisk_size = int(info["ramdisk_size"] or 0)
    ramdisk_start = page + align(original_kernel_size, page)
    ramdisk_end = ramdisk_start + ramdisk_size
    if ramdisk_end > boot_path.stat().st_size:
        raise ValueError("The original ramdisk extends beyond the supplied boot image.")
    with boot_path.open("rb") as source:
        header = bytearray(source.read(page))
        source.seek(ramdisk_start)
        ramdisk = source.read(ramdisk_size)
        source.seek(align(ramdisk_end, page))
        trailing = source.read()
    struct.pack_into("<I", header, 8, len(kernel))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as target:
        target.write(header)
        target.write(kernel)
        target.write(b"\x00" * (align(len(kernel), page) - len(kernel)))
        target.write(ramdisk)
        target.write(b"\x00" * (align(len(ramdisk), page) - len(ramdisk)))
        target.write(trailing)
    rebuilt = inspect(output_path)
    return {
        "output": str(output_path), "output_size": output_path.stat().st_size,
        "output_sha256": sha256(output_path), "original_kernel_size": original_kernel_size,
        "new_kernel_size": len(kernel), "ramdisk_preserved": len(ramdisk) == ramdisk_size,
        "header_version": rebuilt["header_version"], "avb_signed": False, "flash_ready": False,
        "note": "Kernel payload replaced; original ramdisk/header retained. This image is not OEM AVB-signed. Verify bootloader/AVB requirements before use."
    }

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="")
    parser.add_argument("--expected-role", default="auto")
    parser.add_argument("--report", default="")
    parser.add_argument("--extract-kernel", default="")
    parser.add_argument("--repack-boot-image", default="")
    parser.add_argument("--kernel-image", default="")
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    report = {}
    if args.image:
        image_path = Path(args.image)
        report = inspect(image_path)
        validate_role(report, args.expected_role)
        if args.extract_kernel:
            unpack_kernel_payload(image_path, report, Path(args.extract_kernel))
            report["extracted_kernel"] = args.extract_kernel
        print(json.dumps(report, indent=2))
    if args.repack_boot_image:
        if not args.kernel_image or not args.output:
            raise ValueError("--repack-boot-image requires --kernel-image and --output.")
        repack = repack_v3_v4(Path(args.repack_boot_image), Path(args.kernel_image), Path(args.output))
        report["repack"] = repack
        print(json.dumps(repack, indent=2))
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, struct.error) as error:
        print("KERNEL IMAGE INTAKE ERROR: " + str(error), file=sys.stderr)
        raise SystemExit(2)
