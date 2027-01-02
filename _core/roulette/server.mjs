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
    if (!/^https?:\/\/[^/]/i.test(value) || !url.hostname || url.username || url.password
      || /[?#\\\x00-\x1f\x7f]/.test(value)) return false;
    const h = url.hostname.toLowerCase();
    // 阻断云厂商元数据与零地址（保留 127.0.0.1 与局域网 ComfyUI）
    if (h === '0.0.0.0' || h.startsWith('169.254.') || h === 'metadata.google.internal' || h === '::' || h === '[::]') return false;
    return true;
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

function commitLoras(nextLoras) {
  writeJSON(LORAS_FILE, nextLoras);
  state.loras = nextLoras;
}

function persistRecords() {
  writeJSON(RECORDS_FILE, state.store);
}

function commitStore(nextStore) {
  writeJSON(RECORDS_FILE, nextStore);
  state.store = nextStore;
}

function commitSettings(nextSettings) {
  const nextStore = { ...state.store, settings: nextSettings };
  writeJSON(RECORDS_FILE, nextStore);
  state.store = nextStore;
}

function persistPreviews() {
  writeJSON(PREVIEWS_FILE, state.previews);
}

function commitPreviews(nextPreviews) {
  writeJSON(PREVIEWS_FILE, nextPreviews);
  state.previews = Object.assign(Object.create(null), nextPreviews);
}

function parseStrictNumber(raw) {
  if (typeof raw === 'number') return Number.isFinite(raw) ? raw : NaN;
  if (typeof raw === 'string') {
    const t = raw.trim();
    if (!t) return NaN;
    const n = Number(t);
    return Number.isFinite(n) ? n : NaN;
  }
  return NaN;
}

const BIAS_MODES = new Set(['off', 'score', 'rank', 'manual']);

function validateSettingsPatch(patch, base = state.store.settings) {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) {
    return { ok: false, error: '设置必须是 JSON 对象', fields: {} };
  }
  const fields = {};
  const cleaned = {};
  for (const key of ['prompt', 'negative', 'model', 'loraPrefix']) {
    if (!Object.hasOwn(patch, key)) continue;
    if (typeof patch[key] !== 'string') {
      fields[key] = '必须是文本';
    } else {
      cleaned[key] = patch[key];
    }
  }
  for (const [key, label] of [['width', '宽度'], ['height', '高度']]) {
    if (!Object.hasOwn(patch, key)) continue;
    const n = parseStrictNumber(patch[key]);
    if (!Number.isInteger(n) || n < 64 || n > 4096) {
      fields[key] = `${label}应为 64 到 4096 的整数`;
    } else {
      cleaned[key] = n;
    }
  }
  if (Object.hasOwn(patch, 'steps')) {
    const n = parseStrictNumber(patch.steps);
    if (!Number.isInteger(n) || n < 1 || n > 100) fields.steps = '步数应为 1 到 100 的整数';
    else cleaned.steps = n;
  }
  if (Object.hasOwn(patch, 'cfg')) {
    const n = parseStrictNumber(patch.cfg);
    if (!Number.isFinite(n) || n < 0 || n > 20) fields.cfg = 'CFG 应为 0 到 20 之间的数值';
    else cleaned.cfg = round(n, 2);
  }
  for (const [key, label] of [['countMin', '最少数量'], ['countMax', '最多数量']]) {
    if (!Object.hasOwn(patch, key)) continue;
    const n = parseStrictNumber(patch[key]);
    if (!Number.isInteger(n) || n < 1 || n > 12) fields[key] = `${label}应为 1 到 12 的整数`;
    else cleaned[key] = n;
  }
  for (const [key, label] of [['weightMin', '最低权重'], ['weightMax', '最高权重']]) {
    if (!Object.hasOwn(patch, key)) continue;
    const n = parseStrictNumber(patch[key]);
    if (!Number.isFinite(n) || n < 0 || n > 2) fields[key] = `${label}应为 0 到 2 之间的数值`;
    else cleaned[key] = round(n, 2);
  }
  if (Object.hasOwn(patch, 'biasMode')) {
    const m = String(patch.biasMode || '');
    if (!BIAS_MODES.has(m)) fields.biasMode = '无效的加权模式';
    else cleaned.biasMode = m;
  }
  if (Object.hasOwn(patch, 'biasStrength')) {
    const n = parseStrictNumber(patch.biasStrength);
    if (!Number.isFinite(n) || n < 0 || n > 3) fields.biasStrength = '加权强度应为 0 到 3 之间的数值';
    else cleaned.biasStrength = round(n, 2);
  }
  if (Object.hasOwn(patch, 'batch')) {
    const n = parseStrictNumber(patch.batch);
    if (!Number.isInteger(n) || n < 1 || n > 20) fields.batch = '生成张数应为 1 到 20 的整数';
    else cleaned.batch = n;
  }
  if (Object.hasOwn(patch, 'pinnedOnly')) {
    if (typeof patch.pinnedOnly !== 'boolean') fields.pinnedOnly = '只跑固定项必须是布尔值';
    else cleaned.pinnedOnly = patch.pinnedOnly;
  }

  const merged = { ...base, ...cleaned };
  if (!fields.countMin && !fields.countMax && merged.countMin > merged.countMax) {
    fields.countMin = '最少数量不能大于最多数量';
    fields.countMax = '最多数量不能小于最少数量';
  }
  if (!fields.weightMin && !fields.weightMax && merged.weightMin > merged.weightMax) {
    fields.weightMin = '权重下限不能大于上限';
    fields.weightMax = '权重上限不能小于下限';
  }
  const keys = Object.keys(fields);
  if (keys.length) {
    return { ok: false, error: fields[keys[0]], fields };
  }
  return { ok: true, value: merged, cleaned };
}

function getPoolStatus(loras = state.loras) {
  const list = Array.isArray(loras) ? loras : [];
  const missing = list.filter((l) => l && l.missing);
  const pinned = list.filter((l) => l && l.pinned === true && !l.missing);
  const pinnedNames = new Set(pinned.map((l) => l.name));
  const pool = list.filter((l) => l && l.enabled !== false && !l.missing && !pinnedNames.has(l.name));
  return { pinned, pool, missing, pinnedNames };
}

function inspectWorkflowCapabilities() {
  const wf = readJSON(WF_PATH, null);
  if (!wf || typeof wf !== 'object') {
    return { negativeSupported: false, negativeReason: '无法解析当前工作流，负向提示词能力未知' };
  }
  const sampler = resolveNode(wf, 'sampler');
  const posNode = resolveNode(wf, 'positive');
  const negLink = sampler?.node?.inputs?.negative;
  if (Array.isArray(negLink) && negLink[0] != null) {
    const target = wf[String(negLink[0])];
    if (target?.class_type === 'ConditioningZeroOut') {
      return {
        negativeSupported: false,
        negativeReason: '当前工作流使用零负向（ConditioningZeroOut），填写内容仅保存，不会写入采样器',
      };
    }
    if (target && String(negLink[0]) !== posNode?.id && target.inputs && 'text' in target.inputs) {
      return { negativeSupported: true, negativeReason: '' };
    }
  }
  const negNode = resolveNode(wf, 'negative');
  if (negNode && negNode.id !== posNode?.id && negNode.node?.inputs && 'text' in negNode.node.inputs) {
    return { negativeSupported: true, negativeReason: '' };
  }
  return {
    negativeSupported: false,
    negativeReason: '当前工作流未连接独立负向文本编码节点，填写内容仅保存',
  };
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

function buildWorkflow({ prompt, negative, loras, fixedLoras = FIXED_LORAS, settings, seed }) {
  const base = readJSON(WF_PATH, null);
  if (!base) throw new Error('workflow.json 不存在或无法解析');
  const wf = JSON.parse(JSON.stringify(base));

  const full = [...(loras || []), ...(fixedLoras || [])];
  const tags = full.map((l) => `<wlr:${l.name}:${l.weight}:1:1>`).join(', ');

  const loraStack = resolveNode(wf, 'lorastack');
  const weilin = resolveNode(wf, 'weilin');
  if (loraStack) {
    const stackItems = full.map((l) => {
      const meta = state.loras.find((x) => x.name === l.name);
      const rawFile = l.file || meta?.file || `${l.name}.safetensors`;
      // 发送时保留目标实例返回的原始大小写和分隔符。
      const normFile = String(rawFile);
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
    res = await fetch(url, { signal: AbortSignal.timeout(90000), redirect: 'error', ...options });
  } catch (e) {
    console.error('[comfy]', e?.name || '请求失败');
    throw new Error(`连不上实例「${instance?.name || '默认'}」`);
  }
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    const error = new Error(`实例「${instance?.name || '默认'}」返回 ${res.status}\n${text.slice(0, 400)}`);
    error.missingLora = MISSING_LORA_ERR_RE.test(text);
    throw error;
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
  if (data?.error) throw generationError('ComfyUI 返回错误: ', data);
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

async function comfyWait(promptId, instance, timeoutMs = 900000, shouldAbort = null) {
  const started = Date.now();
  const checkAbort = () => {
    if (typeof shouldAbort === 'function' && shouldAbort()) {
      throw Object.assign(new Error('已中断当前生成任务'), { aborted: true });
    }
  };
  while (Date.now() - started < timeoutMs) {
    checkAbort();
    const res = await comfyFetch(`${instance.url}/history/${encodeURIComponent(promptId)}`, {}, instance);
    const hist = await res.json();
    checkAbort();
    const entry = hist[promptId];
    if (entry) {
      if (entry.status && entry.status.status_str === 'error') {
        const msg = entry.status?.messages || entry.status;
        throw generationError('生成失败: ', msg);
      }
      const images = extractImages(entry.outputs || {});
      if (images.length) return { entry, images };
    }
    for (let step = 0; step < 10; step += 1) {
      checkAbort();
      await new Promise((r) => setTimeout(r, 150));
    }
  }
  throw new Error(`等待 ComfyUI 超时（${Math.round(timeoutMs / 1000)} 秒）`);
}

// 老记录没存 prompt 时，去 ComfyUI 历史里反查这张图当时的正面提示词
async function fetchPromptFromHistory(comfyInfo, instanceName = '') {
  const pid = comfyInfo?.promptId;
  if (!pid) return null;
  const inst = (instanceName && state.instances.list.find((it) => it.name === instanceName)) || activeInstance();
  try {
    const res = await comfyFetch(`${inst.url}/history/${encodeURIComponent(String(pid))}`, {}, inst);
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
  const MAX_IMG_BYTES = 64 * 1024 * 1024;
  const qs = new URLSearchParams({
    filename: img.filename,
    subfolder: img.subfolder || '',
    type: img.type || 'output',
  });
  const res = await comfyFetch(`${instance.url}/view?${qs}`, {}, instance);
  const declaredLen = Number(res.headers?.get?.('content-length') || 0);
  if (Number.isFinite(declaredLen) && declaredLen > MAX_IMG_BYTES) {
    throw new Error('下载的图片体积超过 64 MB 限制');
  }
  const buf = Buffer.from(await res.arrayBuffer());
  if (buf.length > MAX_IMG_BYTES) {
    throw new Error('下载的图片体积超过 64 MB 限制');
  }
  const rawExt = path.extname(String(img.filename || '')).toLowerCase();
  const ext = ['.png', '.jpg', '.jpeg', '.webp', '.gif'].includes(rawExt) ? rawExt : '.png';
  // 名字里带上 ComfyUI 的原文件名：它本身唯一，就算记录 id 撞车也不会互相覆盖，
  // 出问题时还能拿这个名字直接回 ComfyUI output 里找原图。
  const rawStem = path.basename(String(img.filename || ''), rawExt).replace(/[^A-Za-z0-9._\u4e00-\u9fa5-]/g, '_').replace(/^\.+/, '');
  const stem = rawStem.slice(0, 80) || 'img';
  const safeBase = String(baseName || 'img').replace(/[^A-Za-z0-9._-]/g, '_').replace(/^\.+/, '') || 'img';
  const name = `${safeBase}_${stem}${ext}`;
  fs.mkdirSync(IMG_DIR, { recursive: true });
  const abs = childPath(IMG_DIR, name);
  // 真撞到同名（理论上不会）就再加时间戳，绝不覆盖已有文件
  const finalName = fs.existsSync(abs)
    ? `${safeBase}_${stem}_${Date.now()}${ext}`
    : name;
  fs.writeFileSync(childPath(IMG_DIR, finalName), buf);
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

function drawLoras(settings, lorasList = state.loras, statsSnapshot = null) {
  // 固定 LoRA：直接进结果，且从随机池里剔除，绝不重复抽到（跳过已失效文件）
  const { pinned, pool } = getPoolStatus(lorasList);

  // 只抽固定项：绝不允许空固定组出图，也绝不静默改成随机出图
  if (settings.pinnedOnly) {
    if (!pinned.length) {
      throw new Error('当前固定组为空（或固定项文件缺失），请先固定可用 LoRA 或关闭「只跑固定的」');
    }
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

  const stats = statsSnapshot || computeStats();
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

// 缓存每个 ComfyUI 实例的真实 LoRA 清单，避免批量连抽时重复查询 /object_info/LoraLoader
const loraCatalogCache = new Map();
const LORA_CATALOG_TTL_MS = 15000;

function extractComfyLoraList(info) {
  const spec = info?.LoraLoader?.input?.required?.lora_name;
  if (Array.isArray(spec) && Array.isArray(spec[0])) return spec[0].map(String);
  if (Array.isArray(spec) && Array.isArray(spec[1]?.options)) return spec[1].options.map(String);
  return null;
}

function buildLoraCatalog(rawList) {
  const exact = new Map();
  const byBase = new Map();
  for (const item of rawList) {
    const raw = String(item || '').trim();
    if (!raw) continue;
    const norm = raw.replace(/\//g, '\\');
    const low = norm.toLowerCase();
    if (!exact.has(low)) exact.set(low, raw);
    const base = low.split('\\').pop();
    if (base) {
      let arr = byBase.get(base);
      if (!arr) { arr = []; byBase.set(base, arr); }
      arr.push(raw);
    }
  }
  return { paths: new Set(rawList), exact, byBase };
}

function matchComfyLoraPath(rawFile, name, catalog) {
  if (!catalog) return null;
  const candidate = String(rawFile || `${name}.safetensors`).replace(/\//g, '\\');
  const low = candidate.toLowerCase();
  if (catalog.exact.has(low)) {
    if (catalog.paths.has(rawFile)) return rawFile;
    return catalog.exact.get(low);
  }

  const baseCandidates = [];
  const fileBase = low.split('\\').pop();
  if (fileBase) baseCandidates.push(fileBase);
  const nameBase = `${String(name || '').trim().toLowerCase()}.safetensors`;
  if (nameBase && nameBase !== '.safetensors' && !baseCandidates.includes(nameBase)) {
    baseCandidates.push(nameBase);
  }

  let hits = [];
  for (const b of baseCandidates) {
    const arr = catalog.byBase.get(b);
    if (arr && arr.length) { hits = arr; break; }
  }
  if (!hits.length) return null;
  if (hits.length === 1) return hits[0];

  const origTop = low.includes('\\') ? low.split('\\')[0] : '';
  const score = (f) => {
    const fl = String(f).replace(/\//g, '\\').toLowerCase();
    const top = fl.includes('\\') ? fl.split('\\')[0] : '';
    let s = 10;
    if (origTop && top === origTop) s -= 6;
    if (fl.startsWith('d_lora\\')) s -= 3;
    else if (!fl.includes('\\')) s -= 2;
    return s;
  };
  const ranked = hits.slice().sort((a, b) => score(a) - score(b));
  // 同名且无法区分时，避免把另一个模型写回用户的目录记录。
  return score(ranked[0]) === score(ranked[1]) ? null : ranked[0];
}

async function fetchInstanceLoraCatalog(instance, force = false) {
  const baseUrl = String(instance?.url || comfyBase() || '').replace(/\/$/, '');
  if (!baseUrl) return null;
  const now = Date.now();
  const cached = loraCatalogCache.get(baseUrl);
  if (!force && cached && now - cached.at < LORA_CATALOG_TTL_MS) return cached.catalog;
  try {
    const res = await comfyFetch(`${baseUrl}/object_info/LoraLoader`, { signal: AbortSignal.timeout(5000) }, instance);
    const info = await res.json();
    const raw = extractComfyLoraList(info);
    if (!Array.isArray(raw) || !raw.length) return null;
    const catalog = buildLoraCatalog(raw);
    loraCatalogCache.set(baseUrl, { at: now, catalog });
    return catalog;
  } catch {
    return null;
  }
}

const MISSING_LORA_ERR_RE = /找不到\s*LoRA|lora[^\n]{0,80}(?:not found|does not exist|missing)|value_not_in_list[^\n]{0,120}lora/i;

// 先识别完整错误，再截断显示内容。ComfyUI 的 node_errors 可能排在很后面。
function generationError(prefix, data) {
  const text = JSON.stringify(data);
  const error = new Error(prefix + text.slice(0, 500));
  error.missingLora = MISSING_LORA_ERR_RE.test(text);
  return error;
}

async function resolveLorasForInstance(loras, instance) {
  const catalog = await fetchInstanceLoraCatalog(instance, true);
  if (!catalog) return { changed: false, loras, fixedLoras: FIXED_LORAS };

  let anyRelocated = false;
  const resolved = (loras || []).map((l) => {
    const meta = state.loras.find((x) => x.name === l.name);
    const rawFile = l.file || meta?.file || `${l.name}.safetensors`;
    const matched = matchComfyLoraPath(rawFile, l.name, catalog);
    if (!matched) {
      throw new Error(`找不到 LoRA 文件「${l.name}」（原路径 ${rawFile}），可能已被删除或改名，请点击右上角「同步 LoRA」后重试`);
    }
    if (matched !== rawFile) anyRelocated = true;
    return { ...l, file: matched };
  });

  const resolvedFixed = FIXED_LORAS.map((fl) => {
    const matched = matchComfyLoraPath(fl.file, fl.name, catalog);
    if (!matched || matched === fl.file) return fl;
    anyRelocated = true;
    return { ...fl, file: matched };
  });

  // 仅当目标就是当前活跃实例且检测到目录迁移时，顺手把 state.loras 里的过期相对路径全部自愈并落盘
  const curActiveUrl = String(activeInstance()?.url || '').replace(/\/$/, '');
  const instUrl = String(instance?.url || '').replace(/\/$/, '');
  if (anyRelocated && curActiveUrl && curActiveUrl === instUrl && Array.isArray(state.loras) && state.loras.length) {
    let changed = 0;
    const nextLoras = state.loras.map((item) => {
      if (!item || !item.name || item.missing) return item;
      const curFile = item.file || item.name + '.safetensors';
      const fixed = matchComfyLoraPath(curFile, item.name, catalog);
      if (fixed && fixed !== curFile) {
        changed++;
        return { ...item, file: fixed };
      }
      return item;
    });
    if (changed > 0) {
      try {
        commitLoras(nextLoras);
        console.log(`[roulette] 检测到 LoRA 目录移动，已自动修复 ${changed} 条路径`);
      } catch (e) {
        console.warn('[roulette] 自动写回修复后的 loras.json 失败:', e?.message || e);
      }
    }
  }

  return { changed: anyRelocated, loras: resolved, fixedLoras: resolvedFixed };
}

// 用给定 lora 组合跑一次工作流，图片存成 baseName
async function runGeneration(loras, baseName, override = {}, frozenInstance = null, onSubmitted = null, shouldAbort = null) {
  const settings = { ...state.store.settings, ...override };
  const seed = override.seed != null ? override.seed : randInt(1, 2 ** 48);
  const caps = inspectWorkflowCapabilities();
  const promptText = override.prompt != null ? override.prompt : settings.prompt;
  const negativeText = override.negative != null ? override.negative : settings.negative;
  const instance = frozenInstance || activeInstance();

  const executeOnce = async (curLoras, curFixed) => {
    const wf = buildWorkflow({
      prompt: promptText,
      negative: negativeText,
      loras: curLoras,
      fixedLoras: curFixed,
      settings,
      seed,
    });
    const started = Date.now();
    const promptId = await comfySubmit(wf, instance);
    if (typeof onSubmitted === 'function') onSubmitted({ promptId, instance });
    const { images } = await comfyWait(promptId, instance, 900000, shouldAbort);
    const imageUrl = await downloadImageAs(images[0], baseName, instance);
    return { imageUrl, image: images[0], promptId, elapsedMs: Date.now() - started };
  };

  let out;
  try {
    out = await executeOnce(loras, FIXED_LORAS);
  } catch (err) {
    if (!err?.missingLora && !MISSING_LORA_ERR_RE.test(String(err?.message || ''))) throw err;
    const healed = await resolveLorasForInstance(loras, instance);
    if (!healed.changed) throw err;
    if (shouldAbort?.()) throw Object.assign(new Error('已中断当前生成任务'), { aborted: true });
    out = await executeOnce(healed.loras, healed.fixedLoras);
  }

  return {
    imageUrl: out.imageUrl,
    image: out.image,
    promptId: out.promptId,
    seed,
    elapsedMs: out.elapsedMs,
    usedSettings: { ...settings, prompt: promptText, negative: negativeText },
    negativeApplied: !!caps.negativeSupported,
    effectiveNegative: caps.negativeSupported ? String(negativeText || '') : '',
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

async function generateOne(opts = {}) {
  const settings = opts.settings ? { ...state.store.settings, ...opts.settings } : { ...state.store.settings };
  const lorasPool = Array.isArray(opts.lorasPool) ? opts.lorasPool : state.loras;
  const loras = Array.isArray(opts.lorasOverride) && opts.lorasOverride.length
    ? opts.lorasOverride.map((l) => ({ name: String(l.name), weight: round(Number(l.weight), 2), ...(l.pinned ? { pinned: true } : {}) }))
    : drawLoras(settings, lorasPool, opts.statsSnapshot || null);

  if (!loras.length) {
    throw new Error('抽卡结果为空，无法生成不带用户 LoRA 的图片');
  }

  // 主 lora 放最前，权重高的优先，和手工习惯一致
  loras.sort((a, b) => b.weight - a.weight);

  const nextId = nextRecordId();

  const res = await runGeneration(
    loras,
    nextId,
    settings,
    opts.instance || null,
    opts.onSubmitted || null,
    opts.shouldAbort || null
  );
  const used = res.usedSettings || settings;

  const record = {
    id: nextId,
    createdAt: new Date().toISOString(),
    score: null,
    loras,
    image: res.imageUrl,
    comfy: { promptId: res.promptId, ...res.image },
    seed: res.seed,
    steps: used.steps,
    cfg: used.cfg,
    width: used.width,
    height: used.height,
    model: used.model,
    prompt: used.prompt || '',
    negative: used.negative || '',
    effectiveNegative: res.effectiveNegative,
    negativeApplied: res.negativeApplied,
    elapsedMs: res.elapsedMs,
    // 只记实例名，方便事后知道是哪台跑的；地址一律不落记录
    instance: res.instance,
    note: '',
    ...(opts.rerolledFrom != null ? { rerolledFrom: opts.rerolledFrom } : {}),
  };

  appendRecord(record);
  return record;
}

/* ------------------------------------------------------------------ */
/* 异步批次任务引擎（防 120s 桥接超时 + 冻结参数/实例/池快照）          */
/* ------------------------------------------------------------------ */

const batchJobs = new Map();
const batchByClientKey = new Map();

function publicBatchJob(job) {
  if (!job) return null;
  return {
    id: job.id,
    clientBatchId: job.clientBatchId || '',
    status: job.status,
    total: job.total,
    done: job.done,
    stopMode: job.stopMode || '',
    instanceName: job.instance?.name || '',
    startedAt: job.startedAt,
    finishedAt: job.finishedAt || null,
    createdIds: job.createdIds.slice(),
    records: job.records.slice(),
    errors: job.errors.slice(),
    label: job.label || '',
  };
}

function pruneBatchJobs() {
  if (batchJobs.size <= 24) return;
  const list = [...batchJobs.values()].sort((a, b) => a.startedAt - b.startedAt);
  for (const job of list) {
    if (batchJobs.size <= 24) break;
    if (job.status === 'running' || job.status === 'stopping') continue;
    batchJobs.delete(job.id);
    if (job.clientBatchId && batchByClientKey.get(job.clientBatchId) === job.id) {
      batchByClientKey.delete(job.clientBatchId);
    }
  }
}

function getActiveBatchJob() {
  for (const job of batchJobs.values()) {
    if (job.status === 'running' || job.status === 'stopping') return job;
  }
  return null;
}

function startBatchJob({ count, settings, clientBatchId = '', lorasOverride = null, rerolledFrom = null, label = '' }) {
  if (clientBatchId && batchByClientKey.has(clientBatchId)) {
    const existing = batchJobs.get(batchByClientKey.get(clientBatchId));
    if (existing) return existing;
  }
  const active = getActiveBatchJob();
  if (active) {
    throw Object.assign(new Error('已有正在执行的生成批次，请等待完成或先停止'), { status: 409 });
  }
  // 冻结实例、参数、池和统计快照，本批次执行期间修改设置/池不影响本批剩余张数
  const frozenInstance = { ...activeInstance() };
  const frozenSettings = JSON.parse(JSON.stringify(settings));
  const frozenLoras = JSON.parse(JSON.stringify(state.loras));
  const frozenStats = computeStats();

  // 提交前预检是否可抽卡，避免异步失败
  if (!Array.isArray(lorasOverride) || !lorasOverride.length) {
    drawLoras(frozenSettings, frozenLoras, frozenStats);
  }

  const id = 'job_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
  const job = {
    id,
    clientBatchId: String(clientBatchId || ''),
    status: 'running',
    total: count,
    done: 0,
    stopMode: '',
    stopRequested: false,
    aborted: false,
    currentPromptId: '',
    instance: frozenInstance,
    settings: frozenSettings,
    lorasPool: frozenLoras,
    statsSnapshot: frozenStats,
    lorasOverride: Array.isArray(lorasOverride) && lorasOverride.length ? lorasOverride : null,
    rerolledFrom,
    label: label || (rerolledFrom != null ? `重跑 #${rerolledFrom}` : `抽卡生成 ${count} 张`),
    startedAt: Date.now(),
    finishedAt: null,
    createdIds: [],
    records: [],
    errors: [],
  };
  batchJobs.set(id, job);
  if (job.clientBatchId) batchByClientKey.set(job.clientBatchId, id);
  pruneBatchJobs();

  Promise.resolve().then(async () => {
    try {
      for (let i = 0; i < job.total; i += 1) {
        if (job.stopRequested) break;
        const rec = await generateOne({
          settings: job.settings,
          lorasPool: job.lorasPool,
          statsSnapshot: job.statsSnapshot,
          lorasOverride: job.lorasOverride,
          instance: job.instance,
          rerolledFrom: job.rerolledFrom,
          onSubmitted: ({ promptId }) => { job.currentPromptId = promptId; },
          shouldAbort: () => job.aborted,
        });
        job.currentPromptId = '';
        job.done += 1;
        job.createdIds.push(rec.id);
        job.records.push(rec);
        if (job.stopRequested) break;
      }
      if (job.aborted) job.status = 'stopped';
      else if (job.stopRequested && job.done < job.total) job.status = 'stopped';
      else job.status = 'done';
    } catch (err) {
      job.currentPromptId = '';
      if (job.aborted) {
        job.status = 'stopped';
        job.errors.push('已中断当前生成任务');
      } else {
        job.status = job.done > 0 ? 'partial' : 'error';
        job.errors.push(String(err?.message || err));
      }
    } finally {
      job.finishedAt = Date.now();
    }
  });

  return job;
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

  const preview = {
    name,
    image: res.imageUrl,
    weight: w,
    seed: res.seed,
    createdAt: new Date().toISOString(),
    model: res.usedSettings.model,
    elapsedMs: res.elapsedMs,
  };

  // 先持久化新索引，写盘成功再切换内存并清理旧预览文件
  const nextPreviews = { ...state.previews, [name]: preview };
  commitPreviews(nextPreviews);

  if (old?.image?.startsWith('/images/preview-') && old.image !== preview.image) {
    const oldPath = path.join(IMG_DIR, path.basename(old.image));
    fs.promises?.unlink?.(oldPath).catch(() => {});
  }
  return preview;
}

async function deletePreview(name) {
  const p = state.previews[name];
  if (!p) return false;
  const nextPreviews = { ...state.previews };
  delete nextPreviews[name];
  commitPreviews(nextPreviews);
  if (p.image?.startsWith('/images/preview-')) {
    const p0 = path.join(IMG_DIR, path.basename(p.image));
    await fs.promises?.unlink?.(p0).catch(() => {});
  }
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
      const r = await fetch(`${base}/object_info/${cls}`, { signal: AbortSignal.timeout(8000), redirect: 'error' });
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
    const low = f.replace(/\//g, '\\').toLowerCase();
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
      byName.set(base, { file: String(file), name: base });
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
        out.push(path.relative(LOCAL_LORA_DIR, full));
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
    const low = f.replace(/\//g, '\\').toLowerCase();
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
      if (list.length) {
        // 顺带用 ComfyUI 实时 LoraLoader 列表校准路径，避免 items.json 未重扫导致子目录过期
        const catalog = await fetchInstanceLoraCatalog(activeInstance(), true);
        if (catalog) {
          for (const it of list) {
            const matched = matchComfyLoraPath(it.file, it.name, catalog);
            if (matched) it.file = matched;
          }
        }
        return { list, source: 'menu' };
      }
    } catch (e) {
      console.warn('[sync] 无法从 LoRA 界面读取，回退 ComfyUI / 本地目录:', e?.message || e);
    }
  }
  try {
    const res = await comfyFetch(`${baseUrl}/object_info/LoraLoader`);
    const info = await res.json();
    const raw = extractComfyLoraList(info);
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
  const nextLoras = merged.map(({ menuThumb, ...rest }) => rest);
  commitLoras(nextLoras);
  let pinnedOnlyAutoCleared = false;
  if (state.store.settings.pinnedOnly && !getPoolStatus(nextLoras).pinned.length) {
    commitSettings({ ...state.store.settings, pinnedOnly: false });
    pinnedOnlyAutoCleared = true;
  }
  let previewsSynced = 0;
  try { previewsSynced = syncLocalPreviews(merged); } catch {}
  return { list: state.loras, source, previewsSynced, pinnedOnlyAutoCleared, settings: state.store.settings };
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
      workflowCaps: inspectWorkflowCapabilities(),
      activeJob: publicBatchJob(getActiveBatchJob()),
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

  // 异步批次任务接口：提交冻结快照 / 查询进度与断点恢复 / 停止后续或中断当前
  if (urlPath === '/api/jobs' && method === 'GET') {
    const list = [...batchJobs.values()]
      .sort((a, b) => b.startedAt - a.startedAt)
      .slice(0, 10)
      .map(publicBatchJob);
    return sendJSON(res, 200, {
      activeJob: publicBatchJob(getActiveBatchJob()),
      jobs: list,
      stats: computeStats(),
    });
  }

  if (urlPath === '/api/jobs/start' && method === 'POST') {
    const body = await readBody(req);
    const rawCount = body.count === undefined ? 1 : parseStrictNumber(body.count);
    if (!Number.isInteger(rawCount) || rawCount < 1 || rawCount > 20) {
      return sendJSON(res, 400, { error: '生成张数应为 1 到 20 的整数', fields: { batch: '生成张数应为 1 到 20 的整数' } });
    }
    let effectiveSettings = { ...state.store.settings };
    if (body.settings && typeof body.settings === 'object') {
      const v = validateSettingsPatch(body.settings, state.store.settings);
      if (!v.ok) return sendJSON(res, 400, { error: v.error, fields: v.fields });
      effectiveSettings = v.value;
      if (body.saveSettings !== false) {
        commitSettings(effectiveSettings);
      }
    }
    const clientBatchId = String(body.clientBatchId || '').trim();
    if (clientBatchId.length > 128) {
      return sendJSON(res, 400, { error: 'clientBatchId 长度不能超过 128 个字符' });
    }
    const label = String(body.label || '').trim();
    if (label.length > 120) {
      return sendJSON(res, 400, { error: '任务标签长度不能超过 120 个字符' });
    }
    let rerolledFrom = null;
    if (body.rerolledFrom != null && body.rerolledFrom !== '') {
      const rf = parseStrictNumber(body.rerolledFrom);
      if (!Number.isInteger(rf) || rf < 1) {
        return sendJSON(res, 400, { error: 'rerolledFrom 应为正整数记录编号' });
      }
      rerolledFrom = rf;
    }
    let lorasOverride = null;
    if (Array.isArray(body.lorasOverride) && body.lorasOverride.length) {
      if (body.lorasOverride.length > 24) {
        return sendJSON(res, 400, { error: '单次最多指定 24 条 LoRA' });
      }
      lorasOverride = [];
      for (const l of body.lorasOverride) {
        if (!l || typeof l.name !== 'string' || !l.name.trim()) continue;
        const w = parseStrictNumber(l.weight);
        if (!Number.isFinite(w) || w < 0 || w > 3) {
          return sendJSON(res, 400, { error: `LoRA「${l.name}」的权重应在 0 到 3 之间` });
        }
        lorasOverride.push({ name: l.name.trim(), weight: round(w, 2), ...(l.pinned ? { pinned: true } : {}) });
      }
      if (!lorasOverride.length) return sendJSON(res, 400, { error: '指定的 LoRA 组合为空' });
    }
    try {
      const job = startBatchJob({
        count: rawCount,
        settings: effectiveSettings,
        clientBatchId,
        lorasOverride,
        rerolledFrom,
        label,
      });
      return sendJSON(res, 202, { ok: true, job: publicBatchJob(job), settings: state.store.settings });
    } catch (e) {
      return sendJSON(res, e.status || 400, { error: String(e.message || e) });
    }
  }

  const jobStopMatch = urlPath.match(/^\/api\/jobs\/([^/]+)\/stop$/);
  if (jobStopMatch && method === 'POST') {
    const id = decodeURIComponent(jobStopMatch[1]);
    const job = batchJobs.get(id);
    if (!job) return sendJSON(res, 404, { error: '任务不存在' });
    const body = await readBody(req);
    const mode = body.mode === 'interrupt' ? 'interrupt' : 'after-current';
    job.stopRequested = true;
    job.stopMode = mode;
    if (job.status === 'running') job.status = 'stopping';
    let interrupted = false;
    if (mode === 'interrupt') {
      job.aborted = true;
      try {
        const r = await fetch(`${job.instance.url}/interrupt`, { method: 'POST', signal: AbortSignal.timeout(5000), redirect: 'error' });
        interrupted = r.ok;
      } catch {}
    }
    return sendJSON(res, 200, { ok: true, job: publicBatchJob(job), interrupted });
  }

  const jobGetMatch = urlPath.match(/^\/api\/jobs\/([^/]+)$/);
  if (jobGetMatch && method === 'GET') {
    const id = decodeURIComponent(jobGetMatch[1]);
    const job = batchJobs.get(id);
    if (!job) return sendJSON(res, 404, { error: '任务不存在' });
    return sendJSON(res, 200, { job: publicBatchJob(job), stats: computeStats() });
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
    const outOfRange = [];
    const chain = [];
    for (const l of rawLoras) {
      if (!l || (!l.loader && !l.name)) continue;
      const meta = l.name ? loraByName.get(l.name) : null;
      const loader = String(l.loader || meta?.file || `${l.name}.safetensors`).replace(/\//g, '\\');
      const w = parseStrictNumber(l.weight);
      if (!Number.isFinite(w) || w < 0 || w > 2) {
        outOfRange.push({
          name: String(l.name || loader),
          weight: Number.isFinite(w) ? round(w, 2) : l.weight,
          min: 0,
          max: 2,
          suggested: Number.isFinite(w) ? Math.max(0, Math.min(2, round(w, 2))) : 1.0,
        });
      } else {
        chain.push({ loader, weight: round(w, 2) });
      }
    }
    if (outOfRange.length) {
      return sendJSON(res, 400, {
        ok: false,
        code: 'WEIGHT_OUT_OF_RANGE',
        error: `有 ${outOfRange.length} 条 LoRA 权重超出主菜单预设支持范围（0~2），请先调整权重后再保存`,
        outOfRange,
      });
    }
    if (!chain.length) return sendJSON(res, 400, { error: 'LoRA 列表为空' });

    const desc = String(body.desc != null ? body.desc : (rec ? `来自 LoRA 轮盘 #${rec.id}` : '来自 LoRA 轮盘')).trim();
    const menuBase = (process.env.LORA_MENU_BASE || 'http://127.0.0.1:5179').replace(/\/$/, '');
    const savePayload = { op: 'save', name, desc, chain };
    if (body.overwrite === true) {
      if (body.targetId) savePayload.id = String(body.targetId);
      if (body.expectedUpdated != null) savePayload.expectedUpdated = String(body.expectedUpdated);
    } else {
      savePayload.createOnly = true;
    }

    const resp = await fetch(`${menuBase}/api/presets`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(savePayload),
      signal: AbortSignal.timeout(8000),
    });
    const out = await resp.json().catch(() => ({}));
    if (resp.status === 409) {
      return sendJSON(res, 409, {
        ok: false,
        code: out.code || 'PRESET_EXISTS',
        error: out.error || `已存在同名预设「${name}」`,
        existing: out.existing || null,
      });
    }
    if (!resp.ok || !out.ok) {
      return sendJSON(res, resp.status >= 400 && resp.status < 500 ? resp.status : 502, {
        error: out.error || `保存预设失败（${resp.status}）`,
      });
    }

    // 顺手把这张出图复制到预设预览图目录作为封面，与链保存结果分开反馈
    let coverCopied = false;
    let coverError = '';
    if (rec?.image && rec.image.startsWith('/images/')) {
      try {
        const srcPath = childPath(IMG_DIR, path.basename(rec.image));
        if (!fs.existsSync(srcPath)) {
          coverError = '源预览图文件不存在';
        } else {
          const infoRes = await fetch(`${menuBase}/api/presets`, { signal: AbortSignal.timeout(5000) });
          const info = await infoRes.json().catch(() => ({}));
          const root = info.galleryRoot || '';
          if (!root) {
            coverError = '主菜单未返回预设预览目录';
          } else {
            const safeDirName = name.replace(/[\\/:*?"<>|]/g, '_').trim();
            const targetDir = childPath(root, safeDirName);
            fs.mkdirSync(targetDir, { recursive: true });
            const ext = path.extname(srcPath) || '.png';
            const dstFile = `${out.id || 'roulette'}_${Date.now()}${ext}`;
            fs.copyFileSync(srcPath, childPath(targetDir, dstFile), fs.constants.COPYFILE_EXCL);
            coverCopied = true;
          }
        }
      } catch (e) {
        coverError = String(e?.message || e);
      }
    }

    return sendJSON(res, 200, {
      ok: true,
      id: out.id,
      name: out.name,
      count: out.count,
      replaced: !!out.replaced,
      updated: out.updated || '',
      coverCopied,
      ...(coverError ? { coverError } : {}),
    });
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
    const v = validateSettingsPatch(body, state.store.settings);
    if (!v.ok) return sendJSON(res, 400, { error: v.error, fields: v.fields });
    if (v.value.pinnedOnly && !getPoolStatus(state.loras).pinned.length) {
      return sendJSON(res, 400, { error: '当前没有可用的固定 LoRA，无法开启「只跑固定的」', fields: { pinnedOnly: '固定组为空' } });
    }
    commitSettings(v.value);
    return sendJSON(res, 200, { settings: state.store.settings });
  }

  // ComfyUI 健康检查（只看当前实例）
  if (urlPath === '/api/health' && method === 'GET') {
    const inst = activeInstance();
    try {
      const r = await fetch(`${inst.url}/system_stats`, { signal: AbortSignal.timeout(5000), redirect: 'error' });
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
      const r = await fetch(`${url}/system_stats`, { signal: AbortSignal.timeout(6000), redirect: 'error' });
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
            redirect: 'error',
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
    const { list, source, previewsSynced, pinnedOnlyAutoCleared, settings } = await syncLoras();
    return sendJSON(res, 200, { loras: list, source, previewsSynced, pinnedOnlyAutoCleared, settings });
  }

  // 启用/禁用单个 lora
  if (urlPath === '/api/loras/toggle' && method === 'POST') {
    const body = await readBody(req);
    const idx = state.loras.findIndex((l) => l.name === body.name);
    if (idx < 0) return sendJSON(res, 404, { error: 'lora 不存在' });
    const nextItem = { ...state.loras[idx], enabled: !!body.enabled };
    const nextLoras = state.loras.map((l, i) => (i === idx ? nextItem : l));
    commitLoras(nextLoras);
    return sendJSON(res, 200, { lora: nextItem });
  }

  // 固定 / 取消固定单个 lora（固定项必进结果，且不在随机池里）
  if (urlPath === '/api/loras/pin' && method === 'POST') {
    const body = await readBody(req);
    const idx = state.loras.findIndex((l) => l.name === body.name);
    if (idx < 0) return sendJSON(res, 404, { error: 'lora 不存在' });
    if (body.pinned && state.loras[idx].missing) {
      return sendJSON(res, 400, { error: `「${body.name}」文件已缺失，无法固定` });
    }
    const nextItem = { ...state.loras[idx] };
    if (body.pinned) nextItem.pinned = true;
    else delete nextItem.pinned;
    const nextLoras = state.loras.map((l, i) => (i === idx ? nextItem : l));
    const pinnedAfter = getPoolStatus(nextLoras).pinned;
    let pinnedOnlyAutoCleared = false;
    commitLoras(nextLoras);
    if (!pinnedAfter.length && state.store.settings.pinnedOnly) {
      commitSettings({ ...state.store.settings, pinnedOnly: false });
      pinnedOnlyAutoCleared = true;
    }
    return sendJSON(res, 200, {
      lora: nextItem,
      loras: state.loras,
      pinned: pinnedAfter.map((l) => l.name),
      pinnedOnlyAutoCleared,
      settings: state.store.settings,
    });
  }

  // 一键固定整个组合（先校验全部成员存在且非 missing 再替换）
  if (urlPath === '/api/loras/pin-combo' && method === 'POST') {
    const body = await readBody(req);
    const names = [...new Set((Array.isArray(body.names) ? body.names : []).map((x) => String(x || '').trim()).filter(Boolean))];
    if (!names.length) return sendJSON(res, 400, { error: '组合为空' });

    const missing = [];
    for (const name of names) {
      const item = state.loras.find((l) => l.name === name);
      if (!item || item.missing) missing.push(name);
    }
    if (missing.length) {
      return sendJSON(res, 400, {
        error: `组合中存在缺失或已失效的 LoRA（${missing.join('、')}），已保留原固定组`,
        missing,
      });
    }

    const nameSet = new Set(names);
    const nextLoras = state.loras.map((l) => {
      const copy = { ...l };
      if (body.replace) delete copy.pinned;
      if (nameSet.has(copy.name)) copy.pinned = true;
      return copy;
    });
    commitLoras(nextLoras);
    if (typeof body.pinnedOnly === 'boolean') {
      commitSettings({ ...state.store.settings, pinnedOnly: body.pinnedOnly });
    }
    return sendJSON(res, 200, {
      loras: state.loras,
      pinned: getPoolStatus(state.loras).pinned.map((l) => l.name),
      settings: state.store.settings,
      missing: [],
    });
  }

  // 一键清空所有固定项（同步退出仅固定模式）
  if (urlPath === '/api/loras/pin-clear' && method === 'POST') {
    const nextLoras = state.loras.map((l) => {
      if (!Object.hasOwn(l, 'pinned')) return l;
      const copy = { ...l };
      delete copy.pinned;
      return copy;
    });
    commitLoras(nextLoras);
    let pinnedOnlyAutoCleared = false;
    if (state.store.settings.pinnedOnly) {
      commitSettings({ ...state.store.settings, pinnedOnly: false });
      pinnedOnlyAutoCleared = true;
    }
    return sendJSON(res, 200, {
      loras: state.loras,
      pinned: [],
      pinnedOnlyAutoCleared,
      settings: state.store.settings,
    });
  }

  // 设置单个 lora 的权重区间（范围随机抽卡用）
  if (urlPath === '/api/loras/range' && method === 'POST') {
    const body = await readBody(req);
    const idx = state.loras.findIndex((l) => l.name === body.name);
    if (idx < 0) return sendJSON(res, 404, { error: 'lora 不存在' });
    const parseOpt = (v) => (v === null || v === undefined || v === '' ? null : parseStrictNumber(v));
    const lo = parseOpt(body.weightMin);
    const hi = parseOpt(body.weightMax);
    if (lo !== null && (!Number.isFinite(lo) || lo < 0 || lo > 2)) {
      return sendJSON(res, 400, { error: '权重下限应为 0 到 2 之间的数值' });
    }
    if (hi !== null && (!Number.isFinite(hi) || hi < 0 || hi > 2)) {
      return sendJSON(res, 400, { error: '权重上限应为 0 到 2 之间的数值' });
    }
    if (lo !== null && hi !== null && lo > hi) {
      return sendJSON(res, 400, { error: '权重下限不能大于上限' });
    }
    const nextItem = { ...state.loras[idx] };
    if (lo === null) delete nextItem.weightMin;
    else nextItem.weightMin = round(lo, 2);
    if (hi === null) delete nextItem.weightMax;
    else nextItem.weightMax = round(hi, 2);
    const nextLoras = state.loras.map((l, i) => (i === idx ? nextItem : l));
    commitLoras(nextLoras);
    return sendJSON(res, 200, { lora: nextItem });
  }

  // 设置单个 lora 的手动偏好倍率（手动模式下生效）
  if (urlPath === '/api/loras/bias' && method === 'POST') {
    const body = await readBody(req);
    const idx = state.loras.findIndex((l) => l.name === body.name);
    if (idx < 0) return sendJSON(res, 404, { error: 'lora 不存在' });
    const empty = body.bias === null || body.bias === undefined || body.bias === '';
    const v = empty ? null : parseStrictNumber(body.bias);
    if (v !== null && (!Number.isFinite(v) || v < 0.1 || v > 10)) {
      return sendJSON(res, 400, { error: '偏好倍率应为 0.1 到 10 之间的数值' });
    }
    const nextItem = { ...state.loras[idx] };
    if (v === null) delete nextItem.bias;
    else nextItem.bias = round(v, 2);
    const nextLoras = state.loras.map((l, i) => (i === idx ? nextItem : l));
    commitLoras(nextLoras);
    return sendJSON(res, 200, { lora: nextItem });
  }

  // 清空所有 lora 的自定义区间
  if (urlPath === '/api/loras/range-reset' && method === 'POST') {
    const nextLoras = state.loras.map((l) => {
      const copy = { ...l };
      delete copy.weightMin;
      delete copy.weightMax;
      return copy;
    });
    commitLoras(nextLoras);
    return sendJSON(res, 200, { loras: state.loras });
  }

  // 批量设置启用状态（可选 names 限定当前搜索范围）
  if (urlPath === '/api/loras/enable-all' && method === 'POST') {
    const body = await readBody(req);
    const scope = Array.isArray(body.names) && body.names.length ? new Set(body.names.map(String)) : null;
    const enabled = !!body.enabled;
    const nextLoras = state.loras.map((l) => {
      if (scope && !scope.has(l.name)) return l;
      if (l.missing && enabled) return l;
      return { ...l, enabled };
    });
    commitLoras(nextLoras);
    return sendJSON(res, 200, { loras: state.loras });
  }

  // 只允许评分前 N 名进入池子（严格校验正整数，支持可选 names 限定范围）
  if (urlPath === '/api/loras/enable-top' && method === 'POST') {
    const body = await readBody(req);
    const limit = parseStrictNumber(body.limit);
    if (!Number.isInteger(limit) || limit < 1 || limit > 200) {
      return sendJSON(res, 400, { error: '前 N 名应为 1 到 200 的整数', fields: { topN: '应为 1 到 200 的整数' } });
    }
    const scope = Array.isArray(body.names) && body.names.length ? new Set(body.names.map(String)) : null;
    const stats = computeStats().filter((s) => !scope || scope.has(s.name));
    const allowed = new Set(stats.slice(0, limit).map((s) => s.name));
    const nextLoras = state.loras.map((l) => {
      if (scope && !scope.has(l.name)) return l;
      if (l.missing) return { ...l, enabled: false };
      return { ...l, enabled: allowed.has(l.name) };
    });
    commitLoras(nextLoras);
    return sendJSON(res, 200, { loras: state.loras, limit, enabledCount: allowed.size });
  }

  // 生成（严格校验 count 为 1..20 整数，保留兼容旧调用方）
  if (urlPath === '/api/generate' && method === 'POST') {
    const body = await readBody(req);
    const count = body.count === undefined ? 1 : parseStrictNumber(body.count);
    if (!Number.isInteger(count) || count < 1 || count > 20) {
      return sendJSON(res, 400, { error: '生成张数应为 1 到 20 的整数', fields: { count: '生成张数应为 1 到 20 的整数' } });
    }
    let effectiveSettings = { ...state.store.settings };
    if (body.settings && typeof body.settings === 'object') {
      const v = validateSettingsPatch(body.settings, state.store.settings);
      if (!v.ok) return sendJSON(res, 400, { error: v.error, fields: v.fields });
      effectiveSettings = v.value;
    }
    const frozenInstance = { ...activeInstance() };
    const frozenLoras = JSON.parse(JSON.stringify(state.loras));
    const frozenStats = computeStats();
    const created = [];
    const errors = [];

    // 串行，避免同时打爆 ComfyUI 队列
    for (let i = 0; i < count; i++) {
      try {
        created.push(await generateOne({
          settings: effectiveSettings,
          lorasPool: frozenLoras,
          statsSnapshot: frozenStats,
          instance: frozenInstance,
        }));
      } catch (e) {
        errors.push(String(e.message || e));
        break;
      }
    }

    return sendJSON(res, 200, { created, errors, stats: computeStats() });
  }

  // 预览抽卡（不生成图；支持传临时 settings 草稿而不改全局已保存设置）
  if (urlPath === '/api/draw' && method === 'POST') {
    const body = await readBody(req);
    let drawSettings = state.store.settings;
    if (body && body.settings && typeof body.settings === 'object') {
      const v = validateSettingsPatch(body.settings, state.store.settings);
      if (!v.ok) return sendJSON(res, 400, { error: v.error, fields: v.fields });
      drawSettings = v.value;
    }
    try {
      const loras = drawLoras(drawSettings).sort((a, b) => b.weight - a.weight);
      return sendJSON(res, 200, { loras, loraData: formatLoraData(loras) });
    } catch (e) {
      return sendJSON(res, 400, { error: String(e.message || e) });
    }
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
      prompt = (await fetchPromptFromHistory(rec.comfy, rec.instance)) || '';
      from = 'history';
    }
    return sendJSON(res, 200, {
      id,
      prompt,
      negative: rec.negative || '',
      from: prompt ? from : 'none',
    });
  }

  // 用同一张图的 LoRA 串（或前端修改后的副本）和参数、换个种子再跑一张
  // body: { promptMode: 'record' | 'current' | 'current-pos' | 'current-both', prompt?, negative?, loras? }
  const rerollMatch = urlPath.match(/^\/api\/records\/(\d+)\/reroll$/);
  if (rerollMatch && method === 'POST') {
    const id = Number(rerollMatch[1]);
    const src = state.store.records.find((r) => r.id === id);
    if (!src) return sendJSON(res, 404, { error: '记录不存在' });
    const body = await readBody(req);
    const rawMode = String(body.promptMode || 'record');
    const mode = ['record', 'current', 'current-pos', 'current-both'].includes(rawMode) ? rawMode : 'record';

    // 支持使用修改后的副本 LoRA 组合生成（不覆盖原历史记录）
    const rawLoras = Array.isArray(body.loras) && body.loras.length ? body.loras : (src.loras || []);
    if (rawLoras.length > 24) {
      return sendJSON(res, 400, { error: '单条记录最多包含 24 条 LoRA' });
    }
    const loras = [];
    for (const l of rawLoras) {
      if (!l || typeof l.name !== 'string' || !l.name.trim()) continue;
      const w = parseStrictNumber(l.weight);
      if (!Number.isFinite(w) || w < 0 || w > 3) {
        return sendJSON(res, 400, { error: `LoRA「${l.name}」的权重应在 0 到 3 之间` });
      }
      loras.push({ name: l.name.trim(), weight: round(w, 2) });
    }
    if (!loras.length) return sendJSON(res, 400, { error: '这张图没有可用的 LoRA 组合' });

    // 原提示词：记录里有就用，没有去 ComfyUI 历史反查
    let recPrompt = src.prompt;
    if (mode === 'record' && !recPrompt) recPrompt = await fetchPromptFromHistory(src.comfy, src.instance);

    const cur = state.store.settings;
    const fallbacks = [];
    const pickParam = (key, label, validFn) => {
      if (src[key] != null && validFn(src[key])) return src[key];
      fallbacks.push(`${label}缺失，已回退当前设置（${cur[key]}）`);
      return cur[key];
    };

    const override = {
      width: pickParam('width', '宽度', (v) => Number.isInteger(Number(v)) && Number(v) >= 64 && Number(v) <= 4096),
      height: pickParam('height', '高度', (v) => Number.isInteger(Number(v)) && Number(v) >= 64 && Number(v) <= 4096),
      steps: pickParam('steps', '步数', (v) => Number.isInteger(Number(v)) && Number(v) >= 1 && Number(v) <= 100),
      // 严禁用 ||，保留合法零值 cfg=0
      cfg: pickParam('cfg', 'CFG', (v) => Number.isFinite(Number(v)) && Number(v) >= 0 && Number(v) <= 20),
      model: (typeof src.model === 'string' && src.model.trim()) ? src.model : (fallbacks.push(`底模缺失，已回退当前设置（${cur.model}）`), cur.model),
    };

    if (mode === 'record') {
      if (!recPrompt) {
        return sendJSON(res, 400, {
          error: '这张图的原始提示词找不到了（ComfyUI 历史可能已清空），换用「用当前提示词生成」试试',
        });
      }
      override.prompt = recPrompt;
      override.negative = src.negative != null ? String(src.negative) : String(cur.negative || '');
    } else if (mode === 'current-both') {
      override.prompt = typeof body.prompt === 'string' ? body.prompt : String(cur.prompt || '');
      override.negative = typeof body.negative === 'string' ? body.negative : String(cur.negative || '');
    } else {
      // 'current' / 'current-pos'：使用当前正向草稿 + 原记录负向
      override.prompt = typeof body.prompt === 'string' ? body.prompt : String(cur.prompt || '');
      override.negative = src.negative != null ? String(src.negative) : String(cur.negative || '');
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
      effectiveNegative: gen.effectiveNegative,
      negativeApplied: gen.negativeApplied,
      elapsedMs: gen.elapsedMs,
      note: '',
      instance: gen.instance,
      rerolledFrom: src.id,
    };

    appendRecord(record);
    return sendJSON(res, 200, { record, promptUsed: override.prompt, source: mode, fallbacks });
  }

  // 评分（先构副本写盘成功再切内存）
  const scoreMatch = urlPath.match(/^\/api\/records\/(\d+)\/score$/);
  if (scoreMatch && method === 'POST') {
    const id = Number(scoreMatch[1]);
    const body = await readBody(req);
    const idx = state.store.records.findIndex((r) => Number(r.id) === id);
    if (idx < 0) return sendJSON(res, 404, { error: '记录不存在' });
    const nextRec = { ...state.store.records[idx] };
    const v = body.score;
    if (v === null || v === undefined || v === '') {
      nextRec.score = null;
      nextRec.scoredAt = null;
    } else {
      const num = parseStrictNumber(v);
      // 允许 1~5，步长 0.5
      if (!Number.isFinite(num) || num < 1 || num > 5 || Math.round(num * 2) !== num * 2) {
        return sendJSON(res, 400, { error: '分数只能是 1-5，步长 0.5（如 4 或 4.5）' });
      }
      nextRec.score = num;
      nextRec.scoredAt = new Date().toISOString();
    }
    const nextRecords = state.store.records.map((r, i) => (i === idx ? nextRec : r));
    commitStore({ ...state.store, records: nextRecords });
    return sendJSON(res, 200, { record: nextRec, stats: computeStats() });
  }

  // 收藏（先构副本写盘成功再切内存）
  const favMatch = urlPath.match(/^\/api\/records\/(\d+)\/favorite$/);
  if (favMatch && method === 'POST') {
    const id = Number(favMatch[1]);
    const body = await readBody(req);
    const idx = state.store.records.findIndex((r) => Number(r.id) === id);
    if (idx < 0) return sendJSON(res, 404, { error: '记录不存在' });
    const nextRec = { ...state.store.records[idx], favorite: !!body.favorite };
    if (nextRec.favorite) nextRec.favoritedAt = new Date().toISOString();
    else delete nextRec.favoritedAt;
    const nextRecords = state.store.records.map((r, i) => (i === idx ? nextRec : r));
    commitStore({ ...state.store, records: nextRecords });
    return sendJSON(res, 200, { record: nextRec });
  }

  // 编辑记录的 lora 列表（纠正历史：严格校验权重、保留首次原始快照、先写盘再切内存）
  const loraMatch = urlPath.match(/^\/api\/records\/(\d+)\/loras$/);
  if (loraMatch && method === 'POST') {
    const id = Number(loraMatch[1]);
    const body = await readBody(req);
    const idx = state.store.records.findIndex((r) => Number(r.id) === id);
    if (idx < 0) return sendJSON(res, 404, { error: '记录不存在' });
    if (!Array.isArray(body.loras)) return sendJSON(res, 400, { error: 'loras 必须是数组' });
    if (body.loras.length > 24) return sendJSON(res, 400, { error: '单条记录最多包含 24 条 LoRA' });
    const nextLoras = [];
    for (const l of body.loras) {
      if (!l || typeof l.name !== 'string' || !l.name.trim()) continue;
      const w = parseStrictNumber(l.weight);
      if (!Number.isFinite(w) || w < 0 || w > 3) {
        return sendJSON(res, 400, { error: `LoRA「${l.name}」的权重应为 0 到 3 之间的数值` });
      }
      nextLoras.push({ name: l.name.trim(), weight: round(w, 2) });
    }
    const prevRec = state.store.records[idx];
    const nextRec = {
      ...prevRec,
      ...(!Array.isArray(prevRec.originalLoras) ? { originalLoras: JSON.parse(JSON.stringify(prevRec.loras || [])) } : {}),
      loras: nextLoras,
      lorasEditedAt: new Date().toISOString(),
    };
    const nextRecords = state.store.records.map((r, i) => (i === idx ? nextRec : r));
    commitStore({ ...state.store, records: nextRecords });
    return sendJSON(res, 200, { record: nextRec, stats: computeStats() });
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
    // 同步清理内存批次缓存里的已删记录，避免进行中的批次轮询把刚删除的记录复活回列表
    for (const job of batchJobs.values()) {
      if (Array.isArray(job.records) && job.records.length) {
        job.records = job.records.filter((r) => Number(r.id) !== rec.id);
      }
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
