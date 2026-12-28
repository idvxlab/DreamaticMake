'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const os=require('node:os');
const {once}=require('node:events');
const {createHash}=require('node:crypto');
const {createWorkbench}=require('../tools/m1-workbench.cjs');

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const bundle=Buffer.from('PK\x03\x04 only an engine-verified archive may pass');
const write=(file,data)=>fs.writeFile(file,JSON.stringify(data));

async function fixture(t,published=false) {
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'trial-download-'));
  const folder=path.join(root,'.runs/m1/trial');
  const meta=path.join(folder,'.m1');
  const id='7'.repeat(32);
  const revision=published?1:0;
  const trial={available:true,filename:'trial.zip',revision:1,base:0,size:bundle.length,sha256:sha(bundle)};
  const relative=published?'deliveries/r001-m1-'+id:'.m1/staging/'+id;
  const stage=path.join(folder,relative);
  const state={revision,history:[],active:published?relative:null};
  const checked={project:'trial',revision,active:state.active,status:published?'published':'blocked'};
  await fs.mkdir(stage,{recursive:true});
  await fs.mkdir(meta,{recursive:true});
  await fs.writeFile(path.join(stage,'trial.zip'),bundle);
  if (published) {
    const manifest=JSON.stringify({revision,hashes:{'trial.zip':sha(bundle)}});
    await fs.writeFile(path.join(stage,'manifest.json'),manifest);
    state.history.push({revision,path:relative,sha256:sha(manifest)});
    checked.trial=trial;
  } else {
    state.work={status:'blocked',revision,built_pins:{},ready:{id,digest:sha('validated candidate')}};
    checked.work={status:'blocked',candidate:{id,previous:false,trial}};
  }
  const save=()=>write(path.join(meta,'state.json'),state);
  await save();
  const calls=[];
  const fixture={folder,meta,stage,checked,state,save,trial,calls,id};
  const server=await createWorkbench({root,invoke:async argv=>{
    calls.push(argv);
    assert.deepEqual(argv,['--project','.runs/m1/trial','m1','status']);
    if (fixture.onCheck) await fixture.onCheck();
    return checked;
  }});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  const url=origin+'/trial?p=trial&r='+revision+(published?'':'&id='+id);
  t.after(async()=>{
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(root),os.tmpdir());
    await fs.rm(root,{recursive:true,force:true});
  });
  return Object.assign(fixture,{url,origin});
}

test('download rechecks the latest candidate and never publishes it',async t=>{
  const f=await fixture(t);
  const result=await fetch(f.url);
  assert.equal(result.status,200);
  assert.equal(result.headers.get('content-type'),'application/zip');
  assert.match(result.headers.get('content-disposition'),/^attachment; filename="trial-r001-candidate-77777777-trial.zip"$/);
  assert.deepEqual(Buffer.from(await result.arrayBuffer()),bundle);
  assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.meta,'state.json'),'utf8')),f.state);
  f.checked.work.candidate.previous=true;
  assert.equal((await fetch(f.url)).status,409);
  f.checked.work.candidate.previous=false;
  f.trial.available=false;
  assert.equal((await fetch(f.url)).status,409);
  f.trial.available=true;
  f.checked.work.candidate=null;
  assert.equal((await fetch(f.url)).status,409);
  assert.equal(f.calls.length,4);
});

test('candidate links reject references, new bindings, partial digital work and changed bytes',async t=>{
  const f=await fixture(t);
  f.state.work.reference=f.state.work.ready;
  delete f.state.work.ready;
  await f.save();
  assert.equal((await fetch(f.url)).status,409);
  f.state.work.ready=f.state.work.reference;
  await f.save();
  await write(path.join(f.meta,'bindings.json'),{motor:'changed'});
  assert.equal((await fetch(f.url)).status,409);
  await write(path.join(f.meta,'bindings.json'),{});
  f.checked.status='changed';
  assert.equal((await fetch(f.url)).status,409);
  f.checked.status='blocked';
  await fs.writeFile(path.join(f.stage,'trial.zip'),Buffer.alloc(bundle.length));
  assert.equal((await fetch(f.url)).status,409);
});

test('changing state or hardlinking a file invalidates the download',async t=>{
  const f=await fixture(t);
  f.onCheck=async()=>{ f.state._generation=9; await f.save(); };
  assert.equal((await fetch(f.url)).status,409);
  f.onCheck=undefined;
  await fs.link(path.join(f.stage,'trial.zip'),path.join(f.folder,'copy.zip'));
  assert.equal((await fetch(f.url)).status,403);
});

test('archive only accepts its fixed parameters and a same-origin browser navigation',async t=>{
  const f=await fixture(t);
  for(const suffix of ['&name=run.json','&id='+f.id,'&p=other','&r=0','&sha256='+f.trial.sha256]){
    assert.equal((await fetch(f.url+suffix)).status,400);
  }
  assert.equal((await fetch(f.url.replace(f.id,'..%2Ftarget'))).status,400);
  assert.equal((await fetch(f.url,{headers:{origin:'https://example.invalid'}})).status,403);
  assert.equal((await fetch(f.url.replace('&r=0','&r=1'))).status,409);
  assert.equal(f.calls.length,0);
});

test('release download requires the recorded digest, latest revision and no ordinary artifact fallback',async t=>{
  const f=await fixture(t,true);
  const result=await fetch(f.url);
  assert.equal(result.status,200);
  assert.match(result.headers.get('content-disposition'),/trial-r001-release-trial.zip/);
  assert.deepEqual(Buffer.from(await result.arrayBuffer()),bundle);
  assert.equal((await fetch(f.origin+'/artifact?p=trial&r=1&name=trial.zip&download=1')).status,404);
  f.trial.sha256=sha('other');
  assert.equal((await fetch(f.url)).status,409);
  f.trial.sha256=sha(bundle);
  await fs.appendFile(path.join(f.stage,'manifest.json'),' ');
  assert.equal((await fetch(f.url)).status,409);
  f.state.revision=2;
  await f.save();
  assert.equal((await fetch(f.url)).status,409);
});
