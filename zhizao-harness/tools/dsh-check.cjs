// End-to-end cost and recovery check. Only reads the named engineering project.
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { performance } = require('node:perf_hooks');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const runner = path.join(__dirname, 'dsh-run.cjs');
const project = process.argv[2] || '.runs/dsh-probe';
const argv = ['--project', project, 'status'];
const repeats = 4;

function invoke(options, input) {
  const started = performance.now();
  const result = spawnSync(process.execPath, [runner, ...options], {
    cwd: root, input, encoding: 'utf8', windowsHide: true, timeout: 30000,
  });
  if (result.error) throw result.error;
  assert.equal(result.status, 0, result.stderr);
  const events = result.stderr.trim().split('\n').filter(s => s.startsWith('{')).map(s => JSON.parse(s))
    .filter(event => event.event === 'dsh.tool.completed');
  return { events, output: result.stdout.trim(), wallMs: Math.round(performance.now() - started) };
}

const calls = [];
let expected;
for (let i = 0; i < repeats; i++) {
  const cold = invoke(['--', ...argv]);
  const state = JSON.parse(cold.output);
  assert.ok(Number.isInteger(state.revision));
  expected ??= state;
  assert.deepEqual(state, expected);
  assert.equal(cold.events.at(-1)?.tool, 'engineering_project');
  calls.push({ wallMs: cold.wallMs, toolMs: cold.events.at(-1).elapsedMs, callId: cold.events.at(-1).callId });
}
const requests = calls.map((_, i) => ({ id: String(i), argv }));
const warm = invoke(['--serve'], requests.map(r => JSON.stringify(r)).join('\n') + '\n');
const responses = warm.output.split('\n').map(line => JSON.parse(line));
assert.equal(responses.length, repeats);
responses.forEach((r, i) => {
  assert.equal(r.id, requests[i].id);
  assert.equal(r.exitCode, 0);
  assert.deepEqual(JSON.parse(r.stdout), expected);
  assert.equal(warm.events[i].callId, r.callId);
});
assert.equal(new Set(responses.map(x => x.callId)).size, repeats);

const recovery = invoke(['--serve'], [
  JSON.stringify({ id: 'invalid', argv: 'status' }), JSON.stringify({ id: 'next', argv }),
].join('\n') + '\n').output.split('\n').map(line => JSON.parse(line));
assert.ok(recovery[0].exitCode !== 0 && recovery[0].error);
assert.equal(recovery[1].exitCode, 0);
assert.deepEqual(JSON.parse(recovery[1].stdout), expected);
const coldTotalMs = calls.reduce((total, call) => total + call.wallMs, 0);
console.log(JSON.stringify({
  checkedAt: new Date().toISOString(), project, repeats,
  conditions: 'Sequential, local status requests; no CAD builds, web access, or model calls.',
  cold: { totalMs: coldTotalMs, calls },
  persistent: { totalMs: warm.wallMs, calls: responses.map(({ callId, elapsedMs }) => ({ callId, toolMs: elapsedMs })) },
  wallTimeReduction: Number((1 - warm.wallMs / coldTotalMs).toFixed(3)),
  invalidArgumentRecovery: true, revisionObserved: expected.revision,
}, null, 2));
