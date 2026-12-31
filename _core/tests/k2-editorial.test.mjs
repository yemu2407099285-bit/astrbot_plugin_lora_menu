// _core/tests/k2-editorial.test.mjs — 白垩光 K2EditorialBuilder 正向/负向 + LoRA 八组合回归
// 运行: node _core/tests/k2-editorial.test.mjs
import { spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.dirname(HERE);
const SERVER = path.join(CORE, 'server.mjs');
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'seraph-k2-test-'));
fs.cpSync(path.join(CORE, 'data'), path.join(TMP, 'data'), { recursive: true });

function freePort() { return new Promise((res, rej) => { const s = net.createServer(); s.once('error', rej); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); }); }
function req(port, p, method = 'GET', body) {
  return new Promise((res, rej) => {
    const q = http.request({ host: '127.0.0.1', port, path: p, method, headers: { 'Content-Type': 'application/json', ...(body ? {} : {}) } }, r => { let s = ''; r.on('data', d => s += d); r.on('end', () => res({ status: r.statusCode, body: s })); });
    q.on('error', rej); if (body) q.write(JSON.stringify(body)); q.end();
  });
}
async function startServer() {
  const p = await freePort(), mp = await freePort();
  const child = spawn(process.execPath, [SERVER], { env: Object.assign({}, process.env, { LORA_MENU_PORT: String(p), LORA_MENU_MANGA_PORT: String(mp), LORA_MENU_DATA: path.join(TMP, 'data') }), stdio: ['ignore', 'ignore', 'pipe'] });
  for (let i = 0; i < 100; i++) { try { const r = await req(p, '/api/health'); if (r.status === 200) return { child, port: p }; } catch {} await new Promise(r => setTimeout(r, 200)); }
  throw new Error('server not started');
}
function stop(child) { try { spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F']); } catch {} }

const WF = '02_Krea2_白垩光_GGUF_Q4_8G.json';
// 可指定真实工作流目录。CI 使用等价的最小节点链，不依赖私人模型和存档。
if (!process.env.LORA_MENU_WORKFLOW_DIR) {
  process.env.LORA_MENU_WORKFLOW_DIR = TMP;
  fs.writeFileSync(path.join(TMP, WF), JSON.stringify({
    1: { class_type:'CheckpointLoaderSimple', inputs:{ckpt_name:'test.safetensors'} },
    30: { class_type:'K2EditorialBuilder', inputs:{} },
    12: { class_type:'CLIPTextEncode', inputs:{clip:['1',1], text:['30',0]} },
    13: { class_type:'CLIPTextEncode', inputs:{clip:['1',1], text:['30',1]} },
    21: { class_type:'easy cleanGpuUsed', inputs:{anything:['12',0]} },
    22: { class_type:'KSampler', inputs:{model:['1',0], positive:['21',0], negative:['13',0]} },
  }));
}
const s = await startServer();
try {
  const wf = await req(s.port, '/api/workflows');
  assert.equal(wf.status, 200);
  assert.ok(wf.body.includes(WF), 'actual K2 workflow file must be present');
  const combos = [];
  for (const pos of ['', 'A heroine under a pale sun']) for (const neg of ['', 'blurry, watermark']) for (const lora of [false, true]) combos.push({ pos, neg, lora });
  let ok = 0;
  for (const c of combos) {
    const body = { pos: c.pos, neg: c.neg, loras: c.lora ? [{ loader: 'dummy_lora.safetensors', weight: 0.8 }] : [], params: {}, workflow: WF, workflowResolution: true, dry: true };
    const r = await req(s.port, '/api/gen', 'POST', body);
    assert.equal(r.status, 200, r.body.slice(0, 500));
    const j = JSON.parse(r.body);
    assert.equal(j.ok, true, JSON.stringify(j).slice(0, 500));
    const g = j.graph;
    assert.ok(g && g['30'] && g['30'].class_type === 'K2EditorialBuilder', 'node30 preserved');
    assert.deepEqual(g['12'].inputs.text, ['30', 0], `combo ${JSON.stringify(c)} must preserve ["30",0]`);
    assert.deepEqual(g['22'].inputs.positive, ['21', 0], '22 positive <- 21');
    assert.deepEqual(g['21'].inputs.anything, ['12', 0], '21 anything <- 12');
    ok++;
  }
  console.log('K2EditorialBuilder 8 combos preserve ["30",0]: ' + ok + '/8 PASS');
} finally { stop(s.child); fs.rmSync(TMP, { recursive: true, force: true }); }
