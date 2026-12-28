const assert = require('node:assert/strict');
const {mkdtemp,mkdir,symlink,rm} = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {test} = require('node:test');
const {setTimeout:delay} = require('node:timers/promises');
const api = import('../runtime/dsh/profile/project-stream.mjs');

test('equivalent project options resolve to one existing or future project under a junction', async t => {
  const {projectKey} = await api;
  const root = await mkdtemp(path.join(os.tmpdir(),'dsh-pool-test-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  const real = path.join(root,'real');
  await mkdir(real);
  await symlink(real,path.join(root,'alias'),process.platform==='win32'?'junction':'dir');
  const key=projectKey(root,['--revision','2','--brief','--project','real/new','status']);
  assert.equal(key,projectKey(root,['--proj=alias/new','run','--project','ignored-after-command']));
  assert.equal(key,projectKey(root,['--request-id','retry-1','--project','alias/new','run','assemble']));
  assert.equal(key,projectKey(root,['--project=another','--project',path.join(real,'new'),'next']));
  assert.equal(projectKey(root,['status']),projectKey(root,['--project','.runs/project','status']));
});

test('concurrent responses preserve per-project order, isolate errors and await output drain', async () => {
  const {serveProjects} = await api;
  const rows=[
    {id:'first',argv:['--project','a','bad']},{id:'other',argv:['--project','b','ok']},
    {id:'later',argv:['--project=./a','next']},{id:'malformed',argv:42},
  ];
  const events=[];
  await serveProjects(rows.map(r=>JSON.stringify(r)),process.cwd(),2,async argv=>{
    if (argv.at(-1)==='bad') {await delay(40);throw Error('Worker exited');}
    return {exitCode:0,stdout:argv.at(-1)};
  },async packet=>{await delay(10);events.push(packet);});
  assert.equal(events.length,4);
  const byId=Object.fromEntries(events.map(r=>[r.id,r]));
  assert.equal(byId.first.exitCode,1);
  assert.equal(byId.malformed.exitCode,1);
  assert.equal(byId.other.stdout,'ok');
  assert.ok(events.indexOf(byId.other)<events.indexOf(byId.first));
  assert.ok(events.indexOf(byId.first)<events.indexOf(byId.later));
});
