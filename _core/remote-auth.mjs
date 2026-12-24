// _core/remote-auth.mjs — 绘图终端「安全远程接入」核心（零第三方依赖）
//
// 设计约束：
//   - 不设置 LORA_MENU_HOST（默认 127.0.0.1）时，所有判断都退化为旧的本机校验，本机默认行为完全不变。
//   - 只要绑定地址不是本机回环地址，就强制启用口令登录；没有口令不允许启动（见 server.mjs 顶部）。
//   - 口令存储统一为 scrypt（每口令独立 16 字节随机盐），不保存、不打印明文。
//   - 会话 Token 用 crypto.randomBytes(32) 生成，放内存 Map，退出即销毁，重启自动失效。
//   - 只有显式列入 LORA_MENU_TRUSTED_PROXIES 的 socket 对端，才允许它的 X-Forwarded-For /
//     CF-Connecting-IP / X-Forwarded-Proto 被采信；默认只认真实 socket 对端地址。

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { fileURLToPath } from 'node:url';

export const SESSION_COOKIE = 'lm_session';
export const PASSWORD_MIN_LENGTH = 12;
export const PASSWORD_MAX_LENGTH = 256;

const LOOPBACK_NAMES = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);
const DEFAULT_SESSION_HOURS = 12;
const DEFAULT_MAX_SESSIONS = 32;
const MAX_LOGIN_FAILS = 5;              // 同一来源 10 分钟内失败 5 次 → 锁 15 分钟
const FAIL_WINDOW_MS = 10 * 60 * 1000;
const LOCK_MS = 15 * 60 * 1000;
const MAX_TRACKED_KEYS = 4096;
const GLOBAL_MAX_LOGIN_FAILS = 40;      // 全站 10 分钟失败 40 次 → 全站锁 5 分钟（防换 IP 分布式撞库）
const GLOBAL_FAIL_WINDOW_MS = 10 * 60 * 1000;
const GLOBAL_LOCK_MS = 5 * 60 * 1000;

// scrypt 参数（OWASP 推荐量级；每个口令独立随机盐，存储串自带参数便于日后升级）
const SCRYPT_N = 32768;
const SCRYPT_R = 8;
const SCRYPT_P = 1;
const SCRYPT_KEYLEN = 32;
const SCRYPT_MAXMEM = 128 * 1024 * 1024;

export function isLoopbackBind(host) {
  return LOOPBACK_NAMES.has(String(host || '').trim().toLowerCase());
}

export function validatePassword(value) {
  if (typeof value !== 'string') return { ok: false, error: '口令必须是字符串' };
  if (value.length < PASSWORD_MIN_LENGTH) return { ok: false, error: `口令至少 ${PASSWORD_MIN_LENGTH} 位` };
  if (value.length > PASSWORD_MAX_LENGTH) return { ok: false, error: `口令最多 ${PASSWORD_MAX_LENGTH} 位` };
  if (/[\r\n\0]/.test(value)) return { ok: false, error: '口令不能包含换行或 NUL' };
  if (!value.trim()) return { ok: false, error: '口令不能是全空白' };
  return { ok: true };
}

export function hashPasswordScrypt(password) {
  const v = validatePassword(password);
  if (!v.ok) throw new Error(v.error);
  const salt = crypto.randomBytes(16);
  const hash = crypto.scryptSync(String(password), salt, SCRYPT_KEYLEN, {
    N: SCRYPT_N, r: SCRYPT_R, p: SCRYPT_P, maxmem: SCRYPT_MAXMEM,
  });
  return `scrypt$N=${SCRYPT_N},r=${SCRYPT_R},p=${SCRYPT_P}$${salt.toString('base64')}$${hash.toString('base64')}`;
}

export function parsePasswordScrypt(value) {
  const m = /^scrypt\$N=(\d+),r=(\d+),p=(\d+)\$([A-Za-z0-9+/=]+)\$([A-Za-z0-9+/=]+)$/.exec(String(value || '').trim());
  if (!m) return null;
  const N = Number(m[1]), r = Number(m[2]), p = Number(m[3]);
  if (!Number.isInteger(N) || N < 16384 || N > 1048576 || !Number.isInteger(r) || r < 1 || r > 32 || !Number.isInteger(p) || p < 1 || p > 16) return null;
  try {
    const salt = Buffer.from(m[4], 'base64'); const hash = Buffer.from(m[5], 'base64');
    if (salt.length < 8 || hash.length < 16) return null;
    return { N, r, p, salt, hash };
  } catch { return null; }
}

export function verifyPasswordScrypt(password, verifier) {
  if (!verifier) return false;
  try {
    const got = crypto.scryptSync(String(password == null ? '' : password), verifier.salt, verifier.hash.length, {
      N: verifier.N, r: verifier.r, p: verifier.p, maxmem: SCRYPT_MAXMEM,
    });
    if (got.length !== verifier.hash.length) return false;
    return crypto.timingSafeEqual(got, verifier.hash);
  } catch { return false; }
}

/** 把 "https://Example.com:443/x" / "example.com:5179" / "*.ts.net" 归一成主机名 */
export function normalizeHostname(value) {
  let s = String(value || '').trim().toLowerCase();
  if (!s) return '';
  if (s.includes('://')) {
    try { s = new URL(s).hostname; } catch { return ''; }
  } else {
    try { s = new URL('http://' + s).hostname; } catch { return ''; }
  }
  return String(s).replace(/^\[|\]$/g, '').replace(/\.$/, '').toLowerCase();
}

export function parseAllowHosts(raw) {
  const out = [];
  const seen = new Set();
  for (const part of String(raw || '').split(',')) {
    const h = normalizeHostname(part);
    if (h && !seen.has(h)) { seen.add(h); out.push(h); }
  }
  return out;
}

// 数据目录 / 认证文件的唯一解析规则（server 与 start_remote_server.ps1 都走这里）。
//   LORA_MENU_DATA       → 数据目录（最高优先）
//   LORA_MENU_AUTH_FILE  → 认证文件（最高优先）
//   否则 AstrBot 正式数据目录（有 items.json 时）→ 插件 _core\data 旧回退
export function resolveDataDir(here, env = process.env) {
  if (env.LORA_MENU_DATA) return String(env.LORA_MENU_DATA);
  const official = path.resolve(here, '..', '..', '..', 'plugin_data', 'astrbot_plugin_lora_menu');
  const legacy = path.join(here, 'data');
  return fs.existsSync(path.join(official, 'items.json')) ? official : legacy;
}
export function resolveAuthFile(dataDir, env = process.env) {
  if (env.LORA_MENU_AUTH_FILE) return path.resolve(String(env.LORA_MENU_AUTH_FILE));
  return path.join(String(dataDir || ''), 'remote-auth.json');
}

function peerOf(req) {
  let s = String((req && req.socket && req.socket.remoteAddress) || '').trim();
  if (s.toLowerCase().startsWith('::ffff:')) s = s.slice(7);
  if (s === '::1' || s === '0:0:0:0:0:0:0:1') return '::1';
  return s;
}

function ipv4ToInt(ip) {
  const p = String(ip).split('.').map(Number);
  if (p.length !== 4 || p.some((x) => !Number.isInteger(x) || x < 0 || x > 255)) return null;
  return ((p[0] << 24) >>> 0) + (p[1] << 16) + (p[2] << 8) + p[3];
}
function isIpInCidr(ip, cidr) {
  const s = String(cidr || '').trim();
  if (!s) return false;
  const [base, bitsRaw] = s.split('/');
  if (net.isIP(ip) === 4 && net.isIP(base) === 4) {
    const b = Number(bitsRaw); if (!Number.isInteger(b) || b < 0 || b > 32) return false;
    const ipn = ipv4ToInt(ip), bn = ipv4ToInt(base); if (ipn == null || bn == null) return false;
    const mask = b === 0 ? 0 : (0xFFFFFFFF << (32 - b)) >>> 0;
    return (ipn & mask) === (bn & mask);
  }
  if (net.isIP(ip) === 6 && net.isIP(base) === 6 && (bitsRaw === undefined || bitsRaw === '128')) {
    return ip.toLowerCase() === base.toLowerCase();
  }
  return false;
}

/**
 * @param {{dataDir?:string, bindHost?:string, allowHostsRaw?:string, env?:object}} opts
 */
export function createRemoteAuth(opts = {}) {
  const env = opts.env || process.env;
  const nowMs = typeof opts.now === 'function' ? opts.now : () => Date.now();
  const bindHost = String(opts.bindHost || '127.0.0.1').trim().toLowerCase();
  const remoteBind = !isLoopbackBind(bindHost);
  const forced = /^(1|true|on|yes)$/i.test(String(env.LORA_MENU_REQUIRE_AUTH || '').trim());
  let configError = '';

  // ---------- 口令：环境变量 → 口令文件 → data/remote-auth.json ----------
  let passwordVerifier = null;
  let passwordSource = '';
  const readPlain = (t) => String(t || '').replace(/^\uFEFF/, '').replace(/\r?\n$/, '');

  const envPw = typeof env.LORA_MENU_PASSWORD === 'string' ? env.LORA_MENU_PASSWORD : '';
  if (envPw) {
    const v = validatePassword(envPw);
    if (!v.ok) configError = 'LORA_MENU_PASSWORD 不合规：' + v.error;
    else { passwordVerifier = parsePasswordScrypt(hashPasswordScrypt(envPw)); passwordSource = 'env:LORA_MENU_PASSWORD'; }
  }
  if (!passwordVerifier && !configError && env.LORA_MENU_PASSWORD_FILE) {
    try {
      const t = readPlain(fs.readFileSync(String(env.LORA_MENU_PASSWORD_FILE), 'utf8').split(/\r?\n/)[0]);
      const v = validatePassword(t);
      if (!v.ok) configError = 'LORA_MENU_PASSWORD_FILE 不合规：' + v.error;
      else { passwordVerifier = parsePasswordScrypt(hashPasswordScrypt(t)); passwordSource = 'env:LORA_MENU_PASSWORD_FILE'; }
    } catch { configError = 'LORA_MENU_PASSWORD_FILE 读不到'; }
  }
  let fileConf = null;
  let sessionStorePath = '';
  if (!passwordVerifier && !configError) {
    const cf = resolveAuthFile(opts.dataDir || '', env);
    try {
      fileConf = JSON.parse(fs.readFileSync(cf, 'utf8'));
      if (fileConf && typeof fileConf === 'object') {
        if (fileConf.password !== undefined) {
          configError = 'remote-auth.json 里不再允许明文 password 字段；请运行 start_remote_server.ps1 -SetupPassword 生成 scrypt 口令';
        } else {
          const raw = fileConf.passwordScrypt || fileConf.passwordHash || '';
          const vf = parsePasswordScrypt(raw);
          if (vf) {
            passwordVerifier = vf;
            passwordSource = 'data/remote-auth.json:passwordScrypt';
            sessionStorePath = path.join(path.dirname(cf), 'remote-sessions.json');
          }
          else if (raw) configError = 'remote-auth.json 的口令不是有效的 scrypt 存储串（请重新生成）';
        }
      }
    } catch (e) {
      if (fs.existsSync(cf)) configError = 'remote-auth.json 读不出或不是合法 JSON：' + String(e.message || e);
    }
  }

  const authRequired = remoteBind || forced || !!passwordVerifier;
  const configured = !!passwordVerifier;

  // ---------- 可信代理（只有显式名单里的 socket 对端才可信） ----------
  function parseTrusted(raw) {
    const list = [];
    const src = Array.isArray(raw) ? raw : String(raw || '').split(',');
    for (const x of src) { const s = String(x || '').trim(); if (s) list.push(s); }
    return list;
  }
  const trustedProxies = parseTrusted(
    (env.LORA_MENU_TRUSTED_PROXIES !== undefined && String(env.LORA_MENU_TRUSTED_PROXIES).trim())
      ? env.LORA_MENU_TRUSTED_PROXIES
      : (fileConf && fileConf.trustedProxies) || ''
  );
  function isTrustedProxy(peer) { return trustedProxies.some((c) => isIpInCidr(peer, c) || peer === c); }

  // ---------- Host / Origin 白名单 ----------
  const hostSet = new Set(parseAllowHosts(opts.allowHostsRaw || ''));
  if (bindHost && bindHost !== '0.0.0.0' && bindHost !== '::' && bindHost !== '[::]') hostSet.add(bindHost.replace(/^\[|\]$/g, ''));
  for (const h of ['127.0.0.1', 'localhost', '::1']) hostSet.add(h);

  function hostnameMatch(hostname) {
    if (hostSet.has(hostname)) return true;
    for (const a of hostSet) {
      if (a.startsWith('*.') && hostname.endsWith(a.slice(1)) && hostname.length > a.length - 1) return true;
    }
    return false;
  }

  function hostAllowed(hostHeader, localPort) {
    const host = String(hostHeader || '').trim().toLowerCase();
    if (!host) return false;
    if (!authRequired) {
      // 完全沿用改造前那行：只认 127.0.0.1 / localhost / [::1] 加本端口。
      return ['127.0.0.1', 'localhost', '[::1]'].some((h) => host === h + ':' + localPort);
    }
    let parsed;
    try { parsed = new URL('http://' + host); } catch { return false; }
    const hn = normalizeHostname(parsed.hostname);
    if (!hn) return false;
    const port = parsed.port ? Number(parsed.port) : '';
    if (LOOPBACK_NAMES.has(hn)) return !port || port === Number(localPort);
    if (!hostnameMatch(hn)) return false;
    return true;
  }

  function originAllowed(origin, hostHeader) {
    if (!origin) return true;
    const host = String(hostHeader || '').trim().toLowerCase();
    if (!authRequired) return origin === 'http://' + host;   // 旧逻辑原样保留
    try {
      const u = new URL(origin);
      if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
      return u.host.toLowerCase() === host;
    } catch { return false; }
  }

  // ---------- 公开（未登录可访问）的静态资源与健康检查 ----------
  const PUBLIC_GET = new Set(['/', '/index.html', '/m', '/m.html', '/m-app', '/m-lite', '/mobile-skin.css', '/login.html', '/manifest.json', '/manifest.webmanifest', '/sw.js', '/favicon.ico', '/api/health', '/api/auth/session', '/api/auth/status']);
  function isPublicPath(method, pathname) {
    if (method === 'GET' || method === 'HEAD') {
      if (PUBLIC_GET.has(pathname)) return true;
      if (pathname.startsWith('/icons/')) return true;
    }
    return pathname === '/api/auth/login' || pathname === '/api/auth/logout';
  }

  // ---------- 会话（仅存 sha256(token) 到 remote-sessions.json，重启不掉登录） ----------
  const sessions = new Map();
  const hashToken = (t) => crypto.createHash('sha256').update(String(t)).digest('hex');
  const hoursRaw = Number((fileConf && fileConf.sessionHours) || env.LORA_MENU_SESSION_HOURS || DEFAULT_SESSION_HOURS);
  const sessionTtlMs = Math.max(1, Math.min(8760, Number.isFinite(hoursRaw) ? hoursRaw : DEFAULT_SESSION_HOURS)) * 3600 * 1000;
  const maxSessionsRaw = Number((fileConf && fileConf.maxSessions) || env.LORA_MENU_MAX_SESSIONS || DEFAULT_MAX_SESSIONS);
  const maxSessions = Math.max(1, Math.min(1000, Number.isFinite(maxSessionsRaw) ? Math.floor(maxSessionsRaw) : DEFAULT_MAX_SESSIONS));

  function loadPersistedSessions() {
    if (!sessionStorePath || opts.persistSessions === false) return;
    try {
      if (!fs.existsSync(sessionStorePath)) return;
      const doc = JSON.parse(fs.readFileSync(sessionStorePath, 'utf8'));
      const now = nowMs();
      if (doc && doc.sessions && typeof doc.sessions === 'object') {
        for (const [h, exp] of Object.entries(doc.sessions)) {
          if (/^[0-9a-f]{64}$/.test(h) && Number(exp) > now) sessions.set(h, { exp: Number(exp) });
        }
      }
    } catch {}
  }
  function savePersistedSessions() {
    if (!sessionStorePath || opts.persistSessions === false) return;
    try {
      const obj = {};
      for (const [h, v] of sessions) obj[h] = v.exp;
      fs.writeFileSync(sessionStorePath, JSON.stringify({ updatedAt: nowMs(), sessions: obj }), 'utf8');
    } catch {}
  }
  loadPersistedSessions();

  function purge() {
    const now = nowMs();
    let changed = false;
    for (const [k, v] of sessions) if (!v || v.exp <= now) { sessions.delete(k); changed = true; }
    if (changed) savePersistedSessions();
  }
  function issueSession() {
    purge();
    while (sessions.size >= maxSessions) {
      let oldest = null, oldestExp = Infinity;
      for (const [k, v] of sessions) { if (v.exp < oldestExp) { oldest = k; oldestExp = v.exp; } }
      if (!oldest) break;
      sessions.delete(oldest);
    }
    const token = crypto.randomBytes(32).toString('base64url');
    const exp = nowMs() + sessionTtlMs;
    sessions.set(hashToken(token), { exp });
    savePersistedSessions();
    return { token, maxAgeSec: Math.floor(sessionTtlMs / 1000) };
  }
  function tokenFromRequest(req) {
    const h = String((req && req.headers && req.headers.cookie) || '');
    for (const part of h.split(';')) {
      const i = part.indexOf('=');
      if (i < 0) continue;
      if (part.slice(0, i).trim() === SESSION_COOKIE) return part.slice(i + 1).trim();
    }
    return '';
  }
  function isAuthenticated(req) {
    if (!authRequired) return true;
    const token = tokenFromRequest(req);
    if (!token) return false;
    const h = hashToken(token);
    const s = sessions.get(h);
    if (!s) return false;
    if (s.exp <= nowMs()) { sessions.delete(h); savePersistedSessions(); return false; }
    return true;
  }
  function destroySession(req) {
    const token = tokenFromRequest(req);
    if (token) { sessions.delete(hashToken(token)); savePersistedSessions(); }
  }
  function isSecureRequest(req) {
    if (req && req.socket && req.socket.encrypted) return true;
    if (!isTrustedProxy(peerOf(req))) return false;
    const xfp = String((req && req.headers && req.headers['x-forwarded-proto']) || '').split(',')[0].trim().toLowerCase();
    return xfp === 'https';
  }
  function cookieFor(req, token, maxAgeSec) {
    const p = [`${SESSION_COOKIE}=${token}`, `Max-Age=${maxAgeSec}`, 'Path=/', 'HttpOnly', 'SameSite=Lax'];
    if (isSecureRequest(req)) p.push('Secure');
    return p.join('; ');
  }
  function clearCookieFor(req) {
    const p = [`${SESSION_COOKIE}=`, 'Max-Age=0', 'Path=/', 'HttpOnly', 'SameSite=Lax'];
    if (isSecureRequest(req)) p.push('Secure');
    return p.join('; ');
  }

  // ---------- 登录失败限速（按 socket 对端；全局兜底） ----------
  const failures = new Map();
  const globalFail = { first: 0, count: 0, until: 0 };

  function clientKey(req) {
    const peer = peerOf(req);
    if (!isTrustedProxy(peer)) return peer || 'unknown';   // 默认只信真实 socket 对端
    const h = (req && req.headers) || {};
    const cf = String(h['cf-connecting-ip'] || '').trim();
    if (cf) return cf;
    const xf = String(h['x-forwarded-for'] || '').split(',')[0].trim();
    if (xf) return xf;
    return peer;
  }
  function lockedFor(key) {
    const now = nowMs();
    let remain = 0;
    const e = failures.get(key);
    if (e) {
      if (e.until && e.until > now) remain = Math.max(remain, Math.ceil((e.until - now) / 1000));
      else if (e.until) failures.delete(key);
    }
    if (globalFail.until > now) remain = Math.max(remain, Math.ceil((globalFail.until - now) / 1000));
    return remain;
  }
  function noteFailure(key) {
    const now = nowMs();
    let e = failures.get(key);
    if (!e || !e.first || now - e.first > FAIL_WINDOW_MS) e = { first: now, count: 0, until: 0 };
    e.count += 1;
    if (e.count >= MAX_LOGIN_FAILS) { e.until = now + LOCK_MS; e.count = 0; e.first = now; }
    failures.set(key, e);
    if (globalFail.until <= now && (!globalFail.first || now - globalFail.first > GLOBAL_FAIL_WINDOW_MS)) { globalFail.first = now; globalFail.count = 0; }
    if (globalFail.until <= now) {
      globalFail.count += 1;
      if (globalFail.count >= GLOBAL_MAX_LOGIN_FAILS) { globalFail.until = now + GLOBAL_LOCK_MS; globalFail.count = 0; globalFail.first = now; }
    }
    if (failures.size > MAX_TRACKED_KEYS) {
      for (const [k, v] of failures) { if (!v.until || v.until < now) failures.delete(k); if (failures.size <= MAX_TRACKED_KEYS) break; }
    }
    const remain = lockedFor(key);
    return { locked: remain > 0, retryAfter: remain };
  }
  function clearFailures(key) { failures.delete(key); }

  function checkPassword(input) { return verifyPasswordScrypt(input, passwordVerifier); }

  // ---------- 是否「本机操作者」：只有直连本机回环且 Host 也是回环才算 ----------
  function isLocalOperator(req) {
    const peer = peerOf(req);
    if (!(peer === '127.0.0.1' || peer === '::1')) return false;
    let hostname = '';
    try { hostname = normalizeHostname(new URL('http://' + String((req && req.headers && req.headers.host) || '')).hostname || ''); } catch {}
    if (!LOOPBACK_NAMES.has(hostname)) return false;
    if (req.headers && (req.headers['cf-connecting-ip'] || req.headers['x-forwarded-for'] || req.headers['x-forwarded-proto'])) return false;
    return true;
  }

  return {
    remoteBind,
    authRequired,
    configured,
    configError,
    passwordSource,
    sessionTtlMs,
    maxSessions,
    allowedHosts: [...hostSet],
    trustedProxies,
    hostAllowed,
    originAllowed,
    isPublicPath,
    issueSession,
    isAuthenticated,
    destroySession,
    cookieFor,
    clearCookieFor,
    isSecureRequest,
    isTrustedProxy,
    clientKey,
    lockedFor,
    noteFailure,
    clearFailures,
    checkPassword,
    isLocalOperator,
    sessionCount: () => sessions.size,
    _sessions: sessions,
  };
}

// CLI（server 与 start_remote_server.ps1 共用同一解析）:
//   node remote-auth.mjs print-paths            → {dataDir,authFile}
//   node remote-auth.mjs hash-password-file <f> → UTF-8 无 BOM 口令文件 → scrypt 串（Windows PowerShell 5.1 安全）
//   node remote-auth.mjs hash-password          全 stdin（必须自行保证 UTF-8，不用于 PS5 管道）
//   node remote-auth.mjs validate-password-file <f>
if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url))) {
  const cmd = process.argv[2] || '';
  try {
    if (cmd === 'print-paths') {
      const here = path.dirname(fileURLToPath(import.meta.url));
      const dataDir = resolveDataDir(here, process.env);
      const authFile = resolveAuthFile(dataDir, process.env);
      process.stdout.write(JSON.stringify({ ok: true, dataDir, authFile }));
      process.exit(0);
    }
    const fileArg = process.argv[3] || '';
    const fromFile = cmd.endsWith('-file');
    if (fromFile && !fileArg) throw new Error('缺少口令文件路径');
    let data = fs.readFileSync(fromFile ? fileArg : 0, 'utf8');
    if (data.charCodeAt(0) === 0xFEFF) data = data.slice(1);
    if (!fromFile) data = data.replace(/\r?\n$/, '');
    if (cmd === 'hash-password' || cmd === 'hash-password-file') {
      const v = validatePassword(data); if (!v.ok) throw new Error(v.error);
      process.stdout.write(JSON.stringify({ ok: true, passwordScrypt: hashPasswordScrypt(data) }));
    } else if (cmd === 'validate-password' || cmd === 'validate-password-file') {
      const v = validatePassword(data); process.stdout.write(JSON.stringify(v));
    } else {
      console.error('usage: node remote-auth.mjs <print-paths|hash-password-file|validate-password-file|hash-password|validate-password>'); process.exit(2);
    }
  } catch (e) { process.stdout.write(JSON.stringify({ ok: false, error: String(e.message || e) })); process.exitCode = 1; }
}
