from __future__ import annotations

import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts import fetch_source


class SourceForgeFolderIntakeTests(unittest.TestCase):
    def setUp(self):
        self.folder = "https://sourceforge.net/projects/fakhrads-builds/files/onyx/DerpFest/17/20261123/"

    def test_sourceforge_folder_is_never_rewritten_as_a_file_download(self):
        with patch.object(fetch_source, "check_public_url", side_effect=lambda value: urlsplit(value)):
            normalized = fetch_source.normalize_download_url(self.folder)
        self.assertEqual(normalized, self.folder)
        self.assertNotIn("/download", normalized)

    def test_sourceforge_archive_file_gets_its_download_endpoint(self):
        file_url = "https://sourceforge.net/projects/example/files/kernel-source.tar.gz"
        with patch.object(fetch_source, "check_public_url", side_effect=lambda value: urlsplit(value)):
            normalized = fetch_source.normalize_download_url(file_url)
        self.assertEqual(normalized, file_url + "/download")

    def test_sourceforge_project_root_resolves_to_its_files_directory(self):
        project_url = "https://sourceforge.net/projects/example"
        with patch.object(fetch_source, "check_public_url", side_effect=lambda value: urlsplit(value)):
            normalized = fetch_source.normalize_download_url(project_url)
        self.assertEqual(normalized, "https://sourceforge.net/projects/example/files/")

    def test_dotted_sourceforge_folder_name_is_not_mistaken_for_a_file(self):
        folder = "https://sourceforge.net/projects/example/files/android-6.6"
        entries = [{
            "name": "android-6.6-kernel-source.tar.gz",
            "url": "https://sourceforge.net/projects/example/files/android-6.6/android-6.6-kernel-source.tar.gz/download",
            "text": "Android 6.6 kernel source",
        }]
        with patch.object(fetch_source, "sourceforge_rss_files", return_value=(entries, "rss://fixture")):
            resolved = fetch_source.resolve_sourceforge_folder(folder, "kernel")
        self.assertEqual(resolved, entries[0]["url"])

    def test_kernel_request_from_rom_folder_resolves_one_rom_as_reference_candidate(self):
        entries = [{
            "name": "DerpFest-17-onyx-20261123.zip",
            "url": "https://sourceforge.net/projects/fakhrads-builds/files/onyx/DerpFest/17/20261123/DerpFest-17-onyx-20261123.zip/download",
            "text": "DerpFest 17 onyx",
        }]
        with patch.object(fetch_source, "sourceforge_rss_files", return_value=(entries, "rss://fixture")):
            resolved = fetch_source.resolve_sourceforge_folder(self.folder, "kernel")
        self.assertEqual(resolved, entries[0]["url"])
        self.assertTrue(resolved.endswith(".zip/download"))

    def test_kernel_source_folder_resolves_unique_kernel_archive(self):
        entries = [{
            "name": "onyx-kernel-source-android16.tar.gz",
            "url": "https://sourceforge.net/projects/example/files/kernel/onyx-kernel-source-android16.tar.gz/download",
            "text": "Kernel source archive",
        }]
        folder = "https://sourceforge.net/projects/example/files/kernel/"
        with patch.object(fetch_source, "sourceforge_rss_files", return_value=(entries, "rss://fixture")):
            resolved = fetch_source.resolve_sourceforge_folder(folder, "kernel")
        self.assertEqual(resolved, entries[0]["url"])

    def test_ambiguous_sourceforge_folder_does_not_guess_between_kernel_archives(self):
        entries = [
            {"name": "onyx-kernel-source-a.tar.gz", "url": "https://sourceforge.net/a", "text": "A"},
            {"name": "onyx-kernel-source-b.tar.gz", "url": "https://sourceforge.net/b", "text": "B"},
        ]
        folder = "https://sourceforge.net/projects/example/files/kernel/"
        import io
        from contextlib import redirect_stderr
        diagnostic = io.StringIO()
        with patch.object(fetch_source, "sourceforge_rss_files", return_value=(entries, "rss://fixture")):
            with redirect_stderr(diagnostic):
                with self.assertRaises(SystemExit) as caught:
                    fetch_source.resolve_sourceforge_folder(folder, "kernel")
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("multiple possible source archives", diagnostic.getvalue().lower())


if __name__ == "__main__":
    unittest.main()
