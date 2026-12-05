#!/usr/bin/env python3
"""Reduce an extracted ROM to the boot-chain evidence needed for kernel work."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

KEEP_IMAGES = {
    "boot.img",
    "init_boot.img",
    "vendor_boot.img",
    "vendor_kernel_boot.img",
    "recovery.img",
    "dtbo.img",
    "dtb.img",
}
KEEP_METADATA = {
    "rom-dissection-report.json",
    "rom-reference-manifest.json",
    "kernel-input-inspection.json",
    "input-inspection.json",
    "compaction-report.json",
}
MAX_IMAGE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024


def copy_candidate(source: Path, destination: Path, files: dict, skipped: list) -> None:
    if not source.is_file():
        return
    name = source.name.lower()
    if name not in KEEP_IMAGES:
        return
    size = source.stat().st_size
    if size <= 0 or size > MAX_IMAGE_BYTES:
        skipped.append({"file": str(source), "bytes": size, "reason": "image-size-limit"})
        return
    existing = files.get(name)
    # Prefer an image already in the root ROM-reference directory, then the
    # first valid partition recovered from payload.bin or super.img.
    if existing is not None:
        return
    files[name] = source


def compact(root: Path, report_path: Path | None) -> dict:
    if not root.is_dir():
        raise SystemExit("ROM reference directory does not exist: " + str(root))

    files: dict[str, Path] = {}
    metadata: dict[str, Path] = {}
    skipped: list[dict] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        lower = path.name.lower()
        if lower in KEEP_IMAGES:
            copy_candidate(path, root / lower, files, skipped)
        elif lower in KEEP_METADATA and path.stat().st_size <= 8 * 1024 * 1024:
            metadata[lower] = path

    report = {}
    if report_path and report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = {}

    # Partitions extracted from payload.bin/super.img live in the analysis
    # workspace, not necessarily in the original archive reference folder.
    for item in report.get("partition_images", []):
        if not isinstance(item, dict):
            continue
        partition = str(item.get("partition_hint") or "").lower()
        filename = str(item.get("filename_hint") or Path(str(item.get("path", ""))).name).lower()
        if partition and partition + ".img" in KEEP_IMAGES:
            candidate_name = partition + ".img"
        elif filename in KEEP_IMAGES:
            candidate_name = filename
        else:
            continue
        source = Path(str(item.get("path") or ""))
        if not source.is_absolute() and report_path:
            source = report_path.parent / source
        if source.is_file():
            copy_candidate(source, root / candidate_name, files, skipped)

    # Preserve the dissection report and small source/manifests only. The
    # payload.bin, super.img, system/vendor/product partitions and their
    # extracted filesystem trees are not build inputs and must not be uploaded.
    if report_path and report_path.is_file():
        metadata["rom-dissection-report.json"] = report_path

    # Existing Jarvis cache evidence is intentionally compact and useful for
    # later source upgrades. Keep only that evidence and its cache manifest.
    cache_manifest = root / "metadata" / ".jarvis-rom-cache.json"
    cache_evidence = root / "cache-evidence"
    kept_cache_files = []
    if cache_manifest.is_file() and cache_evidence.is_dir():
        for path in cache_evidence.rglob("*"):
            if path.is_file() and path.stat().st_size <= MAX_IMAGE_BYTES:
                relative = path.relative_to(root)
                kept_cache_files.append((relative, path))
        metadata[".jarvis-rom-cache.json"] = cache_manifest

    total_bytes = sum(path.stat().st_size for path in files.values())
    total_bytes += sum(path.stat().st_size for path in metadata.values())
    total_bytes += sum(path.stat().st_size for _, path in kept_cache_files)
    if total_bytes > MAX_TOTAL_BYTES:
        # The boot chain is more important than cached module inventories.
        # Drop reusable evidence rather than losing the actual boot images.
        kept_cache_files = []
        metadata.pop(".jarvis-rom-cache.json", None)
        total_bytes = sum(path.stat().st_size for path in files.values())
        total_bytes += sum(path.stat().st_size for path in metadata.values())

    compact_dir = root.parent / (root.name + ".compact")
    shutil.rmtree(compact_dir, ignore_errors=True)
    compact_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, source in sorted(files.items()):
        destination = compact_dir / name
        shutil.copy2(source, destination)
        written.append({"file": name, "bytes": destination.stat().st_size})
    for name, source in sorted(metadata.items()):
        destination = compact_dir / name
        shutil.copy2(source, destination)
        written.append({"file": name, "bytes": destination.stat().st_size})
    for relative, source in kept_cache_files:
        destination = compact_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        written.append({"file": relative.as_posix(), "bytes": destination.stat().st_size})

    summary = {
        "status": "compacted",
        "preserved_images": sorted(files),
        "preserved_metadata": sorted(metadata),
        "preserved_cache_evidence_files": len(kept_cache_files),
        "skipped_images": skipped,
        "total_bytes": sum(item["bytes"] for item in written),
        "files": written,
        "excluded": [
            "payload.bin",
            "super.img",
            "system.img",
            "vendor.img",
            "product.img",
            "system/vendor/product filesystem extractions",
            "unrelated ROM application and framework files",
        ],
    }
    (compact_dir / "compaction-report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    shutil.rmtree(root)
    compact_dir.rename(root)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--analysis-report", default="")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    report = Path(args.analysis_report).resolve() if args.analysis_report else None
    summary = compact(root, report)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
