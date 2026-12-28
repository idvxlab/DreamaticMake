'use strict';
// No browser, real project, planner, or engineering process. The HTTP adapter
// is bound to loopback and the client functions run against a tiny DOM stub.
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const os=require('node:os');
const fs=require('node:fs/promises');
const vm=require('node:vm');
const {once}=require('node:events');
const {randomUUID}=require('node:crypto');
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const project='fixture',revision=7,release='b'.repeat(64),binding='a'.repeat(32),part='drive';
const fit={release,binding,part,peer:'frame',previous_mm:9,measured_mm:9.25,printed_target_mm:9.85};
function state(extra={}){
  return {project,revision,history:[{revision,sha256:release}],status:'published',
    bindings:{[part]:{binding}},parts:[{id:part,name:'驱动件'},{id:'frame',name:'支撑座'}],
    fit_preview:{...fit},...extra};
}
function waiting(){
  return state({fit_preview:null,work:{status:'waiting',fit_preview:true,candidate:{id:'c'.repeat(32)},
    fit_changes:[{part,axis:'y',internal:false,old_mm:9,new_mm:9.25},
                 {part:'frame',axis:'y',internal:true,old_mm:9.6,new_mm:9.85}]}});
}

async function adapter(t){
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'radial-preview-'));
  const projectsDir='.runs/qa/offline',folder=path.join(root,projectsDir,project,'.m1');
  await fs.mkdir(folder,{recursive:true});
  const calls=[];
  const server=await createWorkbench({root,project,projectsDir,invoke:async args=>{
    calls.push(args);return waiting();
  },launchMarket:()=>assert.fail('unexpected browser'),launchVisual:()=>assert.fail('unexpected visual task')});
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(async()=>{
    await new Promise(resolve=>server.close(resolve));
    assert.equal(path.dirname(root),os.tmpdir());
    await fs.rm(root,{recursive:true,force:true});
  });
  const origin='http://127.0.0.1:'+server.address().port;
  const token=(await fetch(origin)).headers.get('x-m1-token');
  const payload={action:'fit_preview',project,revision,id:randomUUID(),release,part,binding};
  const post=patch=>fetch(origin+'/api',{method:'POST',headers:{origin,'content-type':'application/json',
    'x-m1-token':token},body:JSON.stringify({...payload,...patch})});
  return {calls,post,payload,record:data=>fs.writeFile(path.join(folder,'state.json'),JSON.stringify(data))};
}

test('只提交版号、操作号与单个分段实测绑定，拒绝额外指令、路径和尺寸',async t=>{
  const {calls,post,payload}=await adapter(t);
  for(const patch of [{revision:0},{revision:7.5},{release:'bad'},{part:'../../x'},{binding:'ab'},
      {binding:[binding]},{message:'发布'},{id:'-'.repeat(36)},{record:{}},{new_mm:2},{visual:{}},
      {projectsDir:'.runs/m1'},{candidate:'candidate'},{run_id:binding}]){
    assert.equal((await post(patch)).status,400,JSON.stringify(patch));
  }
  assert.equal(calls.length,0);
  const result=await post({});
  assert.equal(result.status,200);
  assert.equal((await result.json()).work.fit_preview,true);
  assert.deepEqual(calls,[['--project','.runs/qa/offline/fixture','--revision','7','--request-id',payload.id,
                          'm1','fit_preview','--',JSON.stringify({release,part,binding})]]);
});

test('运行中不能抢占任务，待审核试排不能用普通继续、并行继续提交',async t=>{
  const {calls,post,record}=await adapter(t);
  for(const key of ['purchase_job','work']){
    await record({[key]:{status:'running',pid:process.pid}});
    assert.equal((await post({})).status,409);
  }
  await record(waiting());
  for(const patch of [{},{run_id:binding}]){
    const reply=await post({action:'resume',release:undefined,part:undefined,binding:undefined,...patch});
    assert.equal(reply.status,409);
    assert.match((await reply.json()).message,/设计需求/);
  }
  assert.deepEqual(calls,[]);
});

async function client(initial=state()){
  const html=await fs.readFile(path.resolve(__dirname,'../tools/m1-workbench.html'),'utf8');
  const script=html.match(/<script nonce="[^"]+">([\s\S]+?)<\/script>/)[1];
  new vm.Script(script);
  const section=(from,to)=>script.slice(script.indexOf(from),script.indexOf(to,script.indexOf(from)));
  const fields={},calls=[],views=[],notices=[];
  const $=id=>fields[id]??={value:'',dataset:{},focus(){},removeAttribute(key){delete this[key];}};
  const ctx={$,project,selected:revision,state:initial,busy:false,control:false,loading:false,draftRequest:false,
    pending:false,started:0,disconnected:false,tab:'checks',resumingPurchase:false,pausingDraft:false,
    visualDrafts:new Map(),crypto:{randomUUID},labels:{},lookControls(){},shoppingURL:()=>null,
    runId:id=>typeof id==='string' && /^[a-f0-9]{32}$/.test(id),
    notice:m=>notices.push(m),display:data=>{ctx.state=data;ctx.controls();},
    showRevision:n=>{ctx.selected=n;views.push(n);},
    api:async(op,args)=>{calls.push([op,args&&JSON.parse(JSON.stringify(args))]);return op==='status'?ctx.fresh:waiting();}};
  vm.runInNewContext(section('function fitOffer()','function progress(')+
    section('async function command(','async function draftCommand(')+
    section("$('fitPreview').onclick=","$('resumePurchase').onclick="),ctx);
  ctx.controls();
  return {ctx,$,calls,views,notices};
}

test('保存只重新读取状态，按钮需明确点击，试排保留未发送内容并打开未发布候选',async()=>{
  const {ctx,$,calls,views}=await client(state({fit_preview:null}));
  $('request').value='还需要修改外壳';
  ctx.fresh=state();
  await ctx.refreshMeasured(project,revision,part,binding);
  assert.deepEqual(calls,[['status',undefined]]);
  assert.equal($('fitTask').hidden,false);
  assert.equal($('fitPreview').disabled,false);
  assert.match($('fitPair').textContent,/驱动件.+9\.25 mm/);
  assert.match($('fitScope').textContent,/支撑座.+9\.85 mm.+不发布/);
  await $('fitPreview').onclick({isTrusted:false});
  assert.equal(calls.length,1);
  const first=$('fitPreview').onclick({isTrusted:true});
  await $('fitPreview').onclick({isTrusted:true});
  await first;
  assert.equal(calls.length,2);
  assert.equal(calls[1][0],'fit_preview');
  const {id,...args}=calls[1][1];
  assert.match(id,/^[0-9a-f-]{36}$/);
  assert.deepEqual(args,{revision,release,part,binding});
  assert.deepEqual(views,[0]);
  assert.equal($('request').value,'还需要修改外壳');
  assert.equal($('fitTask').hidden,true);
  assert.match($('draftReview').textContent,/未发布.+驱动件 Y 轴外径.+支撑座 Y 轴孔径.+新的设计需求.+取消/);
});

test('仅显示后端确认且属于本版的操作，无法试排仍可发送普通设计需求',async()=>{
  for(const data of [state({work:{status:'waiting'}}),state({busy:true}),state({fit_preview:null}),
      state({procurement:{status:'running'}}),state({bindings:{}}),state({project:'other'}),
      state({fit_preview:{...fit,release:'d'.repeat(64)}}),state({fit_preview:{...fit,binding:'e'.repeat(32)}})]){
    const {ctx,$,calls}=await client(data);
    assert.equal($('fitTask').hidden,true);
    await ctx.previewFit({isTrusted:true});
    assert.deepEqual(calls,[]);
  }
  const {ctx,$,calls,notices}=await client();
  ctx.selected=3;ctx.controls();
  assert.equal($('fitTask').hidden,true);
  ctx.selected=revision;ctx.fresh=state({fit_preview:null});
  await ctx.refreshMeasured(project,revision,part,binding);
  assert.match(notices.at(-1),/普通设计需求/);
  assert.match($('request').value,/drive.+复核安装/);
  assert.equal(calls.length,1);
});

test('待审和受阻试排都禁止继续，仍可取消。普通任务继续按钮不变',async()=>{
  for(const status of ['waiting','blocked','paused']){
    const data=waiting();
    data.work.status=status;
    if(status!=='waiting')data.work.candidate=null;
    const {ctx,$,calls}=await client(data);
    assert.equal($('resume').hidden,true);
    assert.equal($('resume').disabled,true);
    assert.equal($('cancel').hidden,false);
    assert.match($('draftReview').textContent,/未发布/);
    await ctx.command('resume');
    assert.equal(calls.length,0);
    ctx.state.work.fit_preview=false;
    ctx.controls();
    assert.equal($('resume').hidden,false);
    assert.equal($('resume').disabled,false);
  }
});
