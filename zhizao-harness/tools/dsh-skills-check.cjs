// Read the checked-in skill bodies through the installed DSH runtime and compare their contents.
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { readFileSync } = require('node:fs');
const { createHash } = require('node:crypto');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const names = ['reuse-machine-release', 'revise-fabrication', 'source-components', 'validate-assembly'];
const requests = [{id: 'catalog', argv: ['skills']},
  ...names.map(name => ({id: name, argv: ['skills', name]})),
  {id: 'unknown', argv: ['skills', 'unknown-workflow']},
  {id: 'traversal', argv: ['skills', '../AGENTS.md']},
  {id: 'status', argv: ['--project', '.runs/skills-read-probe', 'status']}];
const batch = spawnSync(process.execPath, [path.join(__dirname, 'dsh-run.cjs'), '--serve'], {
  cwd: root, input: requests.map(r => JSON.stringify(r)).join('\n') + '\n',
  encoding: 'utf8', windowsHide: true, timeout: 30000,
});
if (batch.error) throw batch.error;
assert.equal(batch.status, 0, batch.stderr);
const events = batch.stderr.split('\n').filter(line => line.startsWith('{')).map(line => JSON.parse(line));
const packets = batch.stdout.trim().split('\n').map(line => JSON.parse(line));
assert.deepEqual(packets.map(p => p.id), requests.map(r => r.id));
assert.equal(new Set(packets.map(p => p.callId)).size, packets.length);
for (const packet of packets) {
  assert.ok(events.some(e => e.callId === packet.callId && e.tool === 'engineering_project'
    && e.event === (packet.exitCode ? 'dsh.tool.failed' : 'dsh.tool.completed')));
}
const catalog = JSON.parse(packets[0].stdout).skills;
assert.deepEqual(catalog.map(entry => entry.name), names);
catalog.forEach(entry => assert.deepEqual(Object.keys(entry).sort(), ['description', 'name']));
const bodies = {};
for (const [index, name] of names.entries()) {
  const packet = packets[index + 1];
  assert.equal(packet.exitCode, 0);
  const skill = JSON.parse(packet.stdout);
  assert.equal(skill.name, name);
  assert.equal(skill.description, catalog[index].description);
  const disk = readFileSync(path.join(root, 'skills', name, 'SKILL.md'), 'utf8')
    .replace(/\r\n/g, '\n').replace(/^---\n[\s\S]*?\n---\n/, '').trim();
  assert.equal(skill.content.replace(/\r\n/g, '\n').trim(), disk);
  bodies[name] = {utf8Bytes: Buffer.byteLength(disk), sha256: createHash('sha256').update(disk).digest('hex')};
}
for (const packet of packets.slice(-3, -1)) {
  assert.notEqual(packet.exitCode, 0);
  assert.ok(packet.error && !packet.stdout);
}
const status = JSON.parse(packets.at(-1).stdout);
assert.equal(status.status, 'project_status');
assert.equal(Object.hasOwn(status, 'skills'), false);
assert.equal(Object.hasOwn(status, 'content'), false);
console.log(JSON.stringify({
  checkedAt: new Date().toISOString(), tool: 'engineering_project', runtime: 'DeepSeek Harness',
  catalogFields: ['name', 'description'], catalogUtf8Bytes: Buffer.byteLength(packets[0].stdout),
  bodies, unknownAndTraversalRejected: true, projectStatusRecovered: true, modelCalls: 0,
  calls: packets.map(({id, callId, exitCode, elapsedMs}) => ({id, callId, exitCode, elapsedMs})),
}, null, 2));
