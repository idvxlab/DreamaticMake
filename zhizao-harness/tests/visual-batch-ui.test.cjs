'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const {traceLine}=require('../tools/visual-workbench.cjs');
const html=fs.readFileSync(path.resolve(__dirname,'../tools/m1-purchase.html'),'utf8');
const script=html.match(/<script nonce="[^"]+">([\s\S]+?)<\/script>/)[1];
const id='a'.repeat(32), project='trial', revision=2;
const trusted={isTrusted:true};

function candidate(variant='短轴') {
  return {status:'candidate',retained:true,version:'b'.repeat(64),link:'https://item.jd.com/123.html',product:'测试电机',variant,
    heading:'所选规格',quotes:['轴径 3 mm'],observed_at:new Date(Date.now()-10000).toISOString(),
    expires_at:new Date(Date.now()+60000).toISOString(),review:{status:'blocked',checks:[],gaps:[],summary:'安装位置待核对'}};
}
function mismatch(extra={}) {
  const v=candidate('前一款');
  v.review={...v.review,status:'mismatch',summary:'工作电压不满足要求。',
    checks:[{label:'工作电压=5 V',hard:true,status:'fail'}]};
  return {...v,...extra};
}
function state(pending=[0,1]) {
  const items=[0,1,2].map(index=>({name:'材料'+index,query:'通用件'+index,
    channels:[{platform:index===2?'Taobao':'JD',status:'not_searched'}]}));
  return {project,revision,purchase:{revision,id,items},visual_review_rows:[0,1],visual_batch_rows:pending};
}

function excerpt(extra={}) {
  const from=Date.now()-1000;
  return {status:'excerpt',single:'grid',item_number:'1234',link:'https://item.jd.com/1234.html',
    product:'微型电机 默认',variant:'默认',heading:'商品详情',quotes:['额定电流：200 mA','额定功率：3 W'],
    version:'e'.repeat(64),observed_at:new Date(from).toISOString(),expires_at:new Date(from+900000).toISOString(),...extra};
}
function contents(node) {
  return [node.textContent,...node.children.map(contents)].join(' ');
}

// Run the purchase page itself with a local DOM, deterministic timers and an
// in-memory /api. No browser, Python process or platform requests are started.
class Element {
  constructor(tag) {
    this.tag=tag;
    this.children=[];
    this.dataset={};
    this.className='';
    this.classList={add:name=>{this.className+=' '+name;},toggle(){}};
    this.textContent='';
  }
  setAttribute(key,value) { this[key]=value; }
  scrollIntoView() { this.scrolls=(this.scrolls||0)+1; }
  append(...nodes) { for(const n of nodes) n.parentElement=this; this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children=[]; this.append(...nodes); }
  remove() { this.parentElement.children=this.parentElement.children.filter(e=>e!==this); }
  get childElementCount() { return this.children.length; }
  querySelectorAll(selector) {
    const parts=selector.split(',');
    return this.children.flatMap(n=>{
      const matches=parts.some(p=>p.startsWith('.')?n.className.split(/\s/).includes(p.slice(1)):p===n.tag);
      return [...(matches?[n]:[]),...n.querySelectorAll(selector)];
    });
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
}
async function page(initial=state()) {
  const fields={},events={},calls=[],timers=new Map();
  for(const [,tag,key,rest] of html.matchAll(/<(\w+)\b[^>]*?\bid="([^"]+)"([^>]*)>/g)) {
    fields[key]=new Element(tag);
    fields[key].hidden=rest.includes('hidden');
  }
  const $=key=>fields[key];
  const api={status:()=>initial};
  const addEventListener=(key,fn)=>{events[key]=fn;};
  const context={URLSearchParams,AbortSignal,AbortController,window:{addEventListener},
    location:{search:'?project='+project+'&r='+revision+'&id='+id},history:{replaceState(){}},
    document:{getElementById:$,addEventListener,createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag)},
    setInterval(){},setTimeout(fn,delay){timers.set(fn,delay);return fn;},clearTimeout(fn){timers.delete(fn);},
    async fetch(url,options) {
      assert.equal(url,'/api');
      assert.equal(options.method,'POST');
      const body=JSON.parse(options.body);
      calls.push(body);
      const response=await api[body.action](options.signal);
      return {status:200,ok:true,json:async()=>response};
    }};
  await vm.runInNewContext(script.replace('load().catch(fail);','load();'),context);
  const tick=async delay=>{
    const fn=[...timers.keys()].find(fn=>delay==null || timers.get(fn)===delay);
    assert.ok(fn,'missing timer '+delay);
    timers.delete(fn);
    await fn();
  };
  return {$,api,events,calls,tick,context,start:()=>$('startVisualBatch').onclick(trusted),
    cards:()=>$('items').querySelectorAll('.visual-evidence')};
}

test('单项记录使用主机核实的来源，保留实时提示和展开状态，重新试查时清空',async()=>{
  const initial=state(),p=await page(initial),items=p.$('items');
  const panel=items.querySelector('.visual-review'), button=panel.querySelector('.compare');
  panel.isConnected=true;
  const ready=Promise.withResolvers(), done=Promise.withResolvers();
  p.api.purchase_visual=()=>{ready.resolve();return done.promise;};
  const line=traceLine({turn:{step:2,action:'click',result:'applied',seconds:24.5,
    vision:{model:'gpt-6.3-astra',effort:'high'}}},1);
  const wait=traceLine({waiting:'loading'},1);
  const unknown=traceLine({turn:{step:3,action:'click',result:'stale',vision:{model:'unconfirmed'}}},1);
  let snapshot={visual_step:'当前画面已更新',visual_trace:[line,wait],turn:{raw:'不展示原始事件'}};
  p.api.progress=()=>snapshot;
  const run=button.onclick(trusted);
  await ready.promise;
  await p.tick(650);
  const box=panel.querySelector('.visual-trace');
  assert.ok(box && !box.open && p.$('visualTraceSlot').hidden);
  assert.match(contents(panel),/当前画面已更新/);
  assert.match(contents(box),/近期操作记录 · 2 条.*扩展 · 页面仍在加载.*模型看图 gpt-6\.3-astra \(high\).*24\.5 秒/);
  assert.doesNotMatch(contents(box),/原始事件/);
  box.open=true;
  snapshot={visual_step:'点击结果待核实',visual_trace:[wait,unknown]};
  await p.tick(1200);
  assert.match(contents(box),/决策来源未确认.*页面已变化/);
  assert.doesNotMatch(contents(box),/gpt-6|模型看图/);
  assert.equal(box.querySelectorAll('li').length,2);
  assert.ok(box.open);
  for (const visual_trace of [undefined,[],[{}],[line.replace('第 1 行','第 2 行')],Array(17).fill(line),
    ['第 1 行 · 扩展 · '+'长'.repeat(161)],['第 1 行 · 扩展 · https://example.invalid/'],
    ['第 1 行 · 扩展 · <img>'],['第 1 行 · 扩展 · {"raw":"隐藏"}'],['第 1 行 · 其他商品原文']]) {
    snapshot={visual_trace,visual_step:'实时提示继续更新'};
    await p.tick(1200);
    assert.deepEqual(box.querySelectorAll('li').map(li=>li.textContent),[unknown,wait]);
  }
  assert.match(contents(panel),/实时提示继续更新/);
  const latest=state([1]),v=candidate();
  latest.purchase.items[0].visual_review=v;
  p.api.status=()=>latest;
  done.resolve(v);
  await run;
  assert.equal(items.querySelector('.visual-trace'),box);
  assert.ok(box.open);
  assert.ok(!items.querySelector('.visual-evidence').querySelector('details').open);
  assert.doesNotMatch(contents(items.querySelector('.visual-evidence')),/决策来源|页面仍在加载/);
  p.api.purchase_visual=()=>({status:'incomplete',message:'未收到新记录。'});
  await items.querySelector('.visual-trial').querySelector('button').onclick(trusted);
  assert.equal(items.querySelector('.visual-trace'),undefined);
  assert.ok(p.$('visualTraceSlot').hidden);
});

test('批量记录按本轮授权行更新，保留最后收到的快照，下一轮和换单清除',async()=>{
  const initial=state(),p=await page(initial),slot=p.$('visualTraceSlot');
  const ready=Promise.withResolvers(),done=Promise.withResolvers();
  const first=traceLine({batch_row:1},1),second=traceLine({excerpt_continued:true},2);
  const saved=traceLine({batch_saved:2,excerpt:true},2),latest=state();
  const reading=excerpt();
  latest.purchase.items[1].visual_excerpt=reading;
  const snapshot={busy:true,visual_step:'继续核对同一行',visual_trace:[first,second]};
  p.api.progress=()=>snapshot;
  p.api.purchase_visual_batch=()=>{ready.resolve();return done.promise;};
  const run=p.start();
  await ready.promise;
  await p.tick(650);
  assert.equal(slot.hidden,false);
  assert.equal(p.$('live').textContent,'继续核对同一行');
  const box=slot.querySelector('.visual-trace');
  assert.deepEqual(box.querySelectorAll('li').map(li=>li.textContent),[second,first]);
  box.open=true;
  snapshot.visual_checkpoint={index:1,id,revision,version:reading.version};
  p.api.status=()=>({...latest,busy:true,visual_trace:[first,second,saved]});
  await p.tick(1200);
  assert.deepEqual(box.querySelectorAll('li').map(li=>li.textContent),[saved,second,first]);
  assert.doesNotMatch(contents(box),/额定电流|微型电机/);
  assert.match(contents(p.$('visualRecent')),/额定电流/);
  p.api.status=()=>latest;
  done.resolve({status:'batch',total:2,attempted:2,saved:0,excerpts:1,message:'本轮已结束。'});
  await run;
  assert.ok(box.open && !slot.hidden);
  assert.match(contents(slot),/已保存参数摘录/);
  p.api.purchase_visual_batch=()=>({status:'batch',total:2,attempted:0,saved:0,message:'已停止。'});
  await p.start();
  assert.ok(slot.hidden && !slot.childElementCount);
  const follow=p.context.follow({...latest,busy:true,visual_trace:[second],visual_step:'正在跟踪另一个窗口'});
  assert.match(contents(slot),/正在继续查看同一物料/);
  p.api.progress=()=>({busy:false});
  await p.tick(1200);
  await follow;
  assert.equal(slot.hidden,false);
  const switched=structuredClone(latest);
  switched.purchase.id='c'.repeat(32);
  await p.context.follow(switched);
  assert.ok(slot.hidden && !slot.childElementCount);
  assert.doesNotMatch(contents(slot),/继续查看/);
});

test('京东摘录和旧候选分别保留版本，到期只移除摘录，不改变待查和续查',async()=>{
  const initial=state([1]), retained=candidate(), e=excerpt();
  Object.assign(initial.purchase.items[0],{visual_review:retained,visual_excerpt:e});
  initial.purchase.items[1].visual_excerpt=excerpt({version:'f'.repeat(64),heading:'规格参数'});
  initial.prefer_visual_batch=true;
  initial.purchase.items.pop();
  const p=await page(initial),items=p.$('items'),cards=items.querySelectorAll('.visual-excerpt');
  assert.equal(cards.length,2);
  assert.equal(cards[0].dataset.version,e.version);
  assert.equal(p.cards()[0].dataset.version,retained.version);
  assert.match(contents(cards[0]),/摘录.*未核实.*京东商品编号 1234.*额定电流：200 mA.*默认.*不计入候选.*额定电流不能代替峰值电流/);
  assert.doesNotMatch(contents(cards[0]),/视觉候选|厂家|已适配/);
  assert.equal(cards[0].querySelector('a'),undefined);
  assert.equal(p.$('visualStats').children[0].children[0].textContent,'1 项');
  assert.equal(p.$('visualStats').children[1].children[0].textContent,'1 项');
  assert.equal(p.context.visualKind(initial.purchase.items[1]),'pending');
  for(const card of cards) card.dataset.expires='1';
  p.context.removeExpiredVisual();
  assert.equal(items.querySelectorAll('.visual-excerpt').length,0);
  assert.equal(p.cards().length,1);
  assert.equal(p.$('visualBatch').hidden,false);
  assert.equal(p.$('visualStats').hidden,false);
  assert.deepEqual(p.calls.map(c=>c.action),['status']);
});

test('拒绝过时、伪造、混入判断或错放到候选槽的商品摘录',async()=>{
  for (const extra of [{expires_at:new Date(Date.now()-20).toISOString()},
      {expires_at:new Date(Date.now()+910000).toISOString()},{observed_at:new Date(Date.now()+5000).toISOString()},
      {heading:'另一个型号'},{link:'https://item.jd.com/7777.html'},{product:'电机 非默认'},
      {single:'selected'},{version:'a'.repeat(16)},{quotes:['购物车：3W']},{quotes:['额定电流：<a>']},
      {quotes:['电流：1A','电流：2A']},{review:candidate().review}]) {
    const initial=state();
    initial.purchase.items[0].visual_excerpt=excerpt(extra);
    initial.purchase.items[1].visual_review={...candidate(),single:'grid'};
    const p=await page(initial);
    assert.equal(p.$('items').querySelectorAll('.visual-excerpt').length,0,JSON.stringify(extra));
    assert.equal(p.cards().length,0);
  }
});

test('单行已存摘录必须重读同一版号，试查只显示临时原文，均不覆盖候选',async()=>{
  const initial=state([1]), old=candidate(), e=excerpt();
  initial.purchase.items[0].visual_review=old;
  const p=await page(initial),items=p.$('items');
  const trial=items.querySelector('.visual-trial').querySelector('button');
  const {version,link,expires_at,observed_at,...fields}=e;
  p.api.purchase_visual=()=>({...fields,status:'candidate',excerpt:true});
  await trial.onclick(trusted);
  const sample=items.querySelector('.visual-excerpt');
  assert.match(contents(sample),/仅本页试查，未保存/);
  assert.equal(sample.querySelector('button'),undefined);
  const latest=structuredClone(initial);
  latest.purchase.items[0].visual_excerpt=e;
  for(const good of [false,true]) {
    const panel=items.querySelector('.visual-review');
    panel.isConnected=true;
    p.api.purchase_visual=()=>({...e,status:'candidate',excerpt:true,retained:true,
      version:good?version:'d'.repeat(64),product:good?e.product:'回执中的伪造商品 默认'});
    p.api.status=()=>latest;
    await panel.querySelector('.compare').onclick(trusted);
    assert.match(p.$('live').textContent,good?/已保存京东商品页摘录/:/摘录已更新或到期/);
    assert.equal(items.querySelectorAll('.visual-excerpt').length,1);
    assert.doesNotMatch(contents(items),/伪造商品/);
    assert.equal(p.cards()[0].dataset.version,old.version);
  }
});

test('连续选型只展示本行新摘录的版本，和旧冲突同在时不得误增候选或取消重试',async()=>{
  const initial=state([0]),old=mismatch(),e=excerpt();
  initial.purchase.items[0].visual_review=old;
  const p=await page(initial),ready=Promise.withResolvers(),done=Promise.withResolvers();
  const latest=structuredClone(initial);
  latest.purchase.items[0].visual_excerpt=e;
  const pointer={index:0,revision,id,version:old.version};
  p.api.purchase_visual_batch=()=>{ready.resolve();return done.promise;};
  p.api.progress=()=>({visual_checkpoint:pointer});
  const run=p.start();
  await ready.promise;
  p.api.status=()=>latest;
  await p.tick(650);
  const recent=p.$('visualRecent');
  assert.ok(recent.hidden);
  pointer.version=e.version;
  await p.tick(1200);
  assert.equal(recent.hidden,false);
  assert.match(contents(recent),/商品页摘录.*未计入候选.*额定电流/);
  assert.doesNotMatch(contents(recent),/所选款式/);
  done.resolve({status:'batch',total:1,attempted:1,saved:0,excerpts:1,message:'另有 1 项仅摘录商家参数。'});
  await run;
  assert.match(p.$('live').textContent,/1 项仅摘录.*未计入候选/);
  assert.equal(p.$('visualBatch').hidden,false);
  assert.equal(p.context.visualKind(latest.purchase.items[0]),'conflict');
  assert.equal(p.cards().length,1);
  assert.equal(p.$('items').querySelectorAll('.visual-excerpt').length,1);
  p.api.purchase_visual_batch=()=>({status:'batch',total:1,attempted:1,saved:1,message:'错误当作新增候选'});
  await p.start();
  assert.doesNotMatch(p.$('live').textContent,/错误当作新增候选/);
});

test('同一物料先摘录再选中另一件商品，进度随版本更新，整单只计一行',async()=>{
  const initial=state([0]),e=excerpt(),v=candidate('加长轴');
  initial.prefer_visual_batch=true;
  initial.purchase.items.length=1;
  initial.visual_review_rows=[0];
  const p=await page(initial),ready=Promise.withResolvers(),done=Promise.withResolvers();
  assert.ok(p.$('visualContinuousOption').hidden);
  assert.match(html,/id="visualOrder">[^<]*0\.2\.9[^<]*摘录[^<]*同一行继续查找其他商品[^<]*只计一次/);
  assert.match(html,/跨屏读取单款和区分多款重复标题需 0\.2\.8/);
  const latest=structuredClone(initial),row=latest.purchase.items[0];
  const pointer={index:0,revision,id,version:e.version};
  p.api.purchase_visual_batch=()=>{ready.resolve();return done.promise;};
  p.api.progress=()=>({visual_checkpoint:pointer});
  const run=p.start();
  await ready.promise;
  row.visual_excerpt=e;
  p.api.status=()=>latest;
  await p.tick(650);
  const recent=p.$('visualRecent');
  assert.match(contents(recent),/微型电机 默认.*京东商品编号 1234.*额定电流/);
  assert.doesNotMatch(contents(recent),/测试电机|加长轴|轴径/);
  row.visual_review=v;
  latest.visual_batch_rows=[];
  pointer.version=v.version;
  await p.tick(1200);
  assert.match(contents(recent),/测试电机.*所选款式 · 加长轴.*轴径 3 mm/);
  assert.doesNotMatch(contents(recent),/默认|摘录|1234|额定电流/);
  done.resolve({status:'batch',total:1,attempted:1,saved:1,excerpts:0,message:'本轮新增 1 项待核候选。'});
  await run;
  assert.match(p.$('live').textContent,/本轮新增 1 项待核候选。 已查 1 \/ 1 项.*尚未核实/);
  assert.doesNotMatch(p.$('live').textContent,/仅摘录|已更新|待查|中断/);
  const panel=p.$('items').querySelector('.visual-review');
  const card=panel.querySelector('.visual-evidence'),grid=panel.querySelector('.visual-excerpt');
  assert.equal(p.cards().length,1);
  assert.equal(card.dataset.version,v.version);
  assert.equal(grid.dataset.version,e.version);
  assert.match(contents(card),/加长轴.*测试电机.*轴径 3 mm/);
  assert.doesNotMatch(contents(card),/默认|1234|额定电流|额定功率/);
  assert.match(contents(grid),/微型电机 默认.*京东商品编号 1234.*额定电流.*不能补充其他商品/);
  assert.doesNotMatch(contents(grid),/测试电机|加长轴|轴径|安装位置/);
  assert.equal(p.$('visualStats').children[0].children[0].textContent,'1 项');
  assert.equal(p.$('visualStats').children[1].children[0].textContent,'0 项');
  assert.ok(p.$('visualBatch').hidden);
  card.dataset.expires='1';
  p.context.removeExpiredVisual();
  assert.equal(p.cards().length,0);
  assert.equal(panel.querySelector('.visual-excerpt'),grid);
  assert.equal(p.calls.filter(c=>c.action==='purchase_visual_batch').length,1);
});

test('摘录与新冲突或归档同在按选款计，另一行仅摘录仍需续查，重复或漏报不采信',async()=>{
  for (const archive of [false,true]) for (const claimed of [0,1,2]) {
    const initial=state(),latest=structuredClone(initial),p=await page(initial);
    const [row,other]=latest.purchase.items;
    row.visual_excerpt=excerpt();
    other.visual_excerpt=excerpt({version:'f'.repeat(64)});
    if (archive) {
      const from=Date.now()-960000;
      row.visual_history={status:'history',version:'d'.repeat(64),product:'前一件商品',variant:'长轴',
        heading:'所选规格',quotes:['轴径 3 mm'],conflicts:[],retry_allowed:true,
        observed_at:new Date(from).toISOString(),expires_at:new Date(from+86400000).toISOString()};
    } else row.visual_review=mismatch();
    latest.visual_batch_rows=archive?[1]:[1,0];
    p.api.purchase_visual_batch=()=>{
      p.api.status=()=>latest;
      return {status:'batch',total:2,attempted:2,saved:0,excerpts:claimed,
        ...(archive?{archived:1}:{conflicts:1}),message:'批次计数相符。'};
    };
    await p.start();
    const text=p.$('live').textContent;
    if (claimed===1) assert.match(text,/批次计数相符。 已查 2 \/ 2 项.*摘录未计入候选/);
    else {
      assert.doesNotMatch(text,/批次计数相符/);
      assert.match(text,/另有 1 项商品页摘录，未计入候选/);
    }
    assert.equal(p.$('items').querySelectorAll('.visual-excerpt').length,2);
    const first=p.$('items').children[0];
    const choice=first.querySelector(archive?'.visual-history':'.visual-evidence');
    assert.match(contents(choice),/轴径 3 mm/);
    assert.doesNotMatch(contents(choice),/默认|额定电流/);
    assert.equal(p.context.visualKind(row),archive?'history':'conflict');
    assert.equal(p.context.visualKind(other),'pending');
    assert.match(text,archive?/还有 1 项待查/:/还有 2 项待查/);
  }
});

test('仅显示后端授权的京东待查范围，空清单、非京东、已保留和越界行没有批量入口',async()=>{
  assert.match(html,/id="startVisualBatch"[^>]*>京东逐项选型</);
  assert.match(html,/id="visualScope"[^>]*>[^<]*模型看页面截图决定下一步[^<]*扩展执行点击和滚动[^<]*整单选型和继续未完成检索按预设流程/);
  assert.match(html,/id="visualScope"[^>]*>[^<]*原采购专用标签页[^<]*按顺序只读[^<]*最长 20 分钟[^<]*本人[^<]*商家原文[^<]*尚未核实/);
  const kept=state([0]);
  kept.purchase.items[0].visual_review=candidate();
  for (const data of [state([]),{...state(),visual_batch_rows:undefined},state([0,0]),state([0,1,2]),
      {...state([2]),visual_review_rows:[2]},state([-1]),state([0.1]),state(Array.from({length:65},(_,i)=>i)),
      {...state(),visual_review_rows:undefined},kept]) {
    const p=await page(data);
    assert.equal(p.$('visualBatch').hidden,true);
    await p.start();
    assert.deepEqual(p.calls.map(c=>c.action),['status']);
  }
  const p=await page();
  assert.equal(p.$('visualBatch').hidden,false);
  assert.match(p.$('visualCount').textContent,/2 项/);
  await p.$('startVisualBatch').onclick({isTrusted:false});
  assert.deepEqual(p.calls.map(c=>c.action),['status']);
});

function offline() {
  const d=state([]);
  delete d.visual_review_rows;
  delete d.visual_batch_rows;
  d.study_channels=['JD'];
  d.online_study_controls=d.online_visual_controls=true;
  d.visual_online_rows=[0,2];
  for (const item of d.purchase.items) item.channels=[{platform:'JD',status:'not_searched'}];
  d.purchase.items[1].next_query='';
  d.purchase.items[2].next_query='带端子 3 mm';
  return d;
}
function prepared() {
  const d=offline();
  d.purchase.id='c'.repeat(32);
  d.visual_review_rows=d.visual_batch_rows=[0,2];
  delete d.visual_online_rows;
  delete d.study_channels;
  delete d.online_visual_controls;
  delete d.online_study_controls;
  return d;
}
test('离线单展示京东逐项联网范围，允许仅京东，未获授权与无效行都不能启动',async()=>{
  const p=await page(offline());
  assert.equal(p.$('visualBatch').hidden,false);
  assert.equal(p.$('visualOnlineHint').hidden,false);
  assert.equal(p.$('onlineJD').hidden,false);
  assert.equal(p.$('startVisualBatch').textContent,'用京东逐项选型');
  assert.deepEqual(p.$('visualOnlineQueries').children.map(n=>n.textContent),[
    '第 1 项 · 材料0 · 通用件0','第 3 项 · 材料2 · 带端子 3 mm']);
  await p.$('startVisualBatch').onclick({isTrusted:false});
  assert.deepEqual(p.calls.map(c=>c.action),['status']);
  for(const mutate of [
    d=>delete d.online_visual_controls,d=>d.online_visual_controls='true',
    d=>d.study_channels=['Taobao'],d=>d.study_channels='JD',
    d=>d.visual_online_rows=[],d=>d.visual_online_rows=[0,0],d=>d.visual_online_rows=[1],
    d=>d.visual_online_rows=['2'],d=>d.visual_online_rows=[3],
    d=>d.purchase.items[0].channels=[{platform:'Taobao'}],
    d=>d.procurement={status:'blocked'},d=>d.status='changed'
  ]) {
    const initial=offline();
    mutate(initial);
    const blocked=await page(initial);
    assert.equal(blocked.$('visualBatch').hidden,true,String(mutate));
    await blocked.start();
    assert.deepEqual(blocked.calls.map(c=>c.action),['status']);
  }
});
test('创建京东工作单后在原页核对新清单并启动一次批量连接，原单不再接受点击',async()=>{
  const p=await page(offline()),next=prepared(),started=Promise.withResolvers(),done=Promise.withResolvers();
  const old=p.$('startVisualBatch').onclick, urls=[];
  p.context.history.replaceState=(_,__,url)=>urls.push(url);
  p.api.purchase_visual_online=()=>{p.api.status=()=>next;return {revision,id:next.purchase.id};};
  p.api.purchase_visual_batch=signal=>{started.resolve(signal);return done.promise;};
  const run=p.start();
  const signal=await started.promise;
  assert.equal(signal.aborted,false);
  assert.deepEqual(urls,['/purchase?project=trial&r=2&id='+next.purchase.id]);
  assert.equal(p.$('stopVisualBatch').hidden,false);
  assert.equal(p.$('visualOnlineHint').hidden,true);
  assert.equal(p.$('visualBatch').scrolls,1);
  assert.ok(p.$('items').querySelectorAll('.compare').every(b=>b.disabled));
  await old(trusted);
  await p.start();
  done.resolve({status:'batch',total:2,attempted:0,saved:0,message:'本轮中断。'});
  await run;
  await old(trusted);
  assert.equal(p.$('visualBatch').scrolls,1);
  assert.deepEqual(p.calls.filter(c=>c.action!=='status'),[
    {project,action:'purchase_visual_online',revision,id},
    {project,action:'purchase_visual_batch',revision,id:next.purchase.id}
  ]);
  assert.equal(p.$('startVisualBatch').textContent,'京东逐项选型');
  assert.equal(p.$('startVisualBatch').disabled,false);
});
test('切换前后要求清单、行号、顺序、物料和有效检索词完全相同，不自动改用其他采购驱动',async()=>{
  for(const mutate of [d=>d.purchase.items[2].next_query='另一检索词',
    d=>d.purchase.items[0].quantity='12件',d=>d.purchase.items[2].part='new',
    d=>d.purchase.items[2].name='替换',d=>d.purchase.items[1].detail='已更改',
    d=>d.purchase.items[0].criteria=['另一规格'],d=>d.purchase.items.pop()]) {
    const p=await page(offline()),fresh=offline();
    mutate(fresh);
    p.api.status=()=>fresh;
    await p.start();
    assert.deepEqual(p.calls.map(c=>c.action),['status','status'],String(mutate));
  }
  for(const mutate of [d=>d.purchase.items[2].next_query='另一检索词',d=>d.purchase.items.reverse(),
    d=>d.visual_batch_rows=[2,0],d=>d.visual_batch_rows=[2],d=>d.visual_review_rows=[0],
    d=>d.purchase.items[0].channels.push({platform:'Taobao'}),d=>d.purchase.id='f'.repeat(32),
    d=>d.purchase.id=id,d=>d.busy=true,d=>d.status='changed',d=>d.procurement={status:'running'},
    d=>d.project='other',d=>d.revision++,(_,r)=>r.id='not-an-id',(_,r)=>r.revision++]) {
    const p=await page(offline()),next=prepared(),reply={revision,id:next.purchase.id};
    mutate(next,reply);
    p.api.purchase_visual_online=()=>{p.api.status=()=>next;return reply;};
    await p.start();
    assert.deepEqual(p.calls.map(c=>c.action),['status','status','purchase_visual_online','status'],String(mutate));
  }
});
test('准备时响应中断、或切换后的状态回读期间停止，都跟随已建新单，不重发',async()=>{
  for(const mode of ['network','before','after','pagehide','missing']) {
    const p=await page(offline()),next=prepared(),urls=[];
    p.context.history.replaceState=(_,__,url)=>urls.push(url);
    const stop=()=>p.$('stopVisualBatch').onclick(trusted);
    p.api.purchase_visual_online=signal=>{
      p.api.status=()=>{
        if(mode==='after')stop();
        if(mode==='pagehide')p.events.pagehide();
        return next;
      };
      if(mode==='network')throw new Error('请求中断');
      if(mode==='before'){stop();assert.ok(signal.aborted);}
      if(mode==='missing')return {};
      return {revision,id:next.purchase.id};
    };
    await p.start();
    assert.deepEqual(p.calls.map(c=>c.action),['status','status','purchase_visual_online','status'],mode);
    assert.equal(p.$('visualBatch').scrolls,undefined);
    assert.deepEqual(urls,['/purchase?project=trial&r=2&id='+next.purchase.id]);
    assert.equal(p.$('startVisualBatch').textContent,'京东逐项选型');
    assert.equal(p.$('startVisualBatch').disabled,false);
    assert.equal(p.$('stopVisualBatch').hidden,true);
  }
});

test('中断后只等待本机写入落地，工作单已确认时丢失状态回复也能刷新到新单',async()=>{
  for (const lost of ['prepare','status']) {
    const p=await page(offline()),next=prepared(),urls=[],waiting=Promise.withResolvers();
    p.context.history.replaceState=(_,__,url)=>urls.push(url);
    p.api.purchase_visual_online=signal=>{
      if (lost==='status') {
        p.api.status=()=>{throw new Error('无法连接');};
        return {id:next.purchase.id,revision};
      }
      p.$('stopVisualBatch').onclick(trusted);
      assert.equal(signal.aborted,true);
      p.api.status=()=>{
        p.api.status=()=>next;
        waiting.resolve();
        return {...offline(),busy:true};
      };
      throw new Error('连接已中断');
    };
    const run=p.start();
    if (lost==='prepare') {
      await waiting.promise;
      await new Promise(resolve=>setImmediate(resolve));
      await p.tick(700);
    }
    await run;
    assert.deepEqual(urls,['/purchase?project=trial&r=2&id='+next.purchase.id]);
    assert.deepEqual(p.calls.filter(c=>c.action!=='status'),[{project,action:'purchase_visual_online',revision,id}]);
    if (lost==='status') {
      assert.equal(p.$('batch').hidden,true);
      assert.equal(p.$('retry').hidden,false);
    } else assert.equal(p.$('startVisualBatch').textContent,'京东逐项选型');
  }
});

function preferredOrder() {
  const d=prepared();
  d.purchase.id=id;
  d.prefer_visual_batch=true;
  d.procurement={status:'blocked',step:'旧队列有 3 项未完成检索',pending:3,total:3,
    completed:0,study:{remaining:3,screened:0,read:0,verified:0}};
  d.market_switch_controls=true;
  d.switch_channels=['Taobao'];
  return d;
}
test('视觉工作单以逐项选型为主，传统检索、统计及换站须主动展开，未授权时保留原界面',async()=>{
  const data=preferredOrder();
  data.purchase.items[0].visual_review=candidate();
  data.visual_batch_rows=[2];
  const p=await page(data);
  assert.equal(p.$('batchTitle').textContent,'京东逐项选型 · 3 项物料');
  assert.equal(p.$('startVisualBatch').textContent,'继续京东逐项选型');
  assert.equal(p.$('live').hidden,true);
  await p.context.follow(data);
  assert.equal(p.$('live').hidden,true,'工作台状态广播不应重新显示旧检索进度');
  assert.equal(p.$('legacySearch').hidden,true);
  assert.equal(p.$('visualStats').hidden,false);
  const metrics=p.$('visualStats').children;
  assert.deepEqual(metrics.slice(0,3).map(n=>n.textContent+n.children[0].textContent),
    ['已读参数 1 项','待查 1 项','历史记录 0 项']);
  assert.match(metrics.at(-1).textContent,/仍需核对/);
  const toggle=p.$('otherSearch');
  assert.equal(toggle.hidden,false);
  assert.equal(toggle.textContent,'其他检索方式与换站');
  toggle.onclick({isTrusted:false});
  assert.equal(p.$('legacySearch').hidden,true);
  toggle.onclick(trusted);
  assert.equal(toggle['aria-expanded'],'true');
  assert.equal(p.$('legacySearch').hidden,false);
  assert.equal(p.$('switchMarket').textContent,'改用淘宝整单选型');
  assert.equal(p.$('resumePurchase').textContent,'继续传统检索');
  assert.equal(p.$('studyAll').textContent,'传统整单选型');
  toggle.onclick(trusted);
  assert.equal(p.$('legacySearch').hidden,true);
  assert.deepEqual(p.calls.map(c=>c.action),['status']);
  for(const mutate of [d=>delete d.prefer_visual_batch,d=>d.prefer_visual_batch='true',
      d=>d.purchase.items[1].channels.push({platform:'Taobao'})]) {
    const untouched=preferredOrder();
    mutate(untouched);
    const other=await page(untouched);
    assert.equal(other.$('legacySearch').hidden,false);
    assert.equal(other.$('otherSearch').hidden,true);
    assert.equal(other.$('visualStats').hidden,true);
    assert.equal(other.$('resumePurchase').textContent,'继续未完成检索');
    assert.equal(other.$('startVisualBatch').textContent,'京东逐项选型');
  }
});

test('停止后保留视觉续查，冲突单独说明，刷新、展开和收起均不自动启动',async()=>{
  const base=preferredOrder(),p=await page(base),started=Promise.withResolvers();
  p.api.purchase_visual_batch=signal=>new Promise((_,reject)=>{
    signal.addEventListener('abort',()=>reject(new Error('中止')));
    started.resolve();
  });
  const run=p.start();
  await started.promise;
  assert.equal(p.$('stopVisualBatch').hidden,false);
  const latest=preferredOrder();
  latest.purchase.items[0].visual_review=mismatch();
  latest.visual_batch_rows=[2,0];
  p.api.status=()=>latest;
  p.$('stopVisualBatch').onclick(trusted);
  await run;
  assert.equal(p.$('startVisualBatch').textContent,'继续京东逐项选型');
  assert.equal(p.$('visualBatch').scrolls,undefined);
  assert.equal(p.$('startVisualBatch').hidden,false);
  assert.equal(p.$('legacySearch').hidden,true);
  assert.match(p.$('visualStats').children.at(-1).textContent,/有 1 项规格不符/);
  assert.match(p.$('live').textContent,/已停止逐项选型.*继续京东逐项选型/);
  assert.deepEqual(p.calls.map(c=>c.action),['status','status','purchase_visual_batch','status']);
  const again=await page(latest);
  assert.equal(again.$('legacySearch').hidden,true);
  assert.equal(again.$('startVisualBatch').textContent,'继续京东逐项选型');
  assert.deepEqual(again.calls.map(c=>c.action),['status']);
  latest.purchase.items[0].visual_review.expires_at=new Date(Date.now()-1).toISOString();
  again.context.removeExpiredVisual();
  // The cards are timestamped at render; render a fresh expired copy as well.
  const expired=await page(latest);
  assert.equal(expired.$('visualStats').children[0].children[0].textContent,'0 项');
});

test('启动与进度只发本版标识，互斥，结束后只从最新状态显示已保留的候选和续查行',async()=>{
  const p=await page();
  const ready=Promise.withResolvers(),done=Promise.withResolvers();
  p.api.purchase_visual_batch=signal=>{ready.resolve(signal);return done.promise;};
  p.api.progress=()=>({visual_step:'第 1 项 · 在原标签页完成验证'});
  const run=p.start();
  assert.equal((await ready.promise).aborted,false);
  await p.tick(650);
  assert.match(p.$('live').textContent,/第 1 项 · 在原标签页完成验证/);
  assert.equal(p.$('stopVisualBatch').hidden,false);
  assert.equal(p.$('searchAll').disabled,true);
  const single=p.$('items').querySelector('.compare');
  assert.equal(single.disabled,true);
  await single.onclick(trusted);
  await p.start();
  p.$('searchAll').onclick(trusted);
  const next=state([1]);
  next.purchase.items[0].visual_review=candidate('已保留短轴');
  p.api.status=()=>next;
  done.resolve({status:'batch',message:'本轮新增 1 项仍有效的候选。',attempted:2,saved:1,total:2,variant:'不得插入卡片'});
  await run;
  assert.deepEqual(p.calls.map(c=>c.action),['status','status','purchase_visual_batch','progress','status']);
  assert.deepEqual(p.calls[2],{project,action:'purchase_visual_batch',revision,id});
  assert.equal(p.cards().length,1);
  assert.match(p.cards()[0].querySelector('strong').textContent,/已保留短轴/);
  assert.equal(p.$('searchAll').disabled,false);
  assert.equal(p.$('stopVisualBatch').hidden,true);
  assert.match(p.$('live').textContent,/1 项仍有效的候选.*2 \/ 2 项.*尚未核实.*1 项待查/);
  assert.match(p.$('visualCount').textContent,/1 项/);
  p.api.purchase_visual_batch=()=>{
    next.visual_batch_rows=[];
    next.purchase.items[1].visual_review=candidate('长轴');
    return {status:'batch',message:'本轮结束。',attempted:1,saved:1,total:1};
  };
  await p.start();
  assert.equal(p.cards().length,2);
  assert.equal(p.$('visualBatch').hidden,true);
  assert.deepEqual(p.calls.filter(c=>c.action==='purchase_visual_batch'),[p.calls[2],p.calls[2]]);
});

test('连续选型时只显示在本版清单独立回读的候选，进度中的商家文本和旧指针均无效',async()=>{
  const p=await page(),ready=Promise.withResolvers(),done=Promise.withResolvers();
  const v=candidate('12V 低速款'), latest=state([1]),recent=p.$('visualRecent');
  latest.purchase.items[0].visual_review=v;
  latest.prefer_visual_batch=true;
  latest.purchase.items.pop();
  const pointer={index:0,revision,id,version:'f'.repeat(64),variant:'伪造的进度商品'};
  p.api.purchase_visual_batch=signal=>{ready.resolve(signal);return done.promise;};
  p.api.progress=()=>({visual_step:'第 2 项',visual_checkpoint:pointer});
  const run=p.start();
  await ready.promise;
  p.api.status=()=>latest;
  await p.tick(650);
  assert.equal(recent.hidden,true);
  pointer.version=v.version;
  await p.tick(1200);
  assert.equal(recent.hidden,false);
  assert.match(recent.children[0].textContent,/第 1 行.*已回读，待核实/);
  assert.equal(recent.children[1].textContent,'所选款式 · 12V 低速款');
  assert.equal(p.$('visualStats').children[0].children[0].textContent,'1 项');
  assert.equal(p.$('visualStats').children[1].children[0].textContent,'1 项');
  assert.match(recent.children[2].textContent,/轴径 3 mm/);
  assert.equal(p.$('stopVisualBatch').hidden,false);
  const reads=()=>p.calls.filter(c=>c.action==='status').length;
  const count=reads();
  await p.tick(1200);
  assert.equal(reads(),count);
  recent.dataset.expires='1';
  p.$('visualStats').dataset.expires='1';
  p.context.removeExpiredVisual();
  assert.ok(recent.hidden);
  assert.ok(p.$('visualStats').hidden);
  for (const invalid of [{index:2},{revision:5},{id:'d'.repeat(32)}]) {
    p.api.progress=()=>({visual_checkpoint:{...pointer,version:'e'.repeat(64),...invalid}});
    await p.tick(1200);
    assert.ok(recent.hidden);
    assert.equal(reads(),count);
  }
  done.resolve({status:'batch',message:'结束',attempted:2,saved:1,total:2});
  await run;
  assert.equal(recent.children.length,0);
  assert.equal(p.cards().length,1);
});

test('连续授权只作用于明示的一轮，单行无此选项，取消不沿用',async()=>{
  const p=await page();
  const flag=p.$('visualContinuous');
  assert.equal(p.$('visualContinuousOption').hidden,false);
  assert.equal(flag.checked,false);
  assert.match(p.$('visualContinuousLabel').textContent,/24 分钟/);
  p.api.purchase_visual_batch=()=>{
    assert.equal(flag.disabled,true);
    return {status:'incomplete',message:'本轮已停止'};
  };
  flag.checked=true;
  await p.start();
  assert.equal(flag.checked,false);
  assert.equal(flag.disabled,false);
  await p.start();
  const batch=p.calls.filter(c=>c.action==='purchase_visual_batch');
  assert.deepEqual(batch.map(c=>c.continuousMinutes),[24,undefined]);
  const single=await page(state([0]));
  assert.equal(single.$('visualContinuousOption').hidden,true);
  single.$('visualContinuous').checked=true;
  single.api.purchase_visual_batch=()=>({status:'incomplete'});
  await single.start();
  assert.ok(single.calls.every(c=>!Object.hasOwn(c,'continuousMinutes')));
});

test('中止请求、关闭采购页和网络中断会回读已保存的行，不自动续查',async()=>{
  for(const mode of ['stop','pagehide','network']) {
    const p=await page(),ready=Promise.withResolvers();
    p.api.purchase_visual_batch=signal=>new Promise((_,reject)=>{
      const next=state([1]);
      next.purchase.items[0].visual_review=candidate();
      p.api.status=()=>next;
      ready.resolve(signal);
      signal.addEventListener('abort',()=>reject(signal.reason));
      if(mode==='network') reject(new Error('断开'));
    });
    const run=p.start();
    const signal=await ready.promise;
    if (mode==='stop') p.$('stopVisualBatch').onclick(trusted);
    if (mode==='pagehide') p.events.pagehide();
    await run;
    assert.equal(signal.aborted,mode!=='network');
    assert.equal(p.cards().length,1);
    assert.match(p.$('live').textContent,/1 项待查/);
    assert.deepEqual(p.calls.map(c=>c.action),['status','status','purchase_visual_batch','status']);
  }
});

test('阻塞或回读失败保留旧卡片，不用返回正文虚构成功',async()=>{
  const initial=state([1]);
  initial.purchase.items[0].visual_review=candidate();
  const p=await page(initial);
  p.api.purchase_visual_batch=()=>({status:'incomplete',message:'请在原标签页处理验证。'});
  await p.start();
  assert.equal(p.cards().length,1);
  assert.match(p.$('live').textContent,/处理验证.*1 项待查/);
  p.api.purchase_visual_batch=()=>({status:'batch',total:1,attempted:1,saved:1,message:'伪造的成功提示'});
  await p.start();
  assert.doesNotMatch(p.$('live').textContent,/伪造的成功提示/);
  assert.equal(p.cards().length,1);
  p.api.purchase_visual_batch=()=>{p.api.status=()=>{throw new Error('未连接');};return {status:'incomplete'};};
  await p.start();
  assert.equal(p.cards().length,1);
  assert.match(p.$('live').textContent,/仍显示上次清单/);
});

test('更换待查范围、清单、版本或已有采购任务时拒绝旧授权，操作中变更清单不呈现过期结果',async()=>{
  const changed=state();
  changed.purchase.id='b'.repeat(32);
  for(const data of [state([0]),state([1,0]),changed,{...state(),busy:true},{...state(),status:'changed'},
      {...state(),procurement:{status:'running'}},{...state(),revision:4}]) {
    const p=await page();
    p.api.status=()=>data;
    await p.start();
    assert.deepEqual(p.calls.map(c=>c.action),['status','status']);
  }
  const p=await page();
  p.api.purchase_visual_batch=()=>{
    p.api.status=()=>changed;
    return {status:'batch',total:2,attempted:2,saved:2,message:'旧清单成功'};
  };
  await p.start();
  assert.equal(p.$('batch').hidden,true);
  assert.equal(p.$('latest').hidden,false);
  assert.match(p.$('feedback').textContent,/清单已更新/);
  assert.doesNotMatch(p.$('live').textContent,/旧清单成功/);
});

test('旧候选无版本号不阻塞检索，已过期的候选按本版状态恢复入口，不自动提交',async()=>{
  const old=state([0]);
  old.purchase.items[0].visual_review={...candidate(),version:undefined};
  assert.equal((await page(old)).$('visualBatch').hidden,false);
  const initial=state([]);
  initial.purchase.items[0].visual_review=candidate();
  const p=await page(initial);
  assert.equal(p.$('visualBatch').hidden,true);
  assert.equal(p.cards().length,1);
  initial.purchase.items[0].visual_review.expires_at=new Date(Date.now()-1).toISOString();
  p.api.status=()=>state([0]);
  await p.tick();
  assert.equal(p.cards().length,0);
  assert.equal(p.$('visualBatch').hidden,false);
  assert.deepEqual(p.calls.map(c=>c.action),['status','status']);
});

test('单行操作进行中也不能启动批量查询',async()=>{
  const p=await page(),pending=Promise.withResolvers();
  p.api.purchase_visual=()=>pending.promise;
  const run=p.$('items').querySelector('.compare').onclick(trusted);
  assert.equal(p.$('startVisualBatch').disabled,true);
  await p.start();
  pending.resolve({status:'incomplete',message:'暂时没有可核对的参数。'});
  await run;
  assert.equal(p.$('startVisualBatch').disabled,false);
  assert.deepEqual(p.calls.map(c=>c.action),['status','purchase_visual']);
});

test('续查可换的冲突款，略过指定款式和已核实的行，换款前再次核对原记录',async()=>{
  assert.match(html,/id="visualOrder">[^<]*先查新物料[^<]*过期记录[^<]*规格不符[^<]*指定的款式/);
  for (const retry of [undefined,true,false,'true']) {
    const initial=state([0]);
    initial.purchase.items[0].visual_review=mismatch({retry_allowed:retry});
    const p=await page(initial);
    assert.equal(p.$('visualBatch').hidden,!(retry===true || retry===undefined));
    if (!p.$('visualBatch').hidden) {
      assert.match(p.$('visualCount').textContent,/1 项规格不符.*其他款式/);
      assert.equal(p.context.needsVisualLookup({study:{review:{status:'verified'}},visual_review:mismatch()}),false);
      const changed=structuredClone(initial);
      changed.purchase.items[0].visual_review.version='c'.repeat(64);
      p.api.status=()=>changed;
      await p.start();
      assert.match(p.$('live').textContent,/待查物料已变化/);
    } else await p.start();
    if (retry===false)
      assert.ok(p.cards()[0].querySelectorAll('p').some(n=>n.textContent.includes('不会自动替换')));
    assert.ok(!p.calls.some(c=>c.action==='purchase_visual_batch'));
  }
});

test('续查中断不把原有冲突算作成功；换到新款后只读回本行硬条件和初筛提示',async()=>{
  const data=state([0]);
  data.purchase.items[0].visual_review=mismatch();
  const p=await page(data);
  p.api.purchase_visual_batch=()=>({status:'batch',total:1,attempted:1,saved:0,message:'本轮中断。'});
  await p.start();
  assert.match(p.$('live').textContent,/本轮中断.*1 项待查/);
  assert.equal(p.$('visualBatch').hidden,false);
  p.api.purchase_visual_batch=()=>{
    const next=state([]);
    next.purchase.items[0].criteria=['工作电压=5 V'];
    next.purchase.items[0].visual_review={...candidate('新款'),version:'d'.repeat(64),excluded:[
      {conflicts:['工作电压=5 V'],different_product:true,link:'https://example.org/hidden'},
      {conflicts:['工作电压=5 V'],different_product:false},
      {conflicts:['<svg onload=bad>'],different_product:true},
      {conflicts:['不属于本行的条件'],different_product:true},
      {conflicts:['工作电压=5 V'],different_product:'text'}]};
    p.api.status=()=>next;
    return {status:'batch',total:1,attempted:1,saved:1,message:'新增 1 项待核候选。'};
  };
  await p.start();
  assert.match(p.$('live').textContent,/新增 1 项待核候选/);
  assert.equal(p.$('visualBatch').hidden,true);
  const card=p.cards()[0];
  assert.match(card.querySelector('strong').textContent,/新款/);
  const paragraphs=card.querySelectorAll('p').map(n=>n.textContent);
  assert.equal(paragraphs.filter(p=>p.startsWith('初筛')).length,2);
  assert.match(paragraphs.join(''),/初筛.*工作电压=5 V.*其他商品.*其他款式/);
  assert.doesNotMatch(paragraphs.join(''),/不属于|example\.org|<svg|前一款/);
});

test('新冲突不给成功计数，刷新后仍有续查入口',async()=>{
  for (const valid of [true,false]) {
    const p=await page(state([0]));
    p.api.purchase_visual_batch=()=>{
      const next=state([0]);
      next.purchase.items[0].visual_review=mismatch();
      p.api.status=()=>next;
      return valid?{status:'batch',total:1,attempted:1,saved:0,conflicts:1,message:'本轮 1 项规格不符。'}:
        {status:'batch',total:1,attempted:1,saved:1,message:'虚假的可用候选'};
    };
    await p.start();
    assert.match(p.$('live').textContent,/1 项规格不符.*1 项待查/);
    assert.doesNotMatch(p.$('live').textContent,/虚假的可用候选/);
    assert.equal(p.$('visualBatch').hidden,false);
  }
});
