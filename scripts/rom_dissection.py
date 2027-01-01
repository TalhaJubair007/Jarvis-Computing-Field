#!/usr/bin/env python3
"""Content-driven Android ROM/firmware dissection for kernel build preparation.

This tool never flashes anything. It extracts only kernel-relevant partitions and
records the evidence needed to decide whether an exact source rebuild is possible.
"""
from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import json
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

PARTITIONS = {
    "boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "recovery",
    "dtbo", "dtb", "vendor_dlkm", "system_dlkm", "odm_dlkm", "vendor", "system", "odm",
    "product", "vbmeta", "vbmeta_system", "vbmeta_vendor", "super",
}
KERNEL_PARTITIONS = {
    "boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "recovery",
    "dtbo", "dtb", "vendor_dlkm", "system_dlkm", "odm_dlkm", "vendor",
}
MAX_ENTRIES = 50000
MAX_EXTRACTED_BYTES = 12 * 1024 * 1024 * 1024
MAX_RAMDISK_FILE = 128 * 1024 * 1024
PAGE_V3 = 4096


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run_tool(command: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def file_signature(path: Path) -> dict:
    try:
        with path.open("rb") as stream:
            data = stream.read(8192)
    except OSError as exc:
        return {"format": "unreadable", "error": str(exc)}
    if data.startswith(b"ANDROID!"):
        return {"format": "android-boot-image", "role": "boot-family"}
    if data.startswith(b"VNDRBOOT"):
        return {"format": "android-vendor-boot", "role": "vendor_boot"}
    if data.startswith(bytes.fromhex("d00dfeed")):
        return {"format": "android-dtb", "role": "dtb"}
    if data.startswith(bytes.fromhex("1eabb7d7")):
        return {"format": "android-dt-table", "role": "dtbo"}
    if data.startswith(b"CrAU"):
        return {"format": "android-ota-payload", "role": "payload"}
    if data.startswith(bytes.fromhex("3aff26ed")):
        return {"format": "android-sparse", "role": "partition"}
    if len(data) > 1082 and data[1080:1082] == b"\x53\xef":
        return {"format": "ext4", "role": "filesystem"}
    if len(data) > 1028 and data[1024:1028] == bytes.fromhex("e2e1f5e0"):
        return {"format": "erofs", "role": "filesystem"}
    if data.startswith(b"AVB0"):
        return {"format": "android-vbmeta", "role": "verification-metadata"}
    if data.startswith(b"PK\x03\x04"):
        return {"format": "zip", "role": "archive"}
    if data.startswith(b"\x1f\x8b"):
        return {"format": "gzip", "role": "compressed"}
    if data.startswith(b"BZh"):
        return {"format": "bzip2", "role": "compressed"}
    if data.startswith(b"\xfd7zXZ\x00"):
        return {"format": "xz", "role": "compressed"}
    if data.startswith(b"\x28\xb5\x2f\xfd"):
        return {"format": "zstd", "role": "compressed"}
    if data.startswith(b"\x04\x22\x4d\x18") or data.startswith(b"\x02\x21\x4c\x18"):
        return {"format": "lz4", "role": "compressed"}
    if data.startswith(b"070701") or data.startswith(b"070702"):
        return {"format": "cpio", "role": "ramdisk"}
    if data.startswith(b"\x7fELF"):
        return {"format": "elf", "role": "binary"}
    if data.startswith(b"hsqs"):
        return {"format": "squashfs", "role": "filesystem"}
    return {"format": "unknown", "role": "binary"}


def align(value: int, boundary: int) -> int:
    if boundary <= 0:
        raise ValueError("Invalid Android image page size.")
    return (value + boundary - 1) // boundary * boundary


def parse_boot_header(image: Path) -> dict:
    with image.open("rb") as stream:
        header = stream.read(4096)
    if not header.startswith(b"ANDROID!") or len(header) < 44:
        raise ValueError("Not a complete Android boot image header.")
    version = struct.unpack_from("<I", header, 40)[0]
    if version in (3, 4):
        kernel_size = struct.unpack_from("<I", header, 8)[0]
        ramdisk_size = struct.unpack_from("<I", header, 12)[0]
        os_version = struct.unpack_from("<I", header, 16)[0]
        header_size = struct.unpack_from("<I", header, 20)[0]
        page_size = PAGE_V3
        boot_signature_size = struct.unpack_from("<I", header, 1580)[0] if version == 4 and len(header) >= 1584 else 0
    elif version in (0, 1, 2):
        kernel_size = struct.unpack_from("<I", header, 8)[0]
        ramdisk_size = struct.unpack_from("<I", header, 16)[0]
        page_size = struct.unpack_from("<I", header, 36)[0]
        os_version = struct.unpack_from("<I", header, 44)[0] if len(header) >= 48 else 0
        header_size = 0
        boot_signature_size = 0
    else:
        raise ValueError(f"Unsupported Android boot header version {version}.")
    role = "boot" if kernel_size else ("init_boot" if ramdisk_size else "empty-boot-image")
    return {
        "format": "android-boot-image", "role": role, "header_version": version,
        "kernel_size": kernel_size, "ramdisk_size": ramdisk_size,
        "page_size": page_size, "header_size": header_size,
        "os_version_raw": os_version, "boot_signature_size": boot_signature_size,
    }


def extract_boot_segments(image: Path, out: Path, info: dict) -> dict:
    page = int(info["page_size"])
    kernel_size = int(info["kernel_size"])
    ramdisk_size = int(info["ramdisk_size"])
    out.mkdir(parents=True, exist_ok=True)
    results = {"role": info["role"], "segments": {}, "method": "bounded-header-parser"}
    if kernel_size:
        start = page
        end = start + kernel_size
        if end > image.stat().st_size:
            raise ValueError("Kernel segment extends beyond the boot image.")
        kernel = out / "kernel"
        with image.open("rb") as source, kernel.open("wb") as target:
            source.seek(start)
            remaining=kernel_size
            while remaining:
                chunk=source.read(min(1024*1024,remaining))
                if not chunk:
                    raise ValueError("Unexpected end of boot image while reading kernel payload.")
                target.write(chunk)
                remaining-=len(chunk)
        results["segments"]["kernel"] = {"path": str(kernel), "size": kernel.stat().st_size, "sha256": sha256(kernel)}
    if ramdisk_size:
        start = page + align(kernel_size, page)
        end = start + ramdisk_size
        if end > image.stat().st_size:
            raise ValueError("Ramdisk segment extends beyond the boot image.")
        ramdisk = out / "ramdisk"
        with image.open("rb") as source, ramdisk.open("wb") as target:
            source.seek(start)
            remaining=ramdisk_size
            while remaining:
                chunk=source.read(min(1024*1024,remaining))
                if not chunk:
                    raise ValueError("Unexpected end of boot image while reading ramdisk payload.")
                target.write(chunk)
                remaining-=len(chunk)
        results["segments"]["ramdisk"] = {"path": str(ramdisk), "size": ramdisk.stat().st_size, "sha256": sha256(ramdisk)}
    results["note"] = "For Android boot header v3/v4, the kernel payload is in boot.img; init_boot.img is the generic ramdisk partition."
    return results



def extract_dtbo_table(image: Path, output: Path, report: dict) -> list[dict]:
    """Read Android dt_table_header and extract each bounded DTBO entry."""
    entry_report = {
        "file": str(image), "status": "failed", "entries": [],
        "header": None, "errors": []
    }
    extracted = []
    try:
        with image.open("rb") as stream:
            raw_header = stream.read(32)
            if len(raw_header) != 32:
                raise ValueError("DT table header is shorter than 32 bytes.")
            magic, total_size, header_size, entry_size, entry_count, entries_offset, page_size, version = struct.unpack("<8I", raw_header)
            if magic != 0xD7B7AB1E:
                raise ValueError("DT table magic does not match 0xd7b7ab1e.")
            file_size = image.stat().st_size
            if total_size < 32 or total_size > file_size:
                raise ValueError("DT table total_size is outside the input file.")
            if header_size < 32 or header_size > total_size:
                raise ValueError("DT table header_size is invalid.")
            if entry_size < 32 or entry_size > 4096:
                raise ValueError("DT table entry_size is invalid.")
            if entry_count > 4096 or entries_offset < header_size:
                raise ValueError("DT table entry count/offset exceeds safe limits.")
            table_end = entries_offset + entry_count * entry_size
            if table_end > total_size:
                raise ValueError("DT table entry array extends beyond total_size.")
            entry_report["header"] = {
                "total_size": total_size, "header_size": header_size,
                "entry_size": entry_size, "entry_count": entry_count,
                "entries_offset": entries_offset, "page_size": page_size,
                "version": version
            }
            output.mkdir(parents=True, exist_ok=True)
            for index in range(entry_count):
                entry_pos = entries_offset + index * entry_size
                stream.seek(entry_pos)
                raw_entry = stream.read(32)
                if len(raw_entry) != 32:
                    entry_report["errors"].append({"index": index, "error": "Truncated DT table entry."})
                    continue
                dt_size, dt_offset, dt_id, dt_rev, c0, c1, c2, c3 = struct.unpack("<8I", raw_entry)
                if dt_size <= 0 or dt_size > 256 * 1024 * 1024 or dt_offset + dt_size > total_size:
                    entry_report["errors"].append({"index": index, "error": "DTB entry size/offset is outside safe bounds."})
                    continue
                stream.seek(dt_offset)
                data = stream.read(dt_size)
                if len(data) != dt_size or not data.startswith(bytes.fromhex("d00dfeed")):
                    entry_report["errors"].append({"index": index, "error": "DTB payload is truncated or lacks FDT magic."})
                    continue
                target = output / ("dtb-" + str(index).zfill(4) + ".dtb")
                target.write_bytes(data)
                item = {
                    "index": index, "path": str(target), "size": dt_size,
                    "sha256": sha256(target), "id": dt_id, "revision": dt_rev,
                    "custom": [c0, c1, c2, c3]
                }
                entry_report["entries"].append(item)
                extracted.append(item)
        entry_report["status"] = "success" if extracted else "no-valid-dtb-entries"
    except (OSError, ValueError, struct.error) as exc:
        entry_report["errors"].append({"error": str(exc)[:1000]})
    report.setdefault("dtbo_table_extraction", []).append(entry_report)
    return extracted

def decompress_blob(source: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    signature = file_signature(source)["format"]
    if signature == "cpio":
        return source
    command = None
    if signature == "gzip":
        with gzip.open(source, "rb") as src, dest.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return dest
    if signature == "bzip2":
        with bz2.open(source, "rb") as src, dest.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return dest
    if signature == "xz":
        with lzma.open(source, "rb") as src, dest.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return dest
    if signature == "zstd":
        command = ["zstd", "-q", "-d", "-c", str(source)]
    elif signature == "lz4":
        command = ["lz4", "-q", "-d", "-c", str(source)]
    if command and shutil.which(command[0]):
        with dest.open("wb") as out:
            result = subprocess.run(command, stdout=out, stderr=subprocess.PIPE, timeout=300, check=False)
        if result.returncode == 0:
            return dest
        dest.unlink(missing_ok=True)
    return source


def extract_newc_cpio(archive: Path, destination: Path) -> dict:
    """Extract only regular files/directories from newc/crc cpio; reject path escapes."""
    data = archive.read_bytes()
    position = 0
    files, skipped, written = [], [], 0
    destination.mkdir(parents=True, exist_ok=True)
    while position + 110 <= len(data):
        magic = data[position:position + 6]
        if magic not in (b"070701", b"070702"):
            break
        fields = []
        try:
            for i in range(13):
                fields.append(int(data[position + 6 + i * 8: position + 14 + i * 8], 16))
        except ValueError:
            break
        mode = fields[1]
        file_size = fields[6]
        name_size = fields[11]
        if name_size <= 0 or file_size > MAX_RAMDISK_FILE:
            skipped.append("invalid or oversized cpio entry")
            break
        name_start = position + 110
        name_end = name_start + name_size
        if name_end > len(data):
            break
        name = data[name_start:name_end - 1].decode("utf-8", "replace")
        data_start = align(name_end, 4)
        data_end = data_start + file_size
        if data_end > len(data):
            break
        position = align(data_end, 4)
        if name == "TRAILER!!!":
            break
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            skipped.append(name)
            continue
        target = destination.joinpath(*rel.parts)
        kind = mode & 0o170000
        if kind == 0o040000:
            target.mkdir(parents=True, exist_ok=True)
        elif kind == 0o100000:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as output:
                output.write(data[data_start:data_end])
            written += file_size
            files.append({"path": str(rel), "size": file_size})
        else:
            skipped.append(name)
    return {"files": files, "file_count": len(files), "bytes_written": written, "skipped": skipped[:200]}


def kernel_evidence(kernel: Path, report_dir: Path) -> dict:
    report_dir.mkdir(parents=True, exist_ok=True)
    data = kernel.read_bytes()
    text = data.decode("latin1", "ignore")
    releases = re.findall(r"Linux version\s+([^\s\x00]+)", text)
    compilers = re.findall(r"(?:clang version|gcc version|GCC: \([^)]*\))[^\x00\n]{0,180}", text, flags=re.I)
    build_tags = sorted(set(re.findall(r"(?:Kono-Ha|KernelSU|KSU|SUSFS|LTO=|clang-r\d+)[^\x00\n]{0,100}", text, flags=re.I)))[:100]
    result = {
        "file": str(kernel), "size": kernel.stat().st_size, "sha256": sha256(kernel),
        "kernel_release_candidates": sorted(set(releases))[:20],
        "compiler_strings": sorted(set(compilers))[:30],
        "build_markers": build_tags,
        "ikconfig_found": False,
    }
    # Android clang releases name their revision in the banner: "based on r596125".
    revision = re.search(r"Linux version [^\x00\n]*?based on (r\d+[a-z]?)\)[^\x00\n]*?clang version", text)
    if revision:
        result["compiler_revision"] = revision.group(1)
    marker = data.find(b"IKCFG_ST")
    if marker >= 0:
        end = data.find(b"IKCFG_ED", marker + 8)
        if end > marker:
            config_blob = data[marker + 8:end]
            config = None
            for decoder in (gzip.decompress, zlib.decompress):
                try:
                    config = decoder(config_blob)
                    break
                except Exception:
                    continue
            if config and b"CONFIG_" in config:
                config_path = report_dir / "recovered-kernel.config"
                config_path.write_bytes(config)
                config_text = config.decode("utf-8", "ignore")
                result["ikconfig_found"] = True
                result["ikconfig_path"] = str(config_path)
                result["config_symbols"] = {
                    key: bool(re.search(r"(?m)^" + re.escape(key) + r"=y$", config_text))
                    for key in ("CONFIG_KSU", "CONFIG_KSU_SUSFS", "CONFIG_KALLSYMS", "CONFIG_IKCONFIG")
                }
                local = re.search(r'(?m)^CONFIG_LOCALVERSION="([^"]*)"', config_text)
                if local:
                    result["localversion"] = local.group(1)
    if not result["kernel_release_candidates"]:
        result["note"] = "The kernel payload did not expose a readable Linux version string. This is not proof that the binary is invalid."
    return result


def inspect_modules(root: Path) -> dict:
    modules = []
    for path in root.rglob("*.ko"):
        if not path.is_file():
            continue
        item = {"path": str(path.relative_to(root)), "size": path.stat().st_size, "sha256": sha256(path)}
        if shutil.which("modinfo"):
            info = run_tool(["modinfo", "-F", "vermagic", str(path)], timeout=20)
            if info.returncode == 0:
                item["vermagic"] = info.stdout.strip()
        modules.append(item)
    return {"count": len(modules), "modules": modules[:1000]}


def elf_sections(data: bytes) -> tuple[dict[str, bytes], list[tuple[str, int]]]:
    """Return the sections of a 64-bit little-endian ELF file, and its (symbol, section index) list."""
    if data[:6] != b"\x7fELF\x02\x01":
        raise ValueError("Not a 64-bit little-endian ELF file.")
    table, = struct.unpack_from("<Q", data, 0x28)
    entry_size, count, names_index = struct.unpack_from("<HHH", data, 0x3A)
    headers = [struct.unpack_from("<IIQQQQII", data, table + i * entry_size) for i in range(count)]

    def body(header) -> bytes:
        # SHT_NOBITS sections occupy no space in the file.
        return b"" if header[1] == 8 else data[header[4]:header[4] + header[5]]

    def text(blob: bytes, start: int) -> str:
        return blob[start:blob.index(b"\0", start)].decode("utf-8", errors="replace")

    names = body(headers[names_index])
    sections = {text(names, header[0]): body(header) for header in headers}
    symbols = []
    for header in headers:
        if header[1] != 2:  # SHT_SYMTAB
            continue
        strings, entries = body(headers[header[6]]), body(header)
        for offset in range(0, len(entries) - 23, 24):
            name, _, _, section_index = struct.unpack_from("<IBBH", entries, offset)
            symbols.append((text(strings, name), section_index))
    return sections, symbols


def read_module_abi(roots: list[Path]) -> dict:
    """Collect what the ROM's kernel modules need from a kernel.

    A module records a CRC for every symbol it uses, and loads only on a kernel
    that exports that symbol with the same CRC.
    """
    imports: dict[str, set[int]] = {}
    exports: set[str] = set()
    built_for: set[str] = set()
    modules = unreadable = 0
    seen: set[str] = set()
    for root in roots:
        for path in sorted(root.rglob("*.ko")):
            if path.is_symlink() or not path.is_file():
                continue
            digest = sha256(path)
            if digest in seen:
                continue
            seen.add(digest)
            try:
                sections, symbols = elf_sections(path.read_bytes())
                versions = []
                if "__version_ext_names" in sections:
                    names = sections["__version_ext_names"].split(b"\0")
                    crcs = sections.get("__version_ext_crcs", b"")
                    versions = [(name, struct.unpack_from("<I", crcs, i * 4)[0])
                                for i, name in enumerate(names[:len(crcs) // 4])]
                table = sections.get("__versions", b"")
                for offset in range(0, len(table) - 63, 64):
                    name = table[offset + 8:offset + 64].split(b"\0")[0]
                    versions.append((name, struct.unpack_from("<Q", table, offset)[0] & 0xFFFFFFFF))
            except (ValueError, IndexError, struct.error):
                unreadable += 1
                continue
            modules += 1
            for name, crc in versions:
                imports.setdefault(name.decode("utf-8", errors="replace"), set()).add(crc)
            exports.update(name[len("__ksymtab_"):] for name, section_index in symbols
                           if name.startswith("__ksymtab_") and name != "__ksymtab_strings" and section_index)
            for item in sections.get(".modinfo", b"").split(b"\0"):
                if item.startswith(b"vermagic="):
                    built_for.add(item[len(b"vermagic="):].decode("utf-8", errors="replace").split(" ")[0])
    return {
        "modules": modules, "unreadable": unreadable, "built_for": sorted(built_for),
        "imports": {name: sorted(crcs) for name, crcs in sorted(imports.items())},
        "exports": sorted(exports),
    }


def extract_filesystem(image: Path, partition: str, out: Path) -> dict:
    sig = file_signature(image)
    result = {"partition": partition, "format": sig["format"], "extracted": False}
    target = out / "filesystem" / partition
    if sig["format"] == "android-sparse":
        if not shutil.which("simg2img"):
            result["reason"] = "simg2img is unavailable."
            return result
        raw = out / "working" / (partition + ".raw.img")
        raw.parent.mkdir(parents=True, exist_ok=True)
        cmd = run_tool(["simg2img", str(image), str(raw)], timeout=300)
        if cmd.returncode:
            result["reason"] = (cmd.stderr or cmd.stdout)[-1500:]
            return result
        image = raw
        sig = file_signature(image)
        result["format"] = sig["format"]
    if sig["format"] == "erofs" and shutil.which("fsck.erofs"):
        target.mkdir(parents=True, exist_ok=True)
        cmd = run_tool(["fsck.erofs", "--extract=" + str(target), str(image)], timeout=900)
        result.update({"extracted": cmd.returncode == 0, "tool": "fsck.erofs"})
        if cmd.returncode:
            result["reason"] = (cmd.stderr or cmd.stdout)[-1500:]
    elif sig["format"] == "ext4" and shutil.which("debugfs"):
        target.mkdir(parents=True, exist_ok=True)
        found = False
        for internal in ("/lib/modules", "/vendor/lib/modules", "/etc/modules.load", "/vendor/etc/modules.load"):
            cmd = run_tool(["debugfs", "-R", "ls -p " + internal, str(image)], timeout=45)
            if cmd.returncode == 0 and cmd.stdout.strip() and "File not found" not in cmd.stdout:
                found = True
                if internal.endswith("modules") and "load" not in internal:
                    run_tool(["debugfs", "-R", "rdump " + internal + " " + str(target), str(image)], timeout=180)
        result.update({"extracted": found, "tool": "debugfs"})
        if not found:
            result["reason"] = "No common kernel-module paths were found by debugfs."
    else:
        result["reason"] = "No matching filesystem extractor is installed or the partition uses another format."
    return result


def find_partition_name(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".img"):
        name = name[:-4]
    if name in PARTITIONS:
        return name
    for key in PARTITIONS:
        if name.startswith(key + "_") or name.startswith(key + "-"):
            return key
    return ""


def collect_input_files(root: Path) -> list[Path]:
    files = []
    for path in root.rglob("*"):
        if path.is_file():
            files.append(path)
            if len(files) >= MAX_ENTRIES:
                break
    return files



def reconstruct_block_ota_partition(data_file: Path, transfer_list: Path, output_image: Path) -> dict:
    """Reconstruct legacy Android block-OTA .new.dat[.br] images.

    Supports the new-block writes used by full block-based OTAs. Patch/stash
    operations in *.patch.dat are not synthesized without their base partition.
    """
    lines=transfer_list.read_text(encoding="utf-8",errors="replace").splitlines()
    if len(lines)<2:
        raise ValueError("Transfer list is incomplete.")
    version=int(lines[0].strip())
    total_blocks=int(lines[1].strip())
    if total_blocks<=0 or total_blocks>2_000_000_000:
        raise ValueError("Transfer-list total block count is invalid.")
    block_size=4096
    command_start=4 if version>=2 else 2
    if version not in (1,2,3,4,5):
        raise ValueError("Unsupported block OTA transfer-list version: "+str(version))
    new_ranges=[]
    non_new=[]
    for line in lines[command_start:]:
        fields=line.strip().split(None,1)
        if not fields:
            continue
        command=fields[0].lower()
        if command!="new":
            if command not in {"zero","erase","new","end","free","stash","move","bsdiff","imgdiff","abort"}:
                non_new.append(command)
            elif command in {"bsdiff","imgdiff","move","stash"}:
                non_new.append(command)
            continue
        if len(fields)<2:
            raise ValueError("A new transfer-list command is missing its ranges.")
        numbers=[int(x) for x in re.split(r"[,\s]+",fields[1].strip()) if x]
        if not numbers:
            continue
        count=numbers[0]
        if count<=0 or count%2 or len(numbers)<count+1:
            raise ValueError("A new transfer-list range list is malformed.")
        values=numbers[1:count+1]
        for index in range(0,len(values),2):
            start,end=values[index],values[index+1]
            if start<0 or end<start or end>total_blocks:
                raise ValueError("A new transfer-list range is outside the output partition.")
            if end>start:
                new_ranges.append((start,end))
    total_new_blocks=sum(end-start for start,end in new_ranges)
    expected_data=total_new_blocks*block_size
    if data_file.stat().st_size!=expected_data:
        raise ValueError(
            "The .new.dat byte count does not match transfer-list new ranges "
            f"(expected {expected_data}, found {data_file.stat().st_size})."
        )
    output_image.parent.mkdir(parents=True,exist_ok=True)
    with data_file.open("rb") as source, output_image.open("wb") as target:
        target.truncate(total_blocks*block_size)
        for start,end in new_ranges:
            target.seek(start*block_size)
            remaining=(end-start)*block_size
            while remaining:
                chunk=source.read(min(1024*1024,remaining))
                if not chunk:
                    raise ValueError("The .new.dat file ended while rebuilding partition extents.")
                target.write(chunk)
                remaining-=len(chunk)
        if source.read(1):
            raise ValueError("The .new.dat file contains unreferenced trailing bytes.")
    return {
        "output":str(output_image),"size":output_image.stat().st_size,
        "sha256":sha256(output_image),"block_size":block_size,
        "total_blocks":total_blocks,"new_blocks":total_new_blocks,
        "unsupported_operations":sorted(set(non_new)),
        "status":"full-new-extents-reconstructed" if not non_new else "partial-new-extents-only",
        "note":"Only new operations were reconstructed. Patch/move/stash operations require their base partition; no missing bytes are guessed."
    }


def expand_legacy_block_ota(root: Path, work_root: Path, report: dict) -> list[Path]:
    """Decode Brotli .new.dat.br and apply matching transfer lists when possible."""
    block_root=root/"block-ota"
    if not block_root.exists():
        return []
    outputs=[]
    work_root.mkdir(parents=True,exist_ok=True)
    data_files={}
    transfer_files={}
    for path in block_root.rglob("*"):
        if not path.is_file():
            continue
        name=path.name.lower()
        match=re.fullmatch(r"(system|vendor|product|system_ext|odm|vendor_dlkm|system_dlkm|odm_dlkm)\.new\.dat(?:\.br)?",name)
        if match:
            data_files[match.group(1)]=path
        match=re.fullmatch(r"(system|vendor|product|system_ext|odm|vendor_dlkm|system_dlkm|odm_dlkm)\.transfer\.list",name)
        if match:
            transfer_files[match.group(1)]=path
    for partition,data_file in data_files.items():
        transfer=transfer_files.get(partition)
        if not transfer:
            report.setdefault("block_ota_extraction",[]).append({
                "partition":partition,"status":"transfer-list-missing","data_file":str(data_file)
            })
            continue
        decoded=data_file
        if data_file.name.lower().endswith(".br"):
            brotli=shutil.which("brotli")
            if not brotli:
                report.setdefault("block_ota_extraction",[]).append({
                    "partition":partition,"status":"brotli-not-installed","data_file":str(data_file)
                })
                continue
            decoded=work_root/(partition+".new.dat")
            decoded.parent.mkdir(parents=True,exist_ok=True)
            with decoded.open("wb") as output:
                result=subprocess.run([brotli,"--decompress","--stdout",str(data_file)],
                                      stdout=output,stderr=subprocess.PIPE,timeout=900,check=False)
            if result.returncode:
                decoded.unlink(missing_ok=True)
                detail=result.stderr.decode("utf-8","replace") if result.stderr else ""
                report.setdefault("block_ota_extraction",[]).append({
                    "partition":partition,"status":"brotli-decompression-failed",
                    "stderr_tail":detail[-1500:]
                })
                continue
        image=work_root/(partition+".img")
        try:
            summary=reconstruct_block_ota_partition(decoded,transfer,image)
            report.setdefault("block_ota_extraction",[]).append({"partition":partition,**summary})
            if summary.get("status")=="full-new-extents-reconstructed":
                outputs.append(image)
            else:
                summary["image_used_for_kernel_analysis"]=False
        except Exception as exc:
            report.setdefault("block_ota_extraction",[]).append({
                "partition":partition,"status":"reconstruction-failed","reason":str(exc)[:1800]
            })
    return outputs

def unpack_payload(payload: Path, output: Path, report: dict) -> list[Path]:
    """List the OTA first, then extract only present kernel-related partitions.

    This avoids failing a ROM just because it lacks one optional partition name.
    Delta partitions that need previous-image data are reported and skipped unless
    their exact base images were supplied separately.
    """
    binary = shutil.which("payload-dumper-go")
    if not binary:
        report.setdefault("payload_extraction", []).append({
            "file": str(payload), "status": "not-run", "reason": "payload-dumper-go is not installed."
        })
        return []
    output.mkdir(parents=True, exist_ok=True)
    desired = {
        "boot", "init_boot", "vendor_boot", "vendor_kernel_boot", "recovery",
        "dtbo", "dtb", "vendor_dlkm", "system_dlkm", "odm_dlkm", "vendor", "system", "odm",
        "product", "vbmeta", "vbmeta_system", "vbmeta_vendor",
    }
    listing = run_tool([binary, "-l", str(payload)], timeout=300)
    if listing.returncode:
        report.setdefault("payload_extraction", []).append({
            "file": str(payload), "status": "list-failed", "exit_code": listing.returncode,
            "stdout_tail": listing.stdout[-3000:], "stderr_tail": listing.stderr[-3000:],
        })
        return []
    listed_text = listing.stdout + "\n" + listing.stderr
    found = {}
    # The tool emits "Found partitions:" followed by "boot (67 MB), ..." rows.
    for match in re.finditer(r"(?m)([A-Za-z0-9_]+)\s+\(([^)\n]+)\)", listed_text):
        name, description = match.group(1), match.group(2)
        if name in desired:
            found[name] = description
    # Machine-readable listing is a fallback for releases that change the human table.
    if not found:
        machine = run_tool([binary, "-l", "-m", str(payload)], timeout=300)
        for line in machine.stdout.splitlines():
            match = re.fullmatch(r"([A-Za-z0-9_]+):\d+", line.strip())
            if match and match.group(1) in desired:
                found[match.group(1)] = "size-only"
    selected = sorted(found)
    delta = sorted(name for name, description in found.items() if "delta" in description.lower())
    if delta:
        report.setdefault("payload_extraction", []).append({
            "file": str(payload), "status": "delta-source-required",
            "partitions_requiring_base_images": delta,
            "note": "Incremental payload partitions marked delta require matching previous partition images. Those partitions are not extracted without their exact base images."
        })
        selected = [name for name in selected if name not in delta]
    if not selected:
        report.setdefault("payload_extraction", []).append({
            "file": str(payload), "status": "no-extractable-kernel-partitions",
            "available_kernel_related_partitions": sorted(found),
            "note": "The payload did not include non-delta kernel-related partitions."
        })
        return []
    command = [binary, "-c", "4", "-p", ",".join(selected), "-o", str(output), str(payload)]
    result = run_tool(command, timeout=2400)
    found_files = [p for p in output.rglob("*") if p.is_file()]
    report.setdefault("payload_extraction", []).append({
        "file": str(payload), "status": "success" if result.returncode == 0 else "partial-or-failed",
        "exit_code": result.returncode, "available_kernel_related_partitions": sorted(found),
        "selected_partitions": selected, "skipped_delta_partitions": delta,
        "outputs": [str(p) for p in found_files[:500]],
        "stdout_tail": result.stdout[-4000:], "stderr_tail": result.stderr[-4000:],
        "note": "The OTA may be incremental. Delta partitions are skipped unless their exact previous base images are provided; supported operations are verified by payload-dumper-go."
    })
    return found_files


def unpack_super(image: Path, output: Path, report: dict) -> list[Path]:
    """Dump logical partitions from raw or sparse Android super.img."""
    output.mkdir(parents=True, exist_ok=True)
    dump = shutil.which("lpdump")
    unpack = shutil.which("lpunpack")
    if dump:
        command = run_tool([dump, "--json", str(image)], timeout=180)
        item = {
            "file": str(image),
            "status": "success" if command.returncode == 0 else "failed",
            "exit_code": command.returncode,
            "stderr_tail": command.stderr[-2000:],
        }
        if command.returncode == 0:
            try:
                item["metadata"] = json.loads(command.stdout)
            except json.JSONDecodeError:
                item["metadata_text"] = command.stdout[-12000:]
        report.setdefault("super_metadata", []).append(item)
    if not unpack:
        report.setdefault("super_extraction", []).append({
            "status": "not-run",
            "reason": "Pinned lpunpack is unavailable; super.img was retained intact."
        })
        return []
    destination = output / "super-partitions"
    destination.mkdir(parents=True, exist_ok=True)
    # lp-tools-rs 0.2.0 is sparse-aware and reads the super image directly.
    result = run_tool([unpack, str(image), str(destination)], timeout=1800)
    files = [p for p in destination.rglob("*") if p.is_file()]
    report.setdefault("super_extraction", []).append({
        "status": "success" if result.returncode == 0 else "failed",
        "exit_code": result.returncode,
        "input_format": file_signature(image)["format"],
        "outputs": [str(p) for p in files[:2000]],
        "stdout_tail": result.stdout[-3000:],
        "stderr_tail": result.stderr[-3000:],
        "note": "Sparse super images are unpacked directly by the pinned sparse-aware logical-partition tool; raw partition images are preserved as kernel/module references."
    })
    return files



def extract_revision_hints(releases: list[str], localversions: list[str] | None = None) -> list[str]:
    """Extract optional Git revision suffixes without assuming a kernel version or ROM."""
    hints = []
    seen = set()
    for value in list(releases) + list(localversions or []):
        for match in re.finditer(r"(?:^|[-])g([0-9a-f]{7,40})(?=$|[-+])", str(value), re.I):
            digest = match.group(1).lower()
            if digest not in seen:
                seen.add(digest)
                hints.append(digest)
    return hints


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Directory containing extracted ROM, OTA or partition inputs.")
    parser.add_argument("--output", required=True)
    parser.add_argument("--unpack-bootimg", default="", help="Path to AOSP unpack_bootimg.py.")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    output = Path(args.output).resolve()
    if not root.is_dir():
        raise SystemExit("ROM input directory does not exist: " + str(root))
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "jarvis-rom-dissection-v1", "input_root": str(root),
        "file_inventory": [], "partition_images": [], "kernel_candidates": [],
        "device_tree_images": [], "filesystem_extraction": [], "payload_extraction": [], "super_extraction": [],
        "source_candidates": [], "limitations": []
    }
    files = collect_input_files(root)
    for path in files:
        sig = file_signature(path)
        report["file_inventory"].append({
            "path": str(path.relative_to(root)), "size": path.stat().st_size,
            "sha256": sha256(path), **sig
        })
    if len(files) >= MAX_ENTRIES:
        report["limitations"].append("The input tree reached the file inventory cap.")

    # Expand compressed partition images and legacy block-OTA data before scanning containers.
    work_root = output / "expanded"
    work_root.mkdir(parents=True, exist_ok=True)
    all_files = list(files)
    for path in files:
        sig=file_signature(path)["format"]
        if sig in {"gzip","bzip2","xz","zstd","lz4"}:
            decoded=work_root/(path.name+".decompressed")
            try:
                expanded=decompress_blob(path,decoded)
                if expanded != path and expanded.is_file():
                    all_files.append(expanded)
            except Exception as exc:
                report["limitations"].append("Could not decompress "+str(path.relative_to(root))+": "+str(exc)[:500])
    block_outputs=expand_legacy_block_ota(root,work_root/"block-ota",report)
    all_files.extend(block_outputs)
    payloads = [p for p in all_files if file_signature(p)["format"] == "android-ota-payload" or p.name.lower() == "payload.bin"]
    for index, payload in enumerate(payloads[:8]):
        all_files.extend(unpack_payload(payload, work_root / ("payload-" + str(index)), report))
    supers = [p for p in files if find_partition_name(p) == "super" or (p.name.lower() == "super.img")]
    for index, image in enumerate(supers[:4]):
        all_files.extend(unpack_super(image, work_root / ("super-" + str(index)), report))

    # Re-scan partition outputs so image roles come from bytes, not extensions.
    known_seen = set()
    for path in all_files:
        if not path.is_file():
            continue
        sig = file_signature(path)
        partition = find_partition_name(path)
        if sig["format"] in {"android-boot-image", "android-vendor-boot", "android-vbmeta", "android-dtb", "android-dt-table", "android-sparse", "ext4", "erofs"}:
            key = (str(path.resolve()), sig["format"])
            if key not in known_seen:
                known_seen.add(key)
                item = {
                    "path": str(path), "filename_hint": path.name,
                    "partition_hint": partition or None, "size": path.stat().st_size,
                    "sha256": sha256(path), **sig
                }
                if sig["format"] in {"android-dtb", "android-dt-table"}:
                    tree_item = {
                        "path": str(path),
                        "filename_hint": path.name,
                        "partition_hint": partition or None,
                        "format": sig["format"],
                        "size": path.stat().st_size,
                        "sha256": sha256(path),
                    }
                    report["device_tree_images"].append(tree_item)
                    if sig["format"] == "android-dt-table":
                        entries = extract_dtbo_table(path, output / "dtbos" / path.stem, report)
                        tree_item["entry_count"] = len(entries)
                        for entry in entries:
                            report["device_tree_images"].append({
                                **entry, "format": "android-dtb", "parent_dtbo": str(path)
                            })
                if sig["format"] in {"android-boot-image", "android-vendor-boot"}:
                    image_out = output / "unpacked-images" / (partition or path.stem)
                    try:
                        if args.unpack_bootimg and Path(args.unpack_bootimg).is_file():
                            result = run_tool([
                                sys.executable, args.unpack_bootimg, "--boot_img", str(path),
                                "--out", str(image_out)
                            ], timeout=180)
                            if result.returncode == 0:
                                item["unpack_method"] = "AOSP unpack_bootimg.py"
                                item["unpack_stdout"] = result.stdout[-2000:]
                            else:
                                item["unpack_warning"] = (result.stderr or result.stdout)[-2000:]
                        if not item.get("unpack_method") and sig["format"] == "android-boot-image":
                            header = parse_boot_header(path)
                            item["header"] = header
                            item["segments"] = extract_boot_segments(path, image_out, header)
                        if not item.get("unpack_method") and sig["format"] == "android-vendor-boot":
                            item["unpack_warning"] = "vendor_boot requires AOSP unpack_bootimg.py to parse its fragment table and DTB safely."
                    except Exception as exc:
                        item["unpack_warning"] = str(exc)[:2000]
                    for candidate in image_out.rglob("*") if image_out.exists() else []:
                        if not candidate.is_file():
                            continue
                        candidate_sig = file_signature(candidate)
                        if candidate_sig["format"] in {"android-dtb", "android-dt-table"} or candidate.name.lower().endswith((".dtb", ".dtbo")):
                            if candidate_sig["format"] == "android-dt-table":
                                entries = extract_dtbo_table(candidate, output / "dtbos" / candidate.stem, report)
                                for entry in entries:
                                    report["device_tree_images"].append({**entry, "format": "android-dtb", "parent_dtbo": str(candidate)})
                            else:
                                report["device_tree_images"].append({
                                    "path": str(candidate), "format": candidate_sig["format"],
                                    "size": candidate.stat().st_size, "sha256": sha256(candidate),
                                    "extracted_from": str(path)
                                })
                        if candidate.name.lower() in {"kernel", "image", "image.gz", "image.lz4", "image.xz", "image.zst"}:
                            decoded_kernel = decompress_blob(
                                candidate,
                                output / "working" / (candidate.name + ".kernel-unpacked")
                            )
                            evidence = kernel_evidence(decoded_kernel, output / "kernel-evidence")
                            evidence["original_payload"] = str(candidate)
                            evidence["compression_detected"] = (
                                file_signature(candidate)["format"] if decoded_kernel != candidate else "none-or-unavailable"
                            )
                            item.setdefault("kernel_payloads", []).append(evidence)
                            report["kernel_candidates"].append(evidence)
                        elif candidate.name.lower() in {"ramdisk", "vendor_ramdisk", "vendor_ramdisk00"} or "ramdisk" in candidate.name.lower():
                            ramdisk_root = output / "ramdisks" / candidate.stem
                            try:
                                decoded = decompress_blob(candidate, output / "working" / (candidate.name + ".decompressed"))
                                cpio_info = extract_newc_cpio(decoded, ramdisk_root) if file_signature(decoded)["format"] == "cpio" else {
                                    "files": [], "file_count": 0, "bytes_written": 0,
                                    "skipped": [], "note": "Ramdisk compression or archive format not recognized."
                                }
                                item.setdefault("ramdisks", []).append({
                                    "file": str(candidate), "decoded_format": file_signature(decoded)["format"],
                                    "extraction": cpio_info, "extracted_to": str(ramdisk_root)
                                })
                            except Exception as exc:
                                item.setdefault("ramdisk_errors", []).append(str(exc)[:1000])
                report["partition_images"].append(item)

    # Extract kernel-module filesystems and preserve all module/ABI evidence.
    fs_seen = set()
    for path in all_files:
        partition = find_partition_name(path)
        if partition not in {"vendor_dlkm", "system_dlkm", "odm_dlkm", "vendor", "system"} or not path.is_file():
            continue
        sig = file_signature(path)["format"]
        if sig not in {"ext4", "erofs", "android-sparse"}:
            continue
        if str(path.resolve()) in fs_seen:
            continue
        fs_seen.add(str(path.resolve()))
        extracted = extract_filesystem(path, partition, output)
        report["filesystem_extraction"].append(extracted)
    module_inventory = inspect_modules(output / "filesystem") if (output / "filesystem").exists() else {"count": 0, "modules": []}

    # Rehydrate the saved Jarvis analysis layer from a ROM cache. These files were
    # extracted and hashed during the previous run, so the next patching run can
    # reuse the exact kernel payload/config/ramdisk/module evidence without
    # uploading or dissecting the original multi-gigabyte ROM again.
    cache_root = root / "cache-evidence" / "analysis"
    cache_manifest_path = root / "metadata" / ".jarvis-rom-cache.json"
    cache_manifest = {}
    if cache_manifest_path.is_file():
        try:
            cache_manifest = json.loads(cache_manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cache_manifest = {}
    cached_kernel_evidence = []
    cached_kernel_root = cache_root / "unpacked-images"
    if cached_kernel_root.exists():
        for candidate in cached_kernel_root.rglob("*"):
            if not candidate.is_file() or candidate.name.lower() not in {"kernel", "image", "image.gz", "image.lz4"}:
                continue
            try:
                decoded_kernel = decompress_blob(
                    candidate,
                    output / "working" / (candidate.name + ".cached-kernel-unpacked")
                )
                evidence = kernel_evidence(decoded_kernel, output / "kernel-evidence")
                evidence["original_payload"] = str(candidate)
                evidence["reused_from_rom_cache"] = True
                cached_kernel_evidence.append(evidence)
            except (OSError, ValueError) as exc:
                report["limitations"].append("Saved kernel payload evidence could not be reopened: " + str(exc)[:500])
    existing_kernel_by_hash = {
        item.get("sha256"): item for item in report["kernel_candidates"] if item.get("sha256")
    }
    for evidence in cached_kernel_evidence:
        digest = evidence.get("sha256")
        if digest and digest in existing_kernel_by_hash:
            existing_kernel_by_hash[digest]["reused_from_rom_cache"] = True
            existing_kernel_by_hash[digest]["cached_kernel_path"] = evidence.get("file")
        else:
            report["kernel_candidates"].append(evidence)
            if digest:
                existing_kernel_by_hash[digest] = evidence

    cached_config_root = cache_root / "kernel-evidence"
    cached_configs = []
    if cached_config_root.exists():
        for config_path in cached_config_root.rglob("*.config"):
            if config_path.is_file():
                cached_configs.append({
                    "path": str(config_path.relative_to(root)),
                    "size": config_path.stat().st_size,
                    "sha256": sha256(config_path),
                    "reused_from_rom_cache": True,
                })
    cached_ramdisk_root = cache_root / "ramdisks"
    cached_ramdisk_files = [
        str(path.relative_to(root)) for path in cached_ramdisk_root.rglob("*")
        if path.is_file()
    ] if cached_ramdisk_root.exists() else []
    cached_dtbo_root = cache_root / "dtbos"
    cached_device_tree_files = [
        str(path.relative_to(root)) for path in cached_dtbo_root.rglob("*")
        if path.is_file()
    ] if cached_dtbo_root.exists() else []

    cached_module_root = cache_root / "modules"
    cached_module_inventory = inspect_modules(cached_module_root) if cached_module_root.exists() else {"count": 0, "modules": []}
    combined_modules = list(module_inventory.get("modules", []))
    known_module_paths = {item.get("path") for item in combined_modules}
    for item in cached_module_inventory.get("modules", []):
        item["reused_from_rom_cache"] = True
        if item.get("path") not in known_module_paths:
            combined_modules.append(item)
            known_module_paths.add(item.get("path"))
    module_inventory = {"count": len(combined_modules), "modules": combined_modules[:2000]}
    report["modules"] = module_inventory
    if cache_manifest:
        report["reused_rom_cache"] = {
            "format": cache_manifest.get("format", ""),
            "device": cache_manifest.get("device", ""),
            "kernel_release_candidates": cache_manifest.get("kernel_release_candidates", []),
            "recommended_source": cache_manifest.get("recommended_source"),
            "included_partitions": cache_manifest.get("included_partitions", []),
            "cached_kernel_payloads": cached_kernel_evidence,
            "cached_config_files": cached_configs,
            "cached_ramdisk_file_count": len(cached_ramdisk_files),
            "cached_device_tree_files": cached_device_tree_files,
            "cached_module_count": cached_module_inventory.get("count", 0),
            "status": "reused"
        }

    # Resolve the best-known source candidate from the extracted kernel fingerprints.
    versions = []
    for candidate in report["kernel_candidates"]:
        versions.extend(candidate.get("kernel_release_candidates", []))
    versions = sorted(set(versions))
    report["kernel_release_candidates"] = versions
    localversions = [x.get("localversion", "") for x in report["kernel_candidates"] if x.get("localversion")]
    report["source_revision_hints"] = extract_revision_hints(versions, localversions)
    # Source selection is intentionally delegated to the live organization resolver.
    # ROM/kernel releases change; there is no static kernel-version-to-repository table.
    report["source_candidates"] = []
    report["recommended_source"] = None
    if not report["partition_images"]:
        report["limitations"].append("No Android boot-family or partition filesystem image was recognized. The ROM may be encrypted, wrapped in an unsupported container, or incomplete.")
    if not report["kernel_candidates"]:
        report["limitations"].append("No kernel payload was recovered. Supply boot.img/vendor_kernel_boot or a full OTA payload containing those partitions.")
    if report["kernel_candidates"] and not report["source_candidates"]:
        report["limitations"].append("No source has been resolved yet. The live source-organization resolver will look for the embedded Git revision, then consider an unambiguous current provider branch.")
    report["binary_patch_assessment"] = {
        "status": "inspection-only",
        "can_add_susfs_without_source": False,
        "reason": "SUSFS changes kernel code, hooks, Kconfig and manager integration. An extracted prebuilt Image does not contain enough source/build state to safely recreate and relink those changes. Binary reverse engineering can identify build metadata and supported patch surfaces, but cannot reliably reconstruct the missing kernel source.",
        "possible_existing_support": any(bool(x.get("config_symbols", {}).get("CONFIG_KSU_SUSFS")) for x in report["kernel_candidates"]),
    }
    report_path = output / "rom-dissection-report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    # Drivers from partitions, ramdisks and a reused ROM cache alike.
    module_abi = read_module_abi([root, output])
    if module_abi["modules"]:
        (output / "rom-module-abi.json").write_text(json.dumps(module_abi), encoding="utf-8")
    print(json.dumps({
        "report": str(report_path),
        "files_inspected": len(report["file_inventory"]),
        "partition_images": len(report["partition_images"]),
        "kernel_candidates": len(report["kernel_candidates"]),
        "kernel_releases": report["kernel_release_candidates"],
        "modules_found": module_inventory["count"],
        "recommended_source": report["recommended_source"],
        "limitations": report["limitations"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, struct.error, subprocess.SubprocessError) as exc:
        print("ROM DISSECTION ERROR: " + str(exc), file=sys.stderr)
        raise SystemExit(2)
