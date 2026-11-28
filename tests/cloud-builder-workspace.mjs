import test from "node:test";
import assert from "node:assert/strict";
import { __test } from "../cloudflare-workspace/worker.js";
const { inferCloudBuilderTask, validateUniversalBuilderDispatch } = __test;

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
