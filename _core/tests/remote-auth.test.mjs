// _core/tests/remote-auth.test.mjs — 安全远程接入回归测试（零依赖，node 直接跑）
// 运行: node _core/tests/remote-auth.test.mjs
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
const SERVER = path.join(CORE, 'server.mjs');
const DATA_SRC = path.join(CORE, 'data');
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'seraph-remote-auth-test-'));
const DATA = path.join(TMP, 'data');
fs.cpSync(DATA_SRC, DATA, { recursive: true });

let pass = 0;
function ok(name) { pass++; console.log('  PASS ' + name); }

function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.once('error', reject);
    s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => resolve(p)); });
  });
}
function req(port, p, opt = {}) {
  return new Promise((resolve, reject) => {
    const headers = Object.assign({}, opt.headers || {});
    const q = http.request({ host: '127.0.0.1', port, path: p, method: opt.method || 'GET', headers }, (res) => {
      let s = ''; res.setEncoding('utf8'); res.on('data', (d) => s += d);
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: s }));
    });
    q.on('error', reject);
    if (opt.body != null) q.write(opt.body);
    q.end();
  });
}
async function startServer(env) {
  const child = spawn(process.execPath, [SERVER], { env: Object.assign({}, process.env, env), stdio: ['ignore', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', (d) => out += d);
  child.stderr.on('data', (d) => out += d);
  const port = Number(env.LORA_MENU_PORT);
  for (let i = 0; i < 100; i++) {
    try { const r = await req(port, '/api/health'); if (r.status === 200) return { child, getOut: () => out }; } catch {}
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error('server did not start: ' + out.slice(-500));
}
function stopServer(child) {
  try { spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F']); } catch {}
  try { child.kill('SIGKILL'); } catch {}
}

console.log('== 1. remote-auth 模块单测 ==');
const mod = await import(pathToFileURL(path.join(CORE, 'remote-auth.mjs')).href);
{
  const empty = mod.createRemoteAuth({ dataDir: TMP, bindHost: '0.0.0.0', allowHostsRaw: '', env: {} });
  assert.equal(empty.remoteBind, true); assert.equal(empty.authRequired, true); assert.equal(empty.configured, false);
  ok('remote bind without password is detectable (configured=false)');

  const GOODPW = 'unit-test-password-12345';
  const a = mod.createRemoteAuth({ dataDir: TMP, bindHost: '0.0.0.0', allowHostsRaw: '100.1.2.3, https://seraph.example.com/x', env: { LORA_MENU_PASSWORD: GOODPW } });
  assert.equal(a.configured, true); assert.equal(a.checkPassword(GOODPW), true); assert.equal(a.checkPassword('wrong'), false);
  assert.equal(a.hostAllowed('100.1.2.3:5179', 5179), true);
  assert.equal(a.hostAllowed('seraph.example.com', 5179), true);
  assert.equal(a.hostAllowed('evil.example:5179', 5179), false);
  assert.equal(a.originAllowed('http://100.1.2.3:5179', '100.1.2.3:5179'), true);
  assert.equal(a.originAllowed('https://seraph.example.com', 'seraph.example.com'), true);
  assert.equal(a.originAllowed('http://evil.com', '100.1.2.3:5179'), false);
  ok('password + host/origin allowlist');

  const stored = mod.hashPasswordScrypt(GOODPW);
  assert.ok(stored.startsWith('scrypt$N='));
  const vf = mod.parsePasswordScrypt(stored);
  assert.ok(vf && mod.verifyPasswordScrypt(GOODPW, vf) && !mod.verifyPasswordScrypt('wrong', vf));
  assert.deepEqual(mod.validatePassword('short').ok, false);
  assert.deepEqual(mod.validatePassword('long-enough-password').ok, true);
  ok('scrypt per-password random salt verifier + unified password policy');

  const local = mod.createRemoteAuth({ dataDir: TMP, bindHost: '127.0.0.1', allowHostsRaw: '', env: {} });
  assert.equal(local.authRequired, false);
  assert.equal(local.hostAllowed('127.0.0.1:5179', 5179), true);
  assert.equal(local.hostAllowed('127.0.0.1:5178', 5179), false);
  assert.equal(local.hostAllowed('example.com:5179', 5179), false);
  assert.equal(local.originAllowed('http://127.0.0.1:5179', '127.0.0.1:5179'), true);
  assert.equal(local.originAllowed('https://127.0.0.1:5179', '127.0.0.1:5179'), false);
  ok('default local mode keeps old exact host/origin behavior');

  // 代理信任：默认不信任 X-Forwarded-*；只有显式 LORA_MENU_TRUSTED_PROXIES 才采信
  const reqLike = { headers: { 'x-forwarded-for': '1.2.3.4', 'x-forwarded-proto': 'https' }, socket: { remoteAddress: '127.0.0.1' } };
  assert.equal(a.clientKey(reqLike), '127.0.0.1');           // 未设 trusted -> 用真实 socket 对端
  assert.equal(a.isSecureRequest(reqLike), false);           // 未设 trusted -> 不信 xfp
  const proxy = mod.createRemoteAuth({ dataDir: TMP, bindHost: '0.0.0.0', allowHostsRaw: '', env: { LORA_MENU_PASSWORD: GOODPW, LORA_MENU_TRUSTED_PROXIES: '127.0.0.1' } });
  assert.equal(proxy.clientKey(reqLike), '1.2.3.4');
  assert.equal(proxy.isSecureRequest(reqLike), true);
  assert.equal(proxy.isTrustedProxy('127.0.0.1'), true);
  assert.equal(proxy.isTrustedProxy('10.0.0.9'), false);
  ok('trusted proxy gate: X-Forwarded-* ignored unless explicitly trusted');

  // 全局限速 + 会话上限
  const b = mod.createRemoteAuth({ dataDir: TMP, bindHost: '0.0.0.0', allowHostsRaw: '', env: { LORA_MENU_PASSWORD: GOODPW, LORA_MENU_MAX_SESSIONS: '2' } });
  for (let i = 0; i < 40; i++) b.noteFailure('key-' + i);
  assert.ok(b.lockedFor('never-seen') > 0, 'global login limiter should lock all keys');
  const s1 = b.issueSession(), s2 = b.issueSession(); assert.equal(b.sessionCount(), 2);
  const s3 = b.issueSession(); assert.equal(b.sessionCount(), 2);
  assert.equal(b.isAuthenticated({ headers: { cookie: 'lm_session=' + s1.token } }), false);
  assert.equal(b.isAuthenticated({ headers: { cookie: 'lm_session=' + s3.token } }), true);
  ok('global login limiter + max session cap (evicts oldest)');

  // isLocalOperator：只认真回环 socket + 回环 Host，且不能带转发头
  assert.equal(a.isLocalOperator({ headers: { host: '127.0.0.1:5179' }, socket: { remoteAddress: '127.0.0.1' } }), true);
  assert.equal(a.isLocalOperator({ headers: { host: '127.0.0.1:5179', 'x-forwarded-for': '1.2.3.4' }, socket: { remoteAddress: '127.0.0.1' } }), false);
  assert.equal(a.isLocalOperator({ headers: { host: '100.1.2.3:5179' }, socket: { remoteAddress: '127.0.0.1' } }), false);
  ok('local operator classification');
}

console.log('== 2. 本机默认模式回归（不设 LORA_MENU_HOST） ==');
{
  const p = await freePort(), mp = await freePort();
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: DATA });
  try {
    const home = await req(p, '/', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(home.status, 200); assert.ok(home.body.includes('绘图终端'));
    const items = await req(p, '/api/items', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(items.status, 200); assert.ok(items.body.includes('items'));
    const health = await req(p, '/api/health', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(health.status, 200); assert.equal(JSON.parse(health.body).authRequired, false);
    const badHost = await req(p, '/api/items', { headers: { Host: 'evil.example:' + p } });
    assert.equal(badHost.status, 403);
    const badOrigin = await req(p, '/api/items', { headers: { Host: '127.0.0.1:' + p, Origin: 'http://evil.example' } });
    assert.equal(badOrigin.status, 403);
    const wrongMethod = await req(p, '/api/scan', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(wrongMethod.status, 405);
    const man = await req(p, '/manifest.json', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(man.status, 200); assert.ok(man.body.includes('圣翼生图台'));
    const sw = await req(p, '/sw.js', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(sw.status, 200);
    const icon = await req(p, '/icons/icon-192.png', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(icon.status, 200);
    ok('local mode: page/API/manifest accessible without login; bad host/origin 403; wrong method 405');
  } finally { stopServer(s.child); }
}

console.log('== 3. 远程模式无口令必须拒绝启动 ==');
{
  const p = await freePort();
  const child = spawn(process.execPath, [SERVER], { env: Object.assign({}, process.env, { LORA_MENU_PORT: String(p), LORA_MENU_HOST: '0.0.0.0', LORA_MENU_DATA: DATA }), stdio: ['ignore', 'pipe', 'pipe'] });
  let err = ''; child.stderr.on('data', (d) => err += d);
  const code = await new Promise((res) => child.on('exit', (c) => res(c)));
  assert.equal(code, 1); assert.ok(err.includes('已拒绝启动'));
  ok('remote bind without password -> exit 1 (no bare listening)');
}

console.log('== 4. 远程模式：401 门槛 / 登录 / 会话 / 限速 / 权限隔离 ==');
{
  const p = await freePort(), mp = await freePort();
  const PASSWORD = 'correct-horse-battery-staple';
  const s = await startServer({ LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: DATA, LORA_MENU_HOST: '0.0.0.0', LORA_MENU_PASSWORD: PASSWORD, LORA_MENU_ALLOW_HOSTS: '100.100.100.100,seraph.example.com', LORA_MENU_TRUSTED_PROXIES: '127.0.0.1' });
  const H = '100.100.100.100:' + p;
  try {
    const unauth = await req(p, '/api/items', { headers: { Host: H } });
    assert.equal(unauth.status, 401); assert.ok(unauth.body.includes('AUTH_REQUIRED'));
    const page = await req(p, '/', { headers: { Host: H } });
    assert.equal(page.status, 200); assert.ok(page.body.includes('seraphLoginOverlay'));
    assert.ok(page.body.includes('__SERAPH_STANDALONE__'));
    const health = await req(p, '/api/health', { headers: { Host: H } });
    assert.equal(health.status, 200); assert.equal(JSON.parse(health.body).authRequired, true);
    const sess = await req(p, '/api/auth/session', { headers: { Host: H } });
    assert.equal(sess.status, 200); assert.equal(JSON.parse(sess.body).authenticated, false);
    const badHost = await req(p, '/api/items', { headers: { Host: 'evil.example:' + p } });
    assert.equal(badHost.status, 403);
    const badOrigin = await req(p, '/api/items', { headers: { Host: H, Origin: 'http://evil.example' } });
    assert.equal(badOrigin.status, 403);
    const goodOrigin = await req(p, '/api/auth/session', { headers: { Host: 'seraph.example.com', Origin: 'https://seraph.example.com' } });
    assert.equal(goodOrigin.status, 200);
    const crossAllowed = await req(p, '/api/auth/session', { headers: { Host: H, Origin: 'https://seraph.example.com' } });
    assert.equal(crossAllowed.status, 403);
    // 本机操作者（真回环 socket + 回环 Host）无需口令 -> AstrBot 请求桥照旧
    const localBridge = await req(p, '/api/items', { headers: { Host: '127.0.0.1:' + p } });
    assert.equal(localBridge.status, 200);
    ok('remote: 401 gate / login modal / host+origin / local loopback bridge bypass');

    // 登录失败限速：同一 xff 桶 5 次
    let last = 0; let statuses = [];
    for (let i = 0; i < 5; i++) {
      const r = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json', 'X-Forwarded-For': '10.9.9.9' }, body: JSON.stringify({ password: 'wrong' }) });
      statuses.push(r.status); last = r.status;
    }
    assert.equal(last, 429); assert.ok(statuses.includes(401));
    ok('login brute-force limiter locks after 5 failures (429)');

    const lr = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json', 'X-Forwarded-For': '10.9.9.8' }, body: JSON.stringify({ password: PASSWORD }) });
    assert.equal(lr.status, 200);
    const sc = String(lr.headers['set-cookie'] || '');
    assert.ok(sc.includes('lm_session=')); assert.ok(sc.includes('HttpOnly')); assert.ok(sc.includes('SameSite=Lax')); assert.ok(!sc.includes('Secure'));
    const cookie = sc.split(';')[0];
    const after = await req(p, '/api/items', { headers: { Host: H, Cookie: cookie } });
    assert.equal(after.status, 200);
    const no = await req(p, '/api/items', { headers: { Host: H } });
    assert.equal(no.status, 401);
    ok('login sets HttpOnly SameSite=Lax cookie and session works');

    const lr2 = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json', 'X-Forwarded-For': '10.9.9.7', 'X-Forwarded-Proto': 'https' }, body: JSON.stringify({ password: PASSWORD }) });
    assert.equal(lr2.status, 200); assert.ok(String(lr2.headers['set-cookie'] || '').includes('Secure'));
    ok('trusted X-Forwarded-Proto https -> Secure cookie');

    // 远程权限隔离：普通远程会话不能做高风险写操作
    const rm = await req(p, '/api/remove', { method: 'POST', headers: { Host: H, Cookie: cookie, 'Content-Type': 'application/json' }, body: '{}' });
    assert.equal(rm.status, 403); assert.ok(rm.body.includes('LOCAL_ONLY'));
    const scan = await req(p, '/api/scan', { method: 'GET', headers: { Host: H, Cookie: cookie } });
    assert.equal(scan.status, 403);
    const pref = await req(p, '/api/presets', { method: 'POST', headers: { Host: H, Cookie: cookie, 'Content-Type': 'application/json' }, body: '{}' });
    assert.equal(pref.status, 403);
    const allowedRead = await req(p, '/api/selected', { headers: { Host: H, Cookie: cookie } });
    assert.equal(allowedRead.status, 200);
    // 独立远程模式：未支持的 3 个功能明确 403 disabled（不再 404 / 不回环回地址）
    for (const pp of ['/api/prompt-craft/html', '/api/roulette/html', '/api/manga/url']) {
      const dr = await req(p, pp, { headers: { Host: H, Cookie: cookie } });
      assert.equal(dr.status, 403, pp); assert.ok(dr.body.includes('FEATURE_DISABLED'), pp);
    }
    ok('remote permission isolation: /api/remove, /api/scan, /api/presets write -> 403 LOCAL_ONLY; read allowed; disabled features 403');

    const lo = await req(p, '/api/auth/logout', { method: 'POST', headers: { Host: H, Cookie: cookie, 'Content-Type': 'application/json' }, body: '{}' });
    assert.equal(lo.status, 200); assert.ok(String(lo.headers['set-cookie'] || '').includes('Max-Age=0'));
    const afterLogout = await req(p, '/api/items', { headers: { Host: H, Cookie: cookie } });
    assert.equal(afterLogout.status, 401);
    ok('logout destroys session and clears cookie');

    const guess = await req(p, '/api/comfy/object_info', { headers: { Host: H, Cookie: cookie } });
    assert.equal(guess.status, 401);
    const lr3 = await req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json', 'X-Forwarded-For': '10.9.9.6' }, body: JSON.stringify({ password: PASSWORD }) });
    const c3 = String(lr3.headers['set-cookie'] || '').split(';')[0];
    const guess2 = await req(p, '/api/comfy/object_info', { headers: { Host: H, Cookie: c3 } });
    assert.equal(guess2.status, 404);
    ok('authenticated unknown /api/comfy/* path -> 404 (no generic ComfyUI proxy)');
  } finally { stopServer(s.child); }
}

console.log('\nALL PASS: ' + pass);
fs.rmSync(TMP, { recursive: true, force: true });
