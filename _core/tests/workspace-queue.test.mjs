import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { setImmediate as tick } from 'node:timers/promises';
import { createWorkspaceQueue } from '../workspace-queue.mjs';

// No GPU or user state. The file is shared only between simulated restarts.
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'queue-test-'));
const file = path.join(dir, 'queue.json');
const read = () => JSON.parse(fs.readFileSync(file, 'utf8'));
const save = (name, state) => fs.writeFileSync(name, JSON.stringify(state));
const sent = [], running = new Set(), done = new Map();
let online = false;
function boot() {
  return createWorkspaceQueue({
    file, save, target: () => 'test-device',
    available: () => running.size < 2,
    ready: async () => online,
    submit: async payload => {
      // The dispatch record must be durable before sending.
      const seed = payload.params.seed;
      assert.ok(read().tasks.some(t => t.state === 'sending' && t.payload.params.seed === seed));
      sent.push(seed);
      const pid = 'job' + seed;
      running.add(pid);
      return {ok: true, pid};
    },
    lookup: pid => done.get(pid),
    reconnect: t => running.has(t.pid),
    cancel: async pid => running.delete(pid),
  });
}
function batch(key, count) {
  return {op: 'add', key, items: Array.from({length: count}, (_, i) => ({
    payload: {pos: 'sample', neg: '', params: {seed: i+1}, loras: []}, meta: {}
  }))};
}
function finish() {
  for (const pid of running) done.set(pid, {state: 'done', images: [{filename: pid+'.png'}]});
  running.clear();
}
try {
  let q = boot();
  const request = batch('sample_batch_01', 5);
  await q.call(request);
  await q.call(request);
  await tick();
  assert.equal(sent.length, 0);
  assert.equal(read().tasks.length, 5);
  online = true;
  await q.pump();
  assert.deepEqual(sent, [1, 2]);
  await q.call({op: 'cancel', id: request.key + '_4'});
  q = boot();
  const state = await q.call({op: 'list'});
  assert.equal(state.tasks.filter(t => t.state === 'running').length, 2);
  assert.ok(state.tasks.every(t => !('payload' in t) && !('target' in t)));
  await tick();
  finish();
  await q.pump();
  finish();
  assert.ok((await q.call({op: 'list'})).tasks.every(t => t.state === 'done'));
  assert.deepEqual(sent, [1, 2, 3, 4]);
  assert.deepEqual((await q.call({op: 'clear'})).tasks, []);
  await q.call(request);
  assert.deepEqual((await q.call({op: 'list'})).tasks, []);
  online = false;
  const next = batch('sample_batch_02', 3);
  await q.call(next);
  await tick();
  const disk = read();
  disk.tasks[0].state = 'sending';
  disk.tasks[1].target = 'old-device';
  save(file, disk);
  q = boot();
  await q.call({op: 'stop', batch: next.key});
  online = true;
  await tick();
  const remaining = (await q.call({op: 'clear'})).tasks;
  assert.equal(remaining.length, 2);
  assert.ok(remaining.every(t => t.state === 'uncertain'));
  assert.equal(sent.length, 4);
  console.log('PASS workspace queue: offline, deduplication, cancel, restart, stop and uncertain jobs');
} finally {
  if (fs.existsSync(file)) fs.unlinkSync(file);
  fs.rmdirSync(dir);
}
