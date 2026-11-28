from __future__ import annotations
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import recovery_engine as recovery
from scripts import advanced_options
from scripts import feature_discovery
from scripts import security_lab
from scripts import universal_build
from scripts import root_manager_sync
from scripts import kernel_toolchain as toolchain_module
from scripts.kernel_toolchain import resolve_kernel_toolchain


class ManagerIntegrationHelperTests(unittest.TestCase):
    def test_every_supported_manager_has_an_explicit_integration_type(self):
        expected = {
            "kernelsu-next": "ksu",
            "kernelsu": "ksu",
            "bakasu": "ksu",
            "sukisu-nova": "ksu",
            "kowsu": "ksu",
            "finasu": "ksu",
            "apatch": "boot-image",
            "magisk": "boot-image",
            "kernelpatch": "kpm-engine",
            "custom": "custom-kernel-integration",
            "none": "no-manager",
        }
        for manager, kind in expected.items():
            with self.subTest(manager=manager):
                self.assertEqual(root_manager_sync.manager_compatibility(manager)["kind"], kind)

    def test_supported_susfs_kernel_managers_pass_preflight(self):
        for manager in ("kernelsu-next", "kernelsu", "bakasu", "sukisu-nova", "custom"):
            with self.subTest(manager=manager):
                self.assertEqual(
                    root_manager_sync.validate_manager_feature_compatibility(manager, True)["id"],
                    manager,
                )

    def test_known_unsupported_susfs_combinations_fail_before_mutation(self):
        for manager in ("kowsu", "apatch", "magisk", "kernelpatch", "none"):
            with self.subTest(manager=manager):
                with self.assertRaises(ValueError):
                    root_manager_sync.validate_manager_feature_compatibility(manager, True)

    def test_finasu_requires_susfs(self):
        with self.assertRaisesRegex(ValueError, "requires SUSFS"):
            root_manager_sync.validate_manager_feature_compatibility("finasu", False)

    def test_apatch_and_magisk_are_not_misreported_as_kernel_drivers(self):
        for manager in ("apatch", "magisk"):
            with self.subTest(manager=manager):
                capability = root_manager_sync.manager_compatibility(manager)
                self.assertEqual(capability["kernel_driver"], "not-a-CONFIG_KSU-driver")
                self.assertEqual(capability["kind"], "boot-image")

    def test_kernelpatch_is_reported_as_kpm_engine(self):
        capability = root_manager_sync.manager_compatibility("kernelpatch")
        self.assertEqual(capability["kind"], "kpm-engine")
        self.assertEqual(capability["susfs"], "unsupported")


    def test_root_manager_switch_policy_preserves_provider_by_default(self):
        existing={"manager":"kernelsu-next"}
        with self.assertRaisesRegex(ValueError,"preserve"):
            root_manager_sync.manager_switch_decision(existing,"kernelsu","preserve")
        with self.assertRaisesRegex(ValueError,"never-switch"):
            root_manager_sync.manager_switch_decision(existing,"kernelsu","never-switch")

    def test_additive_policy_rejects_two_conflicting_ksu_kernel_drivers(self):
        with self.assertRaisesRegex(ValueError,"same CONFIG_KSU integration slot"):
            root_manager_sync.manager_switch_decision({"manager":"kernelsu-next"},"sukisu-nova","additive")

    def test_replace_policy_authorizes_a_backed_up_ksu_driver_switch(self):
        result=root_manager_sync.manager_switch_decision({"manager":"kernelsu-next"},"kernelsu","replace")
        self.assertTrue(result["allowed"])
        self.assertTrue(result["switch_required"])
        self.assertEqual(result["operation"],"replace-with-provider-backup")

    def test_explicit_allow_switch_overrides_default_preserve_policy(self):
        result=root_manager_sync.manager_switch_decision(
            {"manager":"kernelsu-next"},"kernelsu","preserve",allow_switch=True
        )
        self.assertTrue(result["allowed"])
        self.assertTrue(result["switch_required"])
        self.assertEqual(result["policy"],"replace")

    def test_additive_policy_keeps_boot_image_manager_as_separate_companion(self):
        result=root_manager_sync.manager_switch_decision({"manager":"kernelsu-next"},"apatch","additive")
        self.assertTrue(result["allowed"])
        self.assertFalse(result["switch_required"])
        self.assertEqual(result["operation"],"add-separate-companion")

    def test_same_manager_does_not_trigger_switch_under_any_safe_policy(self):
        for policy in ("preserve","additive","replace","never-switch"):
            with self.subTest(policy=policy):
                result=root_manager_sync.manager_switch_decision({"manager":"kernelsu-next"},"kernelsu-next",policy)
                self.assertTrue(result["allowed"])
                self.assertFalse(result["switch_required"])

    def test_root_manager_inspect_only_never_downloads_or_changes_provider_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"kernel"
            (root/"arch/arm64/configs").mkdir(parents=True)
            drivers=root/"drivers"
            drivers.mkdir()
            (drivers/"Kconfig").write_text('menu "Drivers"\nendmenu\n',encoding="utf-8")
            (drivers/"Makefile").write_text("# provider drivers\n",encoding="utf-8")
            (root/"Makefile").write_text("VERSION = 6\nPATCHLEVEL = 6\n",encoding="utf-8")
            before_make=(drivers/"Makefile").read_bytes()
            before_kconfig=(drivers/"Kconfig").read_bytes()
            report=Path(tmp)/"manager-inspection.json"
            argv=[
                "root_manager_sync.py","--source",str(root),"--manager","kernelsu-next",
                "--manager-url","https://github.com/KernelSU-Next/KernelSU-Next.git",
                "--manager-mode","ci-latest","--manager-variant","spoofed",
                "--susfs-enabled","--inspect-only","--output",str(report)
            ]
            with patch.object(root_manager_sync.sys,"argv",argv):
                with patch.object(root_manager_sync,"request_download",side_effect=AssertionError("inspect mode attempted a download")) as download:
                    with patch.object(root_manager_sync,"sync_git_repo",side_effect=AssertionError("inspect mode attempted a sync")) as sync:
                        root_manager_sync.main()
            result=__import__("json").loads(report.read_text(encoding="utf-8"))
            self.assertEqual(result["result"],"inspection-only")
            self.assertEqual(result["manager"]["status"],"inspection-only-not-synced")
            self.assertTrue(result["susfs"]["requested"])
            self.assertFalse(result["integration"]["mutations_performed"])
            self.assertEqual((drivers/"Makefile").read_bytes(),before_make)
            self.assertEqual((drivers/"Kconfig").read_bytes(),before_kconfig)
            self.assertFalse((drivers/"kernelsu").exists())
            self.assertFalse((root/".jarvis-root-managers").exists())
            download.assert_not_called()
            sync.assert_not_called()


    def test_kernelsu_next_telegram_resolver_paginates_for_the_requested_variant(self):
        class FakeResponse:
            def __init__(self, body):
                self.body = body.encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return self.body

        commit = "a" * 40
        spoofed = f"""
        <div class="tgme_widget_message_wrap" data-post="ksunext_ci/200">
          <div class="tgme_widget_message_text js-message_text">
            KernelSU Next CI Manager (SPOOFED BUILD)
            <a href="https://github.com/KernelSU-Next/KernelSU-Next/commit/{commit}">Commit</a>
            <a href="https://github.com/KernelSU-Next/KernelSU-Next/actions/runs/900">Workflow run</a>
            KernelSU_Next_v1.1.1-spoofed_12800-release.apk
          </div>
        </div>
        """
        normal = f"""
        <div class="tgme_widget_message_wrap" data-post="ksunext_ci/199">
          <div class="tgme_widget_message_text js-message_text">
            KernelSU Next CI Manager (NORMAL BUILD) #ci_12801
            <a href="https://github.com/KernelSU-Next/KernelSU-Next/commit/{commit}">Commit</a>
            <a href="https://github.com/KernelSU-Next/KernelSU-Next/actions/runs/901">Workflow run</a>
            KernelSU_Next_v1.1.1-28-g{commit[:8]}_12801-release.apk
          </div>
        </div>
        """
        with patch.object(
            root_manager_sync.urllib.request,
            "urlopen",
            side_effect=[FakeResponse(spoofed), FakeResponse(normal)],
        ) as opened:
            result = root_manager_sync.resolve_ksunext_ci("https://t.me/ksunext_ci", "normal")

        self.assertEqual(result["variant"], "normal")
        self.assertEqual(result["source"], "telegram-ci")
        self.assertEqual(result["workflow_run_id"], "901")
        self.assertEqual(result["commit"], commit)
        self.assertEqual(result["pages_inspected"], 2)
        self.assertIn("before=200", opened.call_args_list[1].args[0].full_url)

    def test_kernelsu_next_actions_fallback_preserves_the_requested_variant(self):
        commit_new = "b" * 40
        commit_old = "c" * 40
        runs = {
            "workflow_runs": [
                {
                    "id": 111,
                    "name": "Build Manager CI",
                    "head_branch": "dev",
                    "head_sha": commit_new,
                    "event": "push",
                    "conclusion": "success",
                    "created_at": "2026-11-27T17:00:00Z",
                    "run_number": 500,
                    "html_url": "https://github.com/KernelSU-Next/KernelSU-Next/actions/runs/111",
                },
                {
                    "id": 112,
                    "name": "Build Manager CI",
                    "head_branch": "dev",
                    "head_sha": commit_old,
                    "event": "push",
                    "conclusion": "success",
                    "created_at": "2026-11-27T16:00:00Z",
                    "run_number": 499,
                    "html_url": "https://github.com/KernelSU-Next/KernelSU-Next/actions/runs/112",
                },
                {
                    "id": 113,
                    "name": "Build Manager CI",
                    "head_branch": "dev1",
                    "head_sha": "d" * 40,
                    "event": "pull_request",
                    "conclusion": "success",
                    "created_at": "2026-11-27T18:00:00Z",
                    "run_number": 501,
                    "html_url": "https://github.com/KernelSU-Next/KernelSU-Next/actions/runs/113",
                },
            ]
        }

        def fake_json(url, _limit=5 * 1024 * 1024):
            if "/actions/runs?" in url:
                return runs
            if url.endswith("/111/artifacts"):
                return {"artifacts": [{"name": "manager-spoofed", "expired": False}]}
            if url.endswith("/112/artifacts"):
                return {"artifacts": [{"name": "manager", "expired": False}, {"name": "manager-spoofed", "expired": False}]}
            raise AssertionError("Unexpected metadata request: " + url)

        with patch.object(root_manager_sync, "read_json_url", side_effect=fake_json):
            normal = root_manager_sync._ksunext_actions_api_fallback(
                "normal", "https://t.me/s/ksunext_ci", "no matching Telegram post"
            )
            spoofed = root_manager_sync._ksunext_actions_api_fallback(
                "spoofed", "https://t.me/s/ksunext_ci", "no matching Telegram post"
            )

        self.assertEqual(normal["workflow_run_id"], "112")
        self.assertEqual(normal["selected_artifact"], "manager")
        self.assertEqual(normal["commit"], commit_old)
        self.assertEqual(spoofed["workflow_run_id"], "111")
        self.assertEqual(spoofed["selected_artifact"], "manager-spoofed")
        self.assertEqual(spoofed["commit"], commit_new)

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


class GuidedOptionsTests(unittest.TestCase):
    def test_grouped_advanced_options_are_normalized(self):
        result=advanced_options.normalize(
            '{"kernel":{"jobs":2,"compiler_version":"18.1.2","toolchain":"auto"},'
            '"manager":{"variant":"spoofed"},'
            '"susfs":{"userspace_version":"v1.5.2+ Revision 28"}}'
        )
        self.assertEqual(result["kernel_jobs"],2)
        self.assertEqual(result["kernel_compiler_version"],"18.1.2")
        self.assertEqual(result["root_manager_variant"],"spoofed")
        self.assertEqual(result["susfs_userspace_version"],"v1.5.2+ Revision 28")

    def test_multiline_extra_environment_values_are_rejected(self):
        with self.assertRaises(SystemExit):
            advanced_options.normalize('{"kernel":{"extra_env":["CC=clang\\nBAD=value"]}}')

    def test_unavailable_custom_compiler_bundle_settings_are_explicitly_reported(self):
        options=advanced_options.normalize(
            '{"kernel":{"compiler_url":"https://example.org/llvm.tar.xz",'
            '"compiler_sha256":"'+"a"*64+'"}}'
        )
        self.assertNotIn("kernel_compiler_url",options)
        self.assertIn("kernel_compiler_url",options["_unapplied_options"])
        self.assertIn("kernel_compiler_sha256",options["_unapplied_options"])
        metadata={}
        universal_build.record_unapplied_guided_options(metadata,options)
        self.assertIn("guided_options_not_applied",metadata)
        self.assertIn("build_warnings",metadata)
        self.assertIn("kernel_compiler_url",metadata["guided_options_not_applied"])

    def test_exported_boolean_values_are_lowercase_for_shell_workflows(self):
        with tempfile.TemporaryDirectory() as tmp:
            output=Path(tmp)/"advanced-options.json"
            envfile=Path(tmp)/"github.env"
            raw='{"manager":{"allow_switch":true,"switch_policy":"preserve"},"susfs":{"enabled":true,"package_userspace_module":false},"security":{"secret_scan":false}}'
            argv=["advanced_options.py","--json",raw,"--output",str(output),"--github-env",str(envfile)]
            with patch.object(advanced_options.sys,"argv",argv):
                advanced_options.main()
            exports=envfile.read_text(encoding="utf-8").splitlines()
            self.assertIn("JARVIS_ROOT_MANAGER_SWITCH_POLICY=preserve",exports)
            self.assertIn("JARVIS_PACKAGE_SUSFS_USERSPACE=false",exports)
            self.assertIn("JARVIS_SUSFS_ENABLED=true",exports)
            self.assertIn("JARVIS_SECURITY_SECRET_SCAN=false",exports)
            self.assertFalse(any(line.endswith("=True") or line.endswith("=False") for line in exports))


class KernelToolchainTests(unittest.TestCase):
    def _fixture(self, root: Path):
        toolchain=root/"tools/clang/bin"
        toolchain.mkdir(parents=True)
        clang=toolchain/"clang"
        clang.write_text("#!/bin/sh\nprintf 'clang version 18.1.2\\n'\n",encoding="utf-8")
        clang.chmod(0o755)
        lld=toolchain/"ld.lld"
        lld.write_text("#!/bin/sh\nexit 0\n",encoding="utf-8")
        lld.chmod(0o755)
        (root/"build.config").write_text(
            "CLANG_PREBUILT_BIN=tools/clang/bin\nLLVM_IAS=1\n",
            encoding="utf-8"
        )
        return toolchain

    def test_exact_source_pinned_clang_version_is_recognized(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self._fixture(root)
            result=resolve_kernel_toolchain(root,root,"auto",compiler_version="18.1.2")
            self.assertEqual(result["report"]["selected_mode"],"llvm")
            self.assertIn("18.1.2",result["report"]["compiler_version"])

    def test_compiler_version_mismatch_is_not_silently_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self._fixture(root)
            with self.assertRaises(RuntimeError):
                resolve_kernel_toolchain(root,root,"auto",compiler_version="19.0.0")

    def test_guided_gcc_cross_compile_prefix_is_used_before_compiler_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gcc="/opt/toolchains/bin/aarch64-custom-linux-gnu-gcc"
            with patch.object(toolchain_module.shutil,"which",side_effect=lambda name: gcc if name=="/opt/toolchains/bin/aarch64-custom-linux-gnu-gcc" else None):
                with patch.object(toolchain_module,"_probe",return_value=(True,"gcc version 14.2.0")):
                    result=resolve_kernel_toolchain(
                        root,root,"gcc",cross_compile="/opt/toolchains/bin/aarch64-custom-linux-gnu-"
                    )
            self.assertEqual(result["report"]["compiler_path"],gcc)
            self.assertEqual(result["environment"]["CC"],gcc)
            self.assertEqual(result["environment"]["CROSS_COMPILE"],"/opt/toolchains/bin/aarch64-custom-linux-gnu-")
            self.assertEqual(result["report"]["cross_compile_source"],"guided-override")

    def test_guided_gcc_cross_compile_prefix_rejects_shell_metacharacters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaisesRegex(ValueError,"compiler prefix"):
                resolve_kernel_toolchain(root,root,"gcc",cross_compile="aarch64-linux-gnu-; touch /tmp/pwned")


class SusfsUserspaceDiscoveryTests(unittest.TestCase):
    def test_userspace_module_version_is_separate_from_kernel_patch(self):
        release={
            "tag_name":"v1.5.2-r28",
            "name":"v1.5.2+ Revision 28",
            "published_at":"2026-07-26T00:00:00Z",
            "assets":[{
                "name":"ksu_module_susfs.zip",
                "browser_download_url":"https://example.org/ksu_module_susfs.zip",
                "digest":"sha256:"+"a"*64
            }]
        }
        with patch.object(feature_discovery,"get_json",return_value=release):
            result=feature_discovery.discover_susfs_userspace("latest")
        self.assertEqual(result["version"],"v1.5.2+ Revision 28")
        self.assertTrue(result["kernel_patch_required"])
        self.assertIn("userspace",result["feature"].lower())

    def test_userspace_module_download_verifies_published_digest(self):
        data=b"verified test module zip bytes"
        digest=__import__("hashlib").sha256(data).hexdigest()
        release={
            "tag_name":"v1.5.2-r28",
            "name":"v1.5.2+ Revision 28",
            "assets":[{
                "name":"ksu_module_susfs.zip",
                "browser_download_url":"https://example.org/ksu_module_susfs.zip",
                "digest":"sha256:"+digest
            }]
        }
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"module.zip"
            with patch.object(feature_discovery,"get_json",return_value=release):
                with patch.object(feature_discovery,"request",return_value=(data,"https://example.org/ksu_module_susfs.zip")):
                    result=feature_discovery.discover_susfs_userspace("latest",str(target))
            self.assertTrue(result["downloaded"])
            self.assertTrue(result["published_digest_verified"])
            self.assertEqual(target.read_bytes(),data)

    def test_pinned_display_version_resolves_the_different_upstream_release_tag(self):
        release={
            "tag_name":"v1.5.2-r28",
            "name":"v1.5.2+ Revision 28",
            "published_at":"2026-07-26T00:00:00Z",
            "assets":[{
                "name":"ksu_module_susfs.zip",
                "browser_download_url":"https://example.org/ksu_module_susfs.zip",
                "digest":""
            }]
        }
        with patch.object(feature_discovery,"get_json",return_value=[release]) as fetch:
            result=feature_discovery.discover_susfs_userspace("v1.5.2+ Revision 28")
        self.assertEqual(result["release_tag"],"v1.5.2-r28")
        self.assertEqual(result["version"],"v1.5.2+ Revision 28")
        self.assertEqual(result["selection_method"],"user-pinned release display version")
        fetch.assert_called_once_with(
            "https://api.github.com/repos/sidex15/susfs4ksu-module/releases?per_page=100&page=1",
            8*1024*1024
        )

    def test_userspace_release_version_normalizer_accepts_tag_and_display_shapes(self):
        expected=("1.5.2",28)
        self.assertEqual(feature_discovery.userspace_release_key("v1.5.2+ Revision 28"),expected)
        self.assertEqual(feature_discovery.userspace_release_key("v1.5.2-r28"),expected)
        self.assertEqual(feature_discovery.userspace_release_key("1.5.2"),("1.5.2",None))


class SecurityScanOptionTests(unittest.TestCase):
    def test_source_scan_honors_file_size_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"small.py").write_text("print('ok')\\n",encoding="utf-8")
            (root/"large.py").write_text("x"*500,encoding="utf-8")
            findings,stats=security_lab.source_scan(
                root,max_files=100,max_file_bytes=100,secret_scan=False,
                android_manifest=False,dependency_scan=False
            )
            self.assertEqual(stats["text_files_scanned"],1)
            self.assertFalse(any(item["rule"]=="generic-secret-assignment" for item in findings))

    def test_source_scan_can_detect_secrets_and_unpinned_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"config.py").write_text("API_KEY = 'example-secret-value-123'\\n",encoding="utf-8")
            (root/"package.json").write_text(
                '{"dependencies":{"left-pad":"^1.2.3","exact-lib":"1.2.3"}}',
                encoding="utf-8"
            )
            findings,stats=security_lab.source_scan(root)
            rules={item["rule"] for item in findings}
            self.assertIn("generic-secret-assignment",rules)
            self.assertIn("dependency-version-not-exactly-pinned",rules)
            self.assertTrue(stats["secret_scan_enabled"])
            self.assertEqual(stats["dependency_review"]["manifests_reviewed"],1)

    def test_dependency_review_reports_heuristics_not_cve_claims(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"requirements.txt").write_text("requests>=2.20\\n",encoding="utf-8")
            findings,stats=security_lab.source_scan(root)
            note=stats["dependency_review"]["note"]
            self.assertIn("does not check known CVEs",note)
            self.assertEqual(stats["dependency_review"]["unpinned_dependencies"],1)

    def test_oversized_dependency_manifests_are_skipped_without_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"package.json").write_text('{"dependencies":{"oversized":"^9.9.9"}}'+" "*2048,encoding="utf-8")
            (root/"small.py").write_text("print('safe')\\n",encoding="utf-8")
            findings,stats=security_lab.source_scan(
                root,max_files=100,max_file_bytes=256,secret_scan=False,
                android_manifest=False,dependency_scan=True
            )
            review=stats["dependency_review"]
            self.assertEqual(review["manifests_reviewed"],0)
            self.assertEqual(review["oversized_manifests_skipped"][0]["path"],"package.json")
            self.assertEqual(review["oversized_manifests_skipped"][0]["limit_bytes"],256)
            self.assertFalse(any(x["rule"]=="dependency-version-not-exactly-pinned" for x in findings))


class AndroidTestDiscoveryTests(unittest.TestCase):
    def test_instrumentation_sources_are_not_reported_as_run_without_a_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"app/src/test/java/example").mkdir(parents=True)
            (root/"app/src/test/java/example/UnitTest.kt").write_text("class UnitTest",encoding="utf-8")
            (root/"app/src/androidTest/java/example").mkdir(parents=True)
            (root/"app/src/androidTest/java/example/DeviceTest.kt").write_text("class DeviceTest",encoding="utf-8")
            plan=universal_build.android_test_plan(root,"integration",False,"")
            self.assertTrue(plan["has_unit_test_sources"])
            self.assertTrue(plan["has_instrumentation_test_sources"])
            self.assertTrue(plan["run_unit_tests"])
            self.assertFalse(plan["run_instrumentation_tests"])
            self.assertEqual(plan["instrumentation_skip_reason"],"no-connected-android-device")
            self.assertEqual(plan["automated_tests_initial_status"],"pending-incomplete")

    def test_instrumentation_tests_are_scheduled_when_a_device_is_connected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"src/androidTest/java/example").mkdir(parents=True)
            (root/"src/androidTest/java/example/DeviceTest.kt").write_text("class DeviceTest",encoding="utf-8")
            plan=universal_build.android_test_plan(root,"full",False,"emulator-5554")
            self.assertTrue(plan["run_instrumentation_tests"])
            self.assertEqual(plan["connected_device"],"emulator-5554")
            self.assertEqual(plan["instrumentation_skip_reason"],"")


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

    def test_empty_inspection_log_is_not_misreported_as_a_broken_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"build.log").write_text("",encoding="utf-8")
            (root/"defconfig-discovery.txt").write_text("No configs found.\\n",encoding="utf-8")
            result=recovery.validate_artifacts("kernel",root)
            self.assertEqual(result["status"],"passed")
            self.assertEqual(result["skipped_empty_diagnostic_logs"],["build.log"])
            self.assertEqual(result["artifacts_checked"],1)

    def test_empty_non_diagnostic_file_still_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"kernel.img").write_bytes(b"")
            result=recovery.validate_artifacts("kernel",root)
            self.assertEqual(result["status"],"failed")
            self.assertIn("empty-artifact",{x["issue"] for x in result["findings"]})

    def test_zygisk_elf_class_and_machine_match_32_bit_and_64_bit_abis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            headers={
                "arm64-v8a":(2,183),
                "armeabi-v7a":(1,40),
                "x86":(1,3),
                "x86_64":(2,62),
            }
            for abi,(elf_class,machine) in headers.items():
                target=root/abi/"libsample.so"
                target.parent.mkdir(parents=True,exist_ok=True)
                data=bytearray(20)
                data[:4]=b"\x7fELF"
                data[4]=elf_class
                data[5]=1
                data[18:20]=machine.to_bytes(2,"little")
                target.write_bytes(data)
            result=recovery.validate_artifacts("zygisk",root)
            self.assertEqual(result["status"],"passed")
            self.assertFalse(any(x["issue"].startswith("abi-") or x["issue"].startswith("shared-library-not-elf")
                                 for x in result["findings"]))

    def test_zygisk_abi_class_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            target=root/"armeabi-v7a"/"libsample.so"
            target.parent.mkdir(parents=True)
            data=bytearray(20);data[:4]=b"\x7fELF";data[4]=2;data[5]=1
            data[18:20]=(40).to_bytes(2,"little")
            target.write_bytes(data)
            result=recovery.validate_artifacts("zygisk",root)
            self.assertEqual(result["status"],"failed")
            self.assertIn("abi-elf-class-mismatch",{x["issue"] for x in result["findings"]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
