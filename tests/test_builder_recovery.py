import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from builder_recovery import diagnose, retry_command


class BuilderRecoveryTests(unittest.TestCase):
    def test_oom_is_the_only_safe_automatic_retry(self):
        report = diagnose("clang: error: unable to execute command: Killed", 137)
        self.assertEqual(report["category"], "resource-exhaustion")
        self.assertEqual(report["safe_retry"], "make-j1")
        self.assertIsNone(retry_command(["make", "-C", "kernel", "-j4", "Image"], report))
        self.assertEqual(
            retry_command(["make", "-C", "kernel", "-j4", "Image"], report),
            ["make", "-C", "kernel", "-j1", "Image"],
        )

    def test_non_make_command_is_never_retried(self):
        report = diagnose("out of memory: Killed process", 137)
        self.assertIsNone(retry_command(["clang", "file.c"], report))

    def test_source_compile_failure_is_diagnosed_without_automatic_patch(self):
        report = diagnose("drivers/example.c:42:9: error: unknown field", 2)
        self.assertEqual(report["category"], "source-compile-error")
        self.assertEqual(report["safe_retry"], "none")
        self.assertFalse(report["automatic_fix_applied"])

    def test_missing_host_tool_has_actionable_guidance(self):
        report = diagnose("aarch64-linux-gnu-gcc: command not found", 127)
        self.assertEqual(report["category"], "missing-host-tool")
        self.assertIn("Install", report["recommended_action"])


if __name__ == "__main__":
    unittest.main()
