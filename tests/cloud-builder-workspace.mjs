import { readFile } from "node:fs/promises";
import test from "node:test";
import assert from "node:assert/strict";
import { __test } from "../cloudflare-workspace/worker.js";
const { inferCloudBuilderTask, validateUniversalBuilderDispatch } = __test;

test("workspace UI no longer exposes the legacy mandatory build internals", async () => {
  const source = await readFile(new URL("../cloudflare-workspace/worker.js", import.meta.url), "utf8");
  assert.match(source, /id="cloudBuildGoal"/);
  assert.match(source, /Start autonomous build/);
  assert.match(source, /jarvis-universal-builder\.yml/);
  for (const legacyId of ["cloudBuildKind", "cloudDefconfig", "cloudBazelTarget", "cloudKpmSubdir", "cloudTestProfile", "cloudTrustMaintainerScript"]) {
    assert.equal(source.includes(legacyId), false, "legacy UI control still present: " + legacyId);
  }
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
    assert.equal(payload.inputs.advanced_options_json, "{}");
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
