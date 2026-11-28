import test from 'node:test';
import assert from 'node:assert/strict';
import gateway, { parseArgs, validRepo, validBranch, configName, timingSafeEqual, handleText, handleCallbackQuery, managerIntegrationCapabilities, validateManagerFeatureRequest, relevantUpload } from './cloudflare-gateway/worker.js';

test('manager helper capability map distinguishes KSU, boot-image and KPM paths', () => {
  assert.equal(managerIntegrationCapabilities('kernelsu-next').kind, 'ksu-kernel-driver');
  assert.equal(managerIntegrationCapabilities('kernelsu').kind, 'ksu-kernel-driver');
  assert.equal(managerIntegrationCapabilities('finasu').susfs, 'required');
  assert.equal(managerIntegrationCapabilities('kowsu').susfs, 'incompatible');
  assert.equal(managerIntegrationCapabilities('apatch').kind, 'boot-image-manager');
  assert.equal(managerIntegrationCapabilities('magisk').kind, 'boot-image-manager');
  assert.equal(managerIntegrationCapabilities('kernelpatch').kind, 'kpm-engine');
  assert.equal(managerIntegrationCapabilities('custom').kind, 'custom-kernel-integration');
});

test('Telegram preflight blocks unsupported SUSFS manager combinations before dispatch', () => {
  for (const manager of ['kowsu','apatch','magisk','kernelpatch','none']) {
    assert.throws(() => validateManagerFeatureRequest(manager,true,'','latest','auto'), /SUSFS cannot be combined/);
  }
  assert.throws(() => validateManagerFeatureRequest('custom',false,'','latest','auto'), /Custom manager integration needs/);
  assert.throws(() => validateManagerFeatureRequest('kernelsu',false,'','ci-latest','auto'), /specific to KernelSU Next/);
  assert.throws(() => validateManagerFeatureRequest('kernelsu',false,'','latest','spoofed'), /specific to KernelSU Next/);
  assert.throws(() => validateManagerFeatureRequest('finasu',false,'','latest','auto'), /requires SUSFS/);
  assert.equal(validateManagerFeatureRequest('kernelsu-next',true,'','ci-latest','spoofed').id,'kernelsu-next');
  assert.equal(validateManagerFeatureRequest('finasu',true,'','latest','auto').id,'finasu');
});

test('an unrelated saved archive is not selected for a request to create a local security lab', () => {
  const files=[{id:'old',filename:'old-kernel-backup.zip',mime_type:'application/zip',created_at:'2026-11-28'}];
  assert.equal(relevantUpload(files,'/securitylab create a local lab'),null);
});

test('a saved artifact is selected when its name positively matches the build goal', () => {
  const files=[
    {id:'other',filename:'photos-backup.zip',mime_type:'application/zip'},
    {id:'kernel',filename:'onyx-kernel-source.zip',mime_type:'application/zip'}
  ];
  assert.equal(relevantUpload(files,'/build inspect the onyx kernel source').id,'kernel');
});

test('an explicit reference can select the one saved upload even without a filename match', () => {
  const files=[{id:'latest',filename:'artifact.zip',mime_type:'application/zip'}];
  assert.equal(relevantUpload(files,'/securitylab audit my latest upload').id,'latest');
});

test('a planner-selected upload ID cannot override an unrelated goal', () => {
  const files=[{id:'old',filename:'old-kernel-backup.zip',mime_type:'application/zip'}];
  assert.equal(relevantUpload(files,'/securitylab create a local lab','old'),null);
});

test('argument parser preserves quoted workspace names', () => {
  assert.deepEqual(parseArgs('https://github.com/a/b.git main arch/arm64/configs/foo_defconfig "poco f7"'), [
    'https://github.com/a/b.git', 'main', 'arch/arm64/configs/foo_defconfig', 'poco f7'
  ]);
});
test('validates repository URLs, branches and defconfigs', () => {
  assert.equal(validRepo('https://github.com/example/kernel.git'), 'https://github.com/example/kernel.git');
  assert.throws(() => validRepo('https://user:pass@github.com/a/b.git'));
  assert.throws(() => validRepo('http://github.com/a/b'));
  assert.equal(validBranch('lineage-22.2'), 'lineage-22.2');
  assert.throws(() => validBranch('../main'));
  assert.equal(configName('vendor/device_defconfig'), 'vendor/device_defconfig');
  assert.throws(() => configName('../bad_defconfig'));
});
test('timing-safe webhook secret equality', () => {
  assert.equal(timingSafeEqual('secret-token', 'secret-token'), true);
  assert.equal(timingSafeEqual('secret-token', 'secret-wrong'), false);
  assert.equal(timingSafeEqual('', ''), false);
});
test('owner-only guard ignores other Telegram users', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => { calls.push(String(url)); return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } }); };
  try {
    await handleText({ TELEGRAM_BOT_TOKEN: 'x', TELEGRAM_OWNER_ID: '123', JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'secret' }, {
      from: { id: 999 }, chat: { id: 999, type: 'private' }, text: 'hello'
    });
    assert.equal(calls.length, 0);
  } finally { globalThis.fetch = original; }
});
test('natural-language kernel build routes through Jarvis and the universal multi-source workflow', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('/api/bot/chat')) {
      return new Response(JSON.stringify({ answer: '{"task":"kernel","source_ref":"","device":"onyx","target":"","kernel_version":"6.12"}' }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    if (String(url).includes('/dispatches')) return new Response(null, { status: 204 });
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const env = {
    TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123',
    JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'shared',
    GITHUB_TOKEN: 'ghp_test', GITHUB_OWNER: 'owner',
    GITHUB_REPO: 'https://github.com/owner/builder.git', GITHUB_REF: '\tmain'
  };
  try {
    await handleText(env, { from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/build build a kernel for POCO F7 from https://sourceforge.net/projects/example/files/kernel.zip?token=private-signed-token password=hunter2' });
    const dispatch = calls.find(c => c.url.includes('/dispatches'));
    assert.ok(dispatch);
    assert.match(dispatch.url, /jarvis-universal-builder\.yml\/dispatches$/);
    const body = JSON.parse(dispatch.options.body);
    assert.equal(body.ref, 'main');
    assert.equal(body.inputs.task, 'kernel');
    assert.equal(body.inputs.source_mode, 'source');
    assert.equal(body.inputs.source_url, 'https://sourceforge.net/projects/example/files/kernel.zip?token=private-signed-token');
    assert.ok(!body.inputs.project_brief.includes('private-signed-token'));
    assert.ok(!body.inputs.project_brief.includes('hunter2'));
    const plannerCall = calls.find(c => c.url.includes('/api/bot/chat'));
    assert.ok(!plannerCall.options.body.includes('private-signed-token'));
    assert.ok(!plannerCall.options.body.includes('hunter2'));
    assert.equal(body.inputs.source_ref, '');
    assert.equal(body.inputs.device, 'onyx');
    assert.equal(body.inputs.target, '');
    assert.equal(body.inputs.mode, 'auto');
    assert.equal(body.inputs.kernel_version, '6.12');
    assert.equal('request_id' in body.inputs, false);
    assert.ok(calls.some(c => c.url.includes('/sendMessage')));
  } finally { globalThis.fetch = original; }
});
test('KernelSU Next uses the Spoofed unattended default and dispatches with SUSFS helpers', async () => {
  const original=globalThis.fetch;
  const calls=[];
  globalThis.fetch=async(url,options={})=>{
    calls.push({url:String(url),options});
    if(String(url).includes("/api/bot/chat")) {
      return new Response(JSON.stringify({answer:JSON.stringify({
        task:"kernel",source_url:"https://sourceforge.net/projects/example/files/kernel.zip?token=signed",
        source_ref:"",device:"onyx",target:"",kernel_version:"6.6.144",
        root_manager:"kernelsu-next",root_manager_url:"",root_manager_ref:"",
        root_manager_mode:"ci-latest",root_manager_variant:"",
        susfs_requested:true,susfs_version:"2.4.0",susfs_userspace_version:"1.5.2",
        susfs_android_version:"android15"
      })}),{status:200,headers:{"content-type":"application/json"}});
    }
    if(String(url).includes("/dispatches")) return new Response(null,{status:204});
    return new Response(JSON.stringify({ok:true,result:{}}),{status:200,headers:{"content-type":"application/json"}});
  };
  const env={
    TELEGRAM_BOT_TOKEN:"123:abc",TELEGRAM_OWNER_ID:"123",
    JARVIS_WORKER_URL:"https://jarvis.example",JARVIS_TELEGRAM_SECRET:"shared",
    GITHUB_TOKEN:"ghp_test",GITHUB_OWNER:"owner",GITHUB_REPO:"builder",GITHUB_REF:"main"
  };
  try {
    await handleText(env,{
      from:{id:123},chat:{id:123,type:"private"},
      text:"/build build a 6.6.144 kernel for onyx from https://sourceforge.net/projects/example/files/kernel.zip?token=signed with the latest KernelSU Next and SUSFS 2.4.0"
    });
    const dispatch=calls.find(x=>x.url.includes("/dispatches"));
    assert.ok(dispatch,"KernelSU Next should dispatch without a variant follow-up");
    const payload=JSON.parse(dispatch.options.body);
    assert.equal(payload.inputs.root_manager,"kernelsu-next");
    assert.equal(payload.inputs.root_manager_mode,"ci-latest");
    assert.equal(payload.inputs.root_manager_variant,"spoofed");
    assert.equal(payload.inputs.susfs_requested,"true");
    assert.equal(payload.inputs.susfs_version,"2.4.0");
    assert.equal(payload.inputs.susfs_userspace_version,"1.5.2");
    assert.equal(payload.inputs.susfs_android_version,"android15");
    const advanced=JSON.parse(payload.inputs.advanced_options_json);
    assert.equal(advanced.manager.implementation,"kernelsu-next");
    assert.equal(advanced.manager.variant,"spoofed");
    assert.equal(advanced.susfs.enabled,true);
    assert.equal(advanced.susfs.kernel_version,"2.4.0");
    assert.equal(advanced.susfs.userspace_version,"1.5.2");
    assert.equal(payload.inputs.source_url,"https://sourceforge.net/projects/example/files/kernel.zip?token=signed");
    assert.ok(!payload.inputs.project_brief.includes("token=signed"));
    const messages=calls.filter(x=>x.url.includes("/sendMessage"));
    assert.ok(messages.length>0,"the bot should confirm the accepted dispatch");
    assert.ok(messages.every(x=>!JSON.parse(x.options.body).text.includes("Which one should Jarvis sync")));
  } finally {
    globalThis.fetch=original;
  }
});

test('from-zero Android app build generates source files through the app builder brain', async () => {
  const original = globalThis.fetch;
  const calls = [];
  let aiCalls = 0;
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('/api/bot/chat')) {
      aiCalls += 1;
      const answer = aiCalls === 1
        ? '{"task":"android-app","source_ref":"","device":"","target":"","kernel_version":"6.12"}'
        : JSON.stringify({ files: [
            { path: 'settings.gradle.kts', content: 'rootProject.name = "GeneratedApp"\ninclude(":app")\n' },
            { path: 'app/build.gradle.kts', content: 'plugins { id("com.android.application") }\nandroid { namespace = "dev.test"; compileSdk = 36; defaultConfig { applicationId = "dev.test"; minSdk = 23; targetSdk = 35; versionCode = 1; versionName = "1.0.0" } }\n' },
            { path: 'app/src/main/AndroidManifest.xml', content: '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application android:label="Generated"><activity android:name=".MainActivity" android:exported="true"><intent-filter><action android:name="android.intent.action.MAIN"/><category android:name="android.intent.category.LAUNCHER"/></intent-filter></activity></application></manifest>\n' }
          ], summary: 'Minimal generated Android app project.' });
      return new Response(JSON.stringify({ answer }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    if (String(url).includes('/dispatches')) return new Response(null, { status: 204 });
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const env = {
    TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123',
    JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'shared',
    GITHUB_TOKEN: 'ghp_test', GITHUB_OWNER: 'owner', GITHUB_REPO: 'builder', GITHUB_REF: 'main'
  };
  try {
    await handleText(env, { from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/build create a small Android app from zero' });
    const dispatch = calls.find(c => c.url.includes('/dispatches'));
    const body = JSON.parse(dispatch.options.body);
    assert.equal(body.inputs.task, 'android-app');
    assert.equal(body.inputs.source_mode, 'generated');
    assert.equal(body.inputs.source_url, '');
    assert.equal(body.inputs.source_ref, '');
    const generated = JSON.parse(body.inputs.generated_files_json);
    assert.equal(generated.files.length, 3);
    assert.equal(generated.summary, 'Minimal generated Android app project.');
    assert.equal(aiCalls, 2);
  } finally { globalThis.fetch = original; }
});
test('Security Lab chooses a local training profile automatically and dispatches its workflow', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('/api/bot/chat')) {
      return new Response(JSON.stringify({ answer: '{"target_type":"local-lab","source_ref":"","focus":"validate the static scanner","authorized_scope":false}' }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    if (String(url).includes('/dispatches')) return new Response(null, { status: 204 });
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const env = {
    TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123',
    JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'shared',
    GITHUB_TOKEN: 'ghp_test', GITHUB_OWNER: 'owner', GITHUB_REPO: 'builder', GITHUB_REF: 'main'
  };
  try {
    await handleText(env, { from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/securitylab create a local security lab to test the scanner' });
    const dispatch = calls.find(c => c.url.includes('/dispatches'));
    assert.ok(dispatch);
    assert.match(dispatch.url, /jarvis-security-lab\.yml\/dispatches$/);
    const body = JSON.parse(dispatch.options.body);
    assert.equal(body.inputs.target_type, 'local-lab');
    assert.equal(body.inputs.target_url, '');
    assert.equal(body.inputs.authorized_scope, 'false');
  } finally { globalThis.fetch = original; }
});
test('Security Lab asks one scope question before contacting an unconfirmed website', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('/api/bot/chat')) {
      return new Response(JSON.stringify({ answer: '{"target_type":"web","source_ref":"","focus":"security headers","authorized_scope":false}' }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    if (String(url).includes('/dispatches')) return new Response(null, { status: 204 });
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const env = {
    TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123',
    JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'shared',
    GITHUB_TOKEN: 'ghp_test', GITHUB_OWNER: 'owner', GITHUB_REPO: 'builder', GITHUB_REF: 'main'
  };
  try {
    await handleText(env, { from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/securitylab check security headers https://example.org' });
    assert.equal(calls.some(c => c.url.includes('/dispatches')), false);
    assert.ok(calls.some(c => c.url.includes('/sendMessage')));
  } finally { globalThis.fetch = original; }
});
test('general AI shortcut routes to existing Jarvis Worker API', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('/api/bot/chat')) return new Response(JSON.stringify({ answer: 'Jarvis says hello.' }), { status: 200, headers: { 'content-type': 'application/json' } });
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  try {
    await handleText({ TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123', JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'shared' }, {
      from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/task coding Fix this compiler error'
    });
    const chat = calls.find(c => c.url.includes('/api/bot/chat'));
    assert.ok(chat);
    assert.equal(JSON.parse(chat.options.body).task, 'coding');
    assert.ok(calls.some(c => c.url.includes('/sendMessage')));
  } finally { globalThis.fetch = original; }
});
test('AOSP fails closed unless a suitable self-hosted runner is explicitly enabled', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const target = String(url);
    calls.push({ url: target, options });
    if (target.includes('/api/bot/chat')) {
      return new Response(JSON.stringify({ answer: JSON.stringify({
        task: 'aosp',
        source_url: 'https://github.com/LineageOS/android',
        source_ref: 'lineage-22.2',
        device: 'onyx',
        target: 'aosp_onyx-userdebug'
      }) }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  try {
    await handleText({
      TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123',
      JARVIS_WORKER_URL: 'https://jarvis.example', JARVIS_TELEGRAM_SECRET: 'shared'
    }, {
      from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/aosp https://github.com/LineageOS/android.git lineage-22.2 aosp_onyx-userdebug'
    });
    assert.equal(calls.some(x => x.url.includes('/dispatches')), false);
    assert.ok(calls.some(x => x.url.includes('/sendMessage')));
    const reply = calls.find(x => x.url.includes('/sendMessage'));
    assert.match(JSON.parse(reply.options.body).text, /dedicated.*runner.*not enabled/i);
  } finally { globalThis.fetch = original; }
});
test('webhook rejects a missing or incorrect secret before scheduling work', async () => {
  let scheduled = false;
  const request = new Request('https://gateway.example/telegram', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ update_id: 1 }) });
  const response = await gateway.fetch(request, { TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_WEBHOOK_SECRET: 'correct', TELEGRAM_OWNER_ID: '123' }, { waitUntil() { scheduled = true; } });
  assert.equal(response.status, 401);
  assert.equal(scheduled, false);
});
test('webhook returns quickly and schedules authenticated Telegram processing', async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push(String(url));
    return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  let task;
  const req = new Request('https://gateway.example/telegram', {
    method: 'POST', headers: { 'content-type': 'application/json', 'x-telegram-bot-api-secret-token': 'secret' },
    body: JSON.stringify({ message: { from: { id: 999 }, chat: { id: 999, type: 'private' }, text: 'ignore me' } })
  });
  try {
    const res = await gateway.fetch(req, { TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_WEBHOOK_SECRET: 'secret', TELEGRAM_OWNER_ID: '123' }, { waitUntil(p) { task = p; } });
    assert.equal(res.status, 200);
    await task;
    assert.equal(calls.length, 0);
  } finally { globalThis.fetch = original; }
});
