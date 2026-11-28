import { readFile } from "node:fs/promises";
import test from "node:test";
import assert from "node:assert/strict";
import { __test } from "../cloudflare-workspace/worker.js";
const { inferCloudBuilderTask, validateUniversalBuilderDispatch, normalizeCloudManager, cloudManagerIntegrationCapabilities, resolveCloudIntegrationOptions, dispatchCloudBuild } = __test;

test("workspace UI no longer exposes the legacy mandatory build internals", async () => {
  const source = await readFile(new URL("../cloudflare-workspace/worker.js", import.meta.url), "utf8");
  assert.match(source, /id="cloudBuildGoal"/);
  assert.match(source, /Start autonomous build/);
  assert.match(source, /jarvis-universal-builder\.yml/);
  for (const legacyId of ["cloudBuildKind", "cloudDefconfig", "cloudBazelTarget", "cloudKpmSubdir", "cloudTestProfile", "cloudTrustMaintainerScript"]) {
    assert.equal(source.includes(legacyId), false, "legacy UI control still present: " + legacyId);
  }
});

test("all manager helper choices map to their correct integration family", () => {
  const expected = {
    "kernelsu-next": "ksu-kernel-driver",
    "kernelsu": "ksu-kernel-driver",
    "bakasu": "ksu-kernel-driver",
    "sukisu-nova": "ksu-kernel-driver",
    "kowsu": "ksu-kernel-driver",
    "finasu": "ksu-kernel-driver",
    "apatch": "boot-image-manager",
    "magisk": "boot-image-manager",
    "kernelpatch": "kpm-engine",
    "custom": "custom-kernel-integration",
    "none": "no-manager"
  };
  for (const [name, kind] of Object.entries(expected)) {
    assert.equal(cloudManagerIntegrationCapabilities(name).kind, kind, name);
    assert.equal(normalizeCloudManager(name), name);
  }
});

test("SUSFS helper resolves kernel and userspace versions independently", () => {
  const resolved = resolveCloudIntegrationOptions("Build a kernel", {
    manager: { implementation: "kernelsu-next", mode: "latest-dev" },
    susfs: { enabled: true, kernel_version: "2.4.0", userspace_version: "1.5.2", android_version: "android15" }
  });
  assert.equal(resolved.susfsEnabled, true);
  assert.equal(resolved.susfsKernelVersion, "2.4.0");
  assert.equal(resolved.susfsUserspaceVersion, "1.5.2");
  assert.equal(resolved.susfsAndroidVersion, "android15");
  assert.equal(resolved.advancedOptions.susfs.package_userspace_module, true);
});

test("KernelSU Next CI helper requires an explicit variant when Normal and Spoofed are available", () => {
  assert.throws(
    () => resolveCloudIntegrationOptions("Build a kernel with the latest KernelSU Next", {
      manager: { implementation: "kernelsu-next", mode: "latest", variant: "auto" }
    }),
    /Normal and Spoofed manager variants/
  );
  for (const variant of ["normal", "spoofed"]) {
    const resolved = resolveCloudIntegrationOptions("Build a kernel with the latest KernelSU Next", {
      manager: { implementation: "kernelsu-next", mode: "latest", variant }
    });
    assert.equal(resolved.managerMode, "ci-latest");
    assert.equal(resolved.managerVariant, variant);
  }
});

test("FinaSU automatically activates its required SUSFS helper", () => {
  const resolved = resolveCloudIntegrationOptions("Build a kernel", {
    manager: { implementation: "finasu" }
  });
  assert.equal(resolved.manager, "finasu");
  assert.equal(resolved.susfsEnabled, true);
});

test("unsupported manager and SUSFS combinations fail before any dispatch", () => {
  for (const manager of ["kowsu", "apatch", "magisk", "kernelpatch", "none"]) {
    assert.throws(
      () => resolveCloudIntegrationOptions("Build a kernel", { manager: { implementation: manager }, susfs: { enabled: true } }),
      /SUSFS cannot be combined/
    );
  }
  assert.throws(
    () => resolveCloudIntegrationOptions("Build a kernel", { manager: { implementation: "custom" }, susfs: { enabled: true } }),
    /Custom manager integration needs/
  );
});

test("manager source and CI helper URLs are checked as public HTTPS links", () => {
  assert.throws(
    () => resolveCloudIntegrationOptions("Build a kernel", { manager: { implementation: "custom", source_url: "http://example.com/repo" } }),
    /must use HTTPS/
  );
  assert.throws(
    () => resolveCloudIntegrationOptions("Build a kernel", { manager: { implementation: "custom", source_url: "https://127.0.0.1/repo" } }),
    /private, local or literal-IP/
  );
});

test("replace policy alone grants permission to change the active KSU driver", () => {
  const resolved = resolveCloudIntegrationOptions("Build a kernel", {
    manager: { implementation: "kernelsu", switch_policy: "replace" }
  });
  assert.equal(resolved.managerSwitchPolicy, "replace");
  assert.equal(resolved.allowManagerSwitch, true);
  assert.equal(resolved.advancedOptions.manager.allow_switch, true);
});

test("manager branch pin and APK packaging controls flow into the guided schema", () => {
  const resolved = resolveCloudIntegrationOptions("Build a kernel", {
    manager: {
      implementation: "kernelsu",
      ref: "v1.2.3",
      package_apk: false,
      switch_policy: "additive"
    }
  });
  assert.equal(resolved.managerRef, "v1.2.3");
  assert.equal(resolved.managerSwitchPolicy, "additive");
  assert.equal(resolved.allowManagerSwitch, false);
  assert.equal(resolved.advancedOptions.manager.allow_switch, false);
  assert.equal(resolved.advancedOptions.manager.ref, "v1.2.3");
  assert.equal(resolved.advancedOptions.manager.package_apk, false);
});

test("KernelSU Next CI Normal and Spoofed variants are explicitly selectable", () => {
  const normal = resolveCloudIntegrationOptions("Build a kernel", {
    manager: { implementation: "kernelsu-next", mode: "ci-latest", variant: "normal" }
  });
  const spoofed = resolveCloudIntegrationOptions("Build a kernel", {
    manager: { implementation: "kernelsu-next", mode: "ci-latest", variant: "spoofed" }
  });
  assert.equal(normal.managerVariant, "normal");
  assert.equal(spoofed.managerVariant, "spoofed");
  assert.throws(() => resolveCloudIntegrationOptions("Build a kernel", {
    manager: { implementation: "kernelsu", mode: "ci-latest" }
  }), /currently implemented for KernelSU Next/i);
});

test("manager helper controls are visible in the workspace and describe separate integration families", async () => {
  const source = await readFile(new URL("../cloudflare-workspace/worker.js", import.meta.url), "utf8");
  for (const id of [
    "cloudRootManager", "cloudManagerMode", "cloudManagerVariant", "cloudManagerSwitchPolicy",
    "cloudManagerRef", "cloudManagerSourceUrl", "cloudManagerCiChannel", "cloudManagerPackageApk", "cloudSusfsEnabled",
    "cloudSusfsKernelVersion", "cloudSusfsAndroidVersion", "cloudSusfsUserspaceVersion",
    "cloudSusfsPackageUserspace", "cloudManagerCapabilityHint"
  ]) assert.match(source, new RegExp('id="' + id + '"'));
  assert.match(source, /APatch is handled as boot-image manager tooling/);
  assert.match(source, /KernelPatch is synchronized as the KPM engine/);
  assert.match(source, /Add separate boot-image \/ KPM tooling; keep the KSU driver/);
  assert.match(source, /FinaSU requires its verified APK/);
});

test("goal-first classification recognizes an Android phone kernel without a defconfig", () => {
  assert.equal(inferCloudBuilderTask("Build a stable POCO F7 kernel with SUSFS and KernelSU Next"), "kernel");
});

test("root-manager module requests are not mistaken for kernel builds", () => {
  assert.equal(inferCloudBuilderTask("Create a KernelSU Next module ZIP"), "module-zip");
  assert.equal(inferCloudBuilderTask("Build a Magisk module for Android"), "module-zip");
});

test("AOSP and ROM goals are recognized", () => {
  assert.equal(inferCloudBuilderTask("Build LineageOS for onyx"), "aosp");
});

test("KPM and Zygisk goals are recognized", () => {
  assert.equal(inferCloudBuilderTask("Compile a KernelPatch KPM"), "kpm");
  assert.equal(inferCloudBuilderTask("Build a Zygisk native module"), "zygisk");
});

test("Android app goals are recognized", () => {
  assert.equal(inferCloudBuilderTask("Create an Android app and produce an APK"), "android-app");
});

test("kernel version detection cannot be overridden by an unrelated compiler version", () => {
  const goal = "Build a POCO F7 kernel with clang 18.1.2";
  const plan = validateUniversalBuilderDispatch({ goal, task: "kernel" });
  assert.equal(plan.task, "kernel");
  assert.equal(plan.sourceUrl, "");
});

test("only the goal is required; target, defconfig and source remain discoverable", () => {
  const plan = validateUniversalBuilderDispatch({ goal: "Build a generic upstream Linux kernel", task: "kernel" });
  assert.equal(plan.task, "kernel");
  assert.equal(plan.target, "");
  assert.equal(plan.sourceRef, "");
  assert.equal(plan.sourceUrl, "");
});

test("source references and advanced options are validated", () => {
  const plan = validateUniversalBuilderDispatch({
    goal: "Build a kernel",
    task: "kernel",
    sourceUrl: "https://github.com/owner/repo",
    sourceRef: "release-1",
    advancedOptions: { kernel: { toolchain: "auto" } }
  });
  assert.equal(plan.sourceUrl, "https://github.com/owner/repo");
  assert.equal(plan.sourceRef, "release-1");
  assert.equal(plan.advancedOptions.kernel.toolchain, "auto");
});

test("rejects unsafe source URLs and path traversal", () => {
  assert.throws(() => validateUniversalBuilderDispatch({
    goal: "Build a kernel", task: "kernel",
    sourceUrl: "https://user:pass@github.com/owner/repo"
  }), /plain HTTPS|credentials/i);
  assert.throws(() => validateUniversalBuilderDispatch({
    goal: "Build a kernel", task: "kernel", target: "../boot"
  }), /path traversal/i);
});

test("requires a meaningful build family instead of dispatching an ambiguous auto job", () => {
  assert.throws(() => validateUniversalBuilderDispatch({ goal: "Make it better", task: "auto" }), /could not determine the project family/i);
});

test("dispatch targets the universal workflow and ignores a stale legacy workflow setting", async () => {
  const originalFetch = globalThis.fetch;
  let captured = null;
  globalThis.fetch = async (url, options = {}) => {
    captured = { url: String(url), options };
    return new Response(null, { status: 204 });
  };
  try {
    const result = await __test.dispatchCloudBuild({
      GITHUB_BUILDER_OWNER: "TalhaJubair007",
      GITHUB_BUILDER_REPO: "Jarvis-Computing-Field",
      GITHUB_BUILDER_TOKEN: "test-token",
      GITHUB_BUILDER_REF: "main",
      GITHUB_BUILDER_WORKFLOW: "legacy-android-build.yml"
    }, {
      goal: "Build a generic upstream Linux kernel",
      task: "auto"
    });
    assert.match(captured.url, /actions\/workflows\/jarvis-universal-builder\.yml\/dispatches$/);
    assert.equal(captured.options.method, "POST");
    const payload = JSON.parse(captured.options.body);
    assert.equal(payload.ref, "main");
    assert.equal(payload.inputs.task, "kernel");
    assert.equal(payload.inputs.source_mode, "auto");
    assert.equal(payload.inputs.mode, "auto");
    assert.equal(payload.inputs.kernel_toolchain, "auto");
    assert.equal(payload.inputs.root_manager, "auto");
    const guided = JSON.parse(payload.inputs.advanced_options_json);
    assert.equal(guided.manager.implementation, "auto");
    assert.equal(guided.manager.switch_policy, "preserve");
    assert.equal(guided.susfs.enabled, false);
    assert.equal(guided.susfs.kernel_version, "latest");
    assert.equal(result.dispatched, true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("manager and SUSFS helpers are wired into universal workflow inputs", async () => {
  const originalFetch = globalThis.fetch;
  let payload = null;
  globalThis.fetch = async (_url, options = {}) => {
    payload = JSON.parse(options.body);
    return new Response(null, { status: 204 });
  };
  try {
    const result = await dispatchCloudBuild({
      GITHUB_BUILDER_OWNER: "TalhaJubair007",
      GITHUB_BUILDER_REPO: "Jarvis-Computing-Field",
      GITHUB_BUILDER_TOKEN: "test-token",
      GITHUB_BUILDER_REF: "main"
    }, {
      goal: "Build a POCO F7 kernel",
      task: "kernel",
      sourceUrl: "https://github.com/owner/kernel",
      device: "onyx",
      advancedOptions: {
        manager: {
          implementation: "kernelsu-next",
          mode: "latest-dev",
          variant: "spoofed",
          switch_policy: "preserve",
          ci_channel: "https://t.me/ksunext_ci"
        },
        susfs: {
          enabled: true,
          kernel_version: "2.4.0",
          userspace_version: "1.5.2",
          android_version: "android15",
          package_userspace_module: true
        }
      }
    });
    assert.equal(payload.inputs.root_manager, "kernelsu-next");
    assert.equal(payload.inputs.root_manager_mode, "latest-dev");
    assert.equal(payload.inputs.root_manager_variant, "spoofed");
    assert.equal(payload.inputs.root_manager_url, "");
    assert.equal(payload.inputs.susfs_requested, "true");
    assert.equal(payload.inputs.susfs_version, "2.4.0");
    assert.equal(payload.inputs.susfs_userspace_version, "1.5.2");
    assert.equal(payload.inputs.susfs_android_version, "android15");
    const advanced = JSON.parse(payload.inputs.advanced_options_json);
    assert.equal(advanced.manager.ci_channel, "https://t.me/ksunext_ci");
    assert.equal(advanced.susfs.package_userspace_module, true);
    assert.equal(result.dispatched, true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("device-specific kernels without a matching source are inspection-only", async () => {
  const originalFetch = globalThis.fetch;
  let payload = null;
  globalThis.fetch = async (_url, options = {}) => {
    payload = JSON.parse(options.body);
    return new Response(null, { status: 204 });
  };
  try {
    const result = await __test.dispatchCloudBuild({
      GITHUB_BUILDER_OWNER: "TalhaJubair007",
      GITHUB_BUILDER_REPO: "Jarvis-Computing-Field",
      GITHUB_BUILDER_TOKEN: "test-token",
      GITHUB_BUILDER_REF: "main"
    }, {
      goal: "Build a POCO F7 onyx kernel with KernelSU Next and SUSFS",
      task: "auto",
      device: "onyx"
    });
    assert.equal(payload.inputs.task, "kernel");
    assert.equal(payload.inputs.mode, "inspect");
    assert.equal(payload.inputs.device, "onyx");
    assert.equal(payload.inputs.root_manager, "kernelsu-next");
    assert.equal(payload.inputs.susfs_requested, "true");
    assert.match(result.message, /inspection-only/i);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
