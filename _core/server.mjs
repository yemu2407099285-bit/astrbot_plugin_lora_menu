// lora 菜单 —— 本机小服务
// 起法：双击 起服务.bat，或者 node server.mjs
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { execFile, execFileSync, spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createRemoteAuth, resolveDataDir } from './remote-auth.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
// —— 独立部署：外部目录全部可被环境变量覆盖，插件自带一份 data，不再依赖别处的服务 ——
// prompt-lib 优先找插件自带的，没有才回落到开发目录
// 数据目录：优先显式 LORA_MENU_DATA；否则用 AstrBot 正式数据目录（instance\core\data\plugin_data\...），
// 这就是桌面端 items / 预设所在的位置。只有实在找不到时才回落插件自带 _core\data。
// AstrBot 更新插件是整目录替换，_core\data 里的东西留不住。
// 解析规则与 start_remote_server.ps1 共用 remote-auth.mjs: resolveDataDir()（见 P0-1）。
const DATA = resolveDataDir(HERE);

const EXT_PROMPT_LIB = process.env.LORA_MENU_PROMPT_LIB
  || (fs.existsSync(path.join(HERE, 'prompt-lib'))
    ? path.join(HERE, 'prompt-lib')
    : path.join(DATA, 'prompt-lib'));
const EXT_LORAS = process.env.LORA_MENU_LORAS || '';
const EXT_COMFY_ROOT = process.env.LORA_MENU_COMFY_ROOT || '';
const EXT_COMFY = process.env.LORA_MENU_COMFY || 'http://127.0.0.1:8188';
const EXT_WB_DATA = process.env.LORA_MENU_WB_DATA
  || (fs.existsSync(path.join(HERE, 'wb-data'))
    ? path.join(HERE, 'wb-data')
    : path.join(DATA, 'wb-data'));

// 图库：本地出图目录（优先环境变量，否则落回 ComfyUI/output 或插件数据 out 目录）
const GALLERY_DIR = process.env.LORA_MENU_GALLERY_DIR
  || ((EXT_COMFY_ROOT && fs.existsSync(path.join(EXT_COMFY_ROOT, 'output'))) ? path.join(EXT_COMFY_ROOT, 'output') : path.join(DATA, 'out'));
// 图库、预设和模型预览使用同一套查找规则。
const FFMPEG = [
  process.env.LORA_MENU_FFMPEG, process.env.FFMPEG_PATH,
  process.platform === 'win32' && path.join(HERE, 'bin', 'ffmpeg.exe'),
  path.join(os.homedir(), '.dsh', 'tools', 'ffmpeg', 'bin', 'ffmpeg.exe'),
].find(f => f && fs.existsSync(f)) || 'ffmpeg';
const gallery = createGallery({ root: GALLERY_DIR, dataDir: DATA, send, body, ffmpegCmd: FFMPEG });
const ITEMS_F = path.join(DATA, 'items.json');
const ACCEL_F = path.join(DATA, 'auto_accel.json');
const SEL_F = path.join(DATA, 'selected.json');
const PRESETS_F = path.join(DATA, 'presets.json');
const REMOVED_F = path.join(DATA, 'removed.json');   // 从菜单删掉的，别再扫回来
const THUMBS = path.join(DATA, 'thumbs');
const PORT = Number(process.env.LORA_MENU_PORT || 5179);

// ─── 安全远程接入（默认完全关闭：不设 LORA_MENU_HOST 就是原来的 127.0.0.1 本机模式）───
// LORA_MENU_HOST=0.0.0.0 / Tailscale IP 时才启用；非回环绑定必须配置口令，否则拒绝启动。
// 口令/会话/限速见 _core/remote-auth.mjs：crypto.randomBytes(32) 会话 Token、crypto.timingSafeEqual 口令摘要比对、
// Cookie 为 HttpOnly + SameSite=Lax（HTTPS / X-Forwarded-Proto: https 下自动加 Secure）。
const BIND_HOST = String(process.env.LORA_MENU_HOST || '127.0.0.1').trim() || '127.0.0.1';
const remoteAuth = createRemoteAuth({
  dataDir: DATA,
  bindHost: BIND_HOST,
  allowHostsRaw: process.env.LORA_MENU_ALLOW_HOSTS || '',
});
if (remoteAuth.configError) {
  console.error('[安全远程接入] 口令配置无效，已拒绝启动：' + remoteAuth.configError);
  console.error('  请运行 start_remote_server.ps1 -SetupPassword，或设 LORA_MENU_PASSWORD（12–256 位、无换行）。');
  process.exit(1);
}
if (remoteAuth.authRequired && !remoteAuth.configured) {
  console.error('[安全远程接入] 已拒绝启动：' + (remoteAuth.remoteBind ? ('LORA_MENU_HOST=' + BIND_HOST + ' 不是本机回环地址') : '已开启 LORA_MENU_REQUIRE_AUTH') + '，但还没有设置口令。');
  console.error('  请运行 start_remote_server.ps1 -SetupPassword 生成 ' + path.join(DATA, 'remote-auth.json') + '（scrypt 存储串），或设 LORA_MENU_PASSWORD。');
  process.exit(1);
}

// ─── 单实例数据锁：同一 DATA 目录只允许一个 server.mjs 进程写入（禁止双实例并发写）───
const DATA_LOCK_FILE = path.join(DATA, '.server-instance.lock');
const DATA_LOCK_TOKEN = process.pid + '-' + Date.now() + '-' + Math.random().toString(36).slice(2);
function dataLockRead() { try { return JSON.parse(fs.readFileSync(DATA_LOCK_FILE, 'utf8')); } catch (e) { return null; } }
function releaseDataLock() {
  try {
    const o = dataLockRead();
    if (o && Number(o.pid) === process.pid && o.token === DATA_LOCK_TOKEN) fs.unlinkSync(DATA_LOCK_FILE);   // 所有权检查：只删自己的锁
  } catch (e) {}
}
function acquireDataLock() {
  try { fs.mkdirSync(DATA, { recursive: true }); } catch (e) {}
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const fd = fs.openSync(DATA_LOCK_FILE, 'wx');
      fs.writeFileSync(fd, JSON.stringify({ pid: process.pid, token: DATA_LOCK_TOKEN, port: PORT, host: BIND_HOST, started: Date.now() }));
      try { fs.fsyncSync(fd); } catch (e) {}
      fs.closeSync(fd);
      // 写后回读确认（崩在写到一半时能被下一个进程当作 stale 清掉）
      const chk = dataLockRead(); if (!chk || chk.token !== DATA_LOCK_TOKEN) throw new Error('lock verify');
      process.once('exit', releaseDataLock);
      for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP']) { try { process.once(sig, () => { releaseDataLock(); process.exit(0); }); } catch (e) {} }
      return true;
    } catch (e) {
      if (e.code !== 'EEXIST') { if (e.message === 'lock verify') continue; console.error('[启动失败] 无法创建数据目录锁：' + e.message); process.exit(1); }
      let beforeRaw = (() => { try { return fs.readFileSync(DATA_LOCK_FILE, 'utf8'); } catch (x) { return ''; } })();
      // 空文件/半写 JSON：可能是另一个进程刚 open 还没 write（并发启动窗口），先给 400ms，再读；仍不可解析才当 stale
      for (let w = 0; w < 8 && !String(beforeRaw || '').trim(); w++) { const e = Date.now() + 50; while (Date.now() < e) {} try { beforeRaw = fs.readFileSync(DATA_LOCK_FILE, 'utf8'); } catch (x) {} }
      let owner = null; try { owner = JSON.parse(beforeRaw); } catch (e2) {}
      for (let w = 0; w < 8 && !owner && String(beforeRaw || '').trim(); w++) { const e = Date.now() + 50; while (Date.now() < e) {} try { beforeRaw = fs.readFileSync(DATA_LOCK_FILE, 'utf8'); owner = JSON.parse(beforeRaw); } catch (e2) {} }
      if (!owner) {
        // 空文件/坏文件：不是“活锁”，删掉让本轮重新抢（异常退出留下的空壳也能恢复）
        try { const nowRaw = fs.readFileSync(DATA_LOCK_FILE, 'utf8'); if (nowRaw === beforeRaw) fs.unlinkSync(DATA_LOCK_FILE); } catch (e2) {}
        continue;
      }
      let alive = false;
      if (Number(owner.pid) > 0) {
        try { process.kill(Number(owner.pid), 0); alive = true; }
        catch (e2) { if (e2.code === 'EPERM') alive = true; }
      }
      if (alive && Number(owner.pid) !== process.pid) {
        console.error('[启动失败] 数据目录已被另一个 server.mjs 进程占用（pid=' + owner.pid + '）：' + DATA);
        console.error('  禁止双实例并发写同一份数据。请先停掉已运行的服务，或给它指定另一份 LORA_MENU_DATA。');
        process.exit(1);
      }
      // stale：只有内容仍是刚才读到的同一份才删（防并发误删新主）
      try { const nowRaw = fs.readFileSync(DATA_LOCK_FILE, 'utf8'); if (nowRaw === beforeRaw) fs.unlinkSync(DATA_LOCK_FILE); } catch (e2) {}
    }
  }
  console.error('[启动失败] 无法获得数据目录锁：' + DATA_LOCK_FILE); process.exit(1);
}
acquireDataLock();

let HAS_FF = FFMPEG !== 'ffmpeg';
if (!HAS_FF) {
  try {
    execFileSync(FFMPEG, ['-version'], { timeout: 3000, stdio: 'ignore', windowsHide: true });
    HAS_FF = true;
  } catch {}
}
// 缩略图缓存目录（和上传的图放一起，但名字带 .thumb 后缀区分开）
const TCACHE = path.join(THUMBS, '_cache');
const GALLERY = process.env.LORA_MENU_GALLERY || process.env.LORA_GALLERY_DIR
  || path.join(DATA, 'preset-gallery');

// 一个预设一个文件夹（用预设名，爸在资源管理器里能直接对号入座）
// 里面放几张都行，文件名就是顺序
const IMG_EXT = ['.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'];
function galleryDir(p) {
  const nm = String(p.name || p.id || '').replace(/[\\/:*?"<>|]/g, '_').trim();
  if (!nm || nm.includes('&')) throw Error('非法预设名');
  return childPath(GALLERY,nm);
}
function safeFile(name) {
  const b = path.basename(String(name || '').replace(/\\/g, '/')).replace(/[\\/:*?"<>|]/g, '_').trim();
  return /[. ]$/.test(b) ? '' : b;
}
function galleryList(p) {
  const dir = galleryDir(p);
  let names = [];
  try { names = fs.readdirSync(dir); } catch { names = []; }
  const out = [];
  for (const n of names) {
    if (!IMG_EXT.includes(path.extname(n).toLowerCase())) continue;
    let st = null;
    try { st = fs.statSync(childPath(dir, n)); } catch { continue; }
    if (!st.isFile()) continue;
    out.push({ file: n, v: Math.round(st.mtimeMs), size: st.size });
  }
  out.sort((a, b) => a.file.localeCompare(b.file, 'zh', { numeric: true }));
  return out;
}
// 上一版只存一张、扔在 data/thumbs/_presets/ 里，启动时搬进新目录
function clearPresetImages(preset) {
  const dir = galleryDir(preset);
  for (const {file} of galleryList(preset)) fs.unlinkSync(childPath(dir,file));
  try { fs.rmdirSync(dir); } catch (e) { if (!['ENOENT','ENOTEMPTY'].includes(e.code)) throw e; }
}
function migrateOldThumbs() {
  const doc = readJSON(PRESETS_F, { presets: [] });
  let moved = 0;
  for (const p of (Array.isArray(doc.presets) ? doc.presets : [])) {
    if (!p.thumb) continue;
    const src = p.thumb;
    if (!fs.existsSync(src)) { delete p.thumb; continue; }
    try {
      const dir = galleryDir(p);
      if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
      let name = safeFile(path.basename(src)) || (p.id + path.extname(src));
      let dest = path.join(dir, name);
      if (fs.existsSync(dest) && path.resolve(dest) !== path.resolve(src)) {
        const ex = path.extname(name), base = name.slice(0, name.length - ex.length);
        let i = 2;
        while (fs.existsSync(path.join(dir, base + '-' + i + ex))) i++;
        dest = path.join(dir, base + '-' + i + ex);
      }
      if (path.resolve(dest) !== path.resolve(src)) {
        fs.copyFileSync(src, dest);       // 跨盘不能 rename，只能拷完再删
        try { fs.unlinkSync(src); } catch {}
      }
      moved++;
      console.log('  预设图搬家：' + src + ' → ' + dest);
    } catch (e) {
      console.log('  预设图搬家失败：' + src + '（' + (e.message || e) + '）');
    }
    delete p.thumb;
    p.thumb_v = p.thumb_v || Date.now();
  }
  if (moved) writeJSON(PRESETS_F, doc);
  return moved;
}

// 提示词库（爸 2026-11-23 那份 manifest），提示词页用
const PROMPT_F = path.join(EXT_PROMPT_LIB, 'manifest-NSFW-Part01.json');
// 爸自己导进来的资源包（Gallery 导出格式，一份一个文件）
const PIMP_DIR = path.join(DATA, 'prompt-imports');
const PSEL_F = path.join(DATA, 'selected_prompt.json');
const UI_PREFS_F = path.join(DATA, 'ui-prefs.json');

function readUiPrefs() {
  const raw = readJSON(UI_PREFS_F, {});
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  const out = {};
  for (const [k, v] of Object.entries(raw)) {
    if (typeof k === 'string' && typeof v === 'string') out[k] = v;
  }
  return out;
}
function uiPrefsInlineScript() {
  const json = JSON.stringify(readUiPrefs())
    .replace(/</g, '\\u003c')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
  return `<script id="seraph-ui-prefs-init">window.__SERAPH_UI_PREFS__=${json};</script>`;
}
function saveUiPrefsPatch(patch) {
  const cur = readUiPrefs();
  if (patch && patch.set && typeof patch.set === 'object' && !Array.isArray(patch.set)) {
    for (const [k, v] of Object.entries(patch.set)) {
      const key = String(k || '');
      if (!key || key.length > 120 || key.startsWith('seraph:remote')) continue;
      if (v === null || v === undefined) { delete cur[key]; continue; }
      const val = String(v);
      if (val.length > 65536) continue;
      cur[key] = val;
    }
  }
  if (patch && Array.isArray(patch.remove)) {
    for (const k of patch.remove) {
      const key = String(k || '');
      if (key) delete cur[key];
    }
  }
  const keys = Object.keys(cur);
  if (keys.length > 200) throw new Error('偏好项数量超出上限');
  const serialized = JSON.stringify(cur);
  if (serialized.length > 524288) throw new Error('偏好存档体积超出上限');
  writeJSON(UI_PREFS_F, cur);
  return cur;
}

// 提示词页的数据源 = 内置那份 + imported/ 下所有包
function promptFiles() {
  const out = [PROMPT_F];
  for (const dir of [path.join(EXT_PROMPT_LIB, 'imported'), PIMP_DIR]) {
    if (!fs.existsSync(dir)) continue;
    for (const n of fs.readdirSync(dir).sort()) if (/\.json$/i.test(n)) out.push(path.join(dir, n));
  }
  return out;
}

// 3.6 万条的大文件不能每次请求都重读，靠 mtime 判断要不要重载
function promptStamp() {
  let s = 0;
  for (const f of promptFiles()) { try { s += fs.statSync(f).mtimeMs; } catch (e) { } }
  return s;
}
let PSTAMP = 0;
function reloadPromptsIfChanged() {
  const st = promptStamp();
  if (st !== PSTAMP) { PSTAMP = st; reloadPrompts(); }
}

// ComfyUI 真正读 lora 的目录。外面的目录必须挂 junction 进来才认。
const LORAS = EXT_LORAS || (EXT_COMFY_ROOT ? path.join(EXT_COMFY_ROOT, 'models', 'loras') : '');
function requireLoraRoot() {
  if (!LORAS || !path.isAbsolute(LORAS) || !fs.statSync(LORAS, {throwIfNoEntry:false})?.isDirectory())
    throw Error('请在插件配置中填写有效的 comfy_root 或 loras_dir，保存并重载插件');
}
const EXT = new Set(['.safetensors', '.pt', '.ckpt']);

const MIME = {
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
  '.webp': 'image/webp', '.gif': 'image/gif', '.json': 'application/json; charset=utf-8',
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
};

function readJSON(f, dflt) {
  try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return dflt; }
}
function writeJSON(f, v) {
  atomic(f, JSON.stringify(v, null, 1), 'utf8');
}

let ITEMS = [];
let ACCEL = [];
let BY_ID = new Map();

// 提示词库：PLIST 只留名字/分类/长度，PLEN 里存整段，取的时候再给
let PCATS = [];
let PLIST = [];
let PBY = new Map();
let PDUPS = 0;      // 撞名被加后缀的条数
// 中文对照：{ "条名": "中文" }，增量补，不动原 manifest
const ZH_F = path.join(EXT_PROMPT_LIB, 'zh.json');
let ZH = {};
const ZH_AUTO = path.join(DATA, 'translations.json');
function reloadZh() {
  ZH = readJSON(ZH_F, {});
  for (const [key, val] of Object.entries(readJSON(ZH_AUTO, {}))) {
    if (!zhText(key) || [1, 2].includes(zhAuto(key))) ZH[key] = val;
  }
}
// zh.json 一个值可能是裸字符串（人工写的）或 {t,a} 对象（a=1 表示机器翻的）
function zhText(name) {
  const v = ZH[name];
  if (!v) return '';
  if (typeof v === 'string') return v;
  return (v && typeof v.t === 'string') ? v.t : '';
}
// a 的真实值要原样传出去：0/缺=手写，1=旧机翻，2=词表拼接，3=人工整段译
function zhAuto(name) {
  const v = ZH[name];
  if (typeof v === 'string') return 0;
  return (v && typeof v === 'object' && v.a) ? v.a : 0;
}

// 短语词表：phrase_zh.json 的 map，键是 norm 过的短语（小写、去括号、非字母数字转空格）
const TAG_F = path.join(EXT_PROMPT_LIB, 'phrase_zh.json');
let TAGM = {};
function reloadTag() {
  const j = readJSON(TAG_F, null);
  TAGM = (j && j.map) ? j.map : {};
}
function normSeg(s) {
  return String(s || '').toLowerCase()
    .replace(/\([^)]*\)/g, '')
    .replace(/[^a-z0-9 ,'\-]/g, ' ')
    .replace(/\s+/g, ' ').trim();
}
// 把一条 value 按逗号切开，逐短语给出 { en, zh }。英文原样保留，中文查词表，查不到就是空串。
function pairsOf(v) {
  const out = [];
  for (const raw of String(v || '').split(/[,;\n]/)) {
    const en = raw.trim().replace(/\s+/g, ' ');
    if (en.length < 2) continue;
    const k = normSeg(en);
    if (!k) continue;
    const r = TAGM[k];
    out.push({ en, zh: (r && typeof r.zh === 'string') ? r.zh : '', src: (r && r.src) || '' });
  }
  return out;
}

function reloadPrompts() {
  reloadZh();
  reloadTag();
  const seen = new Map();          // 分类按「名字」合并：两份导出包的 categoryId 都从 cat_copy_1 起，按 id 会串成一坨
  PLIST = [];
  PBY = new Map();
  const used = new Set();          // PBY 的键必须唯一，撞名的加 ·2 ·3
  let dup = 0;
  for (const f of promptFiles()) {
    const m = readJSON(f, null);
    if (!m || !Array.isArray(m.prompts)) continue;
    const catName = new Map((m.categories || []).map(c => [c.id, String(c.name || '')]));
    for (const c of (m.categories || [])) {
      const nm = String(c.name || '').trim();
      if (nm && !seen.has(nm)) seen.set(nm, { id: nm, name: nm, count: 0 });
    }
    for (const x of m.prompts) {
      const raw = String(x.name || '').trim();
      if (!raw) continue;
      let nm = raw, k = 2;
      while (used.has(nm)) { nm = raw + ' ·' + (k++); dup++; }
      used.add(nm);
      const cn = catName.get(x.categoryId) || '未分类';
      const zt = zhText(nm);
      const za = zhAuto(nm);
      // z 只认「人工整段译」(a=3)：词表拼接(a=2)虽然也有中文，但那是病句，别让卡片当成已译
      PLIST.push({ n: nm, c: cn, l: String(x.value || '').length, z: (za === 3) ? 1 : 0, zl: zt ? zt.length : 0 });
      PBY.set(nm, { name: nm, cat: cn, value: String(x.value || '') });
      const s = seen.get(cn);
      if (s) s.count++; else seen.set(cn, { id: cn, name: cn, count: 1 });
    }
  }
  PDUPS = dup;
  PCATS = [...seen.values()].filter(c => c.count > 0).sort((a, b) => b.count - a.count);
}
reloadPrompts();

function reloadItems() {
  ITEMS = readJSON(ITEMS_F, []);
  ACCEL = readJSON(ACCEL_F, []);
  BY_ID = new Map(ITEMS.concat(ACCEL).map(it => [it.id, it]));
}
reloadItems();

// 「删过就别再冒出来」名单：只认 loader，扫目录时跳过
function removedSet() {
  const j = readJSON(REMOVED_F, { loaders: [] });
  return new Set(Array.isArray(j.loaders) ? j.loaders : []);
}

// ===== 分类：爸自己划的类目 =====
// cats.json 只存「名字」，存的是空分类也要能显示的那部分；有的分类从条目里算。
const CATS_F = path.join(DATA, 'cats.json');

function catName(s) {
  const v = String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  return v || '未分类';
}

function catExtra() {
  const j = readJSON(CATS_F, { names: [] });
  return (Array.isArray(j.names) ? j.names : []).map(catName).filter((c, i, a) => a.indexOf(c) === i);
}

function catCounts() {
  const m = new Map();
  for (const n of catExtra()) m.set(n, 0);
  for (const it of ITEMS) {
    const c = catName(it.cat);
    m.set(c, (m.get(c) || 0) + 1);
  }
  return [...m.entries()]
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh'));
}

const PRESET_THUMB_CACHE = path.join(DATA, 'preset-thumb-cache');
function send(res, code, body, type = 'application/json; charset=utf-8') {
  const headers = { 'Content-Type': type, 'Cache-Control': res.getHeader('Cache-Control') || 'no-cache' };
  let payload = body;
  const req = res.req;
  const enc = String((req && req.headers && req.headers['accept-encoding']) || '');
  const compressible = /^(?:text\/|application\/(?:json|javascript|manifest\+json))/i.test(type);
  if (compressible && /\bgzip\b/i.test(enc) && payload != null && (!req || req.method !== 'HEAD')) {
    const buf = Buffer.isBuffer(payload) ? payload : Buffer.from(String(payload), 'utf8');
    if (buf.length >= 1024) {
      payload = zlib.gzipSync(buf, { level: 6 });
      headers['Content-Encoding'] = 'gzip';
      headers['Vary'] = 'Accept-Encoding';
      headers['Content-Length'] = String(payload.length);
    }
  }
  res.writeHead(code, headers);
  res.end(payload);
}

function body(req, limit) {
  const cap = limit || 4e6;
  return new Promise((ok, no) => {
    const cs = [];
    let n = 0, dead = false;
    req.on('data', c => {
      if (dead) return;
      n += c.length;
      if (n > cap) { dead = true; no(new Error('too big')); req.destroy(); return; }
      cs.push(c);
    });
    req.on('end', () => { if (!dead) ok(Buffer.concat(cs).toString('utf8')); });
    req.on('error', no);
    req.on('aborted', () => no(new Error('aborted')));
  });
}

// 收二进制（上传预览图用），上限 12MB
function raw(req) {
  return new Promise((ok, no) => {
    const chunks = [];
    let n = 0;
    req.on('data', c => {
      n += c.length;
      if (n > 12 * 1048576) { no(new Error('图太大了，12MB 以内')); req.destroy(); return; }
      chunks.push(c);
    });
    req.on('end', () => ok(Buffer.concat(chunks)));
    req.on('error', no);
    req.on('aborted', () => no(new Error('aborted')));
  });
}

// 把一张大图缩成缩略图缓存，成功返回缓存路径，失败返回 ''
// 判据是「缓存比源新」；源图改了 mtime 一变，缓存自动作废重压
async function thumbCache(id, src) {
  if (!HAS_FF) return '';
  try {
    const st = fs.statSync(src);
    if (!st.isFile()) return '';
    // 小图（<80KB）不值得压，直接发原图
    if (st.size < 80 * 1024) return '';
    if (!fs.existsSync(TCACHE)) fs.mkdirSync(TCACHE, { recursive: true });
    const out = path.join(TCACHE, id + '.jpg');
    if (fs.existsSync(out) && fs.statSync(out).mtimeMs >= Math.max(st.mtimeMs,st.ctimeMs)) return out;
    await new Promise((resolve,reject)=>execAsync(FFMPEG, [
      '-y', '-v', 'error',
      '-i', src,
      '-vf', 'scale=160:-1',
      '-q:v', '6',
      out,
    ], { timeout: 20000, windowsHide: true, stdio: 'ignore' },err=>err?reject(err):resolve()));
    return fs.existsSync(out) ? out : '';
  } catch { return ''; }
}

const ACCEL_PAT = ['8-steps', '8steps', '8_steps', 'dmd', 'turbo'];
function isAccelName(nm) {
  const low = String(nm).toLowerCase();
  return ACCEL_PAT.some(k => low.includes(k));
}

// 递归找权重文件
function walkWeights(root, depth = 0, out = [], seenDir = new Set()) {
  if (depth > 8) return out;
  // 防环：junction 指回来会无限走
  let rk0 = '';
  try { rk0 = fs.realpathSync.native(root).toLowerCase(); } catch { rk0 = root.toLowerCase(); }
  if (seenDir.has(rk0)) return out;
  seenDir.add(rk0);
  let ents;
  try { ents = fs.readdirSync(root, { withFileTypes: true }); } catch { return out; }
  for (const e of ents) {
    if (e.name.startsWith('.') || e.name === '_trash') continue;
    const p = path.join(root, e.name);
    // junction / 软链在 withFileTypes 里既不是 isDirectory 也不是 isFile，
    // 只看 isDirectory 会把挂进来的外部目录整片漏掉 —— 这就是「删了扫不回来」的根。
    let isDir = e.isDirectory();
    if (!isDir && e.isSymbolicLink()) {
      try { isDir = fs.statSync(p).isDirectory(); } catch { isDir = false; }
    }
    if (isDir) walkWeights(p, depth + 1, out, seenDir);
    else if (EXT.has(path.extname(e.name).toLowerCase())) out.push(p);
  }
  return out;
}

const CFT_ROOT = process.env.CFT_DATA_DIR || '';
function loadCftThumbIndex() {
  const byFile = new Map(), byModelId = new Map();
  if (!CFT_ROOT) return { byFile, byModelId };
  const haDir = path.join(CFT_ROOT, 'history_assets');
  if (!fs.existsSync(haDir)) return { byFile, byModelId };
  try {
    const dhPath = path.join(CFT_ROOT, 'download_history.json');
    if (fs.existsSync(dhPath)) {
      const dh = JSON.parse(fs.readFileSync(dhPath, 'utf8'));
      for (const x of (Array.isArray(dh) ? dh : [])) {
        if (!x || !x.id || !x.filename) continue;
        const hash = createHash('sha256').update(String(x.id)).digest('hex');
        const jpg = path.join(haDir, hash + '.jpg');
        if (fs.existsSync(jpg)) {
          const fn = String(x.filename).toLowerCase();
          byFile.set(fn, jpg);
          byFile.set(path.basename(fn, path.extname(fn)), jpg);
        }
      }
    }
    for (const f of fs.readdirSync(haDir)) {
      if (!f.endsWith('.json')) continue;
      const jpg = path.join(haDir, f.slice(0, -5) + '.jpg');
      if (!fs.existsSync(jpg)) continue;
      try {
        const j = JSON.parse(fs.readFileSync(path.join(haDir, f), 'utf8'));
        const mid = String(j?.modelId || j?.id || '');
        if (mid && !byModelId.has(mid)) byModelId.set(mid, jpg);
      } catch {}
    }
  } catch {}
  return { byFile, byModelId };
}
function findCftThumb(dir, stem, itemId, idx) {
  if (!idx) return null;
  const src = idx.byFile.get(stem.toLowerCase()) || idx.byFile.get((stem + '.safetensors').toLowerCase()) || (() => {
    const ci = path.join(dir, stem + '.civitai.info');
    if (!fs.existsSync(ci)) return null;
    try {
      const j = JSON.parse(fs.readFileSync(ci, 'utf8'));
      const mid = String(j?.modelId || j?.id || '');
      return mid ? (idx.byModelId.get(mid) || null) : null;
    } catch { return null; }
  })();
  if (!src) return null;
  try {
    fs.mkdirSync(THUMBS, { recursive: true });
    const dst = path.join(THUMBS, (itemId || require_md5(stem)) + path.extname(src).toLowerCase());
    fs.copyFileSync(src, dst);
    return dst;
  } catch { return src; }
}
function findThumb(dir, stem) {
  for (const ext of ['.preview.png', '.preview.jpg', '.preview.jpeg', '.preview.webp', '.png', '.jpg', '.jpeg', '.webp']) {
    const q = path.join(dir, stem + ext);
    if (fs.existsSync(q)) return q;
  }
  return null;
}

function isInside(parent, child) {
  const r = path.relative(parent, child);
  return !!r && !r.startsWith('..') && !path.isAbsolute(r);
}
function isInsideOrSame(parent, child) { const r = path.relative(parent, child); return r === '' || (!r.startsWith('..') && !path.isAbsolute(r)); }

// P1-7 真实路径授权：所有 LoRA 文件移动/删除先按 realpath 校验，只允许
//   LORAS 根 → 以及根下一层「合法 Junction 挂载」（/api/scan 的 ensureJunction 建）的真实目录。
// 不用 lexical path 比较，避免 .. / 符号链接逃逸；合法 junction 仍能正常用（不砍用户挂载）。
function allowedLoraRealRoots() {
  const roots = new Set();
  try { roots.add(fs.realpathSync.native(LORAS).toLowerCase()); } catch {}
  try {
    for (const e of fs.readdirSync(LORAS, { withFileTypes: true })) {
      if (!e.isSymbolicLink()) continue;
      try {
        const lp = path.join(LORAS, e.name);
        if (fs.statSync(lp).isDirectory()) roots.add(fs.realpathSync.native(lp).toLowerCase());
      } catch (e2) {}
    }
  } catch (e) {}
  return roots;
}
function authorizedLoraRealPath(loader) {
  if (typeof loader !== 'string' || !loader || loader.includes('\0')) throw new Error('非法 LoRA 路径');
  const lexical = path.resolve(LORAS, loader);
  let real;
  try { real = fs.realpathSync.native(lexical); } catch (e) { throw new Error('LoRA 文件不存在'); }
  const st = fs.statSync(real);
  if (!st.isFile()) throw new Error('LoRA 路径不是文件');
  const low = real.toLowerCase();
  for (const root of allowedLoraRealRoots()) if (isInsideOrSame(root, low)) return real;
  throw new Error('LoRA 文件路径未授权（不在 LORAS 或已挂载的合法 Junction 内）');
}

// 读 lora 旁边的简介文件：先找 <stem>.json（纯文本版），再退到 .civitai.info（HTML 版）
// 读不到就回 null，让调用方自己套模板句
function readLoraInfo(dir, stem) {
  const tries = [stem + '.json', stem + '.info.json', stem + '.civitai.info', stem + '.civitai.json', 'lora.json'];
  let j = null;
  for (const nm of tries) {
    const q = path.join(dir, nm);
    let txt;
    try { if (!fs.existsSync(q)) continue; txt = fs.readFileSync(q, 'utf8'); }
    catch { continue; }
    try { j = JSON.parse(txt.replace(/^\uFEFF/, '')); break; } catch { continue; }
  }
  if (!j || typeof j !== 'object') return null;

  // civitai 的简介是 HTML，剥成一句话；顺手把 ____ / ==== 这种分隔线压掉
  const clean = s => String(s == null ? '' : s)
    .replace(/<br\s*\/?>/gi, ' ')
    .replace(/<\/(p|div|li|h[1-6])>/gi, ' ')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&').replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>').replace(/&quot;/gi, '"').replace(/&#39;/gi, "'")
    .replace(/[_=~]{4,}/g, ' ')
    .replace(/[-—–]{4,}/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  const first = (...xs) => { for (const x of xs) { if (x != null && x !== '') return x; } return ''; };

  const w = j.trainedWords || j.trained_words || j.trigger_words || j.activation_text || [];
  const trig = (Array.isArray(w) ? w : String(w).split(','))
    .map(clean).filter(Boolean)
    .filter((x, i, a) => a.indexOf(x) === i);
  const verOf = v => {
    if (v == null) return '';
    if (typeof v === 'object') return clean(first(v.name, v.version, v.id, ''));
    return clean(v);
  };
  const base = clean(first(j.baseModel, j.base_model, '', (j.version && j.version.baseModel) || ''));
  const ver = verOf(first(j.version, j.modelVersion, ''));
  const author = clean(first(
    j.creator && (j.creator.username || j.creator.name),
    j.author, j.creator_name, ''));
  let text = clean(first(j.description_zh, '')) || clean(first(j.description, ''));
  if (text.length > 1500) text = text.slice(0, 1500) + '…';

  const out = { trig, base, ver, author, text, name: clean(first(j.name, j.modelName, '')) };
  if (!trig.length && !base && !text) return null;
  return out;
}

// 卡片上那两行：触发词 · 底模｜头一句（太长就截），全文放 title
function infoDesc(info) {
  if (!info) return '';
  const head = [info.trig.length ? '触发词 ' + info.trig.join(' ') : '', info.base].filter(Boolean).join(' · ');
  let body = String(info.text || '');
  // 取到第一个句号为止；没有句号就截断
  const m = body.match(/^[^。！？.!?]{6,90}[。！？.!?]/);
  if (m) body = m[0];
  else if (body.length > 90) body = body.slice(0, 90).replace(/[,，、\s]+$/, '') + '…';
  // 正文太短（像 <p>1</p> 剥完只剩一个「1」）就别当简介摆出来
  if (body.replace(/[^\u4e00-\u9fa5a-zA-Z0-9]/g, '').length < 8) body = '';
  // 没正文就拿 json 里的作品名顶上，总比只有底模好
  if (!body && info.name) body = info.name;
  if (head && body) return head + '｜' + body;
  return head || body || '';
}

// hover 时看的全文
function infoDescFull(info) {
  if (!info) return '';
  const head = [info.trig.length ? '触发词 ' + info.trig.join(' ') : '', info.base,
    info.ver ? info.ver : '', info.author ? 'by ' + info.author : ''].filter(Boolean).join(' · ');
  const text = String(info.text || '').replace(/[^\u4e00-\u9fa5a-zA-Z0-9]/g, '').length < 8 ? '' : info.text;
  if (head && text) return head + '\n\n' + text;
  if (head && info.name) return head + '\n\n' + info.name;
  return head || text || info.name || '';
}

// 物理身份：junction / 换个入口扫同一个目录时 loader 会不同，但文件是同一个
function realKey(loaderOrAbs) {
  const abs = path.isAbsolute(loaderOrAbs) ? loaderOrAbs : path.join(LORAS, loaderOrAbs);
  try { return 'R:' + fs.realpathSync.native(abs).toLowerCase(); }
  catch { return null; }
}

// 文件内容指纹：先用「精确字节数 + 5 段采样 MD5」快速筛查，撞车时再算全文件 MD5 确认（零误杀）
function fileQuickKey(loaderOrAbs) {
  const abs = path.isAbsolute(loaderOrAbs) ? loaderOrAbs : path.join(LORAS, loaderOrAbs);
  let fd = null;
  try {
    const st = fs.statSync(abs);
    if (!st.isFile()) return null;
    const h = createHash('md5');
    fd = fs.openSync(abs, 'r');
    const chunk = 65536;
    if (st.size <= chunk * 5) {
      const buf = Buffer.allocUnsafe(st.size);
      const n = fs.readSync(fd, buf, 0, st.size, 0);
      h.update(buf.subarray(0, n));
      return 'S:' + st.size + ':' + h.digest('hex');
    }
    const buf = Buffer.allocUnsafe(chunk);
    const offsets = [
      0,
      Math.floor(st.size / 4),
      Math.floor(st.size / 2),
      Math.floor(st.size * 3 / 4),
      Math.max(0, st.size - chunk),
    ];
    for (const off of offsets) {
      const n = fs.readSync(fd, buf, 0, Math.min(chunk, st.size - off), off);
      h.update(buf.subarray(0, n));
    }
    return 'Q:' + st.size + ':' + h.digest('hex');
  } catch {
    return null;
  } finally {
    if (fd != null) { try { fs.closeSync(fd); } catch {} }
  }
}

function fileFullKey(loaderOrAbs, cache) {
  const abs = path.isAbsolute(loaderOrAbs) ? loaderOrAbs : path.join(LORAS, loaderOrAbs);
  let rk = '';
  try { rk = fs.realpathSync.native(abs).toLowerCase(); } catch { rk = abs.toLowerCase(); }
  if (cache && cache.has(rk)) return cache.get(rk);
  let fd = null;
  try {
    const st = fs.statSync(abs);
    if (!st.isFile()) return null;
    const h = createHash('md5');
    fd = fs.openSync(abs, 'r');
    const buf = Buffer.allocUnsafe(1048576);
    let pos = 0;
    while (pos < st.size) {
      const n = fs.readSync(fd, buf, 0, buf.length, pos);
      if (!n) break;
      h.update(buf.subarray(0, n));
      pos += n;
    }
    const res = 'F:' + st.size + ':' + h.digest('hex');
    if (cache) cache.set(rk, res);
    return res;
  } catch {
    return null;
  } finally {
    if (fd != null) { try { fs.closeSync(fd); } catch {} }
  }
}

class ContentIndex {
  constructor() {
    this.byQuick = new Map();
    this.fullSet = new Set();
    this.fullCache = new Map();
  }
  addExisting(loaderOrAbs) {
    const qk = fileQuickKey(loaderOrAbs);
    if (!qk) return;
    let arr = this.byQuick.get(qk);
    if (!arr) { arr = []; this.byQuick.set(qk, arr); }
    arr.push({ abs: loaderOrAbs, full: null });
  }
  hasSameContent(loaderOrAbs) {
    const qk = fileQuickKey(loaderOrAbs);
    if (!qk) return false;
    const arr = this.byQuick.get(qk);
    if (!arr || !arr.length) return false;
    const fk = fileFullKey(loaderOrAbs, this.fullCache);
    if (!fk) return false;
    for (const entry of arr) {
      if (!entry.full) {
        entry.full = fileFullKey(entry.abs, this.fullCache);
        if (entry.full) this.fullSet.add(entry.full);
      }
    }
    return this.fullSet.has(fk);
  }
  register(loaderOrAbs) {
    const qk = fileQuickKey(loaderOrAbs);
    if (!qk) return;
    let arr = this.byQuick.get(qk);
    if (!arr) { arr = []; this.byQuick.set(qk, arr); }
    const fk = arr.length ? fileFullKey(loaderOrAbs, this.fullCache) : null;
    if (fk) this.fullSet.add(fk);
    arr.push({ abs: loaderOrAbs, full: fk });
  }
}

function isTemplateLoraDesc(it, d) {
  if (!d) return true;
  const tail = '里的 ' + (it && it.stem ? it.stem : '');
  return d === '你填的目录里的 ' + (it && it.stem ? it.stem : '') || (d.endsWith(tail) && !d.includes('｜'));
}

function analyzeDuplicates() {
  const items = readJSON(ITEMS_F, []);
  const accel = readJSON(ACCEL_F, []);
  const sel = readJSON(SEL_F, { chain: [] });
  const presetsDoc = readJSON(PRESETS_F, { presets: [] });
  const inChain = new Set((Array.isArray(sel.chain) ? sel.chain : []).map(c => c && c.loader).filter(Boolean));
  const inPresets = new Set();
  for (const ps of (Array.isArray(presetsDoc.presets) ? presetsDoc.presets : [])) {
    for (const c of (Array.isArray(ps.chain) ? ps.chain : [])) {
      if (c && c.loader) inPresets.add(c.loader);
    }
  }

  const all = [
    ...items.map((it, idx) => ({ it, bucket: 'items', idx })),
    ...accel.map((it, idx) => ({ it, bucket: 'accel', idx: items.length + idx })),
  ];
  const byQuick = new Map();
  for (const row of all) {
    const qk = fileQuickKey(row.it.loader);
    if (!qk) continue;
    if (!byQuick.has(qk)) byQuick.set(qk, []);
    byQuick.get(qk).push(row);
  }

  const fullCache = new Map();
  const dupGroupsRaw = [];
  for (const bucketRows of byQuick.values()) {
    if (bucketRows.length < 2) continue;
    const byFull = new Map();
    for (const row of bucketRows) {
      const fk = fileFullKey(row.it.loader, fullCache);
      if (!fk) continue;
      if (!byFull.has(fk)) byFull.set(fk, []);
      byFull.get(fk).push(row);
    }
    for (const [fk, grp] of byFull) {
      if (grp.length > 1) dupGroupsRaw.push({ fk, grp });
    }
  }

  const keepScore = (row) => {
    const it = row.it;
    let s = 0;
    if (inChain.has(it.loader)) s += 100000;
    if (inPresets.has(it.loader)) s += 50000;
    if (row.bucket === 'items') s += 10000;
    if (catName(it.cat) !== '未分类') s += 1000;
    if (it.thumb) s += 500;
    if (!isTemplateLoraDesc(it, String(it.desc || ''))) s += 200;
    const stem = String(it.stem || '');
    if (!/\(\d+\)$/.test(stem)) s += 100;
    if (!/^moss[-_]/i.test(stem)) s += 40;
    s -= Math.min(30, Math.floor(stem.length / 4));
    s -= row.idx * 0.001;
    return s;
  };

  const groups = dupGroupsRaw.map(({ fk, grp }) => {
    const sorted = grp.slice().sort((a, b) => keepScore(b) - keepScore(a));
    const keepRow = sorted[0];
    const dupRows = sorted.slice(1);
    const keepRk = realKey(keepRow.it.loader);
    const brief = (r) => ({
      id: r.it.id,
      stem: r.it.stem,
      loader: r.it.loader,
      cat: catName(r.it.cat),
      size_mb: r.it.size_mb,
      bucket: r.bucket,
      inChain: inChain.has(r.it.loader),
      inPresets: inPresets.has(r.it.loader),
      sameReal: !!(keepRk && realKey(r.it.loader) === keepRk),
    });
    return {
      key: fk,
      keep: brief(keepRow),
      dups: dupRows.map(brief),
      _keepRow: keepRow,
      _dupRows: dupRows,
    };
  });

  const dupCount = groups.reduce((n, g) => n + g.dups.length, 0);
  return { items, accel, sel, presetsDoc, groups, dupCount };
}

// 把外部目录挂进 loras，返回 junction 名（里面用），失败抛错
function ensureJunction(dir) {
  const base = 'scan_' + path.basename(dir).replace(/[^\w\u4e00-\u9fa5.-]/g, '_');
  const link = path.join(LORAS, base);
  if (fs.existsSync(link)) { if (fs.realpathSync(link) !== fs.realpathSync(dir)) throw Error('同名目录冲突'); return base; }
  fs.symlinkSync(dir, link, 'junction');
  return base;
}

// ===== 三库：标签 / 衣装 / 姿势 =====
// 数据直接读 comfyui-workbench 插件里那份 catalog，不复制一份，插件更新这边跟着变
const BS = String.fromCharCode(92);
const WB_DATA = EXT_WB_DATA;
const DAN_DIR = path.join(WB_DATA, 'danbooru');
const DANBOORU_DB = process.env.LORA_MENU_DANBOORU_DB || [
  path.resolve(HERE, '..', 'danbooru.db'),
  path.resolve(DATA, '..', 'astrbot_plugin_danbooru_search', 'danbooru.db'),
  path.resolve(HERE, '..', '..', 'astrbot_plugin_danbooru_search', 'danbooru.db'),
].find(p0 => { try { return fs.existsSync(p0); } catch { return false; } }) || '';
let DAN_SQL_CACHE = { db: null, mtime: 0, path: '' };
async function danbooruRandomChars({ count = 30, minPosts = 500 } = {}) {
  const dbPath = DANBOORU_DB;
  if (!dbPath || !fs.existsSync(dbPath)) {
    return { ok: false, error: '未找到 astrbot_plugin_danbooru_search 的 danbooru.db' };
  }
  let sqliteMod;
  try { sqliteMod = await import('node:sqlite'); }
  catch (e) { return { ok: false, error: '当前 Node 不支持 node:sqlite: ' + String(e.message || e) }; }
  let mtime = 0;
  try { mtime = fs.statSync(dbPath).mtimeMs; } catch {}
  if (!DAN_SQL_CACHE.db || DAN_SQL_CACHE.path !== dbPath || DAN_SQL_CACHE.mtime !== mtime) {
    try { DAN_SQL_CACHE.db?.close?.(); } catch {}
    DAN_SQL_CACHE = {
      db: new sqliteMod.DatabaseSync(dbPath, { readOnly: true }),
      mtime,
      path: dbPath,
    };
  }
  const db = DAN_SQL_CACHE.db;
  const lim = Math.max(1, Math.min(60, Number(count) || 30));
  const minP = Math.max(0, Number(minPosts) || 0);
  let rows = db.prepare(`
    SELECT id, name, tag, name_cn, series, core_tags, post_count
    FROM characters
    WHERE core_tags IS NOT NULL AND core_tags != ''
      AND name_cn IS NOT NULL AND name_cn != ''
      AND post_count >= ?
    ORDER BY RANDOM()
    LIMIT ?
  `).all(minP, lim);
  if (!rows.length) {
    rows = db.prepare(`
      SELECT id, name, tag, name_cn, series, core_tags, post_count
      FROM characters
      WHERE core_tags IS NOT NULL AND core_tags != ''
      ORDER BY RANDOM()
      LIMIT ?
    `).all(lim);
  }
  const coreKeys = new Set();
  const parsed = rows.map(r => {
    const coreList = String(r.core_tags || '').split(/[,，]/).map(s => s.trim()).filter(Boolean);
    for (const raw of coreList) coreKeys.add(raw.toLowerCase().replace(/\s+/g, '_'));
    return { r, coreList };
  });
  const cnMap = new Map();
  if (coreKeys.size) {
    const keys = [...coreKeys];
    const ph = keys.map(() => '?').join(',');
    try {
      for (const tr of db.prepare(`SELECT tag, cn FROM tags WHERE tag IN (${ph})`).all(...keys)) {
        if (tr.tag && tr.cn) cnMap.set(tr.tag, tr.cn);
      }
    } catch {}
  }
  const items = parsed.map(({ r, coreList }) => ({
    id: r.id,
    tag: r.tag,
    name: r.name,
    name_cn: r.name_cn || '',
    series: r.series || '',
    post_count: Number(r.post_count || 0),
    core: coreList.map(raw => ({
      t: raw,
      zh: cnMap.get(raw.toLowerCase().replace(/\s+/g, '_')) || '',
    })),
  }));
  return { ok: true, count: items.length, items };
}
const IMG_BASE = 'https://ai-pose-gallery.anhao.app';
// 二次元那套图只在自家 CDN 上，ai-pose-gallery 那站没有（会 SPA 兜底吐 HTML）
const IMG_BASE_ANIME = 'https://ai-costume-anime-gallery.pages.dev';
// catalog 里有的写相对路径、有的已经是完整 URL，两种都接
function imgUrl(base, v) {
  const s = String(v == null ? '' : v).trim();
  if (!s) return '';
  if (/^(https?:)?\/\//i.test(s) || /^(data|blob):/i.test(s)) return s;
  return base + '/' + s.replace(/^\/+/, '');
}
const TAG_FILE = {
  character: 'characters.jsonl', artist: 'artists.jsonl',
  copyright: 'copyrights.jsonl', general: 'general.jsonl',
};
const TAG_KNAME = { character: '角色', artist: '画师', copyright: '作品', general: '通用' };
const HAN = /[\u4e00-\u9fa5]/;

let TAGI = {};        // kind -> 数组
let TAGSUM = {};      // kind 组合 -> {all, cats}
let TAGMAP = null;    // tag -> 中文大类
let TAGSET = null;    // 内置 tag 名集合，用来判「导进来的这条是不是已经有了」

function tagNameSet() {
  if (TAGSET) return TAGSET;
  TAGSET = new Set();
  for (const x of tagSum('all').all) if (x.cat !== '自定义') TAGSET.add(x.t);
  return TAGSET;
}

// 自定义标签：爸自己导入的那批，存 data/tags_custom.json，跟内置标签并成一个库
const CUSTOM_F = path.join(DATA, 'tags_custom.json');
// 标签库自定义预设（Prompt 卡包）：存 data/tag_presets.json，演示图存 data/tag-card-imgs/
const TAG_PRESETS_F = path.join(DATA, 'tag_presets.json');
const TAG_CARD_IMGS_D = path.join(DATA, 'tag-card-imgs');
// 衣装库自定义提示词覆盖：存 data/costume_prompts.json（key 为 `${style}:${id}`）
const COSTUME_PROMPTS_F = path.join(DATA, 'costume_prompts.json');
let CUSTOM = null;
function loadCustom() {
  if (CUSTOM) return CUSTOM;
  const raw = readJSON(CUSTOM_F, []);
  CUSTOM = (Array.isArray(raw) ? raw : []).filter(x => x && x.t).map(x => {
    const t = String(x.t).trim();
    const zh = String(x.zh || '').trim();
    return {
      t, k: 'general', p: Number(x.p) || 0, zh, names: [],
      note: '自定义', cat: '自定义',
      low: (t + ' ' + zh + ' 自定义').toLowerCase(),
    };
  });
  return CUSTOM;
}
// 导入/删除后要把两层缓存一起清掉，否则新标签进不去
function bustTags() { CUSTOM = null; TAGSUM = {}; TAGSET = null; }

// 标签的八大类来自 groups.jsonl + category-map.json：91 个 Danbooru 组名先经 groups 映射成
// categoryId，再按 priority 选一个（一个 tag 同时属于多个组很常见）
function loadTagMap() {
  if (TAGMAP) return TAGMAP;
  TAGMAP = new Map();
  const cm = readJSON(path.join(DAN_DIR, 'category-map.json'), null) || {};
  const pri = Array.isArray(cm.priority) ? cm.priority : [];
  const dn = cm.categories || {};
  const gm = cm.groups || {};
  let txt = '';
  try { txt = fs.readFileSync(path.join(DAN_DIR, 'groups.jsonl'), 'utf8'); } catch { return TAGMAP; }
  for (const ln of txt.split('\n')) {
    if (!ln.trim()) continue;
    let o; try { o = JSON.parse(ln); } catch { continue; }
    if (!o || !o.tag || !Array.isArray(o.groups)) continue;
    let best = '', bestIdx = 999;
    for (const g of o.groups) {
      const cid = gm[g];
      if (!cid) continue;
      const idx = pri.indexOf(cid);
      if (idx < 0 || idx >= bestIdx) continue;
      best = cid; bestIdx = idx;
    }
    TAGMAP.set(o.tag, best ? (dn[best] || best) : '其它');
  }
  return TAGMAP;
}

function loadTagKind(kind) {
  if (TAGI[kind]) return TAGI[kind];
  const f = path.join(DAN_DIR, TAG_FILE[kind] || TAG_FILE.general);
  const gmap = loadTagMap();
  const arr = [];
  let txt = '';
  try { txt = fs.readFileSync(f, 'utf8'); } catch { txt = ''; }
  for (const ln of txt.split('\n')) {
    if (!ln.trim()) continue;
    let o; try { o = JSON.parse(ln); } catch { continue; }
    if (!o || !o.tag) continue;
    const names = Array.isArray(o.names) ? o.names : [];
    const zh = names.find(s => HAN.test(String(s))) || '';
    const cat = gmap.get(o.tag) || '其它';
    arr.push({
      t: o.tag, k: o.kind || kind, p: o.postCount || 0,
      zh, names: names.slice(0, 8), note: o.note || '', cat,
      low: (o.tag + ' ' + names.slice(0, 8).join(' ') + ' ' + (o.note || '') + ' ' + cat).toLowerCase(),
    });
  }
  arr.sort((a, b) => b.p - a.p);
  TAGI[kind] = arr;
  return arr;
}

// 提示词生成器的语义分类（pg-cats.json）：照它的顺序，且一个 tag 只留在第一次出现的类里
const PGC_F = path.join(DAN_DIR, 'pg-cats.json');
let PGC = null;
function loadPgCats() {
  if (PGC) return PGC;
  const j = readJSON(PGC_F, null);
  const arr = Array.isArray(j) ? j : [];
  const norm = s => String(s).toLowerCase().replace(/\s+/g, ' ').trim();
  const seen = new Set();
  let seq = 0;
  const cats = [];
  for (const c of arr) {
    const tags = [];
    for (const x of (c.tags || [])) {
      const t = String((x && x.t) || '').trim();
      if (!t) continue;
      const k = norm(t);
      if (seen.has(k)) continue;
      seen.add(k);
      tags.push({ t, zh: String((x && x.zh) || '').trim(), seq: seq++ });
    }
    cats.push({ id: String(c.id || ''), name: String(c.name || ''), icon: String(c.icon || ''), tags });
  }
  const map = new Map();
  for (const c of cats) for (const x of c.tags) map.set(x.t, { cat: c.name, seq: x.seq, zh: x.zh });
  PGC = { cats, map };
  return PGC;
}

function tagSum(kind) {
  if (TAGSUM[kind]) return TAGSUM[kind];
  const kinds = kind === 'all' ? Object.keys(TAG_FILE) : (TAG_FILE[kind] ? [kind] : ['general']);
  let all = [];
  for (const k of kinds) all = all.concat(loadTagKind(k));
  all = all.concat(loadCustom());
  // 并入参照物的语义分类：标 pc（类名）/ po（类内序），库里没有的补一条
  const P = loadPgCats();
  const have = new Set();
  for (const x of all) {
    const m = P.map.get(x.t);
    if (m) { x.pc = m.cat; x.po = m.seq; have.add(x.t); }
  }
  for (const c of P.cats) for (const x of c.tags) {
    if (have.has(x.t)) continue;
    have.add(x.t);
    all.push({
      t: x.t, k: 'general', p: 0, zh: x.zh, names: [], note: '', cat: x.cat,
      pc: c.name, po: x.seq, low: (x.t + ' ' + x.zh + ' ' + c.name).toLowerCase(),
    });
  }
  all.sort((a, b) => b.p - a.p);
  const cc = new Map();
  for (const x of all) cc.set(x.cat, (cc.get(x.cat) || 0) + 1);
  const cats = [...cc.entries()].map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
  const pgcats = P.cats.map(c => ({ name: c.name, icon: c.icon, count: c.tags.length }));
  const sum = { all, cats, pgcats };
  TAGSUM[kind] = sum;
  return sum;
}

// 衣装库：real 1407 套 + anime 1320 套
let COST = null;
let CASUM = {};
let PSUM = null;
function readCostumeOverrides() {
  const raw = readJSON(COSTUME_PROMPTS_F, {});
  return (raw && typeof raw === 'object' && !Array.isArray(raw)) ? raw : {};
}
function loadCostumes() {
  if (COST) return COST;
  const ov = readCostumeOverrides();
  const out = { real: [], anime: [] };
  for (const st of ['real', 'anime']) {
    const f = path.join(WB_DATA, st === 'real' ? 'costumes' : 'costumes-anime', 'catalog.json');
    const j = readJSON(f, null);
    if (!j || !Array.isArray(j.items)) continue;
    const base = st === 'anime' ? IMG_BASE_ANIME : IMG_BASE;
    out[st] = j.items.map(x => {
      const orig = String(x.keywords || '');
      const key = `${st}:${x.id}`;
      const hasOv = Object.prototype.hasOwnProperty.call(ov, key) && typeof ov[key] === 'string';
      return {
        id: x.id, style: st, cat: x.category || '未分类', name: x.name || x.id,
        tags: x.tags || [], kw: hasOv ? ov[key] : orig, kwOrig: orig, kwCustom: hasOv, adult: !!x.adult,
        thumb: imgUrl(base, x.thumb),
        // 二次元的 full 是 370KB 的 png，大图位用 preview 的 webp 就够
        full: imgUrl(base, st === 'anime' ? (x.preview || x.full) : (x.full || x.preview)),
      };
    });
  }
  COST = out;
  return COST;
}

// 姿势库：288 组 / 1439 个角度
let POSES = null;
function loadPoses() {
  if (POSES) return POSES;
  const j = readJSON(path.join(WB_DATA, 'poses', 'catalog.json'), null) || {};
  const items = (j.poses || []).map(x => {
    const views = (x.views || []).map(v => ({
      id: v.id, angle: v.angle || '', angleId: v.angleId || '',
      thumb: v.thumb ? IMG_BASE + '/' + String(v.thumb).replace(/^\/+/, '') : '',
      full: v.full ? IMG_BASE + '/' + String(v.full).replace(/^\/+/, '') : '',
    }));
    return {
      id: x.id, code: x.code || '', name: x.name || x.id, cat: x.category || '未分类',
      systemId: x.systemId || '', system: x.system || '', views,
      low: [x.id, x.code, x.name, x.category, x.system].join(' ').toLowerCase(),
    };
  });
  POSES = { items, systems: j.systems || [], cats: j.categories || {} };
  return POSES;
}

function pageArgs(u) {
  return {
    kw: String(u.searchParams.get('q') || '').trim().toLowerCase(),
    cat: String(u.searchParams.get('cat') || ''),
    limit: Math.min(600, Math.max(1, Number(u.searchParams.get('limit')) || 120)),
    offset: Math.max(0, Number(u.searchParams.get('offset')) || 0),
  };
}


// 离线补译复用详情页的词表。只写插件数据目录，保留人工翻译。
let AZ = { running: false, done: 0, total: 0, failed: 0, last: '', startedAt: 0, code: null };
function startAutoZh({mode, limit}) {
  reloadPromptsIfChanged();
  const todo = PLIST.filter(({n}) => !zhText(n) || (mode === 'all' && [1,2].includes(zhAuto(n))));
  if (Number.isSafeInteger(limit) && limit > 0) todo.length = Math.min(todo.length, limit);
  AZ = { running: true, done: 0, total: todo.length, failed: 0, last: '', startedAt: Date.now(), code: null };
  const output = Object.assign(Object.create(null), readJSON(ZH_AUTO, {}));
  function batch() {
    try {
      const end = Math.min(AZ.done + 100, todo.length);
      while (AZ.done < end) {
        const {n} = todo[AZ.done++];
        const parts = pairsOf(PBY.get(n)?.value).map(pair => pair.zh).filter(Boolean);
        if (parts.length) output[n] = { t: [...new Set(parts)].join('，'), a: 2 };
        else AZ.failed++;
      }
      if (AZ.done < todo.length) return setImmediate(batch);
      writeJSON(ZH_AUTO, output);
      reloadZh();
      for (const row of PLIST) row.zl = zhText(row.n).length;
      AZ.code = 0;
    } catch (e) {
      AZ.last = e.message;
      AZ.code = 1;
    }
    AZ.running = false;
  }
  setImmediate(batch);
  return AZ;
}

// ============ 工作台五块（照梧桐 MiohaPromptStation 复刻）============
// 1 提示词选词 2 AI选词 3 连接生图 4 模型中心 5 资源/LoRA
const STUDIO_F = path.join(HERE, 'studio.html');
const FORGE_F = path.join(DATA, 'forge.json');
const LMETA_F = path.join(DATA, 'loras_meta.json');
const SKILLS_D = fs.existsSync(path.join(DATA, 'model-skills', 'manifest.json'))
  ? path.join(DATA, 'model-skills') : path.join(HERE, 'data', 'model-skills');
const CKPT_D = path.join(EXT_COMFY_ROOT, 'models', 'checkpoints');
const WF_D = process.env.LORA_MENU_WORKFLOW_DIR
  || (EXT_COMFY_ROOT ? path.join(EXT_COMFY_ROOT, 'user', 'default', 'workflows') : '');
const UNET_D = path.join(EXT_COMFY_ROOT, 'models', 'diffusion_models');
const OUT_D = path.join(EXT_COMFY_ROOT, 'output');
let COMFY = EXT_COMFY;

function isLocalComfy(url) {
  return /^https?:\/\/(?:127\.0\.0\.1|localhost):8188(?:\/|$)/i.test(String(url || COMFY || '').trim());
}

function saveRemoteOutputToGallery(relPath, buf) {
  const rel = String(relPath || '').replace(/\\/g, '/').replace(/^\/+/, '');
  const segs = rel.split('/').filter(s => s && s !== '.' && s !== '..');
  if (!segs.length) return '';
  const name = segs.pop();
  const rootDir = GALLERY_DIR || OUT_D;
  if (!IMG_EXT.includes(path.extname(name).toLowerCase())) throw Error('非法图片类型');
  childPath(rootDir,rel);
  const destDir = segs.length ? path.join(rootDir, ...segs) : rootDir;
  fs.mkdirSync(destDir, { recursive: true });
  const target = path.join(destDir, name);
  if (!fs.existsSync(target)) {
    fs.writeFileSync(target, buf);
    return target;
  }
  try {
    if (fs.readFileSync(target).equals(buf)) return target;
  } catch (e) {}
  const ext = path.extname(name);
  const stem = ext ? name.slice(0, -ext.length) : name;
  try {
    for (const ent of fs.readdirSync(destDir)) {
      if (!ent.startsWith(stem + '_cloud') || !ent.endsWith(ext)) continue;
      const cand = path.join(destDir, ent);
      try {
        if (fs.statSync(cand).isFile() && fs.readFileSync(cand).equals(buf)) return cand;
      } catch (e) {}
    }
  } catch (e) {}
  for (let i = 1; i < 1000; i++) {
    const cand = path.join(destDir, `${stem}_cloud_${i}${ext}`);
    if (!fs.existsSync(cand)) {
      fs.writeFileSync(cand, buf);
      return cand;
    }
  }
  return '';
}

function scanDir(dir, acc, depth, extensions = EXT) {
  acc = acc || []; depth = depth || 0;
  if (depth > 3) return acc;
  let ents = [];
  try { ents = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return acc; }
  for (const e of ents) {
    const full = path.join(dir, e.name);
    if (e.isDirectory()) scanDir(full, acc, depth + 1, extensions);
    else if (extensions.has(path.extname(e.name).toLowerCase())) acc.push(full);
  }
  return acc;
}
function checkpointsList() {
  const out = [];
  const add = (dir, src) => {
    if (!fs.existsSync(dir)) return;
    for (const f of scanDir(dir)) {
      const rel = path.relative(dir, f).split(path.sep).join('\\');
      if (/\\ControlNet\\|^ControlNet\\|put_.*_here/i.test(rel)) continue;
      let gb = 0;
      try { gb = +(fs.statSync(f).size / 1073741824).toFixed(2); } catch (e) {}
      out.push({ name: rel, file: path.basename(f), size_gb: gb, src });
    }
  };
  add(UNET_D, 'unet');
  add(CKPT_D, 'ckpt');
  return out.sort((a, b) => a.name.localeCompare(b.name));
}
// —— 本地工作流：UI 格式 → API 格式 ——
const OI_CACHE = new Map();
async function objInfo(cls, target = COMFY, epoch = targetEpoch) {
  const key = JSON.stringify([epoch,target,cls]);
  if (OI_CACHE.has(key)) return OI_CACHE.get(key);
  let v = {};
  try {
    const r = await comfyCall('/object_info/' + encodeURIComponent(cls), {}, target);
    if (r && r.json) v = (r.json && r.json[cls]) || r.json;
  } catch (e) {}
  if (v && Object.keys(v).length) OI_CACHE.set(key, v);
  return v;
}
const WIDGET_T = new Set(['INT', 'FLOAT', 'STRING', 'BOOLEAN', 'COMBO']);
function isWidgetSpec(sp) {
  if (!Array.isArray(sp)) return false;
  const t = sp[0];
  if (Array.isArray(t)) return true;
  return WIDGET_T.has(String(t));
}
function widgetPlan(info) {
  const out = [];
  const src = (info && (info.input || info)) || {};
  for (const sec of ['required', 'optional']) {
    const m = src[sec];
    if (!m) continue;
    for (const k of Object.keys(m)) {
      const sp = m[k];
      if (!Array.isArray(sp)) continue;
      const t = String(sp[0]);
      if (t === 'COMFY_DYNAMICCOMBO_V3') {
        const opts = (sp[1] && sp[1].options) || [];
        out.push({ nm: k, dyn: opts });
      } else if (isWidgetSpec(sp)) out.push({ nm: k });
    }
  }
  return out;
}
function widgetNames(info) {
  return widgetPlan(info).map(w => w.nm);
}
function extractWorkflowSteps(wfObj) {
  try {
    if (!Array.isArray(wfObj?.nodes)) {
      for (const node of Object.values(wfObj || {})) {
        const steps = Number(node?.inputs?.steps);
        if (/KSampler|SamplerCustom/i.test(node?.class_type) && steps > 0 && steps <= 200) return steps;
      }
      return 0;
    }
    const nodes = wfObj.nodes;
    for (const n of nodes) {
      if (n && /KSampler|SamplerCustom/i.test(String(n.type || '')) && Array.isArray(n.widgets_values)) {
        const idx = typeof n.widgets_values[1] === 'string' ? 2 : 1;
        const s = Number(n.widgets_values[idx]);
        if (Number.isFinite(s) && s > 0 && s <= 200) return s;
      }
    }
  } catch (e) {}
  return 0;
}
function wfFiles() {
  try {
    return fs.readdirSync(WF_D)
      .filter(f => /\.json$/i.test(f) && !f.startsWith('.'))
      .map(f => {
        const full = wfPath(f);   // 枚举与读取共用同一 realpath/类型/大小边界
        if (!full) return null;
        const st = fs.statSync(full);
        let steps = 0;
        try { steps = extractWorkflowSteps(JSON.parse(fs.readFileSync(full, 'utf8'))); } catch (e) {}
        return { name: f, mtime: st.mtimeMs, kb: Math.round(st.size / 1024), steps, remote: false };
      })
      .filter(Boolean)
      .sort((a, b) => b.mtime - a.mtime);
  } catch (e) { return []; }
}
function wfPath(name) {
  const raw = String(name || '');
  if (!raw || raw !== name || /[\\/:]/.test(raw) || raw.includes('..') || !/\.json$/i.test(raw)) return '';
  try {
    const rootReal = fs.realpathSync.native(WF_D);
    const rf = fs.realpathSync.native(path.join(WF_D, raw));
    if (!isInsideOrSame(rootReal, rf)) return '';
    const st = fs.statSync(rf);
    return st.isFile() && st.size <= 16 * 1048576 ? rf : '';
  } catch (e) { return ''; }
}
async function readRemoteWorkflow(name, timeoutMs = 4000, target = COMFY) {
  if (isLocalComfy(target) && WF_D && fs.existsSync(WF_D)) return null;
  const safe = String(name || '');
  if (!safe || /[\\/:]/.test(safe) || safe.includes('..') || !/\.json$/i.test(safe)) return null;
  try {
    const r = await fetch(target + '/userdata/' + encodeURIComponent('workflows/' + safe), {
      signal: AbortSignal.timeout(timeoutMs), redirect:'error'
    });
    if (!r.ok) return null;
    const j = JSON.parse((await limited(r,16*1048576)).toString('utf8'));
    return (j && typeof j === 'object') ? j : null;
  } catch (e) {
    return null;
  }
}
async function remoteWfFiles() {
  if (isLocalComfy(COMFY) && WF_D && fs.existsSync(WF_D)) return [];
  try {
    const r = await fetch(COMFY + '/userdata?dir=workflows', {signal:AbortSignal.timeout(3000),redirect:'error'});
    if (!r.ok) return [];
    const arr = JSON.parse((await limited(r,16*1048576)).toString('utf8'));
    if (!Array.isArray(arr)) return [];
    const names = arr.map(x => String(x || '').replace(/[\\/]/g, '')).filter(f => /\.json$/i.test(f) && !f.startsWith('.'));
    const metas = await Promise.all(names.map(async (name) => {
      const wf = await readRemoteWorkflow(name, 3000);
      return { name, mtime: 0, kb: 0, steps: extractWorkflowSteps(wf), remote: true };
    }));
    return metas;
  } catch (e) {
    return [];
  }
}
async function uiToApi(wf, target = COMFY, epoch = targetEpoch) {
  // API exports already contain a graph keyed by node ID.
  if (wf && typeof wf === 'object' && !Array.isArray(wf) && !Array.isArray(wf.nodes)) {
    const nodes = Object.entries(wf);
    if (nodes.length && nodes.every(([id, n]) =>
      !Object.hasOwn(Object.prototype, id) && typeof n?.class_type === 'string' &&
      n.class_type && n.inputs && typeof n.inputs === 'object' && !Array.isArray(n.inputs))) {
      return wf;
    }
  }
  const SKIP = /^(Note|MarkdownNote|Reroute|Label \(rgthree\)|Fast Groups Bypasser \(rgthree\)|Fast Groups Muter \(rgthree\)|Bookmark \(rgthree\))$/;
  const nodes = Array.isArray(wf.nodes) ? wf.nodes : [];
  const byId = new Map(nodes.map(n => [String(n.id), n]));
  const links = new Map();
  for (const l of (wf.links || [])) if (Array.isArray(l)) links.set(l[0], [l[1], l[2]]);
  const resolve = (lid) => {
    let cur = links.get(lid), guard = 0;
    while (cur && guard++ < 30) {
      const src = byId.get(String(cur[0]));
      if (!src) return null;
      if (src.type === 'Reroute') {
        const inp = (src.inputs || []).find(x => x.link != null);
        if (!inp) return null;
        cur = links.get(inp.link);
        continue;
      }
      if (src.mode === 2) return null;   // muted 节点的输出是 null，不能穿过去找上游
      if (src.mode === 4 || SKIP.test(String(src.type || ''))) {
        const inp = (src.inputs || []).find(x => x.link != null);
        if (!inp) return null;
        cur = links.get(inp.link);
        continue;
      }
      if (src.type === 'PrimitiveNode') return { prim: true, node: src };
      return { id: String(src.id), slot: cur[1], node: src };
    }
    return null;
  };
  const graph = {};
  for (const n of nodes) {
    const t = String(n.type || '');
    if (!t || t === 'PrimitiveNode' || SKIP.test(t) || n.mode === 2) continue;
    const info = (await objInfo(t, target, epoch)) || {};
    const inputs = {};
    const linkedW = new Set();
    for (const inp of (n.inputs || [])) {
      if (inp.link == null) continue;
      const r = resolve(inp.link);
      if (!r) continue;
      if (inp.widget) linkedW.add((inp.widget && inp.widget.name) || inp.name);
      linkedW.add(inp.name);
      inputs[inp.name] = r.prim ? (Array.isArray(r.node.widgets_values) ? r.node.widgets_values[0] : 0) : [r.id, r.slot];
    }
    const wv = Array.isArray(n.widgets_values) ? n.widgets_values : [];
    const uiW = (n.inputs || []).filter(x => x && x.widget && (x.link == null));
    const plan = widgetPlan(info);
    if (!plan.length && uiW.length) {
      let k = 0;
      for (const x of uiW) {
        if (k >= wv.length) break;
        const nm = (x.widget && x.widget.name) || x.name;
        const val = wv[k++];
        if (!linkedW.has(nm)) inputs[nm] = val;
        if ((nm === 'seed' || nm === 'noise_seed') && typeof wv[k] === 'string') k++;
      }
    } else {
      let vi = 0;
      for (const w of plan) {
        if (vi >= wv.length) break;
        if (!w.dyn) {
          const nm = w.nm;
          const val = wv[vi++];
          if (!linkedW.has(nm)) inputs[nm] = val;
          if ((nm === 'seed' || nm === 'noise_seed') && typeof wv[vi] === 'string') vi++;
        } else {
          const key = wv[vi++];
          inputs[w.nm] = key;
          const opt = w.dyn.find(o => o && o.key === key);
          const sub = opt
            ? Object.keys((opt.inputs && opt.inputs.required) || {}).concat(Object.keys((opt.inputs && opt.inputs.optional) || {}))
            : [];
          for (const sn of sub) {
            if (vi >= wv.length) break;
            inputs[w.nm + '.' + sn] = wv[vi++];
          }
        }
      }
    }
    graph[String(n.id)] = { class_type: t, inputs };
  }
  return graph;
}
function findTextNode(graph, startKey, fromId) {
  const seen = new Set();
  const walk = (id) => {
    const nd = graph[id];
    if (!nd || seen.has(id)) return null;
    seen.add(id);
    if (/CLIPTextEncode|TextEncode/i.test(nd.class_type)) return id;
    const ins = nd.inputs || {};
    const KEYS = ['conditioning', 'conditioning_1', 'conditioning_2', 'positive', 'negative', 'model', 'clip'];
    // 2026-12-21：白垩光实际工作流是 30 → 12 → 21 → 22，21 是 easy cleanGpuUsed 的 * 透传节点。
    // 旧逻辑只认几个硬编码键 + any_* 前缀，漏了它（其输入键叫 anything）。这里把其余 link 型输入
    // 按字典序也兜底走一遍，任何中间透传/重命名节点都能穿过。
    const tried = new Set(KEYS);
    const rest = Object.keys(ins).filter(k => !tried.has(k)).sort();
    for (const k of KEYS.concat(rest)) {
      const v = ins[k];
      if (Array.isArray(v) && v.length === 2 && graph[v[0]]) { const r = walk(v[0]); if (r) return r; }
    }
    return null;
  };
  const s = graph[fromId];
  const v = s && (s.inputs || {})[startKey];
  return Array.isArray(v) ? walk(v[0]) : null;
}
function injectWorkflow(graph, o) {
  const notes = [];
  let positiveWritten = false;
  const ids = Object.keys(graph);
  const sampler = ids.find(id => /^(?:(?:XB_)?KSampler(?:Advanced)?|SamplerCustom(?:Advanced)?)$/i.test(graph[id].class_type));
  if (sampler) {
    const si = graph[sampler].inputs || {};
    const pn = findTextNode(graph, 'positive', sampler);
    const pv = pn && graph[pn].inputs && graph[pn].inputs.text;
    const up = Array.isArray(pv) && pv.length === 2 && graph[pv[0]];
    const pK2 = !!(up && up.class_type === 'K2EditorialBuilder');
    if (o.pos) {
      if (pK2) {
        notes.push('正向保留 K2-Editorial 节点 #' + pv[0] + '（未覆盖连线）');
      } else if (pn && graph[pn].inputs && 'text' in graph[pn].inputs) {
        graph[pn].inputs.text = String(o.pos);
        positiveWritten = true;
        notes.push('正向写进 #' + pn);
      }
    }
    if (o.neg) {
      const nn = findTextNode(graph, 'negative', sampler);
      const nv = nn && graph[nn].inputs && graph[nn].inputs.text;
      const nup = Array.isArray(nv) && nv.length === 2 && graph[nv[0]];
      if (nup && nup.class_type === 'K2EditorialBuilder') {
        notes.push('负向保留 K2-Editorial 节点 #' + nv[0] + '（未覆盖连线）');
      } else if (nn && nn !== pn && graph[nn].inputs && 'text' in graph[nn].inputs) {
        graph[nn].inputs.text = String(o.neg); notes.push('负向写进 #' + nn);
      } else if (nn && nn === pn) notes.push('负向和正向是同一个编码节点，跳过负向');
    }
    if (o.stepsForce && Number(o.steps) > 0 && 'steps' in si) si.steps = Number(o.steps);
    else if ('steps' in si) notes.push('步数用工作流的 ' + si.steps);
    if (Object.hasOwn(si, 'cfg') && Number.isFinite(o.cfg)) si.cfg = o.cfg;
    if (typeof o.sampler === 'string' && o.sampler.trim()) {
      const selector = Array.isArray(si.sampler) && graph[si.sampler[0]];
      if (selector?.class_type === 'KSamplerSelect') selector.inputs.sampler_name = o.sampler.trim();
      else if (Object.hasOwn(si,'sampler_name')) si.sampler_name = o.sampler.trim();
    }
    if (Object.hasOwn(si, 'scheduler') && typeof o.scheduler === 'string' && o.scheduler.trim()) si.scheduler = o.scheduler.trim();
    const noise = Array.isArray(si.noise) && graph[si.noise[0]];
    const seedNode = noise?.class_type === 'RandomNoise' ? noise.inputs : si;
    const key = 'noise_seed' in seedNode ? 'noise_seed' : 'seed';
    if (key in seedNode && (Number(o.seed) > 0 || !Array.isArray(seedNode[key]))) {
      seedNode[key] = Number(o.seed) > 0 ? Number(o.seed) : Math.floor(Math.random()*2**48);
      notes.push('实际种子 ' + seedNode[key]);
    } else if (Number(o.seed) > 0) {
      notes.push('此采样器没有可写种子，请检查工作流噪声节点');
    }
  }
  // 只替换首个采样器的模型链。共享节点及其他分支保持原连接。
  const loras = Array.isArray(o.loras) ? o.loras : [];
  // 图里有 WWYLoraStack（LoRA 堆）时，勾选写进堆里，不再额外叠 LoraLoaderModelOnly 链
  const samplerInputs = graph[sampler]?.inputs || {};
  const modelOwner = Array.isArray(samplerInputs.guider) && graph[samplerInputs.guider[0]]?.inputs || samplerInputs;
  const upstream = new Set();
  function visitUpstream(link) {
    if (!Array.isArray(link) || !graph[link[0]] || upstream.has(link[0])) return;
    upstream.add(link[0]);
    for (const value of Object.values(graph[link[0]].inputs || {})) visitUpstream(value);
  }
  visitUpstream(modelOwner.model);
  const stackId = [...upstream].find(id => graph[id].class_type === 'WWYLoraStack');
  if (stackId && loras.length) {
    const list = loras.filter(l => l && (l.loader || l.name)).map(l => ({
      name: l.loader || l.name,
      strength: Number.isFinite(+l.weight) ? +l.weight : 1,
    }));
    if (list.length) {
      graph[stackId].inputs.lora_stack = JSON.stringify({ loras: list });
      graph[stackId].inputs.enabled = true;
      notes.push('lora 写进 LoRA 堆 ' + list.length + ' 条');
    }
  } else if (sampler && loras.length) {
    let link = modelOwner.model;
    const stripped = new Set();
    while (Array.isArray(link) && /^LoraLoader(?:ModelOnly)?$/.test(graph[link[0]]?.class_type)) {
      if (stripped.has(link[0])) throw Error('LoRA 模型链存在循环');
      stripped.add(link[0]);
      link = graph[link[0]].inputs.model;
    }
    if (!Array.isArray(link) || !graph[link[0]]) throw Error('找不到采样器模型输入，无法挂载 LoRA');
    // 单采样器原 LoRA 的 CLIP 输出只沿 clip 槽回溯，不改变无关分支。
    if (ids.filter(id => /^(?:(?:XB_)?KSampler(?:Advanced)?|SamplerCustom(?:Advanced)?)$/i.test(graph[id].class_type)).length === 1) {
      for (const key of ['positive','negative']) {
        const encoder = graph[findTextNode(graph,key,sampler)]?.inputs;
        if (!encoder) continue;
        let clip = encoder.clip;
        const seen = new Set();
        while (Array.isArray(clip) && clip[1] === 1 && stripped.has(clip[0]) && !seen.has(clip[0])) {
          seen.add(clip[0]);
          clip = graph[clip[0]].inputs.clip;
        }
        if (seen.size && Array.isArray(clip) && !seen.has(clip[0])) encoder.clip = clip;
      }
    }
    let index = 100, count = 0;
    for (const l of loras) {
      if (!(l?.loader || l?.name)) continue;
      while (graph['L'+index]) index++;
      const nid = 'L'+index++;
      graph[nid] = {class_type:'LoraLoaderModelOnly',inputs:{
        model:link, lora_name:l.loader || l.name, strength_model:boundedWeight(l.weight)
      }};
      link = [nid,0];
      count++;
    }
    modelOwner.model = link;
    notes.push('当前采样器挂载 ' + count + ' 条 LoRA，保留其他分支及独立 CLIP 连接');
  } else if (sampler && !loras.length) {
    notes.push('没勾 lora，用工作流自带的');
  }
  if (o.base && o.kind && Array.isArray(o.modelNodeIds)) {
    // Only replace the requested loaders. Other branches may use different models.
    for (const id of o.modelNodeIds) {
      const node = Object.hasOwn(graph, id) && graph[id];
      const inputs = node?.inputs || {};
      const key = o.kind === 'ckpt' ? 'ckpt_name' : ('gguf_name' in inputs ? 'gguf_name' : 'unet_name');
      if (!/load/i.test(node?.class_type || '') || typeof inputs[key] !== 'string' ||
          /\.gguf$/i.test(inputs[key]) !== /\.gguf$/i.test(o.base)) {
        throw Error('工作流底模节点已变化，请刷新后重试');
      }
      inputs[key] = o.base;
    }
    notes.push('模型换成 ' + o.base);
  } else if (o.base && o.kind) {
    let hit = 0;
    for (const id of ids) {
      const nd = graph[id];
      if (!nd) continue;
      if (o.kind === 'unet' && nd.class_type === 'UNETLoader' && nd.inputs && 'unet_name' in nd.inputs) { nd.inputs.unet_name = o.base; hit++; }
      if (o.kind === 'ckpt' && nd.class_type === 'CheckpointLoaderSimple' && nd.inputs && 'ckpt_name' in nd.inputs) { nd.inputs.ckpt_name = o.base; hit++; }
    }
    if (hit) notes.push('模型换成 ' + o.base);
  }
  // 工作流画幅必须保留宽高连线，包括多分支和根据输入图动态计算的尺寸。
  if (o.workflowResolution === true) {
    notes.push('沿用工作流分辨率');
  } else {
    const wantW = Number(o.w) > 0 ? Number(o.w) : 0;
    const wantH = Number(o.h) > 0 ? Number(o.h) : 0;
    const LAT = /^(EmptyLatentImage|EmptyFlux2LatentImage|EmptySD3LatentImage)$/;
    for (const id of Object.keys(graph)) {
      const nd = graph[id];
      if (!nd || !LAT.test(String(nd.class_type))) continue;
      const li = nd.inputs || {};
      const linkedH = Array.isArray(li.height);
      let portrait = false;
      if (linkedH) {
        const sel = graph[String(li.height[0])];
        const ar = String((sel && sel.inputs && sel.inputs.aspect_ratio) || '');
        const m = ar.match(/(\d+)\s*[:x×]\s*(\d+)/);
        portrait = /portrait|vertical/i.test(ar) || (!!m && Number(m[2]) > Number(m[1]));
      } else {
        const w0 = Number(li.width), h0 = Number(li.height);
        if (w0 > 0 && h0 > 0) portrait = h0 > w0;
      }
      if (wantW && wantH) {
        li.width = wantW; li.height = wantH;
        notes.push('宽高用传进来的 ' + wantW + '×' + wantH);
      } else if (portrait) {
        li.width = 1024; li.height = 1536;
        notes.push('竖图默认 1024×1536');
      }
    }
  }
  // SaveImage 的文件名前缀：展开 %date:...%，清掉 Windows 非法字符（':' 会写成 NTFS 数据流，图就“消失”）
  const _now = new Date(), _p = n => String(n).padStart(2, '0');
  const stamp = `${_now.getFullYear()}${_p(_now.getMonth() + 1)}${_p(_now.getDate())}${_p(_now.getHours())}${_p(_now.getMinutes())}${_p(_now.getSeconds())}`;
  const dayDir = `${_now.getFullYear()}-${_p(_now.getMonth() + 1)}-${_p(_now.getDate())}`;
  const remotePrefix = !isLocalComfy(o.target || COMFY);
  for (const id of Object.keys(graph)) {
    const nd = graph[id];
    if (!nd || !/SaveImage/.test(String(nd.class_type))) continue;
    let pre = String((nd.inputs && nd.inputs.filename_prefix) || 'forge/out');
    // 先把「只要日期」的那类展开成 2026-12-04，剩下的整体换成长时间戳
    pre = pre.replace(/%date:[^%]*?-MM[^%]*?%/g, dayDir);
    pre = pre.replace(/%date:[^%]*%/g, stamp);
    // 没写目录就默认按天归档，避免全堆在根目录
    if (!pre.includes('/')) pre = dayDir + '/' + pre;
    pre = pre.split('/').map(seg => seg.replace(/[<>:"\\|?*\x00-\x1f]/g, '_').replace(/[. ]+$/g, '')).filter(Boolean).join('/');
    if (remotePrefix) {
      const parts = (pre || (dayDir + '/forge_out')).split('/');
      const last = parts.pop() || 'forge_out';
      if (!last.startsWith('cloud_')) parts.push(`cloud_${stamp.slice(8)}_${last}`);
      else parts.push(last);
      pre = parts.join('/');
    }
    nd.inputs.filename_prefix = pre || (dayDir + '/forge_out');
  }
  return {notes, positiveWritten};
}

function skillsList() {
  const man = readJSON(path.join(SKILLS_D, 'manifest.json'), null);
  if (!man || !Array.isArray(man.entries)) return [];
  return man.entries.map(e => ({
    family: e.family, key: e.key, dir: e.dir, name: e.name, version: e.version, file: e.file,
  }));
}
function forgeLoad() {
  const j = readJSON(FORGE_F, null);
  if (j && j.positive) return j;
  return {
    model: '', skill: 'illustrious',
    positive: [], negative: [],
    params: { base: 'Moss_image\\moss_image_sft_int8_convrot.safetensors', steps: 8, cfg: 1, shift: 5, w: 896, h: 1344, seed: -1, sampler: 'euler', scheduler: 'simple' },
    updated: 0,
  };
}
function loraMeta() { return readJSON(LMETA_F, {}); }

// entries 树 → 一段词（权重写成 (tag:1.2)；lora 条目只带出触发词）
function entriesToText(entries) {
  const out = [];
  for (const e of entries || []) {
    if (e.kind === 'folder') continue;
    const t = String(e.text || '').trim();
    if (!t) continue;
    const w = Number(e.weight);
    const parts = t.split(',').map(s => s.trim()).filter(Boolean);
    for (const p of parts) {
      if (e.kind === 'lora') { out.push(p); continue; }
      out.push((Number.isFinite(w) && w > 0 && Math.abs(w - 1) > 1e-6) ? `(${p}:${w.toFixed(2).replace(/0+$/, '').replace(/\.$/, '')})` : p);
    }
  }
  // 去重，保序
  const seen = new Set();
  return out.filter(x => (seen.has(x.toLowerCase()) ? false : (seen.add(x.toLowerCase()), true))).join(', ');
}

function comfyGraph(o) {
  const base = String(o.base || '');
  const isMoss = /moss/i.test(base);
  const loras = Array.isArray(o.loras) ? o.loras : [];
  const g = {};
  let prev;
  if (isMoss) {
    g['1'] = { class_type: 'UNETLoader', inputs: { unet_name: base, weight_dtype: 'default' } };
    g['31'] = { class_type: 'CLIPLoader', inputs: { clip_name: 'qwen3.5_9b_moss_image_sft_w4a8_gptq.safetensors', type: 'moss_image', device: 'default' } };
    g['32'] = { class_type: 'VAELoader', inputs: { vae_name: 'moss_image_vae_bf16.safetensors' } };
    g['15'] = { class_type: 'ModelSamplingAuraFlow', inputs: { model: ['1', 0], shift: Number(o.shift) || 5, sampling: 'flow' } };
    prev = '15';
  } else {
    g['1'] = { class_type: 'CheckpointLoaderSimple', inputs: { ckpt_name: base } };
    prev = '1';
  }
  const chain = [];
  if (/moss/i.test(base)) chain.push({ n: /sft/i.test(base) ? 'moss8步加速image_sft_4_steps_lora_v2_600_avg_rank_72_bf16.safetensors' : 'moss_image\\MOSS-Image-Base-8-steps.safetensors', w: 0.7 });
  for (const l of loras) {
    if (!l || !(l.loader || l.name)) continue;
    chain.push({ n: l.loader || l.name, w: boundedWeight(l.weight) });
  }
  let k = 0;
  for (const c of chain) {
    const nid = 'lora_' + (++k);
    g[nid] = { class_type: 'LoraLoaderModelOnly', inputs: { model: [prev, 0], lora_name: c.n, strength_model: c.w } };
    prev = nid;
  }
  const clipRef = isMoss ? ['31', 0] : ['1', 1];
  g['4'] = { class_type: 'CLIPTextEncode', inputs: { clip: clipRef, text: String(o.pos || '') } };
  g['5'] = { class_type: 'CLIPTextEncode', inputs: { clip: clipRef, text: String(o.neg || '') } };
  g['6'] = isMoss
    ? { class_type: 'EmptyFlux2LatentImage', inputs: { width: Number(o.w) || 896, height: Number(o.h) || 1344, batch_size: 1 } }
    : { class_type: 'EmptyLatentImage', inputs: { width: Number(o.w) || 896, height: Number(o.h) || 1344, batch_size: 1 } };
  g['16'] = {
    class_type: 'KSampler',
    inputs: {
      model: [prev, 0], seed: Number(o.seed) > 0 ? Number(o.seed) : Math.floor(Math.random()*2**48), steps: Number(o.steps) || 8,
      cfg: Number.isFinite(Number(o.cfg)) ? Number(o.cfg) : 1,
      sampler_name: o.sampler || 'euler', scheduler: o.scheduler || 'simple', denoise: 1,
      positive: ['4', 0], negative: ['5', 0], latent_image: ['6', 0],
    },
  };
  g['17'] = { class_type: 'VAEDecode', inputs: { samples: ['16', 0], vae: isMoss ? ['32', 0] : ['1', 2] } };
  g['18'] = { class_type: 'SaveImage', inputs: { images: ['17', 0], filename_prefix: String(o.prefix || 'forge/out') } };
  return { graph: g, meta: { isMoss } };
}

async function comfyCall(p, opt, target = COMFY) {
  const r = await fetch(target + p, {signal:AbortSignal.timeout(30000),redirect:'error',...opt});
  const t = (await limited(r)).toString('utf8');
  let j = null;
  try { j = JSON.parse(t); } catch (e) {}
  return { status: r.status, json: j, text: t };
}

// 生成任务内存表：pid → {started, base, state, msg, images}
const GEN = new Map();

// ─── 绘图任务限流：会话并发 / 全局任务 / 有限队列 / 超时 / 重复提交保护 ───
const GEN_MAX_ACTIVE = Math.max(1, Number(process.env.LORA_MENU_GEN_MAX_ACTIVE || 4) || 4);
const GEN_MAX_PER_SESSION = Math.max(1, Number(process.env.LORA_MENU_GEN_MAX_PER_SESSION || 2) || 2);
const GEN_MAX_QUEUE = Math.max(0, Number(process.env.LORA_MENU_GEN_MAX_QUEUE || 20) || 20);
const GEN_QUEUE_TIMEOUT_MS = Math.max(1000, Number(process.env.LORA_MENU_GEN_QUEUE_TIMEOUT_MS || 120000) || 120000);
const GEN_TASK_TIMEOUT_MS = Math.max(1000, Number(process.env.LORA_MENU_GEN_TASK_TIMEOUT_MS || 600000) || 600000);
const GEN_DUP_WINDOW_MS = Math.max(0, Number(process.env.LORA_MENU_GEN_DUP_WINDOW_MS || 4000) || 4000);
const GEN_ACTIVE = new Map();       // slotKey -> {session, expiresAt}
const GEN_WAITERS = [];
const GEN_DUP = new Map();          // signature -> {at, pid}
const GEN_INFLIGHT = new Map();     // signature -> {promise}（同内容并发只发一次上游）
let GEN_SLOT_SEQ = 0;
let targetEpoch = 0, targetLease = null, preparing = 0;
const receipts = new Map();
function rememberReceipt(ticket) {
  // 只回收已结束的旧回执，不能淘汰排队或运行中的任务。
  if (receipts.size >= 1024) {
    for (const [id,old] of receipts) {
      if (old.finished && (!old.pid || !GEN.has(old.pid))) receipts.delete(id);
      if (receipts.size < 1024) break;
    }
  }
  receipts.set(ticket.id,ticket);
}
function currentLease() {
  if (targetLease && Date.now() >= targetLease.until) targetLease = null;
  return targetLease;
}
function targetBusy() {
  return deskQueue.hasWork() || preparing || GEN_ACTIVE.size || GEN_INFLIGHT.size || GEN_WAITERS.length;
}
function receiptFor(pid, req, local) {
  const ticket = receipts.get(pid);
  if (ticket && !local && ticket.session !== genSessionKey(req)) throw Error('任务不属于当前会话');
  return ticket;
}
function cancelJob(pid, job) {
  job.state = 'error';
  job.terminal = {ok:true, pid, state:'error', code:'GEN_CANCELLED', error:'任务已取消', images:[]};
  genSlotDone(pid);
  for (const [key, item] of GEN_DUP) if (item.pid === pid) GEN_DUP.delete(key);
}
async function cancelGeneration(pid, job) {
  if (job.terminal) return job.terminal.code === 'GEN_CANCELLED';
  if (job.remote && job.epoch !== targetEpoch) throw Error('原算力目标已变化');
  const queueState = async () => {
    const {json:q, status} = await comfyCall('/queue', undefined, job.comfy);
    if (status !== 200 || !Array.isArray(q?.queue_running) || !Array.isArray(q.queue_pending))
      throw Error('无法确认队列');
    const has = items => items.some(row => row?.[1] === pid);
    return has(q.queue_running) ? 'running' : has(q.queue_pending) ? 'pending' : '';
  };
  const state = await queueState();
  if (!state || job.terminal) return false;
  const pending = state === 'pending';
  const reply = await comfyCall(pending ? '/queue' : '/interrupt', {
    method:'POST', headers:{'content-type':'application/json'},
    body:JSON.stringify(pending ? {delete:[pid]} : {prompt_id:pid})
  }, job.comfy);
  if (reply.status < 200 || reply.status >= 300) throw Error('上游未接受取消');
  for (let i = 0; i < 5; i++) {
    if (!await queueState()) {
      const hist = await comfyCall('/history/'+encodeURIComponent(pid),undefined,job.comfy);
      if (hist.status !== 200 || !hist.json || hist.json[pid]?.status?.status_str === 'success') return false;
      if (job.terminal?.state === 'done') return false;
      cancelJob(pid,job);
      return true;
    }
    await new Promise(resolve => setTimeout(resolve,300));
  }
  return false;
}
const GEN_SESSION_SALT = randomBytes(16);   // 独立内部会话编号的盐（绝不返回给客户端、不是 Cookie 片段）

function genSessionKey(req) {
  const m = /(?:^|;\s*)lm_session=([^;]+)/.exec(String(req.headers.cookie || ''));
  const h = createHash('sha256').update(GEN_SESSION_SALT).update(m ? m[1] : ('anon:' + String((req.socket && req.socket.remoteAddress) || 'unknown')));
  return (m ? 'gs_' : 'ga_') + h.digest('hex').slice(0, 24);
}
function genCountSession(session) { let n = 0; for (const v of GEN_ACTIVE.values()) if (v.session === session) n++; return n; }
function genSlotKey() { return 'slot:' + (++GEN_SLOT_SEQ); }
function genPump() {
  while (GEN_ACTIVE.size < GEN_MAX_ACTIVE && GEN_WAITERS.length) {
    let idx = -1;
    for (let i = 0; i < GEN_WAITERS.length; i++) if (genCountSession(GEN_WAITERS[i].session) < GEN_MAX_PER_SESSION) { idx = i; break; }
    if (idx < 0) break;
    const e = GEN_WAITERS.splice(idx, 1)[0];
    if (e.done) continue;
    e.done = true; clearTimeout(e.timer);
    const k = genSlotKey(); GEN_ACTIVE.set(k, { session: e.session, expiresAt: Date.now() + GEN_TASK_TIMEOUT_MS });
    e.resolve({ ok: true, slotKey: k });
  }
}
function genCleanup() {
  const now = Date.now();
  for (const [k, v] of GEN_ACTIVE) if (v.expiresAt <= now) {
    if (v.pid) { const jj = GEN.get(v.pid); if (jj && jj.state !== 'done' && jj.state !== 'error') { jj.state = 'error'; jj.error = 'timeout'; jj.terminal = genTimeoutPayload(jj, v.pid); } }
    GEN_ACTIVE.delete(k);
  }
  for (const [k, v] of GEN_DUP) if (now - v.at > 60000) GEN_DUP.delete(k);
  for (const [id,t] of receipts) if (t.finished && now-t.finished > GEN_TASK_TIMEOUT_MS+600000 && !GEN.has(t.pid)) receipts.delete(id);
  genPump();
}
function genRelease(slotKey) { GEN_ACTIVE.delete(slotKey); genPump(); }
function genSlotDone(pid) { for (const [k, v] of GEN_ACTIVE) if (v && v.pid === pid) { GEN_ACTIVE.delete(k); genPump(); return true; } return false; }
function genWaitInfo(ticket) {
  if (ticket?.group) {
    let position = 0;
    for (const entry of GEN_WAITERS) {
      if (entry.session !== ticket.session) continue;
      position++;
      if (entry.group === ticket.group) return {queued:true,position,msg:'本会话排队第 '+position+' 位，空出名额后自动提交'};
    }
  }
  return {queued:false};
}
function acquireGenSlot(session, ticket) {
  genCleanup();
  if (GEN_ACTIVE.size < GEN_MAX_ACTIVE && genCountSession(session) < GEN_MAX_PER_SESSION) {
    const k = genSlotKey();
    GEN_ACTIVE.set(k, { session, expiresAt: Date.now() + GEN_TASK_TIMEOUT_MS });
    return Promise.resolve({ ok: true, slotKey: k });
  }
  if (GEN_WAITERS.length >= GEN_MAX_QUEUE) return Promise.resolve({ ok: false, status: 429, code: 'GEN_QUEUE_FULL', error: '出图队列已满，请稍后再试' });
  return new Promise((resolve) => {
    const e = { session,group:ticket?.group,resolve,done:false,timer:null };
    // Async receipts do not hold an HTTP connection. Only expire them on an explicit queue timeout.
    if (!ticket || Number(process.env.LORA_MENU_GEN_QUEUE_TIMEOUT_MS)>0) {
      e.timer = setTimeout(() => {
        if (e.done) return;
        e.done = true;
        const i = GEN_WAITERS.indexOf(e);
        if (i >= 0) GEN_WAITERS.splice(i,1);
        resolve({ ok:false,status:429,code:'GEN_QUEUE_TIMEOUT',error:'排队超时，请稍后再试' });
      }, GEN_QUEUE_TIMEOUT_MS);
    }
    if (ticket) ticket.drop = () => {
      const i = GEN_WAITERS.indexOf(e);
      if (e.done || i < 0) return false;
      GEN_WAITERS.splice(i,1); clearTimeout(e.timer); e.done = true;
      resolve({ok:false,status:409,code:'GEN_CANCELLED',error:'任务已取消'});
      return true;
    };
    GEN_WAITERS.push(e); genPump();
  });
}
const genCleanupTimer = setInterval(genCleanup, 30000); if (genCleanupTimer.unref) genCleanupTimer.unref();

// P0-5：任务响应只给显式白名单字段，绝不把内部 GEN 对象（session/slotKey/expiresAt/cachedOut）直接回给客户端。
function genPublicMeta(job) {
  if (!job || typeof job !== 'object') return null;
  return { started: job.started, base: job.base, nodes: job.nodes, remote: !!job.remote, state: job.state || 'running' };
}
// 第五轮 P0-2：图片身份统一为 `type:relpath`（temp / output 同名不同命，绝不混）。
function genOutKey(outType, rel) { return (outType === 'temp' ? 'temp' : 'output') + ':' + String(rel || '').replace(/\\/g, '/'); }
// P0-2（第四轮）：服务端维护「该任务实际产出的文件清单」——输出图片归属要同时验会话、任务、具体文件。
function genRecordOutputs(job, ent) {
  if (!job || !ent || !ent.outputs) return;
  if (!(job.outputFiles instanceof Set)) job.outputFiles = new Set();
  for (const nodeId of Object.keys(ent.outputs || {})) for (const im of (ent.outputs[nodeId].images || [])) {
    const rel = String((im.subfolder ? im.subfolder + '/' : '') + im.filename).replace(/\\/g, '/');
    if (rel) job.outputFiles.add(genOutKey(im.type === 'temp' ? 'temp' : 'output', rel));
  }
}
function genImageItems(ent, pid, job) {
  const useRemote = job ? !!job.remote : !isLocalComfy(COMFY);
  const images = [];
  for (const nodeId of Object.keys(ent.outputs || {})) for (const im of (ent.outputs[nodeId].images || [])) {
    const rel = (im.subfolder ? im.subfolder + '/' : '') + im.filename;
    const qExtra = '&pid=' + encodeURIComponent(pid) + (useRemote ? '&remote=1':'') + (im.type === 'temp' ? '&type=temp':'');
    images.push({ node: nodeId, filename: im.filename, subfolder: im.subfolder || '', type: im.type || 'output', url: '/api/out?f=' + encodeURIComponent(rel) + qExtra });
  }
  return images;
}
function genTerminalPayload(job, pid, ent) {
  const status = ent.status || {};
  const state = (status.completed === true && status.status_str === 'success') ? 'done' : (status.status_str === 'error' ? 'error' : '');
  if (!state) return null;
  return { ok: true, pid, state, msg: status.status_str || '', images: genImageItems(ent, pid, job), meta: genPublicMeta(job),
    error: (status.messages || []).filter(m => m[0] === 'execution_error').map(m => m[1])[0] || null };
}
function genTimeoutPayload(job, pid) {
  return { ok: true, pid, state: 'error', msg: 'timeout', images: [], meta: genPublicMeta(job), error: '出图任务超时，已释放排队名额' };
}
// P1-4：客户端走了也要在服务端继续推动终态/释放名额（5s 一次轻量查 ComfyUI /history）。
let GEN_SYNC_BUSY = false;
async function genSyncOnce() {
  if (GEN_SYNC_BUSY) return;
  GEN_SYNC_BUSY = true;
  try {
    for (const [pid, job] of GEN) {
      if (!job || job.state === 'done' || job.state === 'error') continue;
      if (job.expiresAt && Date.now() > job.expiresAt) { job.state = 'error'; job.error = 'timeout'; job.terminal = genTimeoutPayload(job, pid); genSlotDone(pid); continue; }
      try {
        const hr = await comfyCall('/history/' + encodeURIComponent(pid), undefined, job.comfy || COMFY);
        if (job.terminal) continue;
        const ent = hr.json && hr.json[pid];
        if (ent && !job.terminal) {
          genRecordOutputs(job, ent);
          const st = ent.status || {};
          if (st.completed === true && st.status_str === 'success') job.state = 'done';
          else if (st.status_str === 'error') job.state = 'error';
          if (job.state === 'done' || job.state === 'error') { job.terminal = genTerminalPayload(job, pid, ent); genSlotDone(pid); }
        }
      } catch (e) {}
    }
  } finally { GEN_SYNC_BUSY = false; }
}
const genSyncTimer = setInterval(() => { genSyncOnce().catch(() => {}); }, Math.max(1000, Number(process.env.LORA_MENU_GEN_SYNC_MS || 5000) || 5000)); if (genSyncTimer.unref) genSyncTimer.unref();

/* ══════════ 漫画工作台（moss-manga-studio）══════════
   它是个自带前端的独立小服务，前端全用绝对路径（/api/...、/app.mjs），
   挂到 /manga/ 子路径下会全断，所以让它自己占一个端口，这边用 iframe 嵌。
   进程由本服务拉起，数据落到 plugin_data 里（跟着 DATA 走，插件更新不丢）。 */
const MANGA_DIR = path.join(HERE, 'manga');
const MANGA_PORT = Number(process.env.LORA_MENU_MANGA_PORT || 5199);
let MANGA_PROC = null;

function mangaHealth() {
  return new Promise((ok) => {
    const rq = http.get({ host: '127.0.0.1', port: MANGA_PORT, path: '/api/health', timeout: 800 }, (r) => {
      let s = '';
      r.setEncoding('utf8');
      r.on('data', (d) => { s += d; });
      r.on('end', () => { try { ok(JSON.parse(s)); } catch (e) { ok({}); } });
    });
    rq.on('error', () => ok(null));
    rq.on('timeout', () => { rq.destroy(); ok(null); });
  });
}
async function mangaPing() { return (await mangaHealth()) !== null; }

let mangaStarting;
function ensureManga() {
  return mangaStarting ??= startManga().finally(() => { mangaStarting = null; });
}
async function startManga() {
  const entry = path.join(MANGA_DIR, 'server.mjs');
  if (!fs.existsSync(entry)) return { ok: false, error: '漫画工作台没装进来：' + entry };
  const ARCHIVE = path.join(DATA, 'manga', 'archive');
  const h = await mangaHealth();
  if (h) {
    const a = String(h.archive || '');
    if (a && path.resolve(a).toLowerCase() !== path.resolve(ARCHIVE).toLowerCase()) {
      return { ok: false, error: `端口 ${MANGA_PORT} 被别的旧进程占着（它用的是 ${a}），先把它关掉` };
    }
    return { ok: true, port: MANGA_PORT, url: `http://127.0.0.1:${MANGA_PORT}/`, spawned: false };
  }
  let mangaErrTail = '';
  try {
    const env = Object.assign({}, process.env, {
      PORT: String(MANGA_PORT),
      HOST: '127.0.0.1',
      LORA_MENU_COMFY: COMFY,
      MOSS_CONFIG: path.join(DATA, 'manga', 'config'),
      MOSS_ARCHIVE: ARCHIVE,
    });
    MANGA_PROC = spawn(process.execPath, [entry], { cwd: MANGA_DIR, env, stdio: ['ignore','ignore','pipe'], windowsHide: true });
    if (MANGA_PROC.stderr) MANGA_PROC.stderr.on('data', (d) => {
      const s = String(d); mangaErrTail = (mangaErrTail + s).slice(-2000); console.error('[manga]', s.trim());
    });
    MANGA_PROC.on('exit', () => { MANGA_PROC = null; });
    MANGA_PROC.on('error', () => { MANGA_PROC = null; });
    MANGA_PROC.unref();
  } catch (e) {
    return { ok: false, error: '拉不起来：' + (e.message || e) };
  }
  for (let i = 0; i < 80; i++) {
    await new Promise((r) => setTimeout(r, 250));
    if (await mangaPing()) return { ok: true, port: MANGA_PORT, url: `http://127.0.0.1:${MANGA_PORT}/`, spawned: true };
  }
  return { ok: false, error: `漫画工作台 20 秒没起来（端口 ${MANGA_PORT}）` + (mangaErrTail ? '：' + mangaErrTail.slice(-300) : '') };
}

function validateParams(params) {
  if (params == null) return;
  const keys = ['steps','w','h','cfg','shift','base','kind','workflow','seed','prefix','sampler','scheduler','denoise','width','height','batch_size','model','clip','vae'];
  if (typeof params !== 'object' || Array.isArray(params) || Object.keys(params).some(k=>!keys.includes(k))) throw Error('非法出图参数');
  if (params.prefix && /[:\\]|(^|\/)\.\.(\/|$)|^\//.test(params.prefix)) throw Error('非法输出目录');
}
let pendingWrite = Promise.resolve();

import {lookup} from 'node:dns/promises';
import httpsImage from 'node:https';
import {execFile as execAsync} from 'node:child_process';

async function publicImage(value,signal) {
  const u = new URL(value);
  if (!['http:','https:'].includes(u.protocol) || u.username || u.password || u.port) throw Error('非法图片地址');
  const {address} = await lookup(u.hostname,{family:4});
  const [a,b] = address.split('.').map(Number);
  if (a===0 || a===10 || a===127 || a>=224 || (a===100 && b>=64 && b<128) ||
      (a===169 && b===254) || (a===172 && b>=16 && b<=31) || (a===192 && [0,168].includes(b)) ||
      (a===198 && [18,19].includes(b))) throw Error('禁止内网地址');
  return new Promise((resolve,reject) => {
    (u.protocol === 'https:' ? httpsImage : http).get(u,{
      signal, family:4, lookup:(_,options,cb)=>cb(null,address,4)
    }, r => {
      if (r.statusCode !== 200) { r.destroy(); reject(Error('图片下载失败')); return; }
      resolve(r);
    }).on('error',reject);
  });
}

import {atomic,childPath,requestObject} from './http-guards.mjs';

function boundedWeight(value) {
  const w = Number(value ?? 1);
  if (!Number.isFinite(w)) throw Error('无效权重');
  return Math.min(2, Math.max(-2,w));
}

function normLoraPath(s) {
  return String(s || '').trim().replace(/\\/g, '/').toLowerCase();
}
function sameChainList(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length || !a.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (!normLoraPath(a[i]?.loader) || normLoraPath(a[i]?.loader) !== normLoraPath(b[i]?.loader)) return false;
    const wa = Number(a[i]?.weight ?? 1), wb = Number(b[i]?.weight ?? 1);
    if (!Number.isFinite(wa - wb) || Math.abs(wa - wb) > 1e-6) return false;
  }
  return true;
}
function normalizePromptTags(raw) {
  const s = String(raw || '').trim();
  if (!s) return [];
  const seen = new Set();
  const out = [];
  for (const part of s.split(/[,，\r\n]+/)) {
    const tag = part.trim().replace(/\s+/g, ' ');
    if (!tag) continue;
    const key = tag.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(tag);
  }
  return out;
}
function trimUnbalancedCloseParen(s) {
  let out = String(s || '').trim();
  while (out.endsWith(')')) {
    const opens = (out.match(/\(/g) || []).length;
    const closes = (out.match(/\)/g) || []).length;
    if (closes > opens) out = out.slice(0, -1).trim();
    else break;
  }
  return out;
}
function extractPresetPromptFromDesc(desc) {
  const text = String(desc || '').trim();
  if (!text) return '';
  const pieces = [];
  const re = /(?:画师串|画师标签|提示词前缀|触发词)(?:（[^）]*）|\([^)]*\))?(?:\s*[:：]\s*|\s+(?=[@A-Za-z0-9]))([^\r\n;；。）]+)/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const chunk = trimUnbalancedCloseParen(m[1] || '');
    if (chunk) pieces.push(chunk);
  }
  if (!pieces.length) {
    const atMatches = text.match(/(?:^|[\s,，、;；:：（(])(@[A-Za-z0-9_.\-]+(?:\([^)]*\))?(?: [A-Za-z0-9_.\-]+){0,2})/g);
    if (atMatches) {
      for (const hit of atMatches) {
        const cleaned = trimUnbalancedCloseParen(hit.replace(/^[\s,，、;；:：（(]+/, ''));
        if (cleaned.startsWith('@')) pieces.push(cleaned);
      }
    }
  }
  return normalizePromptTags(pieces.join(', ')).join(', ');
}
function effectivePresetPrompt(preset) {
  if (!preset || typeof preset !== 'object') return '';
  const explicit = normalizePromptTags(preset.prompt || '').join(', ');
  if (explicit) return explicit;
  return extractPresetPromptFromDesc(preset.desc || '');
}
// Keep handwritten tags independent of notes. Older records have no source flag.
function updatePresetText(preset, input) {
  const previous = normalizePromptTags(preset.prompt).join(', ');
  const wasAuto = preset.promptSource === 'desc' ||
    (!preset.promptSource && previous === extractPresetPromptFromDesc(preset.desc));
  if (Object.hasOwn(input, 'desc')) preset.desc = String(input.desc || '').trim();
  const provided = Object.hasOwn(input, 'prompt');
  const value = provided ? normalizePromptTags(input.prompt).join(', ') : previous;
  const auto = !value || (wasAuto && value === previous);
  const prompt = auto ? extractPresetPromptFromDesc(preset.desc) : value;
  if (prompt) {
    preset.prompt = prompt;
    preset.promptSource = auto ? 'desc' : 'manual';
  } else {
    delete preset.prompt;
    delete preset.promptSource;
  }
}

function presetById(id, presets = readJSON(PRESETS_F, {}).presets) {
  if (!id || !Array.isArray(presets)) return null;
  return presets.find(p => p.id === id) || presets.find(p => p.name === id);
}

function selectionMeta(chain, source, presets) {
  const id = String(source?.presetId || '').trim();
  if (!id) {
    const prompt = normalizePromptTags(source?.presetPrompt).join(', ');
    return prompt && chain.length ? {presetPrompt: prompt} : {};
  }
  const preset = presetById(id, presets);
  if (!preset || preset.id !== id || !sameChainList(chain, preset.chain)) return {};
  const prompt = effectivePresetPrompt(preset);
  return {presetId: preset.id, presetName: preset.name, ...(prompt ? {presetPrompt: prompt} : {})};
}

function currentSelection(presets) {
  const selected = readJSON(SEL_F, {chain: []});
  const {presetId, presetName, presetPrompt, ...rest} = selected;
  const meta = selectionMeta(selected.chain, selected, presets);
  if (presetId && rest.note === '预设：' + presetName) {
    rest.note = meta.presetName ? '预设：' + meta.presetName : '从上到下就是挂载顺序';
  }
  return {...rest, ...meta};
}

function savePresetChanges(doc, id) {
  writeJSON(PRESETS_F, doc);
  if (readJSON(SEL_F, {})?.presetId === id) {
    writeJSON(SEL_F, {...currentSelection(doc.presets), updated: new Date().toISOString()});
  }
}

function mergePresetPrompt(presetPrompt, userPos) {
  const rawPos = String(userPos || '');
  const pTags = normalizePromptTags(presetPrompt);
  if (!pTags.length) return { pos: rawPos, applied: '' };
  const existing = new Set(normalizePromptTags(rawPos).map(t => t.toLowerCase()));
  const posLower = rawPos.toLowerCase().replace(/\s+/g, ' ');
  const missing = [];
  for (const tag of pTags) {
    const tl = tag.toLowerCase();
    if (existing.has(tl)) continue;
    if (tag.startsWith('@')) {
      const esc = tl.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      if (new RegExp(`(?:^|[\\s,，;；(（])${esc}(?=$|[\\s,，;；)）]|[:：]\\s*[-+]?\\d*\\.?\\d+\\s*[)）])`).test(posLower)) continue;
    }
    missing.push(tag);
  }
  if (!missing.length) return { pos: rawPos, applied: '' };
  const applied = missing.join(', ');
  const trimmed = rawPos.trim();
  return { pos: trimmed ? `${applied}, ${trimmed}` : applied, applied };
}
async function limited(response, cap = 64 * 1024 * 1024) {
  const chunks = [];
  let n = 0;
  // fetch Response 用 response.body（ReadableStream）；node http.get 的 IncomingMessage 本身可迭代，没有 .body
  const stream = response && response.body ? response.body : response;
  for await (const chunk of stream) {
    if ((n += chunk.length) > cap) throw Error('响应过大');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

// ─── 远程权限隔离 / HTTP 方法白名单 ───────────────────────────────
// 每个已知接口先按表校验 HTTP 方法：写接口不再「万能方法」，GET 只读、POST 才写。
const API_METHOD_RULES = [
  [/^\/api\/models\/manage$/, ['POST']],
  [/^\/api\/health$/, ['GET', 'HEAD']],
  [/^\/api\/auth\/(?:session|status)$/, ['GET']],
  [/^\/api\/auth\/(?:login|logout)$/, ['POST']],
  [/^\/api\/items$/, ['GET']],
  [/^\/api\/accel-loras$/, ['GET']],
  [/^\/api\/manga\/url$/, ['GET']],
  [/^\/api\/auto-zh$/, ['GET', 'POST']],
  [/^\/api\/prompts$/, ['GET']],
  [/^\/api\/prompts\/import$/, ['POST']],
  [/^\/api\/prompt$/, ['GET']],
  [/^\/api\/prompt-selected$/, ['GET', 'POST']],
  [/^\/api\/selected$/, ['GET', 'POST']],
  [/^(?:\/api)?\/preset-thumb\//, ['GET', 'POST']],
  [/^\/api\/presets$/, ['GET', 'POST']],
  [/^\/api\/removed$/, ['GET', 'POST']],
  [/^\/api\/remove$/, ['GET', 'POST']],
  [/^\/api\/scan$/, ['POST']],
  [/^\/api\/dedup$/, ['GET', 'POST']],
  [/^\/api\/dedup\/disk$/, ['POST']],
  [/^\/api\/cats$/, ['GET', 'POST']],
  [/^\/api\/item-cat$/, ['POST']],
  [/^(?:\/api)?\/thumb\//, ['GET', 'POST']],
  [/^\/api\/tags\/custom$/, ['GET', 'POST']],
  [/^\/api\/tags\/card-img\//, ['GET']],
  [/^\/api\/tags\/presets$/, ['GET', 'POST']],
  [/^\/api\/tags\/pgcat$/, ['GET']],
  [/^\/api\/tags\/danbooru-rand-char$/, ['GET']],
  [/^\/api\/tags$/, ['GET']],
  [/^\/api\/costumes$/, ['GET']],
  [/^\/api\/costumes\/prompt$/, ['POST']],
  [/^\/api\/poses$/, ['GET']],
  [/^\/api\/studio$/, ['GET']],
  [/^\/api\/loras-meta$/, ['POST']],
  [/^\/api\/forge$/, ['GET', 'POST']],
  [/^\/api\/skill$/, ['GET', 'POST']],
  [/^\/api\/comfy-target$/, ['GET', 'POST']],
  [/^\/api\/gen\/ping$/, ['GET']],
  [/^\/api\/workflows$/, ['GET']],
  [/^\/api\/gen\/settings$/, ['POST']],
  [/^\/api\/ui-prefs$/, ['GET', 'POST']],
  [/^\/api\/gen$/, ['GET', 'POST']],
  [/^\/api\/out$/, ['GET']],
  [/^\/api\/ext-img$/, ['GET']],
];
function allowedRouteMethods(method, pathname) {
  const m = method === 'HEAD' ? 'GET' : method;
  for (const [re, allowed] of API_METHOD_RULES) if (re.test(pathname)) return allowed.includes(m);
  return null;
}
// P0-4 / 第四轮：普通远程会话采用「写操作允许列表」而不是黑名单——不在表里的写请求一律 403。
// 第四轮再收紧：共享衣装提示词（/api/costumes/prompt）以及共享配置（selected/prompt-selected/forge/gen-settings）
// 全部只读；普通远程会话唯一允许的写是发起生成本身（请求里带完整 pos/neg/loras/params，不需要改共享存档）。
const REMOTE_WRITE_ALLOW = new Set(['/api/gen']);
const STUDIO_MODULES_ON = process.env.LORA_MENU_ENABLE_STUDIO_MODULES === '1';
const ROULETTE_PORT = Number(process.env.LORA_ROULETTE_PORT || 3010);
const PROMPT_CRAFT_PORT = Number(process.env.PROMPT_CRAFT_BRIDGE_PORT || 5189);
const LOCAL_ONLY_PATHS_ANY = new Set(['/api/scan', '/api/dedup', '/api/dedup/disk']);
function isLocalOnlyBlocked(method, pathname) {
  if (LOCAL_ONLY_PATHS_ANY.has(pathname)) return true;
  if (STUDIO_MODULES_ON && (pathname.startsWith('/api/prompt-craft/') || pathname.startsWith('/api/roulette/') || pathname.startsWith('/api/anima-wardrobe/'))) return false;
  const isWrite = !['GET', 'HEAD', 'OPTIONS'].includes(method);
  if (isWrite && !REMOTE_WRITE_ALLOW.has(pathname)) return true;
  return false;
}
function proxyLocalHttp(req, res, targetPort, targetPath, timeoutMs = 120000) {
  return new Promise((resolve) => {
    const headers = {};
    if (req.headers['content-type']) headers['content-type'] = req.headers['content-type'];
    if (req.headers['content-length']) headers['content-length'] = req.headers['content-length'];
    headers['host'] = '127.0.0.1:' + targetPort;
    const proxyReq = http.request({ host: '127.0.0.1', port: targetPort, method: req.method, path: targetPath, headers, timeout: timeoutMs }, (pr) => {
      const ct = pr.headers['content-type'] || 'application/octet-stream';
      const outHeaders = { 'Content-Type': ct, 'Cache-Control': res.getHeader('Cache-Control') || 'private, no-store', 'X-Content-Type-Options': 'nosniff' };
      res.writeHead(pr.statusCode || 502, outHeaders);
      pr.pipe(res);
      pr.on('end', () => resolve(true));
      pr.on('error', () => { try { res.destroy(); } catch {} resolve(true); });
    });
    req.once('aborted', () => proxyReq.destroy());
    req.once('error', err => proxyReq.destroy(err));
    res.once('close', () => {
      if (!res.writableFinished) proxyReq.destroy();
      resolve(true);
    });
    proxyReq.on('timeout', () => {
      proxyReq.destroy(new Error('timeout'));
    });
    proxyReq.on('error', (err) => {
      if (!res.destroyed && !res.headersSent) send(res, 502, JSON.stringify({ ok: false, error: '本机子服务未响应：' + String(err.message || err) }));
      resolve(true);
    });
    if (req.method === 'GET' || req.method === 'HEAD') proxyReq.end();
    else req.pipe(proxyReq);
  });
}

import { createModelManager } from './model-manager.mjs';
const modelManager = createModelManager({root:LORAS,data:DATA,reload:reloadItems,authorized:authorizedLoraRealPath,
  findThumb,findCftThumb,loadCftThumbIndex,isAccelName,limited,
  paths:{items:ITEMS_F,accel:ACCEL_F,sel:SEL_F,presets:PRESETS_F,removed:REMOVED_F}});
import { createDiskDedup } from './file-dedup.mjs';
const diskDedup = createDiskDedup({loras:LORAS,reload:reloadItems,
  paths:{items:ITEMS_F,accel:ACCEL_F,sel:SEL_F,presets:PRESETS_F,removed:REMOVED_F}});
import {createWorkspaceQueue} from './workspace-queue.mjs';
async function submitGeneration(j,req,res,localOperator,send){
    if (currentLease()) return send(res,409,JSON.stringify({ok:false,error:'算力切换中，请稍后提交'}));
    preparing++;
    try {
      const F = forgeLoad();
      const rawPos = j.pos != null ? String(j.pos) : entriesToText(F.positive);
      const neg = j.neg != null ? String(j.neg) : entriesToText(F.negative);
      validateParams(j.params);
      const pr = Object.assign({}, F.params || {}, j.params || {});
      const target = COMFY, epoch = targetEpoch;
      if (j.params?.seed == null) pr.seed = -1;
      for (const [key,max] of [['w',4096],['h',4096],['steps',150]]) {
        const n = Number(pr[key] ?? 0);
        if (!Number.isInteger(n) || n < 0 || n > max) throw Error('参数越界 ' + key);
      }
      const loras = Array.isArray(j.loras) ? j.loras : [];
      if (loras.length > 128 || loras.some(l => !l || typeof l !== 'object')) throw Error('非法 LoRA');
      for (const l of loras) l.weight = boundedWeight(l.weight);
      // 预设附带触发词 / 画师串解析（显式 presetPrompt > presetId > 已套用 selected.json 链匹配兜底）
      const explicitPrompt = Object.hasOwn(j, 'presetPrompt');
      const requestedId = String(j.presetId || '').trim();
      let source = j;
      let resolvedPresetPrompt = '';
      if (explicitPrompt) {
        resolvedPresetPrompt = normalizePromptTags(j.presetPrompt).join(', ');
      } else if (requestedId) {
        const preset = presetById(requestedId);
        resolvedPresetPrompt = effectivePresetPrompt(preset);
        if (preset) source = {presetId: preset.id};
      } else if (loras.length) {
        const selected = currentSelection();
        if (sameChainList(selected.chain, loras)) {
          source = selected;
          resolvedPresetPrompt = selected.presetPrompt || '';
        }
      }
      const mergedPos = rawPos.trim() ? mergePresetPrompt(resolvedPresetPrompt, rawPos) : { pos: rawPos, applied: '' };
      let pos = mergedPos.pos;
      let appliedPresetPrompt = mergedPos.applied;
      let presetWarning = '';
      let graph = null, notes = [], syncedChain = 0;
      const wfName = String(j.workflow ?? j.params?.workflow ?? F.workflow ?? pr.workflow ?? '');
      if (wfName && wfName !== F.workflow && !Object.hasOwn(j.params||{},'base')) {pr.base=''; pr.kind='';}
      if (wfName) {
        let wfj = await readRemoteWorkflow(wfName, 5000, target);
        if (!wfj) {
          const file = wfPath(wfName);
          if (!file) return send(res, 400, JSON.stringify({ ok: false, error: '工作流文件不在了：' + wfName }));
          try { wfj = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) {
            return send(res, 400, JSON.stringify({ ok: false, error: '这个工作流读不动：' + String(e && e.message || e) }));
          }
        }
        graph = await uiToApi(wfj, target, epoch);
        if (!Object.keys(graph).length) return send(res, 400, JSON.stringify({ ok: false, error: '这个工作流里没有能提交的节点' }));
        const hasK2Editorial = Object.values(graph).some(nd => nd && nd.class_type === 'K2EditorialBuilder');
        if (!rawPos.trim() && !hasK2Editorial) return send(res, 400, JSON.stringify({ ok: false, error: '正向是空的，先写点东西' }));
        // 尺寸只认这次请求里显式给的 w/h；forge 面板里的默认值不当作「指定」
        const jw = (j.params && Number(j.params.w) > 0) ? Number(j.params.w) : 0;
        const jh = (j.params && Number(j.params.h) > 0) ? Number(j.params.h) : 0;
        const injected = injectWorkflow(graph, {
          target, workflowResolution: j.workflowResolution === true,
          pos, neg, steps: j.params?.steps, stepsForce: j.stepsForce === true,
          cfg: j.params?.cfg, sampler: j.params?.sampler, scheduler: j.params?.scheduler,
          seed: pr.seed, base: pr.base, kind: pr.kind, modelNodeIds: j.modelNodeIds, loras, w: jw, h: jh,
        });
        notes = injected.notes;
        if (!injected.positiveWritten && resolvedPresetPrompt) {
          appliedPresetPrompt = '';
          pos = rawPos;
          presetWarning = '工作流自行生成正向词或没有可写入的正向节点，本次未附加预设触发词';
          notes.push(presetWarning);
        }
      } else {
        if (!rawPos.trim()) return send(res, 400, JSON.stringify({ ok: false, error: '正向是空的，先写点东西' }));
        graph = comfyGraph({
          base: pr.base, pos, neg, loras,
          steps: pr.steps, cfg: pr.cfg, shift: pr.shift, w: pr.w, h: pr.h, seed: pr.seed,
          sampler: pr.sampler, scheduler: pr.scheduler, prefix: pr.prefix,
        }).graph;
      }
      if (appliedPresetPrompt) notes.push('预设触发词：' + appliedPresetPrompt);
      if (j.dry) return send(res, 200, JSON.stringify({ ok: true, dry: true, notes, appliedPresetPrompt, presetWarning, pos, nodes: Object.keys(graph).length, graph }));
      // Preserve the active identity on local sync. A one-off prompt override
      // never changes the preset definition. Remote jobs are always read-only.
      if (j.syncSelection === true && localOperator && loras.length) {
        const chain = loras.filter(c => typeof c.loader === 'string' && c.loader)
          .map(({loader, weight}) => ({loader, weight}));
        if (chain.length) {
          const meta = selectionMeta(chain, source);
          writeJSON(SEL_F, {updated: new Date().toISOString(), note: '出图时同步（本次提交）', chain, ...meta});
          syncedChain = chain.length;
        }
      }
      const genSession = genSessionKey(req);
      const genSig = createHash('sha256').update(JSON.stringify([genSession,target,epoch,pos,neg,
        loras.map(l => [l.loader || l.name, l.weight]),pr,wfName,j.stepsForce===true,
        j.workflowResolution===true,j.modelNodeIds ?? null,j.params ?? {}])).digest('hex');
      const dup0 = GEN_DUP.get(genSig);
      if (dup0 && GEN.has(dup0.pid) && Date.now() - dup0.at < GEN_DUP_WINDOW_MS) {
        return send(res, 200, JSON.stringify({ ok: true, duplicate: true, pid: dup0.pid, pos, appliedPresetPrompt, presetWarning, nodes: Object.keys(graph).length, notes: ['重复提交：沿用上一次任务'] }));
      }
      // P1-3：在第一个 await 前同步登记 in-flight —— 同会话同 payload 的并发只允许一个真的去 comfyCall。
      const inflight0 = GEN_INFLIGHT.get(genSig);
      if (inflight0) {
        if (inflight0.ticket && j.asyncQueue === true) {
          const group = inflight0.group;
          if (group.size >= 32) return send(res,409,JSON.stringify({ok:false,error:'相同任务已在提交，请稍后查询'}));
          const observer = {id:'queued_'+randomBytes(16).toString('hex'),session:genSession,
            group,drop:group.values().next().value.drop};
          group.add(observer);
          rememberReceipt(observer);
          return send(res,202,JSON.stringify({ok:true,pid:observer.id,duplicate:true,pos,appliedPresetPrompt,presetWarning,nodes:Object.keys(graph).length,...genWaitInfo(observer)}));
        }
        try {
          const shared = await inflight0.promise;
          if (shared?.body?.ok) return send(res,200,JSON.stringify({...shared.body,pos,appliedPresetPrompt,presetWarning}));
          return send(res, (shared && shared.status) || 409, JSON.stringify((shared && shared.body) || { ok: false, error: '同请求正在提交，请稍候' }));
        } catch (e) {}
        return send(res, 409, JSON.stringify({ ok: false, error: '同内容任务正在提交，请稍候', code: 'GEN_INFLIGHT' }));
      }
      let resolveInflight = null;
      const inflightPromise = new Promise((r) => { resolveInflight = r; });
      if (res.destroyed) return;
      // 新客户端先取得本地回执，排队和上游提交均能通过该编号查询。
      const ticket = j.asyncQueue === true ? {id:'queued_'+randomBytes(16).toString('hex'),session:genSession} : null;
      const group = new Set();
      if (ticket) { group.add(ticket); ticket.group = group; }
      GEN_INFLIGHT.set(genSig, { promise: inflightPromise, at: Date.now(), ticket, group });
      const finishInflight = (status, bodyObj) => {
        for (const receipt of group) {
          receipt.finished = Date.now();
          receipt.drop = null;
          receipt.pid = bodyObj.pid;
          receipt.error = bodyObj.error;
          receipt.code = bodyObj.code;
        }
        resolveInflight({ status, body: bodyObj });
        GEN_INFLIGHT.delete(genSig);
      };
      const waiting = acquireGenSlot(genSession, ticket);
      if (ticket) {
        rememberReceipt(ticket);
        send(res,202,JSON.stringify({ok:true,pid:ticket.id,nodes:Object.keys(graph).length,notes,appliedPresetPrompt,presetWarning,pos,...genWaitInfo(ticket)}));
      }
      const slot = await waiting;
      if (!slot.ok || (!ticket && res.destroyed)) {
        if (slot.ok) genRelease(slot.slotKey);
        const b = {ok:false,error:slot.error || '提交已断开',code:slot.code};
        finishInflight(slot.status || 409,b);
        if (!ticket && !res.destroyed) return send(res,slot.status,JSON.stringify(b));
        return;
      }
      if (syncedChain) notes = notes.concat(['lora 已同步到挂载链 ' + syncedChain + ' 条']);
      let r;
      try {
        r = await comfyCall('/prompt', {
          method: 'POST', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ prompt: graph, client_id: 'lora-menu-studio' }),
        }, target);
      } catch (e) {
        genRelease(slot.slotKey);
        const b = { ok: false, error: '连不上 ComfyUI（' + COMFY + '）：' + String(e && e.message || e) };
        finishInflight(502, b);
        if (!ticket) return send(res, 502, JSON.stringify(b));
        return;
      }
      if (r.status !== 200 || !r.json || !r.json.prompt_id) {
        const detail = (r.json && (r.json.error || r.json.message)) || r.text.slice(0, 600);
        let errMsg = (detail && typeof detail === 'object' && detail.message)
          ? String(detail.message)
          : (typeof detail === 'string' && detail ? detail : 'ComfyUI 拒绝了这个图');
        if (errMsg.includes('12809') || errMsg.includes('工作空间已停止')) {
          errMsg = `云端工作空间已休眠/关机（${errMsg}），请先发 /y 云端1 或 /c 启动云端 唤醒后再画`;
        }
        const code = (r.status >= 400 && r.status < 500) ? r.status : 502;
        genRelease(slot.slotKey);
        const b = { ok: false, error: errMsg, detail, nodes: graph };
        finishInflight(code, b);
        if (!ticket) return send(res, code, JSON.stringify(b));
        return;
      }
      const pid = r.json.prompt_id;
      const isRemote = !isLocalComfy(target);
      while (GEN.size >= 512) {
        const expired = [...GEN].find(([,job]) => job.terminal);
        if (!expired) break;
        GEN.delete(expired[0]);
        for (const [id,t] of receipts) if (t.pid === expired[0]) receipts.delete(id);
      }
      GEN.set(pid, { epoch, started: Date.now(), base: pr.base, nodes: Object.keys(graph).length, pos: pos.slice(0, 400), comfy: target, remote: isRemote, cachedOut: {}, outputFiles: new Set(), session: genSession, expiresAt: Date.now() + GEN_TASK_TIMEOUT_MS, slotKey: slot.slotKey, state: 'running' });
      const slotRec = GEN_ACTIVE.get(slot.slotKey); if (slotRec) slotRec.pid = pid;
      GEN_DUP.set(genSig, { at: Date.now(), pid });
      const okBody = { ok: true, pid, nodes: Object.keys(graph).length, pos, neg, workflow: wfName, notes, appliedPresetPrompt, presetWarning };
      finishInflight(200, okBody);
      if (!ticket) return send(res, 200, JSON.stringify(okBody));
      return;
    } finally { preparing--; }
  }

// Desktop job registry, separate from the ordinary remote generation API.
const deskReq={headers:{},socket:{remoteAddress:'127.0.0.1'}};
const deskSession=genSessionKey(deskReq);
let deskProbeAt=0,deskReachable=false,deskProbeTarget='';
const deskQueue=createWorkspaceQueue({
  file:path.join(DATA,'terminal-tasks-v1.json'),save:(file,db)=>atomic(file,JSON.stringify(db),'utf8'),
  target:()=>COMFY,
  available:()=>!currentLease()&&!GEN_WAITERS.length&&GEN_ACTIVE.size<GEN_MAX_ACTIVE&&genCountSession(deskSession)<GEN_MAX_PER_SESSION,
  async ready(){
    if(deskProbeTarget===COMFY&&Date.now()<deskProbeAt)return deskReachable;
    deskProbeTarget=COMFY;
    try{
      const r=await comfyCall('/queue',undefined,COMFY);
      deskReachable=r.status===200&&Array.isArray(r.json?.queue_running)&&Array.isArray(r.json?.queue_pending);
    }catch{deskReachable=false}
    deskProbeAt=Date.now()+(deskReachable?1500:8000);
    return deskReachable;
  },
  lookup:pid=>GEN.get(pid)?.terminal,
  async submit(payload){
    return submitGeneration(payload,deskReq,{destroyed:false},true,(_res,_code,txt)=>JSON.parse(txt));
  },
  reconnect(t){
    const pid=t.pid;
    if(!pid||!/^[\w-]{1,160}$/.test(pid)||!t.runSince)return false;
    if(GEN.has(pid))return true;
    const slotKey=genSlotKey(),expiresAt=Math.max(t.runSince+GEN_TASK_TIMEOUT_MS,Date.now()+45000);
    GEN.set(pid,{epoch:targetEpoch,started:t.runSince,base:'',nodes:0,pos:t.pos,comfy:COMFY,remote:!isLocalComfy(COMFY),cachedOut:{},outputFiles:new Set(),session:deskSession,expiresAt,slotKey,state:'running'});
    GEN_ACTIVE.set(slotKey,{session:deskSession,expiresAt,pid});
    return true;
  },
  async cancel(pid){
    const job=GEN.get(pid);
    if(!job||job.terminal)return false;
    return cancelGeneration(pid,job);
  }
});
const deskTimer=setInterval(()=>{if(deskQueue.hasWork())deskQueue.pump().catch(e=>console.error('[terminal-queue]',e.message))},1200);
deskTimer.unref();

const server = http.createServer(async (req, res) => {
  try {

  res.on('error', () => res.destroy());
  res.setHeader('X-Content-Type-Options','nosniff');
  const host = String(req.headers.host || '').trim();
  const origin = req.headers.origin;
  const hostOk = remoteAuth.hostAllowed(host, req.socket.localPort);
  const originOk = !origin || remoteAuth.originAllowed(origin, host);
  const foreign = origin ? !originOk : ['cross-site','same-site'].includes(req.headers['sec-fetch-site']);
  if (!hostOk || foreign || !req.url.startsWith('/') || req.url.startsWith('//')) {
    res.writeHead(403); return res.end('Forbidden');
  }

  if (req.method==='POST' && req.headers.origin && req.headers['content-length'] !== '0' &&
      !/^(application\/json|image\/(png|jpeg|webp|gif|bmp)|application\/octet-stream)(;|$)/i.test(req.headers['content-type']||'')) {
    return send(res,415,JSON.stringify({ok:false,error:'请求类型不支持'}));
  }
  const u = new URL(req.url, 'http://x');
  const p = decodeURIComponent(u.pathname);
  // 私人成图 / 私人缩略图（LoRA、预设、标签卡）一律 private：默认 no-store；手机端显式 ?c=1 时允许 7 天仅本机私有缓存（绝不进公共 CDN）
  if (p === '/api/out' || p.startsWith('/api/thumb/') || p.startsWith('/thumb/') || p.startsWith('/api/preset-thumb/') || p.startsWith('/preset-thumb/') || p.startsWith('/api/tags/card-img/') || p.startsWith('/api/gallery/thumb')) {
    const isThumb = p !== '/api/out';
    const wantPrivateCache = isThumb && u.searchParams.get('c') === '1';
    res.setHeader('Cache-Control', wantPrivateCache ? 'private, max-age=31536000, immutable' : 'private, no-store');
  }

  // ─── 安全远程接入：公开端点（健康检查 / 登录会话，无需登录）───
  if (p === '/api/health' && (req.method === 'GET' || req.method === 'HEAD')) {
    return send(res, 200, JSON.stringify({ ok: true, name: 'lora-menu', authRequired: remoteAuth.authRequired, studioModules: STUDIO_MODULES_ON }));
  }
  if ((p === '/api/auth/session' || p === '/api/auth/status') && req.method === 'GET') {
    return send(res, 200, JSON.stringify({ ok: true, authenticated: remoteAuth.isAuthenticated(req) || remoteAuth.isLocalOperator(req), authRequired: remoteAuth.authRequired, localOperator: remoteAuth.isLocalOperator(req) }));
  }
  if (p === '/api/auth/login' && req.method === 'POST') {
    const key = remoteAuth.clientKey(req);
    const locked = remoteAuth.lockedFor(key);
    if (locked > 0) {
      res.writeHead(429, { 'Content-Type': 'application/json; charset=utf-8', 'Retry-After': String(locked), 'Cache-Control': 'no-store' });
      return res.end(JSON.stringify({ ok: false, error: '尝试太频繁，请稍后再试（' + locked + ' 秒）' }));
    }
    let j = {};
    try { j = requestObject(await body(req, 8192)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: '请求格式错误' })); }
    if (!remoteAuth.authRequired) return send(res, 200, JSON.stringify({ ok: true, authRequired: false, note: '本机模式无需登录' }));
    if (!remoteAuth.checkPassword(typeof j.password === 'string' ? j.password : '')) {
      const st = remoteAuth.noteFailure(key);
      await new Promise((r) => setTimeout(r, 250));
      if (st.locked) {
        res.writeHead(429, { 'Content-Type': 'application/json; charset=utf-8', 'Retry-After': String(st.retryAfter), 'Cache-Control': 'no-store' });
        return res.end(JSON.stringify({ ok: false, error: '口令错误次数过多，已锁定 ' + st.retryAfter + ' 秒' }));
      }
      return send(res, 401, JSON.stringify({ ok: false, error: '口令不对' }));
    }
    remoteAuth.clearFailures(key);
    const sess = remoteAuth.issueSession();
    res.setHeader('Set-Cookie', remoteAuth.cookieFor(req, sess.token, sess.maxAgeSec));
    return send(res, 200, JSON.stringify({ ok: true, expiresIn: sess.maxAgeSec }));
  }
  if (p === '/api/auth/logout' && req.method === 'POST') {
    remoteAuth.destroySession(req);
    res.setHeader('Set-Cookie', remoteAuth.clearCookieFor(req));
    return send(res, 200, JSON.stringify({ ok: true }));
  }

  // ─── 安全远程接入：除公开端点与静态白名单外，未登录一律 401 ───
  // 本机直连（真回环 socket + 回环 Host，无转发头）视为本机操作者：不要求口令，AstrBot 的 127.0.0.1 请求桥照旧能通。
  if (remoteAuth.authRequired && !remoteAuth.isLocalOperator(req) && !remoteAuth.isAuthenticated(req) && !remoteAuth.isPublicPath(req.method, p)) {
    if (p.startsWith('/api/')) return send(res, 401, JSON.stringify({ ok: false, error: '需要先登录', code: 'AUTH_REQUIRED' }));
    return send(res, 401, 'Unauthorized', 'text/plain; charset=utf-8');
  }

  // ─── 远程权限隔离：普通远程会话只有普通绘图权限，高风险管理操作默认仅限本机 ───
  const localOperator = !remoteAuth.authRequired || remoteAuth.isLocalOperator(req);
  if (remoteAuth.authRequired && !localOperator && isLocalOnlyBlocked(req.method, p)) {
    return send(res, 403, JSON.stringify({ ok: false, error: '该操作仅限电脑本机使用（远程会话只保留普通绘图权限）', code: 'LOCAL_ONLY' }));
  }
  req.seraphRemoteReadOnly = remoteAuth.authRequired && !localOperator;

  // ─── 每个已知接口先校验 HTTP 方法 ───
  const methodOk = allowedRouteMethods(req.method, p);
  if (methodOk === false) return send(res, 405, JSON.stringify({ ok: false, error: 'method not allowed' }));

  if (req.method !== 'GET' && (/^\/(preset-thumb|api\/(presets|removed|scan|tags|gallery|forge|gen\/settings|ui-prefs))\b/.test(p))) {
    const prior = pendingWrite;
    let release;
    const done = new Promise(resolve => { release = resolve; });
    pendingWrite = prior.then(()=>done);
    res.once('finish',release); res.once('close',release);
    req.setTimeout(30000,()=>req.destroy());
    await prior;
    if (res.destroyed) return;
  }
  if (p === '/api/ui-prefs') {
    if (req.method === 'GET') {
      return send(res, 200, JSON.stringify({ ok: true, prefs: localOperator ? readUiPrefs() : {} }));
    }
    if (req.method === 'POST') {
      let j = {};
      try { j = requestObject(await body(req, 524288)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      try {
        const cur = saveUiPrefsPatch(j);
        return send(res, 200, JSON.stringify({ ok: true, count: Object.keys(cur).length }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
  }
  if (await gallery(req, res, p, u)) return;

  if (p === '/api/prompt-craft/html' && req.method === 'GET') {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持构图工坊，请在电脑端 AstrBot 面板使用'}));
    const cf = path.join(HERE, '..', 'views', 'prompt-craft', 'index.html');
    if (!fs.existsSync(cf)) return send(res, 404, JSON.stringify({ ok: false, error: 'prompt-craft index not found' }));
    let ch = fs.readFileSync(cf, 'utf8');
    if (localOperator && !ch.includes('id="seraph-ui-prefs-init"')) ch = ch.replace('<head>', '<head>' + uiPrefsInlineScript());
    ch = ch.replace('</head>', `<style>@media(max-width:768px){html,body{max-width:100vw!important;overflow-x:hidden!important;overflow-y:auto!important;height:auto!important}header,nav,.tabs,.toolbar,.top-bar,.pg-top,.pc-tabs{flex-wrap:wrap!important;max-width:100vw!important}.main,.layout,.grid,.cols,.pg-grid,.pg-body,.split,.two-col,.pc-grid,.cv-grid,.g-grid{display:flex!important;flex-direction:column!important;grid-template-columns:1fr!important;width:100%!important}*{box-sizing:border-box}input,select,textarea{max-width:100%!important;font-size:15px}}</style></head>`);
    return send(res, 200, JSON.stringify({ ok: true, html: ch }));
  }
  if (p === '/api/prompt-craft/cloud-status') {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持构图工坊，请在电脑端 AstrBot 面板使用'}));
    const cloud = !isLocalComfy(COMFY);
    const current = cloud ? 'cloud' : 'local';
    const name = cloud ? '当前云端' : '本机';
    return send(res, 200, JSON.stringify({ok:true,current,current_name:name,comfy:COMFY,
      is_cloud:cloud,mode:current,canSwitch:false,options:[{id:current,name}]}));
  }
  if (p === '/api/prompt-craft/comfy-cancel' && req.method === 'POST') {
    const j = requestObject(await body(req));
    const id = String(j.pid || '').trim();
    if (!id || j.all) throw Error('请按任务编号取消');
    const ticket = receiptFor(id, req, localOperator);
    // 同一次提交的多个观察者独立取消，仅最后一张回执可撤销上游任务。
    if (ticket?.code === 'GEN_CANCELLED') return send(res,200,JSON.stringify({ok:true,removed:true}));
    if (ticket?.group?.size > 1) {
      ticket.group.delete(ticket);
      Object.assign(ticket,{group:null,drop:null,pid:null,finished:Date.now(),code:'GEN_CANCELLED',error:'已停止跟踪此共享任务'});
      return send(res,200,JSON.stringify({ok:true,removed:true,detached:true}));
    }
    if (ticket?.drop?.()) return send(res,200,JSON.stringify({ok:true,removed:true}));
    const pid = ticket?.pid || id;
    const job = GEN.get(pid);
    if (!job || (!localOperator && job.session !== genSessionKey(req)))
      return send(res,404,JSON.stringify({ok:false,error:'未找到可取消的任务，可能正在提交'}));
    let removed;
    preparing++;
    try { removed = await cancelGeneration(pid, job); }
    finally { preparing--; }
    return send(res,200,JSON.stringify({ok:removed,removed,error:removed?'':'取消未确认，请继续查看任务状态'}));
  }
  if (p.startsWith('/api/anima-wardrobe/')) {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持 Anima 词库，请在电脑端 AstrBot 面板使用'}));
    if (p.startsWith('/api/anima-wardrobe/img/') && req.method === 'GET') {
      res.setHeader('Cache-Control', 'private, max-age=86400');
    }
    await proxyLocalHttp(req, res, PROMPT_CRAFT_PORT, p + (u.search || ''), 120000);
    return;
  }
  if (p.startsWith('/api/prompt-craft/')) {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持构图工坊，请在电脑端 AstrBot 面板使用'}));
    if ((p === '/api/prompt-craft/mat-img' || p === '/api/prompt-craft/qtc-img') && req.method === 'GET') {
      res.setHeader('Cache-Control', 'private, max-age=31536000, immutable');
    }
    await proxyLocalHttp(req, res, PROMPT_CRAFT_PORT, p + (u.search || ''), 150000);
    return;
  }
  if (p === '/api/roulette/html' && req.method === 'GET') {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持 LoRA 轮盘，请在电脑端 AstrBot 面板使用'}));
    const rf = path.join(HERE, 'roulette', 'public', 'index.html');
    if (!fs.existsSync(rf)) return send(res, 404, JSON.stringify({ ok: false, error: 'roulette index not found' }));
    let rh = fs.readFileSync(rf, 'utf8');
    const pub = path.join(HERE, 'roulette', 'public');
    const css = fs.existsSync(path.join(pub, 'style.css')) ? fs.readFileSync(path.join(pub, 'style.css'), 'utf8').replaceAll('</style', '<\\/style') : '';
    const appJs = fs.existsSync(path.join(pub, 'app.js')) ? fs.readFileSync(path.join(pub, 'app.js'), 'utf8').replaceAll('</script', '<\\/script') : '';
    const modUri = (fn) => 'data:text/javascript;base64,' + fs.readFileSync(path.join(pub, 'vendor', fn)).toString('base64');
    const imp = JSON.stringify({ imports: { preact: modUri('preact.module.js'), 'preact/hooks': modUri('hooks.module.js'), htm: modUri('htm.module.js') } });
    const bridge = `<script>(function(){
      var frameId=Math.random().toString(36).slice(2)+'_',seq=0,pend=new Map(),imgPend=new Map(),imgCache=new Map(),inflight=new Map(),queue=[],active=0,MAX_CONC=6;
      window.addEventListener('message',function(ev){if(ev.source!==window.parent)return;var d=ev.data;if(!d||typeof d!=='object')return;if(d.__roul_res&&pend.has(d.id)){var cb=pend.get(d.id);pend.delete(d.id);cb(d);}else if(d.__roul_img_res&&imgPend.has(d.id)){var icb=imgPend.get(d.id);imgPend.delete(d.id);icb(d);}else if(d.type==='amane-theme'){if(document.body)document.body.classList.toggle('amane-night',!!d.night);document.documentElement.classList.toggle('roul-dark',!!d.night);}});
      var of=window.fetch?window.fetch.bind(window):null;
      window.fetch=function(input,init){var u=typeof input==='string'?input:((input&&input.url)||'');if(!u.startsWith('/api/'))return of?of(input,init):Promise.reject(new Error('blocked'));var m=((init&&init.method)||(input&&input.method)||'GET').toUpperCase();var b=null;if(init&&init.body!=null){if(typeof init.body==='string'){try{b=JSON.parse(init.body);}catch{b=init.body;}}else b=init.body;}var id='rr_'+frameId+(++seq);return new Promise(function(res,rej){var tm=setTimeout(function(){pend.delete(id);rej(new Error('请求超时'));},120000);pend.set(id,function(msg){clearTimeout(tm);var txt=typeof msg.raw==='string'?msg.raw:JSON.stringify(msg.data==null?{}:msg.data);var ok=msg.status?(msg.status>=200&&msg.status<300):(msg.ok!==false);res({ok:ok,status:msg.status||(ok?200:500),headers:{get:function(k){return /^content-type$/i.test(k)?'application/json; charset=utf-8':null;}},json:function(){try{return Promise.resolve(JSON.parse(txt));}catch{return Promise.resolve({});}},text:function(){return Promise.resolve(txt);}});});window.parent.postMessage({__roul_req:1,id:id,method:m,path:'/api/roulette/'+u.slice(5),body:b},'*');});};
      function settle(src,dataUrl){var list=inflight.get(src)||[];inflight.delete(src);if(dataUrl){if(imgCache.size>240)imgCache.delete(imgCache.keys().next().value);imgCache.set(src,dataUrl);}for(var i=0;i<list.length;i++){var el=list[i];if(!el||!el.isConnected||el.getAttribute('data-roul-src')!==src)continue;if(dataUrl)el.setAttribute('src',dataUrl);else el.dispatchEvent(new Event('error'));}}
      function pump(){while(active<MAX_CONC&&queue.length){var src=queue.shift();var list=inflight.get(src);if(!list||!list.some(function(el){return el&&el.isConnected&&el.getAttribute('data-roul-src')===src;})){inflight.delete(src);continue;}active++;(function(s){var id='ri_'+frameId+(++seq);var tm=setTimeout(function(){if(!imgPend.has(id))return;imgPend.delete(id);active=Math.max(0,active-1);settle(s,'');pump();},30000);imgPend.set(id,function(msg){clearTimeout(tm);active=Math.max(0,active-1);settle(s,msg&&msg.dataUrl?msg.dataUrl:'');pump();});window.parent.postMessage({__roul_img:1,id:id,path:'/api/roulette/img'+s},'*');})(src);}}
      function loadNow(el){if(!el||!el.isConnected)return;var s=el.getAttribute('data-roul-src')||'';if(!s)return;if(imgCache.has(s)){el.setAttribute('src',imgCache.get(s));return;}var list=inflight.get(s);if(list){if(list.indexOf(el)<0)list.push(el);return;}inflight.set(s,[el]);queue.push(s);pump();}
      var io=typeof IntersectionObserver==='function'?new IntersectionObserver(function(entries){for(var i=0;i<entries.length;i++){if(!entries[i].isIntersecting)continue;var el=entries[i].target;io.unobserve(el);loadNow(el);}},{rootMargin:'600px 0px'}):null;
      function fix(el){if(!el||el.tagName!=='IMG')return;var s=el.getAttribute('src')||'';if(!s.startsWith('/images/'))return;el.setAttribute('data-roul-src',s);el.removeAttribute('src');if(imgCache.has(s)){el.setAttribute('src',imgCache.get(s));return;}if(!io||el.getAttribute('loading')!=='lazy'||el.closest('.modal,.hover-tip,.preset-save-modal')){loadNow(el);return;}io.observe(el);}
      function unobs(n){if(!io||!n||n.nodeType!==1)return;if(n.tagName==='IMG')io.unobserve(n);else if(n.querySelectorAll)n.querySelectorAll('img[data-roul-src]').forEach(function(el){io.unobserve(el);});}
      var mo=new MutationObserver(function(ms){ms.forEach(function(m){if(m.type==='attributes'&&m.attributeName==='src')fix(m.target);else{if(m.removedNodes&&io)m.removedNodes.forEach(unobs);if(m.addedNodes)m.addedNodes.forEach(function(n){if(n.nodeType!==1)return;if(n.tagName==='IMG')fix(n);else if(n.querySelectorAll)n.querySelectorAll('img[src^="/images/"]').forEach(fix);});}});});
      document.addEventListener('DOMContentLoaded',function(){document.querySelectorAll('img[src^="/images/"]').forEach(fix);mo.observe(document.documentElement,{subtree:true,childList:true,attributes:true,attributeFilter:['src']});});
    })();</script>`;
    const built = `<!doctype html><html lang="zh-CN" data-roul-embed="astrbot"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>LoRA Roulette</title><script>window.__ROULETTE_EMBED__=true;</script><style>${css}</style><style>@media(max-width:768px){html,body{max-width:100vw;overflow-x:hidden;overflow-y:auto!important}.wrap,.container,.main,.layout,.grid{grid-template-columns:1fr!important;flex-direction:column!important}*{box-sizing:border-box}}</style><script type="importmap">${imp}</script>${bridge}</head><body><div id="app"></div><script type="module">${appJs}</script></body></html>`;
    return send(res, 200, JSON.stringify({ ok: true, html: built }));
  }
  if (p.startsWith('/api/roulette/img/')) {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持 LoRA 轮盘，请在电脑端 AstrBot 面板使用'}));
    if (req.method !== 'GET' && req.method !== 'HEAD') return send(res,405,JSON.stringify({ok:false,error:'method not allowed'}));
    const sub = p.slice('/api/roulette/img/'.length);
    if (!sub.startsWith('images/') || sub.split('/').some(part => !part || part === '.' || part === '..' || /[\\\x00-\x1f]/.test(part))) return send(res,403,JSON.stringify({ok:false,error:'invalid image path'}));
    await proxyLocalHttp(req, res, ROULETTE_PORT, '/' + sub.split('/').map(encodeURIComponent).join('/') + u.search, 60000);
    return;
  }
  if (p.startsWith('/api/roulette/')) {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持 LoRA 轮盘，请在电脑端 AstrBot 面板使用'}));
    const fwd = '/api/' + p.slice('/api/roulette/'.length).split('/').map(encodeURIComponent).join('/') + u.search;
    await proxyLocalHttp(req, res, ROULETTE_PORT, fwd, 120000);
    return;
  }
  if (p.startsWith('/roulette-static/')) {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持 LoRA 轮盘'}));
    try {
      const f = childPath(path.join(HERE, 'roulette', 'public'), p.slice('/roulette-static/'.length));
      if (fs.existsSync(f) && fs.statSync(f).isFile()) {
        const ext = path.extname(f).toLowerCase();
        const ct = ext === '.css' ? 'text/css; charset=utf-8'
          : (ext === '.js' || ext === '.mjs') ? 'text/javascript; charset=utf-8'
          : (ext === '.json' ? 'application/json; charset=utf-8' : (MIME[ext] || 'application/octet-stream'));
        return send(res, 200, fs.readFileSync(f), ct);
      }
    } catch (e) {}
    return send(res, 404, 'not found', 'text/plain; charset=utf-8');
  }
  if (p === '/roulette' || p === '/roulette.html') {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持 LoRA 轮盘'}));
    const rf = path.join(HERE, 'roulette', 'public', 'index.html');
    if (!fs.existsSync(rf)) return send(res, 404, 'roulette index not found', 'text/plain; charset=utf-8');
    let rh = fs.readFileSync(rf, 'utf8');
    rh = rh.replaceAll('href="/style.css', 'href="/roulette-static/style.css')
           .replaceAll('src="/app.js', 'src="/roulette-static/app.js')
           .replaceAll('"/vendor/', '"/roulette-static/vendor/');
    const roulBar = `<style id="seraph-roul-mobile">
      html,body{max-width:100vw;overflow-x:hidden;overflow-y:auto!important;-webkit-overflow-scrolling:touch;padding-top:46px}
      #seraphBackBar{position:fixed;top:0;left:0;right:0;height:44px;z-index:99999;display:flex;align-items:center;gap:10px;padding:0 12px;background:rgba(15,23,42,.92);color:#fff;backdrop-filter:blur(10px);font:600 14px -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
      #seraphBackBar a{color:#fff;text-decoration:none;padding:5px 11px;border-radius:999px;background:rgba(255,255,255,.16);font-size:13px}
      @media(max-width:768px){*{max-width:100vw;box-sizing:border-box}.wrap,.container,.main,.layout,.grid{grid-template-columns:1fr!important;flex-direction:column!important}}
    </style>
    <script id="seraph-roul-bridge">(function(){
      var of=window.fetch.bind(window);
      window.fetch=function(input,init){
        var u=typeof input==='string'?input:((input&&input.url)||'');
        if(u.startsWith('/api/')&&!u.startsWith('/api/roulette/')) input='/api/roulette/'+u.slice(5);
        return of(input,init);
      };
      function fixImg(el){if(!el||el.tagName!=='IMG')return;var s=el.getAttribute('src')||'';if(s.startsWith('/images/'))el.setAttribute('src','/api/roulette/img'+s);}
      var mo=new MutationObserver(function(ms){ms.forEach(function(m){if(m.type==='attributes')fixImg(m.target);else if(m.addedNodes)m.addedNodes.forEach(function(n){if(n.nodeType!==1)return;if(n.tagName==='IMG')fixImg(n);else if(n.querySelectorAll)n.querySelectorAll('img[src^="/images/"]').forEach(fixImg);});});});
      document.addEventListener('DOMContentLoaded',function(){document.querySelectorAll('img[src^="/images/"]').forEach(fixImg);mo.observe(document.documentElement,{subtree:true,childList:true,attributes:true,attributeFilter:['src']});});
    })();</script>`;
    rh = rh.replace('</head>', roulBar + '</head>').replace('<body>', '<body><div id="seraphBackBar"><a href="/m">‹ 返回手机版</a><span>🎰 LoRA 轮盘</span></div>');
    return send(res, 200, rh, MIME['.html']);
  }
  if (p === '/craft' || p === '/craft.html') {
    if (!STUDIO_MODULES_ON) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持构图工坊'}));
    const cf = path.join(HERE, '..', 'views', 'prompt-craft', 'index.html');
    if (!fs.existsSync(cf)) return send(res, 404, 'prompt-craft index not found', 'text/plain; charset=utf-8');
    let ch = fs.readFileSync(cf, 'utf8');
    const craftBar = `<style id="seraph-craft-mobile">
      html,body{max-width:100vw!important;overflow-x:hidden!important;overflow-y:auto!important;-webkit-overflow-scrolling:touch;padding-top:46px}
      #seraphBackBar{position:fixed;top:0;left:0;right:0;height:44px;z-index:99999;display:flex;align-items:center;gap:10px;padding:0 12px;background:rgba(15,23,42,.92);color:#fff;backdrop-filter:blur(10px);font:600 14px -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
      #seraphBackBar a{color:#fff;text-decoration:none;padding:5px 11px;border-radius:999px;background:rgba(255,255,255,.16);font-size:13px}
      @media(max-width:768px){
        body{height:auto!important;min-width:0!important;overflow-y:auto!important}
        header,nav,.tabs,.toolbar,.top-bar,.pg-top,.pc-tabs{max-width:100vw!important;overflow-x:auto!important;flex-wrap:wrap!important}
        .main,.layout,.grid,.cols,.pg-grid,.pg-body,.split,.two-col,.pc-grid,.cv-grid,.g-grid{display:flex!important;flex-direction:column!important;grid-template-columns:1fr!important;width:100%!important;max-width:100%!important}
        *{box-sizing:border-box}
        input,select,textarea{max-width:100%!important;font-size:15px}
      }
    </style>`;
    const craftShim = `<script id="seraph-craft-shim">window.__seraphCraftBridge=async function(type,extra){
      if(type==='pc-gen-info'){
        const [sr,wr,pr,sel]=await Promise.all([
          fetch('/api/studio').then(x=>x.json()).catch(()=>({})),
          fetch('/api/workflows').then(x=>x.json()).catch(()=>({})),
          fetch('/api/presets').then(x=>x.json()).catch(()=>({})),
          fetch('/api/selected').then(x=>x.json()).catch(()=>({})),
        ]);
        const ch=Array.isArray(sel&&sel.chain)?sel.chain:[];
        return {ok:true,comfy:(sr&&sr.comfy)||{},forge:(sr&&sr.forge)||{},models:Array.isArray(sr&&sr.models)?sr.models:[],workflows:wr||{},presets:Array.isArray(pr&&pr.presets)?pr.presets:[],
          activePresetId:sel.presetId||'',activePresetName:sel.presetName||'',activePresetPrompt:sel.presetPrompt||'',
          chain:ch.map(c=>({loader:c.loader,weight:c.weight,stem:c.stem||c.name||''}))};
      }
      if(type==='pc-media'){
        const u=(extra&&extra.url)||'';
        if(/^data:|^blob:/i.test(u))return {ok:true,url:u,data_b64:u,dataUri:u};
        const r=await fetch(u);if(!r.ok)throw Error('图片读取失败 '+r.status);const bl=await r.blob();
        const du=await new Promise((res,rej)=>{const fr=new FileReader();fr.onload=()=>res(String(fr.result));fr.onerror=rej;fr.readAsDataURL(bl);});
        return {ok:true,url:u,data_b64:du,dataUri:du,mime:bl.type||'image/png'};
      }
      return {ok:false,error:'不支持的桥接操作: '+type};
    };</script>`;
    ch = ch.replace("return Promise.reject(new Error('独立打开模式暂不支持主面板桥接'));", "if(window.__seraphCraftBridge)return window.__seraphCraftBridge(type,extra);return Promise.reject(new Error('独立打开模式暂不支持主面板桥接'));");
    ch = ch.replace('</head>', craftBar + craftShim + '</head>').replace('<body>', '<body><div id="seraphBackBar"><a href="/m">‹ 返回手机版</a><span>🎨 构图工坊</span></div>');
    return send(res, 200, ch, MIME['.html']);
  }

  // ─── PWA 基础（manifest / service worker / 图标，均为公开静态文件）───
  if (p === '/manifest.json' || p === '/manifest.webmanifest') {
    const f = path.join(HERE, '..', 'views', 'lora-menu', 'manifest.json');
    if (fs.existsSync(f)) return send(res, 200, fs.readFileSync(f, 'utf8'), 'application/manifest+json; charset=utf-8');
  }
  if (p === '/sw.js') {
    const f = path.join(HERE, '..', 'views', 'lora-menu', 'sw.js');
    if (fs.existsSync(f)) return send(res, 200, fs.readFileSync(f, 'utf8'), 'text/javascript; charset=utf-8');
  }
  if (p === '/favicon.ico' || p.startsWith('/icons/')) {
    try {
      const f = childPath(path.join(HERE, '..', 'views', 'lora-menu'), p.slice(1));
      if (fs.existsSync(f) && fs.statSync(f).isFile()) return send(res, 200, fs.readFileSync(f), path.extname(f).toLowerCase() === '.ico' ? 'image/x-icon' : (MIME[path.extname(f).toLowerCase()] || 'application/octet-stream'));
    } catch (e) {}
  }
  if (p === '/login.html') {
    const f = path.join(HERE, '..', 'views', 'lora-menu', 'login.html');
    if (fs.existsSync(f)) return send(res, 200, fs.readFileSync(f, 'utf8'), MIME['.html']);
  }
  const serveMobileAppHtml = () => {
    const af = path.join(HERE, '..', 'views', 'lora-menu', 'mobile-app.html');
    if (!fs.existsSync(af)) return false;
    let ahtml = fs.readFileSync(af, 'utf8');
    const caps = JSON.stringify({ promptCraft: STUDIO_MODULES_ON, roulette: STUDIO_MODULES_ON, manga: false, newPacks: STUDIO_MODULES_ON });
    if (STUDIO_MODULES_ON && !ahtml.includes('id="seraph-full-studio-flag"')) {
      ahtml = ahtml.replace('<head>', `<head><script id="seraph-full-studio-flag">window.__SERAPH_FULL_STUDIO__=true;window.__SERAPH_CAPABILITIES__=${caps};</script>`);
    }
    if (!ahtml.includes('id="seraph-standalone-flag"')) {
      ahtml = ahtml.replace('<head>', `<head><script id="seraph-standalone-flag">window.__SERAPH_STANDALONE__=true;window.__SERAPH_CAPABILITIES__=${caps};</script>`);
    }
    if (remoteAuth.authRequired && !localOperator && !ahtml.includes('id="seraph-remote-flag"')) {
      ahtml = ahtml.replace('<head>', '<head><script id="seraph-remote-flag">window.__SERAPH_REMOTE_RESTRICTED__=true;</script>');
    }
    send(res, 200, ahtml, MIME['.html']);
    return true;
  };
  const serveMobileHtml = () => {
    const mf = path.join(HERE, '..', 'views', 'lora-menu', 'mobile.html');
    if (!fs.existsSync(mf)) return false;
    let mhtml = fs.readFileSync(mf, 'utf8');
    if (!mhtml.includes('id="seraph-standalone-flag"')) mhtml = mhtml.replace('<head>', '<head><script id="seraph-standalone-flag">window.__SERAPH_STANDALONE__=true;window.__SERAPH_CAPABILITIES__={promptCraft:false,roulette:false,manga:false};</script>');
    if (remoteAuth.authRequired && !localOperator && !mhtml.includes('id="seraph-remote-flag"')) mhtml = mhtml.replace('<head>', '<head><script id="seraph-remote-flag">window.__SERAPH_REMOTE_RESTRICTED__=true;</script>');
    send(res, 200, mhtml, MIME['.html']);
    return true;
  };
  if (p === '/mobile-skin.css') {
    const sf = path.join(HERE, '..', 'views', 'lora-menu', 'mobile-skin.css');
    if (fs.existsSync(sf)) return send(res, 200, fs.readFileSync(sf, 'utf8'), 'text/css; charset=utf-8');
    return send(res, 404, '', 'text/css; charset=utf-8');
  }
  if (p === '/m-lite') {
    if (serveMobileHtml()) return;
    return send(res, 404, 'mobile.html 不在', 'text/plain; charset=utf-8');
  }
  const serveFullHtml = (skipMobileSkin = false) => {
    const f = path.join(HERE, '..', 'views', 'lora-menu', 'index.html');
    if (!fs.existsSync(f)) return false;
    let html = fs.readFileSync(f,'utf8').replaceAll('/api/plug/astrbot_plugin_lora_menu/img/', '/');
    if (STUDIO_MODULES_ON) {
      html = html.replaceAll('window.__SERAPH_STANDALONE__', '(window.__SERAPH_STANDALONE__ && !window.__SERAPH_FULL_STUDIO__)');
      html = html.replace("['tabManga', 'tabCraft', 'tabRoul', 'tabScene', 'tabComp', 'tabChar']", "['tabManga']");
      html = html.replace("['#manga', '#craft', '#roul', '#scene', '#comp', '#char']", "['#manga']");
      html = html.replace("['manga','craft','roul','scene','comp','char']", "['manga']");
      if (!html.includes('id="seraph-full-studio-flag"')) html = html.replace('<head>', '<head><script id="seraph-full-studio-flag">window.__SERAPH_FULL_STUDIO__=true;window.__SERAPH_CAPABILITIES__={promptCraft:true,roulette:true,manga:false,newPacks:true};</script>');
    }
    if (!html.includes('id="seraph-standalone-flag"')) html = html.replace('<head>', '<head><script id="seraph-standalone-flag">window.__SERAPH_STANDALONE__=true;window.__SERAPH_CAPABILITIES__={promptCraft:false,roulette:false,manga:false};</script>');
    if (remoteAuth.authRequired && !localOperator && !html.includes('id="seraph-remote-flag"')) html = html.replace('<head>', '<head><script id="seraph-remote-flag">window.__SERAPH_REMOTE_RESTRICTED__=true;</script>');
    if (localOperator && !html.includes('id="seraph-ui-prefs-init"')) html = html.replace('<head>', '<head>' + uiPrefsInlineScript());
    if (!skipMobileSkin && !html.includes('id="seraph-mobile-skin"')) {
      html = html.replace('</head>', '<link id="seraph-mobile-skin" rel="stylesheet" href="/mobile-skin.css?v=1"></head>');
    }
    if (!skipMobileSkin && !html.includes('id="seraph-full-mobile-ctrl"')) {
      const ctrl = `<script id="seraph-full-mobile-ctrl">(function(){
        function rewriteExt(el){if(!el||el.tagName!=='IMG')return;var s=el.getAttribute('src')||'';if(/^https:\\/\\/ai-pose-gallery\\.anhao\\.app\\//i.test(s)){el.setAttribute('src','/api/ext-img?u='+encodeURIComponent(s));}}
        var mo=new MutationObserver(function(ms){ms.forEach(function(m){if(m.type==='attributes'&&m.attributeName==='src')rewriteExt(m.target);else if(m.addedNodes)m.addedNodes.forEach(function(n){if(n.nodeType!==1)return;if(n.tagName==='IMG')rewriteExt(n);else if(n.querySelectorAll)n.querySelectorAll('img[src^="https://ai-pose-gallery.anhao.app/"]').forEach(rewriteExt);});});});
        document.addEventListener('DOMContentLoaded',function(){
          document.querySelectorAll('img[src^="https://ai-pose-gallery.anhao.app/"]').forEach(rewriteExt);
          mo.observe(document.documentElement,{subtree:true,childList:true,attributes:true,attributeFilter:['src']});
          var bar=document.getElementById('mobileActionBar');
          if(bar&&!document.getElementById('mobileChainBtn')){
            var bd=document.createElement('div');bd.id='seraphDrawerBackdrop';
            bd.onclick=function(){document.body.classList.remove('seraph-drawer-open');};
            document.body.appendChild(bd);
            var cb=document.createElement('button');cb.type='button';cb.id='mobileChainBtn';cb.textContent='已选 / 参数';
            cb.onclick=function(){document.body.classList.toggle('seraph-drawer-open');};
            bar.insertBefore(cb,bar.firstChild);
          }
          var oldBg=window.__seraphBackGuard;
          window.__seraphBackGuard=function(){
            if(document.body.classList.contains('seraph-drawer-open')){document.body.classList.remove('seraph-drawer-open');return true;}
            if(typeof oldBg==='function')return oldBg();
            return false;
          };
        });
      })();</script>`;
      html = html.replace('</body>', ctrl + '</body>');
    }
    send(res, 200, html, MIME['.html']);
    return true;
  };
  if (p === '/m' || p === '/m.html' || p === '/m-app') {
    if (serveMobileAppHtml()) return;
    if (serveMobileHtml()) return;
    return send(res, 404, 'mobile-app.html 不在', 'text/plain; charset=utf-8');
  }
  if (p === '/' || p === '/index.html') {
    const forceLite = u.searchParams.get('lite') === '1';
    const forceDesktop = u.searchParams.get('desktop') === '1';
    const forceApp = u.searchParams.get('app') === '1';
    if (forceLite && serveMobileHtml()) return;
    if (forceDesktop && serveFullHtml(true)) return;
    const ua = String(req.headers['user-agent'] || '');
    const isMobileClient = /Android|iPhone|iPod|Mobile|SeraphMobile/i.test(ua);
    if ((forceApp || isMobileClient) && serveMobileAppHtml()) return;
    if (serveFullHtml(true)) return;
    return send(res, 404, 'index.html 不在', 'text/plain; charset=utf-8');
  }

  if (p === '/api/ext-img' && req.method === 'GET') {
    const rawUrl = String(u.searchParams.get('u') || '').trim();
    let parsed;
    try { parsed = new URL(rawUrl); } catch { return send(res, 400, JSON.stringify({ ok: false, error: 'bad url' })); }
    if (parsed.protocol !== 'https:' || parsed.hostname !== 'ai-pose-gallery.anhao.app') {
      return send(res, 403, JSON.stringify({ ok: false, error: 'disallowed host' }));
    }
    const cacheDir = path.join(DATA, 'ext-img-cache');
    const key = createHash('sha1').update(parsed.href).digest('hex');
    const cacheFile = path.join(cacheDir, key);
    const metaFile = cacheFile + '.ct';
    res.setHeader('Cache-Control', 'private, max-age=31536000, immutable');
    try {
      if (fs.existsSync(cacheFile) && fs.existsSync(metaFile)) {
        const ct = fs.readFileSync(metaFile, 'utf8').trim() || 'image/webp';
        return send(res, 200, fs.readFileSync(cacheFile), ct);
      }
    } catch (e) {}
    try {
      const ctl = new AbortController();
      const tm = setTimeout(() => ctl.abort(), 12000);
      try {
        const r = await fetch(parsed.href, { signal: ctl.signal, redirect: 'error', headers: { 'User-Agent': 'Mozilla/5.0' } });
        if (!r.ok) return send(res, 502, JSON.stringify({ ok: false, error: 'upstream ' + r.status }));
        const ct = String(r.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
        if (!/^image\/(png|jpe?g|webp|gif|bmp)$/.test(ct)) return send(res, 415, JSON.stringify({ ok: false, error: 'not image' }));
        const cl = Number(r.headers.get('content-length') || 0);
        if (cl > 5 * 1024 * 1024) return send(res, 413, JSON.stringify({ ok: false, error: 'too large' }));
        const buf = await limited(r, 5 * 1024 * 1024);
        try {
          if (!fs.existsSync(cacheDir)) fs.mkdirSync(cacheDir, { recursive: true });
          fs.writeFileSync(cacheFile, buf);
          fs.writeFileSync(metaFile, ct, 'utf8');
        } catch (e) {}
        return send(res, 200, buf, ct);
      } finally { clearTimeout(tm); }
    } catch (e) {
      return send(res, 502, JSON.stringify({ ok: false, error: 'fetch failed' }));
    }
  }
  if (p === '/api/models/manage') {
    if (!localOperator) return send(res,403,JSON.stringify({ok:false,error:'仅限本机'}));
    try {
      requireLoraRoot();
      const result=await modelManager(requestObject(await body(req,1024*1024)));
      return send(res,200,JSON.stringify({ok:true,...result}));
    } catch(e) { return send(res,400,JSON.stringify({ok:false,error:e.message})); }
  }
  if (p === '/api/items') {
    reloadItems();
    return send(res, 200, JSON.stringify({ items: ITEMS, accel: ACCEL, lorasDir: localOperator ? LORAS : undefined }));
  }

  // 漫画工作台：拿到它的地址（顺手把子进程拉起来）
  if (p === '/api/manga/url') {
    if (remoteAuth.authRequired && !localOperator) return send(res,403,JSON.stringify({ok:false,disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持漫画工作台（回环地址不对外），请在电脑端使用'}));
    const st = await ensureManga();
    return send(res, 200, JSON.stringify(st));
  }

  // 一键翻译：POST { mode: 'auto'|'all', model?, limit? } → 起后台任务
  if (p === '/api/auto-zh') {
    if (req.method === 'GET') return send(res, 200, JSON.stringify(AZ));
    if (req.method === 'POST') {
      if (AZ.running) return send(res, 200, JSON.stringify(Object.assign({ ok: true, already: true }, AZ)));
      let rawBody = '';
      try { rawBody = await body(req); }
      catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: '读取请求体失败：' + String(e.message || e) })); }
      let j = {};
      try { j = requestObject(rawBody); } catch (e) {}
      const st = startAutoZh(j);
      return send(res, 200, JSON.stringify(Object.assign({ ok: true }, st)));
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  if (p === '/api/prompts') {
    reloadPromptsIfChanged();
    // 分类按条数降序；前端只画前 60 个，剩下的靠搜索
    return send(res, 200, JSON.stringify({ total: PLIST.length, cats: PCATS, dup: PDUPS, items: PLIST }));
  }
  // 导入一份 Gallery 资源包（manifest.json）：只留分类和提示词，丢掉 images 那三万条远程图
  if (p === '/api/prompts/import') {
    if (req.method !== 'POST') return send(res, 405, '{}');
    let j = {};
    try { j = requestObject(await body(req, 40*1048576)); }
    catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: '不是合法 JSON，或文件超过 40MB：' + e.message })); }
    const d = j && j.data;
    if (!d || !Array.isArray(d.prompts) || !d.prompts.length) {
      return send(res, 400, JSON.stringify({ ok: false, error: '这个文件里没有 prompts 数组' }));
    }
    const nm = String(j.name || 'import')
      .replace(/[\x00-\x1f\\/:*?"<>|]/g, '_')
      .replace(/\.json$/i, '')
      .replace(/^\.+/, '')
      .trim()
      .slice(0, 60) || 'import';
    const slim = {
      version: d.version || 2,
      importedAt: Date.now(),
      rootCategoryName: d.rootCategoryName || '',
      categories: (d.categories || []).map(c => ({ id: c.id, name: c.name, parentId: c.parentId === undefined ? null : c.parentId })),
      prompts: d.prompts.map(x => ({ name: x.name, value: x.value, alias: x.alias || '', categoryId: x.categoryId }))
    };
    try {
      if (!fs.existsSync(PIMP_DIR)) fs.mkdirSync(PIMP_DIR, { recursive: true });
      fs.writeFileSync(childPath(PIMP_DIR, nm + '.json'), JSON.stringify(slim), 'utf8');
    } catch (e) { return send(res, 500, JSON.stringify({ ok: false, error: '写不进去：' + e.message })); }
    const before = PLIST.length;
    PSTAMP = 0;
    reloadPrompts();
    return send(res, 200, JSON.stringify({ ok: true, file: nm + '.json', saved: slim.prompts.length, total: PLIST.length, added: PLIST.length - before, cats: PCATS.length, dup: PDUPS }));
  }

  // 取一条的整段词
  if (p === '/api/prompt') {
    const name = u.searchParams.get('name') || '';
    const it = PBY.get(name);
    if (!it) return send(res, 404, JSON.stringify({ ok: false, error: '没这条：' + name }));
    reloadZh();
    return send(res, 200, JSON.stringify(Object.assign({}, it, { zh: zhText(name), auto: zhAuto(name), pairs: pairsOf(it.value) })));
  }

  // 选中的那条（单选）——跑图脚本读它
  if (p === '/api/prompt-selected') {
    if (req.method === 'GET') return send(res, 200, JSON.stringify(readJSON(PSEL_F, { item: null })));
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req));
        const name = j && typeof j.name === 'string' ? j.name.trim() : '';
        if (!name) {
          writeJSON(PSEL_F, { updated: new Date().toISOString(), item: null });
          return send(res, 200, JSON.stringify({ ok: true, item: null }));
        }
        const it = PBY.get(name);
        if (!it) throw new Error('没这条：' + name);
        reloadZh();
        writeJSON(PSEL_F, { updated: new Date().toISOString(), item: Object.assign({}, it, { zh: zhText(name), auto: zhAuto(name) }) });
        return send(res, 200, JSON.stringify({ ok: true, item: { name: it.name, cat: it.cat, len: it.value.length } }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  if (p === '/api/selected') {
    if (req.method === 'GET') return send(res, 200, JSON.stringify(currentSelection()));
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req));
        if (!Array.isArray(j.chain)) throw new Error('chain 要是数组');
        const clean = j.chain
          .filter(c => c && typeof c.loader === 'string' && c.loader)
          .map(c => {
            const w = boundedWeight(c.weight);
            return { loader: c.loader, weight: Number.isFinite(w) ? Math.max(-2, Math.min(2, w)) : 1.0 };
          });
        const prev = readJSON(SEL_F, {});
        const out = { updated: new Date().toISOString(), note: j.note || '从上到下就是挂载顺序', chain: clean };
        const explicit = Object.hasOwn(j, 'presetId') || Object.hasOwn(j, 'presetPrompt');
        if (explicit || sameChainList(prev?.chain, clean)) {
          Object.assign(out, selectionMeta(clean, explicit ? j : prev));
        }
        writeJSON(SEL_F, out);
        return send(res, 200, JSON.stringify({
          ok: true, count: clean.length,
          presetId: out.presetId || '', presetName: out.presetName || '', presetPrompt: out.presetPrompt || '',
        }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // 预设的预览图（一个预设一个文件夹，能挂好几张，爸 2026-11-25 要的）
  //   GET  /preset-thumb/<预设id>          → 列图，回 JSON
  //   GET  /preset-thumb/<预设id>/<文件名>  → 取那张图
  //   POST /preset-thumb/<预设id>          → 追加一张（raw 二进制或 JSON {data_b64|url, filename, mime}）
  //   POST /preset-thumb/<预设id>?del=<文件名> → 删那张
  //   POST /preset-thumb/<预设id>?del=1    → 整个文件夹清空
  // 图落在 预设图库\<预设名>\<文件名>
  if (p.startsWith('/preset-thumb/') || p.startsWith('/api/preset-thumb/')) {
    const rest = p.startsWith('/api/preset-thumb/')
      ? p.slice(18)
      : p.slice(14);
    const slash = rest.indexOf('/');
    const pid = slash < 0 ? rest : rest.slice(0, slash);
    const sub = slash < 0 ? '' : rest.slice(slash + 1);
    try {
      const doc = readJSON(PRESETS_F, { presets: [] });
      const it = (Array.isArray(doc.presets) ? doc.presets : []).find(x => x.id === pid || x.name === pid);
      if (!it) throw new Error('没这个预设：' + pid);
      const dir = galleryDir(it);
      const q = new URL(req.url, 'http://x').searchParams;

      if (req.method === 'POST') {
        const del = String(q.get('del') || '');
        if (del === '1') {
          clearPresetImages(it);
          delete it.thumb; delete it.thumb_v; delete it.cover;
          writeJSON(PRESETS_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, thumbs: [], cleared: true }));
        }
        if (del) {
          const name = safeFile(del);
          if (!name) throw new Error('文件名是空的');
          const full = childPath(dir, name);
          if (fs.existsSync(full)) { try { fs.unlinkSync(full); } catch {} }
          if (it.cover === name) { delete it.cover; writeJSON(PRESETS_F, doc); }
          return send(res, 200, JSON.stringify({ ok: true, thumbs: galleryList(it), removed: name }));
        }
        const ct = String(req.headers['content-type'] || '').toLowerCase();
        let buf = null;
        let mimeHint = ct;
        let wantName = decodeURIComponent(String(req.headers['x-filename'] || ''));
        if (ct.includes('application/json')) {
          const j = requestObject(await body(req, 18 * 1048576));
          if (j && j.op === 'delete-batch' && Array.isArray(j.files)) {
            let removed = 0;
            for (const f of j.files) {
              const name = safeFile(f);
              if (!name) continue;
              let full = '';
              try { full = childPath(dir, name); } catch { continue; }
              if (fs.existsSync(full)) {
                try { fs.unlinkSync(full); removed++; } catch {}
              }
              if (it.cover === name) delete it.cover;
            }
            it.thumb_v = Date.now();
            writeJSON(PRESETS_F, doc);
            return send(res, 200, JSON.stringify({ ok: true, thumbs: galleryList(it), removed }));
          }
          if (j && typeof j.data_b64 === 'string' && j.data_b64) {
            const m = j.data_b64.match(/^data:([^;]+);base64,(.*)$/s);
            const rawB64 = m ? m[2] : j.data_b64;
            mimeHint = String(j.mime || (m && m[1]) || '').toLowerCase();
            wantName = String(j.filename || wantName || '');
            buf = Buffer.from(rawB64, 'base64');
          } else if (j && typeof j.url === 'string' && /^https?:\/\//i.test(j.url)) {
            const ctl = new AbortController();
            const timer = setTimeout(() => ctl.abort(), 15000);
            try {
              const r = await publicImage(j.url,ctl.signal);
              buf = await limited(r,12*1048576);
              mimeHint = String(r.headers['content-type'] || '').split(';')[0];
              if (!/^image\/(png|jpe?g|webp|gif|bmp)$/i.test(mimeHint)) throw Error('图片类型不支持');

              if (!wantName) {
                try { wantName = path.basename(new URL(j.url).pathname) || ''; } catch {}
              }
            } finally { clearTimeout(timer); }
          } else {
            throw new Error('缺少图片数据');
          }
        } else {
          buf = await raw(req);
        }
        if (!buf || !buf.length) throw new Error('空文件');
        if (buf.length > 12 * 1048576) throw new Error('图太大了（超过 12MB）');
        if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
        const nameExt = path.extname(wantName || '').toLowerCase();
        const ext = mimeHint.includes('jpeg') || mimeHint.includes('jpg') ? '.jpg'
          : mimeHint.includes('webp') ? '.webp'
          : mimeHint.includes('gif') ? '.gif'
          : mimeHint.includes('bmp') ? '.bmp'
          : mimeHint.includes('png') ? '.png'
          : (IMG_EXT.includes(nameExt) ? nameExt : '.png');
        // 名字优先用客户端给的原始文件名（爸自己认得出），重名就加 -2 -3
        let want = safeFile(wantName);
        let base = want ? want.replace(/\.[^.]*$/, '') : '';
        if (!base) base = '图-' + Date.now().toString(36);
        let name = base + ext;
        let i = 2;
        while (fs.existsSync(path.join(dir, name))) name = base + '-' + (i++) + ext;
        const out = path.join(dir, name);
        fs.writeFileSync(out, buf);
        it.thumb_v = Date.now();
        writeJSON(PRESETS_F, doc);
        return send(res, 200, JSON.stringify({ ok: true, file: name, v: it.thumb_v, bytes: buf.length, thumbs: galleryList(it) }));
      }

      // GET 单张
      if (sub) {
        const name = safeFile(sub);
        if (!name) return send(res, 400, 'bad name', 'text/plain');
        if (!IMG_EXT.includes(path.extname(name).toLowerCase())) throw Error('非图片');
        const full = childPath(dir, name);
        if (!fs.existsSync(full)) return send(res, 404, 'missing', 'text/plain');
        const ext = path.extname(full).toLowerCase();
        const wantW = Number(u.searchParams.get('w') || 0);
        if (wantW >= 120 && wantW <= 1024 && HAS_FF && ['.png', '.jpg', '.jpeg', '.webp', '.bmp'].includes(ext)) {
          try {
            const st = fs.statSync(full);
            const key = createHash('sha1').update(`${full}|${st.mtimeMs}|${st.size}|${wantW}`).digest('hex');
            if (!fs.existsSync(PRESET_THUMB_CACHE)) fs.mkdirSync(PRESET_THUMB_CACHE, { recursive: true });
            const out = path.join(PRESET_THUMB_CACHE, key + '.jpg');
            if (!fs.existsSync(out)) {
              await new Promise((resolve, reject) => execFile(FFMPEG, [
                '-y', '-v', 'error', '-i', full,
                '-vf', `scale='min(${wantW},iw)':-2`,
                '-q:v', '5', '-frames:v', '1', out,
              ], { timeout: 15000 }, (err) => err ? reject(err) : resolve()));
            }
            if (fs.existsSync(out)) return send(res, 200, fs.readFileSync(out), 'image/jpeg');
          } catch (e) {}
        }
        return send(res, 200, fs.readFileSync(full), MIME[ext] || 'application/octet-stream');
      }

      // GET 列表
      const list = galleryList(it);
      return send(res, 200, JSON.stringify({
        ok: true, id: it.id, name: it.name,
        dir: GALLERY, count: list.length, thumbs: list,
      }));
    } catch (e) {
      return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
    }
  }

  // 预设：把当前这套挂载存下来，以后一键套回去；也能改名、设封面、打开目录、删
  if (p === '/api/accel-loras' && req.method === 'GET') {
    const accelItems = readJSON(ACCEL_F, []);
    const normalItems = readJSON(ITEMS_F, []);
    const ACCEL_RE = /(?:dmd|4step|8step|4[-_ ]?steps?|8[-_ ]?steps?|12[-_ ]?steps?|fast12|turbo[-_ ]?anima|anima[-_ ]?turbo|krea2turbo|viggle[-_ ]?turbo|moss8步加速)/i;
    const rawList = [
      ...(Array.isArray(normalItems) ? normalItems.filter(x => x && (String(x.cat || '').includes('加速') || ACCEL_RE.test(String(x.loader || x.file || '')))) : []),
      ...(Array.isArray(accelItems) ? accelItems : []),
    ];
    const seen = new Map();
    for (const x of rawList) {
      const loader = String(x.loader || '').trim();
      if (!loader) continue;
      const file = String(x.file || loader.split(/[\\/]/).pop() || loader);
      const key = file.toLowerCase();
      // Prefer moss_image\ / D_Lora\ over scan_Lora\ duplicate when same filename exists.
      if (seen.has(key)) {
        const prev = seen.get(key);
        if (/^scan_lora[\\/]/i.test(prev.loader) && !/^scan_lora[\\/]/i.test(loader)) {
          seen.set(key, { ...x, loader, file });
        }
        continue;
      }
      seen.set(key, { ...x, loader, file });
    }
    const items = [];
    for (const x of seen.values()) {
      const low = (x.loader + ' ' + x.file + ' ' + (x.cat || '')).toLowerCase();
      let base = 'other';
      if (/krea2|krea[-_ ]?2/.test(low)) base = 'krea2';
      else if (/anima/.test(low)) base = 'anima';
      else if (/qwen/.test(low)) base = 'other';
      else if (/moss|dmd2|8[-_ ]?steps|4[-_ ]?steps|fast12|12_step/.test(low)) base = 'moss';
      let recSteps = 8;
      if (/12[-_ ]?step|fast12/.test(low)) recSteps = 12;
      else if (/4[-_ ]?step|4step/.test(low) && !/8步加速/.test(low)) recSteps = 6;
      else if (/turbo[-_ ]?anima/.test(low)) recSteps = 8;
      const recCfg = 1.0;
      const stem = x.file.replace(/\.safetensors$/i, '');
      const tag = /12[-_ ]?step|fast12/.test(low) ? '12步'
        : (/4[-_ ]?step|4step/.test(low) && !/8步加速/.test(low)) ? '4-6步'
        : /dmd2|dmd/i.test(low) ? '8步 DMD'
        : /turbo/i.test(low) ? 'Turbo'
        : '8步';
      items.push({
        loader: x.loader,
        file: x.file,
        stem,
        base,
        tag,
        recSteps,
        recCfg,
        defaultWeight: 1.0,
        cat: x.cat || '加速',
        label: `⚡ ${tag} · ${stem}（推荐 ${recSteps}步 / CFG ${recCfg}）`,
      });
    }
    items.sort((a, b) => a.base.localeCompare(b.base) || a.recSteps - b.recSteps || a.stem.localeCompare(b.stem));
    return send(res, 200, JSON.stringify({ ok: true, items }));
  }

  if (p === '/api/presets') {
    if (req.method === 'GET') {
      const j = readJSON(PRESETS_F, { presets: [] });
      const list = (Array.isArray(j.presets) ? j.presets : []).map(x => {
        let g=[], dir=''; try { dir=galleryDir(x); g=galleryList(x); } catch {}
        const chain = Array.isArray(x.chain) ? x.chain : [];
        const prompt = normalizePromptTags(x.prompt || '').join(', ');
        const effPrompt = prompt || extractPresetPromptFromDesc(x.desc || '');
        return {
          id: x.id,
          name: x.name,
          desc: x.desc || '',
          prompt,
          effectivePrompt: effPrompt,
          updated: x.updated || '',
          count: chain.length,
          chain,
          cover: x.cover || '',
          thumbs: g,
          hasThumb: g.length > 0,
          thumb_v: x.thumb_v || 0,
          dir,
        };
      });
      return send(res, 200, JSON.stringify({ presets: list, galleryRoot: GALLERY }));
    }
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req));
        const doc = readJSON(PRESETS_F, { presets: [] });
        if (!Array.isArray(doc.presets)) doc.presets = [];
        const op = String(j.op || '');

        // 跟 /api/selected 同一套清洗：权重夹在 0~2，坏值回落 1.0
        const clean = arr => arr
          .filter(c => c && typeof c.loader === 'string' && c.loader)
          .map(c => {
            const w = boundedWeight(c.weight);
            return { loader: c.loader, weight: Number.isFinite(w) ? Math.max(-2, Math.min(2, w)) : 1.0 };
          });

        if (op === 'save') {
          const name = String(j.name || '').trim();
          if (!name) throw new Error('名字是空的');
          galleryDir({name});
          const chain = clean(Array.isArray(j.chain) ? j.chain : []);
          if (!chain.length) throw new Error('一条都没勾，存下去也是空的');
          const now = new Date().toISOString();
          const byId = j.id ? doc.presets.find(x => x.id === String(j.id)) : null;
          const byName = doc.presets.find(x => x.name === name);
          const byDir = doc.presets.find(p => galleryDir(p).toLowerCase() === galleryDir({name}).toLowerCase());
          const old = j.id ? byId : byName;
          if (j.id && !old) throw Error('预设已删除，请刷新后重试');
          if (old && j.id && old.name !== name) throw Error('请使用编辑功能修改预设名');
          if (j.createOnly && (old || byDir)) {
            const conflict = old || byDir;
            return send(res, 409, JSON.stringify({
              ok: false,
              code: 'PRESET_EXISTS',
              error: `已存在同名预设「${conflict.name}」`,
              existing: {
                id: conflict.id,
                name: conflict.name,
                updated: conflict.updated || '',
                count: Array.isArray(conflict.chain) ? conflict.chain.length : 0,
                desc: conflict.desc || '',
                hasManualPrompt: conflict.promptSource === 'manual' && !!conflict.prompt,
              },
            }));
          }
          if (old && j.expectedUpdated != null && String(old.updated || '') !== String(j.expectedUpdated)) {
            return send(res, 409, JSON.stringify({
              ok: false,
              code: 'PRESET_CONFLICT',
              error: `预设「${old.name}」刚刚被其他操作修改过，请确认最新版本后再覆盖`,
              existing: {
                id: old.id,
                name: old.name,
                updated: old.updated || '',
                count: Array.isArray(old.chain) ? old.chain.length : 0,
                desc: old.desc || '',
                hasManualPrompt: old.promptSource === 'manual' && !!old.prompt,
              },
            }));
          }
          const target = old || { id: 'p' + randomBytes(12).toString('hex'), name };
          if (!old) {
            if (byDir) throw Error('同名预览目录');
            doc.presets.unshift(target);
          }
          target.chain = chain;
          target.updated = now;
          updatePresetText(target, j);
          savePresetChanges(doc, target.id);
          const effP = effectivePresetPrompt(target);
          return send(res, 200, JSON.stringify({
            ok: true, id: target.id, name: target.name, count: chain.length,
            replaced: !!old, updated: target.updated, prompt: target.prompt || '', effectivePrompt: effP,
          }));
        }

        if (op === 'rename') {
          const id = String(j.id || '');
          const it = presetById(id, doc.presets);
          if (!it) throw new Error('没这个预设：' + id);
          const newName = String(j.name || '').trim();
          if (!newName) throw new Error('名字不能为空');
          if (doc.presets.some(x => x !== it && x.name === newName)) throw new Error('已经有叫「' + newName + '」的预设了');
          const oldDir = galleryDir(it);
          const oldName = it.name;
          it.name = newName;
          updatePresetText(it, j);
          it.updated = new Date().toISOString();
          const newDir = galleryDir(it);
          if (doc.presets.some(p=>p!==it && galleryDir(p).toLowerCase()===newDir.toLowerCase())) throw Error('同名预览目录');
          if (oldDir !== newDir && fs.existsSync(oldDir) && !fs.existsSync(newDir)) {
            fs.renameSync(oldDir, newDir);
          }
          savePresetChanges(doc, it.id);
          const effP = effectivePresetPrompt(it);
          return send(res, 200, JSON.stringify({
            ok: true, id: it.id, oldName, name: it.name,
            desc: it.desc || '', prompt: it.prompt || '', effectivePrompt: effP,
          }));
        }

        if (op === 'cover') {
          const id = String(j.id || '');
          const it = presetById(id, doc.presets);
          if (!it) throw new Error('没这个预设：' + id);
          const file = safeFile(j.file || '');
          if (file) {
            const thumbs = galleryList(it);
            if (!thumbs.some(t => t.file === file)) throw new Error('这张图不在预设里');
            it.cover = file;
          } else {
            delete it.cover;
          }
          it.thumb_v = Date.now();
          writeJSON(PRESETS_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, id: it.id, cover: it.cover || '' }));
        }

        if (op === 'open-dir') {
          const id = String(j.id || '');
          const it = id ? (doc.presets.find(x => x.id === id || x.name === id) || null) : null;
          const dir = it ? galleryDir(it) : GALLERY;
          if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
          execFile('explorer.exe', [dir], { timeout: 8000 }, () => {});
          return send(res, 200, JSON.stringify({ ok: true, dir }));
        }

        if (op === 'add-gallery-img') {
          const id = String(j.id || '');
          const it = presetById(id, doc.presets);
          if (!it) throw new Error('没这个预设：' + id);
          const rels = Array.isArray(j.rels) ? j.rels : (j.rel ? [j.rel] : []);
          if (!rels.length) throw new Error('没选图片');
          const rootAbs = path.resolve(GALLERY_DIR);
          const destDir = galleryDir(it);
          if (!fs.existsSync(destDir)) fs.mkdirSync(destDir, { recursive: true });
          const added = [];
          for (const rawRel of rels) {
            const relStr = String(rawRel || '').replace(/^\/+/, '');
            if (!relStr) continue;
            const srcAbs = childPath(rootAbs, relStr);
            if (!srcAbs.startsWith(rootAbs + path.sep) || !fs.existsSync(srcAbs)) continue;
            const st = fs.statSync(srcAbs);
            if (!st.isFile()) continue;
            const ext = path.extname(srcAbs).toLowerCase();
            if (!IMG_EXT.includes(ext)) continue;
            const want = safeFile(path.basename(srcAbs)) || ('图-' + Date.now().toString(36) + ext);
            const base = want.slice(0, want.length - path.extname(want).length) || '图';
            let name = base + ext;
            let k = 2;
            while (fs.existsSync(path.join(destDir, name))) name = base + '-' + (k++) + ext;
            fs.copyFileSync(srcAbs, path.join(destDir, name));
            added.push(name);
          }
          if (!added.length) throw new Error('图库里找不到可复制的图片');
          it.thumb_v = Date.now();
          writeJSON(PRESETS_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, id: it.id, name: it.name, added, thumbs: galleryList(it), v: it.thumb_v }));
        }

        if (op === 'apply') {
          const id = String(j.id || '');
          const it = doc.presets.find(x => x.id === id) || doc.presets.find(x => x.name === id);
          if (!it) throw new Error('没这个预设：' + id);
          const chain = clean(it.chain || []);
          const effPrompt = effectivePresetPrompt(it);
          const selOut = {
            updated: new Date().toISOString(),
            note: '预设：' + it.name,
            chain,
            presetId: it.id,
            presetName: it.name,
          };
          if (effPrompt) selOut.presetPrompt = effPrompt;
          writeJSON(SEL_F, selOut);
          return send(res, 200, JSON.stringify({
            ok: true, id: it.id, name: it.name, count: chain.length, chain,
            prompt: effPrompt,
          }));
        }

        if (op === 'reorder') {
          const ids = Array.isArray(j.ids) ? j.ids.map(String) : [];
          if (!ids.length) throw new Error('缺少排序列表');
          const byId = new Map(doc.presets.map(x => [String(x.id || ''), x]));
          const next = [];
          const used = new Set();
          for (const id of ids) {
            const it = byId.get(id);
            if (it && !used.has(it)) { used.add(it); next.push(it); }
          }
          for (const it of doc.presets) {
            if (!used.has(it)) { used.add(it); next.push(it); }
          }
          doc.presets = next;
          writeJSON(PRESETS_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, count: doc.presets.length }));
        }

        if (op === 'delete') {
          const id = String(j.id || '');
          const i = doc.presets.indexOf(presetById(id, doc.presets));
          if (i < 0) throw new Error('没这个预设：' + id);
          const gone = doc.presets.splice(i, 1)[0];
          // 预设的预览图跟着走，别把孤儿图留在 预设图库 里
          clearPresetImages(gone);
          savePresetChanges(doc, gone.id);
          return send(res, 200, JSON.stringify({ ok: true, name: gone.name, left: doc.presets.length }));
        }

        throw new Error('不认识的 op：' + op);
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // 删一条 lora：从菜单里拿掉；可选把权重文件也挪到同目录的 _trash\（同盘 rename，不销毁）
  // 删过的名单：看有哪些、文件还在不在、能不能找回来（含从 _trash 搬回）
  if (p === '/api/removed') {
    const doc0 = readJSON(REMOVED_F, { loaders: [] });
    const list = Array.isArray(doc0.loaders) ? doc0.loaders : [];
    const probe = (loader) => {
      const abs = path.join(LORAS, loader);
      if (fs.existsSync(abs)) return 'back';                 // 文件还在原地，恢复后扫一下就能收回来
      const tp = path.join(path.dirname(abs), '_trash', path.basename(abs));
      if (fs.existsSync(tp)) return 'trash';                 // 在 _trash 里，能搬回来
      return 'gone';
    };
    if (req.method === 'GET') {
      const rows = list.map(loader => ({
        loader,
        stem: path.basename(loader).replace(/\.[^.]+$/, ''),
        state: probe(loader),
      }));
      return send(res, 200, JSON.stringify({ ok: true, count: rows.length, rows }));
    }
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req));
        const op = String(j.op || 'restore');
        const want = op === 'restoreAll'
          ? list.slice()
          : (Array.isArray(j.loaders) ? j.loaders : [j.loader]).map(String).filter(Boolean);
        if (!want.length) throw new Error('没给 loader');

        // 文件在 _trash 里的，顺手搬回原地；搬不动就记下来，不装作成功
        if (want.some(ld => !list.includes(ld) || !/\.safetensors$/i.test(ld) || /(^|[\\/])([. ]*|[^\\/]*[. ])([\\/]|$)|:/.test(ld))) throw Error('非法恢复路径');
        const movedBack = []; const backErr = [];
        for (const loader of want) {
          const abs = path.join(LORAS, loader);
          if (fs.existsSync(abs)) continue;
          const tp = path.join(path.dirname(abs), '_trash', path.basename(abs));
          if (fs.lstatSync(path.dirname(tp),{throwIfNoEntry:false})?.isSymbolicLink() || fs.lstatSync(tp,{throwIfNoEntry:false})?.isSymbolicLink()) throw Error('不能还原链接');
          if (!fs.existsSync(tp)) continue;
          try { fs.renameSync(tp, abs); movedBack.push(loader); }
          catch (e) { backErr.push(path.basename(loader) + '：' + String(e.message || e)); }
        }

        const ws = new Set(want.filter(loader => probe(loader) !== 'trash'));
        const doc = readJSON(REMOVED_F, { loaders: [] });
        const old = Array.isArray(doc.loaders) ? doc.loaders : [];
        doc.loaders = old.filter(x => !ws.has(x));
        writeJSON(REMOVED_F, doc);
        reloadItems();
        return send(res, 200, JSON.stringify({
          ok: true, restored: old.length - doc.loaders.length,
          movedBack: movedBack.length, backErr, left: doc.loaders.length
        }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  if (p === '/api/remove') {
    if (req.method === 'GET') {
      const j = readJSON(REMOVED_F, { loaders: [] });
      return send(res, 200, JSON.stringify({ removed: j.loaders || [] }));
    }
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req));
        const op = String(j.op || 'remove');

        // 撤销「别再扫回来」：从名单里拿掉，下次扫目录它就回来了
        if (op === 'restore') {
          const want = String(j.loader || '');
          const doc = readJSON(REMOVED_F, { loaders: [] });
          const old = Array.isArray(doc.loaders) ? doc.loaders : [];
          doc.loaders = old.filter(x => x !== want);
          writeJSON(REMOVED_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, restored: old.length - doc.loaders.length }));
        }

        const ids = (Array.isArray(j.ids) ? j.ids : [j.id]).map(String).filter(Boolean);
        if (!ids.length) throw new Error('没给 id');
        const want = new Set(ids);

        const items = readJSON(ITEMS_F, []);
        const accel = readJSON(ACCEL_F, []);
        const gone = [];
        const keepItems = [];
        for (const it of items) { if (want.has(it.id)) gone.push(it); else keepItems.push(it); }
        const keepAccel = [];
        for (const it of accel) { if (want.has(it.id)) gone.push(it); else keepAccel.push(it); }
        if (!gone.length) throw new Error('这些 id 一条都对不上');

        writeJSON(ITEMS_F, keepItems);
        writeJSON(ACCEL_F, keepAccel);

        // 缩略图只删我们自己 thumbs 里的；lora 旁边的预览图不动
        let killedThumb = 0;
        for (const it of gone) {
          const t = String(it.thumb || '');
          if (t && isInside(THUMBS, t) && fs.existsSync(t)) {
            try { fs.unlinkSync(t); killedThumb++; } catch (e) {}
          }
        }

        // 挂载链里也抽掉，否则跑图会去挂一个已经不显示的 lora
        const sel = readJSON(SEL_F, { chain: [] });
        const oldChain = Array.isArray(sel.chain) ? sel.chain : [];
        const goneLoaders = new Set(gone.map(x => x.loader));
        const chain = oldChain.filter(c => !goneLoaders.has(c.loader));
        if (chain.length !== oldChain.length) {
          writeJSON(SEL_F, { updated: new Date().toISOString(), note: sel.note || '从上到下就是挂载顺序', chain });
        }

        // 记名单，免得再点一次扫描又回来
        const rd = readJSON(REMOVED_F, { loaders: [] });
        rd.loaders = Array.isArray(rd.loaders) ? rd.loaders : [];
        for (const it of gone) if (!rd.loaders.includes(it.loader)) rd.loaders.push(it.loader);
        writeJSON(REMOVED_F, rd);

        // 可选：文件挪进同目录 _trash\；跨盘会很慢，所以只做同盘 rename
        let trashed = 0; const trashErr = [];
        if (j.trash === true) {
          for (const it of gone) {
            let real = '';
            try { real = authorizedLoraRealPath(it.loader); }
            catch (e) { trashErr.push(it.stem + '：' + String(e.message || e)); continue; }
            const dstDir = path.join(path.dirname(real), '_trash');
            try {
              if (fs.existsSync(dstDir) && fs.lstatSync(dstDir).isSymbolicLink()) throw new Error('_trash 不允许链接');
              fs.mkdirSync(dstDir, { recursive: true });
              fs.renameSync(real, path.join(dstDir, path.basename(real)));
              trashed++;
            } catch (e) { trashErr.push(it.stem + '：' + String(e.message || e)); }
          }
        }

        reloadItems();
        return send(res, 200, JSON.stringify({
          ok: true, removed: gone.length, thumbs: killedThumb, trashed, trashErr,
          left: ITEMS.length
        }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // 扫一个目录，把里面的 lora 并进菜单
  if (p === '/api/scan' && req.method === 'POST') {
    try {
      const j = requestObject(await body(req));
      requireLoraRoot();
      let dir = String(j.dir || LORAS).trim().replace(/^"|"$/g, '');
      if (!dir) throw new Error('目录是空的');
      if (!path.isAbsolute(dir) || /^[\\/]{2}|[&|<>]/.test(dir)) throw Error('需要本地绝对路径');
      dir = path.resolve(dir);
      if (!fs.existsSync(dir)) throw new Error('这个目录不存在：' + dir);
      if (!fs.statSync(dir).isDirectory()) throw new Error('这是个文件，不是目录');

      // 外面的目录先挂 junction，否则 ComfyUI 认不到
      let prefix = '';
      let note = '';
      if (isInside(LORAS, dir) || path.resolve(dir) === path.resolve(LORAS)) {
        const rel0 = path.relative(LORAS, dir).split(path.sep).join(String.fromCharCode(92));
        // 扫的就是 loras 根本身时 rel0 是空串，不能再补一个反斜杠，否则 loader 会变成 "\xxx" 这种脏的
        prefix = rel0 ? rel0 + String.fromCharCode(92) : '';
        note = '已经在 ComfyUI 的目录里了，直接扫';
      } else {
        const jn = ensureJunction(dir);
        prefix = jn + '\\';
        note = '挂了 junction：loras\\' + jn;
      }

      const files = walkWeights(dir).sort((a, b) => {
        const ba = path.basename(a), bb = path.basename(b);
        const ca = /\(\d+\)\.[^.]+$/.test(ba) ? 1 : 0;
        const cb = /\(\d+\)\.[^.]+$/.test(bb) ? 1 : 0;
        if (ca !== cb) return ca - cb;
        const ma = /^moss[-_]/i.test(ba) ? 1 : 0;
        const mb = /^moss[-_]/i.test(bb) ? 1 : 0;
        if (ma !== mb) return ma - mb;
        return ba.length - bb.length || a.localeCompare(b);
      });
      const oldItems = readJSON(ITEMS_F, []);
      const oldAccel = readJSON(ACCEL_F, []);
      const known = new Map();
      for (const it of oldItems.concat(oldAccel)) known.set(it.stem, it);

      const seen = new Set(oldItems.concat(oldAccel).map(x => x.loader));
      const goneNames = removedSet();
      // 已收的条目的物理身份 + stem|size + 精确内容指纹，扫到同一个文件（哪怕改名/加前缀）就不再收
      const seenReal = new Set();
      const seenStem = new Set();
      const contentIdx = new ContentIndex();
      for (const it of oldItems.concat(oldAccel)) {
        const rk = realKey(it.loader);
        if (rk) seenReal.add(rk);
        if (it.stem && it.size_mb != null) seenStem.add(it.stem + '|' + it.size_mb);
        contentIdx.addExisting(it.loader);
      }

      // 同目录、近似体积只用于筛选。只有同卷文件身份和修改时间都一致才改写预设。
      const fileIdentity = file => {
        try {
          const st = fs.statSync(file,{bigint:true});
          return st.isFile() && st.ino && st.birthtimeNs > 0n
            ? [st.dev,st.ino,st.birthtimeNs,st.size,st.mtimeNs].join(':') : '';
        } catch { return ''; }
      };
      const unverified = [];
      // 按「大小 + 所在目录」把本次见到的文件分桶，用来给找不到的老条目配对
      const sizeIdx = new Map();
      for (const f of files) {
        let mb;
        try { mb = Math.round(fs.statSync(f).size / 1048576 * 10) / 10; } catch { continue; }
        const k = mb + '|' + path.dirname(f).toLowerCase();
        if (!sizeIdx.has(k)) sizeIdx.set(k, []);
        sizeIdx.get(k).push(f);
      }
      const taken = new Set();     // 已被认领为某个老条目的新位置
      const dead = [];             // 文件真的不在了的老条目
      let renamed = 0;
      const absOf = it => (path.isAbsolute(it.loader) ? it.loader : path.join(LORAS, it.loader));
      const checkedParents = new Map();
      const parentOnline = file => {
        const dir = path.dirname(file);
        if (!checkedParents.has(dir)) {
          try { fs.readdirSync(dir); checkedParents.set(dir,true); }
          catch { checkedParents.set(dir,false); }
        }
        return checkedParents.get(dir);
      };
      const sel = readJSON(SEL_F, { chain: [] });
      let selTouched = false; const scanChanges=[];

      for (const it of oldItems.concat(oldAccel)) {
        const oldAbs = absOf(it);
        if (!isInside(path.resolve(LORAS,prefix),oldAbs)) continue;
        const identity = fileIdentity(oldAbs);
        if (identity) { it.fileIdentity = identity; continue; }
        if (fs.existsSync(oldAbs)) continue;
        if (!parentOnline(oldAbs)) { unverified.push(it.loader); continue; }
        const k = it.size_mb + '|' + path.dirname(oldAbs).toLowerCase();
        // 候选要满足：本次还没被别的老条目认领，且这个文件本身还没被任何老条目占着
        // （老写法用 !seen.has(it.loader) 是恒 false，seen 就是全部老 loader 建的，导致永远没候选）
        const cands = (sizeIdx.get(k) || []).filter(f => {
          if (taken.has(f)) return false;
          const relF = path.relative(dir, f).split(path.sep).join(String.fromCharCode(92));
          const ldF = prefix + relF;
          if (seen.has(ldF) || goneNames.has(ldF)) return false;
          const rkF = realKey(f);
          if (rkF && seenReal.has(rkF)) return false;
          return true;
        });
        if (cands.length && !(cands.length === 1 && it.fileIdentity &&
            it.fileIdentity === fileIdentity(cands[0]))) {
          unverified.push(it.loader);
          continue;
        }
        if (cands.length === 1) {
          const f = cands[0];
          taken.add(f);
          const fn = path.basename(f);
          const stem = path.basename(fn, path.extname(fn));
          // 只换文件名，目录前缀沿用老的，免得勾选链里的 loader 名字跟着变
          const sep = String.fromCharCode(92);
          const cut = it.loader.lastIndexOf(sep);
          const newLoader = (cut >= 0 ? it.loader.slice(0, cut + 1) : '') + fn;
          const oldLoader = it.loader;
          scanChanges.push({from:oldLoader,to:newLoader}); it.loader = newLoader;
          it.stem = stem;
          it.file = fn;
          // Keep ID stable for model-manager records.
          try { it.size_mb = Math.round(fs.statSync(f).size / 1048576 * 10) / 10; } catch {}
          // 新名字旁边没有预览图就留着老的，别把已经配好的图丢了
          it.thumb = findThumb(path.dirname(f), stem) || it.thumb || '';
          const inf = readLoraInfo(path.dirname(f), stem);
          if (inf) { it.desc = infoDesc(inf); it.desc_full = infoDescFull(inf); }
          // 勾选链里跟着改，不然按名字挂不上
          if (Array.isArray(sel.chain)) {
            for (const c of sel.chain) if (c && c.loader === oldLoader) { c.loader = newLoader; selTouched = true; }
          }
          renamed++;
          // 让它重新进各张表，主循环里就会被当成「已收」
          seen.delete(oldLoader);
          seen.add(newLoader);
          const rkNew = realKey(f);
          if (rkNew) seenReal.add(rkNew);
          if (stem && it.size_mb != null) seenStem.add(stem + '|' + it.size_mb);
          contentIdx.register(f);
          known.set(stem, it);
        } else {
          dead.push(it);
        }
      }
      if (selTouched) writeJSON(SEL_F, sel);
      if(scanChanges.length){
        const pd=readJSON(PRESETS_F,{presets:[]});
        let changed=false;
        for(const p of pd.presets||[])for(const c of p.chain||[]){
          const x=scanChanges.find(x=>x.from===c.loader);
          if(x){c.loader=x.to;changed=true;}
        }
        if(changed)writeJSON(PRESETS_F,pd);
      }

      // 真没了的剔掉；被删名单挡着的不算「丢了」，本来就不在列表里
      let dropped = 0;
      if (dead.length) {
        const deadSet = new Set(dead);
        const keep = arr => arr.filter(x => {
          if (!deadSet.has(x)) return true;
          dropped++;
          return false;
        });
        const ki = keep(oldItems), ka = keep(oldAccel);
        oldItems.length = 0; oldItems.push(...ki);
        oldAccel.length = 0; oldAccel.push(...ka);
      }

      let added = 0, addedAccel = 0, skipped = 0, dupSkipped = 0;
      for (const f of files) {
        const fn = path.basename(f);
        const stem = path.basename(fn, path.extname(fn));
        const rel = path.relative(dir, f).split(path.sep).join('\\');
        const loader = prefix + rel;
        const sizeMb = Math.round(fs.statSync(f).size / 1048576 * 10) / 10;
        const rk = realKey(f);
        const ss = stem + '|' + sizeMb;
        if (taken.has(f) || seen.has(loader) || goneNames.has(loader)) { skipped++; continue; }
        if ((rk && seenReal.has(rk)) || seenStem.has(ss) || contentIdx.hasSameContent(f)) {
          skipped++;
          dupSkipped++;
          continue;
        }
        seen.add(loader);
        if (rk) seenReal.add(rk);
        seenStem.add(ss);
        contentIdx.register(f);
        const folder = path.dirname(rel).split(String.fromCharCode(92)).join(' / ');
        const kb = known.get(stem);
        let cat = kb ? kb.cat : '未分类';
        // 同目录有 json / civitai.info 就读它当简介，读不到才用模板句
        const inf = readLoraInfo(path.dirname(f), stem);
        let desc = inf ? infoDesc(inf)
          : (kb ? kb.desc : (folder === '.' ? '你填的目录里的 ' + stem : folder + ' 里的 ' + stem));
        if (!kb && isAccelName(stem)) { cat = '加速器·外部'; desc = '看起来是加速器，自动挂，不占勾选。'; }
        const row = {
          id: require_md5(loader),
          loader, file: fn, stem, folder: folder === '.' ? '根目录' : folder,
          src: 'custom', cat, desc,
          desc_full: inf ? infoDescFull(inf) : '',
          fileIdentity: fileIdentity(f),
          size_mb: sizeMb,
          thumb: findThumb(path.dirname(f), stem),
        };
        if (cat.startsWith('加速器')) { oldAccel.push(row); addedAccel++; }
        else { oldItems.push(row); added++; }
      }
      writeJSON(ITEMS_F, oldItems);
      writeJSON(ACCEL_F, oldAccel);

      // ===== 回填：老条目的 desc 还是那句模板话的，用同目录 json 换掉；顺便独立补齐缺失预览图（含 CivitaiFreeTool 缓存） =====
      // 只换模板句，他手写过的一句简介一个字都不动
      let infoFilled = 0, thumbFilled = 0;
      const cftIdx = loadCftThumbIndex();
      const isTemplateDesc = (it, d) => {
        if (!d) return true;
        const tail = '里的 ' + it.stem;
        return d === '你填的目录里的 ' + it.stem || (d.endsWith(tail) && !d.includes('｜'));
      };
      for (const f of [ITEMS_F, ACCEL_F]) {
        const arr = readJSON(f, []);
        let hit = false;
        for (const it of arr) {
          let abs;
          try { abs = path.isAbsolute(it.loader) ? it.loader : path.join(LORAS, it.loader); } catch { continue; }
          const d = path.dirname(abs);
          // 1. 无条件补齐缺失或已失效的缩略图（先查同目录，再查扫描目录 root，再查 CivitaiFreeTool 缓存）
          if (!it.thumb || !fs.existsSync(it.thumb)) {
            const t = findThumb(d, it.stem) || (d !== dir ? findThumb(dir, it.stem) : null) || findCftThumb(d, it.stem, it.id, cftIdx) || (d !== dir ? findCftThumb(dir, it.stem, it.id, cftIdx) : null);
            if (t) { it.thumb = t; it.thumb_v = Date.now(); hit = true; thumbFilled++; }
          }
          if (catName(it.cat).startsWith('加速器')) continue;
          const inf = readLoraInfo(d, it.stem);
          if (!inf) continue;
          const cur = it.desc || '';
          // 上一版解析出 [object Object] 时留下的坏产物
          const broken = cur.includes('[object Object]') || (it.desc_full || '').includes('[object Object]');
          // 只剩底模名或作品名的半截产物（没有「｜」、也没有手写句子的痕迹）
          const headOnly = !cur.includes('｜') && !cur.includes('里的 ') && (cur === inf.base || cur === inf.name);
          if (!isTemplateDesc(it, cur) && !broken && !headOnly) continue;
          it.desc = infoDesc(inf);
          it.desc_full = infoDescFull(inf);
          hit = true; infoFilled++;
        }
        if (hit) writeJSON(f, arr);
      }
      if (infoFilled || thumbFilled) reloadItems();

      reloadItems();
      return send(res, 200, JSON.stringify({
        ok: true, note: note + (unverified.length ? '；有 ' + unverified.length + ' 个旧路径待确认，未自动换模' : ''),
        unverified, dir, files: files.length,
        changes:scanChanges, added, addedAccel, skipped, dupSkipped, renamed, dropped, infoFilled, thumbFilled, total: ITEMS.length,
      }));
    } catch (e) {
      return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
    }
  }

  // 一键查重 / 一键去重：按精确文件内容（字节数 + 完整 MD5）识别重复 LoRA
  if (p === '/api/dedup/disk' && req.method === 'POST') {
    try { requireLoraRoot(); return send(res, 200, JSON.stringify(diskDedup(await body(req, 256*1024)))); }
    catch (e) { return send(res, 400, JSON.stringify({ok:false,error:e.message})); }
  }
  if (p === '/api/dedup') {
    if (req.method === 'GET') {
      try {
        const res0 = analyzeDuplicates();
        return send(res, 200, JSON.stringify({
          ok: true,
          totalItems: res0.items.length + res0.accel.length,
          groupCount: res0.groups.length,
          dupCount: res0.dupCount,
          groups: res0.groups.map(({ key, keep, dups }) => ({ key, keep, dups })),
        }));
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req));
        const { items, accel, sel, presetsDoc, groups, dupCount } = analyzeDuplicates();
        if (!groups.length) {
          return send(res, 200, JSON.stringify({
            ok: true, removed: 0, groups: 0, trashed: 0, skippedPhysical: 0,
            remappedChain: 0, remappedPresets: 0, trashErr: [], left: ITEMS.length,
          }));
        }

        const dupIds = new Set();
        const dupRowsAll = [];
        const remap = new Map();
        const keptThumbPaths = new Set();
        for (const g of groups) {
          const keep = g._keepRow.it;
          for (const dr of g._dupRows) {
            const d = dr.it;
            dupIds.add(d.id);
            dupRowsAll.push(d);
            remap.set(d.loader, keep.loader);
            if (!keep.thumb && d.thumb) keep.thumb = d.thumb;
            if (catName(keep.cat) === '未分类' && catName(d.cat) !== '未分类') keep.cat = d.cat;
            if (isTemplateLoraDesc(keep, String(keep.desc || '')) && !isTemplateLoraDesc(d, String(d.desc || ''))) {
              keep.desc = d.desc;
              if (d.desc_full) keep.desc_full = d.desc_full;
            }
          }
          if (keep.thumb) keptThumbPaths.add(keep.thumb);
        }

        const keepItems = items.filter(it => !dupIds.has(it.id));
        const keepAccel = accel.filter(it => !dupIds.has(it.id));
        writeJSON(ITEMS_F, keepItems);
        writeJSON(ACCEL_F, keepAccel);

        for (const it of keepItems.concat(keepAccel)) {
          if (it.thumb) keptThumbPaths.add(it.thumb);
        }
        for (const d of dupRowsAll) {
          const t = String(d.thumb || '');
          if (t && !keptThumbPaths.has(t) && isInside(THUMBS, t) && fs.existsSync(t)) {
            try { fs.unlinkSync(t); } catch {}
          }
        }

        // 重映射并去重勾选链
        const dedupChain = (chain) => {
          const out = [];
          const seenL = new Set();
          let changed = false;
          for (const c of (Array.isArray(chain) ? chain : [])) {
            if (!c || !c.loader) continue;
            const mapped = remap.get(c.loader) || c.loader;
            if (mapped !== c.loader) changed = true;
            if (seenL.has(mapped)) { changed = true; continue; }
            seenL.add(mapped);
            out.push(mapped === c.loader ? c : { ...c, loader: mapped });
          }
          return { out, changed };
        };

        let remappedChain = 0;
        const sc = dedupChain(sel.chain);
        if (sc.changed) {
          remappedChain = 1;
          writeJSON(SEL_F, { updated: new Date().toISOString(), note: sel.note || '从上到下就是挂载顺序', chain: sc.out });
        }

        let remappedPresets = 0;
        if (Array.isArray(presetsDoc.presets)) {
          let psTouched = false;
          for (const ps of presetsDoc.presets) {
            const pc = dedupChain(ps.chain);
            if (pc.changed) {
              ps.chain = pc.out;
              psTouched = true;
              remappedPresets++;
            }
          }
          if (psTouched) writeJSON(PRESETS_F, presetsDoc);
        }

        // 记入 removed.json，避免再被扫回
        const rd = readJSON(REMOVED_F, { loaders: [] });
        rd.loaders = Array.isArray(rd.loaders) ? rd.loaders : [];
        for (const d of dupRowsAll) {
          if (!rd.loaders.includes(d.loader)) rd.loaders.push(d.loader);
        }
        writeJSON(REMOVED_F, rd);

        // 可选：把多余重复文件挪进同目录 _trash\（若物理文件与保留条目是同一份硬/软链接则不动文件）
        let trashed = 0, skippedPhysical = 0;
        const trashErr = [];
        if (j.trash === true) {
          const keptRealPaths = new Set();
          for (const it of keepItems.concat(keepAccel)) {
            try { keptRealPaths.add(authorizedLoraRealPath(it.loader).toLowerCase()); } catch {}
          }
          const movedReals = new Set();
          for (const d of dupRowsAll) {
            let real = '';
            try { real = authorizedLoraRealPath(d.loader); }
            catch (e) { trashErr.push(d.stem + '：' + String(e.message || e)); continue; }
            const rLow = real.toLowerCase();
            if (keptRealPaths.has(rLow) || movedReals.has(rLow)) {
              skippedPhysical++;
              continue;
            }
            const dstDir = path.join(path.dirname(real), '_trash');
            try {
              if (fs.existsSync(dstDir) && fs.lstatSync(dstDir).isSymbolicLink()) throw new Error('_trash 不允许链接');
              fs.mkdirSync(dstDir, { recursive: true });
              let dst = path.join(dstDir, path.basename(real));
              if (fs.existsSync(dst)) {
                const ext = path.extname(real);
                const base = path.basename(real, ext);
                dst = path.join(dstDir, `${base}.${Date.now()}${ext}`);
              }
              fs.renameSync(real, dst);
              movedReals.add(rLow);
              trashed++;
            } catch (e) {
              trashErr.push(d.stem + '：' + String(e.message || e));
            }
          }
        }

        reloadItems();
        return send(res, 200, JSON.stringify({
          ok: true,
          removed: dupRowsAll.length,
          groups: groups.length,
          dupCount,
          trashed,
          skippedPhysical,
          changes:Array.from(remap,([from,to])=>({from,to})), remappedChain,
          remappedPresets,
          trashErr,
          left: ITEMS.length,
        }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // ===== 分类：列表 / 新建 / 改名 / 删除 =====
  if (p === '/api/cats') {
    if (req.method === 'GET') {
      return send(res, 200, JSON.stringify({ cats: catCounts(), total: ITEMS.length }));
    }
    try {
      const j = requestObject(await body(req));
      const op = String(j.op || '');
      const extra = readJSON(CATS_F, { names: [] });
      extra.names = (Array.isArray(extra.names) ? extra.names : []).map(catName);
      const have = new Set(catCounts().map(c => c.name));
      let moved = 0;

      if (op === 'add') {
        const nm = catName(j.name);
        if (nm === '未分类') throw new Error('「未分类」是兜底，不用新建');
        if (have.has(nm)) throw new Error('已经有「' + nm + '」了');
        extra.names.push(nm);
      } else if (op === 'rename') {
        const from = catName(j.from);
        const to = catName(j.to);
        if (!have.has(from)) throw new Error('没有这个分类：' + from);
        if (to === '未分类') throw new Error('想并回兜底，直接删掉这个分类');
        if (have.has(to)) throw new Error('「' + to + '」已经存在了');
        if (to !== from) {
          for (const f of [ITEMS_F, ACCEL_F]) {
            const arr = readJSON(f, []);
            let hit = false;
            for (const x of arr) if (catName(x.cat) === from) { x.cat = to; hit = true; moved++; }
            if (hit) writeJSON(f, arr);
          }
          extra.names = extra.names.map(c => (c === from ? to : c));
        }
      } else if (op === 'delete') {
        const nm = catName(j.name);
        if (/^未分类(?:·(?:moss|krea2|anima))?$/i.test(nm)) throw new Error('「' + nm + '」不能删');
        const bmMatch = nm.match(/·(moss|krea2|anima)$/i);
        const fallbackCat = bmMatch ? ('未分类·' + bmMatch[1].toLowerCase()) : '未分类';
        for (const f of [ITEMS_F, ACCEL_F]) {
          const arr = readJSON(f, []);
          let hit = false;
          for (const x of arr) if (catName(x.cat) === nm) { x.cat = fallbackCat; hit = true; moved++; }
          if (hit) writeJSON(f, arr);
        }
        extra.names = extra.names.filter(c => c !== nm);
      } else {
        throw new Error('不认这个操作：' + op);
      }

      extra.names = extra.names.filter((c, i, a) => a.indexOf(c) === i);
      writeJSON(CATS_F, extra);
      reloadItems();
      return send(res, 200, JSON.stringify({ ok: true, moved, cats: catCounts() }));
    } catch (e) {
      return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
    }
  }

  // 改一条（或一批）的分类
  if (p === '/api/item-cat') {
    if (req.method !== 'POST') {
      return send(res, 405, JSON.stringify({ ok: false, error: '只认 POST' }));
    }
    try {
      const j = requestObject(await body(req));
      const cat = catName(j.cat);
      const ids = (Array.isArray(j.ids) ? j.ids : (j.id ? [j.id] : [])).map(String);
      if (!ids.length) throw new Error('没给 id');
      const want = new Set(ids.filter(id => BY_ID.has(id)));
      if (!want.size) throw new Error('这些 id 一个都对不上');

      let n = 0;
      for (const f of [ITEMS_F, ACCEL_F]) {
        const arr = readJSON(f, []);
        let hit = false;
        for (const x of arr) if (want.has(String(x.id)) && catName(x.cat) !== cat) { x.cat = cat; hit = true; n++; }
        if (hit) writeJSON(f, arr);
      }

      // 新名字顺手记进名单，不然这个分类下一条都没有的时候就看不见了
      const extra = readJSON(CATS_F, { names: [] });
      extra.names = (Array.isArray(extra.names) ? extra.names : []).map(catName);
      if (!extra.names.includes(cat)) { extra.names.push(cat); writeJSON(CATS_F, extra); }

      reloadItems();
      return send(res, 200, JSON.stringify({ ok: true, n, cat, cats: catCounts() }));
    } catch (e) {
      return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
    }
  }

  // 缩略图：/thumb/<id>（GET 取图，POST 换图）；/api/thumb/<id> 是同一个东西的别名
  if (p.startsWith('/thumb/') || p.startsWith('/api/thumb/')) {
    const id = p.startsWith('/api/thumb/') ? p.slice(11) : p.slice(7);

    if (req.method === 'POST') {
      try {
        const it = BY_ID.get(id);
        if (!it) throw new Error('没这个 id：' + id);
        let buf;
        if (req.headers['content-type']?.includes('application/json')) {
          const j = requestObject(await body(req,18*1048576));
          buf = Buffer.from(String(j.data_b64||'').split(',').pop(),'base64');
          req.headers['content-type'] = String(j.mime || 'image/png');
        } else buf = await raw(req);
        if (!buf.length) throw new Error('空文件');
        if (buf.length > 12 * 1048576) throw new Error('图太大了');
        const ct = String(req.headers['content-type'] || '').toLowerCase();
        const ext = ct.includes('jpeg') ? '.jpg' : ct.includes('webp') ? '.webp'
          : ct.includes('gif') ? '.gif' : '.png';
        if (!fs.existsSync(THUMBS)) fs.mkdirSync(THUMBS, { recursive: true });
        const name = id + ext;
        const out = path.join(THUMBS, name);
        fs.writeFileSync(out, buf);
        // 写回 items.json / auto_accel.json 里这一条的 thumb
        let hit = false;
        for (const f of [ITEMS_F, ACCEL_F]) {
          const arr = readJSON(f, []);
          for (const x of arr) if (x.id === id) { x.thumb = out; x.thumb_v = Date.now(); hit = true; }
          if (hit) writeJSON(f, arr);
        }
        if (!hit) throw new Error('json 里没找到这一条');
        reloadItems();
        return send(res, 200, JSON.stringify({ ok: true, thumb: out, bytes: buf.length }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }

    const it = BY_ID.get(id);
    if (!it || !it.thumb) return send(res, 404, 'no thumb', 'text/plain');
    const f = it.thumb;
    if (!fs.existsSync(f)) return send(res, 404, 'missing', 'text/plain');
    // 先看有没有缩好的缓存（大图直接发原图会把滚动卡死）
    const tc = await thumbCache(id, f);
    const use = tc || f;
    const ext = path.extname(use).toLowerCase();
    return send(res, 200, fs.readFileSync(use), MIME[ext] || 'application/octet-stream');
  }

  // ===== 标签库 =====
  // 自定义标签的读写：GET 列出来，POST {add:[{t,zh}], del:[t]} 合并写盘
  if (p === '/api/tags/custom') {
    if (req.method === 'POST') {
      let j = {};
      try { j = requestObject(await body(req)); } catch { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      const cur = loadCustom();
      const byT = new Map(cur.map(x => [x.t, { t: x.t, zh: x.zh }]));
      const known = tagNameSet();          // 内置库里已经有的，一律算重复
      let added = 0, dup = 0, removed = 0, upd = 0;
      if (Array.isArray(j.del)) {
        for (const t of j.del) if (byT.delete(String(t))) removed++;
      }
      if (Array.isArray(j.add)) {
        for (const it of j.add) {
          const t = String((it && it.t) || '').trim();
          if (!t) continue;
          if (byT.has(t) || known.has(t)) {
            dup++;                                              // 已经有了，不重复导入
            const p = byT.get(t);
            if (p && !p.zh) { const z = String((it && it.zh) || '').trim(); if (z) { p.zh = z; upd++; } }
            continue;
          }
          byT.set(t, { t, zh: String((it && it.zh) || '').trim() });
          added++;
        }
      }
      const out = [...byT.values()];
      if (added || removed || upd) { writeJSON(CUSTOM_F, out); bustTags(); }
      return send(res, 200, JSON.stringify({ ok: true, total: out.length, added, dup, removed, upd, items: out }));
    }
    const items = loadCustom().map(x => ({ t: x.t, zh: x.zh }));
    return send(res, 200, JSON.stringify({ total: items.length, items }));
  }

  // Prompt 卡包演示图：GET /api/tags/card-img/<file>
  if (p.startsWith('/api/tags/card-img/')) {
    const fn = safeFile(p.slice('/api/tags/card-img/'.length));
    if (!fn) return send(res, 400, 'bad name', 'text/plain');
    if (!IMG_EXT.includes(path.extname(fn).toLowerCase())) throw Error('非图片');
    const full = childPath(TAG_CARD_IMGS_D, fn);
    if (!fs.existsSync(full)) return send(res, 404, 'missing', 'text/plain');
    const ext = path.extname(full).toLowerCase();
    return send(res, 200, fs.readFileSync(full), MIME[ext] || 'application/octet-stream');
  }

  // 标签库自定义预设 / Prompt 卡包：GET 列出，POST 增删改、置顶、分类、配色、配图、导入
  if (p === '/api/tags/presets') {
    const SYS_CATS = ['角色', '动作', '画师串', '负面', '质量', '场景', '表情', '服装', '画风'];
    const readDoc = () => {
      const doc = readJSON(TAG_PRESETS_F, {});
      return {
        presets: Array.isArray(doc.presets) ? doc.presets : [],
        builtinOverrides: (doc.builtinOverrides && typeof doc.builtinOverrides === 'object') ? doc.builtinOverrides : {},
        categories: Array.isArray(doc.categories) ? doc.categories : [],
        categoryColor: (doc.categoryColor && typeof doc.categoryColor === 'object') ? doc.categoryColor : {},
      };
    };
    const saveDoc = (doc) => writeJSON(TAG_PRESETS_F, doc);
    const normTags = (raw) => {
      const arr = [];
      if (Array.isArray(raw)) {
        for (const it of raw) {
          if (typeof it === 'string') {
            const a = it.split('|');
            const t = (a[0] || '').trim(), zh = (a[1] || '').trim();
            if (t) arr.push({ t, zh });
          } else if (it && typeof it === 'object') {
            const t = String(it.t || '').trim(), zh = String(it.zh || '').trim();
            if (t) arr.push({ t, zh });
          }
        }
      } else {
        for (const seg of String(raw || '').split(/[;\r\n,，]+/)) {
          const s = seg.trim();
          if (!s) continue;
          const idx = s.indexOf('|');
          const t = (idx >= 0 ? s.slice(0, idx) : s).trim();
          const zh = (idx >= 0 ? s.slice(idx + 1) : '').trim();
          if (t) arr.push({ t, zh });
        }
      }
      const seen = new Map();
      for (const x of arr) {
        const k = x.t.toLowerCase();
        if (!seen.has(k)) seen.set(k, { t: x.t, zh: x.zh });
        else if (!seen.get(k).zh && x.zh) seen.get(k).zh = x.zh;
      }
      return [...seen.values()].map(x => x.zh ? `${x.t}|${x.zh}` : x.t).join(';');
    };
    if (req.method === 'GET') {
      const doc = readDoc();
      return send(res, 200, JSON.stringify({ ok: true, ...doc }));
    }
    if (req.method === 'POST') {
      try {
        const j = requestObject(await body(req, 18 * 1048576));
        for (const k of [j.builtinKey,j.cat,j.name,j.oldName]) if (Object.hasOwn(Object.prototype,String(k||'').trim()) || k==='prototype') throw Error('非法键名');
        const op = String(j.op || '');
        const doc = readDoc();
        const now = new Date().toISOString();

        if (op === 'save') {
          const name = String(j.name || '').trim();
          if (!name) throw new Error('卡片名称不能为空');
          const cat = String(j.cat || '自定义').trim() || '自定义';
          const desc = String(j.desc || '').trim();
          const tags = normTags(j.tags);
          if (!tags) throw new Error('至少要填一个标签/提示词');
          const builtinKey = String(j.builtinKey || '').trim();
          const hasImg = Object.prototype.hasOwnProperty.call(j, 'image');
          if (!SYS_CATS.includes(cat) && !doc.categories.includes(cat)) doc.categories.push(cat);
          if (builtinKey) {
            const prev = doc.builtinOverrides[builtinKey] || {};
            doc.builtinOverrides[builtinKey] = {
              ...prev,
              cat, name, desc, tags, updated: now, hidden: false,
              ...(hasImg ? { image: String(j.image || '') } : {}),
            };
            saveDoc(doc);
            return send(res, 200, JSON.stringify({ ok: true, ...doc, replaced: true }));
          }
          const id = String(j.id || '').trim();
          let item = id ? doc.presets.find(x => x.id === id) : null;
          let replaced = false;
          if (item) {
            item.cat = cat;
            item.name = name;
            item.desc = desc;
            item.tags = tags;
            item.updated = now;
            if (hasImg) item.image = String(j.image || '');
            replaced = true;
          } else {
            const same = doc.presets.find(x => x.name === name && (x.cat || '自定义') === cat);
            if (same) {
              same.desc = desc;
              same.tags = tags;
              same.updated = now;
              if (hasImg) same.image = String(j.image || '');
              item = same;
              replaced = true;
            } else {
              item = {
                id: 'tp' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5),
                cat, name, desc, tags, updated: now,
                ...(hasImg ? { image: String(j.image || '') } : {}),
              };
              doc.presets.unshift(item);
            }
          }
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, preset: item, ...doc, replaced }));
        }

        if (op === 'delete') {
          const builtinKey = String(j.builtinKey || '').trim();
          if (builtinKey) {
            const prev = doc.builtinOverrides[builtinKey] || {};
            doc.builtinOverrides[builtinKey] = { ...prev, hidden: true, updated: now };
            saveDoc(doc);
            return send(res, 200, JSON.stringify({ ok: true, name: builtinKey, ...doc }));
          }
          const id = String(j.id || '').trim();
          const idx = doc.presets.findIndex(x => x.id === id || x.name === id);
          if (idx < 0) throw new Error('没找到这张卡片');
          const gone = doc.presets.splice(idx, 1)[0];
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, name: gone.name, ...doc }));
        }

        if (op === 'pin') {
          const builtinKey = String(j.builtinKey || '').trim();
          const ts = Date.now();
          if (builtinKey) {
            const prev = doc.builtinOverrides[builtinKey] || {};
            doc.builtinOverrides[builtinKey] = { ...prev, pinnedAt: ts };
            saveDoc(doc);
            return send(res, 200, JSON.stringify({ ok: true, ...doc }));
          }
          const id = String(j.id || '').trim();
          const idx = doc.presets.findIndex(x => x.id === id || x.name === id);
          if (idx < 0) throw new Error('没找到这张卡片');
          const [it] = doc.presets.splice(idx, 1);
          it.pinnedAt = ts;
          doc.presets.unshift(it);
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, ...doc }));
        }

        if (op === 'set-image') {
          let imgRef = '';
          if (j.remove) {
            imgRef = '';
          } else if (j.galleryRel) {
            imgRef = 'gallery:' + String(j.galleryRel).replace(/^\/+/, '');
          } else if (typeof j.data_b64 === 'string' && j.data_b64) {
            const m = j.data_b64.match(/^data:([^;]+);base64,(.*)$/s);
            const rawB64 = m ? m[2] : j.data_b64;
            const mimeHint = String(j.mime || (m && m[1]) || '').toLowerCase();
            const buf = Buffer.from(rawB64, 'base64');
            if (!buf.length) throw new Error('空图片');
            if (buf.length > 12 * 1048576) throw new Error('图片超过 12MB');
            if (!j.builtinKey && !doc.presets.some(x=>x.id===j.id||x.name===j.id)) throw Error('卡片不存在');
            if (!fs.existsSync(TAG_CARD_IMGS_D)) fs.mkdirSync(TAG_CARD_IMGS_D, { recursive: true });
            const ext = mimeHint.includes('jpeg') || mimeHint.includes('jpg') ? '.jpg'
              : mimeHint.includes('webp') ? '.webp'
              : mimeHint.includes('gif') ? '.gif' : '.png';
            const want = safeFile(String(j.filename || ''));
            const base = (want ? want.replace(/\.[^.]*$/, '') : '') || ('card-' + Date.now().toString(36));
            let name = base + ext, k = 2;
            while (fs.existsSync(path.join(TAG_CARD_IMGS_D, name))) name = base + '-' + (k++) + ext;
            fs.writeFileSync(path.join(TAG_CARD_IMGS_D, name), buf);
            imgRef = 'cardimg:' + name;
          } else {
            throw new Error('缺少图片参数');
          }
          const builtinKey = String(j.builtinKey || '').trim();
          if (builtinKey) {
            const prev = doc.builtinOverrides[builtinKey] || {};
            doc.builtinOverrides[builtinKey] = { ...prev, image: imgRef, updated: now };
            saveDoc(doc);
            return send(res, 200, JSON.stringify({ ok: true, image: imgRef, ...doc }));
          }
          const id = String(j.id || '').trim();
          const it = presetById(id, doc.presets);
          if (!it) throw new Error('没找到这张卡片');
          it.image = imgRef;
          it.updated = now;
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, image: imgRef, ...doc }));
        }

        if (op === 'save-cat') {
          const oldName = String(j.oldName || '').trim();
          const name = String(j.name || '').trim();
          if (!name) throw new Error('分类名不能为空');
          const hasHue = Object.prototype.hasOwnProperty.call(j, 'hue') && Number.isFinite(Number(j.hue));
          if (oldName && oldName !== name) {
            if (SYS_CATS.includes(oldName)) throw new Error('系统默认分类名称不可更改');
            const idx = doc.categories.indexOf(oldName);
            if (idx >= 0) doc.categories[idx] = name;
            else if (!SYS_CATS.includes(name) && !doc.categories.includes(name)) doc.categories.push(name);
            for (const p0 of doc.presets) if ((p0.cat || '自定义') === oldName) p0.cat = name;
            for (const k of Object.keys(doc.builtinOverrides)) {
              if (doc.builtinOverrides[k] && doc.builtinOverrides[k].cat === oldName) doc.builtinOverrides[k].cat = name;
            }
            if (Object.prototype.hasOwnProperty.call(doc.categoryColor, oldName)) {
              doc.categoryColor[name] = doc.categoryColor[oldName];
              delete doc.categoryColor[oldName];
            }
          } else if (!SYS_CATS.includes(name) && !doc.categories.includes(name)) {
            doc.categories.push(name);
          }
          if (hasHue) doc.categoryColor[name] = ((Number(j.hue) % 360) + 360) % 360;
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, name, ...doc }));
        }

        if (op === 'delete-cat') {
          const name = String(j.name || '').trim();
          if (!name) throw new Error('缺少分类名');
          if (SYS_CATS.includes(name)) throw new Error('系统默认分类不可删除');
          doc.categories = doc.categories.filter(c => c !== name);
          doc.presets = doc.presets.filter(p0 => (p0.cat || '自定义') !== name);
          for (const k of Object.keys(doc.builtinOverrides)) {
            if (doc.builtinOverrides[k] && doc.builtinOverrides[k].cat === name) {
              doc.builtinOverrides[k].hidden = true;
            }
          }
          delete doc.categoryColor[name];
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, name, ...doc }));
        }

        if (op === 'import') {
          const cards = Array.isArray(j.cards) ? j.cards : [];
          if (j.categoryColor && typeof j.categoryColor === 'object') {
            for (const [k, v] of Object.entries(j.categoryColor)) {
              if (Number.isFinite(Number(v))) doc.categoryColor[k] = Number(v);
            }
          }
          let added = 0;
          for (const c of cards) {
            if (!c || !c.name) continue;
            const cat = String(c.cat || c.category || '自定义').trim() || '自定义';
            const tags = normTags(c.tags || c.content || '');
            if (!tags) continue;
            if (!SYS_CATS.includes(cat) && !doc.categories.includes(cat)) doc.categories.push(cat);
            const name = String(c.name).trim();
            const desc = String(c.desc || c.preview || '').trim();
            const exist = doc.presets.find(x => x.name === name && (x.cat || '自定义') === cat);
            if (exist) { exist.tags = tags; exist.desc = desc; exist.updated = now; }
            else {
              doc.presets.unshift({
                id: 'tp' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5),
                cat, name, desc, tags, updated: now,
                ...(c.image ? { image: String(c.image) } : {}),
              });
            }
            added++;
          }
          saveDoc(doc);
          return send(res, 200, JSON.stringify({ ok: true, added, ...doc }));
        }

        throw new Error('不认识的 op：' + op);
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // 随机组合用：一次给全所有语义分类的完整名单（参照物就是这份 2467 条）
  if (p === '/api/tags/pgcat') {
    const P = loadPgCats();
    return send(res, 200, JSON.stringify({ cats: P.cats }));
  }

  // 随机组合「含角色」用：从 astrbot_plugin_danbooru_search 的 danbooru.db 随机抽角色及核心特征词
  if (p === '/api/tags/danbooru-rand-char') {
    const count = Number(u.searchParams.get('count') || 30);
    const minPosts = u.searchParams.has('min_posts') ? Number(u.searchParams.get('min_posts')) : 500;
    const ret = await danbooruRandomChars({ count, minPosts });
    return send(res, ret.ok ? 200 : 404, JSON.stringify(ret));
  }

  if (p === '/api/tags') {
    const kind = String(u.searchParams.get('kind') || 'all');
    if (kind !== 'all' && !Object.hasOwn(TAG_FILE,kind)) throw Error('未知标签类别');
    const a = pageArgs(u);
    const sum = tagSum(TAG_FILE[kind] ? kind : 'all');
    if (!sum.kinds) {
      const kc = new Map();
      for (const x of sum.all) { if (x.cat === '自定义') continue; kc.set(x.k, (kc.get(x.k) || 0) + 1); }
      sum.kinds = Object.keys(TAG_FILE).map(k => ({ k, n: TAG_KNAME[k] || k, c: kc.get(k) || 0 }));
    }
    let rows = sum.all;
    const pgn = String(u.searchParams.get('pg') || '');
    if (pgn) rows = rows.filter(x => x.pc === pgn);
    if (a.cat) rows = rows.filter(x => x.cat === a.cat);
    if (a.kw) rows = rows.filter(x => x.low.includes(a.kw));
    if (pgn) rows = rows.slice().sort((x, y) => (x.po || 0) - (y.po || 0));
    if (String(u.searchParams.get('sort') || '') === 'hot') rows = rows.slice().sort((x, y) => (y.p || 0) - (x.p || 0));
    const total = rows.length;
    const items = rows.slice(a.offset, a.offset + a.limit).map(x => ({
      t: x.t, k: x.k, kn: TAG_KNAME[x.k] || x.k, p: x.p,
      zh: x.zh, note: x.note, cat: x.cat, pc: x.pc || '', names: x.names.slice(0, 4),
    }));
    return send(res, 200, JSON.stringify({ total, cats: sum.cats, pgcats: sum.pgcats, kinds: sum.kinds, offset: a.offset, limit: a.limit, items }));
  }

  // ===== 衣装库 =====
  if (p === '/api/costumes') {
    const style = String(u.searchParams.get('style') || 'all');
    const adult = String(u.searchParams.get('adult') || '');
    const a = pageArgs(u);
    const C = loadCostumes();
    let rows = style === 'real' ? C.real : style === 'anime' ? C.anime : C.real.concat(C.anime);
    if (!CASUM[style]) {
      const cc = new Map();
      for (const x of rows) cc.set(x.cat, (cc.get(x.cat) || 0) + 1);
      CASUM[style] = [...cc.entries()].map(([name, count]) => ({ name, count })).sort((p, q) => q.count - p.count);
    }
    if (a.cat) rows = rows.filter(x => x.cat === a.cat);
    if (adult === '0') rows = rows.filter(x => !x.adult);
    if (adult === '1') rows = rows.filter(x => x.adult);
    if (a.kw) {
      rows = rows.filter(x => (x.name + ' ' + x.tags.join(' ') + ' ' + x.kw + ' ' + x.cat + ' ' + x.id).toLowerCase().includes(a.kw));
    }
    const total = rows.length;
    const items = rows.slice(a.offset, a.offset + a.limit);
    return send(res, 200, JSON.stringify({
      total, cats: CASUM[style], counts: { real: C.real.length, anime: C.anime.length },
      offset: a.offset, limit: a.limit, items,
    }));
  }

  // 衣装库修改单套提示词：POST {style:'real'|'anime', id, kw, reset?:boolean}
  if (p === '/api/costumes/prompt') {
    if (req.method !== 'POST') return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
    try {
      const j = requestObject(await body(req));
      const style = j.style === 'anime' ? 'anime' : (j.style === 'real' ? 'real' : '');
      const id = String(j.id || '').trim();
      if (!style || !id) throw new Error('缺少 style 或 id');
      const C = loadCostumes();
      const it = (C[style] || []).find(x => x.id === id);
      if (!it) throw new Error('没找到这套衣装：' + id);
      const ov = readCostumeOverrides();
      const key = `${style}:${id}`;
      const reset = !!j.reset;
      if (reset) {
        delete ov[key];
        it.kw = it.kwOrig;
        it.kwCustom = false;
      } else {
        const kw = String(j.kw == null ? '' : j.kw).trim();
        if (!kw) throw new Error('提示词不能为空（如需还原请点「恢复默认」）');
        if (kw === it.kwOrig) {
          delete ov[key];
          it.kw = it.kwOrig;
          it.kwCustom = false;
        } else {
          ov[key] = kw;
          it.kw = kw;
          it.kwCustom = true;
        }
      }
      writeJSON(COSTUME_PROMPTS_F, ov);
      return send(res, 200, JSON.stringify({
        ok: true, id: it.id, style: it.style,
        kw: it.kw, kwOrig: it.kwOrig, kwCustom: it.kwCustom,
      }));
    } catch (e) {
      return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
    }
  }

  // ===== 姿势库 =====
  if (p === '/api/poses') {
    const sys = String(u.searchParams.get('sys') || '');
    const a = pageArgs(u);
    const P = loadPoses();
    let rows = P.items;
    if (!PSUM) {
      const cc = new Map();
      for (const x of rows) cc.set(x.cat, (cc.get(x.cat) || 0) + 1);
      PSUM = [...cc.entries()].map(([name, count]) => ({ name, count })).sort((q, r) => r.count - q.count);
    }
    if (sys) rows = rows.filter(x => x.systemId === sys);
    if (a.cat) rows = rows.filter(x => x.cat === a.cat);
    if (a.kw) rows = rows.filter(x => x.low.includes(a.kw));
    const total = rows.length;
    const items = rows.slice(a.offset, a.offset + a.limit);
    return send(res, 200, JSON.stringify({
      total, cats: PSUM, systems: P.systems, poseCount: P.items.length,
      offset: a.offset, limit: a.limit, items,
    }));
  }

  // ===== 工作台：总装 =====
  if (p === '/api/studio') {
    reloadItems();
    const M = loraMeta();
    const loras = ITEMS.map(it => Object.assign({}, it, M[it.id] || {}));
    let online = false;
    try {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 900);
      const r = await fetch(COMFY + '/system_stats', { signal: ctl.signal, redirect:'error' });
      clearTimeout(t);
      online = r.ok;
    } catch (e) { online = false; }
    return send(res, 200, JSON.stringify({
      loras, accel: ACCEL.length, models: checkpointsList(), skills: skillsList(),
      forge: (() => { const F = forgeLoad(); if (!F.workflow && F.params && F.params.workflow) F.workflow = F.params.workflow; return F; })(), comfy: { host: COMFY, online }, root: { ckpt: CKPT_D, out: OUT_D },
    }));
  }

  // ===== 工作台：资源/LoRA 的触发词与权重 =====
  if (p === '/api/loras-meta' && req.method === 'POST') {
    let j = {};
    try { j = requestObject(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
    const id = String(j.id || '');
    if (!id || Object.hasOwn(Object.prototype,id) || !BY_ID.has(id)) return send(res, 400, JSON.stringify({ ok: false, error: 'no id' }));
    const M = loraMeta();
    const cur = Object.hasOwn(M,id) ? {...M[id]} : {};
    if ('triggers' in j) cur.triggers = String(j.triggers || '');
    if ('weight' in j) cur.weight = boundedWeight(j.weight);
    if ('base' in j) cur.base = String(j.base || '');
    if ('note' in j) cur.note = String(j.note || '');
    if ('preview' in j) cur.preview = String(j.preview || '');
    cur.updated = Date.now();
    M[id] = cur;
    writeJSON(LMETA_F, M);
    return send(res, 200, JSON.stringify({ ok: true, meta: cur }));
  }

  // ===== 工作台：选词台存档 =====
  if (p === '/api/forge') {
    if (req.method === 'GET') return send(res, 200, JSON.stringify(forgeLoad()));
    if (req.method === 'POST') {
      let j = {};
      try { j = requestObject(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      const cur = forgeLoad();
      validateParams(j.params);
      const next = {...cur,updated:Date.now()};
      for (const k of ['model','skill','positive','negative','params','workflow']) if (Object.hasOwn(j,k)) next[k]=j[k];
      if (next.params) next.params.workflow = next.workflow = j.workflow ?? j.params?.workflow ?? cur.workflow ?? '';
      next.positive = Array.isArray(next.positive) ? next.positive : [];
      next.negative = Array.isArray(next.negative) ? next.negative : [];
      if ([...next.positive,...next.negative].some(x=>x==null)) throw Error('提示词为空');
      writeJSON(FORGE_F, next);
      return send(res, 200, JSON.stringify({ ok: true, saved: next.updated, pos: entriesToText(next.positive), neg: entriesToText(next.negative) }));
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // ===== 工作台：模型中心 / 八套写词规范 =====
  if (p === '/api/skill') {
    const dir = String(u.searchParams.get('dir') || '').replace(/[^a-z0-9_-]/gi, '');
    const f = path.join(SKILLS_D, dir, 'SKILL.md');
    if (!dir || !fs.existsSync(f)) return send(res, 404, JSON.stringify({ ok: false, error: '没有这份规范：' + dir }));
    if (req.method === 'POST') {
      let j = {};
      try { j = requestObject(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      fs.writeFileSync(f, String(j.text || ''), 'utf8');
      return send(res, 200, JSON.stringify({ ok: true, dir, bytes: (j.text || '').length }));
    }
    return send(res, 200, JSON.stringify({ ok: true, dir, text: fs.readFileSync(f, 'utf8') }));
  }

  // ===== 工作台：连接生图 =====
  if (p === '/api/comfy-target') {
    if (req.method === 'POST') {
      let j = {};
      try { j = requestObject(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      const held = currentLease();
      if (j.action === 'begin') {
        if (held || targetBusy()) return send(res,409,JSON.stringify({ok:false,error:'有生成任务或切换尚未完成，请稍后重试'}));
        targetLease = {key:randomBytes(24).toString('hex'),until:Date.now()+900000};
        return send(res,200,JSON.stringify({ok:true,lease:targetLease.key,comfy:COMFY}));
      }
      if ((held && held.key !== j.lease) || (j.lease && held?.key !== j.lease))
        return send(res,409,JSON.stringify({ok:false,error:'切换锁已失效或正在切换'}));
      if (j.action === 'release' && held) {
        targetLease = null;
        return send(res,200,JSON.stringify({ok:true,comfy:COMFY}));
      }
      if (targetBusy()) return send(res,409,JSON.stringify({ok:false,error:'有任务未结束，暂不能切换'}));
      const u = String(j.url || '').trim().replace(/\/+$/, '');
      if (![EXT_COMFY.replace(/\/+$/, ''),'http://127.0.0.1:8188','http://127.0.0.1:18188','http://localhost:8188','http://localhost:18188'].includes(u)) throw Error('不允许的 ComfyUI 地址');
      if (COMFY !== u || j.upstreamChanged === true) {
        targetEpoch++;
        OI_CACHE.clear();
      }
      COMFY = u;
      return send(res, 200, JSON.stringify({ ok: true, comfy: COMFY }));
    }
    return send(res, 200, JSON.stringify({ ok: true, comfy: COMFY, queueOnSessionLimit:true }));
  }

  if (p === '/api/gen/ping') {
    let online = false, info = null;
    try {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 900);
      const r = await fetch(COMFY + '/system_stats', { signal: ctl.signal, redirect:'error' });
      clearTimeout(t);
      online = r.ok;
      if (online) { try { info = await r.json(); } catch (e) {} }
    } catch (e) {}
    return send(res, 200, JSON.stringify({ online, host: COMFY, info }));
  }

  if (p === '/api/workflows' && req.method === 'GET') {
    const F = forgeLoad();
    const localList = wfFiles();
    const remoteList = await remoteWfFiles();
    const byName = new Map();
    for (const rw of remoteList) byName.set(rw.name, Object.assign({}, rw));
    for (const lw of localList) {
      if (byName.has(lw.name)) {
        const ex = byName.get(lw.name);
        ex.kb = lw.kb;
        ex.mtime = lw.mtime;
        if (!ex.steps) ex.steps = lw.steps;
      } else {
        byName.set(lw.name, lw);
      }
    }
    return send(res, 200, JSON.stringify({
      dir: WF_D,
      supportsWorkflowResolution: true,
      comfy: COMFY,
      isRemote: !isLocalComfy(COMFY),
      ggufModels: [UNET_D, path.join(EXT_COMFY_ROOT, 'models', 'unet')].flatMap(dir =>
        scanDir(dir, [], 0, new Set(['.gguf'])).map(f => path.relative(dir, f))),
      files: Array.from(byName.values()),
      current: (F.workflow || (F.params && F.params.workflow) || ''),
    }));
  }

  if (p === '/api/gen/settings' && req.method === 'POST') {
    let j = {};
    try { j = requestObject(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
    const F = forgeLoad();
    validateParams(j.params);
    F.params = Object.assign({}, F.params || {}, j.params || {});
    const wfIn = ('workflow' in j) ? j.workflow : ((j.params && 'workflow' in j.params) ? j.params.workflow : null);
    if (wfIn != null) F.workflow = String(wfIn || '');
    if (wfIn != null && !Object.hasOwn(j.params||{},'base')) { F.params.base=''; F.params.kind=''; }
    if (wfIn != null) F.params.workflow = F.workflow;
    F.updated = Date.now();
    writeJSON(FORGE_F, F);
    return send(res, 200, JSON.stringify({ ok: true, params: F.params, workflow: F.workflow }));
  }

  if(p==='/api/gen/workspace'){
    if(!localOperator||!remoteAuth.isLocalOperator(req))return send(res,403,JSON.stringify({ok:false,error:'工作区仅限本机'}));
    if(req.method!=='POST')return send(res,405,JSON.stringify({ok:false,error:'需要 POST'}));
    try {const args=requestObject(await body(req,8e6));return send(res,200,JSON.stringify(await deskQueue.call(args)))}
    catch(e){return send(res,200,JSON.stringify({ok:false,error:String(e.message).slice(0,220)}))}
  }
  if (p === '/api/gen' && req.method === 'POST') {
    let j = {};
    try { j = requestObject(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
    return await submitGeneration(j,req,res,localOperator,send);
  }

  if (p === '/api/gen' && req.method === 'GET') {
    const id = String(u.searchParams.get('pid') || '');
    const ticket = receiptFor(id,req,localOperator);
    if (ticket && !ticket.pid) {
      const state = ticket.finished ? 'error' : 'pending';
      return send(res,200,JSON.stringify({ok:true,pid:id,state,error:ticket.error,code:ticket.code,msg:ticket.error || '正在提交',...genWaitInfo(ticket)}));
    }
    const pid = ticket?.pid || id;
    if (!pid) return send(res, 400, JSON.stringify({ ok: false, error: 'no pid' }));
    const jobEarly = GEN.get(pid);
    if (!jobEarly) return send(res, 404, JSON.stringify({ ok: false, error: '任务记录不存在（插件 Node 服务可能已重启；ComfyUI 单独重启不会丢记录）', code: 'GEN_NOT_FOUND', hint: 'node-restart' }));
    if (!localOperator && jobEarly.session !== genSessionKey(req)) return send(res, 403, JSON.stringify({ ok: false, error: '该任务不属于当前会话', code: 'GEN_FORBIDDEN' }));
    // 第四轮：终态快照一旦保存，绝不再去问 ComfyUI（历史被清/重启也保持 done/error，不回退 unknown）。
    if (jobEarly.state === 'done' || jobEarly.state === 'error') {
      return send(res, 200, JSON.stringify(jobEarly.terminal || { ok: true, pid, state: jobEarly.state, msg: '', images: [], meta: genPublicMeta(jobEarly), error: jobEarly.error || null }));
    }
    if (jobEarly.state !== 'done' && jobEarly.state !== 'error' && jobEarly.expiresAt && Date.now() > jobEarly.expiresAt) {
      jobEarly.state = 'error'; jobEarly.error = 'timeout'; genSlotDone(pid);
      jobEarly.terminal = { ok: true, pid, state: 'error', error: '出图任务超时，已释放排队名额', msg: 'timeout', images: [], meta: genPublicMeta(jobEarly) };
      return send(res, 200, JSON.stringify(jobEarly.terminal));
    }
    // 队列里还在？查询失败和「查询成功但暂未出现」必须分开：接口不可达时返回 503 query_error，不能再冒充 unknown
    const target = GEN.get(pid)?.comfy || COMFY;
    let queue = null, queueOk = false;
    try {
      const qr = await comfyCall('/queue',undefined,target);
      queue = qr.json;
      queueOk = qr.status === 200 && !!queue && typeof queue === 'object' && !Array.isArray(queue)
        && Array.isArray(queue.queue_running) && Array.isArray(queue.queue_pending);
    } catch (e) {}
    const running = queueOk && queue.queue_running.some(x => (x[1] || '') === pid);
    const pending = queueOk && queue.queue_pending.some(x => (x[1] || '') === pid);
    let hist = null, histOk = false;
    try {
      const hr = await comfyCall('/history/' + encodeURIComponent(pid),undefined,target);
      hist = hr.json;
      histOk = hr.status === 200 && !!hist && typeof hist === 'object' && !Array.isArray(hist);
    } catch (e) {}
    if (jobEarly.terminal) return send(res,200,JSON.stringify(jobEarly.terminal));
    const ent = histOk ? hist[pid] : null;
    if (!ent) {
      if (!queueOk || !histOk) return send(res, 503, JSON.stringify({ ok: false, state: 'query_error', error: '任务状态查询失败：ComfyUI 队列/历史接口不可达' }));
      const st = running ? 'running' : (pending ? 'pending' : 'unknown');
      return send(res, 200, JSON.stringify({ ok: true, pid, state: st, msg: running ? '正在出图' : (pending ? '排队中' : '还没进历史，可能在排队') }));
    }
    const status = ent.status || {};
    const job = GEN.get(pid);
    if (job) genRecordOutputs(job, ent);
    const images = genImageItems(ent, pid, job);
    const done = status.completed === true && status.status_str === 'success';
    if (job && (done || status.status_str === 'error')) {
      job.state = done ? 'done' : 'error';
      job.terminal = genTerminalPayload(job, pid, ent);
      genSlotDone(pid);
      return send(res, 200, JSON.stringify(job.terminal));
    }
    if (done || status.status_str === 'error') genSlotDone(pid);
    return send(res, 200, JSON.stringify({
      ok: true, pid, state: done ? 'done' : (status.status_str === 'error' ? 'error' : 'running'),
      msg: status.status_str || '', images, meta: genPublicMeta(job),
      error: (status.messages || []).filter(m => m[0] === 'execution_error').map(m => m[1])[0] || null,
    }));
  }

  if (p === '/api/out') {
    const f = String(u.searchParams.get('f') || '').replace(/\\/g, '/');
    if (f.includes('..')) return send(res, 400, 'no', 'text/plain; charset=utf-8');
    const outType = u.searchParams.get('type') === 'temp' ? 'temp' : 'output';
    const outKey = genOutKey(outType, f);
    if (!IMG_EXT.includes(path.extname(f).toLowerCase())) throw Error('非法图片路径');
    childPath(OUT_D,f);
    const pid = String(u.searchParams.get('pid') || '');
    const job = pid ? GEN.get(pid) : null;
    // P0-5：结果图片必须带本会话的 pid（URL 是 /api/gen 响应里发的）；别人的 pid 一律 403。
    if (!localOperator) {
      if (!pid || !job) return send(res, 403, JSON.stringify({ ok: false, error: '图片不属于当前会话', code: 'GEN_FORBIDDEN' }));
      if (job.session !== genSessionKey(req)) return send(res, 403, JSON.stringify({ ok: false, error: '图片不属于当前会话', code: 'GEN_FORBIDDEN' }));
      // 第四轮 P0-2：还必须是这个任务实际产出的图片（服务端 genRecordOutputs 的清单），不能拿同会话别的任务/任意输出文件。
      if (!(job.outputFiles instanceof Set) || !job.outputFiles.has(outKey)) return send(res, 403, JSON.stringify({ ok: false, error: '图片不属于该任务的实际输出', code: 'GEN_IMAGE_FORBIDDEN' }));
    }
    const explicitRemote = u.searchParams.get('remote') === '1' || !!(job && job.remote);
    const targetComfy = String((job && job.comfy) || COMFY || '').replace(/\/+$/, '');
    const wantRemote = outType === 'temp' || explicitRemote || !isLocalComfy(targetComfy);

    if (wantRemote) {
      if (job && job.cachedOut && job.cachedOut[outKey] && fs.existsSync(job.cachedOut[outKey])) {
        const cached = job.cachedOut[outKey];
        const ext = path.extname(cached).toLowerCase();
        return send(res, 200, fs.readFileSync(cached), MIME[ext] || 'application/octet-stream');
      }
      if (job?.remote && (currentLease() || job.epoch !== targetEpoch))
        return send(res,409,JSON.stringify({ok:false,error:'原云端已切换，无法从当前实例读取旧任务图片'}));
      // 云端/远端出图：先从远端 /view 拉真图并落盘到本地图库（冲突时自动改名，不覆盖也不拿旧图顶包）
      if (job?.remote) preparing++;
      try {
        const seg = f.split('/');
        const name = seg.pop();
        const sub = seg.join('/');
        const vu = targetComfy + '/view?filename=' + encodeURIComponent(name)
          + '&subfolder=' + encodeURIComponent(sub) + '&type=' + outType;
        const rr = await fetch(vu,{signal:AbortSignal.timeout(30000),redirect:"error"});
        if (rr.ok) {
          const buf = await limited(rr);
          const ct = MIME[path.extname(f).toLowerCase()] || 'application/octet-stream';
          try {
            const saved = saveRemoteOutputToGallery(f, buf);
            if (saved && job && job.cachedOut) job.cachedOut[outKey] = saved;
          } catch (e) {}
          return send(res, 200, buf, ct);
        }
      } catch (e) {
        // 由下方统一返回未找到图片。
      } finally {
        if (job?.remote) preparing--;
      }
      if (outType === 'temp' || explicitRemote) return send(res, 404, 'no', 'text/plain; charset=utf-8');
    }

    for (const baseDir of (GALLERY_DIR && GALLERY_DIR !== OUT_D ? [OUT_D, GALLERY_DIR] : [OUT_D])) {
      const full = childPath(baseDir, f);
      if (fs.existsSync(full)) {
        const ext = path.extname(full).toLowerCase();
        const wantW = Number(u.searchParams.get('w') || 0);
        if (wantW >= 120 && wantW <= 1024 && HAS_FF && ['.png', '.jpg', '.jpeg', '.webp', '.bmp'].includes(ext)) {
          try {
            const st = fs.statSync(full);
            const key = createHash('sha1').update(`${full}|${st.mtimeMs}|${st.size}|${wantW}`).digest('hex');
            if (!fs.existsSync(PRESET_THUMB_CACHE)) fs.mkdirSync(PRESET_THUMB_CACHE, { recursive: true });
            const out = path.join(PRESET_THUMB_CACHE, key + '.jpg');
            if (!fs.existsSync(out)) {
              await new Promise((resolve, reject) => execFile(FFMPEG, [
                '-y', '-v', 'error', '-i', full,
                '-vf', `scale='min(${wantW},iw)':-2`,
                '-q:v', '5', '-frames:v', '1', out,
              ], { timeout: 15000 }, (err) => err ? reject(err) : resolve()));
            }
            if (fs.existsSync(out)) return send(res, 200, fs.readFileSync(out), 'image/jpeg');
          } catch (e) {}
        }
        return send(res, 200, fs.readFileSync(full), MIME[ext] || 'application/octet-stream');
      }
    }
    // 兜底：回落到当前 /view 取并顺手存回本地图库
    try {
      const seg = f.split('/');
      const name = seg.pop();
      const sub = seg.join('/');
      const vu = targetComfy + '/view?filename=' + encodeURIComponent(name)
        + '&subfolder=' + encodeURIComponent(sub) + '&type=' + outType;
      const rr = await fetch(vu,{signal:AbortSignal.timeout(30000),redirect:"error"});
      if (rr.ok) {
        const buf = await limited(rr);
        const ct = MIME[path.extname(f).toLowerCase()] || 'application/octet-stream';
        try { saveRemoteOutputToGallery(f, buf); } catch (e) {}
        return send(res, 200, buf, ct);
      }
    } catch (e) {}
    return send(res, 404, 'no', 'text/plain; charset=utf-8');
  }

  return send(res, 404, 'not found', 'text/plain; charset=utf-8');
  } catch (error) {
    if (res.headersSent) return res.destroy();
    return send(res, 400, JSON.stringify({ok:false,error:String(error.message || error)}));
  }
});

// loader 字符串 → 稳定短 id（和 _build.py 的 md5 一致）
import { createHash, randomBytes } from 'node:crypto';
import { createGallery } from './gallery.mjs';
function require_md5(s) {
  return createHash('md5').update(s, 'utf8').digest('hex').slice(0, 12);
}

process.once('exit', () => { MANGA_PROC?.kill(); });
// 顶层兜底：遗留 promise / 异步回调的异常只记日志，不能让整个 5179 服务静默退出
process.on('unhandledRejection', (err) => { try { console.error('[unhandledRejection]', err); } catch {} });
process.on('uncaughtException', (err) => { try { console.error('[uncaughtException]', err); } catch {} });
server.on('error', (err) => {
  const code = err && err.code || '';
  if (code === 'EADDRINUSE') {
    console.error(`[启动失败] 端口 ${PORT} 已被占用（EADDRINUSE）。可能已有桌面端/AstrBot 的 5179 服务在跑。`);
    console.error('  直接用它即可（不要重复起）；或设置 LORA_MENU_PORT 换一个端口再启动。本次新进程已退出。');
  } else if (code === 'EACCES') {
    console.error(`[启动失败] 没有权限监听 ${BIND_HOST}:${PORT}（EACCES），请换端口或检查权限。`);
  } else {
    console.error('[启动失败] server.listen 出错：' + (err && err.message || err));
  }
  process.exit(1);
});
server.listen(PORT, BIND_HOST, () => {
  try{deskQueue.start()}catch(e){console.error("工作区队列恢复失败",e.message)}
  console.log(`数据目录: ${DATA}`);
  if (remoteAuth.authRequired) {
    console.log(`[安全远程接入] lora 菜单监听 ${BIND_HOST}:${PORT}（口令登录已启用，会话 ${Math.round(remoteAuth.sessionTtlMs / 3600000)} 小时）`);
    console.log(`  允许的 Host: ${remoteAuth.allowedHosts.join(', ')}`);
    console.log(`  手机访问: http://${BIND_HOST === '0.0.0.0' ? '<本机 Tailscale IP>' : BIND_HOST}:${PORT}/`);
  } else {
    console.log(`lora 菜单起在 http://127.0.0.1:${PORT}/`);
  }
  // 漫画工作台先在后台拉起来，点菜单时就不用等
  ensureManga().then((st) => {
    console.log(st.ok ? `  漫画工作台 ${st.url}${st.spawned ? '（刚拉起）' : '（已在线）'}` : `  漫画工作台没起来：${st.error}`);
  }).catch(() => {});
  console.log(`条目 ${ITEMS.length}，缩略图 ${ITEMS.filter(i => i.thumb).length}，加速器 ${ACCEL.length}`);
  console.log(`预设预览图放 ${GALLERY}`);
  try {
    const n = migrateOldThumbs();
    if (n) console.log(`  老图搬过来 ${n} 张`);
  } catch (e) {
    console.log('  老图搬家出错：' + (e.message || e));
  }
});
