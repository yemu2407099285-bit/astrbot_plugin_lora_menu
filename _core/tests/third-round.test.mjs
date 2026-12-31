// _core/tests/third-round.test.mjs — 第三轮审计整改的真实行为断言（不只是字符串 grep）
// 运行: node _core/tests/third-round.test.mjs
import { spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.dirname(HERE);
const PLUGIN = path.dirname(CORE);
const SERVER = path.join(CORE, 'server.mjs');
const AUTH = path.join(CORE, 'remote-auth.mjs');
const SCRIPT = path.join(PLUGIN, 'start_remote_server.ps1');
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'seraph-third-round-'));
let pass = 0; const ok = (n) => { pass++; console.log('  PASS ' + n); };
const ra = await import(pathToFileURL(AUTH).href);

function freePort() { return new Promise((res, rej) => { const s = net.createServer(); s.once('error', rej); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); }); }
function req(port, p, opt = {}) {
  return new Promise((resolve, reject) => {
    const q = http.request({ host: '127.0.0.1', port, path: p, method: opt.method || 'GET', headers: Object.assign({}, opt.headers || {}) }, (r) => { let s = ''; r.setEncoding('utf8'); r.on('data', d => s += d); r.on('end', () => resolve({ status: r.statusCode, headers: r.headers, body: s })); });
    q.on('error', reject); if (opt.body != null) q.write(opt.body); q.end();
  });
}
async function startServer(env) {
  const child = spawn(process.execPath, [SERVER], { env: Object.assign({}, process.env, env), stdio: ['ignore', 'pipe', 'pipe'] });
  let out = ''; child.stdout.on('data', d => out += d); child.stderr.on('data', d => out += d);
  const port = Number(env.LORA_MENU_PORT);
  for (let i = 0; i < 100; i++) { try { const r = await req(port, '/api/health'); if (r.status === 200) return { child, port, getOut: () => out }; } catch {} await new Promise(r => setTimeout(r, 200)); }
  throw new Error('server did not start: ' + out.slice(-500));
}
function stopServer(child) { try { spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F']); } catch {} try { child.kill('SIGKILL'); } catch {} }

function tmpData(tag) { const d = path.join(TMP, 'data-' + tag); fs.cpSync(path.join(CORE, 'data'), d, { recursive: true }); return d; }

console.log('== 1. P0-1 认证文件路径：setup / server 同源 + P0-2 中文口令 ==');
{
  // 独立构造空目录和已扫描的正式数据目录，不依赖开发机存档。
  const core = path.join(TMP, 'plugins', 'astrbot_plugin_lora_menu', '_core');
  const official = path.join(TMP, 'plugin_data', 'astrbot_plugin_lora_menu');
  assert.equal(ra.resolveDataDir(core, {}), path.join(core, 'data'));
  fs.mkdirSync(official, {recursive:true});
  fs.writeFileSync(path.join(official, 'items.json'), '[]');
  assert.equal(ra.resolveDataDir(core, {}), official);
  assert.equal(ra.resolveDataDir(CORE, { LORA_MENU_DATA: 'D:/xdata' }), 'D:/xdata');
  assert.equal(ra.resolveAuthFile('D:/xdata', {}), path.join('D:/xdata', 'remote-auth.json'));
  assert.equal(ra.resolveAuthFile('D:/xdata', { LORA_MENU_AUTH_FILE: 'D:/custom-auth.json' }), path.resolve('D:/custom-auth.json'));

  const env = Object.assign({}, process.env, { LORA_MENU_NODE: process.execPath, LORA_MENU_DATA: tmpData('path') });
  const p1 = JSON.parse(spawnSync(process.execPath, [AUTH, 'print-paths'], { env, encoding: 'utf8' }).stdout);
  assert.equal(p1.authFile, path.join(env.LORA_MENU_DATA, 'remote-auth.json'));
  const ps = spawnSync('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', SCRIPT, '-PrintPaths'], { env, encoding: 'utf8' });
  const p2 = JSON.parse(String(ps.stdout || '').trim());
  assert.equal(p2.authFile, p1.authFile, 'start script and server resolve the SAME authFile');
  assert.ok(!p1.authFile.includes('_core\\data\\remote-auth.json'));
  ok('P0-1: server resolve = start_remote_server.ps1 -PrintPaths authFile (same path)');

  const pw = '  中文口令 Ab#12 !  ';
  assert.equal(ra.validatePassword(pw).ok, true, 'Chinese + leading/trailing spaces password is valid and NOT trimmed');
  const h = ra.hashPasswordScrypt(pw);
  assert.equal(ra.verifyPasswordScrypt(pw, ra.parsePasswordScrypt(h)), true);
  assert.equal(ra.verifyPasswordScrypt(pw.trim(), ra.parsePasswordScrypt(h)), false, 'trimmed must fail');
  const f = path.join(TMP, 'pw.txt');
  fs.writeFileSync(f, pw, 'utf8');
  const j1 = JSON.parse(spawnSync(process.execPath, [AUTH, 'hash-password-file', f], { encoding: 'utf8' }).stdout);
  assert.ok(j1.ok && ra.verifyPasswordScrypt(pw, ra.parsePasswordScrypt(j1.passwordScrypt)));
  // Windows PowerShell 5.1: write UTF-8 no BOM (old pipe us-ascii corrupted Chinese)
  const b64 = Buffer.from(pw, 'utf8').toString('base64');
  const psCmd = "$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + b64 + "'));" +
    "$t=[IO.Path]::GetTempFileName(); [IO.File]::WriteAllText($t,$p,(New-Object System.Text.UTF8Encoding($false)));" +
    "$o=& '" + process.execPath.replace(/'/g, "''") + "' '" + AUTH.replace(/'/g, "''") + "' hash-password-file $t; Write-Output $o; Remove-Item $t -Force";
  const psr = spawnSync('powershell.exe', ['-NoProfile', '-Command', psCmd], { encoding: 'utf8' });
  const out = String(psr.stdout || '').trim().split(/\r?\n/).pop();
  const j2 = JSON.parse(out);
  assert.ok(j2.ok && ra.verifyPasswordScrypt(pw, ra.parsePasswordScrypt(j2.passwordScrypt)), 'PS5.1 -> UTF-8 no BOM -> same password');
  ok('P0-2: Chinese/special/leading-trailing-space password preserved end-to-end (PS5.1 UTF-8 no BOM file path)');

  // login with exact Chinese password (server env path)
  const p = await freePort(), mp = await freePort();
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: tmpData('cn-login'), LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: pw, LORA_MENU_ALLOW_HOSTS: '100.100.100.100' });
  try {
    const H = '100.100.100.100:' + p;
    const r = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password: pw }) });
    assert.equal(r.status, 200); assert.ok(String(r.headers['set-cookie'] || '').includes('lm_session='));
    const r2 = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password: pw.trim() }) });
    assert.equal(r2.status, 401);
    // both login pages no longer trim
    const lmHtml = fs.readFileSync(path.join(PLUGIN, 'views', 'lora-menu', 'index.html'), 'utf8');
    const loginHtml = fs.readFileSync(path.join(PLUGIN, 'views', 'lora-menu', 'login.html'), 'utf8');
    assert.ok(!lmHtml.includes("seraphLoginPassword').value || '').trim()"));
    assert.ok(!loginHtml.includes("getElementById('password').value.trim()"));
    ok('P0-2: server login accepts exact Chinese/padded password (trimmed rejected); login pages do not trim');
  } finally { stopServer(s.child); }
}

console.log('== 2. P1-2 全局限速时间窗口（虚拟时钟） ==');
{
  let t = 1_000_000_000;
  const env = { LORA_MENU_PASSWORD: 'virtual-clock-password-123' };
  const a = ra.createRemoteAuth({ dataDir: TMP, bindHost: '0.0.0.0', allowHostsRaw: '', env, now: () => t });
  for (let i = 0; i < 20; i++) a.noteFailure('a' + i);
  t += 11 * 60 * 1000;
  for (let i = 0; i < 20; i++) a.noteFailure('b' + i);
  assert.equal(a.lockedFor('nobody'), 0, 'window must reset count after 10min; 20+20 should NOT global-lock');
  const b = ra.createRemoteAuth({ dataDir: TMP, bindHost: '0.0.0.0', allowHostsRaw: '', env, now: () => t });
  for (let i = 0; i < 39; i++) b.noteFailure('c' + i);
  assert.equal(b.lockedFor('x'), 0);
  b.noteFailure('c39'); assert.ok(b.lockedFor('x') > 0, '40 in same window -> lock');
  ok('P1-2: global window resets count at boundary; 20+11min+20 no lock; 40 same window locks');
}

console.log('== 3. P1-1 最终 HTTP 首页实际注入 standalone flag ==');
{
  const p = await freePort(), mp = await freePort();
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: tmpData('flag') });
  try {
    const r = await req(p, '/', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(r.status, 200);
    assert.ok(r.body.includes('<script id="seraph-standalone-flag">window.__SERAPH_STANDALONE__=true;'), 'actual HTTP HTML has assigned standalone flag');
    const before = r.body.indexOf('id="seraph-standalone-flag"'), after = r.body.indexOf('</script>', before);
    assert.ok(before > 0 && after > before);
    assert.equal(r.body.split('id="seraph-standalone-flag"').length - 1, 1, 'injected exactly once');
    ok('P1-1: actual HTTP homepage contains injected script id + window.__SERAPH_STANDALONE__=true');
  } finally { stopServer(s.child); }
}

console.log('== 4. P0-4 远程写权限完整矩阵 ==');
{
  const p = await freePort(), mp = await freePort();
  const PASSWORD = 'matrix-password-12345';
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: tmpData('matrix'), LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: PASSWORD, LORA_MENU_ALLOW_HOSTS: '100.100.100.100' });
  const H = '100.100.100.100:' + p;
  try {
    const lr = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password: PASSWORD }) });
    const cookie = String(lr.headers['set-cookie'] || '').split(';')[0];
    const post = (pth, body = '{}') => req(p, pth, { method: 'POST', headers: { Host: H, Cookie: cookie, 'Content-Type': 'application/json' }, body });
    const denied = [
      ['POST', '/api/remove'], ['POST', '/api/removed'], ['POST', '/api/presets'], ['POST', '/api/cats'], ['POST', '/api/item-cat'],
      ['POST', '/api/tags/presets'], ['POST', '/api/tags/custom'], ['POST', '/api/prompts/import'], ['POST', '/api/skill'], ['POST', '/api/comfy-target'],
      ['POST', '/api/auto-zh'], ['POST', '/api/loras-meta'], ['POST', '/api/preset-thumb/xx'], ['POST', '/api/thumb/xx'],
      ['POST', '/api/scan'], ['POST', '/api/dedup'], ['POST', '/api/dedup/disk'], ['POST', '/api/gallery/delete'],
      ['POST', '/api/gallery/trash-empty'], ['POST', '/api/gallery/tag'], ['POST', '/api/gallery/view-state'], ['POST', '/api/does-not-exist'],
    ];
    for (const [, pth] of denied) { const r = await post(pth); assert.equal(r.status, 403, pth + ' -> ' + r.status); assert.ok(r.body.includes('LOCAL_ONLY'), pth); }
    // 第四轮收紧后：这些第三轮曾允许的共享配置写也全部 403（共享衣装提示词属共享素材）
    const nowDenied = ['/api/gen/settings', '/api/selected', '/api/prompt-selected', '/api/forge', '/api/costumes/prompt'];
    for (const pth of nowDenied) { const r = await post(pth); assert.equal(r.status, 403, pth + ' -> ' + r.status); }
    // 唯一 allowed 写：/api/gen（dry run）
    const g = await post('/api/gen', JSON.stringify({ pos: 'matrix test', neg: '', loras: [], params: { steps: 8, cfg: 1, w: 512, h: 512, seed: 1, sampler: 'euler', scheduler: 'simple' }, workflow: '', dry: true }));
    assert.equal(g.status, 200); assert.equal(JSON.parse(g.body).dry, true);
    ok('P0-4: 27 denied writes -> 403 LOCAL_ONLY; only /api/gen allowed (dry 200); no real delete performed');
  } finally { stopServer(s.child); }
}

// ---- stub Comfy for real async generation concurrency tests ----
function startStub() {
  const state = { prompts: 0, histories: new Map() };
  const srv = http.createServer((q, r) => {
    let body = ''; q.on('data', d => body += d); q.on('end', () => {
      const url = q.url || '';
      if (url === '/prompt' && q.method === 'POST') {
        state.prompts++;
        const pid = 'stub-' + state.prompts + '-' + Date.now();
        state.histories.set(pid, { status: { completed: true, status_str: 'success' }, outputs: { '9': { images: [{ filename: 'stub_' + state.prompts + '.png', subfolder: '', type: 'output' }] } } });
        setTimeout(() => { r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify({ prompt_id: pid })); }, 40);
      } else if (url.startsWith('/history/')) {
        const pid = decodeURIComponent(url.slice('/history/'.length));
        r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify(state.histories.has(pid) ? { [pid]: state.histories.get(pid) } : {}));
      } else if (url.startsWith('/queue')) {
        r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify({ queue_running: [], queue_pending: [] }));
      } else if (url === '/system_stats') { r.writeHead(200); r.end('{}'); }
      else { r.writeHead(404); r.end('{}'); }
    });
  });
  return { srv, state };
}

console.log('== 5. P1-3 异步重复提交只产生一次上游调用 / P0-5 敏感字段排除 / P1-4 done 不误报超时 ==');
{
  const sp = await freePort(); const stub = startStub(); await new Promise(r => stub.srv.listen(sp, '127.0.0.1', r));
  const p = await freePort(), mp = await freePort();
  const PASSWORD = 'gen-test-password-12345';
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: tmpData('gen'), LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: PASSWORD, LORA_MENU_ALLOW_HOSTS: '100.100.100.100', LORA_MENU_COMFY: 'http://127.0.0.1:' + sp, LORA_MENU_GEN_TASK_TIMEOUT_MS: '900', LORA_MENU_GEN_SYNC_MS: '1000' });
  const H = '100.100.100.100:' + p;
  try {
    const lr = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password: PASSWORD }) });
    const cookie = String(lr.headers['set-cookie'] || '').split(';')[0];
    const lr2 = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password: PASSWORD }) });
    const cookie2 = String(lr2.headers['set-cookie'] || '').split(';')[0];
    const bodyObj = { pos: 'duplicate concurrency test', neg: '', loras: [], params: { steps: 8, cfg: 1, w: 512, h: 512, seed: 2, sampler: 'euler', scheduler: 'simple' }, workflow: '' };
    const b = JSON.stringify(bodyObj);
    const before = stub.state.prompts;
    const [r1, r2] = await Promise.all([
      req(p, '/api/gen', { method: 'POST', headers: { Host: H, Cookie: cookie, 'Content-Type': 'application/json' }, body: b }),
      req(p, '/api/gen', { method: 'POST', headers: { Host: H, Cookie: cookie, 'Content-Type': 'application/json' }, body: b }),
    ]);
    assert.equal(r1.status, 200); assert.equal(r2.status, 200);
    const j1 = JSON.parse(r1.body), j2 = JSON.parse(r2.body);
    assert.ok(j1.ok && j2.ok); assert.equal(j1.pid, j2.pid);
    assert.equal(stub.state.prompts - before, 1, 'two concurrent same requests -> exactly ONE upstream /prompt');
    ok('P1-3:真实异步并发两次 POST 只产生 1 次上游 /prompt（same pid 共享结果）');

    // task response sensitive whitelist + ownership
    const pid = j1.pid;
    const g1 = await req(p, '/api/gen?pid=' + encodeURIComponent(pid), { headers: { Host: H, Cookie: cookie } });
    assert.equal(g1.status, 200); const gj = JSON.parse(g1.body);
    assert.equal(gj.state, 'done');
    assert.deepEqual(Object.keys(gj.meta || {}).sort(), ['base', 'nodes', 'remote', 'started', 'state']);
    const whole = JSON.stringify(gj);
    assert.ok(!/slotKey|expiresAt|cachedOut|"session"|lm_session/.test(whole), 'no internal/session fields in response');
    assert.ok(!whole.includes(cookie.split('=')[1].slice(0, 16)), 'cookie token fragment never in response');
    const g2 = await req(p, '/api/gen?pid=' + encodeURIComponent(pid), { headers: { Host: H, Cookie: cookie2 } });
    assert.equal(g2.status, 403); assert.ok(g2.body.includes('GEN_FORBIDDEN'));
    const imgUrl = gj.images[0].url;
    const o2 = await req(p, imgUrl, { headers: { Host: H, Cookie: cookie2 } });
    assert.equal(o2.status, 403);
    ok('P0-5: meta whitelist only (no session/slotKey/expiresAt), cross-session task & image -> 403 GEN_FORBIDDEN');

    // P1-4: after timeout period a completed task still reports done
    await new Promise(r => setTimeout(r, 1100));
    const g3 = await req(p, '/api/gen?pid=' + encodeURIComponent(pid), { headers: { Host: H, Cookie: cookie } });
    assert.equal(g3.status, 200); assert.equal(JSON.parse(g3.body).state, 'done', 'completed task must remain done after timeout elapsed');
    ok('P1-4: completed task after timeout still done (terminal state never misreported as timeout)');

    // P1-4 background sync without client poll: wait then new submit should not be blocked by per-session limit
    const s2 = await startServer({ LORA_MENU_PORT: String(await freePort()), LORA_MENU_MANGA_PORT: String(await freePort()), LORA_MENU_DATA: tmpData('gen2'), LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: PASSWORD, LORA_MENU_ALLOW_HOSTS: '100.100.100.100', LORA_MENU_COMFY: 'http://127.0.0.1:' + sp, LORA_MENU_GEN_MAX_PER_SESSION: '1', LORA_MENU_GEN_SYNC_MS: '1000', LORA_MENU_GEN_TASK_TIMEOUT_MS: '60000' });
    try {
      const p2 = s2.port, H2 = '100.100.100.100:' + p2;
      const l = await req(p2, '/api/auth/login', { method: 'POST', headers: { Host: H2, 'Content-Type': 'application/json' }, body: JSON.stringify({ password: PASSWORD }) });
      const c = String(l.headers['set-cookie'] || '').split(';')[0];
      const b1 = JSON.stringify(Object.assign({}, bodyObj, { pos: 'bg sync one' }));
      const a1 = await req(p2, '/api/gen', { method: 'POST', headers: { Host: H2, Cookie: c, 'Content-Type': 'application/json' }, body: b1 });
      assert.equal(a1.status, 200);
      await new Promise(r => setTimeout(r, 1800)); // no client poll; background sync should see history done + release slot
      const a2 = await req(p2, '/api/gen', { method: 'POST', headers: { Host: H2, Cookie: c, 'Content-Type': 'application/json' }, body: JSON.stringify(Object.assign({}, bodyObj, { pos: 'bg sync two' })) });
      assert.equal(a2.status, 200, 'slot must be released by server-side sync after client left');
      ok('P1-4: server-side background sync releases slot with no client poll');
    } finally { stopServer(s2.child); }
  } finally { stopServer(s.child); try { stub.srv.close(); } catch {} }
}

console.log('== 6. P1-5 注销只清 Seraph 自己的存储键/缓存 ==');
{
  const html = fs.readFileSync(path.join(PLUGIN, 'views', 'lora-menu', 'index.html'), 'utf8');
  const s0 = html.indexOf('async function clearBusinessCaches()');
  const e0 = html.indexOf('function showLogout', s0);
  assert.ok(s0 > 0 && e0 > s0);
  const code = html.slice(s0, e0) + '\nreturn clearBusinessCaches();';
  function fakeStore(keys) {
    let a = keys.slice();
    return { get length() { return a.length; }, key(i) { return a[i]; }, removeItem(k) { a = a.filter(x => x !== k); }, _left() { return a.slice(); } };
  }
  const ls = fakeStore(['loraMenu:lastPage', 'promptCraft:aiProvider', 'amane.night', 'moss.theme', 'otherApp:secret']);
  const ss = fakeStore(['seraph:temp', 'otherApp:session']);
  const deleted = [];
  const caches = { keys: async () => ['seraph-shell-v2', 'other-app-cache'], delete: async (k) => { deleted.push(k); } };
  const fn = new Function('localStorage', 'sessionStorage', 'caches', 'window', code);
  await fn(ls, ss, caches, { caches });
  assert.deepEqual(ls._left(), ['otherApp:secret'], 'unrelated localStorage key preserved');
  assert.deepEqual(ss._left(), ['otherApp:session'], 'unrelated sessionStorage key preserved');
  assert.deepEqual(deleted, ['seraph-shell-v2'], 'only seraph-shell cache deleted');
  assert.ok(!html.includes('localStorage.clear()') && !html.includes('sessionStorage.clear()'));
  ok('P1-5: clearBusinessCaches removes only Seraph business keys & seraph-shell cache, preserves other-app storage');
}

console.log('\nTHIRD ROUND PASS: ' + pass);
fs.rmSync(TMP, { recursive: true, force: true });
