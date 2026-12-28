const assert = require('node:assert/strict');
const {test} = require('node:test');

test('a build limit before --project preserves the DSH per-project queue', async () => {
  const {projectKey} = await import('../runtime/dsh/profile/project-stream.mjs');
  const key = argv => projectKey(process.cwd(), argv);
  const project = ['--project', 'test-build-limit'];
  const expected = key([...project, 'm1', 'status']);
  assert.equal(key(['--max-builds', '8', ...project, 'm1', 'resume']), expected);
  assert.equal(key(['--max-builds=10', ...project, 'm1', 'ask', '--', '--max-builds 1']), expected);
  assert.notEqual(expected, key(['m1', 'status']));
});
