import gzip
import importlib.util
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import fetch_source as SOURCE


class UniversalSourceIntakeTests(unittest.TestCase):
    def test_direct_boot_image_is_preserved_by_signature_not_extension(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "download-without-extension"
            raw.write_bytes(b"ANDROID!" + b"\0" * 4096)
            dest = root / "dest"
            kind = SOURCE.safe_extract(raw, dest, "mystery-download")
            self.assertEqual(kind, "android-image")
            found = list((dest / "source-input").iterdir())
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0].read_bytes().startswith(b"ANDROID!"))

    def test_compressed_boot_image_is_decompressed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "boot.img.gz"
            with gzip.open(archive, "wb") as handle:
                handle.write(b"ANDROID!" + b"\0" * 4096)
            dest = root / "dest"
            kind = SOURCE.safe_extract(archive, dest, archive.name)
            self.assertEqual(kind, "android-image")
            image = dest / "source-input" / "boot.img"
            self.assertTrue(image.is_file())
            self.assertTrue(image.read_bytes().startswith(b"ANDROID!"))

    def test_html_download_page_is_not_saved_as_a_source_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            page = root / "boot.img"
            page.write_text("<!doctype html><html><body>Sign in to download</body></html>")
            with self.assertRaises(SystemExit):
                SOURCE.safe_extract(page, root / "dest", page.name)
            self.assertFalse((root / "dest" / "source-input" / page.name).exists())

    def test_zip_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "unsafe.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("../../escape.txt", "unsafe")
            with self.assertRaises(SystemExit):
                SOURCE.safe_extract(archive, root / "dest", archive.name)
            self.assertFalse((root / "escape.txt").exists())

    def test_sourceforge_and_temporary_download_urls_skip_git_probe(self):
        self.assertFalse(SOURCE.looks_like_git_repository(
            "https://sourceforge.net/projects/example/files/boot.img/download"))
        self.assertFalse(SOURCE.looks_like_git_repository(
            "https://jarvis.example.workers.dev/api/cloud-builder/source/550e8400-e29b-41d4-a716-446655440000/abc123/file.img"))
        self.assertTrue(SOURCE.looks_like_git_repository("https://github.com/example/kernel"))

    def test_temporary_upload_capability_is_redacted_from_source_metadata(self):
        url = ("https://jarvis.example.workers.dev/api/cloud-builder/source/"
               "550e8400-e29b-41d4-a716-446655440000/secret-capability-token/boot.img")
        redacted = SOURCE.redact_source_url(url)
        self.assertNotIn("secret-capability-token", redacted)
        self.assertIn("[temporary-upload]", redacted)

    def test_nested_archive_image_paths_are_listed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "rom.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("firmware/boot.img", b"ANDROID!" + b"\0" * 120)
                handle.writestr("firmware/payload.bin", b"CrAU" + b"\0" * 120)
            result = SOURCE.inspect_zip_profile(archive)
            self.assertEqual(result["profile"], "android-rom-package")
            self.assertIn("boot.img", result["rom_markers"])


if __name__ == "__main__":
    unittest.main()
