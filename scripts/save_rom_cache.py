#!/usr/bin/env python3
"""Create a compact, reusable private Jarvis cache from an Android ROM dissection."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import zipfile
from pathlib import Path

KEEP_PARTITIONS = {
    "boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "recovery",
    "dtbo", "dtb", "vendor_dlkm", "system_dlkm", "odm_dlkm", "vbmeta", "vbmeta_system", "vbmeta_vendor",
}
KEEP_METADATA = {
    ".jarvis-rom-cache.json", "rom-dissection-report.json", "rom-reference-manifest.json",
    "kernel-input-inspection.json", "input-inspection.json", "metadata", "payload_properties.txt", "build.prop",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def partition_name(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".img"):
        name = name[:-4]
    if name in KEEP_PARTITIONS:
        return name
    return ""


def add_file(items: dict[str, Path], archive_name: str, source: Path) -> None:
    if source.is_file():
        items[archive_name] = source


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom-root", required=True)
    parser.add_argument("--analysis-root", required=True)
    parser.add_argument("--source-metadata", required=True)
    parser.add_argument("--device", default="unknown")
    parser.add_argument("--output", required=True)
    parser.add_argument("--max-bytes", type=int, default=650 * 1024 * 1024)
    args = parser.parse_args()

    rom_root = Path(args.rom_root).resolve()
    analysis_root = Path(args.analysis_root).resolve()
    source_meta_path = Path(args.source_metadata).resolve()
    output = Path(args.output).resolve()
    report_path = analysis_root / "rom-dissection-report.json"
    if not rom_root.is_dir() or not report_path.is_file():
        raise SystemExit("A completed ROM dissection report and preserved ROM reference directory are required.")

    report = json.loads(report_path.read_text(encoding="utf-8"))
    source_meta = json.loads(source_meta_path.read_text(encoding="utf-8")) if source_meta_path.is_file() else {}
    items: dict[str, Path] = {}

    # Keep just the boot-chain and kernel-module partitions. Large OS partitions
    # and payload.bin are intentionally not duplicated into this compact cache.
    for path in rom_root.rglob("*"):
        if not path.is_file():
            continue
        name = partition_name(path)
        if name:
            add_file(items, "rom-reference/partitions/" + name + ".img", path)
        elif path.name.lower() in KEEP_METADATA:
            add_file(items, "rom-reference/metadata/" + path.name, path)

    # A payload.bin or super.img may have yielded the partition images only in
    # the dissection workspace. Copy those relevant images into the reusable set.
    for image in report.get("partition_images", []):
        path = Path(str(image.get("path", "")))
        part = str(image.get("partition_hint") or "")
        header_role = str((image.get("header") or {}).get("role") or "")
        if not part and header_role in KEEP_PARTITIONS:
            part = header_role
        if not part and image.get("role") in KEEP_PARTITIONS:
            part = str(image["role"])
        if not part:
            part = partition_name(path)
        if part in KEEP_PARTITIONS and path.is_file():
            add_file(items, "rom-reference/partitions/" + part + ".img", path)

    # Keep the extracted kernel payloads, embedded config, boot/ramdisk pieces,
    # and module files. This allows later jobs to inspect the exact same binaries
    # without downloading and unpacking the original ROM again.
    for folder, prefix in (
        (analysis_root / "unpacked-images", "analysis/unpacked-images"),
        (analysis_root / "kernel-evidence", "analysis/kernel-evidence"),
        (analysis_root / "ramdisks", "analysis/ramdisks"),
        (analysis_root / "dtbos", "analysis/dtbos"),
    ):
        if folder.exists():
            for path in folder.rglob("*"):
                if path.is_file():
                    add_file(items, prefix + "/" + path.relative_to(folder).as_posix(), path)

    module_root = analysis_root / "filesystem"
    if module_root.exists():
        for path in module_root.rglob("*"):
            if not path.is_file():
                continue
            lower = path.name.lower()
            if path.suffix.lower() == ".ko" or lower in {
                "modules.dep", "modules.load", "modules.blocklist",
                "modules.alias", "modules.softdep", "modules.order",
            }:
                add_file(items, "analysis/modules/" + path.relative_to(module_root).as_posix(), path)

    add_file(items, "rom-reference/rom-dissection-report.json", report_path)
    if (rom_root / "rom-reference-manifest.json").is_file():
        add_file(items, "rom-reference/rom-reference-manifest.json", rom_root / "rom-reference-manifest.json")
    if (rom_root / "kernel-input-inspection.json").is_file():
        add_file(items, "rom-reference/kernel-input-inspection.json", rom_root / "kernel-input-inspection.json")

    boot_family = {"boot.img", "init_boot.img", "vendor_boot.img", "vendor_kernel_boot.img", "recovery.img"}
    if not any(Path(name).name in boot_family for name in items):
        raise SystemExit("The dissection did not recover any boot-family partition; refusing to save an incomplete kernel cache.")
    source_discovery = source_meta.get("source_discovery", {})
    recommended = report.get("recommended_source") or {}
    cache_manifest = {
        "format": "jarvis-rom-cache-v1",
        "device": args.device,
        "kernel_release_candidates": report.get("kernel_release_candidates", []),
        "recommended_source": recommended,
        "resolved_source": source_discovery,
        "source_revision_or_digest": source_meta.get("source_revision_or_digest", ""),
        "source_url_redacted": source_meta.get("source_url_redacted", ""),
        "source_ref_requested": source_meta.get("source_ref_requested", ""),
        "included_partitions": sorted({
            Path(name).stem for name in items if name.startswith("rom-reference/partitions/")
        }),
        "included_file_count": len(items),
        "note": "Reusable extraction cache. It contains the kernel boot chain, extracted kernel/config/ramdisk evidence and relevant module metadata. Large system/vendor/payload/super images are omitted because they are not needed for ordinary kernel-source patching. The original source archive, when separately saved, remains an independent immutable input."
    }
    manifest_path = analysis_root / ".jarvis-rom-cache.json"
    manifest_path.write_text(json.dumps(cache_manifest, indent=2), encoding="utf-8")
    items["rom-reference/metadata/.jarvis-rom-cache.json"] = manifest_path

    estimated = sum(path.stat().st_size for path in items.values())
    if estimated > args.max_bytes:
        raise SystemExit(
            f"Reusable ROM cache would be {estimated} bytes, above the {args.max_bytes}-byte private-cache limit. "
            "Original saved source and build reports remain available separately."
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for name, path in sorted(items.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info._compresslevel = 6
            info.external_attr = 0o100644 << 16
            with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                import shutil
                shutil.copyfileobj(source, target, length=1024 * 1024)
    if output.stat().st_size > args.max_bytes:
        output.unlink(missing_ok=True)
        raise SystemExit("Compressed ROM cache exceeded the private-cache size limit.")
    print(json.dumps({
        "status": "ready",
        "cache_file": output.name,
        "size": output.stat().st_size,
        "sha256": sha256(output),
        "partitions": cache_manifest["included_partitions"],
        "files": len(items),
        "kernel_releases": cache_manifest["kernel_release_candidates"],
        "recommended_source": recommended,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
