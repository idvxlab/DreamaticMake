'use strict';

// The purchase page runs in an isolated, offline page. The order and supplier
// observations are synthetic. No connection is opened to a marketplace.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const test=require('node:test');
const {batchRows,summarizeBatch,traceLine}=require('../tools/visual-workbench.cjs');
const {chromium}=require(require.resolve('playwright',{
  paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
}));
const html=fs.readFileSync(path.resolve(__dirname,'../tools/m1-purchase.html'),'utf8');
const id='a'.repeat(32),origin='http://127.0.0.1:51327',url=origin+'/purchase?project=trial&r=0&id='+id;
const item=()=>({name:'微型电机',query:'微型电机',channels:[{platform:'JD',status:'not_searched',candidates:[]}]});
function archive(age=960000,extra={}) {
  const at=Date.now()-age;
  return {status:'history',version:'c'.repeat(64),product:'上次查看的电机',variant:'测试甲款',heading:'甲款参数',
    quotes:['工作电压：12 V','外径：8 mm'],conflicts:[],retry_allowed:true,
    observed_at:new Date(at).toISOString(),expires_at:new Date(at+86400000).toISOString(),...extra};
}
function liveRecord() {
  return {...archive(883000),status:'candidate',retained:true,link:'https://item.jd.com/123.html',
    review:{status:'blocked',summary:'接口仍需核实。',gaps:[],checks:[]},expires_at:new Date(Date.now()+17000).toISOString()};
}

async function setup(t,items) {
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const page=await browser.newPage({viewport:{width:390,height:850},locale:'zh-CN',serviceWorkers:'block'});
  const calls=[],errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  t.after(async()=>{await browser.close(); assert.deepEqual(errors,[]);});
  await page.clock.install();
  page.setDefaultTimeout(6000);
  const sheet={revision:0,id,items},state={project:'trial',revision:0,status:'answer',purchase:sheet,
    visual_review_rows:items.map((_,i)=>i)};
  const persisted={revision:0,purchase:{...sheet,platforms:['JD']}};
  const api={status:()=>({...state,visual_batch_rows:batchRows(persisted,sheet)}),progress:()=>({})};
  await page.route('**/*',async route=>{
    const req=route.request();
    if (req.url()===url) return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
    if (req.url()!==origin+'/api' || req.method()!=='POST') {
      errors.push('unexpected URL'); return route.abort();
    }
    const packet=req.postDataJSON();
    calls.push(packet.action);
    if (!api[packet.action]) { errors.push(packet.action); return route.abort(); }
    return route.fulfill({json:await api[packet.action](packet)});
  });
  await page.goto(url);
  await page.locator('.item').first().waitFor();
  return {page,calls,api,sheet,button:page.locator('#startVisualBatch')};
}

test('窄屏操作记录默认折叠，展开可看最新 16 步，切换到单项后清除上一轮',async t=>{
  const {page,calls,button,api}=await setup(t,[item()]);
  const trace=Array.from({length:16},(_,index)=>traceLine({turn:{step:index+1,action:'click',
    result:'applied',seconds:2.5,vision:{model:'gpt-6.3-astra',effort:'high'}}},1));
  const ready=Promise.withResolvers(),done=Promise.withResolvers();
  api.purchase_visual_batch=()=>{ready.resolve();return done.promise;};
  api.progress=()=>({busy:true,visual_step:'等待页面稳定',visual_trace:trace});
  await button.click();
  await ready.promise;
  await page.clock.fastForward(750);
  const box=page.locator('#visualTraceSlot .visual-trace');
  await box.waitFor();
  assert.equal(await box.getAttribute('open'),null);
  assert.equal(await page.locator('#live').innerText(),'等待页面稳定');
  assert.ok(await page.locator('#stopVisualBatch').isVisible());
  await box.locator('summary').click();
  assert.equal(await box.locator('li').count(),16);
  assert.match(await box.locator('li').first().innerText(),/第 16 步 · 模型看图 gpt-6\.3-astra \(high\)/);
  assert.equal(await box.locator('ol').evaluate(el=>el.scrollHeight>el.clientHeight),true);
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth+1),true);
  done.resolve({status:'batch',total:1,attempted:1,saved:0,message:'本轮结束。'});
  await page.getByText(/本轮结束。 已查/).waitFor();
  assert.equal(await box.getAttribute('open'),'');
  api.purchase_visual=()=>({status:'incomplete',message:'本次未收到操作记录。'});
  await page.getByRole('button',{name:'京东视觉选型并复核'}).click();
  await page.getByText('本次未收到操作记录。').waitFor();
  assert.equal(await page.locator('.visual-trace').count(),0);
  assert.equal(calls.filter(c=>c==='purchase_visual_batch').length,1);
});

test('窄屏同时保留历史选款和新商品摘录，摘录 15 分钟后独立消失，不触发重查',async t=>{
  const now=Date.now(), id='12345678901234567890';
  const excerpt={status:'excerpt',single:'grid',version:'a'.repeat(64),item_number:id,
    product:'长标题微型电机 默认',variant:'默认',heading:'规格参数',link:'https://item.jd.com/'+id+'.html',
    quotes:['额定电流：200 mA','额定功率：3 W'],observed_at:new Date(now-890000).toISOString(),
    expires_at:new Date(now+10000).toISOString()};
  const {page,calls,button}=await setup(t,[{...item(),visual_history:archive(),visual_excerpt:excerpt}]);
  const grid=page.locator('.visual-excerpt');
  await grid.waitFor();
  assert.equal(await button.innerText(),'更新历史选款');
  assert.equal(await grid.getAttribute('data-version'),excerpt.version);
  assert.match(await grid.innerText(),/额定电流不能代替峰值电流/);
  assert.equal(await grid.locator('a,.check').count(),0);
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth+1),true);
  await page.clock.fastForward(11000);
  assert.equal(await grid.count(),0);
  assert.equal(await page.locator('.visual-history').count(),1);
  assert.equal(await button.innerText(),'更新历史选款');
  assert.doesNotMatch(await page.locator('#items').innerText(),/额定电流|12345678901234567890/);
  assert.ok(calls.every(c=>['status','progress'].includes(c)));
});

test('窄屏同一批次先摘录再选另一商品，最终回执计一行，两件商品独立展示和过期',async t=>{
  const row=item();
  const {page,calls,button,api,sheet}=await setup(t,[row]);
  const guide=page.locator('#visualBatch details.extension-guide > summary');
  await guide.click();
  assert.match(await page.locator('#visualOrder').innerText(),/0\.2\.9.*同一行继续查找其他商品/);
  await guide.click();
  api.purchase_visual_batch=()=>{
    const rows=api.status().visual_batch_rows,now=Date.now();
    row.visual_excerpt={status:'excerpt',single:'grid',version:'a'.repeat(64),item_number:'1234',
      product:'甲商品 默认',variant:'默认',heading:'规格参数',link:'https://item.jd.com/1234.html',
      quotes:['额定电流：200 mA'],observed_at:new Date(now-890000).toISOString(),
      expires_at:new Date(now+10000).toISOString()};
    row.visual_review={...liveRecord(),product:'乙商品',variant:'长轴款'};
    return summarizeBatch({status:'batch',reason:'complete',attempted:1,total:1,
      versions:{0:row.visual_review.version}},sheet,rows);
  };
  await button.click();
  const selected=page.locator('.visual-evidence'),grid=page.locator('.visual-excerpt');
  await grid.waitFor();
  await selected.locator('summary').click();
  assert.match(await page.locator('#live').innerText(),/新增 1 项待核候选.*已查 1 \/ 1 项/);
  assert.match(await selected.innerText(),/长轴款[\s\S]*乙商品[\s\S]*工作电压：12 V/);
  assert.doesNotMatch(await selected.innerText(),/甲商品|额定电流|默认/);
  assert.match(await grid.innerText(),/甲商品 默认[\s\S]*额定电流：200 mA/);
  assert.doesNotMatch(await grid.innerText(),/乙商品|长轴款|工作电压/);
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth+1),true);
  await page.clock.fastForward(11000);
  assert.equal(await grid.count(),0);
  assert.equal(await selected.getAttribute('data-version'),row.visual_review.version);
  assert.equal(await selected.locator('details').getAttribute('open'),'');
  assert.equal(calls.filter(a=>a==='purchase_visual_batch').length,1);
});

test('原片排样只显示一次，冲突的候选不显示可裁套数',async t=>{
  const live=liveRecord(),summary='零切缝，每张可排至少 3 套。';
  live.review.sheet_check={status:'nominal_fit',summary};
  live.review.notes=[summary];
  const other=structuredClone(live);
  other.review.reservation_check='source_conflict';
  const {page}=await setup(t,[{...item(),visual_review:live},{...item(),visual_review:other}]);
  assert.equal(await page.getByText('原片与裁切',{exact:true}).count(),1);
  assert.equal(await page.getByText(summary,{exact:true}).count(),1);
  assert.ok(await page.getByText(summary,{exact:true}).isVisible());
});

test('长单结束时首项进入历史，只能展开无链接的旧记录，主动点击后再按旧到新更新',async t=>{
  const items=[item(),{...item(),name:'轴套',query:'轴套'}];
  const {page,calls,api,sheet,button}=await setup(t,items);
  let runs=0;
  api.purchase_visual_batch=packet=>{
    assert.deepEqual(packet,{action:'purchase_visual_batch',project:'trial',revision:0,id});
    const rows=api.status().visual_batch_rows;
    if (++runs===1) {
      items[0].visual_history=archive();
      items[1].visual_review={...liveRecord(),version:'d'.repeat(64)};
      return summarizeBatch({status:'batch',reason:'complete',total:2,attempted:2,
        versions:{0:'c'.repeat(64),1:'d'.repeat(64)}},sheet,rows);
    }
    assert.deepEqual(rows,[0]);
    delete items[0].visual_history;
    items[0].visual_review={...liveRecord(),version:'f'.repeat(64)};
    return summarizeBatch({status:'batch',reason:'complete',total:1,attempted:1,
      versions:{0:'f'.repeat(64)}},sheet,rows);
  };
  await button.click();
  const past=page.locator('.visual-history');
  await past.waitFor();
  assert.equal(await button.innerText(),'更新历史选款');
  assert.equal(runs,1);
  assert.match(await page.locator('#live').innerText(),/新增 1 项待核候选.*1 项已转为历史记录.*未计入当前候选.*更新历史选款/);
  assert.doesNotMatch(await page.locator('#live').innerText(),/12 V|测试甲款|旧清单/);
  assert.doesNotMatch(await past.innerText(),/12 V|测试甲款|接口仍需核实/);
  await past.locator('summary').click();
  assert.match(await past.innerText(),/仅供回顾[\s\S]*测试甲款[\s\S]*12 V/);
  assert.equal(await past.locator('a,button,.check,.visual-link').count(),0);
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth+1),true);
  await button.click();
  await page.locator('#visualBatch').waitFor({state:'hidden'});
  assert.equal(await past.count(),0);
  assert.equal(await page.locator('.visual-evidence').count(),2);
  assert.equal(calls.filter(c=>c==='purchase_visual_batch').length,2);
});

test('选款过期时移除旧链接和判断，默认折叠，历史到期再移除，无自动检索',async t=>{
  const row={...item(),visual_review:liveRecord()};
  const {page,calls,button}=await setup(t,[row]);
  await page.locator('.visual-evidence summary').click();
  assert.match(await page.locator('.visual-evidence').innerText(),/12 V/);
  delete row.visual_review;
  row.visual_history=archive(86400000-60000);
  await page.clock.fastForward(20000);
  const card=page.locator('.visual-history');
  await card.waitFor();
  assert.equal(await page.locator('.visual-evidence,.visual-link').count(),0);
  assert.doesNotMatch(await card.innerText(),/12 V|接口仍需核实/);
  assert.equal(await button.innerText(),'更新历史选款');
  delete row.visual_history;
  await page.clock.fastForward(56000);
  await page.getByRole('button',{name:'京东逐项选型'}).waitFor();
  assert.equal(await card.count(),0);
  assert.doesNotMatch(await page.locator('#items').innerText(),/12 V|测试甲款|item\.jd\.com/);
  assert.ok(calls.every(c=>['status','progress'].includes(c)));
});

test('续查冲突不夹带其他历史项，遇到指定身份或版本已更换时禁止按旧授权启动',async t=>{
  const items=[{...item(),visual_history:archive()},{...item(),visual_history:archive(1200000,{conflicts:['工作电压']})},
    {...item(),visual_history:archive(1800000,{conflicts:['轴径'],retry_allowed:false})}];
  const {page,button,api,calls}=await setup(t,items);
  assert.deepEqual(api.status().visual_batch_rows,[1]);
  assert.match(await page.locator('#visualCount').innerText(),/1 项规格不符/);
  assert.match(await page.locator('.visual-history').last().innerText(),/不自动替换/);
  items[1].visual_history.version='e'.repeat(64);
  await button.click();
  await page.getByText(/待查物料已变化/).waitFor();
  assert.equal(calls.includes('purchase_visual_batch'),false);
});

test('历史记录含价格、链接、错版时间或不可信正文时，页面不显示旧参数',async t=>{
  const items=[{price:5},{link:'https://item.jd.com/666.html'},{observed_at:'xyz'},
    {product:'<script>bad</script>'},{quotes:['价格：100元']},{quotes:['http://example.invalid/']}]
    .map(extra=>({...item(),visual_history:archive(960000,extra)}));
  const {page}=await setup(t,items);
  assert.equal(await page.locator('.visual-history,.visual-link').count(),0);
  assert.doesNotMatch(await page.locator('#items').innerText(),/12 V|价格|原文.*条参数|item\.jd\.com|example\.invalid/);
});
