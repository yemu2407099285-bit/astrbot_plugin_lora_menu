// 图库：扫描本地出图目录，读 ComfyUI 写进 PNG 的 tEXt(prompt/workflow/parameters)
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import crypto from 'node:crypto';
import { execFile, spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const GALLERY_HERE = path.dirname(fileURLToPath(import.meta.url));

const IMG_RE = /\.(png|jpe?g|webp)$/i;
const SKIP_DIR = /^(_|\.)/;
const HEAD_BYTES = 200 * 1024;

const MIME = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
};

function readHead(file, n = HEAD_BYTES) {
  let fd;
  try {
    fd = fs.openSync(file, 'r');
    const b = Buffer.alloc(n);
    const got = fs.readSync(fd, b, 0, n, 0);
    return b.subarray(0, got);
  } catch (e) {
    return Buffer.alloc(0);
  } finally {
    if (fd !== undefined) try { fs.closeSync(fd); } catch (e) {}
  }
}

function crc32(buf) {
  let c, crc = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = (crc ^ buf[i]) & 0xff;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crc = (crc >>> 8) ^ c;
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function pngChunk(type, body) {
  const head = Buffer.alloc(8);
  head.writeUInt32BE(body.length, 0);
  head.write(type, 4, 'latin1');
  const tail = Buffer.alloc(4);
  tail.writeUInt32BE(crc32(Buffer.concat([head.subarray(4), body])), 0);
  return Buffer.concat([head, body, tail]);
}

// 只换文本块，像素原样：丢掉 tEXt/zTXt/iTXt，在首个 IDAT 前写入新的 tEXt
function pngRetext(buf, texts) {
  if (!buf || buf.length < 8 || buf.readUInt32BE(0) !== 0x89504e47) throw new Error('不是 PNG');
  const parts = [buf.subarray(0, 8)];
  let off = 8, put = false;
  while (off + 8 <= buf.length) {
    const len = buf.readUInt32BE(off);
    const type = buf.toString('latin1', off + 4, off + 8);
    if (off + 12 + len > buf.length) break;
    const body = buf.subarray(off + 8, off + 8 + len);
    off += 12 + len;
    if (type === 'tEXt' || type === 'zTXt' || type === 'iTXt') continue;
    if (type === 'IDAT' && !put) {
      for (const kv of texts) parts.push(pngChunk('tEXt', Buffer.concat([Buffer.from(kv[0], 'latin1'), Buffer.from([0]), Buffer.from(String(kv[1]), 'utf8')])));
      put = true;
    }
    parts.push(pngChunk(type, body));
    if (type === 'IEND') break;
  }
  return Buffer.concat(parts);
}

function pngChunks(buf) {
  const out = [];
  if (buf.length < 8 || buf.readUInt32BE(0) !== 0x89504e47) return out;
  let off = 8;
  while (off + 8 <= buf.length) {
    const len = buf.readUInt32BE(off);
    const type = buf.toString('latin1', off + 4, off + 8);
    if (off + 12 + len > buf.length) break;
    if (type !== 'IDAT') out.push({ type, body: buf.subarray(off + 8, off + 8 + len) });
    if (type === 'IEND') break;
    off += 12 + len;
  }
  return out;
}

function pngText(chunks) {
  const t = {};
  for (const c of chunks) {
    if (c.type === 'tEXt' || c.type === 'zTXt' || c.type === 'iTXt') {
      const z = c.body.indexOf(0);
      if (z < 0) continue;
      const key = c.body.toString('latin1', 0, z);
      let val = '';
      if (c.type === 'tEXt') val = c.body.subarray(z + 1).toString('utf8');
      else if (c.type === 'zTXt') {
        try { val = zlib.inflateSync(c.body.subarray(z + 2)).toString('utf8'); } catch (e) { val = ''; }
      } else {
        // iTXt: 压缩标记 / 语言 / 译名 三段 0 分隔
        let p = z + 1;
        const comp = c.body[p]; p += 2;
        for (let i = 0; i < 2; i++) { const e = c.body.indexOf(0, p); p = e < 0 ? c.body.length : e + 1; }
        const raw = c.body.subarray(p);
        try { val = (comp ? zlib.inflateSync(raw) : raw).toString('utf8'); } catch (e) { val = raw.toString('utf8'); }
      }
      if (key) t[key] = val;
    }
  }
  return t;
}

// 标准「小番茄图片混淆」：2D 广义 Hilbert (Gilbert) 空间填充曲线 + 黄金比例偏移像素置换
function gilbert2d(width, height) {
  const coordinates = new Int32Array(width * height);
  let idx = 0;
  const sgn = (x) => (x > 0 ? 1 : (x < 0 ? -1 : 0));
  function generate2d(x, y, ax, ay, bx, by) {
    const w = Math.abs(ax + ay);
    const h = Math.abs(bx + by);
    const dax = sgn(ax), day = sgn(ay);
    const dbx = sgn(bx), dby = sgn(by);
    if (h === 1) {
      for (let i = 0; i < w; i++) { coordinates[idx++] = y * width + x; x += dax; y += day; }
      return;
    }
    if (w === 1) {
      for (let i = 0; i < h; i++) { coordinates[idx++] = y * width + x; x += dbx; y += dby; }
      return;
    }
    let ax2 = Math.floor(ax / 2), ay2 = Math.floor(ay / 2);
    let bx2 = Math.floor(bx / 2), by2 = Math.floor(by / 2);
    const w2 = Math.abs(ax2 + ay2), h2 = Math.abs(bx2 + by2);
    if (2 * w > 3 * h) {
      if ((w2 % 2) && (w > 2)) { ax2 += dax; ay2 += day; }
      generate2d(x, y, ax2, ay2, bx, by);
      generate2d(x + ax2, y + ay2, ax - ax2, ay - ay2, bx, by);
    } else {
      if ((h2 % 2) && (h > 2)) { bx2 += dbx; by2 += dby; }
      generate2d(x, y, bx2, by2, ax2, ay2);
      generate2d(x + bx2, y + by2, ax, ay, bx - bx2, by - by2);
      generate2d(
        x + (ax - dax) + (bx2 - dbx),
        y + (ay - day) + (by2 - dby),
        -bx2, -by2,
        -(ax - ax2), -(ay - ay2)
      );
    }
  }
  if (width >= height) generate2d(0, 0, width, 0, 0, height);
  else generate2d(0, 0, 0, height, width, 0);
  return coordinates;
}

function runFfmpegPipe(ffmpegCmd, args, inputBuf) {
  return new Promise((resolve, reject) => {
    const ch = spawn(ffmpegCmd, args, { windowsHide: true });
    const out = [], err = [];
    let size = 0;
    ch.stdout.on('data',d=>{ if ((size+=d.length)>96*1024*1024) ch.kill(); else out.push(d); });
    ch.stderr.on('data',d=>{if(err.length<10) err.push(d);});
    ch.stdin.on('error', reject);
    const timer = setTimeout(()=>ch.kill(),60000);
    ch.once('close',()=>clearTimeout(timer));

    ch.on('error', reject);
    ch.on('close', (code) => {
      if (code === 0) resolve(Buffer.concat(out));
      else reject(new Error(Buffer.concat(err).toString('utf8').trim() || ('ffmpeg exit ' + code)));
    });
    if (inputBuf) ch.stdin.end(inputBuf);
  });
}

async function tomatoTransform(ffmpegCmd, abs, mode) {
  if (!ffmpegCmd) throw new Error('缺少 ffmpeg，无法处理像素混淆');
  const pam = await runFfmpegPipe(ffmpegCmd, ['-v', 'error', '-i', abs, '-f', 'image2pipe', '-c:v', 'pam', '-pix_fmt', 'rgba', '-']);
  const hdrEnd = pam.indexOf('ENDHDR\n');
  if (hdrEnd < 0) throw new Error('图片解码失败');
  const hdrBuf = pam.subarray(0, hdrEnd + 7);
  const hdr = hdrBuf.toString('ascii');
  const wm = hdr.match(/WIDTH\s+(\d+)/), hm = hdr.match(/HEIGHT\s+(\d+)/);
  const w = wm ? Number(wm[1]) : 0, h = hm ? Number(hm[1]) : 0;
  if (!w || !h) throw new Error('读不出图片尺寸');
  const pix = pam.subarray(hdrEnd + 7);
  const n = w * h;
  if (pix.length < n * 4) throw new Error('像素数据不完整');
  if (n > 4194304) throw Error('混淆图片像素过多');
  const curve = gilbert2d(w, h);
  const offset = Math.round(((Math.sqrt(5) - 1) / 2) * n);
  const outPix = Buffer.allocUnsafe(n * 4);
  if (mode === 'obf') {
    for (let i = 0; i < n; i++) {
      const s = curve[i] * 4, d = curve[(i + offset) % n] * 4;
      outPix[d] = pix[s]; outPix[d + 1] = pix[s + 1]; outPix[d + 2] = pix[s + 2]; outPix[d + 3] = pix[s + 3];
    }
  } else {
    for (let i = 0; i < n; i++) {
      const s = curve[(i + offset) % n] * 4, d = curve[i] * 4;
      outPix[d] = pix[s]; outPix[d + 1] = pix[s + 1]; outPix[d + 2] = pix[s + 2]; outPix[d + 3] = pix[s + 3];
    }
  }
  return runFfmpegPipe(ffmpegCmd, ['-v', 'error', '-f', 'pam_pipe', '-i', '-', '-f', 'image2pipe', '-c:v', 'png', '-'], Buffer.concat([hdrBuf, outPix]));
}

function dimsFromPng(chunks) {
  const ih = chunks.find((c) => c.type === 'IHDR');
  if (!ih || ih.body.length < 8) return null;
  return { w: ih.body.readUInt32BE(0), h: ih.body.readUInt32BE(4) };
}

function dimsFromBuf(buf) {
  if (!buf || buf.length < 16) return null;
  // JPEG SOF0/SOF2
  if (buf[0] === 0xff && buf[1] === 0xd8) {
    let i = 2;
    while (i + 9 < buf.length) {
      if (buf[i] !== 0xff) { i++; continue; }
      const m = buf[i + 1];
      if (m === 0xc0 || m === 0xc1 || m === 0xc2) {
        return { h: buf.readUInt16BE(i + 5), w: buf.readUInt16BE(i + 7) };
      }
      if (m === 0xd8 || m === 0xd9 || m === 0x01 || (m >= 0xd0 && m <= 0xd7)) { i += 2; continue; }
      const len = buf.readUInt16BE(i + 2);
      if (len < 2) break;
      i += 2 + len;
    }
  }
  // WebP RIFF/WEBP
  if (buf.toString('ascii', 0, 4) === 'RIFF' && buf.toString('ascii', 8, 12) === 'WEBP') {
    const cc = buf.toString('ascii', 12, 16);
    if (cc === 'VP8X' && buf.length >= 30) {
      return {
        w: 1 + (buf[24] | (buf[25] << 8) | (buf[26] << 16)),
        h: 1 + (buf[27] | (buf[28] << 8) | (buf[29] << 16)),
      };
    }
    if (cc === 'VP8 ' && buf.length >= 30) {
      return { w: buf.readUInt16LE(26) & 0x3fff, h: buf.readUInt16LE(28) & 0x3fff };
    }
    if (cc === 'VP8L' && buf.length >= 25) {
      const b0 = buf[21], b1 = buf[22], b2 = buf[23], b3 = buf[24];
      return { w: 1 + (((b1 & 0x3f) << 8) | b0), h: 1 + (((b3 & 0x0f) << 10) | (b2 << 2) | ((b1 & 0xc0) >> 6)) };
    }
  }
  return null;
}

function fmtLocalDay(ms) {
  const d = new Date(ms);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

// 左侧目录严格按 YYYY-MM-DD 时间归档：路径里已有日期目录就沿用，非日期目录（如 manga/m4/测试目录）按文件修改日期归档
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
function dayOf(rel, mtimeMs) {
  const parts = String(rel || '').split('/');
  for (let i = 0; i < parts.length - 1; i++) {
    if (DAY_RE.test(parts[i])) return parts[i];
  }
  return fmtLocalDay(mtimeMs);
}

// 从正向提示词里提取建议标签（类似人物/特征、穿搭、风格）
const SUGGEST_RULES = [
  [/\belf ears?|pointy ears?|pointed ears?\b/i, '人物/精灵耳'],
  [/\bhorns?|ram horns?|demon horns?\b/i, '人物/角'],
  [/\bblonde hair|golden hair\b/i, '人物/金发'],
  [/\bblack hair\b/i, '人物/黑发'],
  [/\bwhite hair|silver hair\b/i, '人物/白发'],
  [/\bpurple hair|violet hair\b/i, '人物/紫发'],
  [/\bpink hair\b/i, '人物/粉发'],
  [/\bblue hair\b/i, '人物/蓝发'],
  [/\bred hair\b/i, '人物/红发'],
  [/\bbrown hair\b/i, '人物/棕发'],
  [/\btwin ?tails?|twintails?\b/i, '人物/双马尾'],
  [/\bponytail\b/i, '人物/马尾'],
  [/\blong hair\b/i, '人物/长发'],
  [/\bshort hair\b/i, '人物/短发'],
  [/\bpurple eyes?|violet eyes?|blue-purple eyes?\b/i, '人物/紫瞳'],
  [/\bblue eyes?\b/i, '人物/蓝瞳'],
  [/\bred eyes?\b/i, '人物/红瞳'],
  [/\bgreen eyes?\b/i, '人物/绿瞳'],
  [/\byellow eyes?|golden eyes?\b/i, '人物/金瞳'],
  [/\bsmile|smiling|gentle.*smile|grin\b/i, '人物/笑容'],
  [/\bblush\b/i, '人物/脸红'],
  [/\bcat ears?|animal ears?|bunny ears?|rabbit ears?\b/i, '人物/兽耳'],
  [/\bglasses\b/i, '穿搭/眼镜'],
  [/\bmini ?skirt|pleated skirt|short skirt\b/i, '穿搭/短裙'],
  [/\bdress|one-piece\b/i, '穿搭/连衣裙'],
  [/\bswimsuit|bikini\b/i, '穿搭/泳装'],
  [/\bstockings?|thighhighs?|pantyhose\b/i, '穿搭/丝袜'],
  [/\bschool uniform|serafuku\b/i, '穿搭/制服'],
  [/\bmaid\b/i, '穿搭/女仆'],
  [/\bkimono|yukata|hanfu\b/i, '穿搭/传统服饰'],
  [/\bbow ?tie|necktie|ribbon\b/i, '穿搭/领带'],
  [/\bhair ornament|hairpin|hair ribbon|hat|witch hat\b/i, '穿搭/发饰'],
  [/\bcardigan|sweater|knit\b/i, '穿搭/针织'],
  [/\blineart|sketch|monochrome\b/i, '风格/线稿'],
  [/\bwatercolor|ink wash|painting\b/i, '风格/手绘'],
  [/\bcyberpunk|neon\b/i, '风格/赛博'],
  [/\bnight|moonlight|starry\b/i, '场景/夜景'],
  [/\brain|rainy|umbrella\b/i, '场景/雨景'],
  [/\bindoors?|bedroom|classroom|room\b/i, '场景/室内'],
  [/\boutdoors?|beach|sky|forest|street\b/i, '场景/室外'],
];
function suggestTagsFromPrompt(pos) {
  const s = String(pos || '');
  if (!s) return [];
  const out = [];
  for (const [re, label] of SUGGEST_RULES) {
    if (re.test(s)) out.push(label);
  }
  return out;
}

function extractLorasFromGraph(nodes) {
  const out = [];
  const seen = new Set();
  const push = (name, strength) => {
    const nm = String(name || '').trim();
    if (!nm || nm === 'None') return;
    const st = Number(strength);
    const val = Number.isFinite(st) ? Math.round(st * 1000) / 1000 : 1;
    const k = nm.toLowerCase() + '@' + val;
    if (seen.has(k)) return;
    seen.add(k);
    out.push({ name: nm, strength: val });
  };
  for (const n of nodes) {
    const ct = String(n.class_type || '');
    const inp = n.inputs || {};
    // WWYLoraStack: inputs.lora_stack = '{"loras":[{"name":"...","strength":0.8}]}'
    if (typeof inp.lora_stack === 'string' && inp.lora_stack.trim().startsWith('{')) {
      try {
        const parsed = JSON.parse(inp.lora_stack);
        const list = Array.isArray(parsed.loras) ? parsed.loras : (Array.isArray(parsed) ? parsed : []);
        for (const it of list) {
          if (!it || it.enabled === false || it.on === false) continue;
          push(it.name || it.lora || it.file, it.strength ?? it.weight ?? it.strength_model ?? 1);
        }
      } catch (e) {}
    }
    // LoraLoader / LoraLoaderModelOnly
    if (/LoraLoader/i.test(ct) && typeof inp.lora_name === 'string') {
      push(inp.lora_name, inp.strength_model ?? inp.strength ?? inp.strength_clip ?? 1);
    }
    // Power Lora Loader (rgthree): lora_1 = { on: true, lora: '...', strength: 0.8 }
    if (/Power Lora|Lora.*Stack/i.test(ct)) {
      for (const [k, v] of Object.entries(inp)) {
        if (/^lora_\d+$/i.test(k) && v && typeof v === 'object') {
          if (v.on === false) continue;
          push(v.lora || v.name, v.strength ?? v.strengthTwo ?? 1);
        } else if (/^lora_name_(\d+)$/i.test(k) && typeof v === 'string') {
          const idx = k.match(/(\d+)$/)[1];
          const sw = inp['switch_' + idx];
          if (sw === 'Off' || sw === false) continue;
          push(v, inp['model_weight_' + idx] ?? inp['lora_wt_' + idx] ?? 1);
        }
      }
    }
  }
  return out;
}

function detectWorkflowType(nodes, ki) {
  const hasType = (re) => nodes.some((n) => re.test(String(n.class_type || '')));
  const hasLoadImg = hasType(/^LoadImage|LoadImageMask$/i);
  const hasInpaint = hasType(/Inpaint|SetLatentNoiseMask/i);
  const hasUpscale = hasType(/Upscale/i);
  const hasVaeEnc = hasType(/VAEEncode/i);
  const hasEdit = hasType(/QwenImage|ImageEdit|Kontext/i);
  const denoise = ki && ki.denoise !== undefined ? Number(ki.denoise) : 1;
  if (hasInpaint) return '局部重绘';
  if (hasLoadImg && hasEdit) return '图像编辑';
  if (hasLoadImg && (hasVaeEnc || (Number.isFinite(denoise) && denoise < 0.99))) {
    return hasUpscale ? '图生图 · 放大' : '图生图';
  }
  if (hasType(/KSampler|SamplerCustom|Sampler$/i)) {
    return hasUpscale ? '文生图 · 放大' : '文生图';
  }
  return '';
}

// 从 ComfyUI 的 prompt(API json) 里挑出参数
function deriveFromPrompt(raw) {
  let g;
  try { g = JSON.parse(raw); } catch (e) { return null; }
  const nodes = Object.values(g || {}).filter((n) => n && typeof n === 'object');
  const byType = (re) => nodes.find((n) => re.test(String(n.class_type || '')));
  const txtOf = (link, isNeg = false, depth = 0) => {
    if (depth > 5 || !Array.isArray(link)) return '';
    const n = g[String(link[0])];
    if (!n || !n.inputs) return '';
    const keys = isNeg
      ? ['negative_prompt', 'text_negative', 'neg_prompt', 'text', 'string', 'prompt']
      : ['text', 'string', 'prompt', 'text_positive', 'text_g'];
    for (const k of keys) {
      if (typeof n.inputs[k] === 'string' && n.inputs[k].trim()) return n.inputs[k];
      if (Array.isArray(n.inputs[k])) {
        const sub = txtOf(n.inputs[k], isNeg, depth + 1);
        if (sub) return sub;
      }
    }
    if (Array.isArray(n.inputs.conditioning)) return txtOf(n.inputs.conditioning, isNeg, depth + 1);
    return '';
  };

  const ks = byType(/KSampler|SamplerCustom|Sampler$/i);
  const ki = ks && ks.inputs ? ks.inputs : {};
  const unet = byType(/^UNETLoader$/);
  const ckpt = byType(/CheckpointLoader/i);
  const vae = byType(/VAELoader/);
  const clip = byType(/CLIPLoader/);
  const lat = byType(/Empty.*Latent|LatentImage/i);

  const model = (unet && unet.inputs && unet.inputs.unet_name)
    || (ckpt && ckpt.inputs && ckpt.inputs.ckpt_name) || '';
  let positive = txtOf(ki.positive, false);
  const sameCondNode = Array.isArray(ki.positive) && Array.isArray(ki.negative) && String(ki.positive[0]) === String(ki.negative[0]);
  let negative = '';
  if (sameCondNode) {
    const n = g[String(ki.negative[0])];
    if (n && n.inputs) {
      for (const k of ['negative_prompt', 'text_negative', 'neg_prompt']) {
        if (typeof n.inputs[k] === 'string' && n.inputs[k].trim()) { negative = n.inputs[k]; break; }
      }
    }
  } else {
    negative = txtOf(ki.negative, true);
  }
  if (!positive) {
    const enc = nodes.filter((n) => /CLIPTextEncode/i.test(String(n.class_type || '')));
    if (enc[0]) positive = enc[0].inputs.text || '';
    if (enc[1]) negative = enc[1].inputs.text || '';
  }
  const seed = ki.seed !== undefined ? ki.seed : ki.noise_seed;
  const loras = extractLorasFromGraph(nodes);
  const workflowName = detectWorkflowType(nodes, ki);
  return {
    positive, negative,
    model,
    vae: (vae && vae.inputs && vae.inputs.vae_name) || '',
    clip: (clip && clip.inputs && clip.inputs.clip_name) || '',
    steps: ki.steps !== undefined ? ki.steps : null,
    cfg: ki.cfg !== undefined ? ki.cfg : null,
    seed: seed !== undefined ? seed : null,
    sampler: ki.sampler_name || '',
    scheduler: ki.scheduler || '',
    denoise: ki.denoise !== undefined ? ki.denoise : null,
    latent: lat && lat.inputs ? { w: lat.inputs.width, h: lat.inputs.height } : null,
    loras,
    workflowName,
    nodeCount: nodes.length,
  };
}

function parseA1111(raw) {
  const out = { positive: '', negative: '', steps: null, cfg: null, seed: null, sampler: '', scheduler: '', model: '', loras: [], workflowName: '文生图' };
  const neg = raw.indexOf('Negative prompt:');
  let head = raw;
  if (neg >= 0) {
    out.positive = raw.slice(0, neg).trim();
    head = raw.slice(neg + 16);
  } else {
    out.positive = raw.split(/\n(?=Steps:)/)[0].trim();
  }
  const lastLine = (head.split('\n').find((l) => /^Steps:/.test(l.trim())) || '').trim();
  const kv = {};
  lastLine.replace(/([A-Za-z ]+):\s*([^,]+)/g, (m, k, v) => { kv[k.trim()] = v.trim(); return m; });
  if (neg >= 0) out.negative = (head.split(/\n(?=Steps:)/)[0] || '').trim();
  out.steps = kv.Steps ? Number(kv.Steps) : null;
  out.cfg = kv['CFG scale'] ? Number(kv['CFG scale']) : null;
  out.seed = kv.Seed ? Number(kv.Seed) : null;
  out.sampler = kv.Sampler || '';
  out.scheduler = kv.Scheduler || '';
  out.model = kv.Model || '';
  const loras = [];
  out.positive.replace(/<lora:([^:>]+):([^>]+)>/gi, (_, n, w) => { loras.push({ name: n.trim(), strength: Number.isFinite(+w) ? +w : 1 }); return ''; });
  out.loras = loras;
  return out;
}

function parseListMeta(head) {
  if (!head.length) return {};
  const chunks = pngChunks(head);
  const dims = dimsFromPng(chunks) || dimsFromBuf(head);
  const text = pngText(chunks);
  let d = null;
  if (text.prompt) d = deriveFromPrompt(text.prompt);
  else if (text.parameters) d = parseA1111(text.parameters);
  const meta = {
    w: dims ? dims.w : null,
    h: dims ? dims.h : null,
    hasPrompt: !!(text.prompt || text.parameters || text.workflow),
    ...(d || {}),
  };
  if (!meta.w && d && d.latent) { meta.w = d.latent.w; meta.h = d.latent.h; }
  return meta;
}

function walk(root) {
  const out = [];
  const stack = [''];
  while (stack.length) {
    const rel = stack.pop();
    const abs = path.join(root, rel);
    let ents = [];
    try { ents = fs.readdirSync(abs, { withFileTypes: true }); } catch (e) { continue; }
    for (const e of ents) {
      const r = rel ? rel + '/' + e.name : e.name;
      if (e.isDirectory()) {
        if (!SKIP_DIR.test(e.name)) stack.push(r);
      } else if (IMG_RE.test(e.name)) {
        out.push(r);
      }
    }
  }
  return out;
}

function readImage(abs) { if(fs.statSync(abs).size>64*1048576) throw Error('图片过大'); return fs.readFileSync(abs); }
import {atomic,childPath,requestObject} from './http-guards.mjs';

function safeJoin(root, rel) {
  try {
    if (!IMG_RE.test(rel) || String(rel).includes('\\')) return null;
    const abs = childPath(root,rel);
    const st = fs.statSync(abs,{throwIfNoEntry:false});
    return st && !st.isFile() ? null : abs;
  } catch { return null; }

}

export function createGallery({ root, dataDir, send, body, ffmpegCmd }) {
  const cache = new Map();
  const thumbDir = path.join(dataDir, 'gallery-thumbs');
  const favFile = path.join(dataDir, 'gallery-fav.json');
  try { fs.mkdirSync(thumbDir, { recursive: true }); } catch (e) {}

  // List rows never need full prompt text or workflows. Keep only their display fields.
  const listWorkers = 12;
  const maxRows = 32768;
  const pendingHeads = new Map();
  async function readListMeta(rel, abs, st) {
    const hit = cache.get(rel);
    if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) return hit.meta;
    const pending = pendingHeads.get(rel);
    if (pending && pending.mtimeMs === st.mtimeMs && pending.size === st.size) return pending.work;
    const work = (async () => {
      let handle;
      try {
        handle = await fs.promises.open(abs, 'r');
        const buf = Buffer.allocUnsafe(Math.min(HEAD_BYTES, st.size));
        const { bytesRead } = await handle.read(buf, 0, buf.length, 0);
        const { w,h,model,steps,cfg,seed,sampler,scheduler,hasPrompt } = parseListMeta(buf.subarray(0,bytesRead));
        const meta = { w,h,model,steps,cfg,seed,sampler,scheduler,hasPrompt };
        if (bytesRead === buf.length && pendingHeads.get(rel)?.work === work &&
            [model,steps,cfg,seed,sampler,scheduler].every(v=>v==null || typeof v==='number' || (typeof v==='string' && v.length<=1024))) {
          if (cache.size >= maxRows && !cache.has(rel)) cache.delete(cache.keys().next().value);
          cache.set(rel, {mtimeMs:st.mtimeMs, size:st.size, meta});
        }
        return meta;
      } catch { return {}; }
      finally { if (handle) await handle.close().catch(()=>{}); }
    })();
    pendingHeads.set(rel, {mtimeMs:st.mtimeMs, size:st.size, work});
    try { return await work; }
    finally { if (pendingHeads.get(rel)?.work === work) pendingHeads.delete(rel); }
  }

  async function scanRows(rels, dir, kw, favs, workers, covers) {
    const rows = new Array(rels.length);
    let cursor = 0;
    async function worker() {
      while (cursor < rels.length) {
        const i = cursor++, rel = rels[i], abs = path.join(root,rel);
        let st;
        try { st = await fs.promises.stat(abs); } catch { continue; }
        const day = dayOf(rel, st.mtimeMs);
        const row = rows[i] = {rel,st,day};
        if (covers || (dir && dir!==day) || (kw && !rel.toLowerCase().includes(kw)) || (favs && !favs.has(rel))) continue;
        row.meta = await readListMeta(rel,abs,st);
      }
    }
    await Promise.all(Array.from({length:Math.min(workers,rels.length)}, worker));
    return rows;
  }

  // Missing files may be initialized. An unreadable or malformed file must never
  // be silently replaced by an empty collection during an edit.
  function readMap(file, strict) {
    try {
      const obj=JSON.parse(fs.readFileSync(file,'utf8'));
      if(obj && typeof obj==='object' && !Array.isArray(obj))return obj;
      throw Error('格式错误');
    } catch(e) {
      if(strict && e.code!=='ENOENT')throw Error(path.basename(file)+' 读取失败，已保留原文件');
      return {};
    }
  }
  function favSet(strict=false) {
    const data=readMap(favFile,strict);
    if(strict && fs.existsSync(favFile) && (!Array.isArray(data.list) || data.list.some(x=>typeof x!=='string')))
      throw Error('收藏文件格式错误，已停止保存');
    return new Set(Array.isArray(data.list)?data.list:[]);
  }
  const tagFile = path.join(dataDir, 'gallery-meta.json');
  const tagAll=(strict=false)=>readMap(tagFile,strict);
  // Serialized, synchronous commits: restore already-written metadata if a
  // subsequent write fails. Each file is atomically replaced.
  function commitMeta(changes) {
    const written=[];
    try {
      for(const [file,value] of changes){
        const before=fs.existsSync(file)?fs.readFileSync(file):null;
        atomic(file,JSON.stringify(value,null,2));
        written.push([file,before]);
      }
    } catch(e) {
      let rollback=true;
      for(const [file,prior] of written.reverse()){
        try { if(prior===null)fs.unlinkSync(file);else atomic(file,prior); }
        catch { rollback=false; }
      }
      throw Error(rollback?'图库信息写入失败，请检查磁盘空间和写入权限':'图库信息回滚不完整，请检查图库数据');
    }
  }

  // ===== 本地 NSFW 检测引擎（ONNX MobileNetV2，全本地推理） =====
  const nsfwFile = path.join(dataDir, 'gallery-nsfw.json');
  const nsfwWorkerScript = path.join(GALLERY_HERE, 'nsfw_worker.py');
  function findNsfwModel() {
    const cands = [
      process.env.LORA_MENU_NSFW_MODEL,
      path.join(dataDir, 'models', 'nsfw', 'nsfwjs.onnx'),
      path.join(GALLERY_HERE, 'models', 'nsfw', 'nsfwjs.onnx'),
    ].filter(Boolean);
    for (const c of cands) {
      try { if (fs.existsSync(c)) return c; } catch (e) {}
    }
    return '';
  }
  function findNsfwPython() {
    const cands = [
      process.env.LORA_MENU_PYTHON,
      'C:\\ComfyUI\\python\\python.exe',
      'python',
    ].filter(Boolean);
    for (const c of cands) {
      if (c === 'python') return c;
      try { if (fs.existsSync(c)) return c; } catch (e) {}
    }
    return 'python';
  }
  const nsfwModelPath = findNsfwModel();
  const nsfwPyPath = findNsfwPython();

  let classificationReadFailed=false;
  function loadNsfwState() {
    const def = { mode: 'blur', threshold: 0.6, modelTier: 'mobilenetv2', initialized: false, scores: {}, overrides: {} };
    try {
      const o = JSON.parse(fs.readFileSync(nsfwFile, 'utf8'));
      if (o && typeof o === 'object' && !Array.isArray(o) &&
          ['scores','overrides'].every(k=>!(k in o)||(o[k] && typeof o[k]==='object' && !Array.isArray(o[k])))) {
        const mode = ['hide', 'blur', 'show'].includes(o.mode) ? o.mode : 'blur';
        const thr = Number(o.threshold);
        return {
          mode,
          threshold: Number.isFinite(thr) ? Math.max(0.05, Math.min(0.95, Math.round(thr * 100) / 100)) : 0.6,
          modelTier: String(o.modelTier || 'mobilenetv2'),
          initialized: !!o.initialized,
          scores: (o.scores && typeof o.scores === 'object' && !Array.isArray(o.scores)) ? o.scores : {},
          overrides: (o.overrides && typeof o.overrides === 'object' && !Array.isArray(o.overrides)) ? o.overrides : {},
        };
      }
      classificationReadFailed=true;
    } catch (e) {classificationReadFailed=e.code!=='ENOENT';}
    return def;
  }
  const nsfwState = loadNsfwState();
  function persistClassification(next, changes=[]) {
    if(classificationReadFailed)throw Error('图库分类文件读取失败，请修复后重新加载');
    commitMeta([...changes,[nsfwFile,next]]);
    Object.assign(nsfwState,next);
  }
  function saveNsfwState() {
    try { persistClassification(nsfwState); }
    catch(e){ nsfwJob.error=e.message; }
  }

  const nsfwJob = { running: false, done: 0, total: 0, error: '', startedAt: 0, finishedAt: 0 };

  function nsfwEval(rel, tagRow) {
    const hasOv = Object.prototype.hasOwnProperty.call(nsfwState.overrides, rel);
    const scObj = nsfwState.scores[rel];
    const score = (scObj && typeof scObj.score === 'number') ? scObj.score : null;
    if (hasOv) {
      return { nsfw: !!nsfwState.overrides[rel], nsfwScore: score, nsfwManual: true };
    }
    if (score !== null) {
      return { nsfw: score >= nsfwState.threshold, nsfwScore: score, nsfwManual: false };
    }
    return { nsfw: !!(tagRow && tagRow.nsfw), nsfwScore: null, nsfwManual: !!(tagRow && tagRow.nsfw) };
  }

  function nsfwCounts(rels) {
    const listRels = rels || walk(root);
    let nsfwCount = 0, safeCount = 0, unscoredCount = 0;
    const thr = nsfwState.threshold;
    for (const rel of listRels) {
      const hasOv = Object.prototype.hasOwnProperty.call(nsfwState.overrides, rel);
      if (hasOv) {
        if (nsfwState.overrides[rel]) nsfwCount++; else safeCount++;
        continue;
      }
      const sc = nsfwState.scores[rel];
      if (sc && typeof sc.score === 'number') {
        if (sc.score >= thr) nsfwCount++; else safeCount++;
      } else {
        unscoredCount++;
      }
    }
    return {
      totalFiles: listRels.length,
      nsfwCount,
      safeCount,
      scoredCount: nsfwCount + safeCount,
      unscoredCount,
      overrideCount: Object.keys(nsfwState.overrides).length,
    };
  }

  function nsfwStatus(rels) {
    const c = nsfwCounts(rels);
    const available = !!(nsfwModelPath && fs.existsSync(nsfwModelPath) && fs.existsSync(nsfwWorkerScript));
    return {
      ok: true,
      available,
      engineError: available ? '' : (!nsfwModelPath ? '缺少 nsfwjs.onnx 模型文件' : '缺少 nsfw_worker.py'),
      mode: nsfwState.mode,
      threshold: nsfwState.threshold,
      modelTier: nsfwState.modelTier,
      initialized: nsfwState.initialized,
      running: nsfwJob.running,
      done: nsfwJob.running ? nsfwJob.done : c.scoredCount,
      total: nsfwJob.running ? nsfwJob.total : c.totalFiles,
      error: nsfwJob.error || '',
      ...c,
    };
  }

  function existingThumbFor(rel, st) {
    for (const w of [360, 520, 140]) {
      const key = crypto.createHash('sha1').update(rel + ':' + st.mtimeMs + ':' + w).digest('hex') + '.jpg';
      const p = path.join(thumbDir, key);
      if (fs.existsSync(p)) return p;
    }
    return '';
  }

  function nsfwStartScan(force = false) {
    if (nsfwJob.running) return nsfwStatus();
    if (!nsfwModelPath || !fs.existsSync(nsfwModelPath) || !fs.existsSync(nsfwWorkerScript)) {
      nsfwJob.error = '本地检测模型或脚本不可用';
      return nsfwStatus();
    }
    const allRels = walk(root);
    const alive = new Set(allRels);
    // 顺手清理已经删除文件的旧分数记录
    for (const k of Object.keys(nsfwState.scores)) {
      if (!alive.has(k)) delete nsfwState.scores[k];
    }
    const jobs = [];
    for (const rel of allRels) {
      const abs = path.join(root, rel);
      let st;
      try { st = fs.statSync(abs); } catch (e) { continue; }
      const old = nsfwState.scores[rel];
      if (!force && old && old.mtime === st.mtimeMs && old.size === st.size && Object.hasOwn(old,'score')) {
        continue;
      }
      jobs.push({ rel, file: abs, thumb: existingThumbFor(rel, st), mtime: st.mtimeMs, size: st.size });
    }
    nsfwState.initialized = true;
    if (!jobs.length) {
      nsfwJob.running = false;
      nsfwJob.done = allRels.length;
      nsfwJob.total = allRels.length;
      nsfwJob.error = '';
      saveNsfwState();
      return nsfwStatus(allRels);
    }

    const baseDone = allRels.length - jobs.length;
    nsfwJob.running = true;
    nsfwJob.done = baseDone;
    nsfwJob.total = allRels.length;
    nsfwJob.error = '';
    nsfwJob.startedAt = Date.now();
    const metaByRel = new Map(jobs.map((x) => [x.rel, { mtime: x.mtime, size: x.size }]));

    const child = spawn(nsfwPyPath, [nsfwWorkerScript], {
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });
    let buf = '';
    let errBuf = '';
    let batchCount = 0;

    child.stdout.setEncoding('utf8');
    const stop = () => child.kill();
    process.once('exit',stop);
    const timer = setTimeout(stop,180000);
    child.once('close',()=>{clearTimeout(timer); process.off('exit',stop);});
    child.stdin.on('error',stop);
    child.stdout.on('data', (chunk) => {
      timer.refresh();
      buf += chunk.toString('utf8');
      let nl;
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue;
        try {
          const msg = JSON.parse(line);
          if (msg.type === 'batch' && Array.isArray(msg.results)) {
            for (const r of msg.results) {
              const m = metaByRel.get(r.rel) || { mtime: 0, size: 0 };
              nsfwState.scores[r.rel] = { score: Number.isFinite(r.score) ? r.score : null, mtime: m.mtime, size: m.size };
            }
            nsfwJob.done = Math.min(nsfwJob.total, baseDone + (Number(msg.done) || 0));
            batchCount++;
            if (batchCount % 4 === 0) saveNsfwState();
          } else if (msg.type === 'error') {
            nsfwJob.error = String(msg.error || 'worker error');
          }
        } catch (e) {}
      }
    });

    child.stderr.on('data', (chunk) => {
      errBuf += chunk.toString('utf8');
      if (errBuf.length > 1500) errBuf = errBuf.slice(-1500);
    });

    child.on('error', (err) => {
      nsfwJob.running = false;
      nsfwJob.error = String(err.message || err);
      saveNsfwState();
    });

    child.on('close', (code) => {
      nsfwJob.running = false;
      nsfwJob.finishedAt = Date.now();
      if (code !== 0 && !nsfwJob.error) {
        nsfwJob.error = (errBuf.trim().split(/\r?\n/).pop() || ('exit ' + code));
      } else if (code === 0) {
        nsfwJob.done = nsfwJob.total;
      }
      saveNsfwState();
    });

    const payload = JSON.stringify({
      model: nsfwModelPath,
      batch_size: 16,
      items: jobs.map(({ rel, file, thumb }) => ({ rel, file, thumb })),
    });
    try { child.stdin.end(payload, 'utf8'); } catch (e) {}
    saveNsfwState();
    return nsfwStatus(allRels);
  }

  async function list(q) {
    const dir = q.get('dir') || '';
    const kw = (q.get('q') || '').trim().toLowerCase();
    const sort = q.get('sort') || 'new';
    const fav = q.get('fav') === '1';
    const model = q.get('model') || '';
    const sampler = q.get('sampler') || '';
    const allRels = walk(root);
    const workers = [4,8,12,16].includes(Number(q.get('parallel'))) ? Number(q.get('parallel')) : listWorkers;
    const covers = [8,120].includes(Number(q.get('covers'))) ? Number(q.get('covers')) : 0;
    const rows = await scanRows(allRels,dir,kw,fav ? favSet() : null,workers,covers);
    if (covers) {
      const items=rows.filter(Boolean).sort((a,b)=>b.st.mtimeMs-a.st.mtimeMs).slice(0,covers)
        .map(({rel})=>({rel,name:path.basename(rel)}));
      return {items};
    }
    const favs = favSet();
    const tags = tagAll();
    const dirs = new Map();
    const items = [];
    let totalAll = 0;
    let hasUnscored = false;
    // Consume in walk order to preserve stable sorting for equal timestamps.
    for (const row of rows) {
      if (!row) continue;
      const {rel,st,day,meta} = row;
      totalAll++;
      dirs.set(day, (dirs.get(day) || 0) + 1);
      const oldSc = nsfwState.scores[rel];
      if (!oldSc || oldSc.mtime !== st.mtimeMs || oldSc.size !== st.size) hasUnscored = true;
      if (!meta || (fav && !favs.has(rel))) continue;
      if (model && meta.model !== model) continue;
      if (sampler && meta.sampler !== sampler) continue;
      const ev = nsfwEval(rel, tags[rel]);
      items.push({
        rel,
        name: path.basename(rel),
        ext: path.extname(rel).replace(/^\./, '').toUpperCase() || 'IMG',
        dir: rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/')) : '',
        day,
        mtime: st.mtimeMs,
        size: st.size,
        w: meta.w || null,
        h: meta.h || null,
        model: meta.model || '',
        steps: meta.steps ?? null,
        cfg: meta.cfg ?? null,
        seed: meta.seed ?? null,
        sampler: meta.sampler || '',
        scheduler: meta.scheduler || '',
        hasPrompt: !!meta.hasPrompt,
        fav: favs.has(rel),
        mark: (tags[rel] && tags[rel].mark) || '',
        nsfw: ev.nsfw,
        nsfwScore: ev.nsfwScore,
        nsfwManual: ev.nsfwManual,
        cats: (tags[rel] && tags[rel].cats) || [],
        tags: (tags[rel] && tags[rel].tags) || [],
      });
    }
    if (nsfwState.initialized && hasUnscored && !nsfwJob.running && Date.now() - (nsfwJob.finishedAt || 0) > 60000) {
      nsfwStartScan(false);
    }
    items.sort((a, b) => (sort === 'old' ? a.mtime - b.mtime : sort === 'name' ? a.name.localeCompare(b.name) : b.mtime - a.mtime));
    return {
      root,
      total: items.length,
      totalAll,
      dirs: [...dirs.entries()].map(([name, count]) => ({ name, count })).sort((a, b) => b.name.localeCompare(a.name)),
      nsfw: nsfwStatus(allRels),
      items,
    };
  }

  function detail(rel) {
    const abs = safeJoin(root, rel);
    if (!abs || !fs.existsSync(abs)) return null;
    const st = fs.statSync(abs);
    const head = readHead(abs, 512 * 1024);
    const chunks = pngChunks(head);
    const text = pngText(chunks);
    const dims = dimsFromPng(chunks) || dimsFromBuf(head);
    let d = null;
    let source = '';
    if (text.prompt) { d = deriveFromPrompt(text.prompt); source = 'comfyui'; }
    else if (text.parameters) { d = parseA1111(text.parameters); source = 'a1111'; }
    let workflowName = (d && d.workflowName) || '';
    if (!workflowName && text.workflow) {
      try {
        const wf = JSON.parse(text.workflow);
        const ks = (wf.nodes || []).find((n) => /KSampler/i.test(n.type || ''));
        workflowName = ks ? '文生图' : '';
      } catch (e) {}
    }
    const tagRow = tagAll()[rel] || {};
    const ev = nsfwEval(rel, tagRow);
    const pos = (d && d.positive) || '';
    return {
      rel,
      name: path.basename(rel),
      dir: rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/')) : '',
      day: dayOf(rel, st.mtimeMs),
      mtime: st.mtimeMs,
      size: st.size,
      w: dims ? dims.w : (d && d.latent ? d.latent.w : null),
      h: dims ? dims.h : (d && d.latent ? d.latent.h : null),
      source,
      fav: favSet().has(rel),
      mark: tagRow.mark || '',
      nsfw: ev.nsfw,
      nsfwScore: ev.nsfwScore,
      nsfwManual: ev.nsfwManual,
      cats: tagRow.cats || [],
      tags: tagRow.tags || [],
      suggestTags: suggestTagsFromPrompt(pos),
      rawPrompt: text.prompt || '',
      rawWorkflow: text.workflow || '',
      rawParameters: text.parameters || '',
      ...(d || { positive: '', negative: '', loras: [] }),
      workflowName,
    };
  }

  const thumbInflight = new Map();
  const thumbQueue = [];
  let thumbAct = 0;
  function pumpThumb() {
    while (thumbAct < 4 && thumbQueue.length) {
      const job = thumbQueue.shift();
      thumbAct++;
      execFile(ffmpegCmd, ['-threads', '2', '-y', '-v', 'error', '-i', job.abs, '-vf', `scale=${job.width}:-1`, '-q:v', '5', job.out], { timeout: 25000, windowsHide: true }, (err) => {
        thumbAct--;
        const cbs = thumbInflight.get(job.key) || [];
        thumbInflight.delete(job.key);
        const ok = !err && fs.existsSync(job.out);
        for (const fn of cbs) fn(ok ? null : (err || new Error('thumb fail')), ok ? job.out : null);
        pumpThumb();
      });
    }
  }

  function thumb(abs, rel, st, width, cb) {
    const key = crypto.createHash('sha1').update(rel + ':' + st.mtimeMs + ':' + st.size + ':' + width).digest('hex') + '.jpg';
    const out = path.join(thumbDir, key);
    if (fs.existsSync(out)) return cb(null, out);
    if (!ffmpegCmd) return cb(new Error('no ffmpeg'));
    const list = thumbInflight.get(key);
    if (thumbQueue.length >= 128 || list?.length >= 32) return cb(Error('队列已满'));
    if (list) { list.push(cb); return; }
    thumbInflight.set(key, [cb]);
    thumbQueue.push({ key, abs, width, out });
    pumpThumb();
  }

  return async function handle(req,res,p,u) {
    try {return await dispatch(req,res,p,u);}
    catch(e){
      if(req.method!=='POST'||res.headersSent)throw e;
      const code=e instanceof SyntaxError ? 400 : 500;
      send(res,code,JSON.stringify({ok:false,error:code===400?'请求格式错误':String(e.message||'图库操作失败')}));
      return true;
    }
  };
  async function dispatch(req, res, p, u) {
    if (!p.startsWith('/api/gallery/')) return false;
    const q = u.searchParams;

    // 写接口先校验 HTTP 方法（不再允许 GET/任意方法触发写操作）。
    const GALLERY_POST_ONLY = new Set(['/api/gallery/delete', '/api/gallery/trash-restore', '/api/gallery/trash-purge', '/api/gallery/trash-empty', '/api/gallery/fav', '/api/gallery/reveal', '/api/gallery/nsfw/config', '/api/gallery/nsfw/scan', '/api/gallery/nsfw/override', '/api/gallery/tag', '/api/gallery/cliptext', '/api/gallery/downloadclean', '/api/gallery/clip', '/api/gallery/open', '/api/gallery/saveas', '/api/gallery/obf', '/api/gallery/deobf']);
    const GALLERY_GET_ONLY = new Set(['/api/gallery/list', '/api/gallery/meta', '/api/gallery/trash', '/api/gallery/cats', '/api/gallery/nsfw/status']);
    if (GALLERY_POST_ONLY.has(p) && req.method !== 'POST') return send(res, 405, JSON.stringify({ ok: false, error: 'method not allowed' })), true;
    if (GALLERY_GET_ONLY.has(p) && req.method !== 'GET' && req.method !== 'HEAD') return send(res, 405, JSON.stringify({ ok: false, error: 'method not allowed' })), true;

    // 远程会话只有读权限：所有会改文件/写数据的 gallery 接口都仅限本机。
    if (req.seraphRemoteReadOnly) {
      const remoteAllowed = req.method === 'GET' || req.method === 'HEAD';
      const remoteSafeRead = p === '/api/gallery/list' || p === '/api/gallery/meta' || p === '/api/gallery/trash' || p === '/api/gallery/cats' || p === '/api/gallery/nsfw/status' || p === '/api/gallery/view-state' || p === '/api/gallery/file' || p === '/api/gallery/thumb' || p.startsWith('/api/gallery/file/') || p.startsWith('/api/gallery/thumb/');
      if (!remoteAllowed || !remoteSafeRead) return send(res, 403, JSON.stringify({ ok: false, error: '该操作仅限电脑本机使用', code: 'LOCAL_ONLY' })), true;
    }

    if (p === '/api/gallery/list') {
      const d = await list(q);
      const json = JSON.stringify(d);
      if (q.get('versioned') !== '1') return send(res, 200, json), true;
      const version = crypto.createHash('sha256').update(json).digest('hex');
      const payload = q.get('since') === version
        ? JSON.stringify({ unchanged:true, version })
        : '{"version":"' + version + '",' + json.slice(1);
      return send(res, 200, payload), true;
    }

    if (p === '/api/gallery/view-state') {
      const vsFile = path.join(dataDir, 'gallery-view-state.json');
      const readVS = () => {
        try {
          const obj = JSON.parse(fs.readFileSync(vsFile, 'utf8'));
          return (obj && typeof obj === 'object') ? obj : {};
        } catch (e) { return {}; }
      };
      if (req.method === 'GET') {
        const cur = readVS();
        return send(res, 200, JSON.stringify({
          ok: true,
          dir: String(cur.dir || ''),
          fav: !!cur.fav,
          sort: String(cur.sort || 'new'),
          model: String(cur.model || ''),
          sampler: String(cur.sampler || ''),
          scrolls: (cur.scrolls && typeof cur.scrolls === 'object' && !Array.isArray(cur.scrolls)) ? cur.scrolls : {},
        })), true;
      }
      if (req.method === 'POST') {
        try {
          const j = requestObject(await body(req));
          const cur = readVS();
          const next = {
            dir: j && Object.prototype.hasOwnProperty.call(j, 'dir') ? String(j.dir || '') : String(cur.dir || ''),
            fav: j && Object.prototype.hasOwnProperty.call(j, 'fav') ? !!j.fav : !!cur.fav,
            sort: j && Object.prototype.hasOwnProperty.call(j, 'sort') ? String(j.sort || 'new') : String(cur.sort || 'new'),
            model: j && Object.prototype.hasOwnProperty.call(j, 'model') ? String(j.model || '') : String(cur.model || ''),
            sampler: j && Object.prototype.hasOwnProperty.call(j, 'sampler') ? String(j.sampler || '') : String(cur.sampler || ''),
            scrolls: (cur.scrolls && typeof cur.scrolls === 'object' && !Array.isArray(cur.scrolls)) ? { ...cur.scrolls } : {},
          };
          if (j && j.scrolls && typeof j.scrolls === 'object' && !Array.isArray(j.scrolls)) {
            for (const [k, v] of Object.entries(j.scrolls)) {
              if (!v || typeof v !== 'object') continue;
              next.scrolls[String(k)] = {
                top: Math.max(0, Number(v.top) || 0),
                anchorRel: String(v.anchorRel || ''),
                anchorOffset: Number(v.anchorOffset) || 0,
                ts: Number(v.ts) || Date.now(),
              };
            }
            const keys = Object.keys(next.scrolls);
            if (keys.length > 30) {
              keys.sort((a, b) => (next.scrolls[b].ts || 0) - (next.scrolls[a].ts || 0));
              const kept = {};
              for (const k of keys.slice(0, 30)) kept[k] = next.scrolls[k];
              next.scrolls = kept;
            }
          }
          fs.mkdirSync(dataDir, { recursive: true });
          atomic(vsFile, JSON.stringify(next));
          return send(res, 200, JSON.stringify({ ok: true })), true;
        } catch (e) {
          return send(res, 400, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
        }
      }
      return send(res, 405, JSON.stringify({ ok: false, error: 'method' })), true;
    }

    if (p === '/api/gallery/meta') {
      const d = detail(q.get('p') || '');
      if (!d) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      return send(res, 200, JSON.stringify(d)), true;
    }

    function serveFile(res, rel) {
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, 'no file', 'text/plain'), true;
      res.writeHead(200, {
        'Content-Type': MIME[path.extname(abs).toLowerCase()] || 'application/octet-stream',
        'Cache-Control': 'private, no-store',

      });
      fs.createReadStream(abs).on('error',err=>res.destroy(err)).pipe(res);
      return true;
    }

    function serveThumb(res, rel, width) {
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, 'no file', 'text/plain'), true;
      const st = fs.statSync(abs);
      return new Promise((resolve) => {
        thumb(abs, rel, st, width, (err, out) => {
          if (err) {
            res.writeHead(200, { 'Content-Type': MIME[path.extname(abs).toLowerCase()] || 'image/png', 'Cache-Control': 'private, no-store' });
            fs.createReadStream(abs).on('error',err=>res.destroy(err)).pipe(res);
            return resolve(true);
          }
          res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': res.getHeader('Cache-Control') || 'private, no-store' });
          fs.createReadStream(out).on('error',err=>res.destroy(err)).pipe(res);
          resolve(true);
        });
      });
    }

    // 路径式路由：面板的 <img> 只能带纯路径过去，带 & 的 query 会被宿主截断
    // /api/gallery/thumb/<enc rel>/<w>  /api/gallery/file/<enc rel>
    const mp = p.match(/^\/api\/gallery\/(thumb|file)\/(.+)$/);
    if (mp) {
      let rest = mp[2];
      let width = 360;
      if (mp[1] === 'thumb') {
        const cut = rest.lastIndexOf('/');
        if (cut > 0 && /^\d+$/.test(rest.slice(cut+1))) {
          width = Math.max(120, Math.min(1024, Number(rest.slice(cut + 1)) || 360));
          rest = rest.slice(0, cut);
        }
      }
      let rel = rest;

      return mp[1] === 'file' ? serveFile(res, rel) : serveThumb(res, rel, width);
    }

    if (p === '/api/gallery/file') return serveFile(res, q.get('p') || '');

    if (p === '/api/gallery/thumb') {
      const width = Math.max(120, Math.min(1024, Number(q.get('w')) || 360));
      return serveThumb(res, q.get('p') || '', width);
    }

    const trashRoot = path.join(root, '_回收站');
    const trashIdxFile = path.join(trashRoot, '_index.json');
    const readTrashIdx = (strict=false) => readMap(trashIdxFile,strict);
    const saveTrashIdx = (o) => {
      try { fs.mkdirSync(trashRoot, { recursive: true }); atomic(trashIdxFile, JSON.stringify(o, null, 2)); return true; } catch (e) { return false; }
    };

    if (p === '/api/gallery/delete') {
      let j = {};
      j = requestObject(await body(req));
      const rel = j && j.rel ? String(j.rel) : '';
      const abs = safeJoin(root, rel);
      if (rel.startsWith('_回收站/') || !abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      // Optional optimistic version check so replaced same-name files are never deleted accidentally.
      if (j.expectedMtime != null || j.expectedSize != null) {
        let curSt;
        try { curSt = fs.statSync(abs); } catch { return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true; }
        const expMtime = j.expectedMtime != null ? Number(j.expectedMtime) : null;
        const expSize = j.expectedSize != null ? Number(j.expectedSize) : null;
        if ((expMtime !== null && (!Number.isFinite(expMtime) || Math.abs(curSt.mtimeMs - expMtime) > 2))
            || (expSize !== null && (!Number.isFinite(expSize) || curSt.size !== expSize))) {
          return send(res, 409, JSON.stringify({ ok: false, code: 'VERSION_MISMATCH', error: '同名图片已更新，已取消删除' })), true;
        }
      }
      const day = fmtLocalDay(Date.now());
      const trash = path.join(trashRoot, day);
      try {
        childPath(root,'_回收站/'+day);
        fs.mkdirSync(trash, { recursive: true });
        const idx = readTrashIdx(true);
        let dest = path.join(trash, path.basename(abs));
        let i = 1;
        while (fs.existsSync(dest)) dest = path.join(trash, `${i++}_${path.basename(abs)}`);
        const favs=favSet(true), tags=tagAll(true);
        const toRel=path.relative(root,dest).split(path.sep).join('/');
        idx[toRel]={orig:rel,day,at:Date.now()};
        const changes=[[trashIdxFile,idx]];
        if(favs.delete(rel))changes.push([favFile,{list:[...favs]}]);
        if(Object.hasOwn(tags,rel)){delete tags[rel];changes.push([tagFile,tags]);}
        const classified=Object.hasOwn(nsfwState.scores,rel)||Object.hasOwn(nsfwState.overrides,rel);
        fs.renameSync(abs,dest);
        try {
          if(classified){
            const scores={...nsfwState.scores}, overrides={...nsfwState.overrides};
            delete scores[rel];delete overrides[rel];
            persistClassification({...nsfwState,scores,overrides},changes);
          }else commitMeta(changes);
        }catch(e){
          try {fs.renameSync(dest,abs);}
          catch { throw Error('回滚未完成，图片仍在回收站，请手动核对'); }
          throw e;
        }
        cache.delete(rel);
        pendingHeads.delete(rel);
        return send(res, 200, JSON.stringify({ ok: true, to: toRel })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    if (p === '/api/gallery/trash') {
      const idx = readTrashIdx();
      const items = [];
      if (fs.existsSync(trashRoot)) {
        const stack = ['_回收站'];
        while (stack.length) {
          const rdir = stack.pop();
          const adir = path.join(root, rdir);
          let ents = [];
          try { ents = fs.readdirSync(adir, { withFileTypes: true }); } catch (e) { continue; }
          for (const e of ents) {
            const r = rdir + '/' + e.name;
            if (e.isDirectory()) stack.push(r);
            else if (IMG_RE.test(e.name)) {
              const abs = path.join(root, r);
              let st;
              try { st = fs.statSync(abs); } catch (e2) { continue; }
              const rec = idx[r] || {};
              const parts = r.split('/');
              const day = rec.day || (parts.length >= 3 && DAY_RE.test(parts[1]) ? parts[1] : fmtLocalDay(st.mtimeMs));
              items.push({
                rel: r,
                name: e.name,
                orig: rec.orig || (day + '/' + e.name),
                day,
                size: st.size,
                mtime: rec.at || st.mtimeMs,
              });
            }
          }
        }
      }
      items.sort((a, b) => b.mtime - a.mtime);
      return send(res, 200, JSON.stringify({ ok: true, items })), true;
    }

    if (p === '/api/gallery/trash-restore') {
      let j = {};
      j = requestObject(await body(req));
      const rel = String((j && j.rel) || '');
      if (!rel.startsWith('_回收站/')) return send(res, 400, JSON.stringify({ ok: false, error: '非法回收站路径' })), true;
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: '文件不在回收站里' })), true;
      try {
        const idx = readTrashIdx(true);
        const rec = idx[rel] || {};
        const origRel = (rec.orig && !String(rec.orig).startsWith('_回收站/')) ? String(rec.orig) : path.basename(abs);
        let dest = safeJoin(root, origRel);
        if (!dest) dest = path.join(root, path.basename(abs));
        fs.mkdirSync(path.dirname(dest), { recursive: true });
        if (fs.existsSync(dest)) {
          const ext = path.extname(dest), base = path.basename(dest, ext), dir = path.dirname(dest);
          let n = 1;
          while (fs.existsSync(dest)) dest = path.join(dir, `${base}_还原${n++}${ext}`);
        }
        fs.renameSync(abs, dest);
        delete idx[rel];
        if (!saveTrashIdx(idx)) { try { fs.renameSync(dest, abs); } catch (e2) {} return send(res, 500, JSON.stringify({ ok: false, error: '回收站索引写入失败，已回滚' })), true; }
        const outRel = path.relative(root, dest).split(path.sep).join('/');
        return send(res, 200, JSON.stringify({ ok: true, rel: outRel })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    if (p === '/api/gallery/trash-purge') {
      let j = {};
      j = requestObject(await body(req));
      const rel = String((j && j.rel) || '');
      if (!rel.startsWith('_回收站/')) return send(res, 400, JSON.stringify({ ok: false, error: '非法回收站路径' })), true;
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: '文件不存在' })), true;
      try {
        const idx = readTrashIdx(true);
        fs.unlinkSync(abs);
        delete idx[rel];
        if (!saveTrashIdx(idx)) return send(res, 500, JSON.stringify({ ok: false, error: '回收站索引写入失败' })), true;
        return send(res, 200, JSON.stringify({ ok: true })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    if (p === '/api/gallery/trash-empty') {
      if (req.method !== 'POST') return send(res, 405, JSON.stringify({ ok: false, error: 'method' })), true;
      try {
        if (fs.existsSync(trashRoot)) fs.rmSync(trashRoot, { recursive: true, force: true });
        return send(res, 200, JSON.stringify({ ok: true })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    if (p === '/api/gallery/fav') {
      let j = {};
      j = requestObject(await body(req));
      const rel = j && j.rel ? String(j.rel) : '';
      if (!rel) return send(res, 400, JSON.stringify({ ok: false, error: '缺少 rel' })), true;
      const abs=safeJoin(root,rel);
      if(!abs || !fs.existsSync(abs))return send(res,404,JSON.stringify({ok:false,error:'图片不存在'})),true;
      const set = favSet(true);
      if (typeof j.on === 'boolean') {
        if (j.on) set.add(rel); else set.delete(rel);
      } else {
        if (set.has(rel)) set.delete(rel); else set.add(rel);
      }
      commitMeta([[favFile,{list:[...set]}]]);
      return send(res, 200, JSON.stringify({ ok: true, fav: set.has(rel) })), true;
    }

    if (p === '/api/gallery/reveal') {
      let j = {};
      j = requestObject(await body(req));
      const rel = j && j.rel ? String(j.rel) : '';
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      try {
        execFile('explorer.exe', ['/select,', abs], { timeout: 8000 }, () => {});
        return send(res, 200, JSON.stringify({ ok: true })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    if (p === '/api/gallery/cats') {
      const all = tagAll();
      const cnt = new Map();
      for (const k of Object.keys(all)) for (const c of (all[k].cats || [])) cnt.set(c, (cnt.get(c) || 0) + 1);
      return send(res, 200, JSON.stringify({ ok: true, cats: [...cnt.entries()].map(([name, count]) => ({ name, count })).sort((a, b) => a.name.localeCompare(b.name)) })), true;
    }

    if (p === '/api/gallery/nsfw/status') {
      return send(res, 200, JSON.stringify(nsfwStatus())), true;
    }

    if (p === '/api/gallery/nsfw/config') {
      let j = {};
      j = requestObject(await body(req));
      const next={...nsfwState};
      if (['hide', 'blur', 'show'].includes(j.mode)) next.mode = j.mode;
      if (j.threshold !== undefined) {
        const thr = Number(j.threshold);
        if (Number.isFinite(thr)) next.threshold = Math.max(0.05, Math.min(0.95, Math.round(thr * 100) / 100));
      }
      if (typeof j.modelTier === 'string' && j.modelTier) next.modelTier = j.modelTier;
      persistClassification(next);
      return send(res, 200, JSON.stringify(nsfwStatus())), true;
    }

    if (p === '/api/gallery/nsfw/scan') {
      let j = {};
      j = requestObject(await body(req));
      const st = nsfwStartScan(!!j.force);
      return send(res, 200, JSON.stringify(st)), true;
    }

    if (p === '/api/gallery/nsfw/override') {
      let j = {};
      j = requestObject(await body(req));
      if (j.clearAll) {
        persistClassification({...nsfwState,overrides:{}});
        return send(res, 200, JSON.stringify(nsfwStatus())), true;
      }
      const rel = String(j.rel || '').trim();
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      const overrides={...nsfwState.overrides};
      if(j.nsfw===null)delete overrides[rel];else overrides[rel]=!!j.nsfw;
      persistClassification({...nsfwState,overrides});
      const ev = nsfwEval(rel, tagAll()[rel]);
      return send(res, 200, JSON.stringify({ ok: true, rel, ...ev, status: nsfwStatus() })), true;
    }

    if (p === '/api/gallery/tag') {
      let j = {};
      j = requestObject(await body(req));
      const rel = j && j.rel ? String(j.rel) : '';
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      const all = tagAll(true);
      const cur = all[rel] || {};
      if(typeof cur!=='object'||Array.isArray(cur))throw Error('图片标记格式错误');
      if (typeof j.mark === 'string') { if (j.mark) cur.mark = j.mark; else delete cur.mark; }
      if (typeof j.nsfw === 'boolean') {
        if (j.nsfw) cur.nsfw = true; else delete cur.nsfw;

      }
      if (typeof j.cat === 'string' && j.cat) {
        const cats = new Set(cur.cats || []);
        if (cats.has(j.cat)) cats.delete(j.cat); else cats.add(j.cat);
        cur.cats = [...cats];
      }
      if (typeof j.addTag === 'string' && j.addTag.trim()) {
        const tset = new Set(cur.tags || []);
        tset.add(j.addTag.trim());
        cur.tags = [...tset];
      }
      if (typeof j.delTag === 'string' && j.delTag.trim()) {
        const tset = new Set(cur.tags || []);
        tset.delete(j.delTag.trim());
        cur.tags = [...tset];
      }
      if (cur.mark || cur.nsfw || (cur.cats && cur.cats.length) || (cur.tags && cur.tags.length)) all[rel] = cur; else delete all[rel];
      const edits=[[tagFile,all]];
      if(typeof j.nsfw==='boolean')
        persistClassification({...nsfwState,overrides:{...nsfwState.overrides,[rel]:j.nsfw}},edits);
      else commitMeta(edits);
      const ev = nsfwEval(rel, cur);
      return send(res, 200, JSON.stringify({ ok: true, rel, mark: cur.mark || '', nsfw: ev.nsfw, nsfwScore: ev.nsfwScore, nsfwManual: ev.nsfwManual, cats: cur.cats || [], tags: cur.tags || [] })), true;
    }

    if (p === '/api/gallery/cliptext' || p === '/api/gallery/downloadclean') {
      let j = {};
      j = requestObject(await body(req));
      const rel = j && j.rel ? String(j.rel) : '';
      const kind = String((j && j.kind) || 'name');
      if (p === '/api/gallery/cliptext' && kind === 'text') {
        try {
          const val = String((j && j.text) || '');
          const b64 = Buffer.from(val, 'utf8').toString('base64');
          const script = "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + b64 + "')); Set-Clipboard -Value $t";
          await new Promise((resolve, reject) => execFile('powershell.exe', ['-NoProfile', '-STA', '-Command', script], { timeout: 20000, windowsHide: true }, (err, so, se) => (err ? reject(new Error(String((se || '').trim() || err.message))) : resolve())));
          return send(res, 200, JSON.stringify({ ok: true, len: val.length })), true;
        } catch (e) {
          return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
        }
      }
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      try {
        if (p === '/api/gallery/cliptext') {
          let val = '';
          if (kind === 'name') val = path.basename(abs);
          else if (kind === 'path') val = abs;
          else {
            const src = readImage(abs);
            const t = pngText(pngChunks(src));
            let d = null;
            if (t.prompt) d = deriveFromPrompt(t.prompt);
            else if (t.parameters) d = parseA1111(t.parameters);
            if (!d) throw new Error('这张没有提示词');
            if (kind === 'pos') val = (d.positive || '').trim();
            else if (kind === 'neg') val = (d.negative || '').trim();
            else {
              val = (d.positive || '').trim();
              if (d.negative && String(d.negative).trim()) val += '\n\nNegative prompt:\n' + String(d.negative).trim();
            }
          }
          const b64 = Buffer.from(val, 'utf8').toString('base64');
          const script = "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + b64 + "')); Set-Clipboard -Value $t";
          await new Promise((resolve, reject) => execFile('powershell.exe', ['-NoProfile', '-STA', '-Command', script], { timeout: 20000, windowsHide: true }, (err, so, se) => (err ? reject(new Error(String((se || '').trim() || err.message))) : resolve())));
          return send(res, 200, JSON.stringify({ ok: true, len: val.length })), true;
        }
        const src = readImage(abs);
        const ext = path.extname(abs), base = path.basename(abs, ext);
        const dl = path.join(process.env.USERPROFILE || root, 'Downloads');
        fs.mkdirSync(dl, { recursive: true });
        let dest = path.join(dl, base + ext), n = 1;
        while (fs.existsSync(dest)) dest = path.join(dl, base + '_' + (n++) + ext);
        if (ext.toLowerCase() === '.png') {
          fs.writeFileSync(dest, pngRetext(src, []));
        } else if (ffmpegCmd) {
          await new Promise((resolve, reject) => execFile(ffmpegCmd, ['-y', '-v', 'error', '-i', abs, '-map_metadata', '-1', dest], { timeout: 25000, windowsHide: true }, (err) => (err ? reject(err) : resolve())));
        } else {
          fs.copyFileSync(abs, dest);
        }
        execFile('explorer.exe', ['/select,', dest], { timeout: 8000 }, () => {});
        return send(res, 200, JSON.stringify({ ok: true, to: dest })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    if (p === '/api/gallery/clip' || p === '/api/gallery/open' || p === '/api/gallery/saveas' || p === '/api/gallery/obf' || p === '/api/gallery/deobf') {
      let j = {};
      j = requestObject(await body(req));
      const rel = j && j.rel ? String(j.rel) : '';
      const abs = safeJoin(root, rel);
      if (!abs || !fs.existsSync(abs)) return send(res, 404, JSON.stringify({ ok: false, error: 'not found' })), true;
      const absB64 = Buffer.from(abs, 'utf8').toString('base64');
      const runPs = (script) => new Promise((resolve) => execFile('powershell.exe', ['-NoProfile', '-STA', '-Command', script], { timeout: 20000, windowsHide: true }, (err, so, se) => resolve({ err, se })));
      try {
        if (p === '/api/gallery/clip') {
          const kind = String((j && j.kind) || 'image');
          const pExpr = "$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + absB64 + "')); ";
          let script;
          if (kind === 'path') script = pExpr + 'Set-Clipboard -Value $p';
          else if (kind === 'file') script = pExpr + 'Add-Type -AssemblyName System.Windows.Forms; $c=New-Object System.Collections.Specialized.StringCollection; [void]$c.Add($p); [System.Windows.Forms.Clipboard]::SetFileDropList($c)';
          else script = pExpr + 'Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; $fs=[IO.File]::OpenRead($p); try { $i=[System.Drawing.Image]::FromStream($fs); $bmp=New-Object System.Drawing.Bitmap($i); [System.Windows.Forms.Clipboard]::SetImage($bmp); $bmp.Dispose(); $i.Dispose() } finally { $fs.Dispose() }';
          const r = await runPs(script);
          if (r.err) throw new Error(String((r.se || '').trim() || r.err.message || 'clipboard failed'));
          return send(res, 200, JSON.stringify({ ok: true })), true;
        }
        if (p === '/api/gallery/open') {
          execFile('explorer.exe', [abs], { timeout: 8000 }, () => {});
          return send(res, 200, JSON.stringify({ ok: true })), true;
        }
        const ext = path.extname(abs), base = path.basename(abs, ext), dir = path.dirname(abs);
        if (p === '/api/gallery/saveas') {
          const dl = path.join(process.env.USERPROFILE || root, 'Downloads');
          fs.mkdirSync(dl, { recursive: true });
          let dest = path.join(dl, base + ext), n = 1;
          while (fs.existsSync(dest)) dest = path.join(dl, base + '_' + (n++) + ext);
          fs.copyFileSync(abs, dest);
          execFile('explorer.exe', ['/select,', dest], { timeout: 8000 }, () => {});
          return send(res, 200, JSON.stringify({ ok: true, to: dest })), true;
        }
        const mapFile = path.join(dataDir, 'obf-map.json');
        let map = {};
        try { map = JSON.parse(fs.readFileSync(mapFile, 'utf8')); } catch (e) {}
        if (!map || typeof map !== 'object' || Array.isArray(map)) map = {};
        if (p === '/api/gallery/obf') {
          if (!map || typeof map !== 'object' || Array.isArray(map)) map = {};
          const src = readImage(abs);
          const isPng = src.length >= 8 && src.readUInt32BE(0) === 0x89504e47;
          const texts = isPng ? pngText(pngChunks(src)) : {};
          const pngBuf = await tomatoTransform(ffmpegCmd, abs, 'obf');
          const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
          let out = path.join(dir, base + '_混淆.png'), n = 2;
          while (fs.existsSync(out)) out = path.join(dir, base + '_混淆_' + (n++) + '.png');
          fs.writeFileSync(out, pngRetext(pngBuf, [['lora-menu', 'obf:' + id]]));
          const outRel = path.relative(root, out).split(path.sep).join('/');
          map[id] = { texts: Object.keys(texts).length ? texts : null, from: rel, out: outRel, at: new Date().toISOString() };
          atomic(mapFile, JSON.stringify(map));
          return send(res, 200, JSON.stringify({ ok: true, rel: outRel })), true;
        }
        const src = readImage(abs);
        const isPng = src.length >= 8 && src.readUInt32BE(0) === 0x89504e47;
        const t = isPng ? pngText(pngChunks(src)) : {};
        const marker = String(t['lora-menu'] || '');
        const ent = marker.indexOf('obf:') === 0 ? map[marker.slice(4)] : null;
        const pngBuf = await tomatoTransform(ffmpegCmd, abs, 'deobf');
        const cleanBase = base.replace(/_混淆(?:_\d+)?$/, '');
        let out = path.join(dir, cleanBase + '_还原.png'), n = 2;
        while (fs.existsSync(out)) out = path.join(dir, cleanBase + '_还原_' + (n++) + '.png');
        const kv = ent && ent.texts ? Object.keys(ent.texts).map((k) => [k, ent.texts[k]]) : [];
        fs.writeFileSync(out, kv.length ? pngRetext(pngBuf, kv) : pngBuf);
        const outRel = path.relative(root, out).split(path.sep).join('/');
        return send(res, 200, JSON.stringify({ ok: true, rel: outRel, metaRestored: kv.length > 0 })), true;
      } catch (e) {
        return send(res, 500, JSON.stringify({ ok: false, error: String(e.message || e) })), true;
      }
    }

    return send(res, 404, JSON.stringify({ ok: false, error: 'gallery route' })), true;
  };
}
