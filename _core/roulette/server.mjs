// lora-roulette — 零依赖 Node 服务
// 职责：静态文件、LoRA 池管理、随机抽卡、调用 ComfyUI、记录与评分

import http from 'node:http';
import { childPath, requestObject, atomic } from '../http-guards.mjs';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT || 3010);
const HOST = process.env.HOST || '127.0.0.1';
const COMFY = (process.env.COMFY || 'http://127.0.0.1:8188').replace(/\/$/, '');

const DATA_DIR = process.env.ROULETTE_DATA_DIR || path.join(__dirname, 'data');
const IMG_DIR = process.env.ROULETTE_IMG_DIR || path.join(__dirname, 'images');
const PUB_DIR = path.join(__dirname, 'public');
const WF_PATH = path.join(__dirname, 'workflow.json');
const LORAS_FILE = path.join(DATA_DIR, 'loras.json');
const INSTANCES_FILE = path.join(DATA_DIR, 'instances.json');
const RECORDS_FILE = path.join(DATA_DIR, 'records.json');
const PREVIEWS_FILE = path.join(DATA_DIR, 'previews.json');

const CLIENT_ID = crypto.randomUUID();

/* ------------------------------------------------------------------ */
/* 通用工具                                                            */
/* ------------------------------------------------------------------ */

function readJSON(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return fallback;
  }
}

function writeJSON(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  if (unreadable.has(file)) throw Error(path.basename(file) + ' 读取失败，已阻止覆盖');
  atomic(file, JSON.stringify(value, null, 2), 'utf8');
}

// 缺失时可初始化；损坏时禁止后续写回空库。
const unreadable = new Set();
function readStore(file, fallback, valid) {
  try {
    const value = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (valid(value)) return value;
  } catch (err) {
    if (err.code === 'ENOENT') return fallback;
  }
  unreadable.add(file);
  console.error('[roulette] 存档异常，暂停写入', path.basename(file));
  return fallback;
}

function randInt(min, max) {
  min = Math.ceil(min);
  max = Math.floor(max);
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

function randFloat(min, max, digits = 1) {
  const f = Math.pow(10, digits);
  return Math.round((Math.random() * (max - min) + min) * f) / f;
}

function pickRandom(arr, n) {
  const copy = arr.slice();
  const out = [];
  while (out.length < n && copy.length) {
    out.push(copy.splice(Math.floor(Math.random() * copy.length), 1)[0]);
  }
  return out;
}

// 加权抽取（不放回）。weightOf 返回该项正权重，<=0 按极小值兜底
function pickWeighted(arr, n, weightOf) {
  const copy = arr.slice();
  const out = [];
  while (out.length < n && copy.length) {
    let total = 0;
    const ws = copy.map((it) => {
      const w = Number(weightOf(it));
      const safe = Number.isFinite(w) && w > 0 ? w : 1e-6;
      total += safe;
      return safe;
    });
    let r = Math.random() * total;
    let idx = ws.length - 1;
    for (let i = 0; i < ws.length; i += 1) {
      r -= ws[i];
      if (r <= 0) { idx = i; break; }
    }
    out.push(copy.splice(idx, 1)[0]);
  }
  return out;
}

function round(v, d = 3) {
  const f = Math.pow(10, d);
  return Math.round(v * f) / f;
}

/* ------------------------------------------------------------------ */
/* 状态                                                                */
/* ------------------------------------------------------------------ */

const DEFAULT_SETTINGS = {
  countMin: 2,
  countMax: 4,
  weightMin: 0.3,
  pinnedOnly: false,
  biasMode: 'off',
  biasStrength: 1.0,
  weightMax: 1.0,
  batch: 1,
  steps: 12,
  cfg: 1.0,
  width: 832,
  height: 1216,
  model: 'moss_image_sft_int8_convrot.safetensors',
  loraPrefix: 'moss',
  prompt: '杰作，最佳质量，一位少女站在洒进阳光的窗边，柔和光线，细腻笔触。',
  negative: '',
};

// 固定挂载、不参与抽卡的 LoRA（MOSS 加速 LoRA，永远放最后）
const FIXED_LORAS = [
  { name: 'moss_image_sft_4_steps_lora_v2_600_avg_rank_72_bf16', file: 'moss_image_sft_4_steps_lora_v2_600_avg_rank_72_bf16.safetensors', weight: 1 },
];
const FIXED_PREFIX = '8步加速';
const FIXED_RE = /8步加速|4_steps_lora_v2_600/i;

const DEFAULTS = readJSON(path.join(DATA_DIR, 'defaults.json'), {});

const state = {
  loras: readStore(LORAS_FILE, [], Array.isArray),
  store: readStore(RECORDS_FILE, { settings: {}, records: [] }, v => Array.isArray(v?.records) && v.records.every(r => r && typeof r === 'object')),
  previews: Object.assign(Object.create(null), readStore(PREVIEWS_FILE, {}, v => v && typeof v === 'object' && !Array.isArray(v))),
  // ComfyUI 实例：{ list: [{id,name,url,workflow?}], active: 'id' }
  instances: normalizeInstances(readStore(INSTANCES_FILE, null, v => Array.isArray(v?.list))),
};

state.store.settings = { ...DEFAULT_SETTINGS, ...DEFAULTS, ...(state.store.settings || {}) };

/* ------------------------------------------------------------------ */
/* ComfyUI 实例                                                        */
/* ------------------------------------------------------------------ */

function validInstanceUrl(value) {
  try {
    const url = new URL(value);
    return /^https?:\/\/[^/]/i.test(value) && !!url.hostname && !url.username && !url.password
      && !/[?#\\\x00-\x1f\x7f]/.test(value);
  } catch { return false; }
}

function normalizeInstances(raw) {
  const list = Array.isArray(raw?.list) ? raw.list : [];
  const clean = list
    .filter((it) => it && String(it.url || '').trim())
    .map((it, i) => ({
      id: String(it.id || `inst${i + 1}`),
      name: (it.name === it.url ? '' : String(it.name || '').trim()) || `实例${i + 1}`,
      url: String(it.url).trim().replace(/\/$/, ''),
      workflow: String(it.workflow || '').trim(),
    }));
  // 没有实例文件时：退回环境变量 / 默认那条，行为跟以前一致
  if (!clean.length) {
    clean.push({ id: 'default', name: '默认', url: COMFY, workflow: '' });
  }
  let active = String(raw?.active || '');
  if (!clean.some((it) => it.id === active)) active = clean[0].id;
  return { list: clean, active };
}

function persistInstances(next) {
  writeJSON(INSTANCES_FILE, next);
  state.instances = next;
}

function activeInstance() {
  const { list, active } = state.instances;
  return list.find((it) => it.id === active) || list[0];
}

function comfyBase() {
  return activeInstance()?.url || COMFY;
}

// 页面只看名字，地址不进浏览器
function publicInstance(it) {
  if (!it) return null;
  return { id: it.id, name: it.name, workflow: it.workflow || '' };
}

function persistLoras() {
  writeJSON(LORAS_FILE, state.loras);
}

function persistRecords() {
  writeJSON(RECORDS_FILE, state.store);
}

function persistPreviews() {
  writeJSON(PREVIEWS_FILE, state.previews);
}

/* ------------------------------------------------------------------ */
/* 工作流注入                                                          */
/* ------------------------------------------------------------------ */

// 节点角色 → 允许匹配的 _meta.title（找不到 title 时再按 class_type 兜底）
const NODE_ROLES = {
  weilin: { titles: ['WeiLin 全能提示词编辑器（正面）', 'All-Round WeiLin Prompt Editor', 'WeiLinPromptUI'], classes: ['WeiLinPromptUI'], field: null },
  lorastack: { titles: ['WWY LoRA Stack', 'LoRA 堆'], classes: ['WWYLoraStack'], field: null },
  prompt: { titles: ['prompt'], classes: ['Text Multiline'], field: 'text' },
  negative: { titles: ['moss-image Negative', 'Negative', 'negative'], classes: ['CLIPTextEncode'], field: 'text' },
  positive: { titles: ['moss-image Positive', 'Positive', 'positive'], classes: ['CLIPTextEncode'], field: 'text' },
  latent: { titles: ['空Latent图像（Flux2）', 'Empty Latent', 'latent'], classes: ['EmptyFlux2LatentImage', 'EmptyLatentImage'], field: null },
  sampler: { titles: ['K采样器', 'KSampler', 'sampler'], classes: ['KSampler'], field: null },
  vae: { titles: ['Load VAE', 'VAE解码'], classes: ['VAELoader'], field: null },
  // 加载节点现用原生版：UNETLoader / CLIPLoader / VAELoader（MOSS 专用加载器只作兜底）
  unet: { titles: ['UNet加载器', 'UNET加载器', 'UNet Loader', 'MOSS-Image Load Diffusion Model'], classes: ['UNETLoader', 'MOSSImageUNETLoader'], field: null },
  clip: { titles: ['加载CLIP', 'Load CLIP', 'MOSS-Image Load Qwen3.5'], classes: ['CLIPLoader', 'MOSSImageCLIPLoader'], field: null },
  save: { titles: ['保存图像', 'Save Image'], classes: ['SaveImage'], field: null },
};

function resolveNode(workflow, role) {
  const spec = NODE_ROLES[role];
  if (!spec) return null;
  for (const nodeId of Object.keys(workflow)) {
    const node = workflow[nodeId];
    const title = node?._meta?.title;
    if (!title) continue;
    for (const t of spec.titles) {
      if (title === t || title.toLowerCase().includes(t.toLowerCase())) {
        return { id: nodeId, node };
      }
    }
  }
  for (const nodeId of Object.keys(workflow)) {
    const node = workflow[nodeId];
    if (spec.classes.includes(node?.class_type)) {
      return { id: nodeId, node };
    }
  }
  return null;
}

function loraEntry(name, weight) {
  return {
    name,
    weight: Number(Number(weight).toFixed(2)),
    text_encoder_weight: 1,
    display_name: `${name}.safetensors`,
    lora: `${name}.safetensors`,
    trigger_weight: 1,
    loraWorks: '',
    hidden: false,
  };
}

function buildWorkflow({ prompt, negative, loras, settings, seed }) {
  const base = readJSON(WF_PATH, null);
  if (!base) throw new Error('workflow.json 不存在或无法解析');
  const wf = JSON.parse(JSON.stringify(base));

  const full = [...(loras || []), ...FIXED_LORAS];
  const tags = full.map((l) => `<wlr:${l.name}:${l.weight}:1:1>`).join(', ');

  const loraStack = resolveNode(wf, 'lorastack');
  const weilin = resolveNode(wf, 'weilin');
  if (loraStack) {
    const stackItems = full.map((l) => {
      const meta = state.loras.find((x) => x.name === l.name);
      const rawFile = l.file || meta?.file || `${l.name}.safetensors`;
      const normFile = String(rawFile).replace(/\//g, '\\');
      const w = Number(Number(l.weight).toFixed(2));
      return { name: normFile, strength: w, clip_strength: w };
    });
    loraStack.node.inputs.lora_stack = JSON.stringify({ loras: stackItems });
    loraStack.node.inputs.enabled = true;
    const posNode = resolveNode(wf, 'positive');
    if (posNode && posNode.node.inputs && 'text' in posNode.node.inputs) {
      posNode.node.inputs.text = String(prompt || '');
    }
    const negNode = resolveNode(wf, 'negative');
    if (negative && negNode && negNode.id !== posNode?.id && negNode.node.inputs && 'text' in negNode.node.inputs) {
      negNode.node.inputs.text = String(negative);
    }
  } else if (weilin) {
    const inp = weilin.node.inputs;
    inp.positive = `${tags}, \n${prompt || ''}`;
    const js = JSON.stringify(full.map((l) => loraEntry(l.name, l.weight)));
    inp.lora_str = js;
    inp.temp_lora_str = js;
  }

  const latentNode = resolveNode(wf, 'latent');
  if (latentNode) {
    latentNode.node.inputs.width = settings.width;
    latentNode.node.inputs.height = settings.height;
  }

  const samplerNode = resolveNode(wf, 'sampler');
  if (samplerNode) {
    const inp = samplerNode.node.inputs;
    inp.seed = seed;
    if (settings.steps) inp.steps = settings.steps;
    if (settings.cfg != null) inp.cfg = settings.cfg;
  }

  // 加载器：原生 UNETLoader 与 MOSS 专用加载器都吃 unet_name 这个名字
  const unetNode = resolveNode(wf, 'unet');
  if (unetNode && settings.model) {
    if ('unet_name' in unetNode.node.inputs) unetNode.node.inputs.unet_name = settings.model;
    else if ('ckpt_name' in unetNode.node.inputs) unetNode.node.inputs.ckpt_name = settings.model;
  }

  return wf;
}

/* ------------------------------------------------------------------ */
/* ComfyUI 客户端                                                      */
/* ------------------------------------------------------------------ */

async function comfyFetch(url, options = {}, instance = activeInstance()) {
  let res;
  try {
    res = await fetch(url, { signal: AbortSignal.timeout(90000), ...options });
  } catch (e) {
    console.error('[comfy]', e?.name || '请求失败');
    throw new Error(`连不上实例「${instance?.name || '默认'}」`);
  }
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(`实例「${instance?.name || '默认'}」返回 ${res.status}\n${text.slice(0, 400)}`);
  }
  return res;
}

async function comfySubmit(workflow, instance) {
  const res = await comfyFetch(`${instance.url}/prompt`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ prompt: workflow, client_id: CLIENT_ID }),
  }, instance);
  const data = await res.json();
  if (data?.error) throw new Error('ComfyUI 返回错误: ' + JSON.stringify(data).slice(0, 500));
  if (typeof data?.prompt_id !== 'string' || !data.prompt_id.trim()) throw Error('ComfyUI 未返回任务 ID');
  return data.prompt_id;
}

// 从 history 结果里递归找出所有图片描述
function extractImages(obj, out = []) {
  if (!obj || typeof obj !== 'object') return out;
  if (Array.isArray(obj)) {
    for (const item of obj) extractImages(item, out);
    return out;
  }
  if (typeof obj.filename === 'string' && obj.filename) {
    out.push({
      filename: obj.filename,
      subfolder: obj.subfolder || '',
      type: obj.type || 'output',
    });
  }
  for (const key of Object.keys(obj)) extractImages(obj[key], out);
  return out;
}

async function comfyWait(promptId, instance, timeoutMs = 900000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const res = await comfyFetch(`${instance.url}/history/${encodeURIComponent(promptId)}`, {}, instance);
    const hist = await res.json();
    const entry = hist[promptId];
    if (entry) {
      if (entry.status && entry.status.status_str === 'error') {
        const msg = entry.status?.messages || entry.status;
        throw new Error('生成失败: ' + JSON.stringify(msg).slice(0, 500));
      }
      const images = extractImages(entry.outputs || {});
      if (images.length) return { entry, images };
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  throw new Error(`等待 ComfyUI 超时（${Math.round(timeoutMs / 1000)} 秒）`);
}

// 老记录没存 prompt 时，去 ComfyUI 历史里反查这张图当时的正面提示词
async function fetchPromptFromHistory(comfyInfo) {
  const pid = comfyInfo?.promptId;
  if (!pid) return null;
  try {
    const res = await comfyFetch(`${comfyBase()}/history/${pid}`);
    const hist = await res.json();
    const entry = hist[pid];
    const graph = entry?.prompt?.[2];
    if (!graph) return null;
    for (const node of Object.values(graph)) {
      const t = node?.inputs?.positive;
      if (typeof t === 'string' && t.trim()) {
        // 去掉开头那串 <wlr:...>，只留正文
        return t.replace(/<wlr:[^>]+>\s*,?\s*/g, '').trim();
      }
    }
    for (const node of Object.values(graph)) {
      const t = node?.inputs?.text;
      if (typeof t === 'string' && t.trim() && !t.includes('<wlr:')) return t.trim();
    }
  } catch {
    /* 历史被清了 / ComfyUI 没开，直接当没有 */
  }
  return null;
}

async function downloadImage(img, recordId) {
  return downloadImageAs(img, recordId);
}

async function downloadImageAs(img, baseName, instance = activeInstance()) {
  const qs = new URLSearchParams({
    filename: img.filename,
    subfolder: img.subfolder || '',
    type: img.type || 'output',
  });
  const res = await comfyFetch(`${instance.url}/view?${qs}`, {}, instance);
  const buf = Buffer.from(await res.arrayBuffer());
  const ext = path.extname(img.filename) || '.png';
  // 名字里带上 ComfyUI 的原文件名：它本身唯一，就算记录 id 撞车也不会互相覆盖，
  // 出问题时还能拿这个名字直接回 ComfyUI output 里找原图。
  const stem = path.basename(img.filename, path.extname(img.filename)) || 'img';
  const name = `${baseName}_${stem}${ext}`;
  fs.mkdirSync(IMG_DIR, { recursive: true });
  const abs = path.join(IMG_DIR, name);
  // 真撞到同名（理论上不会）就再加时间戳，绝不覆盖已有文件
  const finalName = fs.existsSync(abs)
    ? `${baseName}_${stem}_${Date.now()}${ext}`
    : name;
  fs.writeFileSync(path.join(IMG_DIR, finalName), buf);
  return `/images/${finalName}`;
}

/* ------------------------------------------------------------------ */
/* 抽卡与生成                                                          */
/* ------------------------------------------------------------------ */

// 单个 LoRA 的生效权重区间：自带 weightMin/weightMax 就用它，否则跟随全局
function loraRange(l, settings) {
  const num = (v) => (v === null || v === undefined || v === '' ? null : Number(v));
  let lo = num(l?.weightMin);
  let hi = num(l?.weightMax);
  const gLo = Number(settings.weightMin);
  const gHi = Number(settings.weightMax);
  if (!Number.isFinite(lo)) lo = gLo;
  if (!Number.isFinite(hi)) hi = gHi;
  if (lo > hi) [lo, hi] = [hi, lo];
  return { min: lo, max: hi };
}

// 抽卡偏好倍率：off=均匀；score=按评分；rank=按排名；manual=用手填倍率
// mult = clamp(base, 0.1, 10) ^ strength
function biasMultiplier(name, settings, stats) {
  const mode = settings.biasMode || 'off';
  const strength = Number.isFinite(Number(settings.biasStrength)) ? Number(settings.biasStrength) : 1;
  const lora = state.loras.find((l) => l.name === name);
  let base = 1;

  if (mode === 'manual') {
    const m = Number(lora?.bias);
    base = Number.isFinite(m) && m > 0 ? m : 1;
  } else if (mode === 'score' || mode === 'rank') {
    const st = (stats || []).find((s) => s.name === name);
    if (!st || !st.n) return 1; // 没样本的保持中性，别把新 LoRA 饿死
    if (mode === 'score') {
      base = 0.5 + (Number(st.weightedAvg) / 5) * 1.5; // 评分 0~5 → 0.5~2.0
    } else {
      const ranked = (stats || [])
        .filter((s) => s.n > 0)
        .slice()
        .sort((a, b) => b.weightedAvg - a.weightedAvg || b.credit - a.credit);
      const i = ranked.findIndex((s) => s.name === name);
      const total = Math.max(ranked.length - 1, 1);
      base = i < 0 ? 1 : 2.0 - (i / total) * 1.5;
    }
  }

  const clamped = Math.min(10, Math.max(0.1, base));
  return Math.pow(clamped, strength);
}

function drawLoras(settings) {
  // 固定 LoRA：直接进结果，且从随机池里剔除，绝不重复抽到（跳过已失效文件）
  const pinned = state.loras.filter((l) => l.pinned === true && !l.missing);
  const pinnedNames = new Set(pinned.map((l) => l.name));

  const pool = state.loras.filter((l) => l.enabled !== false && !l.missing && !pinnedNames.has(l.name));

  // 只抽固定项：不加任何随机 LoRA
  if (settings.pinnedOnly) {
    return pinned.map((l) => {
      const { min, max } = loraRange(l, settings);
      return { name: l.name, weight: randFloat(min, max, 1), pinned: true };
    });
  }

  // 随机数量只算「额外」的那几个
  const n = randInt(settings.countMin, settings.countMax);
  if (!pool.length && !pinned.length) {
    throw new Error('随机池是空的，先点排行榜里的行加入，或者固定一个 LoRA');
  }

  const stats = computeStats();
  const mode = settings.biasMode || 'off';
  const take = Math.min(n, pool.length);
  const picked = take <= 0
    ? []
    : (mode === 'off'
        ? pickRandom(pool, take)
        : pickWeighted(pool, take, (l) => biasMultiplier(l.name, settings, stats)));

  const out = [];
  for (const l of pinned) {
    const { min, max } = loraRange(l, settings);
    out.push({ name: l.name, weight: randFloat(min, max, 1), pinned: true });
  }
  for (const l of picked) {
    const { min, max } = loraRange(l, settings);
    out.push({ name: l.name, weight: randFloat(min, max, 1) });
  }
  return out;
}

function formatLoraData(loras) {
  return loras
    .map((l) => `<lora:${l.name}:${Number(Number(l.weight).toFixed(1))}>`)
    .join('');
}

// 用给定 lora 组合跑一次工作流，图片存成 baseName
async function runGeneration(loras, baseName, override = {}) {
  const settings = { ...state.store.settings, ...override };
  const loraData = formatLoraData(loras);
  const seed = override.seed != null ? override.seed : randInt(1, 2 ** 48);
  const wf = buildWorkflow({
    prompt: override.prompt != null ? override.prompt : settings.prompt,
    negative: override.negative != null ? override.negative : settings.negative,
    loras,
    settings,
    seed,
  });

  const started = Date.now();
  const instance = activeInstance();
  const promptId = await comfySubmit(wf, instance);
  const { images } = await comfyWait(promptId, instance);
  const imageUrl = await downloadImageAs(images[0], baseName, instance);

  return {
    imageUrl,
    image: images[0],
    promptId,
    seed,
    elapsedMs: Date.now() - started,
    usedSettings: settings,
    instance: instance.name,
  };
}

// 在第一次 await 前同步分配，普通抽卡和重跑共用同一序号。
let lastRecordId = state.store.records.reduce((max, r) => Math.max(max, Number(r.id) || 0), 0);
function nextRecordId() {
  if (unreadable.has(RECORDS_FILE)) throw Error('记录存档异常，已停止生成');
  if (!Number.isSafeInteger(lastRecordId + 1)) throw Error('记录编号超出范围');
  return ++lastRecordId;
}

function appendRecord(record) {
  state.store.records.push(record);
  try { persistRecords(); }
  catch (err) {
    state.store.records.pop();
    throw err;
  }
}

async function generateOne() {
  const settings = state.store.settings;
  const loras = drawLoras(settings);

  // 主 lora 放最前，权重高的优先，和手工习惯一致
  loras.sort((a, b) => b.weight - a.weight);

  const nextId = nextRecordId();

  const res = await runGeneration(loras, nextId);

  const record = {
    id: nextId,
    createdAt: new Date().toISOString(),
    score: null,
    loras,
    image: res.imageUrl,
    comfy: { promptId: res.promptId, ...res.image },
    seed: res.seed,
    steps: settings.steps,
    cfg: settings.cfg,
    width: settings.width,
    height: settings.height,
    model: settings.model,
    prompt: settings.prompt || '',
    negative: settings.negative || '',
    elapsedMs: res.elapsedMs,
    // 只记实例名，方便事后知道是哪台跑的；地址一律不落记录
    instance: res.instance,
    note: '',
  };

  appendRecord(record);
  return record;
}

/* ------------------------------------------------------------------ */
/* 单 LoRA 预览图                                                       */
/* ------------------------------------------------------------------ */

function previewFileName(name) {
  const safe = String(name).replace(/[^A-Za-z0-9_.-]/g, '_');
  return `preview-${safe}-${Date.now()}`;
}

async function generatePreview(name, weight) {
  const lora = state.loras.find((l) => l.name === name);
  if (!lora) throw new Error('LoRA 不存在: ' + name);

  const w = Number.isFinite(Number(weight)) && weight !== null && weight !== undefined
    ? Number(weight)
    : 1;

  const old = state.previews[name];
  const res = await runGeneration([{ name, weight: w }], previewFileName(name));

  // 删掉旧预览文件，避免堆积
  if (old?.image?.startsWith('/images/preview-')) {
    const oldPath = path.join(IMG_DIR, path.basename(old.image));
    fs.promises.unlink(oldPath).catch(() => {});
  }

  const preview = {
    name,
    image: res.imageUrl,
    weight: w,
    seed: res.seed,
    createdAt: new Date().toISOString(),
    model: res.usedSettings.model,
    elapsedMs: res.elapsedMs,
  };

  state.previews[name] = preview;
  persistPreviews();
  return preview;
}

async function deletePreview(name) {
  const p = state.previews[name];
  if (!p) return false;
  if (p.image?.startsWith('/images/preview-')) {
    const p0 = path.join(IMG_DIR, path.basename(p.image));
    await fs.promises.unlink(p0).catch(() => {});
  }
  delete state.previews[name];
  persistPreviews();
  return true;
}

/* ------------------------------------------------------------------ */
/* 统计                                                                */
/* ------------------------------------------------------------------ */

function computeStats() {
  const acc = new Map();

  for (const r of state.store.records) {
    if (typeof r.score !== 'number') continue;
    const s = Number(r.score);
    for (const l of r.loras || []) {
      const w = Number(l.weight);
      let a = acc.get(l.name);
      if (!a) {
        a = { name: l.name, n: 0, sumW: 0, sumS: 0, sumSW: 0, best: 0 };
        acc.set(l.name, a);
      }
      a.n += 1;
      a.sumW += w;
      a.sumS += s;
      a.sumSW += s * w;
      if (s > a.best) a.best = s;
    }
  }

  const list = [...acc.values()].map((a) => ({
    name: a.name,
    n: a.n,
    credit: round(a.sumSW),
    weightedAvg: round(a.sumW > 0 ? a.sumSW / a.sumW : 0),
    plainAvg: round(a.n > 0 ? a.sumS / a.n : 0),
    best: a.best,
  }));

  list.sort((x, y) => y.weightedAvg - x.weightedAvg || y.credit - x.credit);

  // 把没有评分样本的 lora 也补进来，方便显示
  for (const l of state.loras) {
    if (!list.find((x) => x.name === l.name)) {
      list.push({
        name: l.name,
        n: 0,
        credit: 0,
        weightedAvg: 0,
        plainAvg: 0,
        best: 0,
      });
    }
  }

  return list;
}

/* ------------------------------------------------------------------ */
/* 组合统计（从 records 派生，不落盘）                                  */
/* ------------------------------------------------------------------ */

// 稳定 key：组合内名字排序后拼接，存的时候不依赖顺序
function comboKey(names) {
  return names.slice().sort().join(' || ');
}

// 从全部记录里按 size 枚举组合，算出 n / 总分 / 最高分 / 收缩均分
// 只统计该组合所有成员都出现在记录里的那些记录
function computeCombos(size = 3, minN = 1) {
  const acc = new Map();
  const records = Array.isArray(state.store.records) ? state.store.records : [];

  // 全局均分做收缩基准，避免一条 5 分就冲榜
  let gSum = 0;
  let gN = 0;
  for (const r of records) {
    if (typeof r.score !== 'number') continue;
    gSum += Number(r.score);
    gN += 1;
  }
  const globalAvg = gN ? gSum / gN : 3;
  const LAMBDA = 2; // 收缩强度：样本越少越往全局均分靠

  for (const r of records) {
    if (typeof r.score !== 'number') continue;
    const names = [...new Set((r.loras || []).map((l) => l.name).filter(Boolean))];
    if (names.length < size) continue;
    const score = Number(r.score);

    // 组合枚举（C(n, size)），n 最多十几个，直接递归
    const picked = [];
    const walk = (start) => {
      if (picked.length === size) {
        const key = comboKey(picked);
        let a = acc.get(key);
        if (!a) {
          a = { key, names: picked.slice().sort(), n: 0, sum: 0, best: 0 };
          acc.set(key, a);
        }
        a.n += 1;
        a.sum += score;
        if (score > a.best) a.best = score;
        return;
      }
      for (let i = start; i < names.length; i += 1) {
        picked.push(names[i]);
        walk(i + 1);
        picked.pop();
      }
    };
    walk(0);
  }

  const list = [];
  for (const a of acc.values()) {
    if (a.n < minN) continue;
    const plainAvg = a.sum / a.n;
    const shrunk = (a.sum + LAMBDA * globalAvg) / (a.n + LAMBDA);
    list.push({
      key: a.key,
      names: a.names,
      size,
      n: a.n,
      plainAvg: round(plainAvg),
      shrunk: round(shrunk),
      best: a.best,
      credit: round(a.sum),
    });
  }

  list.sort((x, y) => y.shrunk - x.shrunk || y.credit - x.credit);
  return { list, globalAvg: round(globalAvg), total: gN };
}

/* ------------------------------------------------------------------ */
/* LoRA 池同步                                                         */
/* ------------------------------------------------------------------ */

// 读某个实例上可用的底模（UNET / diffusion_models）清单
async function fetchInstanceModels(base) {
  // MOSS 用自己的加载器节点，普通 ComfyUI 用 UNETLoader；两个都试一遍
  const loaders = [
    { cls: 'MOSSImageUNETLoader', key: 'unet_name' },
    { cls: 'UNETLoader', key: 'unet_name' },
    { cls: 'CheckpointLoaderSimple', key: 'ckpt_name' },
  ];
  for (const { cls, key } of loaders) {
    try {
      const r = await fetch(`${base}/object_info/${cls}`, { signal: AbortSignal.timeout(8000) });
      if (!r.ok) continue;
      const data = await r.json();
      const spec = data?.[cls]?.input?.required?.[key];
      // 新版 ComfyUI 是 ["COMBO", { options: [...] }]，老版是 [[...], {...}]
      let options = [];
      if (Array.isArray(spec) && Array.isArray(spec[0])) options = spec[0];
      else if (Array.isArray(spec) && Array.isArray(spec[1]?.options)) options = spec[1].options;
      if (Array.isArray(options) && options.length) {
        return { loader: cls, models: options.map(String) };
      }
    } catch {
      /* 换下一个加载器 */
    }
  }
  return { loader: '', models: [] };
}

function filterAndDedupeLoras(raw) {
  // 只保留前缀匹配的（默认只留 moss\ 下的，避免混入 sdxl 等不兼容 lora）
  const prefix = String(state.store.settings.loraPrefix || '').toLowerCase();
  const filtered = raw.filter((file) => {
    if (!prefix) return true;
    const normalized = String(file).replace(/\//g, '\\').toLowerCase();
    const base = normalized.split('\\').pop();
    return base.startsWith(prefix) || normalized.includes(prefix);
  });

  const byName = new Map();
  const rank = (f) => {
    const low = f.toLowerCase();
    if (low.startsWith('d_lora\\')) return 0;
    if (!low.includes('\\')) return 1;
    return 2;
  };
  for (const file of filtered) {
    if (FIXED_RE.test(String(file))) continue;
    const normalized = String(file).replace(/\//g, '\\');
    const base = normalized.split('\\').pop().replace(/\.safetensors$/i, '');
    const prev = byName.get(base);
    if (!prev || rank(normalized) < rank(prev.file)) {
      byName.set(base, { file: normalized, name: base });
    }
  }
  return [...byName.values()];
}

function scanLocalLoraFiles() {
  if (!LOCAL_LORA_DIR || !fs.existsSync(LOCAL_LORA_DIR)) {
    throw new Error('找不到本地 LoRA 目录: ' + LOCAL_LORA_DIR);
  }
  const out = [];
  const seenDirs = new Set();
  const walk = (dir, depth = 0) => {
    if (depth > 8) return;
    let real = dir;
    try { real = fs.realpathSync(dir).toLowerCase(); } catch {}
    if (seenDirs.has(real)) return;
    seenDirs.add(real);
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (e.name.startsWith('.') || e.name.toLowerCase() === '_trash') continue;
      const full = path.join(dir, e.name);
      let isDir = e.isDirectory();
      if (e.isSymbolicLink()) {
        try { isDir = fs.statSync(full).isDirectory(); } catch { continue; }
      }
      if (isDir) walk(full, depth + 1);
      else if (/\.safetensors$/i.test(e.name)) {
        out.push(path.relative(LOCAL_LORA_DIR, full).replace(/\//g, '\\'));
      }
    }
  };
  walk(LOCAL_LORA_DIR, 0);
  return out;
}

async function fetchMenuLoras() {
  const menuBase = (process.env.LORA_MENU_BASE || 'http://127.0.0.1:5179').replace(/\/$/, '');
  const res = await fetch(`${menuBase}/api/items`, { signal: AbortSignal.timeout(5000) });
  if (!res.ok) throw new Error('lora-menu API ' + res.status);
  const data = await res.json();
  const items = Array.isArray(data) ? data : (Array.isArray(data.items) ? data.items : []);
  if (!items.length) throw new Error('lora-menu items empty');

  const prefix = String(state.store.settings.loraPrefix || '').trim().toLowerCase();
  const filtered = items.filter((it) => {
    if (!it || !it.loader) return false;
    const cat = String(it.cat || '').trim().toLowerCase();
    if (cat.startsWith('加速器')) return false;
    if (!prefix) return true;
    const tail = cat.split('·').pop().trim();
    // 优先严格按 LoRA 界面的分类尾段（如 风格·moss / 角色·moss）匹配；若分类未带底座后缀再回退文件名
    if (tail === 'moss' || tail === 'krea2' || tail === 'anima') return tail === prefix;
    return String(it.stem || it.loader).toLowerCase().includes(prefix);
  });

  const byName = new Map();
  const rank = (f) => {
    const low = f.toLowerCase();
    if (low.startsWith('d_lora\\')) return 0;
    if (!low.includes('\\')) return 1;
    return 2;
  };
  for (const it of filtered) {
    const loader = String(it.loader).replace(/\//g, '\\');
    if (FIXED_RE.test(loader)) continue;
    const name = String(it.stem || loader.split('\\').pop().replace(/\.safetensors$/i, ''));
    const prev = byName.get(name);
    const entry = { file: loader, name, menuId: it.id || '', menuThumb: it.thumb || '' };
    if (!prev || (!prev.menuThumb && entry.menuThumb) || (!!prev.menuThumb === !!entry.menuThumb && rank(loader) < rank(prev.file))) {
      byName.set(name, entry);
    }
  }
  return [...byName.values()];
}

async function fetchComfyLoras() {
  const baseUrl = comfyBase();
  const isLocal = /^https?:\/\/(?:127\.0\.0\.1|localhost|\[\:\:1\])(?::\d+)?(?:\/|$)/i.test(baseUrl);
  // 本地实例优先同步「LoRA 界面」（5179/api/items），保持分类与预览图完全一致
  if (isLocal) {
    try {
      const list = await fetchMenuLoras();
      if (list.length) return { list, source: 'menu' };
    } catch (e) {
      console.warn('[sync] 无法从 LoRA 界面读取，回退 ComfyUI / 本地目录:', e?.message || e);
    }
  }
  try {
    const res = await comfyFetch(`${baseUrl}/object_info/LoraLoader`);
    const info = await res.json();
    const raw = info?.LoraLoader?.input?.required?.lora_name?.[0];
    if (!Array.isArray(raw)) throw new Error('无法从 ComfyUI 读取 LoRA 列表');
    return { list: filterAndDedupeLoras(raw), source: 'comfy' };
  } catch (err) {
    if (!isLocal) throw err;
    console.warn('[sync] ComfyUI 未开启，改从本地 LoRA 目录直接扫描:', LOCAL_LORA_DIR);
    return { list: filterAndDedupeLoras(scanLocalLoraFiles()), source: 'local' };
  }
}

const LOCAL_LORA_DIR = process.env.ROULETTE_LORA_DIR || '';

function syncLocalPreviews(loras) {
  if (!LOCAL_LORA_DIR || !fs.existsSync(LOCAL_LORA_DIR)) return 0;
  const exts = ['.preview.png', '.preview.jpg', '.preview.jpeg', '.preview.webp', '.png', '.jpg', '.jpeg', '.webp'];
  const allImgs = [];
  const byStem = new Map();
  const walk = (dir) => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      const full = path.join(dir, e.name);
      if (e.isDirectory()) walk(full);
      else if (/\.(png|jpe?g|webp)$/i.test(e.name)) {
        allImgs.push(full);
        let stem = e.name.replace(/\.(png|jpe?g|webp)$/i, '').replace(/\.(preview|thumb)$/i, '').toLowerCase();
        if (!byStem.has(stem)) byStem.set(stem, full);
      }
    }
  };
  let walked = false;
  let copied = 0;
  fs.mkdirSync(IMG_DIR, { recursive: true });
  for (const l of loras) {
    if (!l || !l.name) continue;
    const curPrev = state.previews[l.name];
    // 已有预览图且并非来自外部菜单更新时保留；无图时优先用 lora-menu 的 thumb
    if (curPrev?.image && curPrev.model !== 'synced-from-lora-menu') continue;
    if (curPrev?.image && !l.menuThumb) continue;
    let found = '';
    if (l.menuThumb && fs.existsSync(l.menuThumb)) {
      found = l.menuThumb;
    } else if (!curPrev?.image) {
      const rel = String(l.file || `${l.name}.safetensors`).replace(/\//g, path.sep);
      const baseNoExt = path.join(LOCAL_LORA_DIR, rel).replace(/\.safetensors$/i, '');
      for (const suf of exts) {
        if (fs.existsSync(baseNoExt + suf)) { found = baseNoExt + suf; break; }
      }
      if (!found) {
        if (!walked) { walk(LOCAL_LORA_DIR); walked = true; }
        found = byStem.get(l.name.toLowerCase()) || '';
      }
    }
    if (!found) continue;
    let ext = path.extname(found).toLowerCase();
    if (ext === '.jpeg') ext = '.jpg';
    const safe = String(l.name).replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 40);
    const hash = crypto.createHash('md5').update(l.name).digest('hex').slice(0, 8);
    const isMenu = !!(l.menuThumb && found === l.menuThumb);
    const dstName = `${isMenu ? 'preview-menu' : 'preview-sync'}-${safe}-${hash}${ext}`;
    const dstPath = path.join(IMG_DIR, dstName);
    try {
      // 如果已经是同一张图（mtime/size 相同），跳过重复拷贝
      if (isMenu && curPrev?.image === `/images/${dstName}` && fs.existsSync(dstPath)) {
        const s1 = fs.statSync(found), s2 = fs.statSync(dstPath);
        if (s1.size === s2.size && Math.abs(s1.mtimeMs - s2.mtimeMs) < 2000) continue;
      }
      fs.copyFileSync(found, dstPath);
      state.previews[l.name] = {
        name: l.name,
        image: `/images/${dstName}`,
        weight: 1,
        seed: 0,
        createdAt: new Date().toISOString(),
        model: isMenu ? 'synced-from-lora-menu' : 'synced-from-lora-dir',
        elapsedMs: 0,
      };
      copied++;
    } catch {}
  }
  if (copied > 0) persistPreviews();
  return copied;
}

async function syncLoras() {
  const { list: remote, source } = await fetchComfyLoras();
  const existing = new Map(state.loras.map((l) => [l.name, l]));
  const merged = remote.map((r) => {
    const prev = existing.get(r.name);
    const item = {
      name: r.name,
      file: r.file,
      enabled: prev ? prev.enabled !== false : true,
      addedAt: prev?.addedAt || new Date().toISOString(),
    };
    if (r.menuThumb) item.menuThumb = r.menuThumb;
    // 手调的权重区间不能被同步冲掉
    if (prev && prev.weightMin !== undefined && prev.weightMin !== null) item.weightMin = prev.weightMin;
    if (prev && prev.weightMax !== undefined && prev.weightMax !== null) item.weightMax = prev.weightMax;
    // 手填的偏好倍率同样不能被同步冲掉
    if (prev && prev.bias !== undefined && prev.bias !== null) item.bias = prev.bias;
    // 固定标记也要跟住，别被同步清掉
    if (prev && prev.pinned === true) item.pinned = true;
    return item;
  });
  // 仅保留远端已删除但本地还有评分的条目（并标记 missing + 禁用）
  const ratedNames = new Set();
  for (const r of state.store.records || []) {
    if (typeof r.score !== 'number') continue;
    for (const rl of r.loras || []) if (rl?.name) ratedNames.add(rl.name);
  }
  for (const l of state.loras) {
    if (FIXED_RE.test(String(l.name || '')) || FIXED_RE.test(String(l.file || ''))) continue;
    if (!merged.find((m) => m.name === l.name)) {
      if (ratedNames.has(l.name)) merged.push({ ...l, missing: true, enabled: false });
    }
  }
  state.loras = merged.map(({ menuThumb, ...rest }) => rest);
  persistLoras();
  let previewsSynced = 0;
  try { previewsSynced = syncLocalPreviews(merged); } catch {}
  return { list: state.loras, source, previewsSynced };
}

/* ------------------------------------------------------------------ */
/* HTTP                                                                */
/* ------------------------------------------------------------------ */

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

function sendJSON(res, code, data) {
  const body = JSON.stringify(data);
  res.writeHead(code, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
  });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (c) => {
      size += c.length;
      if (size > 20 * 1024 * 1024) {
        reject(new Error('请求体过大'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => {
      const text = Buffer.concat(chunks).toString('utf8');
      if (!text) return resolve({});
      try {
        resolve(requestObject(text));
      } catch (e) {
        reject(Object.assign(new Error('需要有效的 JSON 对象'), { status: 400 }));
      }
    });
    req.on('aborted', () => reject(new Error('请求中断')));
    req.on('error', reject);
  });
}

function serveStatic(req, res, urlPath) {
  const image = urlPath.startsWith('/images/');
  const name = decodeURIComponent(urlPath === '/' ? 'index.html' : urlPath.slice(image ? 8 : 1));
  let resolved;
  try {
    resolved = childPath(image ? IMG_DIR : PUB_DIR, name);
  } catch {
    res.writeHead(403).end('forbidden');
    return;
  }
  if (!fs.statSync(resolved, { throwIfNoEntry: false })?.isFile()) {
    res.writeHead(404).end('not found');
    return;
  }

  fs.readFile(resolved, (err, data) => {
    if (err) {
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
      res.end('not found');
      return;
    }
    res.writeHead(200, {
      'content-type': MIME[path.extname(resolved).toLowerCase()] || 'application/octet-stream',
      'cache-control': urlPath.startsWith('/images/') ? 'private, no-store' : 'no-cache',
    });
    res.end(data);
  });
}

async function handleApi(req, res, urlPath, query) {
  const method = req.method;
  const store = urlPath.startsWith('/api/loras/') ? LORAS_FILE :
    urlPath.startsWith('/api/previews/') ? PREVIEWS_FILE :
    urlPath.startsWith('/api/instances/') ? INSTANCES_FILE :
    urlPath.startsWith('/api/records/') ? RECORDS_FILE : null;
  if (method !== 'GET' && unreadable.has(store) && !['/api/instances/test', '/api/instances/probe'].includes(urlPath)) {
    return sendJSON(res, 503, { error: path.basename(store) + ' 读取失败，已暂停修改' });
  }

  // 全量状态
  if (urlPath === '/api/state' && method === 'GET') {
    return sendJSON(res, 200, {
      settings: state.store.settings,
      loras: state.loras,
      records: state.store.records,
      previews: state.previews,
      stats: computeStats(),
      combos: (() => {
        // 首屏只带 top 组合，别把整张表塞进 state（之前把 payload 撑到 300KB+）
        const { list, globalAvg, total } = computeCombos(3, 1);
        return { globalAvg, scoredRecords: total, groups: list.length, top: list.slice(0, 30) };
      })(),
      comfy: publicInstance(activeInstance()),
      instances: state.instances.list.map(publicInstance),
      activeInstance: state.instances.active,
    });
  }

  // 组合排行：默认三件套，可带 ?size=2|3|4&minN=1&limit=30
  if (urlPath === '/api/combos' && method === 'GET') {
    const size = Math.min(6, Math.max(2, Number(query.get('size') || 3)));
    const minN = Math.max(1, Number(query.get('minN') || 1));
    const limit = Math.min(500, Math.max(1, Number(query.get('limit') || 100)));
    const { list, globalAvg, total } = computeCombos(size, minN);
    return sendJSON(res, 200, {
      size,
      minN,
      globalAvg,
      scoredRecords: total,
      groups: list.length,
      combos: list.slice(0, limit),
    });
  }

  // 把某条出图记录的 LoRA 串保存到 lora-menu 画风预设库（5179），并顺手复制封面图
  if (urlPath === '/api/save-preset' && method === 'POST') {
    const body = await readBody(req);
    const name = String(body.name || '').trim();
    if (!name) return sendJSON(res, 400, { error: '请输入预设名称' });
    if (/[\\/:*?"<>|&]/.test(name)) return sendJSON(res, 400, { error: '名称不能包含 \\ / : * ? " < > | &' });

    const rec = body.recordId != null
      ? state.store.records.find((r) => String(r.id) === String(body.recordId))
      : null;
    const rawLoras = Array.isArray(body.loras) && body.loras.length
      ? body.loras
      : (rec?.loras || []);
    if (!rawLoras.length) return sendJSON(res, 400, { error: '这张图没有可保存的 LoRA 串' });

    const loraByName = new Map(state.loras.map((l) => [l.name, l]));
    const chain = rawLoras
      .filter((l) => l && (l.loader || l.name))
      .map((l) => {
        const meta = l.name ? loraByName.get(l.name) : null;
        const loader = String(l.loader || meta?.file || `${l.name}.safetensors`).replace(/\//g, '\\');
        const w = Number(l.weight);
        return { loader, weight: Number.isFinite(w) ? Math.max(0, Math.min(2, Number(w.toFixed(2)))) : 1.0 };
      });
    if (!chain.length) return sendJSON(res, 400, { error: 'LoRA 列表为空' });

    const desc = String(body.desc != null ? body.desc : (rec ? `来自 LoRA 轮盘 #${rec.id}` : '来自 LoRA 轮盘')).trim();
    const menuBase = (process.env.LORA_MENU_BASE || 'http://127.0.0.1:5179').replace(/\/$/, '');
    const resp = await fetch(`${menuBase}/api/presets`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ op: 'save', name, desc, chain }),
      signal: AbortSignal.timeout(8000),
    });
    const out = await resp.json().catch(() => ({}));
    if (!resp.ok || !out.ok) {
      return sendJSON(res, resp.status >= 400 && resp.status < 500 ? resp.status : 502, {
        error: out.error || `保存预设失败（${resp.status}）`,
      });
    }

    // 顺手把这张出图复制到预设预览图目录作为封面
    let coverCopied = false;
    try {
      if (rec?.image && rec.image.startsWith('/images/')) {
        const srcPath = childPath(IMG_DIR, path.basename(rec.image));
        if (fs.existsSync(srcPath)) {
          const infoRes = await fetch(`${menuBase}/api/presets`, { signal: AbortSignal.timeout(5000) });
          const info = await infoRes.json().catch(() => ({}));
          const root = info.galleryRoot || '';
          if (root) {
            const safeDirName = name.replace(/[\\/:*?"<>|]/g, '_').trim();
            const targetDir = childPath(root, safeDirName);
            fs.mkdirSync(targetDir, { recursive: true });
            const ext = path.extname(srcPath) || '.png';
            const dstFile = `${out.id || 'roulette'}_${Date.now()}${ext}`;
            fs.copyFileSync(srcPath, childPath(targetDir, dstFile), fs.constants.COPYFILE_EXCL);
            coverCopied = true;
          }
        }
      }
    } catch {}

    return sendJSON(res, 200, { ok: true, id: out.id, name: out.name, count: out.count, replaced: !!out.replaced, coverCopied });
  }

  // 单 LoRA 预览图：生成 / 删除
  const previewMatch = urlPath.match(/^\/api\/previews\/(.+)$/);
  if (previewMatch) {
    const name = decodeURIComponent(previewMatch[1]);
    if (method === 'POST') {
      const body = await readBody(req);
      const preview = await generatePreview(name, body.weight);
      return sendJSON(res, 200, { preview });
    }
    if (method === 'DELETE') {
      const ok = await deletePreview(name);
      return sendJSON(res, 200, { deleted: ok });
    }
  }

  // 保存设置
  if (urlPath === '/api/settings' && method === 'POST') {
    const body = await readBody(req);
    for (const key of ['prompt', 'negative']) {
      if (Object.hasOwn(body, key) && typeof body[key] !== 'string') return sendJSON(res, 400, { error: '提示词必须是文本' });
    }
    for (const key of ['width', 'height']) {
      if (!Object.hasOwn(body, key)) continue;
      const n = Number(body[key]);
      if (!Number.isInteger(n) || n < 64 || n > 4096) return sendJSON(res, 400, { error: '宽高应为 64 到 4096 的整数' });
      body[key] = n;
    }
    const settings = { ...state.store.settings, ...body };
    writeJSON(RECORDS_FILE, { ...state.store, settings });
    state.store.settings = settings;
    return sendJSON(res, 200, { settings: state.store.settings });
  }

  // ComfyUI 健康检查（只看当前实例）
  if (urlPath === '/api/health' && method === 'GET') {
    const inst = activeInstance();
    try {
      const r = await fetch(`${inst.url}/system_stats`, { signal: AbortSignal.timeout(5000) });
      return sendJSON(res, 200, { ok: r.ok, instance: publicInstance(inst) });
    } catch (e) {
      return sendJSON(res, 200, {
        ok: false,
        instance: publicInstance(inst),
        error: `连不上「${inst.name}」`,
      });
    }
  }

  // 当前实例上可用的底模清单（给设置面板的底模下拉用）
  if (urlPath === '/api/models' && method === 'GET') {
    const inst = activeInstance();
    try {
      const { loader, models } = await fetchInstanceModels(inst.url);
      const cur = String(state.store.settings.model || '').trim();
      return sendJSON(res, 200, {
        instance: publicInstance(inst),
        loader,
        models,
        current: cur,
        currentOk: cur ? models.includes(cur) : null,
      });
    } catch (e) {
      return sendJSON(res, 200, {
        instance: publicInstance(inst),
        loader: '',
        models: [],
        error: `查不到「${inst.name}」的底模清单`,
      });
    }
  }

  // 完整实例清单（带地址）：只给「实例设置」弹窗编辑用
  if (urlPath === '/api/instances/edit' && method === 'GET') {
    return sendJSON(res, 200, {
      instances: state.instances.list.map((it) => ({
        id: it.id,
        name: it.name,
        url: it.url,
        workflow: it.workflow || '',
      })),
      active: state.instances.active,
    });
  }

  // 整份保存实例表（增删改都在这里提交）
  if (urlPath === '/api/instances/replace' && method === 'POST') {
    const body = await readBody(req);
    const raw = Array.isArray(body?.list) ? body.list : [];
    const list = [];
    const seen = new Set();
    for (let i = 0; i < raw.length; i += 1) {
      const name = String(raw[i]?.name || '').trim();
      const url = String(raw[i]?.url || '').trim().replace(/\/+$/, '');
      if (!name && !url) continue; // 空行直接跳过，不算错
      if (!validInstanceUrl(url)) {
        return sendJSON(res, 400, {
          error: `第 ${i + 1} 条请填写有效的 HTTP(S) 实例地址，不含凭据、查询串或片段`,
        });
      }
      let id = String(raw[i]?.id || '').trim();
      if (!id) {
        id = `inst${list.length + 1}`;
        while (seen.has(id)) id += '_';
      }
      let uniq = id;
      let n = 2;
      while (seen.has(uniq)) uniq = `${id}_${n++}`;
      seen.add(uniq);
      list.push({
        id: uniq,
        name: (name === url ? '' : name) || `实例${i + 1}`,
        url,
        workflow: String(raw[i]?.workflow || '').trim(),
      });
    }
    if (!list.length) return sendJSON(res, 400, { error: '至少要留一个实例' });
    const keep = list.some((it) => it.id === state.instances.active)
      ? state.instances.active
      : list[0].id;
    persistInstances({ list, active: keep });
    return sendJSON(res, 200, {
      instances: list.map(publicInstance),
      active: keep,
    });
  }

  // 实例清单（不带地址）
  if (urlPath === '/api/instances' && method === 'GET') {
    return sendJSON(res, 200, {
      instances: state.instances.list.map(publicInstance),
      active: state.instances.active,
    });
  }

  // 切换实例：{ id }
  if (urlPath === '/api/instances/active' && method === 'POST') {
    const body = await readBody(req);
    const id = String(body.id || '');
    if (!state.instances.list.some((it) => it.id === id)) {
      return sendJSON(res, 404, { error: `没有这个实例：${id}` });
    }
    persistInstances({ ...state.instances, active: id });
    return sendJSON(res, 200, {
      active: id,
      instance: publicInstance(activeInstance()),
    });
  }

  // 探一条临时地址（还没保存的，编辑弹窗里点「测」用）
  if (urlPath === '/api/instances/test' && method === 'POST') {
    const body = await readBody(req);
    const url = String(body?.url || '').trim().replace(/\/+$/, '');
    if (!validInstanceUrl(url)) {
      return sendJSON(res, 400, { error: '请填写有效的 HTTP(S) 实例地址，不含凭据、查询串或片段' });
    }
    const started = Date.now();
    try {
      const r = await fetch(`${url}/system_stats`, { signal: AbortSignal.timeout(6000) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const info = await r.json().catch(() => ({}));
      const { loader, models } = await fetchInstanceModels(url);
      return sendJSON(res, 200, {
        ok: true,
        ms: Date.now() - started,
        version: info?.system?.comfyui_version || '',
        vram: info?.devices?.[0]?.vram_total || 0,
        loader,
        models,
      });
    } catch (e) {
      const msg = /abort/i.test(String(e?.name || e)) ? '超时（6 秒）' : String(e.message || e);
      return sendJSON(res, 200, { ok: false, error: msg });
    }
  }

  // 逐个探活：并发跑，免得一条挂掉的地址拖住整轮
  if (urlPath === '/api/instances/probe' && method === 'POST') {
    const body = await readBody(req);
    const timeout = Math.max(1000, Math.min(Number(body?.timeout) || 4000, 30000));
    const ids = Array.isArray(body?.ids) && body.ids.length
      ? state.instances.list.filter((it) => body.ids.map(String).includes(it.id))
      : state.instances.list;
    const rows = await Promise.all(
      ids.map(async (it) => {
        const started = Date.now();
        try {
          const r = await fetch(`${it.url}/system_stats`, {
            signal: AbortSignal.timeout(timeout),
          });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          const info = await r.json().catch(() => ({}));
          // 顺手把底模清单也查了：同一个实例，多探一次 object_info 很快
          const { loader, models } = await fetchInstanceModels(it.url);
          const want = String(state.store.settings.model || '').trim();
          return {
            id: it.id,
            name: it.name,
            ok: true,
            ms: Date.now() - started,
            version: info?.system?.comfyui_version || '',
            vram: info?.devices?.[0]?.vram_total || 0,
            loader,
            models,
            // 当前设置的底模在这台上有没有
            modelOk: want ? models.includes(want) : null,
          };
        } catch (e) {
          const msg = /abort/i.test(String(e?.name || e)) ? `超时（${timeout / 1000} 秒）` : String(e.message || e);
          return { id: it.id, name: it.name, ok: false, error: msg };
        }
      })
    );
    return sendJSON(res, 200, { items: rows, active: state.instances.active });
  }

  // 同步 LoRA 列表
  if (urlPath === '/api/loras/sync' && method === 'POST') {
    const { list, source, previewsSynced } = await syncLoras();
    return sendJSON(res, 200, { loras: list, source, previewsSynced });
  }

  // 启用/禁用单个 lora
  if (urlPath === '/api/loras/toggle' && method === 'POST') {
    const body = await readBody(req);
    const item = state.loras.find((l) => l.name === body.name);
    if (!item) return sendJSON(res, 404, { error: 'lora 不存在' });
    item.enabled = !!body.enabled;
    persistLoras();
    return sendJSON(res, 200, { lora: item });
  }

  // 固定 / 取消固定单个 lora（固定项必进结果，且不在随机池里）
  if (urlPath === '/api/loras/pin' && method === 'POST') {
    const body = await readBody(req);
    const item = state.loras.find((l) => l.name === body.name);
    if (!item) return sendJSON(res, 404, { error: 'lora 不存在' });
    if (body.pinned) item.pinned = true;
    else delete item.pinned;
    persistLoras();
    return sendJSON(res, 200, { lora: item, pinned: state.loras.filter((l) => l.pinned).map((l) => l.name) });
  }

  // 一键固定整个组合（可带每个的权重），并可选是否清掉其它固定项
  if (urlPath === '/api/loras/pin-combo' && method === 'POST') {
    const body = await readBody(req);
    const names = Array.isArray(body.names) ? body.names.filter(Boolean) : [];
    if (!names.length) return sendJSON(res, 400, { error: '组合为空' });
    // 只写 pinned 标记，绝不动 weightMin/weightMax：
    // 固定后每个 LoRA 仍按自己保存的权重区间随机，避免固定一次就把区间钉成定值
    if (body.replace) for (const l of state.loras) delete l.pinned;

    const missing = [];
    for (const name of names) {
      const item = state.loras.find((l) => l.name === name);
      if (!item) { missing.push(name); continue; }
      item.pinned = true;
    }
    persistLoras();
    return sendJSON(res, 200, {
      loras: state.loras,
      pinned: state.loras.filter((l) => l.pinned).map((l) => l.name),
      missing,
    });
  }

  // 一键清空所有固定项
  if (urlPath === '/api/loras/pin-clear' && method === 'POST') {
    for (const l of state.loras) delete l.pinned;
    persistLoras();
    return sendJSON(res, 200, { pinned: [] });
  }

  // 设置单个 lora 的权重区间（范围随机抽卡用）
  if (urlPath === '/api/loras/range' && method === 'POST') {
    const body = await readBody(req);
    const item = state.loras.find((l) => l.name === body.name);
    if (!item) return sendJSON(res, 404, { error: 'lora 不存在' });
    const num = (v) => (v === null || v === undefined || v === '' ? null : Number(v));
    let lo = num(body.weightMin);
    let hi = num(body.weightMax);
    const clamp = (v) => Math.min(2, Math.max(0, Math.round(v * 100) / 100));
    if (lo !== null) lo = clamp(Number.isFinite(lo) ? lo : 0);
    if (hi !== null) hi = clamp(Number.isFinite(hi) ? hi : 1);
    if (lo !== null && hi !== null && lo > hi) [lo, hi] = [hi, lo];
    if (lo === null) delete item.weightMin;
    else item.weightMin = lo;
    if (hi === null) delete item.weightMax;
    else item.weightMax = hi;
    persistLoras();
    return sendJSON(res, 200, { lora: item });
  }

  // 设置单个 lora 的手动偏好倍率（手动模式下生效）
  if (urlPath === '/api/loras/bias' && method === 'POST') {
    const body = await readBody(req);
    const item = state.loras.find((l) => l.name === body.name);
    if (!item) return sendJSON(res, 404, { error: 'lora 不存在' });
    const v = body.bias === null || body.bias === undefined || body.bias === '' ? null : Number(body.bias);
    if (v === null || !Number.isFinite(v)) {
      delete item.bias;
    } else {
      item.bias = Math.min(10, Math.max(0.1, Math.round(v * 100) / 100));
    }
    persistLoras();
    return sendJSON(res, 200, { lora: item });
  }

  // 清空所有 lora 的自定义区间
  if (urlPath === '/api/loras/range-reset' && method === 'POST') {
    for (const l of state.loras) {
      delete l.weightMin;
      delete l.weightMax;
    }
    persistLoras();
    return sendJSON(res, 200, { loras: state.loras });
  }

  // 批量设置启用状态
  if (urlPath === '/api/loras/enable-all' && method === 'POST') {
    const body = await readBody(req);
    for (const l of state.loras) l.enabled = !!body.enabled;
    persistLoras();
    return sendJSON(res, 200, { loras: state.loras });
  }

  // 只允许评分前 N 名进入池子
  if (urlPath === '/api/loras/enable-top' && method === 'POST') {
    const body = await readBody(req);
    const limit = Number(body.limit) || 0;
    const stats = computeStats();
    const allowed = new Set(stats.slice(0, limit).map((s) => s.name));
    for (const l of state.loras) l.enabled = allowed.has(l.name);
    persistLoras();
    return sendJSON(res, 200, { loras: state.loras });
  }

  // 生成
  if (urlPath === '/api/generate' && method === 'POST') {
    const body = await readBody(req);
    const count = Math.max(1, Math.min(20, Number(body.count) || 1));
    const created = [];
    const errors = [];

    // 串行，避免同时打爆 ComfyUI 队列
    for (let i = 0; i < count; i++) {
      try {
        created.push(await generateOne());
      } catch (e) {
        errors.push(String(e.message || e));
        break;
      }
    }

    return sendJSON(res, 200, { created, errors, stats: computeStats() });
  }

  // 预览抽卡（不生成图）
  if (urlPath === '/api/draw' && method === 'POST') {
    const loras = drawLoras(state.store.settings).sort((a, b) => b.weight - a.weight);
    return sendJSON(res, 200, { loras, loraData: formatLoraData(loras) });
  }

  // 取这张图的正面提示词（记录没存就去 ComfyUI 历史反查）
  const promptMatch = urlPath.match(/^\/api\/records\/(\d+)\/prompt$/);
  if (promptMatch && method === 'GET') {
    const id = Number(promptMatch[1]);
    const rec = state.store.records.find((r) => r.id === id);
    if (!rec) return sendJSON(res, 404, { error: '记录不存在' });
    let prompt = rec.prompt || '';
    let from = 'record';
    if (!prompt) {
      prompt = (await fetchPromptFromHistory(rec.comfy)) || '';
      from = 'history';
    }
    return sendJSON(res, 200, {
      id,
      prompt,
      negative: rec.negative || '',
      from: prompt ? from : 'none',
    });
  }

  // 用同一张图的 LoRA 串和参数、换个种子再跑一张
  // body: { promptMode: 'record' | 'current' }
  //   record  = 用这张图当初的提示词（老图没存就去 ComfyUI 历史里找）
  //   current = 用现在设置里填的提示词，其余参数照旧
  const rerollMatch = urlPath.match(/^\/api\/records\/(\d+)\/reroll$/);
  if (rerollMatch && method === 'POST') {
    const id = Number(rerollMatch[1]);
    const src = state.store.records.find((r) => r.id === id);
    if (!src) return sendJSON(res, 404, { error: '记录不存在' });
    const body = await readBody(req);
    const mode = body.promptMode === 'current' ? 'current' : 'record';

    // 复用这张图的 lora 串（含权重）
    const loras = (src.loras || []).map((l) => ({ name: l.name, weight: Number(l.weight) }));
    if (!loras.length) return sendJSON(res, 400, { error: '这张图没有 LoRA 记录' });

    // 原提示词：记录里有就用，没有去 ComfyUI 历史反查
    let recPrompt = src.prompt;
    if (mode === 'record' && !recPrompt) recPrompt = await fetchPromptFromHistory(src.comfy);

    const override = {
      width: src.width || state.store.settings.width,
      height: src.height || state.store.settings.height,
      steps: src.steps || state.store.settings.steps,
      cfg: src.cfg || state.store.settings.cfg,
      model: src.model || state.store.settings.model,
      negative: src.negative != null ? src.negative : state.store.settings.negative,
    };
    if (mode === 'record') {
      if (!recPrompt) {
        return sendJSON(res, 400, {
          error: '这张图的原始提示词找不到了（ComfyUI 历史可能已清空），换用「以当前提示词生成」试试',
        });
      }
      override.prompt = recPrompt;
    } else {
      override.prompt = state.store.settings.prompt;
    }

    const nextId = nextRecordId();

    let gen;
    try {
      gen = await runGeneration(loras, nextId, override);
    } catch (e) {
      return sendJSON(res, 500, { error: String(e.message || e) });
    }

    const used = gen.usedSettings || {};
    const record = {
      id: nextId,
      createdAt: new Date().toISOString(),
      score: null,
      loras,
      image: gen.imageUrl,
      comfy: { promptId: gen.promptId, ...gen.image },
      seed: gen.seed,
      steps: used.steps,
      cfg: used.cfg,
      width: used.width,
      height: used.height,
      model: used.model,
      prompt: used.prompt || '',
      negative: used.negative || '',
      elapsedMs: gen.elapsedMs,
      note: '',
      instance: gen.instance,
    rerolledFrom: src.id,
    };

    appendRecord(record);
    return sendJSON(res, 200, { record, promptUsed: override.prompt, source: mode });
  }

  // 评分
  const scoreMatch = urlPath.match(/^\/api\/records\/(\d+)\/score$/);
  if (scoreMatch && method === 'POST') {
    const id = Number(scoreMatch[1]);
    const body = await readBody(req);
    const rec = state.store.records.find((r) => Number(r.id) === id);
    if (!rec) return sendJSON(res, 404, { error: '记录不存在' });
    const v = body.score;
    if (v === null || v === undefined || v === '') {
      rec.score = null;
      rec.scoredAt = null;
    } else {
      const num = Number(v);
      // 允许 1~5，步长 0.5
      if (!Number.isFinite(num) || num < 1 || num > 5 || Math.round(num * 2) !== num * 2) {
        return sendJSON(res, 400, { error: '分数只能是 1-5，步长 0.5（如 4 或 4.5）' });
      }
      rec.score = num;
      rec.scoredAt = new Date().toISOString();
    }
    persistRecords();
    return sendJSON(res, 200, { record: rec, stats: computeStats() });
  }

  // 收藏
  const favMatch = urlPath.match(/^\/api\/records\/(\d+)\/favorite$/);
  if (favMatch && method === 'POST') {
    const id = Number(favMatch[1]);
    const body = await readBody(req);
    const rec = state.store.records.find((r) => Number(r.id) === id);
    if (!rec) return sendJSON(res, 404, { error: '记录不存在' });
    rec.favorite = !!body.favorite;
    if (rec.favorite) rec.favoritedAt = new Date().toISOString();
    else delete rec.favoritedAt;
    persistRecords();
    return sendJSON(res, 200, { record: rec });
  }

  // 编辑记录的 lora 列表
  const loraMatch = urlPath.match(/^\/api\/records\/(\d+)\/loras$/);
  if (loraMatch && method === 'POST') {
    const id = Number(loraMatch[1]);
    const body = await readBody(req);
    const rec = state.store.records.find((r) => Number(r.id) === id);
    if (!rec) return sendJSON(res, 404, { error: '记录不存在' });
    if (!Array.isArray(body.loras)) return sendJSON(res, 400, { error: 'loras 必须是数组' });
    rec.loras = body.loras
      .filter((l) => l && typeof l.name === 'string' && l.name)
      .map((l) => ({ name: String(l.name), weight: round(Number(l.weight) || 0, 2) }));
    persistRecords();
    return sendJSON(res, 200, { record: rec, stats: computeStats() });
  }

  // 删除记录
  const delMatch = urlPath.match(/^\/api\/records\/(\d+)$/);
  if (delMatch && method === 'DELETE') {
    const id = Number(delMatch[1]);
    const idx = state.store.records.findIndex((r) => Number(r.id) === id);
    if (idx < 0) return sendJSON(res, 404, { error: '记录不存在' });
    const [rec] = state.store.records.splice(idx, 1);
    try { persistRecords(); }
    catch (err) {
      state.store.records.splice(idx, 0, rec);
      throw err;
    }
    return sendJSON(res, 200, { deleted: rec.id, stats: computeStats() });
  }

  return sendJSON(res, 404, { error: 'unknown api: ' + urlPath });
}

const server = http.createServer(async (req, res) => {
  res.on('error', () => res.destroy());
  res.setHeader('X-Content-Type-Options', 'nosniff');
  try {
    const { host, origin } = req.headers;
    const local = ['127.0.0.1', 'localhost', '[::1]'].some(h => host === h + ':' + req.socket.localPort);
    const foreign = origin ? origin !== 'http://' + host : ['cross-site', 'same-site'].includes(req.headers['sec-fetch-site']);
    if ((!local && ['127.0.0.1', 'localhost', '::1'].includes(HOST)) || foreign || !req.url.startsWith('/') || req.url.startsWith('//')) {
      return sendJSON(res, 403, { error: 'Forbidden' });
    }
    const url = new URL(req.url, 'http://localhost');
    if (url.pathname.startsWith('/api/')) {
      await handleApi(req, res, url.pathname, url.searchParams);
      return;
    }
    serveStatic(req, res, url.pathname);
  } catch (err) {
    console.error('[error]', err);
    if (!res.headersSent) {
      sendJSON(res, err instanceof URIError || err.status === 400 ? 400 : 500, { error: String(err.message || err) });
    } else {
      res.end();
    }
  }
});

server.listen(PORT, HOST, () => {
  console.log(`lora-roulette 已启动: http://${HOST}:${PORT}`);
  const cur = activeInstance();
  console.log(`ComfyUI 实例: ${state.instances.list.length} 个，当前「${cur?.name}」`);
  console.log(`LoRA 池: ${state.loras.length} 个，记录: ${state.store.records.length} 条`);
});
