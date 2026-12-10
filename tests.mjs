import test from 'node:test';
import assert from 'node:assert/strict';
import gateway, { parseArgs, validRepo, validBranch, configName, timingSafeEqual, handleText, handleCallbackQuery, JarvisAgentJobs } from './cloudflare-gateway/worker.js';
import jarvisAppWorker, { __test as jarvisAppTest } from './cloudflare-gateway/jarvis-app-worker.mjs';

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
test('natural Jarvis project implementation requests route to the durable agent', () => {
  assert.equal(jarvisAppTest.isJarvisProjectWorkRequest('Rebuild Jarvis Assistant'), true);
  assert.equal(jarvisAppTest.resolveJarvisExecutionTask('general', 'general', 'Rebuild Jarvis Assistant'), 'agent');
  assert.equal(jarvisAppTest.resolveJarvisExecutionTask('coding', 'coding', 'Fix my Jarvis web app'), 'agent');
  assert.equal(jarvisAppTest.resolveJarvisExecutionTask('general', 'appbuilder', 'Build an Android app'), 'appbuilder');
  assert.equal(jarvisAppTest.resolveJarvisExecutionTask('general', 'general', 'Explain Java recursion with an example'), 'general');
});
test('timing-safe webhook secret equality', () => {
  assert.equal(timingSafeEqual('secret-token', 'secret-token'), true);
  assert.equal(timingSafeEqual('secret-token', 'secret-wrong'), false);
  assert.equal(timingSafeEqual('', ''), false);
});
test('agent gateway health verifies shared bearer secret and owner without enqueueing work', async () => {
  const request=(secret,owner)=>gateway.fetch(new Request('https://gateway.example/agent/health',{
    method:'GET',
    headers:{...(secret?{authorization:'Bearer '+secret}:{}),...(owner?{'x-jarvis-owner-id':owner}:{})}
  }),{
    JARVIS_TELEGRAM_SECRET:'shared-secret',
    TELEGRAM_OWNER_ID:'123',
    JARVIS_AGENT_JOBS:{}
  });
  assert.equal((await request('wrong','123')).status,401);
  assert.equal((await request('shared-secret','999')).status,403);
  const response=await request('shared-secret','123');
  assert.equal(response.status,200);
  assert.deepEqual(await response.json(),{ok:true,service:'jarvis-telegram-gateway',queueAvailable:true});
});
test('agent gateway HTTP diagnostics explain non-JSON failures and redact bearer secrets', () => {
  const response=new Response('<html><body>Not Found</body></html>',{
    status:404,headers:{'content-type':'text/html; charset=utf-8'}
  });
  const message=jarvisAppTest.agentGatewayFailureMessage(
    response,
    '<html><body>Not Found</body></html> Bearer shared-secret',
    'shared-secret',
    'https://jarvis-telegram-gateway.biplopbeee.workers.dev'
  );
  assert.match(message,/HTTP 404/);
  assert.match(message,/jarvis-telegram-gateway\.biplopbeee\.workers\.dev/);
  assert.match(message,/route was not found/i);
  assert.doesNotMatch(message,/shared-secret/);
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
test('KernelSU Next CI variant prompt saves and resumes the original kernel build', async () => {
  const original=globalThis.fetch;
  const calls=[];
  let saved=null;
  const database={
    prepare(sql){
      return {
        bind(...values){
          return {
            run:async()=>{
              if(sql.startsWith("INSERT INTO gateway_pending_builds")) {
                saved={owner_id:values[0],request_id:values[1],request_text:values[2],plan_json:values[3],created_at:values[4],expires_at:values[5]};
              } else if(sql.startsWith("DELETE FROM gateway_pending_builds")) {
                saved=null;
              }
              return {success:true};
            },
            first:async()=>saved
          };
        }
      };
    }
  };
  globalThis.fetch=async(url,options={})=>{
    calls.push({url:String(url),options});
    if(String(url).includes("/api/bot/chat")) {
      return new Response(JSON.stringify({answer:JSON.stringify({
        task:"kernel",source_url:"https://sourceforge.net/projects/example/files/kernel.zip?token=signed",
        source_ref:"",device:"onyx",target:"",kernel_version:"6.6.144",
        root_manager:"kernelsu-next",root_manager_url:"",root_manager_ref:"",
        root_manager_mode:"ci-latest",root_manager_variant:"",
        susfs_requested:true,susfs_version:"2.4.0",susfs_android_version:"android15"
      })}),{status:200,headers:{"content-type":"application/json"}});
    }
    if(String(url).includes("/dispatches")) return new Response(null,{status:204});
    return new Response(JSON.stringify({ok:true,result:{}}),{status:200,headers:{"content-type":"application/json"}});
  };
  const env={
    TELEGRAM_BOT_TOKEN:"123:abc",TELEGRAM_OWNER_ID:"123",
    JARVIS_WORKER_URL:"https://jarvis.example",JARVIS_TELEGRAM_SECRET:"shared",
    GITHUB_TOKEN:"ghp_test",GITHUB_OWNER:"owner",GITHUB_REPO:"builder",GITHUB_REF:"main",
    BUILDER_STATE:database
  };
  try {
    await handleText(env,{
      from:{id:123},chat:{id:123,type:"private"},
      text:"/build build a 6.6.144 kernel for onyx from https://sourceforge.net/projects/example/files/kernel.zip?token=signed with KernelSU Next and SUSFS 2.4.0"
    });
    assert.ok(saved,"pending build choice should be saved");
    assert.ok(!saved.request_text.includes("token=signed"),"stored visible request must redact signed query");
    assert.ok(saved.plan_json.includes("token=signed"),"the exact source URL should remain in the private structured plan");
    assert.equal(calls.some(x=>x.url.includes("/dispatches")),false,"no build should dispatch before the user chooses a variant");
    const prompt=calls.find(x=>x.url.includes("/sendMessage"));
    const message=JSON.parse(prompt.options.body);
    assert.equal(message.reply_markup.inline_keyboard[0][0].callback_data,"jarvis_rootmgr:spoofed");
    assert.equal(message.reply_markup.inline_keyboard[0][1].callback_data,"jarvis_rootmgr:normal");

    await handleCallbackQuery(env,{
      id:"callback-1",from:{id:123},data:"jarvis_rootmgr:spoofed",
      message:{chat:{id:123,type:"private"}}
    });
    assert.equal(saved,null,"pending choice should be cleared after selection");
    const dispatch=calls.find(x=>x.url.includes("/dispatches"));
    assert.ok(dispatch,"selected build should continue and dispatch");
    const payload=JSON.parse(dispatch.options.body);
    assert.equal(payload.inputs.root_manager,"kernelsu-next");
    assert.equal(payload.inputs.root_manager_mode,"ci-latest");
    assert.equal(payload.inputs.root_manager_variant,"spoofed");
    assert.equal(payload.inputs.susfs_version,"2.4.0");
    assert.equal(payload.inputs.source_url,"https://sourceforge.net/projects/example/files/kernel.zip?token=signed");
    assert.ok(!payload.inputs.project_brief.includes("token=signed"));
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
  globalThis.fetch = async (url, options = {}) => { calls.push(String(url)); return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200, headers: { 'content-type': 'application/json' } }); };
  try {
    await handleText({ TELEGRAM_BOT_TOKEN: '123:abc', TELEGRAM_OWNER_ID: '123' }, {
      from: { id: 123 }, chat: { id: 123, type: 'private' }, text: '/aosp https://github.com/LineageOS/android.git lineage-22.2 aosp_onyx-userdebug'
    });
    assert.equal(calls.some(x => x.includes('/dispatches')), false);
    assert.ok(calls.some(x => x.includes('/sendMessage')));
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


test('Jarvis agent command durably queues project work without asking for a copied job brief', async () => {
  const original = globalThis.fetch;
  const calls = [];
  let enqueued = null;
  const namespace = {
    idFromName(name) { return { name }; },
    get(id) {
      assert.equal(id.name, 'telegram-owner-123');
      return {
        async fetch(url, options) {
          enqueued = { url:String(url), body:JSON.parse(options.body) };
          return Response.json({ queued:true, position:1, jobId:enqueued.body.id });
        }
      };
    }
  };
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url:String(url), options });
    return Response.json({ ok:true, result:{} });
  };
  try {
    await handleText({
      TELEGRAM_BOT_TOKEN:'123:abc',
      TELEGRAM_OWNER_ID:'123',
      JARVIS_AGENT_JOBS:namespace
    }, {
      from:{id:123},
      chat:{id:123,type:'private'},
      text:'/agent inspect this repository, fix the real failure and rerun its tests'
    });
    assert.ok(enqueued);
    assert.equal(enqueued.body.task,'agent');
    assert.match(enqueued.body.prompt,/fix the real failure/);
    assert.ok(calls.some(x=>x.url.includes('/sendMessage')));
    assert.equal(calls.some(x=>x.url.includes('/api/bot/chat')),false,
      'the webhook must enqueue durable work rather than run the long model call inside waitUntil');
  } finally { globalThis.fetch = original; }
});
test('Jarvis durable agent queue persists a job, runs it and delivers its actual result', async () => {
  const original = globalThis.fetch;
  const store = new Map();
  let alarmAt = null;
  const storage = {
    async get(key) { return store.get(key); },
    async put(key,value) { store.set(key,value); },
    async delete(key) { store.delete(key); },
    async getAlarm() { return alarmAt; },
    async setAlarm(value) { alarmAt=value; }
  };
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({url:String(url),options});
    if(String(url).includes('/api/bot/chat')) {
      return Response.json({answer:'Inspected source, fixed the bug and all checks passed.'});
    }
    return Response.json({ok:true,result:{}});
  };
  try {
    const jobs = new JarvisAgentJobs({storage},{
      TELEGRAM_BOT_TOKEN:'123:abc',
      TELEGRAM_OWNER_ID:'123',
      JARVIS_WORKER_URL:'https://jarvis.example',
      JARVIS_TELEGRAM_SECRET:'shared'
    });
    const accepted = await jobs.fetch(new Request('https://jobs.example/enqueue',{
      method:'POST',
      headers:{'content-type':'application/json'},
      body:JSON.stringify({id:'agent-job-1',ownerId:'123',chatId:'123',prompt:'Fix my app and test it',task:'agent'})
    }));
    assert.equal(accepted.status,200);
    assert.equal((await accepted.json()).position,1);
    assert.equal((await storage.get('queue')).length,1);
    await jobs.alarm();
    assert.equal((await storage.get('active')).status,'result');
    assert.ok(calls.some(x=>x.url.includes('/api/bot/chat')));
    assert.equal(alarmAt !== null,true);
    await jobs.alarm();
    assert.equal(await storage.get('active'),undefined);
    const delivery=calls.find(x=>x.url.includes('/sendMessage'));
    assert.ok(delivery);
    assert.match(JSON.parse(delivery.options.body).text,/all checks passed/);
  } finally { globalThis.fetch = original; }
});



test('Telegram routes indirect Jarvis project continuation requests into the durable agent queue', async () => {
  const original = globalThis.fetch;
  const prompts = [
    'do the same for my AI Jarvis web app',
    'work on my Android application and make the same changes',
    'take care of the Telegram client the same way'
  ];
  try {
    for (const prompt of prompts) {
      const calls = [];
      let enqueued = null;
      const namespace = {
        idFromName(name) { return { name }; },
        get(id) {
          assert.equal(id.name, 'telegram-owner-123');
          return {
            async fetch(url, options) {
              enqueued = { url:String(url), body:JSON.parse(options.body) };
              return Response.json({ queued:true, position:1, jobId:enqueued.body.id });
            }
          };
        }
      };
      globalThis.fetch = async (url, options = {}) => {
        calls.push({ url:String(url), options });
        return Response.json({ ok:true, result:{} });
      };
      await handleText({
        TELEGRAM_BOT_TOKEN:'123:abc',
        TELEGRAM_OWNER_ID:'123',
        JARVIS_AGENT_JOBS:namespace
      }, {
        from:{id:123},
        chat:{id:123,type:'private'},
        text:prompt
      });
      assert.ok(enqueued, 'Expected durable agent queue for: ' + prompt);
      assert.equal(enqueued.body.task, 'agent');
      assert.equal(enqueued.body.prompt, prompt);
      assert.ok(calls.some(x=>x.url.includes('/sendMessage')));
      assert.equal(calls.some(x=>x.url.includes('/api/bot/chat')), false,
        'Indirect project work must be queued instead of answered as generic chat');
    }
  } finally {
    globalThis.fetch = original;
  }
});


test('Web and Android autonomous agents receive separate durable queues', async () => {
  const calls=[];
  const queueNames=[];
  const namespace={
    idFromName(name){queueNames.push(name);return {name}},
    get(id){return {async fetch(url,options){
      calls.push({url:String(url),body:JSON.parse(options.body),queue:id.name});
      return Response.json({queued:true,position:1,jobId:JSON.parse(options.body).id});
    }}}
  };
  const env={
    TELEGRAM_OWNER_ID:'123',
    JARVIS_TELEGRAM_SECRET:'gateway-secret',
    JARVIS_AGENT_JOBS:namespace
  };
  for (const agentId of ['web','android']) {
    const response=await gateway.fetch(new Request('https://gateway.example/agent/enqueue',{
      method:'POST',
      headers:{authorization:'Bearer gateway-secret','content-type':'application/json'},
      body:JSON.stringify({
        ownerId:'123',agentId,jobId:'11111111-2222-4333-8444-'+(agentId==='web'?'555555555555':'666666666666'),
        prompt:'Inspect, edit, run the project tests and repair failures',
        task:'agent',fileIds:['source-file-1']
      })
    }),env,{});
    assert.equal(response.status,202);
    const body=await response.json();
    assert.equal(body.agentId,agentId);
    assert.equal(body.queued,true);
  }
  assert.deepEqual(queueNames,['client-agent-web-123','client-agent-android-123']);
  assert.equal(calls.length,2);
  assert.equal(calls[0].body.agentId,'web');
  assert.equal(calls[1].body.agentId,'android');
  assert.equal(calls[0].body.notify,false);
  assert.equal(calls[1].body.notify,false);
  assert.notEqual(calls[0].queue,calls[1].queue);
});

test('Android durable agent job runs in its own context, forwards attachments and does not send a Telegram reply', async () => {
  const original=globalThis.fetch;
  const store=new Map();
  let alarmAt=null;
  const storage={
    async get(key){return store.get(key)},
    async put(key,value){store.set(key,value)},
    async delete(key){store.delete(key)},
    async getAlarm(){return alarmAt},
    async setAlarm(value){alarmAt=value}
  };
  const calls=[];
  globalThis.fetch=async(url,options={})=>{
    calls.push({url:String(url),options});
    if(String(url).includes('/api/bot/chat')) return Response.json({answer:'Android agent build completed and tests passed.'});
    return Response.json({ok:true});
  };
  try {
    const jobs=new JarvisAgentJobs({storage},{
      TELEGRAM_BOT_TOKEN:'123:abc',TELEGRAM_OWNER_ID:'123',
      JARVIS_WORKER_URL:'https://jarvis.example',JARVIS_TELEGRAM_SECRET:'shared'
    });
    const accepted=await jobs.fetch(new Request('https://jobs.example/enqueue',{
      method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({
        id:'22222222-2222-4333-8444-555555555555',ownerId:'123',chatId:'123',
        prompt:'Build the Android app, run tests and fix any failures',task:'agent',
        agentId:'android',notify:false,fileIds:['apk-source-1']
      })
    }));
    assert.equal(accepted.status,200);
    assert.equal((await accepted.json()).position,1);
    await jobs.alarm();
    const invocation=calls.find(x=>x.url.includes('/api/bot/chat'));
    assert.ok(invocation);
    const payload=JSON.parse(invocation.options.body);
    assert.equal(payload.agentId,'android');
    assert.equal(payload.jobId,'22222222-2222-4333-8444-555555555555');
    assert.deepEqual(payload.fileIds,['apk-source-1']);
    await jobs.alarm();
    assert.equal(await storage.get('active'),undefined);
    const statusCall=calls.find(x=>x.url.includes('/api/bot/agent-job-status'));
    assert.ok(statusCall,'completed Android jobs must persist status in shared Jarvis records');
    const statusPayload=JSON.parse(statusCall.options.body);
    assert.equal(statusPayload.agentId,'android');
    assert.equal(statusPayload.status,'completed');
    assert.match(statusPayload.result,/tests passed/);
    assert.equal(calls.some(x=>x.url.includes('/sendMessage')),false);
  } finally {globalThis.fetch=original}
});


test('Gemini 4 Hydrogen stays available but is not falsely labelled as a verified Free Developer API model', () => {
  assert.equal(
    jarvisAppTest.CURATED_DIRECT_FREE_MODELS.google.includes('gemini-4-hydrogen'),
    false,
    'Hydrogen must not inherit a zero-price entitlement from the Google provider as a whole'
  );
  const googleProvider = jarvisAppTest.FREE_PROVIDER_CATALOG.find(item => item.id === 'google');
  assert.ok(googleProvider);
  assert.match(googleProvider.summary, /Gemini 4 Hydrogen remains discoverable and manually selectable/i);
  assert.match(googleProvider.summary, /excluded from automatic Free routing/i);
  assert.match(googleProvider.caution, /pricing.*do not publish a Free-tier price for Gemini 4 Hydrogen/i);
});

test('Free everyday chat prioritizes direct Google Gemini 4 Hydrogen and keeps paid aggregator routes separate', async () => {
  const hydrogenDirect = {
    id:'direct::google::gemini-4-hydrogen', name:'Gemini 4 Hydrogen · direct Google Free API',
    routeType:'direct', directProvider:'google', directFreeVerified:true,
    free:true, manualOnly:false, pricingUnknown:false, promptPrice:0, completionPrice:0,
    intelligenceRank:19, rank:19, supportsTools:true, supportsReasoning:true,
    modalities:['text','image','audio','video'], context:1048576
  };
  const geminiFlash = {
    id:'direct::google::gemini-3.8-flash', name:'Gemini 3.8 Flash · direct Google Free API',
    routeType:'direct', directProvider:'google', directFreeVerified:true,
    free:true, manualOnly:false, promptPrice:0, completionPrice:0,
    intelligenceRank:58, rank:58, supportsTools:true, supportsReasoning:true,
    modalities:['text','image','audio','video'], context:1000000
  };
  const flashLite = {
    id:'direct::google::gemini-3.5-flash-lite', name:'Gemini 3.5 Flash-Lite',
    routeType:'direct', directProvider:'google', directFreeVerified:true,
    free:true, manualOnly:false, promptPrice:0, completionPrice:0,
    intelligenceRank:100, rank:100, supportsTools:false, supportsReasoning:false,
    modalities:['text','image','video','audio'], context:1000000
  };
  const nemotronSuper = {
    id:'nvidia/nemotron-3.5-super-vl:free', name:'Nemotron 3.5 Super VL',
    routeType:'openrouter', free:true, promptPrice:0, completionPrice:0,
    intelligenceRank:95, rank:95, supportsTools:true, supportsReasoning:true,
    modalities:['text','image','video'], context:1000000
  };
  const catalog = [flashLite,nemotronSuper,hydrogenDirect,geminiFlash];
  assert.equal(
    await jarvisAppTest.resolveModel({},'general',undefined,catalog,[],'free','hi Jarvis'),
    hydrogenDirect.id,
    'Gemini 4 Hydrogen is the highest-ranked verified direct Google Free all-round route'
  );
  assert.equal(
    await jarvisAppTest.resolveModel({},'math',undefined,catalog,[],'free','What is 2 + 2?'),
    hydrogenDirect.id,
    'short math requests retain the strongest compatible Free model'
  );
  assert.equal(
    await jarvisAppTest.resolveModel({},'writing',undefined,catalog,[],'free','Rewrite this sentence naturally'),
    hydrogenDirect.id,
    'short writing requests use the strongest compatible Free model'
  );
  assert.equal(
    await jarvisAppTest.resolveModel({},'general',hydrogenDirect.id,catalog,[],'free','hello'),
    hydrogenDirect.id,
    'the exact directly offered Free model can be pinned in Free mode'
  );
});
 
test('Free failover excludes paid Hydrogen aggregators and paid Kimi routes', () => {
  const hydrogenDirect = {
    id:'direct::google::gemini-4-hydrogen',
    routeType:'direct',
    directProvider:'google',
    directFreeVerified:true,
    free:true,
    manualOnly:false,
    pricingUnknown:false,
    promptPrice:0,
    completionPrice:0,
    supportsTools:true,
    supportsReasoning:true,
    modalities:['text','image','audio','video'],
    intelligenceRank:19,
    rank:19
  };
  const paidHydrogenAggregator = {
    id:'google/gemini-4-hydrogen',
    routeType:'openrouter',
    free:false,
    pricingUnknown:false,
    promptPrice:1.5,
    completionPrice:7.5,
    modalities:['text','image'],
    supportsTools:true,
    intelligenceRank:19,
    rank:19
  };
  const paidKimi = {
    id:'moonshot/kimi-pro',
    routeType:'direct',
    directProvider:'moonshot',
    directFreeVerified:false,
    free:false,
    manualOnly:true,
    pricingUnknown:true,
    modalities:['text'],
    supportsTools:true,
    intelligenceRank:12,
    rank:12
  };
  const fallbackFree = {
    id:'qwen/qwen3-coder:free',
    routeType:'openrouter',
    free:true,
    pricingUnknown:false,
    promptPrice:0,
    completionPrice:0,
    modalities:['text'],
    supportsTools:true,
    intelligenceRank:60,
    rank:60
  };
  assert.equal(jarvisAppTest.isFreeModel(hydrogenDirect), true);
  assert.equal(jarvisAppTest.isFreeModel(paidHydrogenAggregator), false);
  assert.equal(jarvisAppTest.isFreeModel(paidKimi), false);
  const candidates = jarvisAppTest.eligibleFallbackModelIds(
    [hydrogenDirect, paidHydrogenAggregator, paidKimi, fallbackFree],
    hydrogenDirect.id,
    'general',
    [],
    false,
    'free'
  );
  assert.deepEqual(candidates, [fallbackFree.id]);
});


test('Free automatic failover includes verified direct Hydrogen but excludes paid aggregator Hydrogen, Kimi and Qwen', () => {
  const primary = {
    id:'direct::google::gemini-3.8-flash', routeType:'direct', directProvider:'google',
    directFreeVerified:true, free:true, promptPrice:0, completionPrice:0,
    intelligenceRank:58, supportsTools:true, supportsReasoning:true, modalities:['text','image','audio','video']
  };
  const nemotron = {
    id:'nvidia/nemotron-3.5-super-vl:free', routeType:'openrouter',
    free:true, promptPrice:0, completionPrice:0, intelligenceRank:95,
    supportsTools:true, supportsReasoning:true, modalities:['text','image','video']
  };
  const flashLite = {
    id:'direct::google::gemini-3.5-flash-lite', routeType:'direct', directProvider:'google',
    directFreeVerified:true, free:true, promptPrice:0, completionPrice:0,
    intelligenceRank:100, supportsTools:false, supportsReasoning:false, modalities:['text']
  };
  const hydrogenDirect = {
    id:'direct::google::gemini-4-hydrogen', routeType:'direct', directProvider:'google',
    directFreeVerified:true, free:true, manualOnly:false, pricingUnknown:false,
    promptPrice:0, completionPrice:0, intelligenceRank:19, supportsTools:true, supportsReasoning:true, modalities:['text','image','audio','video']
  };
  const hydrogenAggregator = {
    id:'google/gemini-4-hydrogen', routeType:'openrouter', free:false,
    promptPrice:1.5, completionPrice:7.5, intelligenceRank:19,
    supportsTools:true, supportsReasoning:true, modalities:['text','image','audio','video']
  };
  const kimiPaid = {
    id:'moonshotai/kimi-k3-pro', routeType:'openrouter', free:false,
    promptPrice:0.6, completionPrice:2.5, intelligenceRank:30,
    supportsTools:true, supportsReasoning:true, modalities:['text']
  };
  const qwenPaid = {
    id:'qwen/qwen3.8-max', routeType:'openrouter', free:false,
    promptPrice:0.8, completionPrice:2.4, intelligenceRank:34,
    supportsTools:true, supportsReasoning:true, modalities:['text']
  };
  const catalog = [primary,flashLite,nemotron,hydrogenDirect,hydrogenAggregator,kimiPaid,qwenPaid];
  const fallbacks = jarvisAppTest.eligibleFallbackModelIds(catalog,primary.id,'general',[],false,'free',false);
  assert.ok(fallbacks.includes(nemotron.id),'free OpenRouter :free models must be eligible fallbacks');
  assert.ok(fallbacks.includes(flashLite.id),'other verified direct-free models must remain eligible');
  assert.ok(fallbacks.includes(hydrogenDirect.id),'verified direct Google Free Hydrogen is a valid zero-cost fallback');
  assert.ok(!fallbacks.includes(hydrogenAggregator.id),'paid OpenRouter Hydrogen must not enter Free failover');
  assert.ok(!fallbacks.includes(kimiPaid.id),'paid Kimi must not enter Free failover');
  assert.ok(!fallbacks.includes(qwenPaid.id),'paid Qwen must not enter Free failover');
  const toolFallbacks = jarvisAppTest.eligibleFallbackModelIds(catalog,primary.id,'agent',[],true,'free',false);
  assert.ok(toolFallbacks.includes(nemotron.id),'tool-capable free fallbacks should be retained');
  assert.ok(!toolFallbacks.includes(flashLite.id),'non-tool free models must not be used for agent tool execution');
});
