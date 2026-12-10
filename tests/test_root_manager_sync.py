import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import root_manager_sync as manager


class RootManagerCatalogTests(unittest.TestCase):
    def test_kazesu_is_a_distinct_supported_manager_family(self):
        self.assertIn("kazesu", manager.MANAGERS)
        self.assertEqual(manager.normalize_manager("KazeSU"), "kazesu")
        self.assertEqual(manager.normalize_manager("kaze-su"), "kazesu")
        self.assertEqual(manager.MANAGERS["kazesu"]["kind"], "ksu")
        self.assertEqual(manager.MANAGERS["kazesu"]["susfs"], "source-preflight")
        self.assertIn("https://github.com/KazeSU/KazeSU/releases", manager.MANAGERS["kazesu"]["release_sources"])

    def test_kazesu_classic_susfs_is_blocked_before_source_changes(self):
        with self.assertRaises(SystemExit) as error:
            manager.validate_manager_susfs_compatibility("kazesu", True)
        self.assertIn("own manager-specific SUSFS ABI", str(error.exception))
        manager.validate_manager_susfs_compatibility("kazesu", False)
        manager.validate_manager_susfs_compatibility("kernelsu-next", True)

    def test_kazesu_release_apk_selection_requires_exact_arm64_asset_and_checksum(self):
        payload = b"verified-kazesu-arm64-apk-fixture"
        digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        release = {
            "tag_name": "v-test",
            "assets": [
                {"name": "KazeSU-arm64-v8a-release.apk", "digest": digest,
                 "browser_download_url": "https://downloads.example.invalid/kazesu-arm64.apk"},
                {"name": "KazeSU-armeabi-v7a-release.apk", "digest": digest,
                 "browser_download_url": "https://downloads.example.invalid/kazesu-armv7.apk"},
                {"name": "KazeSU-symbols.apk", "digest": digest,
                 "browser_download_url": "https://downloads.example.invalid/kazesu-symbols.apk"},
            ],
        }
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(manager, "read_json_url", return_value=release), \
                 patch.object(manager, "request_download", return_value=(payload, "https://downloads.example.invalid/kazesu-arm64.apk")):
                result = manager.download_release_apk("https://api.github.com/repos/KazeSU/KazeSU", Path(temp), "kazesu")
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["asset"], "KazeSU-arm64-v8a-release.apk")
            self.assertEqual(Path(result["path"]).read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
