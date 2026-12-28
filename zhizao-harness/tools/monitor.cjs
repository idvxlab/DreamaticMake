// One DSH process, independent projects, and assertions based on real user turns.
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { createInterface } = require('node:readline');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');

async function main() {
  const root = path.resolve(__dirname, '..');
  const folder = await fs.mkdtemp(path.join(process.argv[2] ? path.resolve(process.argv[2]) : os.tmpdir(), 'zhizao-tour-'));
  const dsh = spawn(process.execPath, [path.join(__dirname, 'dsh-run.cjs'), '--serve'], {
    cwd: root, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, env: {...process.env, ZHIZAO_DSH_STAGES:'1'},
  });
  const stages = new Map();
  const diagnostics = createInterface({input:dsh.stderr});
  diagnostics.on('line', line => {
    let packet;
    try { packet = JSON.parse(line); } catch { process.stderr.write(line+'\n'); return; }
    if (packet.event === 'dsh.tool.stage') {
      if (!stages.has(packet.callId)) stages.set(packet.callId, []);
      stages.get(packet.callId).push(packet.stage);
    }
    if (packet.event === 'dsh.tool.failed') process.stderr.write(line+'\n');
  });
  const closed = once(dsh, 'close');
  const lines = createInterface({ input: dsh.stdout })[Symbol.asyncIterator]();
  const observations = [];
  async function invoke(project, argv, status, exitCode = 0) {
    const id = String(observations.length + 1);
    dsh.stdin.write(JSON.stringify({ id, argv: ['--project', path.join(folder, project), ...argv] }) + '\n');
    const reply = await lines.next();
    assert.equal(reply.done, false, 'DSH closed before responding');
    const envelope = JSON.parse(reply.value);
    assert.equal(envelope.id, id);
    const value = JSON.parse(envelope.stdout);
    observations.push({ project, input: argv, status: value.status, revision: value.revision, callId: envelope.callId,
      elapsed_ms: envelope.elapsedMs, metrics: value.metrics, error: value.status === 'error' ? value.message : undefined });
    assert.equal(envelope.exitCode, exitCode, value.message);
    assert.equal(value.status, status, value.message);
    return value;
  }
  try {
    const p = 'controller';
    await invoke(p, ['run', '--spec', JSON.stringify({ kind: 'plate', params: { pitch_y: 34 } })], 'delivery_created');
    await invoke(p, ['run', '下一步怎么做'], 'next_step');
    await invoke(p, ['run', '我量了一下，孔距改成40毫米。'], 'clarify');
    const edit = await invoke(p, ['run', '哦，是左右方向40毫米，前后的不动。'], 'delivery_created');
    assert.equal(edit.params.pitch_x, 40);
    assert.equal(edit.params.pitch_y, 34);
    await invoke(p, ['run', '我完成了第1步'], 'progress_saved');
    await invoke(p, ['run', '板宽改成12毫米'], 'error', 2);
    assert.equal((await invoke(p, ['verify'], 'verified')).revision, edit.revision);
    const q = 'fan';
    await invoke(q, ['run', '--spec', '{"kind":"fan_duct"}'], 'delivery_created');
    const inventory = await invoke(q, ['run', '我已有1个fan'], 'delivery_created');
    assert.equal(inventory.inventory.fan, 1);
    assert.equal((await invoke(q, ['run', '我已有1个fan'], 'delivery_reused')).revision, inventory.revision);
    const missing = await invoke(q, ['run', '还缺什么'], 'shopping');
    assert.ok(!missing.items.some(item => item.id === 'fan'));
    const checks = await invoke(q, ['checks'], 'workshop_checks');
    const sample = checks.checks[0];
    assert.ok(sample);
    await invoke(q, ['--revision', String(checks.revision - 1), 'observe', sample.id, 'fail', '演练：旧版试装'], 'error', 2);
    await invoke(q, ['--revision', String(checks.revision), 'observe', sample.id, 'fail', '演练：留待检查安装余量'], 'observation_saved');
    const next = await invoke(q, ['next'], 'next_step');
    assert.equal(next.reported_problems[0].name, sample.name);
    await invoke(q, ['verify'], 'verified');
  } finally {
    dsh.stdin.end();
    await closed;
    for (const item of observations) item.stages = stages.get(item.callId) || [];
    const output = path.join(folder, 'monitor.json');
    await fs.writeFile(output, JSON.stringify(observations, null, 2));
    console.log(JSON.stringify({ output, calls: observations.length, models: observations.reduce((n, r) => n + (r.metrics?.calls || 0), 0) }));
  }
  assert.deepEqual(observations[0].stages,['geometry','procurement','materials','publication']);
  assert.ok(observations.some(row => row.stages.includes('geometry_reuse')));
}
main().catch(e => { console.error(e.message); process.exitCode = 1; });
