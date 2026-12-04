// lora 菜单 —— 本机小服务
// 起法：双击 起服务.bat，或者 node server.mjs
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync, spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
// —— 独立部署：外部目录全部可被环境变量覆盖，插件自带一份 data，不再依赖别处的服务 ——
// prompt-lib 优先找插件自带的，没有才回落到开发目录
const EXT_PROMPT_LIB = process.env.LORA_MENU_PROMPT_LIB
  || (fs.existsSync(path.join(HERE, 'prompt-lib'))
    ? path.join(HERE, 'prompt-lib')
    : ['F:', 'dsh-worlds', 'default', 'room', 'prompt-lib'].join(path.sep));
const EXT_LORAS = process.env.LORA_MENU_LORAS
  || ['F:', 'ComfyUI-aki-v3.2', 'ComfyUI', 'models', 'loras'].join(path.sep);
const EXT_COMFY_ROOT = process.env.LORA_MENU_COMFY_ROOT
  || ['F:', 'ComfyUI-aki-v3.2', 'ComfyUI'].join(path.sep);
const EXT_COMFY = process.env.LORA_MENU_COMFY || 'http://127.0.0.1:8188';
const EXT_WB_DATA = process.env.LORA_MENU_WB_DATA
  || ['F:', '绘画', 'dsh-comfyui-workbench', 'data'].join(path.sep);
// 数据目录默认跟服务放一起；插件外面传 LORA_MENU_DATA 就听外面的——
// AstrBot 更新插件是整目录替换，_core\data 里的东西留不住。
const DATA = process.env.LORA_MENU_DATA || path.join(HERE, 'data');
const ITEMS_F = path.join(DATA, 'items.json');
const ACCEL_F = path.join(DATA, 'auto_accel.json');
const SEL_F = path.join(DATA, 'selected.json');
const PRESETS_F = path.join(DATA, 'presets.json');
const REMOVED_F = path.join(DATA, 'removed.json');   // 从菜单删掉的，别再扫回来
const THUMBS = path.join(DATA, 'thumbs');
const PORT = Number(process.env.LORA_MENU_PORT || 5179);

// 缩略图要缩一下再用（81 张原图合起来两百多兆，直接当缩略图滚动会卡）
// 系统里本来就有这个 ffmpeg，不额外装东西
const FFMPEG = process.env.FFMPEG_PATH
  || path.join(os.homedir(), '.dsh', 'tools', 'ffmpeg', 'bin', 'ffmpeg.exe');
let HAS_FF = false;
try { HAS_FF = fs.existsSync(FFMPEG); } catch { HAS_FF = false; }
// 缩略图缓存目录（和上传的图放一起，但名字带 .thumb 后缀区分开）
const TCACHE = path.join(THUMBS, '_cache');
// 预设的预览图放在 D:\Lora\预览图（爸 2026-11-25 指定的专门目录，一个预设可以挂好几张）
// 老的那套在 data/thumbs/_presets/ 里只存一张，启动时会自动搬过来
const GALLERY = process.env.LORA_MENU_GALLERY || process.env.LORA_GALLERY_DIR || 'D:\\Lora\\预览图';

// 一个预设一个文件夹（用预设名，爸在资源管理器里能直接对号入座）
// 里面放几张都行，文件名就是顺序
const IMG_EXT = ['.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'];
function galleryDir(p) {
  const nm = String(p.name || p.id || '').replace(/[\\/:*?"<>|]/g, '_').trim() || String(p.id);
  return path.join(GALLERY, nm);
}
function safeFile(name) {
  const b = path.basename(String(name || '').replace(/\\/g, '/')).replace(/[\\/:*?"<>|]/g, '_').trim();
  return b || '';
}
function galleryList(p) {
  const dir = galleryDir(p);
  let names = [];
  try { names = fs.readdirSync(dir); } catch { names = []; }
  const out = [];
  for (const n of names) {
    if (!IMG_EXT.includes(path.extname(n).toLowerCase())) continue;
    let st = null;
    try { st = fs.statSync(path.join(dir, n)); } catch { continue; }
    if (!st.isFile()) continue;
    out.push({ file: n, v: Math.round(st.mtimeMs), size: st.size });
  }
  out.sort((a, b) => a.file.localeCompare(b.file, 'zh', { numeric: true }));
  return out;
}
// 上一版只存一张、扔在 data/thumbs/_presets/ 里，启动时搬进新目录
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
const PIMP_DIR = path.join(EXT_PROMPT_LIB, 'imported');
const PSEL_F = path.join(DATA, 'selected_prompt.json');

// 提示词页的数据源 = 内置那份 + imported/ 下所有包
function promptFiles() {
  const out = [PROMPT_F];
  let ns = [];
  try { ns = fs.readdirSync(PIMP_DIR); } catch (e) { ns = []; }
  for (const n of ns.sort()) if (/\.json$/i.test(n)) out.push(path.join(PIMP_DIR, n));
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
const LORAS = EXT_LORAS;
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
  fs.writeFileSync(f, JSON.stringify(v, null, 1), 'utf8');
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
function reloadZh() { ZH = readJSON(ZH_F, {}); }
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

function send(res, code, body, type = 'application/json; charset=utf-8') {
  res.writeHead(code, { 'Content-Type': type, 'Cache-Control': 'no-cache' });
  res.end(body);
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
  });
}

// 把一张大图缩成缩略图缓存，成功返回缓存路径，失败返回 ''
// 判据是「缓存比源新」；源图改了 mtime 一变，缓存自动作废重压
function thumbCache(id, src) {
  if (!HAS_FF) return '';
  try {
    const st = fs.statSync(src);
    if (!st.isFile()) return '';
    // 小图（<80KB）不值得压，直接发原图
    if (st.size < 80 * 1024) return '';
    if (!fs.existsSync(TCACHE)) fs.mkdirSync(TCACHE, { recursive: true });
    const out = path.join(TCACHE, id + '.jpg');
    if (fs.existsSync(out) && fs.statSync(out).mtimeMs >= st.mtimeMs) return out;
    execFileSync(FFMPEG, [
      '-y', '-v', 'error',
      '-i', src,
      '-vf', 'scale=160:-1',
      '-q:v', '6',
      out,
    ], { timeout: 20000, windowsHide: true, stdio: 'ignore' });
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
    if (e.name.startsWith('.')) continue;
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

function findThumb(dir, stem) {
  for (const ext of ['.preview.png', '.preview.jpg', '.png', '.jpg', '.jpeg', '.webp']) {
    const q = path.join(dir, stem + ext);
    if (fs.existsSync(q)) return q;
  }
  return null;
}

function isInside(parent, child) {
  const r = path.relative(parent, child);
  return !!r && !r.startsWith('..') && !path.isAbsolute(r);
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

// 把外部目录挂进 loras，返回 junction 名（里面用），失败抛错
function ensureJunction(dir) {
  const base = 'scan_' + path.basename(dir).replace(/[^\w\u4e00-\u9fa5.-]/g, '_');
  const link = path.join(LORAS, base);
  if (fs.existsSync(link)) return base;
  execFileSync('cmd', ['/c', 'mklink', '/J', link, dir], { stdio: 'pipe' });
  return base;
}

// ===== 三库：标签 / 衣装 / 姿势 =====
// 数据直接读 comfyui-workbench 插件里那份 catalog，不复制一份，插件更新这边跟着变
const BS = String.fromCharCode(92);
const WB_DATA = EXT_WB_DATA;
const DAN_DIR = path.join(WB_DATA, 'danbooru');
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
function loadCostumes() {
  if (COST) return COST;
  const out = { real: [], anime: [] };
  for (const st of ['real', 'anime']) {
    const f = path.join(WB_DATA, st === 'real' ? 'costumes' : 'costumes-anime', 'catalog.json');
    const j = readJSON(f, null);
    if (!j || !Array.isArray(j.items)) continue;
    const base = st === 'anime' ? IMG_BASE_ANIME : IMG_BASE;
    out[st] = j.items.map(x => ({
      id: x.id, style: st, cat: x.category || '未分类', name: x.name || x.id,
      tags: x.tags || [], kw: x.keywords || '', adult: !!x.adult,
      thumb: imgUrl(base, x.thumb),
      // 二次元的 full 是 370KB 的 png，大图位用 preview 的 webp 就够
      full: imgUrl(base, st === 'anime' ? (x.preview || x.full) : (x.full || x.preview)),
    }));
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


// ── 一键自动翻译：后台跑 prompt-lib/autozh.py，前端轮询 /api/auto-zh/status ──
const AZ_SCRIPT = path.join(HERE, '..', 'prompt-lib', 'autozh.py');
let AZ = { running: false, done: 0, total: 0, failed: 0, last: '', startedAt: 0, code: null };

function startAutoZh(extra, model) {
  if (AZ.running) return AZ;
  reloadZh();
  const items = (readJSON(PROMPT_F, null) || { prompts: [] }).prompts || [];
  const todo = items.filter(x => !zhText(x.name)).length;
  AZ = { running: true, done: 0, total: todo, failed: 0, last: '启动中…', startedAt: Date.now(), code: null };
  const py = process.env.PYTHON || 'python';
  // 爸 2026-11-23 15:27：不用本地 ollama。所以按钮只做「查已有短语库拼装」，
  // 库里没有的短语不翻、留空，等人工补。--offline 就是不调模型。
  const a = [AZ_SCRIPT, '--offline'];
  for (const x of (extra || [])) a.push(x);
  const ch = spawn(py, a, {
    cwd: path.dirname(AZ_SCRIPT),
    env: Object.assign({}, process.env, { PYTHONIOENCODING: 'utf-8' }),
    windowsHide: true,
  });
  let buf = '';
  ch.stdout.on('data', d => {
    buf += d.toString('utf8');
    const lines = buf.split(String.fromCharCode(10)); buf = lines.pop() || '';
    for (const ln of lines) {
      const m = ln.match(/\[(\d+)\/(\d+)\]\s+(OK|ERR)\s+(\S+)/);
      if (m) { AZ.done = +m[1]; AZ.total = +m[2]; if (m[3] === 'ERR') AZ.failed++; AZ.last = ln.trim(); continue; }
      if (ln.includes('[DONE]')) AZ.last = ln.trim();
    }
  });
  ch.stderr.on('data', d => { AZ.last = String(d.toString('utf8')).slice(-300); });
  ch.on('close', c => { AZ.running = false; AZ.code = c; if (!AZ.last.includes('[DONE]')) AZ.last = '退出 code=' + c; });
  return AZ;
}

// ============ 工作台五块（照梧桐 MiohaPromptStation 复刻）============
// 1 提示词选词 2 AI选词 3 连接生图 4 模型中心 5 资源/LoRA
const STUDIO_F = path.join(HERE, 'studio.html');
const FORGE_F = path.join(DATA, 'forge.json');
const LMETA_F = path.join(DATA, 'loras_meta.json');
const SKILLS_D = path.join(DATA, 'model-skills');
const CKPT_D = path.join(EXT_COMFY_ROOT, 'models', 'checkpoints');
const WF_D = path.join(EXT_COMFY_ROOT, 'user', 'default', 'workflows');
const UNET_D = path.join(EXT_COMFY_ROOT, 'models', 'diffusion_models');
const OUT_D = path.join(EXT_COMFY_ROOT, 'output');
const COMFY = EXT_COMFY;

function scanDir(dir, acc, depth) {
  acc = acc || []; depth = depth || 0;
  if (depth > 3) return acc;
  let ents = [];
  try { ents = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return acc; }
  for (const e of ents) {
    const full = path.join(dir, e.name);
    if (e.isDirectory()) scanDir(full, acc, depth + 1);
    else if (EXT.has(path.extname(e.name).toLowerCase())) acc.push(full);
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
async function objInfo(cls) {
  if (OI_CACHE.has(cls)) return OI_CACHE.get(cls);
  let v = {};
  try {
    const r = await comfyCall('/object_info/' + encodeURIComponent(cls), {});
    if (r && r.json) v = (r.json && r.json[cls]) || r.json;
  } catch (e) {}
  if (v && Object.keys(v).length) OI_CACHE.set(cls, v);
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
function wfFiles() {
  try {
    return fs.readdirSync(WF_D)
      .filter(f => /\.json$/i.test(f) && !f.startsWith('.'))
      .map(f => {
        const st = fs.statSync(path.join(WF_D, f));
        return { name: f, mtime: st.mtimeMs, kb: Math.round(st.size / 1024) };
      })
      .sort((a, b) => b.mtime - a.mtime);
  } catch (e) { return []; }
}
function wfPath(name) {
  const safe = String(name || '').replace(/[\\/]/g, '');
  if (!safe) return '';
  const f = path.join(WF_D, safe);
  return fs.existsSync(f) ? f : '';
}
async function uiToApi(wf) {
  const SKIP = /^(Note|MarkdownNote|Reroute|PrimitiveNode|Label \(rgthree\)|Fast Groups Bypasser \(rgthree\)|Fast Groups Muter \(rgthree\)|Bookmark \(rgthree\))$/;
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
    if (!t || SKIP.test(t) || n.mode === 2) continue;
    const info = (await objInfo(t)) || {};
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
    const extra = Object.keys(ins).filter(k => /^any_/.test(k)).sort().reverse();
    for (const k of KEYS.concat(extra)) {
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
  const ids = Object.keys(graph);
  const sampler = ids.find(id => /KSampler|SamplerCustom/i.test(graph[id].class_type));
  if (sampler) {
    const si = graph[sampler].inputs || {};
    let pn = null;
    if (o.pos) {
      pn = findTextNode(graph, 'positive', sampler);
      if (pn && graph[pn].inputs && 'text' in graph[pn].inputs) { graph[pn].inputs.text = String(o.pos); notes.push('正向写进 #' + pn); }
    }
    if (o.neg) {
      const nn = findTextNode(graph, 'negative', sampler);
      if (nn && nn !== pn && graph[nn].inputs && 'text' in graph[nn].inputs) { graph[nn].inputs.text = String(o.neg); notes.push('负向写进 #' + nn); }
      else if (nn && nn === pn) notes.push('负向和正向是同一个编码节点，跳过负向');
    }
    if (o.stepsForce && Number(o.steps) > 0 && 'steps' in si) si.steps = Number(o.steps);
    else if ('steps' in si) notes.push('步数用工作流的 ' + si.steps);
    if (Number(o.seed) > 0 && 'seed' in si) si.seed = Number(o.seed);
  }
  // 勾了 lora 就以勾的为准：先把图里所有 lora 节点从连线里剥掉，再把勾选链接到采样器 model 入口
  const loras = Array.isArray(o.loras) ? o.loras : [];
  // 图里有 WWYLoraStack（LoRA 堆）时，勾选写进堆里，不再额外叠 LoraLoaderModelOnly 链
  const stackId = sampler ? Object.keys(graph).find(id => graph[id] && graph[id].class_type === 'WWYLoraStack') : null;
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
    const isLora = id => !!(graph[id] && /^LoraLoader/.test(graph[id].class_type));
    const resolve = (id) => {
      let cur = id, n = 0;
      while (cur && isLora(cur) && n++ < 64) {
        const m = graph[cur].inputs && graph[cur].inputs.model;
        cur = Array.isArray(m) ? m[0] : null;
      }
      return cur || null;
    };
    let rewired = 0;
    for (const id of Object.keys(graph)) {
      if (isLora(id)) continue;
      const ins = graph[id].inputs || {};
      for (const k of Object.keys(ins)) {
        const v = ins[k];
        if (Array.isArray(v) && v.length === 2 && typeof v[0] === 'string' && v[1] === 0 && isLora(v[0])) {
          const root = resolve(v[0]);
          if (root) { ins[k] = [root, 0]; rewired++; }
        }
      }
    }
    // 只留「还能被非 lora 节点走到」的 lora；互相引用的残链整段删掉
    const keep = new Set();
    const mark = (id) => {
      let c = id, n = 0;
      while (c && isLora(c) && n++ < 64 && !keep.has(c)) {
        keep.add(c);
        const m = graph[c].inputs && graph[c].inputs.model;
        c = Array.isArray(m) ? m[0] : null;
      }
    };
    for (const id of Object.keys(graph)) {
      if (isLora(id)) continue;
      for (const v of Object.values(graph[id].inputs || {})) {
        if (Array.isArray(v) && typeof v[0] === 'string' && isLora(v[0])) mark(v[0]);
      }
    }
    for (const id of Object.keys(graph)) if (isLora(id) && !keep.has(id)) delete graph[id];

    const si2 = graph[sampler].inputs || {};
    let prev = Array.isArray(si2.model) ? si2.model[0] : null, k = 0;
    if (prev && graph[prev]) {
      for (const l of loras) {
        if (!l || !(l.loader || l.name)) continue;
        let nid = 'L' + (100 + k);
        while (graph[nid]) nid = 'L' + (100 + (++k));
        graph[nid] = { class_type: 'LoraLoaderModelOnly', inputs: { model: [prev, 0], lora_name: l.loader || l.name, strength_model: Number.isFinite(+l.weight) ? +l.weight : 1 } };
        prev = nid; k++;
      }
      si2.model = [prev, 0];
      notes.push('lora 换成勾的 ' + k + ' 条' + (rewired ? '（改接 ' + rewired + ' 处）' : ''));
    }
  } else if (sampler && !loras.length) {
    notes.push('没勾 lora，用工作流自带的');
  }
  if (o.base && o.kind) {
    let hit = 0;
    for (const id of ids) {
      const nd = graph[id];
      if (!nd) continue;
      if (o.kind === 'unet' && nd.class_type === 'UNETLoader' && nd.inputs && 'unet_name' in nd.inputs) { nd.inputs.unet_name = o.base; hit++; }
      if (o.kind === 'ckpt' && nd.class_type === 'CheckpointLoaderSimple' && nd.inputs && 'ckpt_name' in nd.inputs) { nd.inputs.ckpt_name = o.base; hit++; }
    }
    if (hit) notes.push('模型换成 ' + o.base);
  }
  // 尺寸：显式传 w/h 优先；否则竖图默认 1024×1536（爸 2026-11-25 定），横图/方图不动
  {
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
    nd.inputs.filename_prefix = pre || (dayDir + '/forge_out');
  }
  return notes;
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
    params: { base: 'Moss_image\\moss_image_sft_int8_convrot.safetensors', steps: 8, cfg: 1, shift: 5, w: 896, h: 1344, seed: 20261126, sampler: 'euler', scheduler: 'simple' },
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
    g['31'] = { class_type: 'CLIPLoader', inputs: { clip_name: 'qwen3.5_9b_int8_convrot.safetensors', type: 'moss_image', device: 'default' } };
    g['32'] = { class_type: 'VAELoader', inputs: { vae_name: 'flux2-vae.safetensors' } };
    g['15'] = { class_type: 'ModelSamplingAuraFlow', inputs: { model: ['1', 0], shift: Number(o.shift) || 5, sampling: 'flow' } };
    prev = '15';
  } else {
    g['1'] = { class_type: 'CheckpointLoaderSimple', inputs: { ckpt_name: base } };
    prev = '1';
  }
  const chain = [];
  if (/moss/i.test(base)) chain.push({ n: /sft/i.test(base) ? 'moss_image\\MOSS-Image-SFT-8-steps.safetensors' : 'moss_image\\MOSS-Image-Base-8-steps.safetensors', w: 0.7 });
  for (const l of loras) {
    if (!l || !(l.loader || l.name)) continue;
    chain.push({ n: l.loader || l.name, w: Number(l.weight) || 1 });
  }
  let k = 0;
  for (const c of chain) {
    const nid = String(21 + k++);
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
      model: [prev, 0], seed: Number(o.seed) || 0, steps: Number(o.steps) || 8,
      cfg: Number.isFinite(Number(o.cfg)) ? Number(o.cfg) : 1,
      sampler_name: o.sampler || 'euler', scheduler: o.scheduler || 'simple', denoise: 1,
      positive: ['4', 0], negative: ['5', 0], latent_image: ['6', 0],
    },
  };
  g['17'] = { class_type: 'VAEDecode', inputs: { samples: ['16', 0], vae: isMoss ? ['32', 0] : ['1', 2] } };
  g['18'] = { class_type: 'SaveImage', inputs: { images: ['17', 0], filename_prefix: String(o.prefix || 'forge/out') } };
  return { graph: g, meta: { isMoss } };
}

async function comfyCall(p, opt) {
  const r = await fetch(COMFY + p, opt);
  const t = await r.text();
  let j = null;
  try { j = JSON.parse(t); } catch (e) {}
  return { status: r.status, json: j, text: t };
}

// 生成任务内存表：pid → {started, base, state, msg, images}
const GEN = new Map();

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

async function ensureManga() {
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
  try {
    const env = Object.assign({}, process.env, {
      PORT: String(MANGA_PORT),
      HOST: '127.0.0.1',
      MOSS_CONFIG: path.join(DATA, 'manga', 'config'),
      MOSS_ARCHIVE: ARCHIVE,
    });
    MANGA_PROC = spawn(process.execPath, [entry], { cwd: MANGA_DIR, env, stdio: 'ignore', windowsHide: true });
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
  return { ok: false, error: `漫画工作台 20 秒没起来（端口 ${MANGA_PORT}）` };
}

const server = http.createServer(async (req, res) => {
  const u = new URL(req.url, 'http://x');
  const p = decodeURIComponent(u.pathname);

  if (p === '/' || p === '/index.html') {
    const f = path.join(HERE, 'index.html');
    if (!fs.existsSync(f)) return send(res, 404, 'index.html 不在', 'text/plain; charset=utf-8');
    return send(res, 200, fs.readFileSync(f), MIME['.html']);
  }

  if (p === '/api/items') {
    reloadItems();
    return send(res, 200, JSON.stringify({ items: ITEMS, accel: ACCEL }));
  }

  // 漫画工作台：拿到它的地址（顺手把子进程拉起来）
  if (p === '/api/manga/url') {
    const st = await ensureManga();
    return send(res, 200, JSON.stringify(st));
  }

  // 一键翻译：POST { mode: 'auto'|'all', model?, limit? } → 起后台任务
  if (p === '/api/auto-zh') {
    if (req.method === 'GET') return send(res, 200, JSON.stringify(AZ));
    if (req.method === 'POST') {
      if (AZ.running) return send(res, 200, JSON.stringify(Object.assign({ ok: true, already: true }, AZ)));
      let j = {};
      try { j = JSON.parse(await body(req)); } catch (e) {}
      const extra = [];
      if (j && j.mode === 'all') extra.push('--all');
      if (j && Number(j.limit) > 0) extra.push('--limit', String(Number(j.limit)));
      const st = startAutoZh(extra, j && j.model ? String(j.model) : '');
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
    try { j = JSON.parse(await body(req, 200e6)); }
    catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: '不是合法 JSON，或文件超过 40MB：' + e.message })); }
    const d = j && j.data;
    if (!d || !Array.isArray(d.prompts) || !d.prompts.length) {
      return send(res, 400, JSON.stringify({ ok: false, error: '这个文件里没有 prompts 数组' }));
    }
    const nm = String(j.name || 'import').replace(/[\\/:*?"<>|]/g, '_').replace(/\.json$/i, '').slice(0, 60);
    const slim = {
      version: d.version || 2,
      importedAt: Date.now(),
      rootCategoryName: d.rootCategoryName || '',
      categories: (d.categories || []).map(c => ({ id: c.id, name: c.name, parentId: c.parentId === undefined ? null : c.parentId })),
      prompts: d.prompts.map(x => ({ name: x.name, value: x.value, alias: x.alias || '', categoryId: x.categoryId }))
    };
    try {
      if (!fs.existsSync(PIMP_DIR)) fs.mkdirSync(PIMP_DIR, { recursive: true });
      fs.writeFileSync(path.join(PIMP_DIR, nm + '.json'), JSON.stringify(slim), 'utf8');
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
        const j = JSON.parse(await body(req));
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
    if (req.method === 'GET') return send(res, 200, JSON.stringify(readJSON(SEL_F, { chain: [] })));
    if (req.method === 'POST') {
      try {
        const j = JSON.parse(await body(req));
        if (!Array.isArray(j.chain)) throw new Error('chain 要是数组');
        const clean = j.chain
          .filter(c => c && typeof c.loader === 'string' && c.loader)
          .map(c => {
            const w = Number(c.weight);
            return { loader: c.loader, weight: Number.isFinite(w) ? Math.max(0, Math.min(2, w)) : 1.0 };
          });
        const out = { updated: new Date().toISOString(), note: j.note || '从上到下就是挂载顺序', chain: clean };
        writeJSON(SEL_F, out);
        return send(res, 200, JSON.stringify({ ok: true, count: clean.length }));
      } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
      }
    }
    return send(res, 405, JSON.stringify({ ok: false, error: 'method' }));
  }

  // 预设的预览图（一个预设一个文件夹，能挂好几张，爸 2026-11-25 要的）
  //   GET  /preset-thumb/<预设id>          → 列图，回 JSON
  //   GET  /preset-thumb/<预设id>/<文件名>  → 取那张图
  //   POST /preset-thumb/<预设id>          → 追加一张（X-Filename 定名字）
  //   POST /preset-thumb/<预设id>?del=<文件名> → 删那张
  //   POST /preset-thumb/<预设id>?del=1    → 整个文件夹清空
  // 图落在 D:\Lora\预览图\<预设名>\<文件名>
  if (p.startsWith('/preset-thumb/') || p.startsWith('/api/preset-thumb/')) {
    const rest = p.startsWith('/api/preset-thumb/')
      ? decodeURIComponent(p.slice(17))
      : decodeURIComponent(p.slice(14));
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
          try { fs.rmSync(dir, { recursive: true, force: true }); } catch {}
          delete it.thumb; delete it.thumb_v;
          writeJSON(PRESETS_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, thumbs: [], cleared: true }));
        }
        if (del) {
          const name = safeFile(del);
          if (!name) throw new Error('文件名是空的');
          const full = path.join(dir, name);
          if (fs.existsSync(full)) { try { fs.unlinkSync(full); } catch {} }
          return send(res, 200, JSON.stringify({ ok: true, thumbs: galleryList(it), removed: name }));
        }
        const buf = await raw(req);
        if (!buf.length) throw new Error('空文件');
        if (buf.length > 12 * 1048576) throw new Error('图太大了');
        if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
        const ct = String(req.headers['content-type'] || '').toLowerCase();
        const ext = ct.includes('jpeg') ? '.jpg' : ct.includes('webp') ? '.webp'
          : ct.includes('gif') ? '.gif' : ct.includes('bmp') ? '.bmp' : '.png';
        // 名字优先用客户端给的原始文件名（爸自己认得出），重名就加 -2 -3
        let want = safeFile(decodeURIComponent(String(req.headers['x-filename'] || '')));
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
        const full = path.join(dir, name);
        if (!full.startsWith(dir) || !fs.existsSync(full)) return send(res, 404, 'missing', 'text/plain');
        const ext = path.extname(full).toLowerCase();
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

  // 预设：把当前这套挂载存下来，以后一键套回去；也能删
  if (p === '/api/presets') {
    if (req.method === 'GET') {
      const j = readJSON(PRESETS_F, { presets: [] });
      const list = (Array.isArray(j.presets) ? j.presets : []).map(x => {
        const g = galleryList(x);
        return {
          id: x.id,
          name: x.name,
          updated: x.updated || '',
          count: Array.isArray(x.chain) ? x.chain.length : 0,
          thumbs: g,
          hasThumb: g.length > 0,
          thumb_v: x.thumb_v || 0,
        };
      });
      return send(res, 200, JSON.stringify({ presets: list }));
    }
    if (req.method === 'POST') {
      try {
        const j = JSON.parse(await body(req));
        const doc = readJSON(PRESETS_F, { presets: [] });
        if (!Array.isArray(doc.presets)) doc.presets = [];
        const op = String(j.op || '');

        // 跟 /api/selected 同一套清洗：权重夹在 0~2，坏值回落 1.0
        const clean = arr => arr
          .filter(c => c && typeof c.loader === 'string' && c.loader)
          .map(c => {
            const w = Number(c.weight);
            return { loader: c.loader, weight: Number.isFinite(w) ? Math.max(0, Math.min(2, w)) : 1.0 };
          });

        if (op === 'save') {
          const name = String(j.name || '').trim();
          if (!name) throw new Error('名字是空的');
          const chain = clean(Array.isArray(j.chain) ? j.chain : []);
          if (!chain.length) throw new Error('一条都没勾，存下去也是空的');
          const now = new Date().toISOString();
          const old = doc.presets.find(x => x.name === name);
          if (old) {
            old.chain = chain;
            old.updated = now;
          } else {
            doc.presets.unshift({ id: 'p' + Date.now().toString(36), name, updated: now, chain });
          }
          writeJSON(PRESETS_F, doc);
          return send(res, 200, JSON.stringify({ ok: true, name, count: chain.length, replaced: !!old }));
        }

        if (op === 'apply') {
          const id = String(j.id || '');
          const it = doc.presets.find(x => x.id === id) || doc.presets.find(x => x.name === id);
          if (!it) throw new Error('没这个预设：' + id);
          const chain = clean(it.chain || []);
          writeJSON(SEL_F, { updated: new Date().toISOString(), note: '预设：' + it.name, chain });
          return send(res, 200, JSON.stringify({ ok: true, id: it.id, name: it.name, count: chain.length, chain }));
        }

        if (op === 'delete') {
          const id = String(j.id || '');
          const i = doc.presets.findIndex(x => x.id === id || x.name === id);
          if (i < 0) throw new Error('没这个预设：' + id);
          const gone = doc.presets.splice(i, 1)[0];
          // 预设的预览图跟着走，别把孤儿图留在 D:\Lora\预览图 里
          try { fs.rmSync(galleryDir(gone), { recursive: true, force: true }); } catch {}
          writeJSON(PRESETS_F, doc);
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
        const j = JSON.parse(await body(req));
        const op = String(j.op || 'restore');
        const want = op === 'restoreAll'
          ? list.slice()
          : (Array.isArray(j.loaders) ? j.loaders : [j.loader]).map(String).filter(Boolean);
        if (!want.length) throw new Error('没给 loader');

        // 文件在 _trash 里的，顺手搬回原地；搬不动就记下来，不装作成功
        const movedBack = []; const backErr = [];
        for (const loader of want) {
          const abs = path.join(LORAS, loader);
          if (fs.existsSync(abs)) continue;
          const tp = path.join(path.dirname(abs), '_trash', path.basename(abs));
          if (!fs.existsSync(tp)) continue;
          try { fs.renameSync(tp, abs); movedBack.push(loader); }
          catch (e) { backErr.push(path.basename(loader) + '：' + String(e.message || e)); }
        }

        const ws = new Set(want);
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
        const j = JSON.parse(await body(req));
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
            try { real = fs.realpathSync(path.join(LORAS, it.loader)); }
            catch (e) { trashErr.push(it.stem + '：找不到文件'); continue; }
            const dstDir = path.join(path.dirname(real), '_trash');
            try {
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
      const j = JSON.parse(await body(req));
      let dir = String(j.dir || '').trim().replace(/^"|"$/g, '');
      if (!dir) throw new Error('目录是空的');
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

      const files = walkWeights(dir);
      const oldItems = readJSON(ITEMS_F, []);
      const oldAccel = readJSON(ACCEL_F, []);
      const known = new Map();
      for (const it of oldItems.concat(oldAccel)) known.set(it.stem, it);

      const seen = new Set(oldItems.concat(oldAccel).map(x => x.loader));
      const goneNames = removedSet();
      // 已收的条目的物理身份 + stem|size，扫到同一个文件就不再收
      const seenReal = new Set();
      const seenStem = new Set();
      for (const it of oldItems.concat(oldAccel)) {
        const rk = realKey(it.loader);
        if (rk) seenReal.add(rk);
        if (it.stem && it.size_mb != null) seenStem.add(it.stem + '|' + it.size_mb);
      }

      // ===== 先认「改了名」和「已经没了」 =====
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
      const sel = readJSON(SEL_F, { chain: [] });
      let selTouched = false;

      for (const it of oldItems.concat(oldAccel)) {
        const oldAbs = absOf(it);
        let alive = false;
        try { alive = fs.existsSync(oldAbs); } catch { alive = false; }
        if (alive) continue;
        // 文件不在了：看看本次有没有「同目录、同大小、还没人认领」的文件——那就是改了名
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
          it.loader = newLoader;
          it.stem = stem;
          it.file = fn;
          it.id = require_md5(newLoader);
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
          known.set(stem, it);
        } else {
          dead.push(it);
        }
      }
      if (selTouched) writeJSON(SEL_F, sel);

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

      let added = 0, addedAccel = 0, skipped = 0;
      for (const f of files) {
        const fn = path.basename(f);
        const stem = path.basename(fn, path.extname(fn));
        const rel = path.relative(dir, f).split(path.sep).join('\\');
        const loader = prefix + rel;
        const sizeMb = Math.round(fs.statSync(f).size / 1048576 * 10) / 10;
        const rk = realKey(f);
        const ss = stem + '|' + sizeMb;
        if (taken.has(f) || seen.has(loader) || goneNames.has(loader) || (rk && seenReal.has(rk)) || seenStem.has(ss)) { skipped++; continue; }
        seen.add(loader);
        if (rk) seenReal.add(rk);
        seenStem.add(ss);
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
          size_mb: sizeMb,
          thumb: findThumb(path.dirname(f), stem),
        };
        if (cat.startsWith('加速器')) { oldAccel.push(row); addedAccel++; }
        else { oldItems.push(row); added++; }
      }
      writeJSON(ITEMS_F, oldItems);
      writeJSON(ACCEL_F, oldAccel);

      // ===== 回填：老条目的 desc 还是那句模板话的，用同目录 json 换掉 =====
      // 只换模板句，他手写过的一句简介一个字都不动
      let infoFilled = 0;
      const isTemplateDesc = (it, d) => {
        if (!d) return true;
        const tail = '里的 ' + it.stem;
        return d === '你填的目录里的 ' + it.stem || (d.endsWith(tail) && !d.includes('｜'));
      };
      for (const f of [ITEMS_F, ACCEL_F]) {
        const arr = readJSON(f, []);
        let hit = false;
        for (const it of arr) {
          if (catName(it.cat).startsWith('加速器')) continue;
          let abs;
          try { abs = path.isAbsolute(it.loader) ? it.loader : path.join(LORAS, it.loader); } catch { continue; }
          const d = path.dirname(abs);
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
          if (!it.thumb) { const t = findThumb(d, it.stem); if (t) it.thumb = t; }
        }
        if (hit) writeJSON(f, arr);
      }
      if (infoFilled) reloadItems();

      reloadItems();
      return send(res, 200, JSON.stringify({
        ok: true, note, dir, files: files.length,
        added, addedAccel, skipped, renamed, dropped, infoFilled, total: ITEMS.length,
      }));
    } catch (e) {
      return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) }));
    }
  }

  // ===== 分类：列表 / 新建 / 改名 / 删除 =====
  if (p === '/api/cats') {
    if (req.method === 'GET') {
      return send(res, 200, JSON.stringify({ cats: catCounts(), total: ITEMS.length }));
    }
    try {
      const j = JSON.parse(await body(req));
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
        if (nm === '未分类') throw new Error('「未分类」不能删');
        for (const f of [ITEMS_F, ACCEL_F]) {
          const arr = readJSON(f, []);
          let hit = false;
          for (const x of arr) if (catName(x.cat) === nm) { x.cat = '未分类'; hit = true; moved++; }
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
      const j = JSON.parse(await body(req));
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
        const buf = await raw(req);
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
          for (const x of arr) if (x.id === id) { x.thumb = out; hit = true; }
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
    const tc = thumbCache(id, f);
    const use = tc || f;
    const ext = path.extname(use).toLowerCase();
    return send(res, 200, fs.readFileSync(use), MIME[ext] || 'application/octet-stream');
  }

  // ===== 标签库 =====
  // 自定义标签的读写：GET 列出来，POST {add:[{t,zh}], del:[t]} 合并写盘
  if (p === '/api/tags/custom') {
    if (req.method === 'POST') {
      let j = {};
      try { j = JSON.parse(await body(req)); } catch { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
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

  // 随机组合用：一次给全所有语义分类的完整名单（参照物就是这份 2467 条）
  if (p === '/api/tags/pgcat') {
    const P = loadPgCats();
    return send(res, 200, JSON.stringify({ cats: P.cats }));
  }

  if (p === '/api/tags') {
    const kind = String(u.searchParams.get('kind') || 'all');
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
      const r = await fetch(COMFY + '/system_stats', { signal: ctl.signal });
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
    try { j = JSON.parse(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
    const id = String(j.id || '');
    if (!id) return send(res, 400, JSON.stringify({ ok: false, error: 'no id' }));
    const M = loraMeta();
    const cur = M[id] || {};
    if ('triggers' in j) cur.triggers = String(j.triggers || '');
    if ('weight' in j) cur.weight = Number(j.weight) || 1;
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
      try { j = JSON.parse(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      const cur = forgeLoad();
      const next = Object.assign(cur, j, { updated: Date.now() });
      next.positive = Array.isArray(next.positive) ? next.positive : [];
      next.negative = Array.isArray(next.negative) ? next.negative : [];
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
      try { j = JSON.parse(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
      fs.writeFileSync(f, String(j.text || ''), 'utf8');
      return send(res, 200, JSON.stringify({ ok: true, dir, bytes: (j.text || '').length }));
    }
    return send(res, 200, JSON.stringify({ ok: true, dir, text: fs.readFileSync(f, 'utf8') }));
  }

  // ===== 工作台：连接生图 =====
  if (p === '/api/gen/ping') {
    let online = false, info = null;
    try {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 900);
      const r = await fetch(COMFY + '/system_stats', { signal: ctl.signal });
      clearTimeout(t);
      online = r.ok;
      if (online) { try { info = await r.json(); } catch (e) {} }
    } catch (e) {}
    return send(res, 200, JSON.stringify({ online, host: COMFY, info }));
  }

  if (p === '/api/workflows' && req.method === 'GET') {
    const F = forgeLoad();
    return send(res, 200, JSON.stringify({ dir: WF_D, files: wfFiles(), current: (F.workflow || (F.params && F.params.workflow) || '') }));
  }

  if (p === '/api/gen/settings' && req.method === 'POST') {
    let j = {};
    try { j = JSON.parse(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
    const F = forgeLoad();
    F.params = Object.assign({}, F.params || {}, j.params || {});
    const wfIn = ('workflow' in j) ? j.workflow : ((j.params && 'workflow' in j.params) ? j.params.workflow : null);
    if (wfIn != null) F.workflow = String(wfIn || '');
    F.updated = Date.now();
    writeJSON(FORGE_F, F);
    return send(res, 200, JSON.stringify({ ok: true, params: F.params, workflow: F.workflow }));
  }

  if (p === '/api/gen' && req.method === 'POST') {
    let j = {};
    try { j = JSON.parse(await body(req)); } catch (e) { return send(res, 400, JSON.stringify({ ok: false, error: 'json' })); }
    const F = forgeLoad();
    const pos = j.pos != null ? String(j.pos) : entriesToText(F.positive);
    const neg = j.neg != null ? String(j.neg) : entriesToText(F.negative);
    if (!pos.trim()) return send(res, 400, JSON.stringify({ ok: false, error: '正向是空的，先写点东西' }));
    const pr = Object.assign({}, F.params || {}, j.params || {});
    const loras = Array.isArray(j.loras) ? j.loras : [];
    let graph = null, notes = [], syncedChain = 0;
    // 显式传了 loras 就同步进挂载链（selected.json），私聊群聊一个口径：
    // 谁挑的 lora 和权重，面板上挂着的就得是哪一套，不然下次在面板点出图会对不上。
    if (loras.length) {
      try {
        const cleanChain = loras
          .filter(c => c && typeof c.loader === 'string' && c.loader)
          .map(c => {
            const w = Number(c.weight);
            return { loader: c.loader, weight: Number.isFinite(w) ? Math.max(0, Math.min(2, w)) : 1.0 };
          });
        if (cleanChain.length) {
          writeJSON(SEL_F, { updated: new Date().toISOString(), note: '出图时同步（本次提交）', chain: cleanChain });
          syncedChain = cleanChain.length;
        }
      } catch (e) {}
    }
    const wfName = String(pr.workflow || j.workflow || '');
    if (wfName) {
      const file = wfPath(wfName);
      if (!file) return send(res, 400, JSON.stringify({ ok: false, error: '工作流文件不在了：' + wfName }));
      let wfj = null;
      try { wfj = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) {
        return send(res, 400, JSON.stringify({ ok: false, error: '这个工作流读不动：' + String(e && e.message || e) }));
      }
      graph = await uiToApi(wfj);
      if (!Object.keys(graph).length) return send(res, 400, JSON.stringify({ ok: false, error: '这个工作流里没有能提交的节点' }));
      // 尺寸只认这次请求里显式给的 w/h；forge 面板里的默认值不当作「指定」
      const jw = (j.params && Number(j.params.w) > 0) ? Number(j.params.w) : 0;
      const jh = (j.params && Number(j.params.h) > 0) ? Number(j.params.h) : 0;
      notes = injectWorkflow(graph, { pos, neg, steps: pr.steps, seed: pr.seed, base: pr.base, kind: pr.kind, loras, stepsForce: !!j.stepsForce, w: jw, h: jh });
    } else {
      graph = comfyGraph({
        base: pr.base, pos, neg, loras,
        steps: pr.steps, cfg: pr.cfg, shift: pr.shift, w: pr.w, h: pr.h, seed: pr.seed,
        sampler: pr.sampler, scheduler: pr.scheduler, prefix: pr.prefix,
      }).graph;
    }
    if (j.dry) return send(res, 200, JSON.stringify({ ok: true, dry: true, notes, nodes: Object.keys(graph).length, graph }));
    if (syncedChain) notes = notes.concat(['lora 已同步到挂载链 ' + syncedChain + ' 条']);
    let r;
    try {
      r = await comfyCall('/prompt', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ prompt: graph, client_id: 'lora-menu-studio' }),
      });
    } catch (e) {
      return send(res, 502, JSON.stringify({ ok: false, error: '连不上 ComfyUI（' + COMFY + '）：' + String(e && e.message || e) }));
    }
    if (r.status !== 200 || !r.json || !r.json.prompt_id) {
      return send(res, 502, JSON.stringify({ ok: false, error: 'ComfyUI 拒绝了这个图', detail: (r.json && r.json.error) || r.text.slice(0, 600), nodes: graph }));
    }
    const pid = r.json.prompt_id;
    GEN.set(pid, { started: Date.now(), base: pr.base, nodes: Object.keys(graph).length, pos: pos.slice(0, 400) });
    return send(res, 200, JSON.stringify({ ok: true, pid, nodes: Object.keys(graph).length, pos, neg, workflow: wfName, notes }));
  }

  if (p === '/api/gen' && req.method === 'GET') {
    const pid = String(u.searchParams.get('pid') || '');
    if (!pid) return send(res, 400, JSON.stringify({ ok: false, error: 'no pid' }));
    // 队列里还在？
    let queue = null;
    try { queue = (await comfyCall('/queue')).json; } catch (e) {}
    const running = queue && (queue.queue_running || []).some(x => (x[1] || '') === pid);
    const pending = queue && (queue.queue_pending || []).some(x => (x[1] || '') === pid);
    let hist = null;
    try { hist = (await comfyCall('/history/' + pid)).json; } catch (e) {}
    const ent = hist && hist[pid];
    if (!ent) {
      const st = running ? 'running' : (pending ? 'pending' : 'unknown');
      return send(res, 200, JSON.stringify({ ok: true, pid, state: st, msg: running ? '正在出图' : (pending ? '排队中' : '还没进历史，可能在排队') }));
    }
    const status = ent.status || {};
    const images = [];
    for (const nodeId of Object.keys(ent.outputs || {})) {
      for (const im of (ent.outputs[nodeId].images || [])) {
        images.push({ node: nodeId, filename: im.filename, subfolder: im.subfolder || '', type: im.type || 'output', url: '/api/out?f=' + encodeURIComponent((im.subfolder ? im.subfolder + '/' : '') + im.filename) });
      }
    }
    const done = status.completed === true && status.status_str === 'success';
    return send(res, 200, JSON.stringify({
      ok: true, pid, state: done ? 'done' : (status.status_str === 'error' ? 'error' : 'running'),
      msg: status.status_str || '', images, meta: GEN.get(pid) || null,
      error: (status.messages || []).filter(m => m[0] === 'execution_error').map(m => m[1])[0] || null,
    }));
  }

  if (p === '/api/out') {
    const f = String(u.searchParams.get('f') || '').replace(/\\/g, '/');
    if (f.includes('..')) return send(res, 400, 'no', 'text/plain; charset=utf-8');
    const full = path.join(OUT_D, f);
    if (!fs.existsSync(full)) return send(res, 404, 'no', 'text/plain; charset=utf-8');
    const ext = path.extname(full).toLowerCase();
    return send(res, 200, fs.readFileSync(full), MIME[ext] || 'application/octet-stream');
  }

  return send(res, 404, 'not found', 'text/plain; charset=utf-8');
});

// loader 字符串 → 稳定短 id（和 _build.py 的 md5 一致）
import { createHash } from 'node:crypto';
function require_md5(s) {
  return createHash('md5').update(s, 'utf8').digest('hex').slice(0, 12);
}

server.listen(PORT, '127.0.0.1', () => {
  console.log(`lora 菜单起在 http://127.0.0.1:${PORT}/`);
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
