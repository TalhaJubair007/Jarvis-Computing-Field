from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts import susfs_options


KCONFIG = """menu "KernelSU - SUSFS"
config KSU_SUSFS
    bool "KernelSU addon - SUSFS"
    depends on KSU
    default y

config KSU_SUSFS_SUS_PATH
    bool "Enable to hide suspicious path"
    depends on KSU_SUSFS
    default y
    help
      Allow hiding user-defined suspicious paths.
      May cause performance loss and side-channel risk.

config KSU_SUSFS_SUS_MOUNT
    bool "Enable to hide suspicious mounts"
    depends on KSU_SUSFS
    default y
    help
      Allow hiding suspicious mounts from proc mount interfaces.

config KSU_SUSFS_SUS_KSTAT
    bool "Enable to spoof suspicious kstat"
    depends on KSU_SUSFS
    default y
    help
      Spoof metadata for user-defined files and directories.

config KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS
    bool "Hide KSU and SUSFS symbols"
    depends on KSU_SUSFS
    default y
    help
      Hide KSU and SUSFS symbols from kallsyms.

config KSU_SUSFS_OPEN_REDIRECT
    bool "Experimental path redirect"
    depends on KSU_SUSFS
    default y
    help
      Experimental option. Processes with access to both paths may detect redirection.
endmenu
"""


class SusfsFeatureSelectionTests(unittest.TestCase):
    def _source(self, root: Path) -> Path:
        kconfig = root / "drivers/kernelsu/Kconfig"
        kconfig.parent.mkdir(parents=True)
        kconfig.write_text(KCONFIG, encoding="utf-8")
        return kconfig

    def test_hide_core_selects_available_hiding_features_not_every_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kconfig = self._source(root)
            plan = susfs_options.build_feature_plan(root, str(kconfig), "hide-core")
            selected = set(plan["selected_features"])
            self.assertIn("KSU_SUSFS_SUS_PATH", selected)
            self.assertIn("KSU_SUSFS_SUS_MOUNT", selected)
            self.assertIn("KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS", selected)
            self.assertNotIn("KSU_SUSFS_OPEN_REDIRECT", selected)
            self.assertEqual(plan["config"]["KSU"], "y")
            self.assertEqual(plan["config"]["KSU_SUSFS"], "y")
            self.assertEqual(plan["config"]["KSU_SUSFS_OPEN_REDIRECT"], "n")
            path = next(x for x in plan["feature_options"] if x["symbol"] == "KSU_SUSFS_SUS_PATH")
            self.assertIn("performance-impact", path["tags"])
            self.assertTrue(path["risk_flags"])

    def test_custom_overrides_can_disable_recommended_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kconfig = self._source(root)
            plan = susfs_options.build_feature_plan(
                root, str(kconfig), "hide-core",
                {"KSU_SUSFS_SUS_PATH": False, "KSU_SUSFS_SUS_MOUNT": "n"},
            )
            self.assertNotIn("KSU_SUSFS_SUS_PATH", plan["selected_features"])
            self.assertEqual(plan["config"]["KSU_SUSFS_SUS_PATH"], "n")
            self.assertEqual(plan["config"]["KSU_SUSFS_SUS_MOUNT"], "n")

    def test_experimental_option_requires_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kconfig = self._source(root)
            with self.assertRaisesRegex(ValueError, "experimental"):
                susfs_options.build_feature_plan(
                    root, str(kconfig), "custom",
                    {"KSU_SUSFS_OPEN_REDIRECT": True},
                )
            plan = susfs_options.build_feature_plan(
                root, str(kconfig), "custom",
                {"KSU_SUSFS_OPEN_REDIRECT": True},
                allow_experimental=True,
            )
            self.assertIn("KSU_SUSFS_OPEN_REDIRECT", plan["selected_features"])

    def test_unknown_feature_is_rejected_for_the_active_manager(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kconfig = self._source(root)
            with self.assertRaisesRegex(ValueError, "not exposed"):
                susfs_options.build_feature_plan(
                    root, str(kconfig), "custom",
                    {"KSU_SUSFS_FEATURE_FROM_ANOTHER_MANAGER": True},
                )

    def test_all_compatible_profile_skips_diagnostic_and_caution_features_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kconfig = self._source(root)
            plan = susfs_options.build_feature_plan(root, str(kconfig), "all-compatible")
            selected = set(plan["selected_features"])
            self.assertIn("KSU_SUSFS_SUS_MOUNT", selected)
            self.assertNotIn("KSU_SUSFS_OPEN_REDIRECT", selected)


if __name__ == "__main__":
    unittest.main()
