'use strict';
// Only the local workbench HTTP API runs. Both the CLI and extension are fixtures.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const {once}=require('node:events');
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const {show,describe,batchRows,summarizeBatch,singleReview,traceLine}=require('../tools/visual-workbench.cjs');
const id='c'.repeat(32),version='d'.repeat(64);
const iso=delta=>new Date(Date.now()+delta).toISOString();
const evidence={product:'微型直流电机 默认',variant:'默认',heading:'商品详情',single:'grid',item_number:'2312',
  link:'https://item.jd.com/2312.html',quotes:['额定电流：1A','额定功率：1 W']};
const excerpt=extra=>({...evidence,status:'excerpt',version,observed_at:iso(-5000),expires_at:iso(120000),...extra});
const outcome={status:'candidate',retained:true,version,evidence};
const item=i=>({name:'执行器'+i,part:'p'+i,query:'执行器',channels:[{platform:'JD'}]});

test('单款试查只显示带编号的摘录，不能退化为普通候选或按标题确定型号',()=>{
  const s=show(outcome);
  assert.deepEqual(s,{status:'candidate',excerpt:true,single:'grid',item_number:'2312',product:evidence.product,
    variant:'默认',heading:'商品详情',quotes:evidence.quotes});
  const trial=extra=>show({...outcome,evidence:{...evidence,...extra}});
  assert.equal(trial({heading:'规格参数',variant:'短轴',product:'样品 AX501 短轴'}).excerpt,true);
  for(const extra of [{single:undefined},{item_number:2312},{item_number:'789'},{link:'https://item.jd.com/1.html'},
    {product:'另一款'},{heading:'默认'},{single:undefined,item_number:undefined},{quotes:[]},
    {quotes:['转速：1']},{quotes:['额定电流：1A','额定电流：2A']},{quotes:['货号：123456']}]) {
    const bad=trial(extra);
    assert.equal(bad.status,'incomplete',JSON.stringify(extra));
    assert.equal(bad.quotes,undefined);
  }
  assert.match(describe({visual_version:version,excerpt:true}),/仅摘录商家参数/);
});

test('批量摘录按本行有效版本独立计数，不能补齐已选、冲突、归档数字，仍可重查',()=>{
  const history={status:'history',version:'f'.repeat(64),observed_at:iso(-3600000),expires_at:iso(3600000),
    product:'旧电机',variant:'短轴',heading:'短轴参数',quotes:['轴径：5 mm'],conflicts:[],retry_allowed:true};
  const candidate={status:'candidate',version:'a'.repeat(64),observed_at:iso(-1500),expires_at:iso(100000),
    retained:true,review:{status:'blocked'},link:'https://item.jd.com/321.html'};
  const entries=[
    {visual_excerpt:excerpt(),visual_history:history},
    {visual_excerpt:excerpt({expires_at:iso(-100)})},
    {visual_excerpt:excerpt({observed_at:iso(30000)})},
    {visual_excerpt:excerpt({version:'b'.repeat(64)})},
    {visual_excerpt:excerpt({item_number:'1221'})},
    {visual_history:history},
    {visual_review:candidate},
    {visual_review:{...candidate,review:{status:'mismatch'}}},
    {visual_excerpt:excerpt(),visual_review:candidate}
  ];
  const items=entries.map((v,i)=>({...item(i),...v}));
  const sheet={id,revision:2,items};
  const indices=items.map((_,i)=>i);
  const state={revision:2,purchase:{revision:2,items:indices.map(item),platforms:['JD']}};
  assert.deepEqual(batchRows(state,sheet),[0,1,2,3,4,7]);
  const versions=Object.fromEntries(indices.map(i=>[i,version]));
  versions[5]=history.version;
  versions[6]=versions[7]=candidate.version;
  const out={status:'batch',attempted:items.length,total:items.length,versions,reason:'complete'};
  const answer=summarizeBatch(out,sheet,indices);
  assert.equal(answer.excerpts,2);
  assert.equal(answer.saved,1);
  assert.equal(answer.archived,1);
  assert.equal(answer.conflicts,1);
  assert.match(answer.message,/2 项仅摘录商家参数，仍待选型/);
  assert.doesNotMatch(JSON.stringify(answer),/额定电流|货号|2312|微型直流电机/);
  assert.equal(summarizeBatch({...out,versions:{2:version,42:version}},sheet,indices).excerpts,0);
});

async function workspace(t) {
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'m1-excerpt-'));
  const dir=path.join(root,'.runs/m1/gear/.m1');
  await fs.mkdir(dir,{recursive:true});
  const state={revision:2,_generation:1,purchase:{revision:2,platforms:['JD'],items:[item(0)]}};
  const save=()=>fs.writeFile(path.join(dir,'state.json'),JSON.stringify(state));
  await save();
  const row=item(0);
  const project={status:'waiting',project:'gear',revision:2,purchase:{id,revision:2,items:[row]}};
  const runs=[];
  const service={launch:()=>outcome};
  const server=await createWorkbench({root,invoke:async argv=>{
    assert.deepEqual(argv,['--project','.runs/m1/gear','m1','status']);
    return structuredClone(project);
  },launchMarket:()=>assert.fail('no browser'),launchVisual:async info=>{
    runs.push(info);
    return service.launch(info);
  }});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  t.after(async()=>{
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(root),os.tmpdir());
    await fs.rm(root,{recursive:true,force:true});
  });
  const origin='http://127.0.0.1:'+server.address().port;
  const token=(await (await fetch(origin)).text()).match(/<script nonce="([^"]+)"/)[1];
  const api=payload=>fetch(origin+'/api',{method:'POST',headers:{'content-type':'application/json',origin,'X-M1-Token':token},
    body:JSON.stringify({project:'gear',revision:2,id,...payload})});
  const read=async(retain=true)=>(await api({action:'purchase_visual',item:0,retain})).json();
  return {api,read,row,runs,project,service,state,save};
}

test('续查中断后只显示已保存且可回读的第一份摘录，未提交的第二件不能借用凭据',async t=>{
  const {read,row,service}=await workspace(t);
  const first={status:'candidate',evidence,frame_sha256:'1'.repeat(64)};
  const second={status:'candidate',frame_sha256:'2'.repeat(64),evidence:{
    product:'第二件',variant:'12 V',heading:'12 V',quotes:['额定电压 12V'],link:'https://item.jd.com/1234.html'}};
  const start=(retain=true)=>{
    const single=singleReview(retain);
    single.accept({outcome:first});
    single.accept({visual_version:version,excerpt:true});
    single.accept({excerpt_continued:true});
    return single;
  };
  for (const next of [null,{status:'waiting_user'},{status:'interrupted'},{status:'incomplete'},second]) {
    const single=start();
    if (next) single.accept({outcome:next});
    service.launch=()=>single.result();
    row.visual_excerpt=excerpt();
    assert.deepEqual(await read(),{...row.visual_excerpt,status:'candidate',excerpt:true,retained:true});
    row.visual_excerpt=excerpt({version:'e'.repeat(64)});
    assert.equal((await read()).status,'incomplete');
  }
  const single=start();
  single.accept({outcome:second});
  single.accept({extension:'delivered',frame_sha256:second.frame_sha256});
  single.accept({extension:'retained',frame_sha256:second.frame_sha256});
  assert.equal(single.result().evidence,first.evidence);
  single.accept({visual_version:'a'.repeat(64)});
  assert.deepEqual(single.result(),{...second,retained:true,version:'a'.repeat(64)});
  single.accept({outcome:{status:'stale_scope'}});
  assert.equal(single.result().status,'stale_scope');
  assert.equal(start(false).result().retained,undefined);
});

test('进度只展示已知决策来源和受限动作，扩展等待不会冒充模型决策',()=>{
  const turn={action:'click',result:'applied',step:2,x:987,y:654,frame:'sensitive',seconds:24.481,
    vision:{model:'gpt-6.3-astra',effort:'high',unknown:'sensitive'}};
  assert.equal(traceLine({turn},3),'第 3 行 · 第 2 步 · 模型看图 gpt-6.3-astra (high) · 查看商品或选择规格 · 已执行 · 24.5 秒');
  for(const vision of [null,{model:'https://sensitive',effort:'high'},{model:'gpt-6',effort:'sensitive'}]) {
    const line=traceLine({turn:{...turn,vision,result:'sensitive'}},1);
    assert.match(line,/来源未确认.*未确认执行/);
    assert.doesNotMatch(line,/sensitive|987|654|模型看图/);
  }
  assert.equal(traceLine({turn:{...turn,action:'__proto__'}},4),'');
  assert.equal(traceLine({turn},null),'');
  assert.equal(traceLine({waiting:'sensitive'},4),'');
  assert.match(traceLine({waiting:'loading'},4),/^第 4 行 · 扩展 · 页面仍在加载/);
  assert.match(traceLine({visual_version:version,excerpt:true},4),/已保存参数摘录，仍待选型/);
  assert.match(traceLine({hold:'site_challenge'},4),/扩展.*本人|扩展.*验证/);
});

test('仅当前项目运行时显示最近十六条操作，同一动作连续轮询不会重复记入',async t=>{
  const {read,api,service}=await workspace(t);
  let go,ready;
  const started=new Promise(r=>ready=r),done=new Promise(r=>go=r);
  service.launch=async ({record})=>{
    for(let i=1;i<=20;i++) {
      const line=traceLine({turn:{step:i,action:'wait',result:'applied'}},1);
      record(line);record(line);
    }
    ready();
    await done;
    return {status:'incomplete'};
  };
  const current=read();
  await started;
  try {
    const progress=async project=>(await api({action:'progress',project})).json();
    const p=await progress('gear');
    assert.equal(p.visual_trace.length,16);
    assert.match(p.visual_trace[0],/第 5 步/);
    assert.match(p.visual_trace.at(-1),/第 20 步/);
    assert.equal((await progress('gear2')).visual_trace,undefined);
  } finally { go();await current; }
  assert.equal((await (await api({action:'progress'})).json()).visual_trace,undefined);
});

test('工作台回读同版摘录后才允许返回链接，试查和过期、变更、指定型号等情况均不能冒充入库',async t=>{
  const {api,read,row,runs,state,save}=await workspace(t);
  for(const extra of [{excerpt:true},{single:'grid'},{item_number:'2312'},{version},{evidence}])
    assert.equal((await api({action:'purchase_visual',item:0,retain:true,...extra})).status,400);
  assert.equal(runs.length,0);
  const trial=await read(false);
  assert.equal(trial.excerpt,true);
  assert.equal(trial.retained,undefined);
  assert.equal(trial.link,undefined);
  assert.equal((await read()).status,'incomplete');
  row.visual_excerpt=excerpt();
  const result=await read();
  assert.deepEqual(result,{...row.visual_excerpt,status:'candidate',excerpt:true,retained:true});
  for(const changed of [{observed_at:iso(10000)},{expires_at:iso(-1)},{version:'f'.repeat(64)},
    {status:'candidate'},{item_number:'444'},{product:'另一款 默认'},{heading:'规格参数'},
    {variant:'旧款'},{review:{status:'blocked'}},{quotes:['额定电流：2A']}]) {
    row.visual_excerpt=excerpt(changed);
    const bad=await read();
    assert.equal(bad.status,'incomplete',JSON.stringify(changed));
    assert.equal(bad.link,undefined);
    assert.equal(bad.retained,undefined);
  }
  state.purchase.items[0].specified='微型直流电机';
  await save();
  row.visual_excerpt=excerpt();
  assert.equal((await read()).status,'incomplete');
});

test('工作台批次回查已保存摘录，摘要不确认候选，下一轮仍能复查',async t=>{
  const {api,service,runs,row}=await workspace(t);
  service.launch=info=>{
    row.visual_excerpt=excerpt();
    info.checkpoint(0,version);
    return {status:'batch',reason:'complete',attempted:1,total:1,versions:{0:version}};
  };
  for(let n=0;n<2;n++){
    const response=await api({action:'purchase_visual_batch'});
    const out=await response.json();
    assert.equal(response.status,200);
    assert.equal(out.excerpts,1);
    assert.equal(out.saved,0);
    assert.equal(out.conflicts,undefined);
    assert.equal(out.archived,undefined);
    assert.deepEqual(runs[n].indices,[0]);
  }
});
