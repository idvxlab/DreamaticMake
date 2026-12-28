'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const path=require('node:path');
const fs=require('node:fs');
const project='engine', sheet='a'.repeat(32), candidate='b'.repeat(32), version='c'.repeat(64);
const trusted={isTrusted:true};
const snapshotURL='/purchase-check?p=engine&r=2&id='+sheet+'&v='+version;

function example(scope='release',revision=2) {
  return {project,revision,status:'blocked',
    purchase:{id:sheet,revision,items:[{name:'短轴电机'}]},
    trial:{available:true,revision,base:revision-1,summary:'本版装配资料'},
    work:{candidate:{id:candidate,previous:false,trial:{available:true,revision:revision+1,base:revision,summary:'待复核草稿'}}},
    purchase_check:{project,revision,sheet,version,scope,candidate:scope==='candidate'?candidate:'',
      summary:'1 项待核对，尚未确认安装接口。',expires_at:new Date(Date.now()+60000).toISOString()}};
}

function page(name) {
  const html=fs.readFileSync(path.resolve(__dirname,'../tools/m1-'+name+'.html'),'utf8');
  const script=html.match(/<script nonce="[^"]+">([\s\S]+?)<\/script>/)[1];
  new vm.Script(script);
  return {html,section(start,end) {
    const a=script.indexOf(start),b=script.indexOf(end,a);
    assert.ok(a>=0 && b>a,start);
    return script.slice(a,b);
  }};
}
const purchase=page('purchase'), bench=page('workbench');

// Execute the real page functions without loading a browser or hitting a
// server. Only a final click on a generated download link is recorded.
function client(state) {
  const fields={},downloads=[],messages=[],reads=[],refreshes=[];
  const node=(tag,textContent='',className='')=>({
    tag,textContent,className,children:[],isConnected:true,dataset:{},
    setAttribute(key,value){this[key]=value;},
    append(...entries){this.children.push(...entries);},
    replaceChildren(...entries){this.children=entries;},
    remove(){this.isConnected=false;},
    click(){downloads.push([this.href,this.download]);},
    entries(){return this.children.flatMap(n=>[n,...n.entries()]);}
  });
  const $=id=>fields[id]??=node('div');
  const ctx={$,el:node,node,URLSearchParams,state,fresh:structuredClone(state),project,requested:String(state.revision),
    shownId:state.purchase.id,searching:false,opening:false,busy:false,loading:false,control:false,
    document:{querySelectorAll:()=>[]},olderFiles:[],olderError:'',rev:n=>'r'+n,
    notice:m=>messages.push(m),live:m=>messages.push(m),fail:e=>messages.push(e.message),
    api:async action=>{reads.push(action);return ctx.fresh;},
    display:data=>{refreshes.push(data);ctx.state=data;ctx.list();},
    applyUpdate:data=>{refreshes.push(data);ctx.shownId=data.purchase.id;ctx.showPurchaseCheck(data);}};
  return {ctx,$,downloads,messages,reads,refreshes};
}
function orderPage(state=example()) {
  const p=client(state);
  vm.runInNewContext(purchase.section('function errorMessage(','let opening=')+
    purchase.section('function localTime(','function checkStatus(')+
    purchase.section('function visualText(','function visualLines(')+
    purchase.section('function pageURL(','function fail(')+
    purchase.section('function purchaseSnapshot(','function render('),p.ctx);
  p.ctx.showPurchaseCheck(state);
  p.button=p.$('downloadCheck');
  return p;
}
function workPage(state=example(),selected=state.revision) {
  const p=client(state);
  Object.assign(p.ctx,{selected,tab:'making'});
  vm.runInNewContext(bench.section('const runId=','const purchaseUpdates=')+
    bench.section('function weighingParts(','function trialLedger(')+
    bench.section('function driveReview(','async function showRevision('),p.ctx);
  p.ctx.list();
  const rows=p.$('results').entries();
  p.button=rows.find(n=>n.tag==='button' && n.textContent==='下载采购核对单');
  p.zip=rows.find(n=>n.tag==='a' && n.href.startsWith('/trial?'));
  p.copy=rows.map(n=>n.textContent).join('');
  return p;
}

test('trial names describe the check and parts without exposing internal paths',()=>{
  const p=workPage(),book={inventory:[{part:'board',name:'主控板'},{part:'horn',name:'舵盘'}]};
  const label=(id,parts)=>p.ctx.trialLabel({id,parts},book);
  assert.equal(label('passage/abcd',['board','horn']),'插拔通道试配 · 主控板');
  assert.equal(label('rotary_face/3/horn/board/low',['horn','board']),'旋转端面间隙 · 舵盘、主控板');
  assert.equal(label('support/board',['board']),'支承面试放 · 主控板');
  assert.equal(label('sample/01',['horn']),'局部试印 01 · 舵盘');
  assert.equal(label('travel/0',['horn','board','arm']),'断电检查行程 · 舵盘、主控板等 3 件');
});

function calibrationExample() {
  const data=example(),receipt='d'.repeat(64);
  data.servo_channels=[{part:'axis',controller:'board',pin:15,range_deg:[-30,30],axis:[0,0,1],
    limits_us:[1200,1800],moving:['shell']}];
  data.history=[{revision:2,sha256:'e'.repeat(64)}];
  data.purchase.items=[{part:'axis',visual_review:{status:'candidate',retained:true,version:receipt,
    observed_at:new Date(Date.now()-1000).toISOString(),expires_at:data.purchase_check.expires_at,
    variant:'定位型 <b>180°</b>',review:{status:'blocked'}}}];
  data.purchase_check.servo_rechecks=[{line:1,part:'axis',pin:15,version:receipt,
    text:'关节目标 -30° 到 30°，总行程 60°。按候选款标注线性估算约 52.5–55.5°，可能摆动不足。'}];
  return data;
}

test('只有本次正式版、此行此款和当前输出可显示空载复核提示',()=>{
  const data=calibrationExample(),p=workPage(data);
  const read=(d,v=2)=>p.ctx.servoAdvice(d,v,d.servo_channels);
  assert.match(read(data)[0].text,/GPIO15.*采购第 1 行.*定位型.*可能摆动不足/);
  assert.equal(read(data,1).length,0);
  for(const change of [
    d=>d.purchase_check.scope='candidate', d=>d.purchase_check.revision++,
    d=>d.purchase_check.sheet='e'.repeat(32), d=>d.project='another',
    d=>d.purchase.items[0].part='other',d=>d.servo_channels[0].pin++,
    d=>d.purchase.items[0].visual_review.version='f'.repeat(64),
    d=>d.purchase.items[0].visual_review.status='history',
    d=>d.purchase.items[0].visual_review.review.status='mismatch',
    d=>d.purchase.items[0].visual_review.expires_at=new Date(0).toISOString(),
    d=>delete d.purchase.items[0].visual_review,d=>delete d.purchase_check.servo_rechecks
  ]){
    const copy=structuredClone(data);change(copy);
    assert.equal(read(copy).length,0,change.toString());
  }
});

test('采购页授权下载订单、正式版和候选快照，点击前不产生目标地址，重读后仅传四个标识',async()=>{
  assert.match(purchase.html,/id="downloadCheck"[^>]*>下载采购核对单</);
  assert.match(purchase.html,/watchExpiry\(sheet,showPurchaseCheck\(state\)\)/);
  for (const scope of ['release','candidate','order']) {
    const state=example(scope);
    const p=orderPage(state);
    assert.equal(p.$('purchaseCheck').hidden,false);
    assert.equal(p.$('checkSummary').textContent,state.purchase_check.summary);
    assert.match(p.$('checkScope').textContent,/核对快照.*到期.*下单前仍需核实/);
    assert.equal(p.button.href,undefined);
    await p.button.onclick({isTrusted:false});
    assert.deepEqual(p.reads,[]);
    await p.button.onclick(trusted);
    assert.deepEqual(p.reads,['status']);
    assert.deepEqual(p.downloads,[[snapshotURL,'']]);
  }
});

test('缺少核对单，项目、版号、清单不匹配，过时或无效数据均无入口',()=>{
  for(const patch of [null,{project:'other'},{revision:3},{sheet:'e'.repeat(32)},{version:'C'.repeat(64)},
      {version:version.slice(1)},{scope:'wrong'},{candidate},{expires_at:'3025'},{expires_at:'2024-01-01T00:00:00Z'}]) {
    const data=example();
    data.purchase_check=patch && {...data.purchase_check,...patch};
    const p=orderPage(data);
    assert.equal(p.$('purchaseCheck').hidden,true);
    assert.equal(p.button.onclick,null);
    assert.equal(workPage(data).button,undefined);
  }
  const changed=example();
  changed.purchase.revision=1;
  assert.equal(orderPage(changed).$('purchaseCheck').hidden,true);
  assert.equal(workPage(changed).button,undefined);
});

test('布局比较只显示当前发布装配记录，不把备选稿或旧稿作为本版',()=>{
  const make=()=>{
    const state=example();
    state.parts=[{id:'partA',name:'控制板'}];
    state.passage_checks=[{revision:2,assembly_sha256:version}];
    state.layout_comparison={status:'preferred',selected_attempt:1,selected_assembly:version,candidates:[
      {attempt:1,assembly_sha256:version,metrics:[{part:'partA',gap_mm:1,clearance_mm:1,area_mm2:661.152}]},
      {attempt:2,assembly_sha256:'d'.repeat(64),metrics:[{part:'partA',gap_mm:1,clearance_mm:.96,area_mm2:647.8951}]}]};
    return state;
  };
  const view=workPage(make());
  assert.match(view.copy,/直插净距增加 0\.04 mm，支承投影增加 13\.26 mm²/);
  const equalArea=make();
  equalArea.layout_comparison.candidates[1].metrics[0].area_mm2=661.152;
  equalArea.layout_comparison.candidates[1].metrics[0].clearance_mm=.76;
  assert.match(workPage(equalArea).copy,/直插净距增加 0\.24 mm，支承投影不变/);
  const several=make(), cmp=several.layout_comparison;
  cmp.status='selected'; cmp.reason='选用支承较完整的布局。';
  cmp.candidates.push({...cmp.candidates[1],attempt:3,assembly_sha256:'f'.repeat(64)});
  assert.match(workPage(several).copy,/第 3 稿.*选用支承较完整的布局/);
  assert.doesNotMatch(workPage(several).copy,/直插净距增加/);
  assert.match(view.copy,/内部布局比较.*采用第 1 稿.*控制板.*1\.00 mm.*661\.15 mm².*本版采用.*0\.96 mm.*647\.90 mm².*对照稿/);
  assert.match(view.copy,/无法证明支承强度/);
  assert.doesNotMatch(workPage(make(),0).copy,/内部布局比较/);
  for(const edit of [s=>s.passage_checks[0].revision=1,s=>s.layout_comparison.selected_attempt=2,
            s=>s.layout_comparison.candidates[0].metrics[0].area_mm2=null,s=>s.layout_comparison.selected_assembly='e'.repeat(64)]){
    const state=make(); edit(state);
    assert.doesNotMatch(workPage(state).copy,/内部布局比较/);
  }
});

test('试制区只关联当前显示的可下载试制包，原正式和候选 ZIP 地址不变',async()=>{
  const release=workPage();
  assert.equal(release.zip.href,'/trial?p=engine&r=2');
  assert.match(release.copy,/本版装配资料.*本版的核对单.*快照.*下单前仍需核实/);
  await release.button.onclick(trusted);
  assert.deepEqual(release.downloads,[[snapshotURL,'']]);
  for(const base of [0,2]) {
    const draft=workPage(example('candidate',base),0);
    assert.equal(draft.zip.href,'/trial?p=engine&r='+base+'&id='+candidate);
    assert.match(draft.copy,/待复核草稿.*此草稿的核对单/);
    await draft.button.onclick(trusted);
    assert.deepEqual(draft.reads,['status']);
    assert.deepEqual(draft.downloads,[[snapshotURL.replace('r=2','r='+base),'']]);
  }
  for(const [scope,view] of [['order',0],['order',2],['release',1],['release',0],['candidate',2]]) {
    assert.equal(workPage(example(scope),view).button,undefined);
  }
  for(const edit of [d=>d.previous=true,d=>d.id='d'.repeat(32),d=>d.trial.available=false,
      d=>d.trial.revision=2,d=>d.trial.base=1]) {
    const data=example('candidate');
    edit(data.work.candidate);
    assert.equal(workPage(data,0).button,undefined);
  }
  const data=example();
  data.trial.available=false;
  assert.equal(workPage(data).button,undefined);
});

test('两处都拒绝过期下载，自动刷新当前状态并提示；不会把不同清单视为同一快照',async()=>{
  for (const view of [orderPage,workPage]) {
    for(const edit of [d=>d.purchase_check.version='d'.repeat(64),d=>d.purchase_check=null,
        d=>d.purchase_check.expires_at='2024-01-01T00:00:00Z',
        d=>d.purchase_check.sheet=d.purchase.id='e'.repeat(32)]) {
      const p=view();
      edit(p.ctx.fresh);
      await p.button.onclick(trusted);
      assert.deepEqual(p.reads,['status']);
      assert.deepEqual(p.downloads,[]);
      assert.equal(p.refreshes.length,1);
      assert.match(p.messages.at(-1),/未下载旧/);
    }
    const p=view();
    p.ctx.fresh=Promise.reject(new Error('离线'));
    await p.button.onclick(trusted);
    assert.deepEqual(p.downloads,[]);
    assert.match(p.messages.at(-1),/未下载/);
    assert.equal(p.button.disabled,false);
  }
});

test('等待状态期间切换草稿、换页或重绘时，旧按钮不能发起下载，快速双击只复核一次',async()=>{
  for (const view of [orderPage,workPage]) {
    const p=view();
    const waiting=Promise.withResolvers();
    p.ctx.fresh=waiting.promise;
    const action=p.button.onclick(trusted);
    await p.button.onclick(trusted);
    assert.deepEqual(p.reads,['status']);
    if(view===orderPage) p.ctx.showPurchaseCheck(example());
    else p.ctx.selected=0;
    waiting.resolve(example());
    await action;
    assert.deepEqual(p.downloads,[]);
  }
  const draft=workPage(example('candidate'),0);
  draft.ctx.fresh.work.candidate.id=draft.ctx.fresh.purchase_check.candidate='e'.repeat(32);
  await draft.button.onclick(trusted);
  assert.deepEqual(draft.downloads,[]);
  assert.equal(draft.refreshes.length,1);
});
