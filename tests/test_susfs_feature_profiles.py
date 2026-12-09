import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from susfs_feature_profiles import build_feature_plan

SYMBOLS = [
    "KSU_SUSFS_SUS_PATH",
    "KSU_SUSFS_SUS_MOUNT",
    "KSU_SUSFS_SUS_KSTAT",
    "KSU_SUSFS_SPOOF_UNAME",
    "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
    "KSU_SUSFS_SUS_OVERLAYFS",
    "KSU_SUSFS_AUTO_ADD_SUS_KSU_DEFAULT_MOUNT",
    "KSU_SUSFS_AUTO_ADD_SUS_BIND_MOUNT",
    "KSU_SUSFS_AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT",
    "KSU_SUSFS_SPOOF_BOOTCONFIG",
    "KSU_SUSFS_OPEN_REDIRECT",
    "KSU_SUSFS_ENABLE_LOG",
    "KSU_SUSFS_SUS_SU",
    "KSU_SUSFS_HAS_MAGIC_MOUNT",
]


class SusfsFeatureProfileTests(unittest.TestCase):
    def test_recommended_is_hiding_focused_and_dependency_aware(self):
        plan = build_feature_plan(SYMBOLS, "recommended", "", "")
        selected = set(plan["selected_symbols"])
        for name in (
            "KSU_SUSFS_SUS_PATH",
            "KSU_SUSFS_SUS_MOUNT",
            "KSU_SUSFS_SUS_KSTAT",
            "KSU_SUSFS_SPOOF_UNAME",
            "KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
            "KSU_SUSFS_SUS_OVERLAYFS",
        ):
            self.assertIn(name, selected)
        for name in (
            "KSU_SUSFS_AUTO_ADD_SUS_KSU_DEFAULT_MOUNT",
            "KSU_SUSFS_AUTO_ADD_SUS_BIND_MOUNT",
            "KSU_SUSFS_AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT",
            "KSU_SUSFS_SPOOF_BOOTCONFIG",
            "KSU_SUSFS_OPEN_REDIRECT",
            "KSU_SUSFS_ENABLE_LOG",
            "KSU_SUSFS_SUS_SU",
            "KSU_SUSFS_HAS_MAGIC_MOUNT",
        ):
            self.assertNotIn(name, selected)
        blocked = {x["symbol"] for x in plan["skipped_or_blocked"]}
        self.assertIn("KSU_SUSFS_AUTO_ADD_SUS_BIND_MOUNT", blocked)

    def test_magic_mount_helpers_are_enabled_only_when_source_config_proves_support(self):
        config = "CONFIG_KSU_SUSFS_HAS_MAGIC_MOUNT=y\n"
        plan = build_feature_plan(SYMBOLS, "recommended", "", config)
        selected = set(plan["selected_symbols"])
        self.assertIn("KSU_SUSFS_AUTO_ADD_SUS_KSU_DEFAULT_MOUNT", selected)
        self.assertIn("KSU_SUSFS_AUTO_ADD_SUS_BIND_MOUNT", selected)
        self.assertNotIn("KSU_SUSFS_AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT", selected)
        self.assertNotIn("KSU_SUSFS_HAS_MAGIC_MOUNT", selected)

    def test_custom_profile_accepts_exact_detected_symbols(self):
        plan = build_feature_plan(
            SYMBOLS, "custom", "SUS_PATH, KSU_SUSFS_OPEN_REDIRECT", ""
        )
        self.assertEqual(
            set(plan["selected_symbols"]),
            {"KSU_SUSFS_SUS_PATH", "KSU_SUSFS_OPEN_REDIRECT"},
        )

    def test_custom_profile_rejects_unavailable_or_unsupported_dependencies(self):
        with self.assertRaisesRegex(ValueError, "not present"):
            build_feature_plan(SYMBOLS, "custom", "NOT_A_REAL_FEATURE", "")
        with self.assertRaisesRegex(ValueError, "HAS_MAGIC_MOUNT"):
            build_feature_plan(
                SYMBOLS, "custom", "AUTO_ADD_SUS_BIND_MOUNT", ""
            )
        with self.assertRaisesRegex(ValueError, "separate audited integration"):
            build_feature_plan(SYMBOLS, "custom", "SUS_SU", "")

    def test_all_profile_never_fabricates_manager_capability(self):
        plan = build_feature_plan(SYMBOLS, "all", "", "")
        self.assertNotIn("KSU_SUSFS_HAS_MAGIC_MOUNT", plan["selected_symbols"])
        self.assertIn("KSU_SUSFS_OPEN_REDIRECT", plan["selected_symbols"])
        self.assertNotIn("KSU_SUSFS_SUS_SU", plan["selected_symbols"])
        self.assertIn(
            "SUS_SU",
            {item["symbol"].removeprefix("KSU_SUSFS_") for item in plan["skipped_or_blocked"]},
        )

    def test_feature_advice_explains_effect_recommendation_and_consequence(self):
        plan = build_feature_plan(SYMBOLS, "recommended", "", "")
        for feature in plan["features"]:
            self.assertTrue(feature.get("what"), feature["symbol"])
            self.assertTrue(feature.get("recommendation"), feature["symbol"])
            self.assertTrue(feature.get("consequence"), feature["symbol"])
            self.assertTrue(feature.get("risk"), feature["symbol"])
            self.assertTrue(feature.get("when"), feature["symbol"])


    def test_all_profile_keeps_unknown_manager_symbols_disabled(self):
        symbols = SYMBOLS + ["KSU_SUSFS_FORK_EXPERIMENTAL_UNKNOWN"]
        plan = build_feature_plan(symbols, "all", "", "")
        self.assertNotIn("KSU_SUSFS_FORK_EXPERIMENTAL_UNKNOWN", plan["selected_symbols"])
        self.assertIn(
            "KSU_SUSFS_FORK_EXPERIMENTAL_UNKNOWN",
            {item["symbol"] for item in plan["skipped_or_blocked"]},
        )


if __name__ == "__main__":
    unittest.main()
