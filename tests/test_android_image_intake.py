import importlib.util
import gzip
import tempfile
import unittest
from pathlib import Path
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "android_image_intake.py"
SPEC = importlib.util.spec_from_file_location("android_image_intake", SCRIPT)
IMAGE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(IMAGE)


def cpio_entry(name: str, body: bytes, mode: int = 0o100644) -> bytes:
    encoded = name.encode() + b"\0"
    fields = [1, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(encoded), 0]
    header = b"070701" + b"".join(f"{value:08x}".encode() for value in fields)
    result = header + encoded
    result += b"\0" * ((-len(result)) % 4)
    result += body
    result += b"\0" * ((-len(body)) % 4)
    return result


class AndroidImageIntakeTests(unittest.TestCase):
    def test_detects_android_boot_and_vendor_boot_headers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            boot = root / "boot.img"
            vendor = root / "vendor_boot.img"
            boot.write_bytes(b"ANDROID!" + b"\0" * 4096)
            vendor.write_bytes(b"VNDRBOOT" + b"\0" * 4096)
            self.assertEqual(IMAGE.signature(boot)["kind"], "android-boot-image")
            self.assertEqual(IMAGE.signature(vendor)["kind"], "android-vendor-boot-image")

    def test_detects_ota_sparse_ext4_vbmeta_and_common_containers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            samples = {
                "payload.bin": b"CrAU" + b"\0" * 120,
                "system.img": b"\x3a\xff\x26\xed" + b"\0" * 120,
                "vbmeta.img": b"AVB0" + b"\0" * 120,
                "package.zip": b"PK\x03\x04" + b"\0" * 120,
                "binary.elf": b"\x7fELF" + b"\0" * 120,
            }
            for name, header in samples.items():
                p = root / name
                p.write_bytes(header)
            ext4 = root / "ext4.img"
            ext4_bytes = bytearray(2048)
            ext4_bytes[1080:1082] = b"\x53\xef"
            ext4.write_bytes(ext4_bytes)
            expected = {
                "payload.bin": "android-ota-payload",
                "system.img": "android-sparse-image",
                "vbmeta.img": "android-vbmeta",
                "package.zip": "zip-container",
                "binary.elf": "elf-binary",
                "ext4.img": "ext4-filesystem-image",
            }
            for name, kind in expected.items():
                self.assertEqual(IMAGE.signature(root / name)["kind"], kind, name)

    def test_safe_archive_scan_finds_nested_boot_and_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "rom.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("images/boot.img", b"ANDROID!" + b"\0" * 100)
                z.writestr("payload.bin", b"CrAU" + b"\0" * 100)
                z.writestr("docs/readme.txt", "ROM")
            found = IMAGE.list_archive_images(archive)
            self.assertIn("images/boot.img", found)
            self.assertIn("payload.bin", found)

    def test_cpio_extracts_regular_file_and_rejects_traversal_and_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "ramdisk.cpio"
            archive.write_bytes(
                cpio_entry("init.rc", b"on early-init\n") +
                cpio_entry("../../escape", b"owned") +
                cpio_entry("system-link", b"target", 0o120777)
            )
            result = IMAGE.extract_newc(archive, root / "out")
            self.assertEqual((root / "out" / "init.rc").read_bytes(), b"on early-init\n")
            self.assertFalse((root / "escape").exists())
            self.assertEqual(len(result["files"]), 1)
            self.assertEqual(len(result["skipped"]), 2)

    def test_rejects_oversized_cpio_before_reading(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "large.cpio"
            archive.write_bytes(b"x")
            original = IMAGE.MAX_IMAGE_BYTES
            try:
                IMAGE.MAX_IMAGE_BYTES = 0
                with self.assertRaisesRegex(ValueError, "bounded extraction limit"):
                    IMAGE.extract_newc(archive, root / "out")
            finally:
                IMAGE.MAX_IMAGE_BYTES = original

    def test_missing_sparse_tool_is_reported_without_failing_source_intake(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sparse = root / "super.img"
            sparse.write_bytes(b"\x3a\xff\x26\xed" + b"\0" * 64)
            self.assertEqual(
                IMAGE.convert_sparse(sparse, root / "out", {})["status"],
                "simg2img-not-installed",
            )


    def test_compressed_boot_image_is_expanded_by_content_signature(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "boot.img.gz"
            with gzip.open(source, "wb") as handle:
                handle.write(b"ANDROID!" + b"\\0" * 4096)
            target, details = IMAGE.decompress_image_candidate(
                source, root / "out", {"lz4": "", "zstd": ""}
            )
            self.assertEqual(IMAGE.signature(target)["kind"], "android-boot-image")
            self.assertEqual(details["format"], ".gz")

    def test_nested_zip_is_extracted_for_image_discovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            nested = root / "ota.zip"
            with zipfile.ZipFile(nested, "w") as archive:
                archive.writestr("images/boot.img", b"ANDROID!" + b"\\0" * 128)
            result = IMAGE.expand_nested_archives(root, root / "inspection")
            self.assertEqual(result[0]["status"], "extracted")
            candidates = IMAGE.find_candidates(root / "inspection")
            self.assertTrue(any(p.name == "boot.img" for p in candidates))

    def test_nested_zip_traversal_is_skipped_without_writing_outside(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            nested = root / "unsafe.zip"
            with zipfile.ZipFile(nested, "w") as archive:
                archive.writestr("../../escape.img", b"ANDROID!" + b"\\0" * 128)
            result = IMAGE.expand_nested_archives(root, root / "inspection")
            self.assertEqual(result[0]["status"], "skipped")
            self.assertFalse((root / "escape.img").exists())

if __name__ == "__main__":
    unittest.main()
