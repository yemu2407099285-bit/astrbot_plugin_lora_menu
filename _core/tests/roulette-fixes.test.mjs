// _core/tests/roulette-fixes.test.mjs — LoRA 轮盘 P0/P1/P2 全项纯内存回归测试（02/03/04/07/08/10/11/12）
// 零真实磁盘写入、零真实 ComfyUI 调用、零生产数据访问。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { Readable } from 'node:stream';
import { requestObject } from '../http-guards.mjs';

const read = (f) => fs.readFileSync(new URL(f, import.meta.url), 'utf8').replaceAll('\r\n', '\n');
const workflow = read('../roulette/workflow.json');
const source = read('../roulette/server.mjs');
const body = source.slice(source.indexOf('const PORT ='), source.indexOf('const server = http.createServer'));

const writes = new Map();
const unlinked = [];
let fail = false;
const c = vm.createContext({
  __dirname: '.', process: { env: {} }, crypto: { randomUUID: () => 'client-test' },
  path, Buffer, URL, URLSearchParams, AbortSignal, requestObject, setTimeout, clearTimeout,
  fs: {
    existsSync: (f) => writes.has(f),
    readFileSync(f) {
      if (path.basename(f) === 'workflow.json') return workflow;
      if (!writes.has(f)) throw Object.assign(Error('missing'), { code: 'ENOENT' });
      return writes.get(f);
    },
    mkdirSync() {},
    writeFileSync: (f, b) => writes.set(f, b),
    copyFileSync(src, dst) {
      if (!writes.has(src)) throw Error('source missing');
      writes.set(dst, writes.get(src));
    },
    constants: { COPYFILE_EXCL: 1 },
    statSync: (f) => ({ isFile: () => writes.has(f) }),
    readFile: (f, cb) => cb(null, writes.get(f)),
    promises: {
      unlink: async (f) => { unlinked.push(f); writes.delete(f); },
    },
  },
  childPath: (base, name) => path.join(base, name),
  atomic(f, data) {
    if (fail) throw Error('disk full');
    writes.set(f, data);
  },
});
vm.runInContext(body, c);
const state = vm.runInContext('state', c);

async function callApi(method, route, obj = undefined, query = new URLSearchParams()) {
  const req = obj === undefined ? Readable.from([]) : Readable.from([Buffer.from(JSON.stringify(obj))]);
  req.method = method;
  const res = {
    status: 0,
    data: null,
    writeHead(code) { this.status = code; },
    end(raw) { this.data = JSON.parse(raw); },
  };
  await c.handleApi(req, res, '/api/' + route, query);
  return res;
}

const ok = (msg) => console.log('  PASS ' + msg);

// 准备基础池与模拟 ComfyUI
state.loras = [
  { name: 'alpha', enabled: true, pinned: true },
  { name: 'beta', enabled: true },
  { name: 'gamma', enabled: true, missing: true },
];
let jobSeq = 0;
const seenFetch = [];
let onPromptHook = null;
let hangHistory = false;
c.fetch = async (url, opts = {}) => {
  seenFetch.push({ url, opts });
  if (url.endsWith('/prompt')) {
    if (onPromptHook) await onPromptHook(url, opts);
    const pid = 'job-' + (++jobSeq);
    return { ok: true, json: async () => ({ prompt_id: pid }) };
  }
  if (url.includes('/history/')) {
    if (hangHistory) return { ok: true, json: async () => ({}) };
    const pid = url.split('/history/')[1];
    return { ok: true, json: async () => ({ [pid]: { outputs: [{ filename: `${pid}.png` }] } }) };
  }
  if (url.includes('/view?')) {
    return { ok: true, arrayBuffer: async () => Buffer.from('png-bytes') };
  }
  if (url.endsWith('/interrupt')) {
    return { ok: true, json: async () => ({ ok: true }) };
  }
  throw Error('Unexpected fetch: ' + url);
};

// ── 02 参数与张数强校验 ──────────────────────────────────────────
{
  const badSet = await callApi('POST', 'settings', { steps: 0, cfg: -2, countMin: 6, countMax: 1, weightMin: -9 });
  assert.equal(badSet.status, 400);
  assert.ok(badSet.data.fields.steps && badSet.data.fields.cfg && badSet.data.fields.weightMin);
  assert.notEqual(state.store.settings.steps, 0);

  for (const badCount of [0, -1, 1.5, 21, 'abc']) {
    const r1 = await callApi('POST', 'generate', { count: badCount });
    assert.equal(r1.status, 400, 'generate count=' + badCount);
    const r2 = await callApi('POST', 'jobs/start', { count: badCount });
    assert.equal(r2.status, 400, 'jobs/start count=' + badCount);
  }
  assert.equal((await callApi('POST', 'loras/enable-top', { limit: 0 })).status, 400);
  assert.equal((await callApi('POST', 'loras/enable-top', { limit: 1.5 })).status, 400);
  ok('02: server strictly validates settings, batch count (1..20 int), and enable-top');
}

// ── 03 空固定组防护与组合校验 ──────────────────────────────────────
{
  assert.equal((await callApi('POST', 'settings', { pinnedOnly: true })).status, 200);
  // 取消最后一项固定 -> 自动退出 pinnedOnly
  const unpin = await callApi('POST', 'loras/pin', { name: 'alpha', pinned: false });
  assert.equal(unpin.status, 200);
  assert.equal(unpin.data.pinnedOnlyAutoCleared, true);
  assert.equal(state.store.settings.pinnedOnly, false);

  // 重新固定并测试 pin-clear
  await callApi('POST', 'loras/pin', { name: 'alpha', pinned: true });
  await callApi('POST', 'settings', { pinnedOnly: true });
  const cleared = await callApi('POST', 'loras/pin-clear', {});
  assert.equal(cleared.status, 200);
  assert.equal(cleared.data.pinnedOnlyAutoCleared, true);
  assert.equal(state.store.settings.pinnedOnly, false);

  // 强制把空固定组设为 pinnedOnly 时，settings 与 draw 与 generateOne 全部拒绝
  assert.equal((await callApi('POST', 'settings', { pinnedOnly: true })).status, 400);
  assert.equal((await callApi('POST', 'draw', { settings: { pinnedOnly: true } })).status, 400);
  state.store.settings.pinnedOnly = true;
  await assert.rejects(c.generateOne(), /固定组为空/);
  state.store.settings.pinnedOnly = false;

  // pin-combo 包含 missing 成员时拒绝，并保留原固定组
  await callApi('POST', 'loras/pin', { name: 'alpha', pinned: true });
  const badCombo = await callApi('POST', 'loras/pin-combo', { names: ['beta', 'gamma'], replace: true });
  assert.equal(badCombo.status, 400);
  assert.deepEqual(badCombo.data.missing, ['gamma']);
  assert.equal(state.loras.find((l) => l.name === 'alpha').pinned, true);
  assert.equal(state.loras.find((l) => l.name === 'beta').pinned, undefined);
  ok('03: empty pinnedOnly blocked; unpin/clear auto-exits; pin-combo validates missing members');
}

// ── 04 存预设权重预检、防静默覆盖与封面分开反馈 ────────────────────
{
  const prevFetch = c.fetch;
  let presetCalls = [];
  c.fetch = async (url, opts = {}) => {
    if (url.endsWith('/api/presets') && opts.method === 'POST') {
      const bodyObj = JSON.parse(opts.body);
      presetCalls.push(bodyObj);
      if (bodyObj.createOnly && bodyObj.name === 'dup-style') {
        return {
          ok: false,
          status: 409,
          json: async () => ({
            ok: false,
            code: 'PRESET_EXISTS',
            error: '已存在同名预设「dup-style」',
            existing: { id: 'p1', name: 'dup-style', updated: '2026-12-29T00:00:00Z', count: 2, hasManualPrompt: true },
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, id: bodyObj.id || 'p-new', name: bodyObj.name, count: bodyObj.chain.length, replaced: !bodyObj.createOnly }),
      };
    }
    if (url.endsWith('/api/presets')) {
      return { ok: true, status: 200, json: async () => ({ galleryRoot: '' }) }; // 故意触发封面目录缺失
    }
    return prevFetch(url, opts);
  };

  // 权重 2.5 被 400 拒绝，且不静默发给主菜单
  const over = await callApi('POST', 'save-preset', { name: 'over-w', loras: [{ name: 'alpha', weight: 2.5 }] });
  assert.equal(over.status, 400);
  assert.equal(over.data.code, 'WEIGHT_OUT_OF_RANGE');
  assert.equal(presetCalls.length, 0);

  // 同名默认 createOnly -> 409 冲突
  const dup = await callApi('POST', 'save-preset', { name: 'dup-style', loras: [{ name: 'alpha', weight: 1.2 }] });
  assert.equal(dup.status, 409);
  assert.equal(dup.data.code, 'PRESET_EXISTS');
  assert.equal(presetCalls.at(-1).createOnly, true);

  // 显式 overwrite 带 targetId & expectedUpdated -> 200 且封面失败有明确 coverError
  const recForPreset = await c.generateOne();
  const ov = await callApi('POST', 'save-preset', {
    name: 'dup-style',
    recordId: recForPreset.id,
    loras: [{ name: 'alpha', weight: 2 }],
    overwrite: true,
    targetId: 'p1',
    expectedUpdated: '2026-12-29T00:00:00Z',
  });
  assert.equal(ov.status, 200);
  assert.equal(ov.data.replaced, true);
  assert.equal(ov.data.coverCopied, false);
  assert.ok(ov.data.coverError);
  assert.equal(presetCalls.at(-1).id, 'p1');
  assert.equal(presetCalls.at(-1).expectedUpdated, '2026-12-29T00:00:00Z');
  c.fetch = prevFetch;
  ok('04: save-preset rejects weight>2 without silent clamp, guards conflicts, reports coverError');
}

// ── 07 零负向工作流能力探测与记录区分 ──────────────────────────────
{
  const st = await callApi('GET', 'state');
  assert.equal(st.status, 200);
  assert.equal(st.data.workflowCaps.negativeSupported, false);
  await callApi('POST', 'settings', { negative: 'ugly hands' });
  const r = await c.generateOne();
  assert.equal(r.negative, 'ugly hands');
  assert.equal(r.effectiveNegative, '');
  assert.equal(r.negativeApplied, false);
  ok('07: workflowCaps detects ConditioningZeroOut and record separates user vs effective negative');
}

// ── 08 重跑保留 0 值 CFG、草稿覆盖、副本 LoRA 与历史快照 ────────────
{
  await callApi('POST', 'settings', { cfg: 0, prompt: 'orig-prompt', negative: 'orig-neg' });
  const srcRec = await c.generateOne();
  assert.equal(srcRec.cfg, 0);
  await callApi('POST', 'settings', { cfg: 5, prompt: 'saved-prompt', negative: 'saved-neg' });

  // 按原提示词重跑，CFG 必须保持 0
  const rr1 = await callApi('POST', `records/${srcRec.id}/reroll`, { promptMode: 'record' });
  assert.equal(rr1.status, 200);
  assert.equal(rr1.data.record.cfg, 0);
  assert.equal(rr1.data.record.prompt, 'orig-prompt');

  // 使用前端草稿 + 副本 LoRA 生成，不修改 srcRec 原记录
  const beforeSrcLoras = JSON.parse(JSON.stringify(srcRec.loras));
  const rr2 = await callApi('POST', `records/${srcRec.id}/reroll`, {
    promptMode: 'current-both',
    prompt: 'unsaved-draft-pos',
    negative: 'unsaved-draft-neg',
    loras: [{ name: 'beta', weight: 0.75 }],
  });
  assert.equal(rr2.status, 200);
  assert.equal(rr2.data.record.prompt, 'unsaved-draft-pos');
  assert.equal(rr2.data.record.negative, 'unsaved-draft-neg');
  assert.deepEqual(rr2.data.record.loras, [{ name: 'beta', weight: 0.75 }]);
  assert.equal(JSON.stringify(state.store.records.find((x) => x.id === srcRec.id).loras), JSON.stringify(beforeSrcLoras));

  // 纠正历史记录自动保留 originalLoras 快照
  const beforeLoras = JSON.parse(JSON.stringify(srcRec.loras));
  const editRes = await callApi('POST', `records/${srcRec.id}/loras`, { loras: [{ name: 'beta', weight: 1.5 }] });
  assert.equal(editRes.status, 200);
  assert.equal(JSON.stringify(editRes.data.record.originalLoras), JSON.stringify(beforeLoras));
  ok('08: reroll preserves cfg=0, supports draft & copy loras; history edit keeps originalLoras snapshot');
}

// ── 11 持久化原子化：写盘失败绝不污染内存 ──────────────────────────
{
  const target = state.store.records[0];
  const prevScore = target.score;
  const prevFav = !!target.favorite;
  const prevEnabled = state.loras.find((l) => l.name === 'beta').enabled;
  fail = true;
  await assert.rejects(callApi('POST', `records/${target.id}/score`, { score: 5 }), /disk full/);
  await assert.rejects(callApi('POST', `records/${target.id}/favorite`, { favorite: !prevFav }), /disk full/);
  await assert.rejects(callApi('POST', 'loras/toggle', { name: 'beta', enabled: !prevEnabled }), /disk full/);
  await assert.rejects(callApi('POST', 'loras/range', { name: 'beta', weightMin: 0.2, weightMax: 0.8 }), /disk full/);
  assert.equal(state.store.records.find((r) => r.id === target.id).score, prevScore);
  assert.equal(!!state.store.records.find((r) => r.id === target.id).favorite, prevFav);
  assert.equal(state.loras.find((l) => l.name === 'beta').enabled, prevEnabled);
  fail = false;
  await callApi('POST', 'settings', { steps: 14 });
  const persistedRec = JSON.parse(writes.get(vm.runInContext('RECORDS_FILE', c))).records.find((r) => r.id === target.id);
  assert.equal(persistedRec.score, prevScore, 'failed score must NOT leak on subsequent save');
  assert.equal(!!persistedRec.favorite, prevFav, 'failed favorite must NOT leak on subsequent save');
  ok('11: disk write failure never mutates memory or leaks into subsequent saves');
}

// ── 12 异步批次冻结快照、幂等去重与停止 ────────────────────────────
{
  await callApi('POST', 'settings', { prompt: 'batch-frozen-prompt', steps: 12 });
  let stepN = 0;
  onPromptHook = async () => {
    stepN++;
    if (stepN === 1) {
      // 第一张提交瞬间修改全局设置，验证同批第 2 张不受影响
      await callApi('POST', 'settings', { prompt: 'changed-mid-batch', steps: 20 });
    }
  };
  const started = await callApi('POST', 'jobs/start', { count: 2, clientBatchId: 'dedup-key-1' });
  assert.equal(started.status, 202);
  // 同 clientBatchId 重复提交必须去重返回同一个任务
  const dupStart = await callApi('POST', 'jobs/start', { count: 2, clientBatchId: 'dedup-key-1' });
  assert.equal(dupStart.status, 202);
  assert.equal(dupStart.data.job.id, started.data.job.id);

  // 等待后台微任务队列完成 2 张
  for (let i = 0; i < 40; i++) {
    const j = await callApi('GET', `jobs/${started.data.job.id}`);
    if (j.data.job.status === 'done') break;
    await new Promise((r) => setTimeout(r, 20));
  }
  onPromptHook = null;
  const doneJob = (await callApi('GET', `jobs/${started.data.job.id}`)).data.job;
  assert.equal(doneJob.status, 'done');
  assert.equal(doneJob.done, 2);
  assert.equal(doneJob.records[0].prompt, 'batch-frozen-prompt');
  assert.equal(doneJob.records[1].prompt, 'batch-frozen-prompt', 'second image must keep frozen snapshot');
  assert.equal(doneJob.records[1].steps, 12);
  ok('12: async batch freezes settings/instance/pool, deduplicates clientBatchId, avoids drift');

  // 13: 删除记录同时从 batchJobs 缓存清除，防止轮询复活
  const delId = doneJob.records[0].id;
  const delRes = await callApi('DELETE', `records/${delId}`);
  assert.equal(delRes.status, 200);
  const afterDelJob = (await callApi('GET', `jobs/${started.data.job.id}`)).data.job;
  assert.ok(!afterDelJob.records.some((r) => r.id === delId), 'deleted record must be purged from batchJobs cache');
  ok('13: DELETE record purges batchJobs cache so polling cannot resurrect deleted record');
}

// ── 14 中断当前立即跳出 comfyWait，且越界 jobs/start 输入被拒绝 ──────
{
  assert.equal((await callApi('POST', 'jobs/start', { count: 1, clientBatchId: 'x'.repeat(129) })).status, 400);
  assert.equal((await callApi('POST', 'jobs/start', { count: 1, label: 'L'.repeat(121) })).status, 400);
  const tooMany = Array.from({ length: 25 }, (_, i) => ({ name: `l${i}`, weight: 0.5 }));
  assert.equal((await callApi('POST', 'jobs/start', { count: 1, lorasOverride: tooMany })).status, 400);

  hangHistory = true;
  const started = await callApi('POST', 'jobs/start', { count: 1, clientBatchId: 'interrupt-test-1' });
  assert.equal(started.status, 202);
  await new Promise((r) => setTimeout(r, 50));
  const t0 = Date.now();
  const stopRes = await callApi('POST', `jobs/${started.data.job.id}/stop`, { mode: 'interrupt' });
  assert.equal(stopRes.status, 200);
  let finalJob = null;
  for (let i = 0; i < 30; i++) {
    finalJob = (await callApi('GET', `jobs/${started.data.job.id}`)).data.job;
    if (finalJob.status === 'stopped') break;
    await new Promise((r) => setTimeout(r, 40));
  }
  hangHistory = false;
  assert.equal(finalJob.status, 'stopped', 'interrupt must exit hanging comfyWait promptly');
  assert.ok(Date.now() - t0 < 2000, 'interrupt abort latency must be < 2s');
  ok('14: interrupt breaks out of hanging comfyWait promptly & jobs/start bounds enforced');
}

// 15 目录迁移、大小写、跨平台分隔符与实例隔离
{
  const normalFetch = c.fetch;
  const active = c.activeInstance();
  const fixed = vm.runInContext('FIXED_LORAS[0].file', c);
  const requested = [{ name: 'alpha', weight: 0.8 }];
  state.loras = [{ name: 'alpha', file: 'new\\alpha.safetensors', pinned: true }];
  const submitted = [];
  let catalogReads = 0;
  c.fetch = async (url, opts) => {
    if (url.endsWith('/object_info/LoraLoader')) {
      catalogReads++;
      const options = ['New/Alpha.safetensors', 'speed/' + fixed];
      return { ok: true, json: async () => ({ LoraLoader: { input: { required: { lora_name: ['COMBO', { options }] } } } }) };
    }
    if (url.endsWith('/prompt')) {
      const wf = JSON.parse(opts.body).prompt;
      const stack = Object.values(wf).find(n => n.inputs?.lora_stack);
      submitted.push(JSON.parse(stack.inputs.lora_stack).loras.map(l => l.name));
      if (submitted.length === 1) {
        const error = { error: { message: 'x'.repeat(500) }, node_errors: { 1: { errors: [
          { type: 'value_not_in_list', details: 'lora_name: unknown' }
        ] } } };
        return { ok: false, status: 400, text: async () => JSON.stringify(error) };
      }
    }
    return normalFetch(url, opts);
  };
  const result = await c.runGeneration(requested, 'moved', { seed: 123 }, active);
  assert.equal(result.seed, 123);
  assert.equal(submitted.length, 2);
  assert.deepEqual(submitted[1], ['New/Alpha.safetensors', 'speed/' + fixed]);
  assert.equal(state.loras[0].file, 'New/Alpha.safetensors');
  assert.equal(state.loras[0].pinned, true);
  assert.equal(catalogReads, 1);
  const info = { LoraLoader: { input: { required: { lora_name: [['win\\alpha.safetensors']] } } } };
  c.fetch = async () => ({ ok: true, json: async () => info });
  const other = await c.resolveLorasForInstance(requested, { url: 'http://localhost:43210' });
  assert.equal(other.loras[0].file, 'win\\alpha.safetensors');
  assert.equal(state.loras[0].file, 'New/Alpha.safetensors');
  await assert.rejects(c.resolveLorasForInstance([{ name: 'absent' }], active), /找不到 LoRA/);
  c.fetch = normalFetch;
  ok('15: LoRA path repair preserves case, separators, weights, fixed model and active instance');
}

console.log('\nROULETTE FIXES PASS: ALL');
