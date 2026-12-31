// _core/tests/fourth-round.test.mjs — 第四轮独立复审发现的行为回归
// 分类：HTTP 真实测试 / 模拟行为测试（从实际工程文件取函数）/ 静态检查。无设备测试（无 adb）。
import { spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath, pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.dirname(HERE);
const PLUGIN = path.dirname(CORE);
const SERVER = path.join(CORE, 'server.mjs');
const AUTH = path.join(CORE, 'remote-auth.mjs');
const SCRIPT = path.join(PLUGIN, 'start_remote_server.ps1');
const INDEX = path.join(PLUGIN, 'views', 'lora-menu', 'index.html');
const SW = path.join(PLUGIN, 'views', 'lora-menu', 'sw.js');
const ANDROID = process.env.SERAPH_ANDROID_DIR || '';
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'seraph-fourth-round-'));
let pass = 0; const ok = (n) => { pass++; console.log('  PASS ' + n); };
const ra = await import(pathToFileURL(AUTH).href);

function freePort() { return new Promise((res, rej) => { const s = net.createServer(); s.once('error', rej); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); }); }
function req(port, p, opt = {}) { return new Promise((resolve, reject) => { const q = http.request({ host: '127.0.0.1', port, path: p, method: opt.method || 'GET', headers: Object.assign({}, opt.headers || {}) }, (r) => { const chunks = []; r.on('data', d => chunks.push(d)); r.on('end', () => resolve({ status: r.statusCode, headers: r.headers, body: Buffer.concat(chunks).toString('utf8'), buf: Buffer.concat(chunks) })); }); q.on('error', reject); if (opt.body != null) q.write(opt.body); q.end(); }); }
async function startServer(env) { const child = spawn(process.execPath, [SERVER], { env: Object.assign({}, process.env, env), stdio: ['ignore', 'pipe', 'pipe'] }); let out = ''; child.stdout.on('data', d => out += d); child.stderr.on('data', d => out += d); const port = Number(env.LORA_MENU_PORT); for (let i = 0; i < 120; i++) { try { const r = await req(port, '/api/health'); if (r.status === 200) return { child, port, getOut: () => out }; } catch {} await new Promise(r => setTimeout(r, 200)); } throw new Error('server did not start: ' + out.slice(-800)); }
function stopServer(child) { try { spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F']); } catch {} try { child.kill('SIGKILL'); } catch {} }
function tmpData(tag) {
  const d = path.join(TMP, 'data-' + tag); fs.cpSync(path.join(CORE, 'data'), d, { recursive: true });
  const off = path.resolve(PLUGIN, '..', '..', 'plugin_data', 'astrbot_plugin_lora_menu');
  for (const f of ['selected.json','forge.json','selected_prompt.json','costume_prompts.json']) { try { fs.copyFileSync(path.join(off, f), path.join(d, f)); } catch {} }
  return d;
}
function login(p, H, password) { return req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) }).then(r => String(r.headers['set-cookie'] || '').split(';')[0]); }

// ---------- tiny PNG used for stub /view ----------
const TINY_PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PzWvWQAAAABJRU5ErkJggg==', 'base64');
function startStub() {
  const state = { prompts: 0, histories: new Map(), views: 0, nextError: false };
  const srv = http.createServer((q, r) => {
    let body = ''; q.on('data', d => body += d); q.on('end', () => {
      const url = q.url || '';
      if (url === '/prompt' && q.method === 'POST') {
        state.prompts++; const seq = state.prompts; const pid = 'stub-' + seq + '-' + Date.now();
        const st = state.nextError ? { completed: true, status_str: 'error', messages: [['execution_error', { message: 'stub fail' }]] } : { completed: true, status_str: 'success' };
        state.nextError = false;
        state.histories.set(pid, { status: st, outputs: { '9': { images: [{ filename: 'stub_' + seq + '.png', subfolder: '', type: 'output' }] } } });
        setTimeout(() => { r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify({ prompt_id: pid })); }, 40);
      } else if (url.startsWith('/history/')) { const pid = decodeURIComponent(url.slice(9)); r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify(state.histories.has(pid) ? { [pid]: state.histories.get(pid) } : {})); }
      else if (url.startsWith('/queue')) { r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify({ queue_running: [], queue_pending: [] })); }
      else if (url.startsWith('/view')) { state.views++; r.writeHead(200, { 'Content-Type': 'image/png' }); r.end(TINY_PNG); }
      else if (url === '/system_stats') { r.writeHead(200); r.end('{}'); }
      else { r.writeHead(404); r.end('{}'); }
    });
  });
  return { srv, state };
}
const genBody = (pos, seed = 3) => JSON.stringify({ pos, neg: '', loras: [], params: { steps: 8, cfg: 1, w: 512, h: 512, seed, sampler: 'euler', scheduler: 'simple' }, workflow: '' });

console.log('== F1. P0-1 共享衣装提示词与共享配置写权限（HTTP） ==');
{
  const wb = path.join(TMP, 'wb'); fs.mkdirSync(path.join(wb, 'costumes'), { recursive: true });
  fs.writeFileSync(path.join(wb, 'costumes', 'catalog.json'), JSON.stringify({ items: [{ id: 'c1', keywords: 'orig-kw', name: '测试衣装', category: '测试' }] }));
  const data = tmpData('shared');
  fs.writeFileSync(path.join(data, 'selected.json'), '{"chain":[]}');
  fs.writeFileSync(path.join(data, 'forge.json'), '{}');
  fs.writeFileSync(path.join(data, 'costume_prompts.json'), '{}');
  const p = await freePort(), mp = await freePort(), PASSWORD = '{{SECRET_fourth01pw}}';
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: data, LORA_MENU_WB_DATA: wb, LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: PASSWORD, LORA_MENU_ALLOW_HOSTS: '100.100.100.100' });
  const H = '100.100.100.100:' + p; try {
    const ck = await login(p, H, PASSWORD);
    const post = (pth, body = '{}', h = { Host: H, Cookie: ck }) => req(p, pth, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, h), body });
    const before = fs.readFileSync(path.join(data, 'costume_prompts.json'), 'utf8');
    const r1 = await post('/api/costumes/prompt', JSON.stringify({ style: 'real', id: 'c1', kw: 'HACKED' }));
    assert.equal(r1.status, 403); assert.ok(r1.body.includes('LOCAL_ONLY'));
    assert.equal(fs.readFileSync(path.join(data, 'costume_prompts.json'), 'utf8'), before, 'remote cannot change costume_prompts.json');
    // 同样有合法数据的本地操作者能改（证明测试数据有效，非“任何都 400”）
    const rl = await post('/api/costumes/prompt', JSON.stringify({ style: 'real', id: 'c1', kw: 'local-ok' }), { Host: '127.0.0.1:' + p });
    assert.equal(rl.status, 200); assert.ok(JSON.parse(fs.readFileSync(path.join(data, 'costume_prompts.json'), 'utf8'))['real:c1'].includes('local-ok'));
    // 其他共享配置写入全 403 且文件没变
    const snap = { sel: fs.readFileSync(path.join(data, 'selected.json'), 'utf8'), forge: fs.readFileSync(path.join(data, 'forge.json'), 'utf8') };
    for (const [pth, b] of [['/api/selected', JSON.stringify({ chain: [] })], ['/api/prompt-selected', JSON.stringify({ name: '' })], ['/api/forge', '{}'], ['/api/gen/settings', JSON.stringify({ params: { steps: 12 } })]]) {
      const rr = await post(pth, b); assert.equal(rr.status, 403, pth + ' should be denied'); assert.ok(rr.body.includes('LOCAL_ONLY'));
    }
    assert.equal(fs.readFileSync(path.join(data, 'selected.json'), 'utf8'), snap.sel);
    assert.equal(fs.readFileSync(path.join(data, 'forge.json'), 'utf8'), snap.forge);
    ok('F1 P0-1: /api/costumes/prompt remote=403 (file unchanged) + shared config writes=403; valid local op=200; allowlist now /api/gen only');
  } finally { stopServer(s.child); }
}

console.log('== F2. P0-2 任务输出图片归属（HTTP 隔离虚构任务） ==');
{
  const sp = await freePort(); const stub = startStub(); await new Promise(r => stub.srv.listen(sp, '127.0.0.1', r));
  const p = await freePort(), mp = await freePort(), PASSWORD = '{{SECRET_fourth02pw}}';
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: tmpData('outown'), LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: PASSWORD, LORA_MENU_ALLOW_HOSTS: '100.100.100.100', LORA_MENU_COMFY: 'http://127.0.0.1:' + sp });
  const H = '100.100.100.100:' + p; try {
    const ck = await login(p, H, PASSWORD), ck2 = await login(p, H, PASSWORD);
    const post = (body, c=ck) => req(p, '/api/gen', { method: 'POST', headers: { Host: H, Cookie: c, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const bodyBase = { pos: 'own test 1', neg: '', loras: [], params: { steps: 8, cfg: 1, w: 512, h: 512, seed: 4, sampler: 'euler', scheduler: 'simple' }, workflow: '' };
    const r1 = await req(p, '/api/gen', { method: 'POST', headers: { Host: H, Cookie: ck, 'Content-Type': 'application/json' }, body: JSON.stringify(bodyBase) });
    assert.equal(r1.status, 200); const pid = JSON.parse(r1.body).pid;
    const g1 = await req(p, '/api/gen?pid=' + encodeURIComponent(pid), { headers: { Host: H, Cookie: ck } });
    assert.equal(g1.status, 200); const gj = JSON.parse(g1.body); assert.equal(gj.state, 'done');
    assert.ok(gj.images.length === 1 && gj.images[0].url.includes('pid='));
    const u1 = gj.images[0].url;
    // same session correct image -> 200
    const good = await req(p, u1, { headers: { Host: H, Cookie: ck } }); assert.equal(good.status, 200); assert.ok(good.buf.equals(TINY_PNG), 'full image bytes must equal source bytes');
    // same session but not this task's output -> GEN_IMAGE_FORBIDDEN (this is the new output inventory check)
    const fake = u1.replace(/f=([^&]+)/, 'f=' + encodeURIComponent('stub_other.png'));
    const fk = await req(p, fake, { headers: { Host: H, Cookie: ck } }); assert.equal(fk.status, 403); assert.ok(fk.body.includes('GEN_IMAGE_FORBIDDEN'));
    // another session -> GEN_FORBIDDEN
    const other = await req(p, u1, { headers: { Host: H, Cookie: ck2 } }); assert.equal(other.status, 403); assert.ok(other.body.includes('GEN_FORBIDDEN'));
    // task2 output cannot be read as task1's output even same session
    const r2 = await req(p, '/api/gen', { method: 'POST', headers: { Host: H, Cookie: ck, 'Content-Type': 'application/json' }, body: JSON.stringify(Object.assign({}, bodyBase, { pos: 'own test 2' })) });
    const j2 = JSON.parse(r2.body); await req(p, '/api/gen?pid=' + encodeURIComponent(j2.pid), { headers: { Host: H, Cookie: ck } });
    const crossTask = u1.replace(/pid=[^&]+/, 'pid=' + encodeURIComponent(j2.pid)).replace(/f=[^&]+/, 'f=' + encodeURIComponent('stub_1.png'));
    const ct = await req(p, crossTask, { headers: { Host: H, Cookie: ck } }); assert.equal(ct.status, 403); assert.ok(ct.body.includes('GEN_IMAGE_FORBIDDEN'));
    ok('F2 P0-2: session+task+actual-output-file 三重归属（correct 200; wrong file 403 GEN_IMAGE_FORBIDDEN; other session 403）');
  } finally { stopServer(s.child); try { stub.srv.close(); } catch {} }
}

console.log('== F3. P0-3 SetupPassword 用 ProcessStartInfo stdin（UTF-8 无临时明文文件） ==');
{
  const data = tmpData('setpw'); const pw = '  中文&口令 "q" 尾  ';
  const pwdir = path.join(TMP, 'setpw-temp'); fs.mkdirSync(pwdir, { recursive: true });
  const env = Object.assign({}, process.env, { LORA_MENU_NODE: process.execPath, LORA_MENU_DATA: data, TMP: pwdir, TEMP: pwdir, TMPDIR: pwdir });
  const before = new Set(fs.readdirSync(pwdir).map(String));
  const ps = spawnSync('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', SCRIPT, '-SetupPassword', '-SetupPasswordFromStdin'], { env, input: pw + '\r\n', encoding: 'utf8', timeout: 120000 });
  assert.equal(ps.status, 0, ps.stderr || ps.stdout);
  const authFile = path.join(data, 'remote-auth.json'); assert.ok(fs.existsSync(authFile));
  const j = JSON.parse(fs.readFileSync(authFile, 'utf8'));
  assert.ok(j.passwordScrypt && j.passwordScrypt.startsWith('scrypt$'));
  assert.equal(ra.verifyPasswordScrypt(pw, ra.parsePasswordScrypt(j.passwordScrypt)), true);
  // 只在独立测试目录里找残留明文（不扫全系统 %TEMP%）；不要让 catch 吞掉断言失败
  const filelist = fs.readdirSync(pwdir).map(String).filter(x => !before.has(x));
  for (const f of filelist) {
    const fp = path.join(pwdir, f); const st = fs.statSync(fp);
    if (st.isFile()) assert.ok(!fs.readFileSync(fp, 'utf8').includes(pw), 'plaintext temp leaked: ' + f);
  }
  const src = fs.readFileSync(SCRIPT, 'utf8');
  assert.ok(!/GetTempFileName|pwTmp|hash-password-file/.test(src));
  assert.ok(/System\.Diagnostics\.ProcessStartInfo/.test(src) && /StandardInput\.BaseStream\.Write/.test(src));
  ok('F3 P0-3: SetupPassword Chinese/space password OK; no plaintext temp file; ProcessStartInfo stdin bytes path used');
}

console.log('== F4. P1-4 真实前端 gRun 锁（执行 index.html 原函数） ==');
{
  const html = fs.readFileSync(INDEX, 'utf8');
  const mm0 = /let G_SUBMIT_LOCK = false;\s*async function gRun\(\)\{/.exec(html);
  const a = mm0 ? mm0.index : -1;
  const b = html.indexOf('let gBusy=false', a);
  assert.ok(a > 0 && b > a, 'actual gRun source found');
  const src = html.slice(a, b);
  const calls = []; let releaseSettings; let countGen = 0;
  const els = new Proxy({}, { get: (o, k) => { const id = String(k); if (!o[id]) o[id] = { value: id === 'gpos' ? 'front test' : (id === 'gmodel' ? '' : (id === 'gseed' ? '' : '')), textContent: '', disabled: false }; return o[id]; } });
  els.gpos.value = 'front test'; els.gWf.value = ''; els.gModel.value = 'kind|base'; els.gsteps.value = '8'; els.gcfg.value = '1'; els.gw.value = '512'; els.gh.value = '512'; els.gseed.value = ''; els.gsampler.value = 'euler'; els.gsched.value = 'simple'; els.gneg.value = '';
  const ctx = { $: (id) => els[id], CHAIN: [{ loader: 'l1', weight: 1 }], toast: () => {}, window: { __SERAPH_REMOTE_RESTRICTED__: false }, fetch: (u) => { if (String(u).includes('/api/gen/settings')) { calls.push('settings'); return new Promise(r => { releaseSettings = () => r({ ok: true }); }); } if (String(u) === '/api/gen') { countGen++; return Promise.resolve({ text: async () => JSON.stringify({ ok: true, pid: 'p1', nodes: 1 }) }); } return Promise.resolve({ text: async () => '{}', json: async () => ({}) }); }, GPID: '', gStarted: 0, gFailures: 0, GTP: null, setInterval: () => 1, clearInterval: () => {}, gPoll: () => {} };
  vm.createContext(ctx); vm.runInContext(src + ';globalThis.__gRun = gRun;', ctx);
  const p1 = vm.runInContext('__gRun()', ctx); const p2 = vm.runInContext('__gRun()', ctx);
  assert.equal(vm.runInContext('G_SUBMIT_LOCK', ctx), true);
  assert.equal(calls.length, 1);
  releaseSettings(); await p1; await p2; await new Promise(r => setTimeout(r, 10));
  assert.equal(countGen, 1, 'rapid double click / empty seed / delayed settings -> exactly one /api/gen');
  assert.ok(html.includes('mobileSubmitting') && html.includes('if (mobileSubmitting) return;'));
  ok('F4 P1-4: actual index.html gRun locks before first await; empty seed + slow settings + double call => exactly 1 /api/gen request');

  // slow network variant: /api/gen/settings never returns before second click; and /api/gen promise delayed
}
console.log('== F4b. P1-4 慢网络 = same lock during await of /api/gen ==');
{
  const html = fs.readFileSync(INDEX, 'utf8'); const mm0=/let G_SUBMIT_LOCK = false;\s*async function gRun\(\)\{/.exec(html); const a=mm0?mm0.index:-1, b=html.indexOf('let gBusy=false',a); const src = html.slice(a, b);
  let countGen=0; const els = new Proxy({}, {get:(o,k)=>{const id=String(k);if(!o[id])o[id]={value:'',textContent:'',disabled:false};return o[id]}});
  els.gpos.value='slow test'; els.gModel.value='kind|base'; els.gsteps.value='8'; els.gcfg.value='1'; els.gw.value='512'; els.gh.value='512'; els.gseed.value='2'; els.gsampler.value='euler'; els.gsched.value='simple';
  let relGen; const ctx={$:(id)=>els[id],CHAIN:[],toast:()=>{},window:{__SERAPH_REMOTE_RESTRICTED__:false},fetch:(u)=>{ if(String(u).includes('/api/gen/settings')) return Promise.resolve({}); if(String(u)==='/api/gen'){countGen++; return new Promise(r=>{relGen=()=>r({text:async()=>JSON.stringify({ok:true,pid:'p2',nodes:1})})})} return Promise.resolve({})},GPID:'',gStarted:0,gFailures:0,GTP:null,setInterval:()=>1,clearInterval:()=>{},gPoll:()=>{}};
  vm.createContext(ctx); vm.runInContext(src+';globalThis.__gRun=gRun;',ctx);
  const p1=vm.runInContext('__gRun()',ctx); await new Promise(r=>setTimeout(r,20));
  const p2=vm.runInContext('__gRun()',ctx); assert.equal(countGen,1); assert.equal(vm.runInContext('G_SUBMIT_LOCK',ctx),true);
  relGen(); await p1; await p2; assert.equal(countGen,1);
  ok('F4b P1-4: while /api/gen awaits, second gRun is blocked (same shared G_SUBMIT_LOCK) -> 1 upstream');
}

console.log('== F5. P1-5 任务终态快照：历史清除仍 done/error/超时 ==');
{
  const sp=await freePort(), stub=startStub(); await new Promise(r=>stub.srv.listen(sp,'127.0.0.1',r));
  const p=await freePort(), mp=await freePort(), PW='{{SECRET_fourth05pw}}';
  const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:tmpData('snap'),LORA_MENU_HOST:'0.0.0.0',LORA_MENU_PASSWORD:PW,LORA_MENU_ALLOW_HOSTS:'100.100.100.100',LORA_MENU_COMFY:'http://127.0.0.1:'+sp,LORA_MENU_GEN_TASK_TIMEOUT_MS:'800',LORA_MENU_GEN_SYNC_MS:'500'});
  const H='100.100.100.100:'+p; try {
    const ck=await login(p,H,PW); const post=(o)=>req(p,'/api/gen',{method:'POST',headers:{Host:H,Cookie:ck,'Content-Type':'application/json'},body:JSON.stringify(o)});
    const bg=await post({pos:'snap success',neg:'',loras:[],params:{steps:8,cfg:1,w:512,h:512,seed:5,sampler:'euler',scheduler:'simple'},workflow:''}); const pid=JSON.parse(bg.body).pid;
    const g1=await req(p,'/api/gen?pid='+pid,{headers:{Host:H,Cookie:ck}}); assert.equal(JSON.parse(g1.body).state,'done');
    stub.state.histories.delete(pid); // 上游历史清空/重启
    const g2=await req(p,'/api/gen?pid='+pid,{headers:{Host:H,Cookie:ck}}); assert.equal(JSON.parse(g2.body).state,'done','must stay done from snapshot, not unknown'); assert.ok(JSON.parse(g2.body).images.length>=1);
    // error snapshot
    stub.state.nextError=true; const be=await post({pos:'snap error',neg:'',loras:[],params:{steps:8,cfg:1,w:512,h:512,seed:6,sampler:'euler',scheduler:'simple'},workflow:''}); const pe=JSON.parse(be.body).pid;
    const e1=await req(p,'/api/gen?pid='+pe,{headers:{Host:H,Cookie:ck}}); assert.equal(JSON.parse(e1.body).state,'error'); stub.state.histories.delete(pe);
    const e2=await req(p,'/api/gen?pid='+pe,{headers:{Host:H,Cookie:ck}}); assert.equal(JSON.parse(e2.body).state,'error');
    // timeout snapshot via expiry (fresh task with wait)
    const bt=await post({pos:'snap timeout',neg:'',loras:[],params:{steps:8,cfg:1,w:512,h:512,seed:7,sampler:'euler',scheduler:'simple'},workflow:''}); const pt=JSON.parse(bt.body).pid;
    stub.state.histories.delete(pt); // 上游没有它的历史 -> 只能等 expiresAt 超时快照
    await new Promise(r=>setTimeout(r,1100)); const t1=await req(p,'/api/gen?pid='+pt,{headers:{Host:H,Cookie:ck}}); assert.equal(JSON.parse(t1.body).state,'error'); assert.equal(JSON.parse(t1.body).msg,'timeout');
    stub.state.histories.delete(pt); const t2=await req(p,'/api/gen?pid='+pt,{headers:{Host:H,Cookie:ck}}); assert.equal(JSON.parse(t2.body).state,'error');
    ok('F5 P1-5: done/error/timeout terminal snapshots survive cleared upstream history (never regress unknown)');
    // front/back deadline unified
    const lm=fs.readFileSync(INDEX,'utf8'), pc=fs.readFileSync(path.join(PLUGIN,'views','prompt-craft','index.html'),'utf8');
    assert.ok(!lm.includes('420000') && lm.includes('600000') && !pc.includes('420000') && pc.includes('600000'));
    ok('F5 deadline static: client wait = 600000 == server GEN_TASK_TIMEOUT_MS default');
  } finally { stopServer(s.child); try{stub.srv.close()}catch{} }
}

console.log('== F6. P1-6 Service Worker activate 仅删 seraph-shell- 前缀 ==');
{
  const sw = fs.readFileSync(SW, 'utf8'); const listeners = {}; const store = new Set(['seraph-shell-v1', 'seraph-shell-v2', 'other-app-cache']); const deleted = [];
  const caches = { keys: async () => [...store], delete: async (k) => { deleted.push(k); store.delete(k); } };
  const self = { addEventListener: (t, f) => { listeners[t] = f; }, skipWaiting: () => {}, clients: { claim: async () => {} }, location: { origin: 'http://x' } };
  vm.runInNewContext(sw, { self, caches, URL, console });
  let promise; listeners.activate({ waitUntil: p => promise = p }); await promise;
  assert.deepEqual(deleted, ['seraph-shell-v1']);
  assert.ok(store.has('other-app-cache') && store.has('seraph-shell-v2'));
  ok('F6 P1-6 SW activate: deletes only seraph-shell- prefix old cache, keeps unrelated cache');
  // private thumbnail header actual HTTP：有效图片 + HTTP 200 + 完整字节
  const th=tmpData('thumb');
  const offData=path.resolve(PLUGIN,'..','..','plugin_data','astrbot_plugin_lora_menu');
  const offItems=path.join(offData,'items.json');
  const tfile=path.join(th,'valid-thumb.png'); fs.writeFileSync(tfile,TINY_PNG);
  let ith;
  if (fs.existsSync(offItems)) {
    fs.copyFileSync(offItems, path.join(th,'items.json'));
    ith=JSON.parse(fs.readFileSync(path.join(th,'items.json'),'utf8'));
  } else {
    ith=[{ id: 'item_f6_test', name: 'f6_test', loader: 'f6_test.safetensors', thumb: '' }];
  }
  ith[0].thumb=tfile; fs.writeFileSync(path.join(th,'items.json'),JSON.stringify(ith));
  const cardDir=path.join(th,'tag-card-imgs'); fs.mkdirSync(cardDir,{recursive:true}); fs.writeFileSync(path.join(cardDir,'valid.png'),TINY_PNG);
  const gdir=path.join(TMP,'gallery-F6'); fs.mkdirSync(gdir,{recursive:true});
  const pj=JSON.parse(fs.readFileSync(path.join(th,'presets.json'),'utf8'));
  let p0=(pj.presets||[]).find(x=>x&&x.name&&!String(x.name).includes('&'))||(pj.presets||[])[0];
  if (!p0) {
    p0={ id: 'preset_f6_test', name: 'preset_f6_test', chain: [] };
    pj.presets=[p0];
    fs.writeFileSync(path.join(th,'presets.json'),JSON.stringify(pj));
  }
  const psan=String(p0.name||p0.id||'').replace(/[\\/:*?"<>|]/g,'_').trim(); fs.mkdirSync(path.join(gdir,psan),{recursive:true}); fs.writeFileSync(path.join(gdir,psan,'valid.png'),TINY_PNG);
  const p=await freePort(), mp=await freePort(); const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:th,LORA_MENU_GALLERY:gdir});
  try {
    const urls=['/api/thumb/'+encodeURIComponent(ith[0].id),'/api/preset-thumb/'+encodeURIComponent(p0.id)+'/'+encodeURIComponent('valid.png'),'/api/tags/card-img/valid.png'];
    for (const u of urls) { const r=await req(p,u,{headers:{Host:'127.0.0.1:'+p}}); assert.equal(r.status,200,u+' status'); assert.ok(r.buf.equals(TINY_PNG),u+' bytes'); assert.ok(String(r.headers['cache-control']||'').includes('private')); assert.ok(String(r.headers['cache-control']||'').includes('no-store')); }
    ok('F6 private thumbnail: 3 routes HTTP 200 + valid full PNG bytes + private,no-store');
  } finally { stopServer(s.child); }
}

console.log('== F7. P1-7 独立模式数据源降级（static from actual HTML） ==');
{
  const h=fs.readFileSync(INDEX,'utf8');
  assert.ok(h.includes("['manga','craft','draw','roul','scene','comp','char','qtc'].includes(page)"));
  assert.ok(h.includes("['tabManga', 'tabCraft', 'tabQtc', 'tabDraw', 'tabRoul', 'tabScene', 'tabComp', 'tabChar']"));
  assert.ok(h.includes("window.__SERAPH_STANDALONE__ ? [{ n: '原衣柜 (2,727)', v: 'legacy' }]"));
  assert.ok(h.includes("window.__SERAPH_STANDALONE__ ? [{ n: '原有4系 (288)', v: 'legacy' }]"));
  assert.ok(h.includes("let SCSRC = window.__SERAPH_STANDALONE__ ? '' : 'legacy'") || h.includes("let SCSRC = window.__SERAPH_STANDALONE__ ? '' : 'pack'"));
  assert.ok(h.includes('独立远程模式暂不支持场景库') && h.includes('独立远程模式暂不支持角色库') && h.includes('独立远程模式暂不支持构图库'));
  ok('F7 P1-7 [static]: standalone hides scene/comp/char tabs + pack sources, guards load; no unsupported default source');
}

console.log('== F8. P1-8 工作流枚举/读取同边界 + 单实例锁空文件/并发 ==');
{
  const root=path.join(TMP,'comfyroot'); const wd=path.join(root,'user','default','workflows'); fs.mkdirSync(wd,{recursive:true}); fs.mkdirSync(path.join(root,'output'),{recursive:true});
  fs.writeFileSync(path.join(wd,'good.json'), JSON.stringify({nodes:[{id:1,type:'Note',widgets_values:[]}],links:[]}));
  const outside=path.join(TMP,'outside-wf'); fs.mkdirSync(outside,{recursive:true}); fs.writeFileSync(path.join(outside,'secret.json'),JSON.stringify({nodes:[]}));
  let junctionOk = false;
  try { fs.symlinkSync(outside,path.join(wd,'evil.json'),'junction'); junctionOk = true; }
  catch(e) { console.log('  [UNVERIFIED] F8 junction fixture create failed: '+e.message); }
  fs.writeFileSync(path.join(wd,'huge.json'), 'x'.repeat(16*1024*1024+10));
  const p=await freePort(), mp=await freePort(); const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:tmpData('wfb'),LORA_MENU_COMFY_ROOT:root});
  try { const r=await req(p,'/api/workflows',{headers:{Host:'127.0.0.1:'+p}}); assert.equal(r.status,200); const j=JSON.parse(r.body); const names=(j.files||[]).map(x=>x.name); assert.ok(names.includes('good.json')); if(junctionOk) assert.ok(!names.includes('evil.json'),'outside junction excluded'); else console.log('  [UNVERIFIED] F8 junction boundary assertion skipped'); assert.ok(!names.includes('huge.json'),'oversize excluded');
    const g=await req(p,'/api/gen',{method:'POST',headers:{Host:'127.0.0.1:'+p,'Content-Type':'application/json'},body:JSON.stringify({pos:'x',neg:'',loras:[],params:{},workflow:'evil.json',dry:true})}); if(junctionOk) { assert.equal(g.status,400); assert.ok(g.body.includes('工作流文件不在了')); }
    ok('F8 P1-8: workflow enum excludes symlink-out/16MB+ (same wfPath boundary); gen read rejects them'+ (junctionOk?'':' [junction unverified]'));
  } finally { stopServer(s.child); }
  // single instance: leftover empty lock recovers; concurrent start yields exactly one
  const d=tmpData('lock'); fs.writeFileSync(path.join(d,'.server-instance.lock'),'');
  const p2=await freePort(), mp2=await freePort(); const s2=await startServer({LORA_MENU_PORT:String(p2),LORA_MENU_MANGA_PORT:String(mp2),LORA_MENU_DATA:d}); try { ok('F8 lock: pre-existing 0-byte lock on startup is recovered (server started)'); } finally { stopServer(s2.child); }
  const d2=tmpData('lock2'); const p3=await freePort(), p4=await freePort(); const mp3=await freePort(), mp4=await freePort();
  const e1=Object.assign({},process.env,{LORA_MENU_PORT:String(p3),LORA_MENU_MANGA_PORT:String(mp3),LORA_MENU_DATA:d2}); const e2=Object.assign({},process.env,{LORA_MENU_PORT:String(p4),LORA_MENU_MANGA_PORT:String(mp4),LORA_MENU_DATA:d2});
  const c1=spawn(process.execPath,[SERVER],{env:e1,stdio:'ignore'}), c2=spawn(process.execPath,[SERVER],{env:e2,stdio:'ignore'});
  let alive=0, winner=null, loser=null;
  for(let i=0;i<80;i++){ let a=false,b=false; try{a=(await req(p3,'/api/health')).status===200}catch{} try{b=(await req(p4,'/api/health')).status===200}catch{} alive=(a?1:0)+(b?1:0); if(alive===1){ winner=a?c1:c2; loser=a?c2:c1; break; } await new Promise(r=>setTimeout(r,200)); }
  assert.equal(alive,1,'exactly one of two concurrent server start wins');
  for(let i=0;i<30 && loser.exitCode===null;i++) await new Promise(r=>setTimeout(r,100));
  assert.notEqual(loser.exitCode,null,'loser process must have exited (no double instance)');
  assert.notEqual(loser.exitCode,0,'loser process exit must be failure');
  const lockObj=JSON.parse(fs.readFileSync(path.join(d2,'.server-instance.lock'),'utf8'));
  assert.equal(lockObj.pid,winner.pid,'lock pid must equal the surviving server process');
  try{spawnSync('taskkill',['/pid',String(winner.pid),'/T','/F'])}catch{}; try{winner.kill('SIGKILL')}catch{}; try{c1.kill('SIGKILL')}catch{}; try{c2.kill('SIGKILL')}catch{};
  for(let i=0;i<40 && winner.exitCode===null;i++) await new Promise(r=>setTimeout(r,100));
  assert.notEqual(winner.exitCode,null,'winner process terminated after kill');
  ok('F8 lock: concurrent double-start -> exactly one alive; loser exited non-zero; lock.pid == winner pid');
}

console.log('== F9. P2 check-and-build.ps1 语法 + 签名参数 + 预期指纹（static） ==');
if (ANDROID && fs.existsSync(path.join(ANDROID,'scripts','check-and-build.ps1'))) {
  const f=path.join(ANDROID,'scripts','check-and-build.ps1'); const st=fs.readFileSync(f,'utf8');
  const ps=spawnSync('powershell.exe',['-NoProfile','-Command',"$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('"+f.replace(/'/g,"''")+"',[ref]$null,[ref]$e); $e.Count"],{encoding:'utf8'});
  assert.equal(String(ps.stdout).trim(),'0', 'PS syntax errors must be 0: '+ps.stderr);
  assert.ok(!/-storepass\s+\$|-storepass\s+\$env/i.test(st), 'no password as command-line arg');
  assert.ok(!/keytool/i.test(st), 'no keystore-derived expected fingerprint anymore');
  assert.ok(st.includes('SERAPH_EXPECTED_CERT_SHA256') && st.includes('release-cert-sha256.txt'));
  const bg=fs.readFileSync(path.join(ANDROID,'app','build.gradle'),'utf8'); assert.ok(bg.includes("System.getenv('SERAPH_KEY_PASSWORD')") && bg.includes('hasReleaseSigning'));
  const rd=fs.readFileSync(path.join(ANDROID,'README.md'),'utf8'); assert.ok(rd.includes('SERAPH_EXPECTED_CERT_SHA256') && rd.includes('release-cert-sha256.txt'));
  ok('F9: check-and-build.ps1 parses (0 errors), no keytool/password CLI, independent expected cert fingerprint, Gradle/README require same env set');
} else {
  console.log('  SKIP F9 (SERAPH_ANDROID_DIR not set)');
}

console.log('== F10. Android 注入代码与保存流程（static，无设备） ==');
if (ANDROID && fs.existsSync(path.join(ANDROID,'app','src','main','java','com','seraph','mobile','MainActivity.java'))) {
  const m=fs.readFileSync(path.join(ANDROID,'app','src','main','java','com','seraph','mobile','MainActivity.java'),'utf8');
  assert.ok(m.includes('window.__seraphNonce=\'__NONCE__\';if(window.__seraphBridgeV2)return;'), 'nonce assignment before idempotent guard');
  assert.ok(m.includes("window.__seraphNonce||''") && m.includes('replaceAll("__NONCE__"'));
  assert.ok(!m.includes('window.__seraphBackGuard=function'), 'must not overwrite page back guard');
  assert.ok(m.includes('__seraphNativeBackGuard') && m.includes('MODE!==\'lora\'') && m.includes('canGoBack'));
  assert.ok(m.includes('window.seraphSaveImage') && m.includes('JSONObject.quote(url)'));
  assert.ok(m.includes('saveImageDataUrl') && m.includes('SERAPH_SAVE_DATA'));
  ok('F10 [static]: nonce updated after repeated injection; back guard composed not overwritten; save via page seraphSaveImage includes blob/data');
} else {
  console.log('  SKIP F10 (SERAPH_ANDROID_DIR not set)');
}

console.log('\nFOURTH ROUND PASS: '+pass);
fs.rmSync(TMP,{recursive:true,force:true});
