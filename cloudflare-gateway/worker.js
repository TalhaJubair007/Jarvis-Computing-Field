const TASKS = new Set([
  "general", "reasoning", "writing", "research", "math", "study", "coding",
  "security", "data", "translation", "summarization", "planning", "creative",
  "health", "legal", "finance", "travel", "shopping", "presentation"
]);
const SHORTCUTS = {
  ask: "general", do: "general", code: "coding", study: "study", math: "math",
  write: "writing", think: "reasoning", research: "research", security: "security",
  data: "data", translate: "translation", summarize: "summarization", plan: "planning",
  creative: "creative", travel: "travel", shop: "shopping", present: "presentation",
  health: "health", legal: "legal", finance: "finance"
};
const API = "https://api.github.com";

function githubRepoName(env) {
  let value = String(env.GITHUB_REPO || "").trim();
  if (!value) throw new Error("GitHub repository is not configured.");
  if (/^https:\/\//i.test(value)) {
    let u;
    try { u = new URL(value); } catch { throw new Error("GITHUB_REPO is not a valid GitHub repository URL."); }
    if (u.hostname.toLowerCase() !== "github.com" || u.username || u.password) throw new Error("GITHUB_REPO must point to github.com.");
    value = u.pathname.replace(/^\/+|\/+$/g, "");
    if (value.toLowerCase().endsWith(".git")) value = value.slice(0, -4);
    const parts = value.split("/");
    if (parts.length === 2) {
      if (parts[0].toLowerCase() !== String(env.GITHUB_OWNER || "").trim().toLowerCase()) throw new Error("GITHUB_REPO owner does not match GITHUB_OWNER.");
      value = parts[1];
    }
  }
  value = value.replace(/\.git$/i, "").trim();
  if (!/^[A-Za-z0-9_.-]+$/.test(value)) throw new Error("GITHUB_REPO must be a repository name or a GitHub URL.");
  return value;
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
}
function timingSafeEqual(a, b) {
  a = String(a || ""); b = String(b || "");
  if (!a || !b || a.length !== b.length) return false;
  let out = 0;
  for (let i = 0; i < a.length; i++) out |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return out === 0;
}
function splitText(s, max = 3900) {
  const chars = Array.from(String(s || ""));
  const parts = [];
  while (chars.length) parts.push(chars.splice(0, max).join(""));
  return parts.length ? parts : [""];
}
async function tg(env, method, payload) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload),
    signal: AbortSignal.timeout(20000)
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || !d.ok) throw new Error(`Telegram API ${method} failed (${r.status}): ${String(d.description || "unknown error").slice(0, 180)}`);
  return d.result;
}
async function send(env, chatId, text) {
  for (const part of splitText(text)) await tg(env, "sendMessage", { chat_id: chatId, text: part, disable_web_page_preview: true });
}
async function sendKeyboard(env, chatId, text, inlineKeyboard) {
  return tg(env, "sendMessage", {
    chat_id: chatId,
    text,
    disable_web_page_preview: true,
    reply_markup: { inline_keyboard: inlineKeyboard }
  });
}
function builderState(env) {
  if (!env.BUILDER_STATE) throw new Error("Jarvis's private build-state database is not connected. No build was dispatched.");
  return env.BUILDER_STATE;
}
async function savePendingBuild(env, ownerId, requestText, plan) {
  const now = Math.floor(Date.now()/1000);
  const requestId = crypto.randomUUID();
  await builderState(env).prepare(
    "INSERT INTO gateway_pending_builds (owner_id, request_id, request_text, plan_json, created_at, expires_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6) ON CONFLICT(owner_id) DO UPDATE SET request_id=excluded.request_id, request_text=excluded.request_text, plan_json=excluded.plan_json, created_at=excluded.created_at, expires_at=excluded.expires_at"
  ).bind(String(ownerId), requestId, redactBuildText(requestText), JSON.stringify(plan), now, now+1800).run();
  return requestId;
}
async function getPendingBuild(env, ownerId) {
  const now = Math.floor(Date.now()/1000);
  return builderState(env).prepare(
    "SELECT request_id, request_text, plan_json, created_at, expires_at FROM gateway_pending_builds WHERE owner_id=?1 AND expires_at>?2"
  ).bind(String(ownerId), now).first();
}
async function clearPendingBuild(env, ownerId) {
  await builderState(env).prepare("DELETE FROM gateway_pending_builds WHERE owner_id=?1").bind(String(ownerId)).run();
}
function extractUrls(raw) {
  return (String(raw||"").match(/https:\/\/[^\s<>"']+/g)||[])
    .map(value=>value.replace(/[),.;!?]+$/g,""))
    .filter(value=>{try{const u=new URL(value);return u.protocol==="https:"&&!u.username&&!u.password&&(!u.port||u.port==="443");}catch{return false;}});
}
function managerFromRequest(raw, requested) {
  const allowed = new Set(["auto","none","kernelsu-next","kernelsu","bakasu","sukisu-nova","kowsu","finasu","apatch","magisk","kernelpatch","custom"]);
  const explicit = String(requested||"").toLowerCase().trim();
  if (allowed.has(explicit) && explicit!=="auto") return explicit;
  const text=String(raw||"").toLowerCase();
  if (/kernel\s*su\s*next|kernelsu-next|ksunext|ksu next/.test(text)) return "kernelsu-next";
  if (/sukisu\s*nova|sukisu\s*ultra|sukisu/.test(text)) return "sukisu-nova";
  if (/bakasu/.test(text)) return "bakasu";
  if (/finasu/.test(text)) return "finasu";
  if (/\bapatch\b/.test(text)) return "apatch";
  if (/\bmagisk\b/.test(text)) return "magisk";
  if (/kowsu/.test(text)) return "kowsu";
  if (/kernel\s*su|\bksu\b/.test(text)) return "kernelsu";
  if (/kernelpatch/.test(text)) return "kernelpatch";
  return "auto";
}
function susfsRequestedFromText(raw, planned) {
  return planned===true || /\bsus[\s_-]*fs\b/i.test(String(raw||""));
}
function susfsVersionFromText(raw, planned) {
  const explicit=String(planned||"").trim();
  if (/^v?\d+\.\d+\.\d+$/.test(explicit)) return explicit.replace(/^v/,"");
  const text=String(raw||"");
  const matches=[
    /\bSUSFS\b[^\n]{0,90}?\bv?(\d+\.\d+\.\d+)\b/i,
    /\bv?(\d+\.\d+\.\d+)\b[^\n]{0,70}?\bSUSFS\b/i
  ];
  for(const re of matches){const m=text.match(re);if(m)return m[1];}
  return "latest";
}
function managerIntegrationCapabilities(manager) {
  const id=String(manager||"auto").toLowerCase();
  if(["kernelsu-next","kernelsu","bakasu","sukisu-nova","kowsu","finasu"].includes(id)) {
    return {id,kind:"ksu-kernel-driver",susfs:id==="kowsu"?"incompatible":id==="finasu"?"required":"versioned-kernel-compatibility",
      userspace:["kernelsu","kernelsu-next"].includes(id)?"verified-kernelsu-companion":"not-assumed"};
  }
  if(["apatch","magisk"].includes(id)) return {id,kind:"boot-image-manager",susfs:"not-a-kernel-driver",userspace:"not-verified"};
  if(id==="kernelpatch") return {id,kind:"kpm-engine",susfs:"not-a-root-manager-driver",userspace:"not-applicable"};
  if(id==="none") return {id,kind:"no-manager",susfs:"unsupported",userspace:"unsupported"};
  if(id==="custom") return {id,kind:"custom-kernel-integration",susfs:"requires-source-preflight",userspace:"not-assumed"};
  return {id:"auto",kind:"auto-detect",susfs:"source-and-manager-preflight",userspace:"source-and-manager-preflight"};
}
function validateManagerFeatureRequest(manager,susfsEnabled,managerSourceUrl,managerMode,managerVariant) {
  const capability=managerIntegrationCapabilities(manager);
  const id=capability.id;
  if(susfsEnabled && ["incompatible","not-a-kernel-driver","not-a-root-manager-driver","unsupported"].includes(capability.susfs)) {
    throw new Error("SUSFS cannot be combined with "+id+". "+(
      id==="kowsu" ? "The maintained helper marks KOWSU as SUSFS-incompatible." :
      id==="apatch"||id==="magisk" ? "This is a boot-image manager, not a CONFIG_KSU kernel driver." :
      id==="kernelpatch" ? "KernelPatch is the KPM engine, not a root-manager kernel driver." :
      "A compatible kernel-side root-manager integration is required."
    ));
  }
  if(id==="custom"&&!managerSourceUrl) throw new Error("Custom manager integration needs a verified public HTTPS repository, archive or maintainer helper URL.");
  if(managerMode==="ci-latest"&&id!=="kernelsu-next") throw new Error("The verified Normal/Spoofed CI artifact resolver is specific to KernelSU Next.");
  if(managerVariant!=="auto"&&!["normal","spoofed"].includes(managerVariant)) throw new Error("KernelSU Next variant must be Normal, Spoofed or Auto.");
  if(managerVariant!=="auto"&&id!=="kernelsu-next") throw new Error("Normal/Spoofed manager variants are specific to KernelSU Next.");
  if(id==="finasu"&&!susfsEnabled) throw new Error("FinaSU requires SUSFS. Jarvis should enable the compatible SUSFS helper before dispatch.");
  return capability;
}
function sourceAndManagerUrls(raw, plannedSource, plannedManager) {
  const urls=extractUrls(raw);
  const managerPlan=String(plannedManager||"");
  const sourcePlan=String(plannedSource||"");
  let source=urls.includes(sourcePlan)?sourcePlan:"";
  let manager=urls.includes(managerPlan)?managerPlan:"";
  const lower=String(raw||"").toLowerCase();
  for(const url of urls){
    const at=String(raw||"").indexOf(url);
    const before=String(raw||"").slice(Math.max(0,at-100),at).toLowerCase();
    const after=String(raw||"").slice(at+url.length,at+url.length+60).toLowerCase();
    if(!manager && /(manager|kernelsu|kernel su|root implementation|setup helper|manager source)/.test(before+" "+after)){
      manager=url;continue;
    }
    if(!source && url!==manager) source=url;
  }
  if(!source && urls.length===1 && !manager && !/(manager source|root manager|kernelsu next link)/.test(lower)) source=urls[0];
  if(!source && urls.length>0 && urls[0]!==manager) source=urls[0];
  return {source,manager};
}
function parseArgs(s) {
  const out = [];
  const re = /"([^"\\]*(?:\\.[^"\\]*)*)"|'([^'\\]*(?:\\.[^'\\]*)*)'|(\S+)/g;
  let m;
  while ((m = re.exec(s)) !== null) out.push((m[1] ?? m[2] ?? m[3]).replace(/\\([\\"'])/g, "$1"));
  return out;
}
function validRepo(raw) {
  let u;
  try { u = new URL(raw); } catch { throw new Error("Repository URL is invalid."); }
  const allowed = new Set(["github.com", "gitlab.com", "android.googlesource.com"]);
  if (u.protocol !== "https:" || !allowed.has(u.hostname.toLowerCase()) || u.username || u.password || u.search || u.hash || u.port && u.port !== "443") {
    throw new Error("Use a public HTTPS repository on github.com, gitlab.com or android.googlesource.com. No embedded credentials or query strings.");
  }
  const path = u.pathname.replace(/\.git$/, "").replace(/^\/+|\/+$/g, "");
  if (!path || path.split("/").some(x => !x || x === "." || x === "..")) throw new Error("Repository path is invalid.");
  return u.toString().replace(/\/$/, "");
}
function validBranch(s) {
  if (!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(s) || s.includes("..") || s.endsWith("/")) throw new Error("Branch name is invalid.");
  return s;
}
function validName(s) {
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{1,59}$/.test(s) || s === "..") throw new Error("Workspace name must use 2-60 letters, numbers, dot, underscore or hyphen.");
  return s;
}
function configName(s) {
  if (!/^[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*_defconfig$/.test(s) || s.split("/").includes("..")) throw new Error("Defconfig must be a safe path ending in _defconfig.");
  return s;
}
async function github(env, path, options = {}) {
  if (!env.GITHUB_TOKEN || !env.GITHUB_OWNER || !env.GITHUB_REPO) throw new Error("GitHub integration is not configured in the Cloudflare Gateway.");
  const r = await fetch(`${API}${path}`, {
    ...options,
    headers: {
      accept: "application/vnd.github+json", authorization: `Bearer ${env.GITHUB_TOKEN}`,
      "x-github-api-version": "2022-11-28", "user-agent": "Jarvis-Free-Builder-Gateway", ...(options.headers || {})
    }, signal: AbortSignal.timeout(20000)
  });
  if (r.status === 204) return null;
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(`GitHub API failed (${r.status}): ${String(body.message || "request rejected").slice(0, 220)}`);
  return body;
}
async function dispatch(env, workflow, inputs, includeRequestId = true) {
  const owner = encodeURIComponent(env.GITHUB_OWNER);
  const repo = encodeURIComponent(githubRepoName(env));
  const ref = String(env.GITHUB_REF || "main").trim() || "main";
  const payloadInputs = { ...inputs };
  if (includeRequestId) payloadInputs.request_id = crypto.randomUUID();
  await github(env, `/repos/${owner}/${repo}/actions/workflows/${workflow}/dispatches`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ ref, inputs: payloadInputs })
  });
}
function extractJsonObject(raw) {
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");
  if (start < 0 || end <= start) throw new Error("Jarvis could not form a build plan. Try saying what type you want to build, or include a source link.");
  return JSON.parse(raw.slice(start, end + 1));
}
function redactBuildText(raw) {
  let text = String(raw || "").slice(0, 6500);
  text = text.replace(/https:\/\/[^\s<>"']+/g, value => {
    const suffix = (value.match(/[),.;!?]+$/) || [""])[0];
    const core = suffix ? value.slice(0, -suffix.length) : value;
    try { const url = new URL(core); url.search = ""; url.hash = ""; return url.toString() + suffix; }
    catch { return "[URL redacted]"; }
  });
  text = text.replace(/\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password|passwd)\b\s*([:=])\s*([^\s,;]+)/gi, "$1$2[REDACTED]");
  text = text.replace(/\bBearer\s+[A-Za-z0-9._~+\/-]+=*/gi, "Bearer [REDACTED]");
  text = text.replace(/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/g, "[PRIVATE KEY REDACTED]");
  return text;
}
function sourceLinkFromText(raw) {
  const matches = raw.match(/https:\/\/[^\s<>"']+/g) || [];
  if (!matches.length) return "";
  const link = matches[0].replace(/[),.;!?]+$/g, "");
  let u;
  try { u = new URL(link); } catch { throw new Error("The source link is not a valid HTTPS URL."); }
  if (u.protocol !== "https:" || !u.hostname || u.username || u.password || u.port && u.port !== "443") {
    throw new Error("Use a public HTTPS link without embedded login credentials.");
  }
  return u.toString();
}
function brainNameForTask(task) { return task === "android-app" ? "Android App Builder" : task === "module-zip" ? "Root Module Builder" : task === "zygisk" ? "Zygisk Builder" : "KPM Builder"; }
function validateGeneratedProject(payload, task) {
  const files = Array.isArray(payload?.files) ? payload.files : [];
  if (!files.length || files.length > 12) throw new Error("Jarvis's builder brain returned no usable project files or too many files. No build was started.");
  let total = 0;
  const seen = new Set();
  const clean = [];
  for (const item of files) {
    const path = String(item?.path || "").trim().replace(/\\/g, "/");
    const content = item?.content;
    if (!path || typeof content !== "string" || path.startsWith("/") || path.split("/").some(part => !part || part === "." || part === "..")) throw new Error("Generated source contains an unsafe file path.");
    if (path.length > 220 || path.split("/").length > 12 || seen.has(path)) throw new Error("Generated source contains duplicate or overly long paths.");
    if (/^(?:\.env(?:\.|$)|\.git(?:\/|$)|\.github(?:\/|$)|.*(?:id_rsa|id_ed25519|service-account\.json|secrets\.json)$)/i.test(path)) throw new Error("Generated source attempted to include a secret or repository-control file.");
    const size = new TextEncoder().encode(content).length;
    if (size > 6000) throw new Error("One generated source file exceeded the 6 KB limit.");
    total += size;
    if (total > 14000) throw new Error("Generated source exceeded 14 KB. The project brief needs to be split into smaller buildable increments.");
    seen.add(path);
    clean.push({ path, content });
  }
  const has = (pattern) => clean.some(x => pattern.test(x.path));
  if (task === "android-app" && (!has(/(^|\/)settings\.gradle\.kts?$/) || !has(/(^|\/)app\/build\.gradle\.kts?$/) || !has(/AndroidManifest\.xml$/))) throw new Error("Generated Android project is missing required Gradle or manifest files.");
  if (task === "module-zip" && !has(/(^|\/)module\.prop$/)) throw new Error("Generated module is missing module.prop.");
  if (task === "zygisk" && (!has(/^module\/module\.prop$/) || !has(/^module\/jni\/JarvisGenerated\.mk$/) || !has(/^module\/jni\/jarvis_generated\.cpp$/))) throw new Error("Generated Zygisk additive overlay is missing module metadata or its dedicated native files.");
  if (task === "kpm" && (!has(/^kpms\/jarvis-generated\/Makefile$/) || !has(/^kpms\/jarvis-generated\/jarvis_generated\.c$/) || !has(/^kpms\/jarvis-generated\/jarvis_generated\.lds$/))) throw new Error("Generated KPM overlay is missing its dedicated Jarvis project files.");
  return clean;
}
async function generateBuilderProject(env, userId, task, request, advancedOptions = {}) {
  const brain = task === "android-app" ? "appbuilder" : "modulebuilder";
  const rules = {
    "android-app": "Generate a real, compact Android application implementing the user's requested MVP, not a hello-world placeholder. Use Java, Gradle Kotlin DSL, Android Gradle Plugin 8.9.1, Gradle 8.13, JDK 17, compileSdk 36 and minSdk 23. No third-party libraries unless required. Include settings.gradle.kts, root build.gradle.kts, app/build.gradle.kts, AndroidManifest.xml, Activity source and any resources. The app must compile.",
    "module-zip": "Generate a functional Magisk/KernelSU/APatch script module matching the brief. Include module.prop, customize.sh, service.sh, post-fs-data.sh, uninstall.sh and supporting scripts as needed. Scripts must be syntactically valid, narrowly scoped, idempotent and reversible. Never write raw partitions, alter boot images, disable SELinux, remove user data or silently weaken device security.",
    "zygisk": "Generate an ADDITIVE Zygisk native module overlay for the official topjohnwu sample base fetched by the workflow. Return exactly module/module.prop, module/jni/JarvisGenerated.mk and module/jni/jarvis_generated.cpp. The materializer appends one include for JarvisGenerated.mk to the existing module/jni/Android.mk. NEVER overwrite or regenerate the provider Android.mk, example.cpp, zygisk.hpp, libcxx, Gradle wrapper or any other upstream file. JarvisGenerated.mk must build a separate shared library named jarvis_generated from jarvis_generated.cpp, link libcxx and -llog, and use the existing Zygisk API with REGISTER_ZYGISK_MODULE. Preserve provider examples and custom sources.",
    "kpm": "Generate an ADDITIVE KernelPatch KPM project at kpms/jarvis-generated/ in the official bmax121/KernelPatch base. Return kpms/jarvis-generated/Makefile, kpms/jarvis-generated/jarvis_generated.c and kpms/jarvis-generated/jarvis_generated.lds. NEVER modify or overwrite kpms/demo-hello, demo-btf, demo-inlinehook or any existing provider project. Follow the official KPM Makefile convention using TARGET_COMPILE, KP_DIR, kernel headers, aarch64-none-elf-gcc and output jarvis_generated.kpm."
  };
  const prompt = [
    "You are Jarvis's " + brain + " engineering brain. Generate complete source code files, not a plan.",
    "Return ONLY valid JSON, without Markdown fences, in this exact form:",
    '{"files":[{"path":"relative/path","content":"complete file contents"}],"summary":"short summary"}',
    "Maximum 12 files and 14 KB total UTF-8 source. No secrets, credentials, tokens, private keys, .env files, workflow files or binaries.",
    "Do not create flash/install commands, raw partition writes, exploit code, persistence or destructive behavior. Source will be independently reviewed and compiled.",
    "Before returning, perform a complete source self-review: check imports, symbols, filenames, Gradle/NDK compatibility, manifest declarations, ABI names, linker settings, KPM conventions, script syntax, idempotency and packaging layout. Correct any issues you find before returning the JSON. Do not claim the source has compiled; the execution pipeline will compile, test and independently validate artifacts.",
    "Respect explicit guided selections in this JSON. Missing fields mean Autopilot should choose the best compatible default. GUIDED OPTIONS: " + JSON.stringify(advancedOptions).slice(0,3500),
    rules[task],
    "User's requested project:",
    redactBuildText(request).slice(0, 2200)
  ].join("\n");
  const answer = await askJarvis(env, userId, prompt, brain, false);
  let generated;
  try { generated = extractJsonObject(answer); }
  catch { throw new Error("Jarvis's " + brain + " did not return a valid source-file package. No build was started."); }
  return { files: validateGeneratedProject(generated, task), summary: String(generated.summary || "").slice(0, 400) };
}
async function buildFromNaturalLanguage(env, userId, chatId, request, resumed = null, attachedFile = null) {
  let plan;
  let availableUploads = [];
  let planningAnswer = "";
  if (resumed?.plan) {
    plan = resumed.plan;
  } else {
    availableUploads = await listJarvisUploads(env,userId);
    const attachmentContext = attachedFile ? [attachedFile] : uploadInventoryForPrompt(availableUploads);
    const planningPrompt = [
      "You are Jarvis's autonomous build-lab lead. The user gives outcomes, not file paths. Discover, inspect, compare and choose the required inputs yourself.",
      "Return ONLY one JSON object. Fields: task (android-app, kernel, zygisk, kpm, module-zip, aosp), source_url, source_file_id, source_ref, device, target, kernel_version, root_manager, root_manager_url, root_manager_ref, root_manager_mode, root_manager_variant, susfs_requested, susfs_version, susfs_userspace_version, susfs_android_version, advanced_options (optional object).",
      "You may choose source_url only from a URL in the user request or verified search references in this turn. Never invent a repository, release, branch, commit, package or version.",
      "The optional advanced_options.source group supports strategy (auto, search, upload-first, link-first, preserve, from-zero), provider_order, provider, ref_type, max_gb and subdirectory. Respect provider_order as a search priority, but broaden to other relevant authoritative ecosystems when its first candidates are stale, incomplete or unsuitable. upload-first prefers a relevant private Jarvis upload; link-first prefers a verified URL; preserve must use an existing matching source; from-zero intentionally ignores existing sources.",
      "Search the ecosystems relevant to the target before declaring a source missing: official Git repositories, GitLab, android.googlesource, SourceForge, XDA, maintainer websites, release pages, Telegram channels/groups that are actual release sources and CI artifacts. Do not blindly privilege one host.",
      "Use source_file_id only from AVAILABLE PRIVATE JARVIS UPLOADS. Prefer the explicitly attached file. Otherwise use a file only when the filename/type/context clearly matches this build goal or the user says uploaded/latest/this file. Never pick an unrelated upload.",
      "If no input source exists, use the correct zero-source foundation. Android apps and module projects can be generated. Generic ARM64 Linux kernels can start from official upstream. Device-specific kernels and ROMs must never be represented as boot-ready without matching device kernel/device/vendor sources.",
      "Root managers include KernelSU Next, KernelSU, BakaSU, SukiSU Nova, KOWSU, FinaSU, APatch, Magisk and KernelPatch. Distinguish kernel-side drivers from boot-image managers, KPM engines and manager APKs. Preserve detected integrations unless the user explicitly requests a switch.",
      "root_manager_mode is latest, latest-dev or ci-latest. For KernelSU Next, use its current CI feed when the user asks for latest/newest. Normal and Spoofed variants are supported; use Spoofed when the user has no variant preference, and never ask a follow-up just to choose a variant. An explicit Normal or Spoofed request always wins.",
      "For SUSFS, select the newest kernel patch version compatible with the exact kernel and manager integration. Keep the kernel patch version separate from the SUSFS userspace module version. Do not silently downgrade if the latest compatible version cannot be verified.",
      "Do not invent a defconfig, Bazel target, lunch target or KPM subdirectory. Leave target blank for automatic source inspection.",
      "Populate advanced_options only for explicit user preferences or compatibility constraints. Supported grouped areas are source (strategy, provider, provider_order, ref_type, max_gb, subdirectory), kernel (build_system, defconfig, bazel_target, build_script, config_policy, config_fragments, config_overrides, toolchain, compiler_version, compiler_url, compiler_sha256, llvm_ias, lto, jobs, ccache, make_args, cross_compile, cross_compile_arm32, extra_env), manager (implementation, ref, mode, variant, variant_id, source_url, apk_url, ci_channel, switch_policy, allow_switch, package_apk), susfs (enabled, kernel_version, userspace_version, package_userspace_module, android_version, branch, method, source_url, source_ref, compatibility_repo, userspace_repo), android (framework, language, min_sdk, target_sdk, gradle_version, ndk_version), and security (profile, depth, network_policy, review, decompile, dependency_scan, secret_scan, android_manifest, web_headers, tls_check, include_evidence). Include only schema-supported values; omit guesses and keep missing fields automatic.",
      "The execution contract is mandatory: inspect source/configuration before mutation; validate after every preparation/build stage; inspect compiler and test output; attempt bounded safe repairs; rerun the failed stage; validate the resulting artifacts and hashes. Never report success until the final artifact self-check passes. Preserve provider code/config unless a guided replace policy explicitly authorizes a change.",
      "Classify the requested outcome, not source availability. User request: " + redactBuildText(request).slice(0,6500),
      "AVAILABLE PRIVATE JARVIS UPLOADS: " + JSON.stringify(uploadInventoryForPrompt(attachmentContext)).slice(0,4500)
    ].join("\n");
    try { planningAnswer = await askJarvis(env,userId,planningPrompt,"reasoning",true); }
    catch { planningAnswer = await askJarvis(env,userId,planningPrompt,"reasoning",false); }
    try { plan = extractJsonObject(planningAnswer); }
    catch { throw new Error("Jarvis's build planner could not produce a valid plan. Send the desired outcome in one sentence; no path or defconfig is required."); }
  }

  const advancedOptions = plan.advanced_options && typeof plan.advanced_options === "object" && !Array.isArray(plan.advanced_options)
    ? plan.advanced_options : {};
  let advancedOptionsJson = JSON.stringify(advancedOptions);
  if (advancedOptionsJson.length > 22000) throw new Error("Jarvis's guided compatibility settings exceeded the safe size limit. The build was not dispatched.");
  const allowedTasks = new Set(["android-app", "kernel", "zygisk", "kpm", "module-zip", "aosp"]);
  const task = String(plan.task || "").toLowerCase();
  if (!allowedTasks.has(task)) throw new Error("Jarvis couldn't identify the build type. Say Android app, kernel, Zygisk, KPM, module ZIP or AOSP in your request.");

  const urls = extractUrls(request);
  const selectedLinks = sourceAndManagerUrls(request, plan.source_url, plan.root_manager_url);
  const marker = String(planningAnswer||"").lastIndexOf("Sources (Tavily Free)");
  const verifiedSearchUrls = marker>=0 ? extractUrls(String(planningAnswer).slice(marker)) : [];
  const sourceOptions = advancedOptions.source && typeof advancedOptions.source === "object" && !Array.isArray(advancedOptions.source)
    ? advancedOptions.source : {};
  const sourceStrategy = String(advancedOptions.source_strategy || sourceOptions.strategy || "auto").toLowerCase();
  const chosenUpload = attachedFile || relevantUpload(availableUploads,request,plan.source_file_id);
  let source_url = String(resumed?.plan?.source_url || plan.source_url || selectedLinks.source || "").trim();
  const managerOptions = advancedOptions.manager && typeof advancedOptions.manager === "object" && !Array.isArray(advancedOptions.manager) ? advancedOptions.manager : {};
  const susfsOptions = advancedOptions.susfs && typeof advancedOptions.susfs === "object" && !Array.isArray(advancedOptions.susfs) ? advancedOptions.susfs : {};
  let root_manager_url = String(plan.root_manager_url || managerOptions.source_url || selectedLinks.manager || "").trim();
  const validStoredUrl = value => {
    try { const u=new URL(value); return u.protocol==="https:" && !!u.hostname && !u.username && !u.password && (!u.port || u.port==="443"); }
    catch { return false; }
  };
  if (source_url && (!validStoredUrl(source_url) || (!resumed && !urls.includes(source_url) && !verifiedSearchUrls.includes(source_url)))) source_url = "";
  if (root_manager_url && (!validStoredUrl(root_manager_url) || (!resumed && !urls.includes(root_manager_url) && !verifiedSearchUrls.includes(root_manager_url)))) root_manager_url = "";
  if (sourceStrategy === "from-zero") source_url = "";
  if (sourceStrategy === "preserve" && !source_url && !chosenUpload) {
    return send(env,chatId,"Guided source_strategy=preserve requires a matching existing source or upload. Jarvis did not replace it with a clean project.");
  }
  const uploadFirst = sourceStrategy === "upload-first" || Boolean(attachedFile) ||
    (sourceStrategy === "auto" && !source_url && Boolean(chosenUpload));
  if (chosenUpload && uploadFirst) {
    const signed = await signedJarvisUpload(env,userId,chosenUpload.id);
    source_url = signed.url;
  } else if (!source_url && chosenUpload && sourceStrategy !== "from-zero") {
    const signed = await signedJarvisUpload(env,userId,chosenUpload.id);
    source_url = signed.url;
  }
  if (root_manager_url && root_manager_url === source_url) {
    const at = String(request).indexOf(root_manager_url);
    const before = String(request).slice(Math.max(0, at-100), at).toLowerCase();
    if (/manager|kernelsu|root implementation|setup helper/.test(before)) source_url = "";
    else root_manager_url = "";
  }
  if (!source_url && urls.length && !root_manager_url) source_url = urls[0];

  let source_mode = source_url ? "source" : "from-zero";
  let generated_files_json = "";
  let generationSummary = "";
  if (!source_url && ["android-app", "module-zip", "zygisk", "kpm"].includes(task)) {
    const generated = await generateBuilderProject(env, userId, task, request, plan.advanced_options || {});
    generated_files_json = JSON.stringify({ files: generated.files, summary: generated.summary });
    source_mode = "generated";
    generationSummary = generated.summary;
  }

  const source_ref = String(plan.source_ref || "").trim();
  if (source_ref && (!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(source_ref) || source_ref.includes(".."))) {
    throw new Error("The detected source branch/tag is not valid. Leave it out to use the source default.");
  }
  const device = String(plan.device || "").slice(0, 80);
  let target = String(plan.target || "").trim();
  if (target && (!/^[A-Za-z0-9_./:+-]{1,140}$/.test(target) || target.split("/").includes(".."))) target = "";
  let kernel_version = String(plan.kernel_version || "6.12").trim();
  if (!/^\d+\.\d+(?:\.\d+)?$/.test(kernel_version)) kernel_version = "6.12";

  let root_manager = managerFromRequest(request, plan.root_manager || managerOptions.implementation);
  let susfs_requested = task === "kernel" && (
    susfsRequestedFromText(request, plan.susfs_requested) ||
    susfsOptions.enabled === true ||
    advancedOptions.susfs_enabled === true
  );
  if (task === "kernel" && root_manager === "finasu") {
    susfs_requested = true;
    advancedOptions.susfs = { ...susfsOptions, enabled: true };
  }
  if (susfs_requested && root_manager === "auto") root_manager = "kernelsu-next";
  const managerRef = String(plan.root_manager_ref || managerOptions.ref || "").trim();
  if (managerRef && (!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(managerRef) || managerRef.includes(".."))) {
    throw new Error("The requested manager branch/tag/commit is invalid.");
  }
  let managerMode = String(plan.root_manager_mode || managerOptions.mode || "").toLowerCase();
  if (!["latest", "latest-dev", "ci-latest"].includes(managerMode)) {
    managerMode = root_manager === "kernelsu-next" && !managerRef ? "ci-latest" : "latest";
  }
  if (root_manager === "kernelsu-next" && managerMode === "latest" && !managerRef &&
      /\b(latest|newest|current|up-to-date|sync|update)\b/i.test(request)) managerMode = "ci-latest";
  let managerVariant = String(resumed?.variant || plan.root_manager_variant || managerOptions.variant || "").toLowerCase();
  if (!["normal", "spoofed"].includes(managerVariant)) {
    managerVariant = /\bspoofed\b/i.test(request) ? "spoofed" :
      /\bnormal(?:\s+build)?\b/i.test(request) ? "normal" : "";
  }
  if (root_manager === "kernelsu-next" && managerMode === "ci-latest" && !managerVariant) managerVariant = "spoofed";
  const susfs_version = susfs_requested
    ? susfsVersionFromText(request, plan.susfs_version || susfsOptions.kernel_version || advancedOptions.susfs_kernel_version)
    : String(susfsOptions.kernel_version || "latest");
  const susfs_userspace_version = String(
    plan.susfs_userspace_version || susfsOptions.userspace_version || advancedOptions.susfs_userspace_version || "latest"
  );
  const android_version = String(plan.susfs_android_version || susfsOptions.android_version || advancedOptions.susfs_android_version || "").trim();
  const managerCiChannel = String(managerOptions.ci_channel || advancedOptions.root_manager_ci_channel || "").trim();
  if (task === "kernel") {
    validateManagerFeatureRequest(root_manager,susfs_requested,root_manager_url,managerMode,managerVariant||"auto");

    advancedOptions.manager = {
      ...managerOptions,
      implementation: root_manager,
      ref: managerRef,
      mode: managerMode,
      variant: managerVariant || "auto",
      ...(root_manager_url ? { source_url: root_manager_url } : {}),
      ...(managerCiChannel ? { ci_channel: managerCiChannel } : {})
    };
    advancedOptions.susfs = {
      ...susfsOptions,
      enabled: susfs_requested,
      kernel_version: susfs_version,
      userspace_version: susfs_userspace_version,
      android_version,
    };
    if (managerOptions.package_apk !== undefined) advancedOptions.manager.package_apk = managerOptions.package_apk === true;
    if (susfsOptions.package_userspace_module !== undefined) advancedOptions.susfs.package_userspace_module = susfsOptions.package_userspace_module === true;
    advancedOptionsJson = JSON.stringify(advancedOptions);
    if (advancedOptionsJson.length > 22000) throw new Error("Normalized manager/SUSFS settings exceeded the safe size limit. The build was not dispatched.");
  }
  if (task === "kernel" && !source_url && device && source_mode === "from-zero") {
    return send(env, chatId, "I searched for a matching device kernel/device-tree/vendor source but could not verify one. I will not label a generic kernel as device-ready. The only remaining detail needed for a second source search is the exact device codename or model; a source path or defconfig is not required.");
  }

  // KernelSU Next CI defaults to Spoofed unless the user explicitly asks for Normal.
  if (task === "aosp") {
    if (!env.AOSP_SELF_HOSTED_ENABLED || env.AOSP_SELF_HOSTED_ENABLED !== "true") {
      return send(env, chatId, "Jarvis identified an AOSP/ROM build. Its dedicated 64 GB RAM / 400 GB free-disk Linux runner is not enabled yet, so no job was queued. A device-specific ROM still needs its device/ROM manifest or source tree.");
    }
    if (!source_url && device) {
      return send(env, chatId, "For a device-specific ROM, the model name alone is not enough to reconstruct its device tree, vendor blobs and manifest. Send any public ROM manifest/source link; you do not need to know its branch or lunch target.");
    }
    const aospInputs = {
      task: "aosp", source_mode: source_url ? "source" : "from-zero",
      source_url, source_ref,
      advanced_options_json: advancedOptionsJson,
      project_brief: redactBuildText(request).slice(0, 6500),
      mode: "auto", device, target, abis: "arm64-v8a", kernel_version
    };
    await dispatch(env, "jarvis-universal-builder.yml", aospInputs, false);
    return send(env, chatId, "Jarvis queued the unified AOSP builder.\nSource: " + (source_url || "Google's android-latest-release manifest") +
      "\n" + (device ? "Device: " + device : "Generic AOSP target discovery") +
      "\nBranch and lunch target are optional; Jarvis will discover them from the manifest when possible. Use /status to monitor the job.");
  }

  const inputs = {
    task, source_mode, source_url, source_ref, generated_files_json,
    project_brief: redactBuildText(request).slice(0, 6500),
    mode: "auto", device, target, abis: "arm64-v8a", kernel_version,
    root_manager: task === "kernel" ? root_manager : "auto",
    root_manager_url: task === "kernel" ? root_manager_url : "",
    root_manager_ref: task === "kernel" ? managerRef : "",
    root_manager_mode: task === "kernel" ? managerMode : "latest",
    root_manager_variant: task === "kernel" ? (managerVariant || "auto") : "auto",
    root_manager_ci_channel: task === "kernel" ? managerCiChannel : "",
    susfs_requested: task === "kernel" ? String(susfs_requested) : "false",
    susfs_version,
    susfs_userspace_version,
    susfs_android_version: android_version,
    advanced_options_json: advancedOptionsJson
  };
  await dispatch(env, "jarvis-universal-builder.yml", inputs, false);
  const sourceDescription = source_url ? "the supplied public repository/archive/download link" :
    (source_mode === "generated" ? "source files generated by Jarvis's " + brainNameForTask(task) : "the selected upstream starter foundation");
  const targetDescription = target ? "Target: " + target : "Device/target discovery will be automatic where possible.";
  const generationNote = generationSummary ? "\nGenerated project: " + generationSummary : "";
  const managerNote = task === "kernel" && root_manager !== "none"
    ? "\nRoot manager: " + root_manager + (root_manager === "kernelsu-next" ? " via " + (managerMode === "ci-latest" ? "the KernelSU Next CI channel (" + managerVariant + ")" : "its selected upstream source") : "") : "";
  const note = task === "kernel" && !source_url
    ? "\nThis is a generic upstream ARM64 starter build, not a device-specific boot-ready kernel."
    : "";
  return send(env, chatId, "Jarvis understood your request and queued the " + task + " builder.\nSource: " + sourceDescription +
    "\n" + targetDescription + managerNote + generationNote + note +
    (susfs_requested ? "\nSUSFS requested: " + susfs_version + " (the builder will verify the matching kernel branch and manager integration)." : "") +
    "\nUse /status to follow the build and /job <run-id> for details.");
}
async function runSecurityLabFromNaturalLanguage(env, userId, chatId, request, attachedFile = null) {
  const availableUploads = await listJarvisUploads(env,userId);
  const inventory = attachedFile ? [attachedFile] : uploadInventoryForPrompt(availableUploads);
  const prompt = [
    "You are Jarvis's autonomous Security Lab lead. One command is the whole brief: inspect available files, select the supported analysis and execute it.",
    "Return ONLY one JSON object with keys: target_type (source, apk, web, local-lab), source_ref (string or empty), source_file_id (string or empty), target_url (string or empty), focus (short string), authorized_scope (boolean), advanced_options (optional object).",
    "Use apk for a validated Android APK; source for a repository or source archive; web for one HTTPS website/origin; local-lab when no accessible target exists or the user requests a local training lab.",
    "You may choose target_url only from the user request or verified search references in this turn. Never invent targets, URLs or authorization.",
    "The optional advanced_options.source group can set strategy (auto, search, upload-first, link-first, preserve, from-zero) and provider_order. The security.profile setting can select source, apk, web or local-lab. Respect source priority without skipping relevant, authoritative alternatives.",
    "Use source_file_id only from AVAILABLE PRIVATE JARVIS UPLOADS. An explicitly attached file is the primary target. Otherwise select a file only when its name/type/context clearly matches the user's goal or the user says uploaded/latest/this file.",
    "If the user names an open-source app/library but supplies no file, search maintainer repositories and release/source channels across GitHub, GitLab, SourceForge, XDA, official sites and relevant Telegram feeds. If no reliable source is found, choose local-lab and explain the real target was unavailable.",
    "Supported tests: source static review, APK structure/manifest/permission/signing plus JADX/Apktool decompilation, low-impact single-origin website header/TLS baseline, and harmless generated local training fixtures. Never claim exploitation, fuzzing, authenticated testing, crawling or penetration testing.",
    "For web mode, authorized_scope=true only when the user explicitly establishes ownership or permission. If unclear, ask one scope confirmation; never scan by assumption.",
    "Do not ask for tool selection or paths. Choose the closest safe profile.",
    "advanced_options may contain a security object with depth (quick, standard, deep, forensic), max_files (100-50000), max_file_mb (1-20), decompile, dependency_scan, secret_scan, android_manifest, web_headers, tls_check, include_evidence, web_timeout_seconds (3-15), and network_policy (offline, low-impact-authorized, disabled). Omit fields not explicitly requested; Autopilot keeps all supported baseline checks on. Recovery, report-schema validation and checksum verification cannot be disabled.",
    "Execution is not complete when a scanner exits. Validate the report schema, checksums and evidence; inspect tool failures; use the bounded recovery stage when a safe retry exists; rerun the affected analysis and revalidate. Report unresolved errors precisely rather than claiming success.",
    "AVAILABLE PRIVATE JARVIS UPLOADS: " + JSON.stringify(inventory).slice(0,4500),
    "User request: " + redactBuildText(request).slice(0,4000)
  ].join("\n");
  let raw;
  try { raw=await askJarvis(env,userId,prompt,"securityagent",true); }
  catch { raw=await askJarvis(env,userId,prompt,"securityagent",false); }
  let plan;
  try { plan=extractJsonObject(raw); }
  catch { throw new Error("Jarvis's Security Lab brain could not create a valid plan. State the security goal in one sentence; paths and scanner choices are not needed."); }
  const advancedOptions = plan.advanced_options && typeof plan.advanced_options === "object" && !Array.isArray(plan.advanced_options)
    ? plan.advanced_options : {};
  const advancedOptionsJson = JSON.stringify(advancedOptions);
  if (advancedOptionsJson.length > 22000) throw new Error("Jarvis's guided Security Lab settings exceeded the safe size limit. No assessment was dispatched.");

  const allowed=new Set(["source","apk","web","local-lab"]);
  const securityOptions=advancedOptions.security&&typeof advancedOptions.security==="object"&&!Array.isArray(advancedOptions.security)
    ? advancedOptions.security : {};
  let targetType=String(securityOptions.profile||advancedOptions.security_profile||plan.target_type||"local-lab").toLowerCase();
  if(!allowed.has(targetType)) throw new Error("The Security Lab selected an unsupported profile. No test was started.");
  const sourceOptions=advancedOptions.source&&typeof advancedOptions.source==="object"&&!Array.isArray(advancedOptions.source)
    ? advancedOptions.source : {};
  const sourceStrategy=String(advancedOptions.source_strategy||sourceOptions.strategy||"auto").toLowerCase();
  const explicitUrl=sourceLinkFromText(request);
  const verifiedMarker=String(raw||"").lastIndexOf("Sources (Tavily Free)");
  const verifiedUrls=verifiedMarker>=0?extractUrls(String(raw).slice(verifiedMarker)):[];
  let targetUrl=explicitUrl||String(plan.target_url||"").trim();
  const selectedFile=attachedFile||relevantUpload(availableUploads,request,plan.source_file_id);
  if(targetUrl && !extractUrls(request).includes(targetUrl) && !verifiedUrls.includes(targetUrl)) targetUrl="";
  if(sourceStrategy==="from-zero"){
    targetUrl="";
    targetType="local-lab";
  }
  if(sourceStrategy==="preserve"&&!targetUrl&&!selectedFile){
    return send(env,chatId,"Guided source_strategy=preserve requires an existing source, APK or website target. Jarvis did not substitute a new local fixture.");
  }
  const preferUpload=Boolean(attachedFile)||sourceStrategy==="upload-first"||(sourceStrategy==="auto"&&!targetUrl&&Boolean(selectedFile));
  if(selectedFile&&preferUpload){
    const signed=await signedJarvisUpload(env,userId,selectedFile.id);
    targetUrl=signed.url;
    targetType=inferSecurityFileType(signed.file);
  }else if(!targetUrl&&selectedFile&&sourceStrategy!=="from-zero"){
    const signed=await signedJarvisUpload(env,userId,selectedFile.id);
    targetUrl=signed.url;
    targetType=inferSecurityFileType(signed.file);
  }
  if((targetType==="source"||targetType==="apk")&&!targetUrl) targetType="local-lab";

  let sourceRef=String(plan.source_ref||"").trim();
  if(sourceRef&&(!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(sourceRef)||sourceRef.includes("..")))sourceRef="";
  const explicitScope=/\b(?:my|our)\s+(?:website|site|domain|server|api|application|app|system|infrastructure)\b|\b(?:I|we)\s+own\s+(?:this\s+)?(?:website|site|domain|server|api|application|system)\b|\b(?:I|we)\s+have\s+(?:explicit\s+)?permission\s+to\s+(?:test|assess|scan)\b|\b(?:authorized|authorised|approved)\s+to\s+(?:test|assess|scan)\b/i.test(request);
  if(targetType==="web"&&(!targetUrl||!explicitScope)){
    return send(env,chatId,targetUrl
      ?"Jarvis identified a website baseline test, but needs one safety confirmation: do you own this site or have permission to test it?"
      :"Jarvis identified a website baseline test, but no HTTPS origin was verified. Add the origin and confirm ownership/permission in the same command.");
  }
  const inputs={
    target_type:targetType,
    target_url:targetUrl||"",
    source_ref:sourceRef,
    authorized_scope:targetType==="web"?"true":"false",
    request:redactBuildText(request).slice(0,1800),
    advanced_options_json:advancedOptionsJson
  };
  await dispatch(env,"jarvis-security-lab.yml",inputs,false);
  const desc=targetType==="local-lab"
    ? (selectedFile||explicitUrl?"local training fixture (no accessible target was verified)":"local training fixture generated from zero")
    : (selectedFile?"private Jarvis upload "+String(selectedFile.filename||"source file"):targetType+" target "+targetUrl);
  return send(env,chatId,"Jarvis Security Lab selected its "+targetType+" profile and queued the assessment.\\nTarget: "+desc+"\\nFocus: "+String(plan.focus||"automatic security review").slice(0,300)+"\\nThe workflow will produce evidence, severity counts, remediation notes and a SHA-256 report checksum. Use /status for the run and /job <run-id> for details.");
}
async function askJarvis(env, userId, prompt, task, research) {
  if (!env.JARVIS_WORKER_URL || !env.JARVIS_TELEGRAM_SECRET) throw new Error("Jarvis Worker connection is not configured.");
  const base = String(env.JARVIS_WORKER_URL).replace(/\/$/, "");
  const r = await fetch(`${base}/api/bot/chat`, {
    method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${env.JARVIS_TELEGRAM_SECRET}` },
    body: JSON.stringify({ telegramUserId: String(userId), message: prompt.slice(0, 5000), task, webSearch: research }),
    signal: AbortSignal.timeout(26000)
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(String(d.error || `Jarvis returned HTTP ${r.status}`).slice(0, 600));
  return String(d.answer || "Jarvis returned an empty response.");
}
async function jarvisWorkerApi(env, userId, path, init = {}) {
  if (!env.JARVIS_WORKER_URL || !env.JARVIS_TELEGRAM_SECRET) throw new Error("Jarvis Worker connection is not configured.");
  const base=String(env.JARVIS_WORKER_URL).replace(/\/$/,"");
  const response=await fetch(base+path,{
    method:init.method||"GET",
    headers:{
      authorization:"Bearer "+env.JARVIS_TELEGRAM_SECRET,
      ...(init.body && !(init.body instanceof FormData)?{"content-type":"application/json"}:{}),
      ...(init.headers||{})
    },
    ...(init.body!==undefined?{body:init.body instanceof FormData?init.body:JSON.stringify(init.body)}:{}),
    signal:AbortSignal.timeout(25000)
  });
  const data=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(String(data.error||"Jarvis file service returned HTTP "+response.status).slice(0,500));
  return data;
}

async function listJarvisUploads(env,userId) {
  try {
    const data=await jarvisWorkerApi(env,userId,"/api/bot/uploads?telegramUserId="+encodeURIComponent(String(userId)));
    return Array.isArray(data.files)?data.files:[];
  } catch(error) {
    console.warn("Jarvis upload discovery unavailable:",String(error.message||error).slice(0,180));
    return [];
  }
}

async function signedJarvisUpload(env,userId,fileId) {
  const data=await jarvisWorkerApi(env,userId,"/api/bot/source-url",{
    method:"POST",body:{telegramUserId:String(userId),fileId:String(fileId)}
  });
  if(!data.url||!data.file?.id)throw new Error("Jarvis could not create a private source link for the selected upload.");
  return {url:String(data.url),file:data.file};
}

function uploadInventoryForPrompt(files) {
  return files.slice(0,40).map(file=>({
    id:String(file.id),name:String(file.filename||""),mime_type:String(file.mime_type||""),
    size:Number(file.size||0),created_at:String(file.created_at||"")
  }));
}

function telegramAttachmentDescriptor(message) {
  const document=message?.document;
  if(document?.file_id)return {fileId:document.file_id,filename:String(document.file_name||"telegram-document.bin"),mimeType:String(document.mime_type||"application/octet-stream"),size:Number(document.file_size||0)};
  const photos=Array.isArray(message?.photo)?message.photo:[];
  const photo=photos.length?photos[photos.length-1]:null;
  if(photo?.file_id)return {fileId:photo.file_id,filename:"telegram-photo.jpg",mimeType:"image/jpeg",size:Number(photo.file_size||0)};
  const media=message?.video||message?.audio||message?.animation||message?.voice;
  if(media?.file_id) {
    const ext=message?.video||message?.animation?"mp4":message?.voice?"ogg":(String(media.mime_type||"").includes("mpeg")?"mp3":"bin");
    return {fileId:media.file_id,filename:String(media.file_name||("telegram-media."+ext)),mimeType:String(media.mime_type||(ext==="mp4"?"video/mp4":ext==="ogg"?"audio/ogg":"application/octet-stream")),size:Number(media.file_size||0)};
  }
  return null;
}

async function uploadTelegramAttachment(env,userId,descriptor) {
  if(!descriptor?.fileId)return null;
  const maxBytes=15*1024*1024;
  if(descriptor.size>maxBytes)throw new Error("This Telegram file exceeds Jarvis's 15 MB private-upload limit. Use a private HTTPS share link for larger sources.");
  const details=await tg(env,"getFile",{file_id:descriptor.fileId});
  if(!details?.file_path)throw new Error("Telegram did not provide a downloadable path for this attachment.");
  const response=await fetch("https://api.telegram.org/file/bot"+env.TELEGRAM_BOT_TOKEN+"/"+details.file_path,{signal:AbortSignal.timeout(25000)});
  if(!response.ok)throw new Error("Telegram file download failed (HTTP "+response.status+").");
  const bytes=await response.arrayBuffer();
  if(!bytes.byteLength||bytes.byteLength>maxBytes)throw new Error("The attachment is empty or exceeds Jarvis's 15 MB upload limit.");
  const form=new FormData();
  form.append("telegramUserId",String(userId));
  form.append("file",new Blob([bytes],{type:descriptor.mimeType||"application/octet-stream"}),descriptor.filename||"telegram-source.bin");
  return jarvisWorkerApi(env,userId,"/api/bot/uploads",{method:"POST",body:form});
}

function inferSecurityFileType(file) {
  const name=String(file?.filename||"").toLowerCase();
  const mime=String(file?.mime_type||file?.mimeType||"").toLowerCase();
  return name.endsWith(".apk")||mime==="application/vnd.android.package-archive"?"apk":"source";
}

function relevantUpload(files,request,preferredId="") {
  const inventory=Array.isArray(files)?files:[];
  const text=String(request||"").toLowerCase();
  const stopWords=new Set(["this","that","from","with","the","and","for","build","create","make","please","latest","uploaded","attached","file","source","project","using","use"]);
  const explicit=/\b(this|that|attached|uploaded|my latest|latest upload|from the file|from my file|use the file|use my upload)\b/.test(text);
  const intent=/\b(kernel|rom|aosp|android app|apk|application|module|zygisk|kpm|patch|source|repo|repository|archive|artifact|firmware|boot image|project files?)\b/.test(text);
  // A request to create a local lab or generate a project is not a request
  // to consume an unrelated file merely because one happens to be stored.
  if(!explicit&&!intent)return null;
  const candidates=inventory.filter(file=>
    /\.(apk|zip|tar|tgz|gz|xz|bz2|7z|jar|aab|img|bin|patch|diff)$/i.test(String(file.filename||""))||
    /application\/(zip|vnd\.android\.package-archive)|compressed|x-tar/.test(String(file.mime_type||"").toLowerCase())
  );
  if(!candidates.length)return null;
  const words=text.split(/[^a-z0-9]+/).filter(word=>word.length>2&&!stopWords.has(word));
  const scored=candidates.map(file=>{
    const name=String(file.filename||"").toLowerCase();
    let score=0;
    for(const word of words)if(name.includes(word))score+=4;
    if(/\b(kernel|gki|boot|android)\b/.test(text)&&/kernel|gki|boot|android|device|vendor/.test(name))score+=6;
    if(/\b(apk|app|application)\b/.test(text)&&name.endsWith(".apk"))score+=8;
    if(/\b(zygisk|kpm|magisk|kernelsu|module)\b/.test(text)&&/module|zygisk|kpm|magisk|kernelsu|patch/.test(name))score+=7;
    if(/\b(rom|aosp|lineage|crdroid)\b/.test(text)&&/rom|aosp|lineage|crdroid|manifest|device/.test(name))score+=7;
    if(/\b(security|audit|scan|inspect|review)\b/.test(text)&&/apk|source|project|artifact|security/.test(name))score+=4;
    return {file,score,created:String(file.created_at||"")};
  }).sort((a,b)=>b.score-a.score||b.created.localeCompare(a.created));
  if(preferredId){
    const preferred=scored.find(item=>String(item.file.id)===String(preferredId));
    // A planner-supplied ID must still match the requested goal, unless the
    // user explicitly refers to their saved upload.
    if(preferred&&(explicit||preferred.score>0))return preferred.file;
  }
  if(explicit&&scored.length===1)return scored[0].file;
  if(scored[0]?.score>0)return scored[0].file;
  return null;
}

async function resetJarvis(env, userId) {
  const base = String(env.JARVIS_WORKER_URL || "").replace(/\/$/, "");
  if (!base || !env.JARVIS_TELEGRAM_SECRET) throw new Error("Jarvis Worker connection is not configured.");
  const r = await fetch(`${base}/api/bot/reset`, {
    method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${env.JARVIS_TELEGRAM_SECRET}` },
    body: JSON.stringify({ telegramUserId: String(userId) }), signal: AbortSignal.timeout(15000)
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(String(d.error || `Jarvis returned HTTP ${r.status}`));
}
function help() {
  return [
    "JARVIS · FREE-CI TELEGRAM GATEWAY",
    "General AI is routed to your existing Jarvis Worker. Compiler jobs use GitHub's public runners.",
    "",
    "AI: send a plain message, or use /ask, /research, /task <mode> <prompt>.",
    "Modes: general, reasoning, writing, research, math, study, coding, security, data, translation, summarization, planning, creative, health, legal, finance, travel, shopping, presentation.",
    "Shortcuts: /code /study /math /write /think /data /translate /summarize /plan /creative /travel /shop /present /security /health /legal /finance.",
    "Conversation: /new resets Telegram chat history in Jarvis. /cancel cancels a pending build choice.",
    "",
    "Builder: /build <one-sentence outcome>. Attach a source/archive when useful; Jarvis searches saved uploads and current maintainer sources automatically.",
    "Examples: /build compile this ARM64 kernel for POCO F7 from https://sourceforge.net/projects/example/files/kernel.zip",
    "/build create a small Android app from zero",
    "/build create a Zygisk module from zero",
    "Jarvis selects the engineering brain, discovers relevant maintainer releases/CI sources across Git, GitLab and Telegram, compares versions and applies compatible changes additively.",
    "",
    "Security Lab: /securitylab <one command describing the goal>. Attach a file or mention a public target when available; Jarvis searches saved uploads and relevant sources automatically.",
    "With no target it creates and audits a harmless local training fixture. Website checks still require explicit ownership/permission.",
    "Shortcuts: /kernelrepo <source link>, /zygiskrepo <source link>, /kpmrepo <source link>, /modulezip <description or source link>",
    "Build status: /status. Details: /job <run-id>.",
    "",
    "AOSP / ROM: /build build AOSP from zero or build a ROM for <device> from <manifest link>. Jarvis discovers lunch targets. The dedicated aosp64 runner needs 64 GB RAM and 400 GB free disk and is currently disabled until configured.",
    "",
    "Public Git repositories and public downloadable source/archive links are accepted. Private or login-only sources need a separately configured source token. Builds run through your owner-only bot request; review source and results before installing anything."
  ].join("\n");
}
async function statusText(env) {
  const owner = encodeURIComponent(String(env.GITHUB_OWNER || "").trim()), repo = encodeURIComponent(githubRepoName(env));
  const d = await github(env, `/repos/${owner}/${repo}/actions/runs?per_page=8`);
  const runs = d.workflow_runs || [];
  if (!runs.length) return "No GitHub Actions runs found yet.";
  return "RECENT BUILDS\n\n" + runs.map(x => `#${x.id} · ${x.name}\n${x.status}${x.conclusion ? " / " + x.conclusion : ""}\n${x.html_url}`).join("\n\n");
}
async function jobText(env, id) {
  if (!/^\d{1,20}$/.test(id)) throw new Error("Run ID must be numeric. Use /status to find it.");
  const owner = encodeURIComponent(String(env.GITHUB_OWNER || "").trim()), repo = encodeURIComponent(githubRepoName(env));
  const r = await github(env, `/repos/${owner}/${repo}/actions/runs/${id}`);
  return `BUILD #${r.id}\n${r.name}\nStatus: ${r.status}\nResult: ${r.conclusion || "pending"}\nBranch: ${r.head_branch}\nStarted: ${r.run_started_at || "not started"}\nUpdated: ${r.updated_at}\n${r.html_url}`;
}
async function handleCallbackQuery(env, query) {
  const fromId=String(query?.from?.id||"");
  const chatId=query?.message?.chat?.id;
  const data=String(query?.data||"");
  if(!fromId || fromId!==String(env.TELEGRAM_OWNER_ID) || String(chatId)!==String(env.TELEGRAM_OWNER_ID) || query?.message?.chat?.type!=="private") {
    try { await tg(env,"answerCallbackQuery",{callback_query_id:query.id,text:"This build choice is not available."}); } catch {}
    return;
  }
  const match=data.match(/^jarvis_rootmgr:(normal|spoofed)$/);
  if(!match) {
    try { await tg(env,"answerCallbackQuery",{callback_query_id:query.id,text:"Unknown build choice."}); } catch {}
    return;
  }
  const variant=match[1];
  let pending;
  try { pending=await getPendingBuild(env,fromId); }
  catch(e) {
    try { await tg(env,"answerCallbackQuery",{callback_query_id:query.id,text:"Build state could not be read."}); } catch {}
    await send(env,chatId,"Jarvis couldn't resume the pending build because its private state store is unavailable. No build was dispatched.");
    return;
  }
  if(!pending) {
    try { await tg(env,"answerCallbackQuery",{callback_query_id:query.id,text:"This choice has expired."}); } catch {}
    await send(env,chatId,"That KernelSU Next variant choice has expired. Send the build request again and Jarvis will rediscover the current source and variants.");
    return;
  }
  let plan;
  try { plan=JSON.parse(pending.plan_json); }
  catch {
    await clearPendingBuild(env,fromId);
    try { await tg(env,"answerCallbackQuery",{callback_query_id:query.id,text:"The saved plan is invalid."}); } catch {}
    await send(env,chatId,"The saved build plan could not be read. No build was dispatched. Please send the request again.");
    return;
  }
  plan.root_manager="kernelsu-next";
  plan.root_manager_mode="ci-latest";
  plan.root_manager_variant=variant;
  await clearPendingBuild(env,fromId);
  try { await tg(env,"answerCallbackQuery",{callback_query_id:query.id,text:variant==="spoofed"?"Spoofed selected. Resuming build.":"Normal selected. Resuming build."}); } catch {}
  try {
    await send(env,chatId,"Choice saved: KernelSU Next "+variant+". Jarvis is resuming your original build request and will pin the matching CI source commit.");
    await buildFromNaturalLanguage(env,fromId,chatId,pending.request_text,{plan,variant});
  } catch(e) {
    await send(env,chatId,"The build could not resume: "+String(e?.message||e).slice(0,850));
  }
}

async function handleText(env, message) {
  const fromId = String(message.from?.id || "");
  const chatId = message.chat?.id;
  if (!fromId || fromId !== String(env.TELEGRAM_OWNER_ID) || String(chatId) !== String(env.TELEGRAM_OWNER_ID) || message.chat?.type !== "private") return;
  const raw = String(message.text || message.caption || "").trim();
  const attachment = message._jarvisUpload || null;
  if (!raw) return;
  const firstSpace = raw.indexOf(" ");
  let command = (firstSpace < 0 ? raw : raw.slice(0, firstSpace)).split("@")[0].toLowerCase();
  const argument = firstSpace < 0 ? "" : raw.slice(firstSpace + 1).trim();
  if (command === "/start" || command === "/help") return send(env, chatId, help());
  if (command === "/new") { await clearPendingBuild(env,fromId).catch(()=>{}); await resetJarvis(env, fromId); return send(env, chatId, "Jarvis Telegram conversation reset. Saved profile memories were not deleted."); }
  if (command === "/cancel") { await clearPendingBuild(env,fromId); return send(env,chatId,"Pending build choice cancelled. No build was dispatched."); }
  if (command === "/status") return send(env, chatId, await statusText(env));
  if (command === "/job") {
    const [id] = parseArgs(argument); if (!id) throw new Error("Usage: /job <GitHub Actions run-id>");
    return send(env, chatId, await jobText(env, id));
  }
  if (command === "/build") {
    if (!argument && !attachment) return send(env,chatId,"Give Jarvis the outcome in one sentence, such as /build create a budget tracker app or /build build a kernel for my device. No source path, branch or defconfig is required.");
    const goal=argument||(attachment?"Inspect the attached project and choose the correct build, patch or security workflow automatically.":"");
    return buildFromNaturalLanguage(env,fromId,chatId,goal,null,attachment);
  }
  if (command === "/securitylab") {
    const goal = argument || (attachment ? "Audit this attached Android/source artifact automatically." : "Create and run a harmless local Security Lab training fixture from zero.");
    return runSecurityLabFromNaturalLanguage(env, fromId, chatId, goal, attachment);
  }
  const args = parseArgs(argument);
  if (command === "/aosp") {
    const goal="Build or inspect AOSP/Android platform from the official current manifest or an existing source/upload. Discover the branch, lunch target and build goal automatically. Do not ask for a manual manifest branch or lunch target. "+argument;
    return buildFromNaturalLanguage(env,fromId,chatId,goal,null,attachment);
  }
  if (command === "/kernelrepo") {
    const goal = "Build or inspect an ARM64 kernel. Discover the device profile, compatible maintainer source, defconfig and compiler automatically from available uploads and relevant upstream/maintainer sources. If no device source is verifiable, clearly distinguish a generic upstream baseline from a device-ready build. " + argument;
    return buildFromNaturalLanguage(env, fromId, chatId, goal, null, attachment);
  }
  if (command === "/zygiskrepo") {
    const goal = "Build or inspect a Zygisk native module. Use matching uploaded/project sources if available; otherwise create a minimal functional starter from zero. Use arm64-v8a by default. " + argument;
    return buildFromNaturalLanguage(env, fromId, chatId, goal, null, attachment);
  }
  if (command === "/kpmrepo") {
    const goal = "Build or inspect an APatch/KernelPatch KPM. Discover the module project and compatible build entry point from uploaded files/source; if no source exists, generate a minimal KPM starter from zero. " + argument;
    return buildFromNaturalLanguage(env, fromId, chatId, goal, null, attachment);
  }
  if (command === "/modulezip") {
    return buildFromNaturalLanguage(env, fromId, chatId, "Build a Magisk, KernelSU, APatch or compatible module ZIP. Discover existing source files automatically; if no source exists, create a clean starter module from zero. " + argument, null, attachment);
  }
  if (command === "/task") {
    const m = argument.match(/^(\S+)\s+([\s\S]+)$/);
    if (!m || !TASKS.has(m[1].toLowerCase())) throw new Error("Usage: /task <mode> <prompt>. Use /help to list modes.");
    return send(env, chatId, await askJarvis(env, fromId, m[2], m[1].toLowerCase(), m[1].toLowerCase() === "research"));
  }
  if (command.startsWith("/")) {
    const key = command.slice(1);
    if (SHORTCUTS[key]) {
      if (!argument) throw new Error(`Usage: ${command} <prompt>`);
      return send(env, chatId, await askJarvis(env, fromId, argument, SHORTCUTS[key], SHORTCUTS[key] === "research"));
    }
    throw new Error("Unknown command. Send /help.");
  }
  return send(env, chatId, await askJarvis(env, fromId, raw, "general", false));
}
async function processUpdate(env, update) {
  if(update?.callback_query) {
    try { await handleCallbackQuery(env,update.callback_query); }
    catch(e) {
      const chatId=update.callback_query?.message?.chat?.id;
      if(chatId) try { await send(env,chatId,"Request failed: "+String(e?.message||e).slice(0,850)); } catch {}
    }
    return;
  }
  const message = update?.message;
  if (!message) return;
  if (String(message.from?.id || "") !== String(env.TELEGRAM_OWNER_ID) || String(message.chat?.id || "") !== String(env.TELEGRAM_OWNER_ID) || message.chat?.type !== "private") return;
  const descriptor=telegramAttachmentDescriptor(message);
  const textContent=String(message.text || message.caption || "").trim();
  if(!textContent && !descriptor) return;
  try { await tg(env, "sendChatAction", { chat_id: message.chat?.id, action: "typing" }); } catch {}
  try {
    if(descriptor) {
      message._jarvisUpload=await uploadTelegramAttachment(env,message.from.id,descriptor);
      if(!message.text && !message.caption) message.text="/securitylab audit this attached artifact";
    }
    await handleText(env, message);
  }
  catch (e) {
    try { await send(env, message.chat?.id, "Request failed: " + String(e?.message || e).slice(0, 900)); }
    catch (sendError) { console.error("Telegram reply failed", String(sendError).slice(0, 200)); }
  }
}
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") return json({ ok: true, service: "jarvis-telegram-gateway", mode: "cloudflare-webhook", buildCompute: "github-actions-public-runners" });
    if (request.method !== "POST" || url.pathname !== "/telegram") return json({ error: "Not found" }, 404);
    if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_WEBHOOK_SECRET || !env.TELEGRAM_OWNER_ID) return json({ error: "Gateway is not configured" }, 503);
    if (!timingSafeEqual(request.headers.get("x-telegram-bot-api-secret-token"), env.TELEGRAM_WEBHOOK_SECRET)) return json({ error: "Unauthorized" }, 401);
    let update;
    try { update = await request.json(); } catch { return json({ error: "Invalid JSON" }, 400); }
    if (ctx?.waitUntil) ctx.waitUntil(processUpdate(env, update));
    else await processUpdate(env, update);
    return new Response("ok", { status: 200, headers: { "content-type": "text/plain" } });
  }
};

export { handleText, handleCallbackQuery, processUpdate, parseArgs, validRepo, validBranch, configName, timingSafeEqual, managerIntegrationCapabilities, validateManagerFeatureRequest, relevantUpload };
