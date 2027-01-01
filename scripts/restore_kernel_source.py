#!/usr/bin/env python3
"""Restore a kernel source checkout from live source metadata in the compile job.

The prepare job transfers only metadata, compact boot-chain references and
reports. Git repositories are fetched again at the resolved immutable commit;
when no commit is available, Git resolves the provider's current default branch.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def normalized(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def profile_repository(profile_file: Path, device: str) -> str:
    if not profile_file.is_file():
        return ""
    try:
        document = json.loads(profile_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    wanted = normalized(device)
    for key, profile in document.get("devices", {}).items():
        names = [key, profile.get("codename", ""), *profile.get("aliases", [])]
        if any(normalized(name) == wanted for name in names):
            providers = sorted(
                profile.get("source_providers", []),
                key=lambda item: int(item.get("priority", 0)),
                reverse=True,
            )
            if providers:
                repository = str(providers[0].get("repository", "")).strip()
                if repository:
                    return repository if repository.startswith("https://") else "https://github.com/" + repository + ".git"
    return ""


def copy_reference(source: Path, destination: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, destination / "rom-reference", dirs_exist_ok=True, symlinks=True)


def load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


BINARY_INPUT_KINDS = {"rom-package", "kernel-image", "opaque-input"}


def resolve_source_selection(
    original: dict,
    explicit_source_url: str,
    explicit_source_ref: str,
    profile_file: Path,
    device: str,
) -> tuple[str, str]:
    """Resolve a kernel source separately from ROM/boot binary references."""
    kind = str(original.get("source_kind", ""))
    discovery = original.get("source_discovery") if isinstance(original.get("source_discovery"), dict) else {}
    discovered_url = str(discovery.get("repository") or "").strip()
    discovered_ref = str(discovery.get("ref") or "").strip()

    if kind in BINARY_INPUT_KINDS:
        # A ROM ZIP or boot.img URL is never the kernel source URL, but a
        # branch or commit the user typed still picks what gets checked out.
        source_url = discovered_url or profile_repository(profile_file, device)
        source_ref = explicit_source_ref.strip() or discovered_ref
    else:
        # Explicitly supplied source repositories/archives take precedence.
        source_url = explicit_source_url.strip() or discovered_url or str(original.get("source_url_redacted") or "").strip()
        source_ref = explicit_source_ref.strip() or discovered_ref or str(original.get("source_ref_requested") or "").strip()
    return source_url, source_ref


def has_kernel_build_layout(root: Path) -> bool:
    """Recognize live Kbuild or Kleaf layouts without requiring a version match."""
    config_paths = [
        root / "arch/arm64/configs",
        root / "common/arch/arm64/configs",
        root / "aosp/arch/arm64/configs",
        root / "kernel/arch/arm64/configs",
    ]
    config_paths.extend(path for path in root.glob("*/arch/arm64/configs") if path.is_dir())
    for config in config_paths:
        if not config.is_dir():
            continue
        build_root = config.parents[2]
        if (build_root / "Makefile").is_file():
            return True
    kleaf_markers = [
        root / "BUILD.bazel",
        root / "build/kernel/kleaf/BUILD.bazel",
        root / "common/BUILD.bazel",
        root / "kernel/BUILD.bazel",
    ]
    if any(path.is_file() for path in kleaf_markers):
        return True
    return False


def checkout_kernel_series(root: Path) -> str:
    """Read "x.y" from the checked-out kernel's top Makefile."""
    for makefile in (root / "Makefile", root / "common/Makefile", root / "kernel/Makefile", root / "aosp/Makefile"):
        if not makefile.is_file():
            continue
        head = makefile.read_text(encoding="utf-8", errors="ignore")[:2000]
        values = dict(re.findall(r"(?m)^(VERSION|PATCHLEVEL)\s*=\s*(\d+)", head))
        if len(values) == 2:
            return f"{values['VERSION']}.{values['PATCHLEVEL']}"
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata", required=True, help="Metadata from the prepare job")
    parser.add_argument("--prepared-reference-dir", default="", help="Compact source/rom-reference directory")
    parser.add_argument("--source-url", default="", help="Explicit source URL from workflow inputs")
    parser.add_argument("--source-ref", default="", help="Explicit source branch/tag/commit")
    parser.add_argument("--device", default="")
    parser.add_argument("--profile-file", default="config/device-profiles.json")
    parser.add_argument("--fetch-script", default="scripts/fetch_source.py")
    parser.add_argument("--output", required=True)
    parser.add_argument("--checkout-metadata", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()

    metadata_path = Path(args.metadata).resolve()
    original = load_json(metadata_path)
    reference_dir = Path(args.prepared_reference_dir).resolve() if args.prepared_reference_dir else None
    output = Path(args.output).resolve()
    checkout_metadata_path = Path(args.checkout_metadata).resolve()
    report_path = Path(args.report).resolve()
    profile_path = Path(args.profile_file).resolve()

    discovery = original.get("source_discovery") if isinstance(original.get("source_discovery"), dict) else {}
    original_kind = str(original.get("source_kind", ""))
    source_url, source_ref = resolve_source_selection(
        original, args.source_url, args.source_ref, profile_path, args.device
    )
    if not source_ref and original_kind not in BINARY_INPUT_KINDS:
        revision = str(original.get("source_revision_or_digest") or "")
        match = re.fullmatch(r"git:([0-9a-fA-F]{40})", revision)
        if match:
            source_ref = match.group(1)

    report = {
        "status": "source-not-resolved",
        "source_kind_before_restore": original_kind,
        "repository": source_url or None,
        "requested_ref": source_ref or None,
        "device": args.device,
        "source_resolution": discovery,
        "warning": "",
    }

    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True, exist_ok=True)

    if not source_url:
        copy_reference(reference_dir, output) if reference_dir else None
        original["source_kind_before_restore"] = original_kind
        if original_kind not in {"rom-package", "kernel-image", "opaque-input"}:
            original["source_kind"] = "opaque-input"
        original["kernel_source_ready"] = False
        original["source_restore"] = {
            "status": "source-not-resolved",
            "reason": "No source URL was resolved from the explicit input or version-agnostic device provider. The compact ROM evidence is retained; no unrelated source will be substituted.",
        }
        metadata_path.write_text(json.dumps(original, indent=2), encoding="utf-8")
        report["warning"] = original["source_restore"]["reason"]
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0

    fetch_script = Path(args.fetch_script).resolve()
    if not fetch_script.is_file():
        report["status"] = "source-fetch-helper-missing"
        report["warning"] = "scripts/fetch_source.py is missing from the compile workspace."
        copy_reference(reference_dir, output) if reference_dir else None
        original["kernel_source_ready"] = False
        original["source_restore"] = report
        metadata_path.write_text(json.dumps(original, indent=2), encoding="utf-8")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0

    command = [
        sys.executable, str(fetch_script),
        "--url", source_url,
        "--dest", str(output),
        "--metadata", str(checkout_metadata_path),
        "--purpose", "kernel",
    ]
    if source_ref:
        command += ["--ref", source_ref]

    env = os.environ.copy()
    process = subprocess.run(command, capture_output=True, text=True, env=env)
    if process.returncode != 0 or not checkout_metadata_path.is_file():
        shutil.rmtree(output, ignore_errors=True)
        output.mkdir(parents=True, exist_ok=True)
        copy_reference(reference_dir, output) if reference_dir else None
        report["status"] = "source-fetch-failed"
        report["warning"] = (process.stderr or process.stdout or "Source checkout failed.")[-3000:]
        original["source_kind_before_restore"] = original_kind
        if original_kind not in {"rom-package", "kernel-image", "opaque-input"}:
            original["source_kind"] = "opaque-input"
        original["kernel_source_ready"] = False
        original["source_restore"] = report
        metadata_path.write_text(json.dumps(original, indent=2), encoding="utf-8")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0

    checkout = load_json(checkout_metadata_path)
    if reference_dir and reference_dir.is_dir():
        copy_reference(reference_dir, output)

    # Preserve hardware/ROM evidence and the live resolution decision while
    # keeping the checkout's actual source_kind and commit digest authoritative.
    for key in (
        "device_build_profile",
        "device_hardware_profile",
        "device_profile_version_pinned",
        "source_discovery",
        "source_resolution",
        "source_resolution_status",
        "primary_image_input",
        "primary_rom_input",
        "selected_rom_cache",
        "source_mode",
    ):
        if key in original:
            checkout[key] = original[key]
    checkout["primary_input_kind"] = original_kind
    kernel_source_ready = has_kernel_build_layout(output)
    # A kernel of another series cannot replace the ROM's kernel, so stop here
    # instead of spending a build on it. A typed source_ref is the user's choice.
    rom_versions = [str(value) for value in discovery.get("rom_kernel_versions") or []]
    rom_series = {".".join(value.split(".")[:2]) for value in rom_versions}
    source_series = checkout_kernel_series(output)
    if (original_kind in BINARY_INPUT_KINDS and not args.source_ref.strip()
            and rom_series and source_series and source_series not in rom_series):
        message = (
            f"The ROM runs Linux {', '.join(rom_versions)} but the restored source is Linux {source_series}. "
            "No branch matching the ROM's kernel was found, so nothing was built. "
            "To build another branch on purpose, type it in source_ref."
        )
        report.update({"status": "kernel-series-mismatch", "kernel_source_ready": False, "warning": message})
        original["kernel_source_ready"] = False
        original["source_restore"] = report
        metadata_path.write_text(json.dumps(original, indent=2), encoding="utf-8")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("::error title=Wrong kernel series::" + message)
        return 3
    checkout["kernel_source_ready"] = kernel_source_ready
    checkout["source_restore"] = {
        "status": "restored" if kernel_source_ready else "restored-no-kernel-build-layout",
        "repository": source_url,
        "requested_ref": source_ref or None,
        "checkout_revision": checkout.get("source_revision_or_digest", ""),
    }
    metadata_path.write_text(json.dumps(checkout, indent=2), encoding="utf-8")

    report.update({
        "status": "restored" if kernel_source_ready else "restored-no-kernel-build-layout",
        "kernel_source_ready": kernel_source_ready,
        "checkout_source_kind": checkout.get("source_kind"),
        "checkout_revision": checkout.get("source_revision_or_digest", ""),
        "source_url": source_url,
        "selected_ref": source_ref or checkout.get("source_ref_requested") or None,
        "fetch_stdout": process.stdout[-2000:],
        "warning": str(discovery.get("reason") or discovery.get("warning") or (
            "" if kernel_source_ready else
            "The repository was fetched, but no ARM64 Kbuild config tree or recognized Kleaf workspace was found."
        )),
    })
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print("KERNEL SOURCE RESTORE WARNING:", str(exc), file=sys.stderr)
        raise SystemExit(0)
