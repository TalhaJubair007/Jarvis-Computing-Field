import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const root = resolve(fileURLToPath(new URL("..", import.meta.url)));
const workerPath = join(root, "cloudflare-gateway", "jarvis-app-worker.mjs");
const worker = readFileSync(workerPath, "utf8");
const tick = String.fromCharCode(96);
const templateMarker = "String.raw" + tick;
const templateStart = worker.indexOf(templateMarker);

assert.notEqual(templateStart, -1, "Jarvis Worker must contain the APP_HTML String.raw template");

const htmlStart = templateStart + templateMarker.length;
const htmlEnd = worker.indexOf(tick + ";", htmlStart);
assert.ok(htmlEnd > htmlStart, "Could not find the end of the APP_HTML template");

const html = worker.slice(htmlStart, htmlEnd);
const scriptStart = html.indexOf("<script>");
assert.notEqual(scriptStart, -1, "Jarvis UI must contain its application script");
const scriptBodyStart = scriptStart + "<script>".length;
const scriptEnd = html.indexOf("</script>", scriptBodyStart);
assert.ok(scriptEnd > scriptBodyStart, "Could not find the end of the Jarvis UI script");

const browserScript = html.slice(scriptBodyStart, scriptEnd);

const requiredAgentWorkspaceFeatures = [
  "AGENT_WORKSPACE_TOOL_DEFS",
  "workspace_inspect",
  "workspace_read_file",
  "workspace_create_branch",
  "workspace_write_file",
  "workspace_apply_patch",
  "workspace_run_checks",
  "workspace_check_status",
  "workspace_open_pull_request",
  "workspaceValidateBranch",
  "workspaceValidatePath",
  "workspaceApplyUnifiedPatch",
  "toolsForTask(task,extensionRegistry)",
  "AUTONOMOUS SOFTWARE ENGINEERING MODE",
  "indirectProjectIntent",
];
for (const feature of requiredAgentWorkspaceFeatures) {
  assert.ok(worker.includes(feature), "The shared Jarvis Worker must include " + feature);
}
assert.ok(/if\s*\(name\s*&&\s*name\.startsWith\(["']workspace_["']\)\)/.test(worker),
  "Workspace operations must be dispatched through the guarded workspace tool handler");
assert.ok(/isToolTask\(task\)\s*\?\s*12\s*:/.test(worker),
  "Agent tool-calling rounds must have a larger bounded budget than ordinary chat");
assert.match(worker, /workspaceValidateBranch/,
  "Workspace writes must be scoped to isolated Jarvis agent branches");
assert.match(worker, /buildSoftware\s*\|\|\s*softwareIntent\s*\|\|\s*indirectProjectIntent/,
  "Indirect continuation requests for Jarvis projects must enter autonomous engineering mode");

const requiredBrowserHelpers = [
  "inferCloudBuilderTask",
  "normalizeCloudManager",
  "inferCloudManagerFromGoal",
  "cloudManagerIntegrationCapabilities",
];

for (const name of requiredBrowserHelpers) {
  const declaration = new RegExp("\\bfunction\\s+" + name + "\\s*\\(");
  assert.match(
    browserScript,
    declaration,
    "The browser UI must define " + name + " locally; Worker module functions are not browser globals.",
  );
}

assert.match(html, /<section id="login" class="panel login">/,
  "The sign-in panel must be visible by default as a fail-safe if startup JavaScript fails");
assert.doesNotMatch(html, /<section id="login" class="panel login hidden">/,
  "The sign-in panel must not start hidden");

assert.match(browserScript, /function updateCloudIntegrationHelpers\s*\(/,
  "The integration settings updater must remain available");
assert.match(browserScript, /updateCloudIntegrationHelpers\s*\(\)\s*;/,
  "The initial builder settings synchronization must run");
assert.match(browserScript, /function showLogin\s*\(/,
  "The sign-in screen initializer must remain available");
assert.match(browserScript, /function showApp\s*\(/,
  "The workspace initializer must remain available");
assert.match(browserScript, /bootstrap\s*\(\)\s*;/,
  "The app bootstrap must run after the UI script is initialized");

const tempDir = mkdtempSync(join(tmpdir(), "jarvis-ui-syntax-"));
try {
  const scriptPath = join(tempDir, "jarvis-ui-inline.js");
  writeFileSync(scriptPath, browserScript, "utf8");
  const check = spawnSync(process.execPath, ["--check", scriptPath], {
    encoding: "utf8",
    timeout: 30_000,
  });
  assert.equal(
    check.status,
    0,
    "The inline browser script must parse.\n" + (check.stderr || check.stdout || ""),
  );
} finally {
  rmSync(tempDir, { recursive: true, force: true });
}

console.log("Jarvis UI source validation passed: APP_HTML, inline JavaScript syntax, startup helpers, and login/workspace bootstrap.");
