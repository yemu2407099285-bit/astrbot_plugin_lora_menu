// _core/tests/hardening.test.mjs — 审计整改静态回归（grep 级，零依赖）
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.dirname(HERE);
const PLUGIN = path.dirname(CORE);
const read = (p) => fs.readFileSync(p, 'utf8');
let n = 0; const ok = (s) => { n++; console.log('  PASS ' + s); };

const gallery = read(path.join(CORE, 'gallery.mjs'));
assert.ok(!gallery.includes('public, max-age'));
assert.ok(gallery.includes('private, no-store'));
ok('gallery image responses private, no-store');
const sw = read(path.join(PLUGIN, 'views/lora-menu/sw.js'));
assert.ok(sw.includes('const SHELL = new Set(['));
assert.ok(sw.includes('/manifest.json') && !sw.includes("pathname.startsWith('/api/')"));
ok('sw only explicit public shell allowlist');
const lm = read(path.join(PLUGIN, 'views/lora-menu/index.html'));
for (const s of ['#mobileActionBar{display:none}', 'stopAllBusinessPolling', "b.style.display = 'block'", 'clearBusinessCaches', '__SERAPH_STANDALONE__']) assert.ok(lm.includes(s), s);
ok('lora-menu: mobile bar hidden desktop + logout/expiry/standalone guards');
const pc = read(path.join(PLUGIN, 'views/prompt-craft/index.html'));
assert.ok(pc.includes('seraph-auth-expired')); assert.ok(pc.includes('@media (max-width: 768px)'));
ok('prompt-craft auth-expired + mobile css');
const login = read(path.join(PLUGIN, 'views/lora-menu/login.html'));
assert.ok(login.includes('u.origin !== location.origin'));
ok('login redirect same-origin validation');
const server = read(path.join(CORE, 'server.mjs'));
const ra = read(path.join(CORE, 'remote-auth.mjs'));
for (const s of ['isLocalOperator', 'isLocalOnlyBlocked', 'API_METHOD_RULES', 'GEN_MAX_ACTIVE', 'GEN_QUEUE_TIMEOUT_MS']) assert.ok(server.includes(s), s);
for (const s of ['LORA_MENU_TRUSTED_PROXIES', 'hashPasswordScrypt', 'timingSafeEqual']) assert.ok(ra.includes(s), s);
assert.ok(server.includes('EADDRINUSE'));
ok('server: permission gate / method / generation limit / binding error');
const ANDROID = process.env.SERAPH_ANDROID_DIR || '';
if (ANDROID) {
  const readApp = rel => read(path.join(ANDROID, 'app', rel));
  const ma = readApp('src/main/java/com/seraph/mobile/MainActivity.java');
  for (const s of ['setAcceptThirdPartyCookies(webView, false)', 'setAllowFileAccess(false)', 'setAllowUniversalAccessFromFileURLs(false)', 'shouldInterceptRequest', 'isForMainFrame']) assert.ok(ma.includes(s), s);
  const net = readApp('src/main/java/com/seraph/mobile/NetPolicy.java');
  assert.ok(net.includes('100.64') && net.includes('isAllowedForServer'));
  ok('Android: origin gate / no third party cookie / file access off');
  const manifest = readApp('src/main/AndroidManifest.xml');
  assert.ok(!manifest.includes('usesCleartextTraffic'));
  ok('Android manifest: no global usesCleartextTraffic attribute');
  const gradle = readApp('build.gradle');
  assert.ok(gradle.includes('gradle.taskGraph.whenReady') && gradle.includes('SERAPH_VERSION_CODE'));
  ok('Android build: release signature fail gate + version code env');
} else {
  console.log('  SKIP Android (SERAPH_ANDROID_DIR not set)');
}

console.log('HARDENING PASS: ' + n);
