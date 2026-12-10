const TASKS = new Set([
  "general", "reasoning", "writing", "research", "math", "study", "coding",
  "security", "data", "translation", "summarization", "planning", "creative", "agent",
  "health", "legal", "finance", "travel", "shopping", "presentation"
]);
const SHORTCUTS = {
  ask: "general", do: "general", code: "coding", study: "study", math: "math",
  write: "writing", think: "reasoning", research: "research", security: "security",
  data: "data", translate: "translation", summarize: "summarization", plan: "planning",
  creative: "creative", travel: "travel", shop: "shopping", present: "presentation", agent: "agent",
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
async function generateBuilderProject(env, userId, task, request) {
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
async function buildFromNaturalLanguage(env, userId, chatId, request, resumed = null) {
  let plan;
  if (resumed?.plan) {
    plan = resumed.plan;
  } else {
    const planningPrompt = [
      "You are the Jarvis build-lab router and dependency-discovery planner.",
      "Return ONLY one JSON object, no markdown and no explanation.",
      "Fields: task (android-app, kernel, zygisk, kpm, module-zip, aosp), source_ref, device, target, kernel_version, root_manager, root_manager_url, root_manager_ref, root_manager_mode, root_manager_variant, susfs_requested, susfs_version, susfs_android_version.",
      "Do not invent URLs, releases, commits, repositories, features or versions. Only return links/versions the user actually supplied; leave unknown fields empty.",
      "root_manager must be one of auto, none, kernelsu-next, kernelsu, bakasu, sukisu-nova, kowsu, finasu, apatch, magisk, kernelpatch, custom.",
      "root_manager_mode is latest, latest-dev or ci-latest. Use ci-latest when the user asks for the newest KernelSU Next manager from its CI channel. Use latest for stable release tags. Use latest-dev only when the user asks for the development branch.",
      "root_manager_variant is normal or spoofed only when the user explicitly chose one; otherwise leave it empty so Jarvis can ask when that manager has variants.",
      "susfs_requested must be true when the user requests SUSFS. susfs_version is an exact version only when the user names one; otherwise latest.",
      "A manager repository, setup helper or patch URL belongs in root_manager_url, not source_url. The kernel/ROM source link belongs in source_url if present. The gateway independently validates that all returned links occur in the user's message.",
      "Do not invent a kernel defconfig or KPM subdirectory. Leave target empty unless explicitly supplied.",
      "For Android app creation classify android-app. For Linux kernel source compilation classify kernel. For Zygisk native modules classify zygisk. For APatch/KernelPatch modules classify kpm. For script-only Magisk/KernelSU/APatch packages classify module-zip. Full AOSP/ROM requests classify aosp.",
      "User request: " + redactBuildText(request).slice(0, 6500)
    ].join("\n");
    const answer = await askJarvis(env, userId, planningPrompt, "reasoning", false);
    try { plan = extractJsonObject(answer); }
    catch { throw new Error("Jarvis couldn't parse the build plan. Try /build followed by a plain description of the project and any source links."); }
  }

  const allowedTasks = new Set(["android-app", "kernel", "zygisk", "kpm", "module-zip", "aosp"]);
  const task = String(plan.task || "").toLowerCase();
  if (!allowedTasks.has(task)) throw new Error("Jarvis couldn't identify the build type. Say Android app, kernel, Zygisk, KPM, module ZIP or AOSP in your request.");

  const urls = extractUrls(request);
  const selectedLinks = sourceAndManagerUrls(request, plan.source_url, plan.root_manager_url);
  let source_url = String(resumed?.plan?.source_url || plan.source_url || selectedLinks.source || "").trim();
  let root_manager_url = String(plan.root_manager_url || selectedLinks.manager || "").trim();
  const validStoredUrl = value => {
    try { const u=new URL(value); return u.protocol==="https:" && !!u.hostname && !u.username && !u.password && (!u.port || u.port==="443"); }
    catch { return false; }
  };
  if (source_url && (!validStoredUrl(source_url) || (!resumed && !urls.includes(source_url)))) source_url = "";
  if (root_manager_url && (!validStoredUrl(root_manager_url) || (!resumed && !urls.includes(root_manager_url)))) root_manager_url = "";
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
    const generated = await generateBuilderProject(env, userId, task, request);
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

  let root_manager = managerFromRequest(request, plan.root_manager);
  const susfs_requested = task === "kernel" && susfsRequestedFromText(request, plan.susfs_requested);
  if (susfs_requested && root_manager === "auto") root_manager = "kernelsu-next";
  const managerRef = String(plan.root_manager_ref || "").trim();
  if (managerRef && (!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(managerRef) || managerRef.includes(".."))) {
    throw new Error("The requested manager branch, tag or commit is invalid.");
  }
  let managerMode = String(plan.root_manager_mode || "").toLowerCase();
  if (!["latest", "latest-dev", "ci-latest"].includes(managerMode)) {
    managerMode = root_manager === "kernelsu-next" && !managerRef ? "ci-latest" : "latest";
  }
  if (root_manager === "kernelsu-next" && managerMode === "latest" && !managerRef &&
      /\b(latest|newest|current|up-to-date|sync|update)\b/i.test(request)) {
    managerMode = "ci-latest";
  }
  let managerVariant = String(resumed?.variant || plan.root_manager_variant || "").toLowerCase();
  if (!["normal", "spoofed"].includes(managerVariant)) {
    managerVariant = /\bspoofed\b/i.test(request) ? "spoofed" :
      /\bnormal(?:\s+build)?\b/i.test(request) ? "normal" : "";
  }
  const susfs_version = susfs_requested ? susfsVersionFromText(request, plan.susfs_version) : "latest";
  const android_version = String(plan.susfs_android_version || "").trim();

  if (task === "kernel" && !source_url && device && source_mode === "from-zero") {
    return send(env, chatId, "I recognized the device-specific kernel request, but the supplied link is a root-manager source rather than the device kernel tree. A manager repository is not a replacement for the device kernel source, defconfig and vendor integration. Send the kernel/ROM package or say you want a generic upstream ARM64 kernel.");
  }

  if (task === "kernel" && root_manager === "kernelsu-next" && managerMode === "ci-latest" && !managerVariant) {
    const pendingPlan = {
      ...plan,
      task, source_url, root_manager, root_manager_url, root_manager_ref: managerRef,
      root_manager_mode: managerMode, root_manager_variant: "",
      susfs_requested, susfs_version, susfs_android_version: android_version,
      source_ref, device, target, kernel_version
    };
    await savePendingBuild(env, userId, request, pendingPlan);
    return sendKeyboard(env, chatId,
      "KernelSU Next has two current CI Manager variants. Which one should Jarvis sync and package with the kernel build?\n\n**Spoofed** is my recommended default, but switching between spoofed and normal package identities may require uninstalling the previous manager first.",
      [[
        { text: "Spoofed · Recommended", callback_data: "jarvis_rootmgr:spoofed" },
        { text: "Normal", callback_data: "jarvis_rootmgr:normal" }
      ]]);
  }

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
    susfs_requested: task === "kernel" ? String(susfs_requested) : "false",
    susfs_version,
    susfs_android_version: android_version
  };
  await dispatch(env, "jarvis-universal-builder.yml", inputs, false);
  const sourceDescription = source_url ? "the supplied public repository/archive/download link" :
    (source_mode === "generated" ? "source files generated by Jarvis's " + brainNameForTask(task) : "the selected upstream starter foundation");
  const targetDescription = target ? "Target: " + target : "Device/target discovery will be automatic where possible.";
  const generationNote = generationSummary ? "\nGenerated project: " + generationSummary : "";
  const managerNote = task === "kernel" && root_manager !== "none"
    ? "\nRoot manager: " + root_manager + (root_manager === "kernelsu-next" ? " via " + (managerMode === "ci-latest" ? "the KernelSU Next CI channel" : "its selected upstream source") : "") : "";
  const note = task === "kernel" && !source_url
    ? "\nThis is a generic upstream ARM64 starter build, not a device-specific boot-ready kernel."
    : "";
  return send(env, chatId, "Jarvis understood your request and queued the " + task + " builder.\nSource: " + sourceDescription +
    "\n" + targetDescription + managerNote + generationNote + note +
    (susfs_requested ? "\nSUSFS requested: " + susfs_version + " (the builder will verify the matching kernel branch and manager integration)." : "") +
    "\nUse /status to follow the build and /job <run-id> for details.");
}
async function runSecurityLabFromNaturalLanguage(env, userId, chatId, request) {
  const prompt = [
    "You are Jarvis's Security Lab agent. Classify the requested security assessment and select a safe test profile.",
    "Return ONLY one JSON object with keys: target_type (source, apk, web, local-lab), source_ref (string or empty), focus (short string), authorized_scope (boolean).",
    "Use apk only for an Android APK file. Use source for a Git repository or source archive. Use web for an HTTPS website/origin. Use local-lab when no artifact/target is supplied or the user asks for a local practice lab.",
    "Never invent a URL, branch, authorization or target. The exact URL is extracted separately from the user's text.",
    "The current runner implements source static analysis, APK structural/signing metadata review, a low-impact single-origin web header/TLS configuration baseline, and harmless local scanner-validation fixtures. Do not claim it performs exploitation, fuzzing, authenticated testing, crawling or penetration testing.",
    "For web mode, set authorized_scope=true only when the user explicitly says it is their site/system or explicitly states permission/authorized scope. Otherwise false.",
    "Choose the closest supported profile; do not ask the user to select scanners or tools.",
    "User request: " + redactBuildText(request).slice(0, 4000)
  ].join("\n");
  const raw = await askJarvis(env, userId, prompt, "securityagent", false);
  let plan;
  try { plan = extractJsonObject(raw); }
  catch { throw new Error("Jarvis's Security Lab agent could not create a valid test plan. Describe the artifact or goal in one sentence and retry."); }
  const allowed = new Set(["source", "apk", "web", "local-lab"]);
  const targetType = String(plan.target_type || "local-lab").toLowerCase();
  if (!allowed.has(targetType)) throw new Error("The Security Lab agent selected an unsupported test profile. No test was started.");
  const targetUrl = sourceLinkFromText(request);
  let sourceRef = String(plan.source_ref || "").trim();
  if (sourceRef && (!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(sourceRef) || sourceRef.includes(".."))) sourceRef = "";
  const explicitScope = /\b(?:my|our)\s+(?:website|site|domain|server|api|application|app|system|infrastructure)\b|\b(?:I|we)\s+own\s+(?:this\s+)?(?:website|site|domain|server|api|application|system)\b|\b(?:I|we)\s+have\s+(?:explicit\s+)?permission\s+to\s+(?:test|assess|scan)\b|\b(?:authorized|authorised|approved)\s+to\s+(?:test|assess|scan)\b/i.test(request);
  if (targetType === "web" && (!targetUrl || !explicitScope)) {
    return send(env, chatId, targetUrl
      ? "Jarvis identified a website security baseline test, but I need one detail before contacting it: do you own this website or have permission to test it?"
      : "Jarvis identified a website security baseline test, but no HTTPS origin URL was supplied. Send the URL and state that it is yours or you have permission to test it.");
  }
  if ((targetType === "source" || targetType === "apk") && !targetUrl) {
    return send(env, chatId, "Jarvis selected " + targetType + " analysis, but I don't see a source/archive/APK link. Paste the public download or repository link; a Git branch or commit is optional.");
  }
  const inputs = {
    target_type: targetType,
    target_url: targetUrl,
    source_ref: sourceRef,
    authorized_scope: targetType === "web" ? "true" : "false",
    request: redactBuildText(request).slice(0, 1800)
  };
  await dispatch(env, "jarvis-security-lab.yml", inputs, false);
  const desc = targetType === "local-lab" ? "a generated local training fixture" : (targetType + " target " + targetUrl);
  return send(env, chatId, "Jarvis Security Lab selected its " + targetType + " test profile and queued the assessment.\\nTarget: " + desc + "\\nFocus: " + String(plan.focus || "automatic security review").slice(0, 300) + "\\nThe workflow will produce evidence, severity counts, remediation notes and a SHA-256 report checksum. Use /status for the run and /job <run-id> for details.");
}
async function askJarvis(env, userId, prompt, task, research, timeoutMs = 26000, agentId = "telegram", jobId = "", fileIds = []) {
  if (!env.JARVIS_WORKER_URL || !env.JARVIS_TELEGRAM_SECRET) throw new Error("Jarvis Worker connection is not configured.");
  const base = String(env.JARVIS_WORKER_URL).replace(/\/$/, "");
  const r = await fetch(`${base}/api/bot/chat`, {
    method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${env.JARVIS_TELEGRAM_SECRET}` },
    body: JSON.stringify({ telegramUserId: String(userId), message: prompt.slice(0, 5000), task, webSearch: research, agentId, jobId, fileIds:Array.isArray(fileIds)?fileIds.slice(0,10):[] }),
    signal: AbortSignal.timeout(Math.max(26000,Math.min(Number(timeoutMs)||26000,260000)))
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(String(d.error || `Jarvis returned HTTP ${r.status}`).slice(0, 600));
  return String(d.answer || "Jarvis returned an empty response.");
}

function agentJobNamespace(env) {
  if (!env.JARVIS_AGENT_JOBS) throw new Error("Jarvis's durable agent-job queue is not configured. No long-running task was started.");
  return env.JARVIS_AGENT_JOBS;
}
async function queueAgentWork(env, chatId, prompt, task = "agent", research = false, agentId = "telegram", notify = true, requestedJobId = "", fileIds = []) {
  const namespace = agentJobNamespace(env);
  const id = String(requestedJobId || crypto.randomUUID()).slice(0,80);
  const client = ["web","android"].includes(String(agentId)) ? String(agentId) : "telegram";
  const queueName = client === "telegram" ? "telegram-owner-" : "client-agent-"+client+"-";
  const objectId = namespace.idFromName(queueName + String(env.TELEGRAM_OWNER_ID));
  const stub = namespace.get(objectId);
  const response = await stub.fetch("https://jarvis-agent-jobs/enqueue", {
    method:"POST",
    headers:{"content-type":"application/json"},
    body:JSON.stringify({
      id, ownerId:String(env.TELEGRAM_OWNER_ID), chatId:String(chatId),
      prompt:String(prompt||"").trim().slice(0,5000),
      task:String(task||"agent").slice(0,40),
      research:research===true, agentId:client, notify:notify===true,
      fileIds:Array.isArray(fileIds)?fileIds.map(String).slice(0,10):[]
    })
  });
  const data = await response.json().catch(()=>({}));
  if(!response.ok) throw new Error(String(data.error||"Jarvis could not enqueue the autonomous task.").slice(0,500));
  if(notify) await send(env,chatId,
    "🛠 Jarvis picked up your task.\nJob: "+id+"\nQueue position: "+String(data.position||1)+"\n\nI’ll inspect the real workspace, make changes on an isolated branch, run the relevant checks, and send the actual result here. You do not need to copy a job brief into another tool.");
  return {...data,jobId:id,agentId:client};
}
function isAgentWorkRequest(raw) {
  const prompt = String(raw || "");
  const directProjectIntent = /\b(create|build|implement|develop|fix|debug|refactor|upgrade|modify|repair|test|inspect|update)\b[\s\S]{0,120}\b(app|application|website|web\s?app|repository|repo|codebase|project|client|worker|bot|workflow|software|api|feature|script|module|backend|frontend|android|telegram|jarvis)\b/i.test(prompt);
  const indirectProjectIntent = /\b(?:do the same|same (?:thing|workflow|behavior|approach)|work on|take care of|handle|finish|complete|pick up|resume)\b/i.test(prompt)
    && /\b(?:jarvis|web\s?app|website|android(?:\s+app(?:lication)?)?|application|telegram(?:\s+(?:client|bot))?|client|project|codebase|repository|repo|worker|bot)\b/i.test(prompt);
  return directProjectIntent || indirectProjectIntent;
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
    "Modes: general, reasoning, writing, research, math, study, coding, agent, security, data, translation, summarization, planning, creative, health, legal, finance, travel, shopping, presentation.",
    "Shortcuts: /agent /code /study /math /write /think /data /translate /summarize /plan /creative /travel /shop /present /security /health /legal /finance.",
    "Conversation: /new resets Telegram chat history in Jarvis. /cancel cancels a pending build choice.",
    "",
    "Builder: /build <describe the project; include any source or download link you have>",
    "Examples: /build compile this ARM64 kernel for POCO F7 from https://sourceforge.net/projects/example/files/kernel.zip",
    "/build create a small Android app from zero",
    "/build create a Zygisk module from zero",
    "Jarvis selects the engineering brain, discovers relevant maintainer releases/CI sources across Git, GitLab and Telegram, compares versions and applies compatible changes additively.",
    "",
    "Security Lab: /securitylab <describe what to audit or test; include a source, APK or website link when relevant>",
    "It selects source review, APK review, authorized website baseline or a generated local practice lab automatically.",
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
  const raw = String(message.text || "").trim();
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
    if (!argument) return send(env, chatId, "Tell Jarvis what to build. You can include a public Git, SourceForge, Dropbox, Google Drive or direct archive link. Example: /build build a kernel for POCO F7 from https://sourceforge.net/projects/example/files/kernel.zip. For a clean project: /build create an Android app from zero.");
    return buildFromNaturalLanguage(env, fromId, chatId, argument);
  }
  if (command === "/agent") {
    if (!argument) throw new Error("Usage: /agent <describe the work>. Jarvis will inspect, edit, test and repair the project itself.");
    return queueAgentWork(env,chatId,argument,"agent",false);
  }
  if (command === "/securitylab") {
    if (!argument) return send(env, chatId, "Describe what you want tested. Examples: /securitylab audit this APK https://example.org/app.apk ; /securitylab audit my source https://example.org/project.zip ; /securitylab check my website security headers https://example.org ; /securitylab create a local security testing lab.");
    return runSecurityLabFromNaturalLanguage(env, fromId, chatId, argument);
  }
  const args = parseArgs(argument);
  if (command === "/aosp") {
    if (env.AOSP_SELF_HOSTED_ENABLED !== "true") return send(env, chatId, "A full AOSP build cannot be responsibly run on the free GitHub-hosted runner: it has 16 GB RAM and 14 GB SSD, while Google's current AOSP baseline is 64 GB RAM and 400 GB free disk. Your 12 GB/i3 PC is also below that baseline. Use university HPC / a lab x86-64 Linux server with at least 64 GB RAM and 400 GB free disk. After registering a trusted GitHub self-hosted runner with the label aosp64, an administrator can enable AOSP_SELF_HOSTED_ENABLED=true in this Gateway.");
    if (args.length < 3 || args.length > 5) throw new Error("Usage: /aosp <manifest-https-url> <branch> <lunch-target> [workspace] [goal]");
    const manifest_url = validRepo(args[0]), branch = validBranch(args[1]);
    if (!/^[A-Za-z0-9_.+-]{3,120}$/.test(args[2])) throw new Error("Invalid lunch target.");
    const workspace_name = validName(args[3] || "aosp-build");
    const goal = args[4] || "all";
    if (!/^[A-Za-z0-9_.+-]{1,80}$/.test(goal)) throw new Error("Invalid build goal.");
    await dispatch(env, "aosp-self-hosted.yml", { manifest_url, branch, lunch_target: args[2], workspace_name, build_goal: goal });
    return send(env, chatId, `AOSP job dispatched to your configured self-hosted runner. It will remain queued until that runner is online.
Manifest: ${manifest_url}
Branch: ${branch}
Lunch: ${args[2]}
Goal: ${goal}
Use /status to monitor it.`);
  }
  if (command === "/kernelrepo") {
    if (!argument) throw new Error("Usage: /kernelrepo <source link> [optional device/branch details]. You no longer need to know the defconfig.");
    return buildFromNaturalLanguage(env, fromId, chatId, "Build an ARM64 Linux kernel from this source. Discover the right device config automatically; do not guess one. " + argument);
  }
  if (command === "/zygiskrepo") {
    if (!argument) throw new Error("Usage: /zygiskrepo <source link>. A branch is optional.");
    return buildFromNaturalLanguage(env, fromId, chatId, "Build a Zygisk native module from this source. Use arm64-v8a by default. " + argument);
  }
  if (command === "/kpmrepo") {
    if (!argument) throw new Error("Usage: /kpmrepo <source link> [optional KPM project folder].");
    return buildFromNaturalLanguage(env, fromId, chatId, "Build an APatch KernelPatch KPM from this source. Discover the KPM project automatically. " + argument);
  }
  if (command === "/modulezip") {
    return buildFromNaturalLanguage(env, fromId, chatId, "Build a Magisk or KernelSU module ZIP. If no source link is present, create a clean starter module from zero. " + argument);
  }
  if (command === "/task") {
    const m = argument.match(/^(\S+)\s+([\s\S]+)$/);
    if (!m || !TASKS.has(m[1].toLowerCase())) throw new Error("Usage: /task <mode> <prompt>. Use /help to list modes.");
    if (m[1].toLowerCase() === "agent") return queueAgentWork(env,chatId,m[2],"agent",false);
    return send(env, chatId, await askJarvis(env, fromId, m[2], m[1].toLowerCase(), m[1].toLowerCase() === "research"));
  }
  if (command.startsWith("/")) {
    const key = command.slice(1);
    if (SHORTCUTS[key]) {
      if (!argument) throw new Error(`Usage: ${command} <prompt>`);
      if (SHORTCUTS[key] === "agent") return queueAgentWork(env,chatId,argument,"agent",false);
      return send(env, chatId, await askJarvis(env, fromId, argument, SHORTCUTS[key], SHORTCUTS[key] === "research"));
    }
    throw new Error("Unknown command. Send /help.");
  }
  if (isAgentWorkRequest(raw)) return queueAgentWork(env,chatId,raw,"agent",false);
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
  if (!message || !message.text) return;
  if (String(message.from?.id || "") !== String(env.TELEGRAM_OWNER_ID) || String(message.chat?.id || "") !== String(env.TELEGRAM_OWNER_ID) || message.chat?.type !== "private") return;
  try { await tg(env, "sendChatAction", { chat_id: message.chat?.id, action: "typing" }); } catch {}
  try { await handleText(env, message); }
  catch (e) {
    try { await send(env, message.chat?.id, "Request failed: " + String(e?.message || e).slice(0, 900)); }
    catch (sendError) { console.error("Telegram reply failed", String(sendError).slice(0, 200)); }
  }
}

async function reportClientAgentJob(env,job,status,result="",error="") {
  if(!["web","android"].includes(String(job?.agentId||""))||!job?.id) return false;
  if(!env.JARVIS_WORKER_URL||!env.JARVIS_TELEGRAM_SECRET) return false;
  const base=String(env.JARVIS_WORKER_URL).replace(/\/$/,"");
  const response=await fetch(base+"/api/bot/agent-job-status",{
    method:"POST",
    headers:{"content-type":"application/json",authorization:"Bearer "+env.JARVIS_TELEGRAM_SECRET},
    body:JSON.stringify({
      telegramUserId:String(job.ownerId||env.TELEGRAM_OWNER_ID||""),
      agentId:String(job.agentId),
      jobId:String(job.id),
      status,
      result:String(result||"").slice(0,24000),
      error:String(error||"").slice(0,1200)
    }),
    signal:AbortSignal.timeout(12000)
  });
  if(!response.ok) throw new Error("Could not persist Jarvis agent job status (HTTP "+response.status+").");
  return true;
}

export class JarvisAgentJobs {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
  }
  async fetch(request) {
    const url=new URL(request.url);
    if(request.method!=="POST"||url.pathname!=="/enqueue") return json({error:"Not found"},404);
    let job;
    try{job=await request.json();}catch{return json({error:"Invalid job JSON"},400);}
    if(String(job.ownerId||"")!==String(this.env.TELEGRAM_OWNER_ID)||String(job.chatId||"")!==String(this.env.TELEGRAM_OWNER_ID)) return json({error:"This private job queue is owner-only."},403);
    const agentId=["web","android"].includes(String(job.agentId))?String(job.agentId):"telegram";
    const prompt=String(job.prompt||"").trim().slice(0,5000);
    if(!prompt) return json({error:"A non-empty task description is required."},400);
    const queue=await this.ctx.storage.get("queue")||[];
    if(queue.length>=8) return json({error:"Jarvis already has eight queued Telegram jobs. Check back after one finishes."},429);
    const item={
      id:String(job.id||crypto.randomUUID()).slice(0,80),
      ownerId:String(job.ownerId),
      chatId:String(job.chatId),
      prompt,
      task:String(job.task||"agent").slice(0,40),
      research:job.research===true,
      agentId,
      notify:job.notify!==false,
      fileIds:Array.isArray(job.fileIds)?job.fileIds.map(String).slice(0,10):[],
      createdAt:Date.now()
    };
    if(queue.some(x=>x.id===item.id)||(await this.ctx.storage.get("active"))?.id===item.id) return json({jobId:item.id,duplicate:true,position:0});
    queue.push(item);
    await this.ctx.storage.put("queue",queue);
    if(await this.ctx.storage.getAlarm()===null) await this.ctx.storage.setAlarm(Date.now()+250);
    return json({jobId:item.id,position:queue.length,queued:true});
  }
  async alarm() {
    const active=await this.ctx.storage.get("active");
    if(active) {
      if(active.status==="result") {
        try {
          if(active.notify!==false) await send(this.env,active.chatId,active.reply);
          await this.ctx.storage.delete("active");
          const remaining=await this.ctx.storage.get("queue")||[];
          if(remaining.length) await this.ctx.storage.setAlarm(Date.now()+1000);
          return;
        } catch(error) {
          await this.ctx.storage.setAlarm(Date.now()+30000);
          return;
        }
      }
      const interruption="Jarvis job "+active.id+" was interrupted before a verifiable result was saved. It was not repeated automatically because repository changes may already exist. Inspect the working branch before resuming.";
      if(active.notify===false) await reportClientAgentJob(this.env,active,"failed","",interruption).catch(()=>{});
      await this.ctx.storage.put("active",{
        ...active,
        status:"result",
        reply:"⚠️ "+interruption
      });
      await this.ctx.storage.setAlarm(Date.now()+250);
      return;
    }
    const queue=await this.ctx.storage.get("queue")||[];
    if(!queue.length) return;
    const job=queue.shift();
    await this.ctx.storage.put("queue",queue);
    await this.ctx.storage.put("active",{...job,status:"running"});
    let reply;
    try {
      const answer=await askJarvis(this.env,job.ownerId,job.prompt,job.task,job.research,255000,job.agentId,job.id,job.fileIds);
      if(job.notify===false) await reportClientAgentJob(this.env,job,"completed",answer,"").catch(()=>{});
      reply="✅ Jarvis finished job "+job.id+".\n\n"+answer;
    } catch(error) {
      const detail=String(error?.message||error).slice(0,1800);
      if(job.notify===false) await reportClientAgentJob(this.env,job,"failed","",detail).catch(()=>{});
      reply="⚠️ Jarvis could not complete job "+job.id+".\n\n"+detail+"\n\nNo successful result is being claimed. Any working-branch changes should be inspected before resuming.";
    }
    await this.ctx.storage.put("active",{...job,status:"result",reply});
    await this.ctx.storage.setAlarm(Date.now()+250);
  }
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/agent/health") {
      const supplied=String(request.headers.get("authorization")||"");
      const token=supplied.startsWith("Bearer ")?supplied.slice(7):"";
      const gatewaySecret=String(env.JARVIS_AGENT_GATEWAY_SECRET||env.JARVIS_TELEGRAM_SECRET||"");
      if(!gatewaySecret||!timingSafeEqual(token,gatewaySecret)) return json({error:"Unauthorized agent gateway request."},401);
      if(String(request.headers.get("x-jarvis-owner-id")||"")!==String(env.TELEGRAM_OWNER_ID||"")) return json({error:"Owner identity mismatch."},403);
      return json({ok:true,service:"jarvis-telegram-gateway",queueAvailable:!!env.JARVIS_AGENT_JOBS});
    }
    if (request.method === "POST" && url.pathname === "/agent/enqueue") {
      const supplied=String(request.headers.get("authorization")||"");
      const token=supplied.startsWith("Bearer ")?supplied.slice(7):"";
      const gatewaySecret=String(env.JARVIS_AGENT_GATEWAY_SECRET||env.JARVIS_TELEGRAM_SECRET||"");
      if(!gatewaySecret||!timingSafeEqual(token,gatewaySecret)) return json({error:"Unauthorized agent gateway request."},401);
      const body=await request.json().catch(()=>({}));
      if(String(body.ownerId||"")!==String(env.TELEGRAM_OWNER_ID)) return json({error:"Owner identity mismatch."},403);
      const agentId=String(body.agentId||"");
      if(!["web","android"].includes(agentId)) return json({error:"Agent ID must be web or android."},400);
      if(!body.jobId||!/^[-a-f0-9]{36}$/i.test(String(body.jobId))) return json({error:"A valid job ID is required."},400);
      try {
        const result=await queueAgentWork(env,env.TELEGRAM_OWNER_ID,String(body.prompt||""),String(body.task||"agent"),body.research===true,agentId,false,String(body.jobId),Array.isArray(body.fileIds)?body.fileIds:[]);
        return json({queued:true,jobId:result.jobId,agentId,position:result.position||1},202);
      } catch(error) { return json({error:String(error?.message||error).slice(0,700)},503); }
    }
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

export { handleText, handleCallbackQuery, processUpdate, parseArgs, validRepo, validBranch, configName, timingSafeEqual };
