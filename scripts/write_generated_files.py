#!/usr/bin/env python3
"""Safely materialize a Jarvis-generated project file map into a build workspace.

Input is JSON from a trusted Jarvis builder brain. This writes source files only;
the workflow performs the actual compilation and verification afterwards.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys
from pathlib import Path, PurePosixPath

MAX_FILES = 48
MAX_FILE_BYTES = 16_384
MAX_TOTAL_BYTES = 42_000
BLOCKED_NAMES = {
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519",
    "credentials.json", "service-account.json", "secrets.json",
}
BLOCKED_PREFIXES = {".git", ".github/workflows", ".gradle", "node_modules"}

def fail(message: str) -> None:
    raise SystemExit("GENERATED SOURCE ERROR: " + message)

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    parser.add_argument("--json-file", default="")
    parser.add_argument("--output", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args()

    raw = args.json
    if args.json_file:
        raw = Path(args.json_file).read_text(encoding="utf-8")
    if not raw:
        fail("The builder did not return project files.")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        fail(f"The generated file manifest is not valid JSON: {exc}")
    files = obj.get("files") if isinstance(obj, dict) else None
    if not isinstance(files, list) or not files:
        fail("The project file list is empty. Ask Jarvis to regenerate the source.")

    if len(files) > MAX_FILES:
        fail(f"The generator returned {len(files)} files; this first-pass builder supports up to {MAX_FILES}.")
    root = Path(args.output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    total = 0
    manifest = []
    seen = set()

    for item in files:
        if not isinstance(item, dict):
            fail("Every file entry must contain path and content.")
        name = item.get("path")
        content = item.get("content")
        if not isinstance(name, str) or not isinstance(content, str):
            fail("Every generated file needs a text path and text content.")
        name = name.strip().replace("\\", "/")
        rel = PurePosixPath(name)
        if not name or rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
            fail(f"Unsafe relative path: {name!r}")
        if len(rel.parts) > 12 or any(len(part) > 100 for part in rel.parts):
            fail(f"Path is too long: {name!r}")
        lowered = name.lower()
        if any(lowered == item or lowered.startswith(item + "/") for item in BLOCKED_NAMES):
            fail(f"Secret-like file path is not permitted: {name}")
        if any(lowered == prefix or lowered.startswith(prefix + "/") for prefix in BLOCKED_PREFIXES):
            fail(f"Generated workflow/control path is not permitted: {name}")
        if name in seen:
            fail(f"Duplicate generated file path: {name}")
        seen.add(name)
        if "\x00" in content:
            fail(f"Binary/NUL content is not permitted in generated text files: {name}")
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            fail(f"{name} exceeds the per-file source limit of {MAX_FILE_BYTES} bytes.")
        total += len(encoded)
        if total > MAX_TOTAL_BYTES:
            fail(f"Generated project exceeds the total source limit of {MAX_TOTAL_BYTES} bytes.")
        target = (root / Path(*rel.parts)).resolve()
        if root != target and root not in target.parents:
            fail(f"Generated path escapes the workspace: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)

        # Source overlays are additive: existing provider files are never
        # blindly replaced. Zygisk's module metadata is merged key-by-key,
        # and its dedicated native target is included from the existing
        # Android.mk without replacing that upstream build recipe.
        if args.task == "zygisk" and rel.as_posix() == "module/module.prop":
            if target.is_file():
                existing_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
                updates = {}
                for line in content.splitlines():
                    if "=" in line and not line.lstrip().startswith("#"):
                        key, value = line.split("=", 1)
                        updates[key.strip()] = value.strip()
                output_lines = []
                seen_keys = set()
                for line in existing_lines:
                    if "=" in line and not line.lstrip().startswith("#"):
                        key, _ = line.split("=", 1)
                        key = key.strip()
                        if key in updates:
                            output_lines.append(key + "=" + updates[key])
                            seen_keys.add(key)
                        else:
                            output_lines.append(line)
                    else:
                        output_lines.append(line)
                for key, value in updates.items():
                    if key not in seen_keys:
                        output_lines.append(key + "=" + value)
                merged = ("\n".join(output_lines).rstrip() + "\n").encode("utf-8")
                target.write_bytes(merged)
                encoded = merged
            else:
                target.write_bytes(encoded)
        elif target.exists():
            if not target.is_file() or target.read_bytes() != encoded:
                fail(f"Refusing to overwrite existing provider file {name}. Generate a non-conflicting overlay or apply an explicit patch.")
            # Identical file already exists. Keep it as-is.
        else:
            target.write_bytes(encoded)

        if args.task == "zygisk" and rel.as_posix() == "module/jni/JarvisGenerated.mk":
            android_mk = root / "module/jni/Android.mk"
            if not android_mk.is_file():
                fail("The Zygisk base project is missing module/jni/Android.mk; the generated native overlay cannot be linked without the provider build file.")
            original = android_mk.read_text(encoding="utf-8", errors="replace")
            include = "include $(LOCAL_PATH)/JarvisGenerated.mk"
            if include not in original:
                android_mk.write_text(original.rstrip() + "\n\n# Jarvis additive native target\n" + include + "\n", encoding="utf-8")

        if target.suffix == ".sh":
            target.chmod(target.stat().st_mode | 0o111)
        manifest.append({
            "path": rel.as_posix(),
            "bytes": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "policy": "merge-provider-metadata" if args.task == "zygisk" and rel.as_posix() == "module/module.prop" else "preserve-existing",
        })

    if args.task == "android-app":
        if not any((root / p).exists() for p in ("settings.gradle", "settings.gradle.kts")):
            fail("Android project must include settings.gradle or settings.gradle.kts.")
        if not any((root / p).exists() for p in ("build.gradle", "build.gradle.kts")) and not (root / "app/build.gradle.kts").exists():
            fail("Android project must include Gradle build files.")
    elif args.task == "module-zip":
        if not (root / "module.prop").is_file():
            fail("Module ZIP must include module.prop at its root.")
    elif args.task == "zygisk":
        module_root = root / "module" if (root / "module").is_dir() else root
        if not (module_root / "module.prop").is_file():
            fail("Zygisk project must include module/module.prop (or module.prop at the source root).")
        if not any((module_root / p).exists() for p in ("Android.mk", "jni/Android.mk", "CMakeLists.txt")):
            fail("Zygisk project must include module/jni/Android.mk or module/CMakeLists.txt.")
    elif args.task == "kpm":
        if not (root / "kpms").is_dir():
            fail("KPM files must be placed under kpms/<project>/.")

    result = {
        "source_mode": "llm-generated",
        "task": args.task,
        "file_count": len(manifest),
        "total_bytes": total,
        "files": manifest,
        "generator": "Jarvis builder brain",
        "review_required": True,
    }
    (root / "jarvis-generated-project.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
