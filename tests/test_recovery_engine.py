from __future__ import annotations
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import recovery_engine as recovery


class RecoveryClassificationTests(unittest.TestCase):
    def test_network_failures_are_recognized_for_python_wrapped_downloads(self):
        self.assertEqual(
            recovery.classify_failure(["python3","scripts/fetch_source.py"],
                                      "Temporary failure in name resolution",{}),
            "transient-network"
        )

    def test_gradle_dependency_failure_is_classified(self):
        self.assertEqual(
            recovery.classify_failure(["./gradlew","assembleDebug"],
                                      "Could not resolve all files for configuration ':app:debugRuntimeClasspath'.",{}),
            "gradle-dependency-network"
        )

    def test_kernel_oom_failure_is_classified(self):
        self.assertEqual(
            recovery.classify_failure(["make","-j4"],"clang: error: unable to execute command: Killed",{}),
            "memory-pressure"
        )

    def test_automatic_kernel_compiler_fallback_requires_auto_policy(self):
        command=["make","-j2"]
        env={"JARVIS_TOOLCHAIN_MODE_AUTO":"false","CROSS_COMPILE":"aarch64-linux-gnu-"}
        with patch.object(recovery.shutil,"which",return_value="/usr/bin/aarch64-linux-gnu-gcc"):
            self.assertIsNone(recovery._safe_repair(command,None,env,"unknown argument","kernel-compiler-flags",1))
        env["JARVIS_TOOLCHAIN_MODE_AUTO"]="true"
        with patch.object(recovery.shutil,"which",return_value="/usr/bin/aarch64-linux-gnu-gcc"):
            repaired=recovery._safe_repair(command,None,env,"unknown argument","kernel-compiler-flags",1)
        self.assertIsNotNone(repaired)
        self.assertEqual(repaired[1]["JARVIS_RECOVERY_TOOLCHAIN"],"gcc-fallback")

    def test_parallel_jobs_are_reduced_after_memory_pressure(self):
        repaired=recovery._safe_repair(
            ["make","-C","kernel","-j8"],None,{},"Killed","memory-pressure",1
        )
        self.assertIsNotNone(repaired)
        self.assertIn("-j1",repaired[0])

    def test_gradle_network_retry_adds_refresh_dependencies(self):
        repaired=recovery._safe_repair(
            ["./gradlew","assembleDebug"],Path("/tmp/project"),{},
            "Could not resolve com.android.tools.build:gradle","gradle-dependency-network",1
        )
        self.assertIsNotNone(repaired)
        self.assertIn("--refresh-dependencies",repaired[0])
        self.assertIn("--no-daemon",repaired[0])


class ArtifactSelfCheckTests(unittest.TestCase):
    def test_valid_zip_passes_and_hash_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with zipfile.ZipFile(root/"module.zip","w") as archive:
                archive.writestr("module.prop","id=test\n")
            result=recovery.validate_artifacts("module-zip",root)
            self.assertEqual(result["status"],"passed")
            self.assertTrue(result["manifest"][0]["sha256"])

    def test_corrupt_zip_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"bad.zip").write_bytes(b"not a zip")
            result=recovery.validate_artifacts("module-zip",root)
            self.assertEqual(result["status"],"failed")
            self.assertIn("invalid-zip",{x["issue"] for x in result["findings"]})

    def test_android_apk_requires_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with zipfile.ZipFile(root/"app.apk","w") as archive:
                archive.writestr("classes.dex",b"dex")
            result=recovery.validate_artifacts("android-app",root)
            self.assertEqual(result["status"],"failed")
            self.assertIn("apk-manifest-missing",{x["issue"] for x in result["findings"]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
