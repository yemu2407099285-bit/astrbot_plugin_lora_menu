// 纯内存回归。只读取源码与工作流，不监听端口，不读取用户存档。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { Readable } from 'node:stream';
import { requestObject } from '../http-guards.mjs';

const read = f => fs.readFileSync(new URL(f, import.meta.url), 'utf8').replaceAll('\r\n', '\n');
const workflow = read('../roulette/workflow.json');
const source = read('../roulette/server.mjs');
const body = source.slice(source.indexOf('const PORT ='), source.indexOf('const server = http.createServer'));
const writes = new Map();
let fail = false;
const c = vm.createContext({
  __dirname: '.', process: { env: {} }, crypto: { randomUUID: () => 'client' },
  path, Buffer, URL, URLSearchParams, AbortSignal, requestObject,
  fs: {
    existsSync: f => writes.has(f),
    readFileSync(f) {
      if (path.basename(f) === 'workflow.json') return workflow;
      if (!writes.has(f)) throw Object.assign(Error('missing'), {code: 'ENOENT'});
      return writes.get(f);
    },
    mkdirSync() {}, writeFileSync: (f, b) => writes.set(f, b),
    statSync: f => ({ isFile: () => writes.has(f) }),
    readFile: (f, cb) => cb(null, writes.get(f)),
  },
  childPath: (base, name) => path.join(base, name),
  atomic(f, data) {
    if (fail) throw Error('disk full');
    writes.set(f, data);
  },
});
vm.runInContext(body, c);
const state = vm.runInContext('state', c);
async function post(route, obj) {
  const req = Readable.from([Buffer.from(JSON.stringify(obj))]);
  req.method = 'POST';
  const res = { writeHead(code) { this.status = code; }, end(data) { this.data = JSON.parse(data); } };
  await c.handleApi(req, res, '/api/' + route);
  return res;
}

const payload = { prompt: '中文 提示', negative: '', width: 832, height: 1216 };
const saved = await post('settings', payload);
assert.equal(saved.status, 200);
for (const k of Object.keys(payload)) assert.equal(saved.data.settings[k], payload[k]);
assert.equal((await post('settings', { width: 0 })).status, 400);
await assert.rejects(post('settings', null), /JSON/);
fail = true;
await assert.rejects(post('settings', { prompt: 'unsaved' }), /disk full/);
assert.equal(state.store.settings.prompt, payload.prompt);
fail = false;
assert.equal((await post('instances/replace', { list: [{ url: 'http://one.invalid' }] })).data.instances[0].name, '实例1');
assert.equal(c.validInstanceUrl('http://localhost:8188'), true);
assert.equal(c.validInstanceUrl('https://example.invalid/子目录'), true);
assert.equal(c.validInstanceUrl('not a url'), false);

state.loras = [{ name: '测试', pinned: true }];
state.store.settings.cfg = 0;
const seen = [];
c.fetch = async (url, opts) => {
  seen.push(url);
  if (url.endsWith('/prompt')) {
    const graph = JSON.parse(opts.body).prompt;
    assert.equal(Object.values(graph).find(n => n.class_type === 'KSampler').inputs.cfg, 0);
    return { ok: true, json: async () => ({ prompt_id: 'job' }) };
  }
  if (url.endsWith('/history/job')) {
    return { ok: true, json: async () => ({ job: { outputs: [{ filename: '测试 图.png' }] } }) };
  }
  assert.ok(url.includes('/view?'));
  return { ok: true, arrayBuffer: async () => Buffer.from('fixture') };
};
const jobs = [c.generateOne(), c.generateOne()];
state.instances = { list: [{ id: 'b', name: 'B', url: 'http://two.invalid' }], active: 'b' };
const [one, two] = await Promise.all(jobs);
assert.notEqual(one.id, two.id);
assert.equal(one.instance, '实例1');
assert.equal(seen.length, 6);
assert.ok(seen.every(url => url.startsWith('http://one.invalid/')));
let image;
c.serveStatic({}, { writeHead(code) { assert.equal(code, 200); }, end(b) { image = b; } }, encodeURI(one.image));
assert.equal(image.toString(), 'fixture');
fail = true;
const count = state.store.records.length;
assert.throws(() => c.appendRecord({ id: 20 }), /disk full/);
assert.equal(state.store.records.length, count);
await assert.rejects(c.handleApi({ method: 'DELETE' }, {}, '/api/records/' + one.id), /disk full/);
assert.equal(state.store.records.length, count);
fail = false;
writes.set('test.json', 'null');
assert.deepEqual(c.readStore('test.json', [], Array.isArray), []);
assert.throws(() => c.writeJSON('test.json', []), /阻止覆盖/);
assert.equal(writes.get('test.json'), 'null');
c.fetch = async () => ({ ok: true, json: async () => ({}) });
await assert.rejects(c.generateOne(), /任务 ID/);

const desktop = read('../../views/lora-menu/index.html');
const craft = read('../../views/prompt-craft/index.html');
const replies = [], tabs = [], calls = [];
const frame = { postMessage: msg => replies.push(msg) };
let handler;
const win = { addEventListener: (_, fn) => { handler = fn; } };
win.top = win;
const ctx = vm.createContext({
  window: win, $: () => ({ contentWindow: frame }), toast() {}, ROUL_READY: true,
  location: { protocol: 'http:' }, showPage: p => tabs.push(p),
  fetch: async (url, init) => {
    calls.push([url, init]);
    return { ok: true, status: 200, json: async () => ({ settings: JSON.parse(init.body) }), text: async () => '{}' };
  },
});
const pcStart = desktop.indexOf("window.addEventListener('message', async", desktop.indexOf('function pcMediaAllowed'));
vm.runInContext(desktop.slice(pcStart, desktop.indexOf('\n});', pcStart) + 4), ctx);
const msg = { source: frame, origin: 'null', data: { type: 'pc-send-roul', ...payload, id: 9 } };
await handler({ ...msg, source: {} });
await handler({ ...msg, origin: 'https://other.invalid' });
assert.equal(calls.length, 0);
await handler(msg);
assert.equal(calls[0][0], '/api/roulette/settings');
assert.deepEqual(JSON.parse(calls[0][1].body), payload);
assert.equal(replies[0].data.ok, true);
assert.deepEqual(tabs, ['roul']);
const normal = ctx.fetch;
ctx.fetch = async () => ({ ok: true, status: 200, json: async () => ({ error: 'failed' }) });
await handler(msg);
assert.equal(replies[1].error, 'failed');
assert.equal(tabs.length, 1);
ctx.fetch = normal;
const rs = desktop.indexOf("window.addEventListener('message', async", desktop.indexOf('async function roulInit'));
vm.runInContext(desktop.slice(rs, desktop.indexOf('\n});', rs) + 4), ctx);
const del = { ...msg, data: { __roul_req: 1, method: 'DELETE', path: '/api/roulette/records/3' } };
await handler(del);
assert.equal(calls.at(-1)[1].method, 'DELETE');
win.top = {};
await handler(del);
assert.equal(JSON.parse(calls.at(-1)[1].body).__roul_method, 'DELETE');
win.parent = win;
ctx.location.pathname = '/craft';
ctx.location.assign = p => tabs.push(p);
vm.runInContext(craft.slice(craft.indexOf('async function sendToRoulette'), craft.indexOf('function copyText(')), ctx);
await ctx.sendToRoulette(payload.prompt, 832, 1216, '');
assert.equal(tabs.at(-1), '/roulette');

for (const [file, name] of [['mobile', 'pollActiveJobs'], ['mobile-app', 'pollJobs']]) {
  const html = read('../../views/lora-menu/' + file + '.html');
  const S = { jobs: [{ pid: '1', state: 'pending' }] };
  let queries = 0;
  const m = vm.createContext({ S, saveJobs() {}, renderJobs() {}, toast() {}, schedulePoll() {},
    api: async () => { queries++; return { json: async () => ({ ok: true, state: 'done' }) }; } });
  vm.runInContext(html.slice(html.indexOf('async function ' + name), html.indexOf('function schedulePoll(')), m);
  await Promise.all([m[name](), m[name]()]);
  assert.equal(queries, 1);
  assert.equal(S.jobs[0].state, 'done');
}
console.log('PASS roulette / bridge / mobile offline');

