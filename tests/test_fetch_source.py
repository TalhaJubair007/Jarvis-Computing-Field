import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest.mock import patch

import scripts.fetch_source as source


class SourceForgeIntakeTests(unittest.TestCase):
    def normalize_without_dns(self, url: str) -> str:
        with patch.object(source, "check_public_url", side_effect=urllib.parse.urlsplit):
            return source.normalize_download_url(url)

    def test_sourceforge_download_endpoint_uses_direct_mirror(self):
        url = "https://sourceforge.net/projects/fakhrads-builds/files/onyx/DerpFest/17/build.zip/download?use_mirror=autoselect"
        self.assertEqual(
            self.normalize_without_dns(url),
            "https://downloads.sourceforge.net/project/fakhrads-builds/onyx/DerpFest/17/build.zip",
        )

    def test_sourceforge_file_path_without_download_suffix_uses_direct_mirror(self):
        url = "https://sourceforge.net/projects/example/files/kernel/linux-6.6.tar.xz"
        self.assertEqual(
            self.normalize_without_dns(url),
            "https://downloads.sourceforge.net/project/example/kernel/linux-6.6.tar.xz",
        )

    def test_sourceforge_folder_url_is_not_mistaken_for_a_file(self):
        url = "https://sourceforge.net/projects/example/files/onyx/DerpFest/17/"
        self.assertEqual(self.normalize_without_dns(url), url)

    def test_dotted_sourceforge_folder_is_not_mistaken_for_an_archive(self):
        url = "https://sourceforge.net/projects/example/files/releases/v2.4.0/"
        self.assertEqual(self.normalize_without_dns(url), url)

    def test_folder_resolution_rom_reference_becomes_an_archive_without_git_probe(self):
        folder = "https://sourceforge.net/projects/fakhrads-builds/files/onyx/DerpFest/17/"
        candidate = {
            "name": "DerpFest-v17-onyx.zip",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/DerpFest/17/DerpFest-v17-onyx.zip/download",
            "text": "DerpFest-v17-onyx.zip",
        }
        with patch.object(source, "sourceforge_rss_files", return_value=([candidate], "fixture-feed")):
            resolved = source.resolve_sourceforge_folder(folder, purpose="kernel")
        direct = self.normalize_without_dns(resolved)
        self.assertEqual(direct, "https://downloads.sourceforge.net/project/fakhrads-builds/onyx/DerpFest/17/DerpFest-v17-onyx.zip")
        self.assertTrue(source.is_archive_url(direct))

    def test_archive_url_classifier_handles_supported_archive_suffixes(self):
        for suffix in (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst"):
            with self.subTest(suffix=suffix):
                self.assertTrue(source.is_archive_url("https://downloads.example.test/source" + suffix))
        self.assertFalse(source.is_archive_url("https://github.com/example/kernel.git"))
        self.assertFalse(source.is_archive_url("https://example.test/source/"))

    def test_safe_extract_accepts_a_small_zip_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "source.zip"
            target = root / "out"
            target.mkdir()
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
                zipped.writestr("kernel/Makefile", "all:; @true\n")
                zipped.writestr("kernel/Kconfig", "menu \"Kernel\"\n")
            self.assertEqual(source.safe_extract(archive, target), "zip")
            self.assertTrue((target / "kernel/Makefile").is_file())

    def test_safe_extract_rejects_zip_path_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "unsafe.zip"
            target = root / "out"
            target.mkdir()
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("../escape.txt", "not allowed")
            with self.assertRaises(SystemExit):
                source.safe_extract(archive, target)
            self.assertFalse((root / "escape.txt").exists())

    def test_safe_extract_rejects_extreme_compression_ratio(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "ratio.zip"
            target = root / "out"
            target.mkdir()
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
                zipped.writestr("zeros.bin", bytes(200_000))
            with self.assertRaises(SystemExit):
                source.safe_extract(archive, target)


if __name__ == "__main__":
    unittest.main()
