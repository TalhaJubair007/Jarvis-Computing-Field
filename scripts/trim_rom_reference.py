#!/usr/bin/env python3
"""Keep only the small boot-chain references and reports needed by a kernel build."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

KEEP_IMAGES = {
    "boot.img", "init_boot.img", "vendor_boot.img", "vendor_kernel_boot.img",
    "recovery.img", "dtbo.img", "dtb.img",
}
KEEP_REPORTS = {
    "rom-dissection-report.json", "rom-reference-manifest.json",
    "kernel-input-inspection.json", "input-inspection.json",
}
KEEP_CACHE_META = {".jarvis-rom-cache.json"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--analysis-report", default="")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise SystemExit("ROM reference directory does not exist: " + str(root))

    # Materialize boot-family images discovered inside payload.bin/super.img.
    report_path = Path(args.analysis_report).resolve() if args.analysis_report else root / "rom-dissection-report.json"
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = {}
        for item in report.get("partition_images", []):
            name = str(item.get("filename_hint") or Path(str(item.get("path", ""))).name).lower()
            partition = str(item.get("partition_hint") or "").lower()
            canonical = partition + ".img" if partition else name
            source = Path(str(item.get("path", "")))
            if canonical in KEEP_IMAGES and source.is_file():
                destination = root / canonical
                if not destination.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)

    # If images are nested under partitions/, promote the first valid copy to
    # the canonical root names used by the boot-image assembly step.
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.lower() not in KEEP_IMAGES:
            continue
        destination = root / path.name.lower()
        if path.resolve() != destination.resolve() and not destination.exists():
            shutil.copy2(path, destination)

    keep_files = set(KEEP_IMAGES) | KEEP_REPORTS
    for path in list(root.iterdir()):
        if path.is_file() and path.name in keep_files:
            continue
        if path.is_dir() and path.name == "metadata":
            for child in list(path.iterdir()):
                if child.is_file() and child.name in KEEP_CACHE_META:
                    continue
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
            if not any(path.iterdir()):
                path.rmdir()
            continue
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)

    # Reports passed separately to this helper are kept in the reference root.
    if report_path.is_file() and report_path.resolve() != (root / "rom-dissection-report.json").resolve():
        shutil.copy2(report_path, root / "rom-dissection-report.json")

    files = [path for path in root.rglob("*") if path.is_file()]
    total = sum(path.stat().st_size for path in files)
    print(json.dumps({
        "status": "trimmed",
        "files_preserved": len(files),
        "bytes_preserved": total,
        "preserved_files": [str(path.relative_to(root)) for path in files],
        "removed_payloads_and_os_partitions": True,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
