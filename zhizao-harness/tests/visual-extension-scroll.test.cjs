'use strict';
// Local documents only. No profile, marketplace, video stream or model.
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
require('../tools/visual-extension/surface.js');
require('../tools/visual-extension/session.js');
const surface=globalThis.zhizaoSurface;
const url='https://item.jd.com/892000.html';
const viewport={width:960,height:600};
const lines=Array.from({length:15},(_,i)=>'尺寸'+(i+1)+'：'+(i+2)+' mm');
const selected='短轴 12V';
const body='<!doctype html><meta charset="utf-8"><style>'+
  'body{font:16px/24px sans-serif}h1,h3,li,ul{padding:0;margin:0}li{list-style:none}'+
  'h1{font-size:20px;line-height:34px}h3{font-size:18px;line-height:30px}'+
  '.skuItem{display:inline-block;margin:8px;padding:6px}.selected{color:blue}'+
  '#gap{height:1880px}#tail{height:1300px}</style>'+
  '<h1>微型电机 '+selected+'</h1><div class="skuPanel" data-group="规格">'+
  '<span class="skuItem" data-sku="892001">长轴 24V</span>'+
  '<span class="skuItem selected" data-sku="892000">'+selected+'</span></div>'+
  '<div id="gap"><aside>不应截取</aside></div>'+
  '<div id="description"><h3>24V</h3><ul><li>尺寸1：98 mm</li></ul>'+
  '<h3>12V</h3><ul>'+lines.map(s=>'<li>'+s+'</li>').join('')+'</ul></div>'+
  '<div id="tail"></div><script>window.clicks=0;document.addEventListener("click",()=>clicks++)</script>';
let browser;
test.before(async()=>{
  browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
});
test.after(async()=>{await browser?.close();});
async function fixture(t,content=body) {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport});
  t.after(()=>page.close());
  await page.route('**/*',r=>r.request().url()===url && r.request().resourceType()==='document'
    ?r.fulfill({contentType:'text/html; charset=utf-8',body:content}):r.abort());
  await page.goto(url);
  return page;
}
const observe=p=>p.evaluate(surface,{});
const act=(p,v,action='scroll_down')=>p.evaluate(surface,{version:v.version,action,heading:'12V'});
const position=p=>p.evaluate(()=>scrollY);
async function settled(p) {
  const view=await observe(p);
  if (!view.loading) return view;
  await p.waitForTimeout(390);
  return observe(p);
}

test('三屏空档只按模型要求滚一次，回读选中段 15 行，再向上回到已绑定选项',async t=>{
  const p=await fixture(t);
  const start=await observe(p);
  assert.equal(start.choice.selected,selected);
  assert.equal(start.table,undefined);
  assert.equal(start.regions.length,3);
  assert.doesNotMatch(JSON.stringify(start),/不应截取|尺寸|alignment|sectionShift/);
  assert.equal(await position(p),0);
  assert.deepEqual(await act(p,start,'read_section'),{result:'denied'});
  const authorized=await observe(p);
  assert.deepEqual(await act(p,authorized),{result:'applied'});
  assert.ok(await position(p)>viewport.height*3);
  assert.deepEqual(await act(p,authorized),{result:'stale'});
  assert.deepEqual(await observe(p),{loading:true});
  const bottom=await settled(p);
  assert.notEqual(bottom.version,authorized.version);
  assert.deepEqual(bottom.choice,authorized.choice);
  assert.equal(bottom.table.link,url);
  assert.equal(bottom.table.selected,selected);
  assert.deepEqual(bottom.table.sections[1],{heading:'12V',lines});
  assert.equal(bottom.regions.length,16);
  const selectedBounds=await p.locator('#description h3:last-of-type,#description ul:last-of-type li')
    .evaluateAll(nodes=>nodes.map(n=>{const b=n.getBoundingClientRect();return [b.top,b.bottom];}));
  bottom.regions.forEach(({y,height},i)=>{
    assert.ok(y>=selectedBounds[i][0] && y+height<=selectedBounds[i][1] && y>=0 && y+height<=viewport.height);
  });
  for (const action of ['read_section','confirm_section'])
    assert.deepEqual(await act(p,bottom,action),{result:'applied',table:bottom.table});
  assert.deepEqual(await act(p,await settled(p),'scroll_up'),{result:'applied'});
  assert.equal(await position(p),0);
  const top=await observe(p);
  assert.deepEqual(top.choice,start.choice);
  assert.equal(top.table,undefined);
  assert.equal(await p.evaluate(()=>clicks),0);
});

test('本地商品页与实际选型状态机只传两轮观察，跨空白后复查同款和同一组原文',async t=>{
  const p=await fixture(t);
  // Local transport doubles only. Run the actual session and injected
  // surface. No screenshot, user data, browser extension or service.
  const doc='fixture-detail',actions=[],observations=[];
  const digest='c'.repeat(64),nonce='k'.repeat(43);
  let waits=0;
  const io={
    now:Date.now,
    sleep:async ms=>{assert.ok(++waits<10,'在空白区域反复等待');await p.waitForTimeout(ms);},
    tab:async()=>({active:true,loading:false,url:p.url()}),
    inspect:async(id,expected)=>{
      if (id) assert.equal(id,doc);
      if (expected) assert.equal(expected,url);
      return {doc,view:await observe(p)};
    },
    snap:async view=>{
      assert.equal(view.choice?.selected,selected);
      assert.equal(view.choice.link,url);
      observations.push(view.regions.length);
      return {...viewport,ok:true,png:'masked-fixture'};
    },
    check:async()=>{},keepAlive:async()=>{},badge(){},pause:reason=>assert.fail(reason),
    act:async(id,request)=>{
      assert.equal(id,doc);
      actions.push(request.action);
      return p.evaluate(surface,request);
    },
    post:async(op,data)=>{
      if(op==='confirm'){
        assert.equal(data.serial,2);
        assert.equal(data.nonce,nonce);
        assert.equal(data.table.link,url);
        assert.equal(data.table.selected,selected);
        assert.deepEqual(data.table.sections[1],{heading:'12V',lines});
        return {status:'candidate',serial:2,retained:false};
      }
      assert.equal(op,'step');
      if(data.result){
        assert.equal(data.result,'applied');
        return data.serial===1?{serial:1,status:'observed'}:
          {serial:2,status:'confirm',version:data.version,frame_sha256:digest,nonce};
      }
      assert.equal(!!data.table,data.serial===1);
      const command=data.serial===0?{action:'scroll_down',version:'initial'}:
        {action:'read_section',heading:'12V',version:'arrived'};
      return {status:'proposal',serial:data.serial+1,command};
    }
  };
  const out=await globalThis.zhizaoSession(io,'直流电机 12V').run();
  assert.equal(out.status,'candidate');
  assert.deepEqual(observations,[3,16]);
  assert.deepEqual(actions,['scroll_down','read_section','confirm_section']);
});

const code='ACT17-A';
const labels=['型号：'+code,'工作电压：4.8V~6V','逻辑电平：3.3V'];
function singlePage(kind,gap=1880) {
  const controls=kind==='selected'?'<div class="skuPanel" data-group="规格">'+
    '<span class="skuItem selected" data-sku="892000">'+code+'</span></div>':'';
  return body.slice(0,body.indexOf('<h1>'))+'<h1>微型位置舵机 '+code+'</h1>'+controls+
    '<div id="gap" style="height:'+gap+'px"><aside>不应截取</aside></div>'+
    '<div id="description"><h3>'+code+'</h3><ul>'+labels.map(s=>'<li>'+s+'</li>').join('')+'</ul></div>'+
    '<div id="tail"></div><script>window.clicks=0;document.addEventListener("click",()=>clicks++)</script>';
}
const readOne=(p,v,action='read_section')=>p.evaluate(surface,{version:v.version,action,heading:code});
for(const kind of ['selected','model']) test('单款 '+kind+' 仅按模型的滚动跨屏，原文完整入镜后双读，交接可再查',async t=>{
  for(const gap of [510,1880]) {
    const p=await fixture(t,singlePage(kind,gap));
    const top=await observe(p);
    assert.ok(top.version);
    assert.equal(top.table,undefined);
    assert.equal(top.choice,undefined);
    assert.doesNotMatch(JSON.stringify(top),/ACT17|4\.8V|型号|不应截取|singleSection|shift|892000/);
    assert.equal((await readOne(p,top)).result,'denied');
    assert.equal(await position(p),0);
    const before=await observe(p);
    assert.deepEqual(await act(p,before),{result:'applied'});
    if(gap===1880)assert.ok(await position(p)>1500);
    assert.deepEqual(await observe(p),{loading:true});
    const v=await settled(p);
    assert.notEqual(v.version,before.version);
    assert.equal(v.choice,undefined);
    assert.deepEqual(v.table,{single:kind,link:url,title:'微型位置舵机 '+code,selected:code,options:[code],
      sections:[{heading:code,lines:labels}]});
    assert.equal(v.regions.length,labels.length+1);
    const positions=await p.locator('#description h3,#description li').evaluateAll(nodes=>
      nodes.map(n=>{const b=n.getBoundingClientRect();return [b.top,b.bottom];}));
    assert.ok(positions.every(([top,bottom],i)=>top>=0 && bottom<=viewport.height &&
      v.regions[i].y>=top && v.regions[i].y+v.regions[i].height<=bottom));
    for (const action of ['read_section','confirm_section'])
      assert.deepEqual(await readOne(p,v,action),{result:'applied',table:v.table});
    const fresh=await settled(p);
    assert.deepEqual(fresh.table,v.table);
    assert.notEqual(fresh.version,v.version);
    assert.deepEqual(await act(p,fresh,'scroll_up'),{result:'applied'});
    assert.equal(await position(p),0);
    assert.equal((await observe(p)).table,undefined);
    assert.equal(await p.evaluate(()=>clicks),0);
  }
});

test('直接到参数位置、手动滚动和未通过校验的操作都不授权跨屏取证',async t=>{
  for(const kind of ['selected','model']) {
    const p=await fixture(t,singlePage(kind));
    await p.evaluate(()=>document.querySelector('h3').scrollIntoView());
    assert.equal((await settled(p)).table,undefined);
    await p.evaluate(()=>window.scrollTo(0,0));
    const start=await observe(p);
    await p.evaluate(()=>document.querySelector('h3').scrollIntoView());
    assert.deepEqual(await act(p,start),{result:'stale'});
    assert.equal((await settled(p)).table,undefined);
    await p.evaluate(()=>window.scrollTo(0,0));
    const v=await observe(p);
    await p.evaluate(()=>document.querySelector('li').nextElementSibling.textContent='工作电压：9V');
    assert.deepEqual(await act(p,v),{result:'stale'});
    assert.equal(await position(p),0);
  }
});

test('单款滚动后更换页面、控件、节点、文字、位置、焦点或增添遮挡均作废',async t=>{
  const p=await fixture(t,singlePage('selected'));
  for(const change of [
    ()=>document.querySelector('h1').textContent='另一品牌 ACT17-A',
    ()=>document.querySelector('h1').replaceWith(document.querySelector('h1').cloneNode(true)),
    ()=>document.querySelector('.skuItem').dataset.sku='892001',
    ()=>document.querySelector('.skuItem').classList.remove('selected'),
    ()=>document.querySelector('.skuItem').textContent='ACT17-B',
    ()=>document.querySelector('.skuPanel').remove(),
    ()=>document.querySelector('li').replaceWith(document.querySelector('li').cloneNode(true)),
    ()=>document.querySelector('li').nextElementSibling.textContent='工作电压：7.4V',
    ()=>document.querySelector('#gap').style.height='1890px',
    ()=>window.scrollBy(0,1),
    ()=>history.replaceState({},'','/892001.html'),
    ()=>window.dispatchEvent(new Event('blur')),
    ()=>document.body.insertAdjacentHTML('beforeend','<div role="alert" style="position:absolute;top:980px">请完成验证</div>'),
    ()=>document.body.insertAdjacentHTML('beforeend','<div class="overlay" style="position:absolute;top:1200px">遮挡</div>'),
    ()=>document.body.insertAdjacentHTML('beforeend','<div style="position:fixed;inset:0;pointer-events:none">遮挡</div>'),
    ()=>{document.querySelector('.skuPanel').insertAdjacentHTML('beforeend','<span class="skuItem" data-sku="892001">ACT17-B</span>');
      document.querySelector('#description').insertAdjacentHTML('beforeend','<h3>ACT17-B</h3><ul><li>电压：9V</li></ul>');}
  ]) {
    await p.goto(url);
    assert.equal((await act(p,await observe(p))).result,'applied');
    assert.ok(await position(p)>1500);
    await p.evaluate(change);
    assert.equal((await settled(p)).table,undefined,String(change));
    assert.equal((await settled(p)).table,undefined,String(change));
  }
});

test('单款不跳过验证、遮罩或加载，不拼合过高、截断或隐藏的参数段',async t=>{
  const html=singlePage('model');
  for(const source of [
    html.replace('<aside>','<div role="alert" style="position:absolute;top:980px">请完成验证</div><aside>'),
    html.replace('<aside>','<div role="alert" style="position:absolute;top:980px">处理中</div><aside>'),
    html.replace('<aside>','<div class="mask" style="position:absolute;top:1020px">处理中</div><aside>'),
    html.replace('<aside>','<div class="loading" style="position:absolute;top:1030px">正在加载</div><aside>'),
    html.replace('<li>工作电压','<li hidden>工作电压'),
    html.replace('li{list-style:none}','li{list-style:none;line-height:220px}'),
    html.replace('型号：ACT17-A','型号：ACT17-B')
  ]) {
    const p=await fixture(t,source);
    const v=await observe(p);
    assert.equal(v.table,undefined);
    if (source.includes('请完成验证')) {
      assert.deepEqual(v,{gate:'site_challenge'});
      assert.equal((await act(p,v)).result,'stale');
      assert.equal(await position(p),0);
      continue;
    }
    assert.equal((await act(p,v)).result,'applied');
    assert.equal(await position(p),Math.round(viewport.height*.55));
    assert.equal((await settled(p)).table,undefined);
    await p.evaluate(()=>document.querySelector('h3').scrollIntoView());
    assert.equal((await settled(p)).table,undefined);
  }
});

test('单款正文读到后回查首屏身份，页首改标题拒绝最终确认',async t=>{
  const p=await fixture(t,singlePage('model'));
  assert.equal((await act(p,await observe(p))).result,'applied');
  const v=await settled(p);
  assert.equal((await readOne(p,v)).result,'applied');
  await p.evaluate(()=>document.querySelector('h1').textContent='其他商品 ACT17-A');
  assert.equal((await readOne(p,v,'confirm_section')).result,'stale');
  assert.equal((await settled(p)).table,undefined);
});

test('同一帧只能用一次，跨屏前复核未入镜节点、位置、商品号和当前款式',async t=>{
  const p=await fixture(t);
  for (const mutate of [
    ()=>document.querySelector('#gap').style.height='2100px',
    ()=>{const row=document.querySelector('li');row.replaceWith(row.cloneNode(true));},
    ()=>document.querySelector('ul:last-child li').textContent='尺寸1：9 mm',
    ()=>document.querySelector('.selected').dataset.sku='892002',
    ()=>{document.querySelector('.selected').classList.remove('selected');
      document.querySelector('.skuItem').classList.add('selected');
      document.querySelector('h1').textContent='微型电机 长轴 24V';},
    ()=>history.replaceState({},'','/892002.html'),
    ()=>document.body.insertAdjacentHTML('beforeend','<div role="dialog" style="position:absolute;top:1400px">保留</div>'),
    ()=>Object.defineProperty(document,'hasFocus',{value:()=>false})
  ]) {
    const initial=await observe(p);
    assert.equal(initial.choice?.selected,selected);
    await p.evaluate(mutate);
    assert.deepEqual(await act(p,initial),{result:'stale'},String(mutate));
    assert.equal(await position(p),0);
    await p.goto(url);
  }
});

test('登录、验证、限频、遮挡和加载都阻止旧滚动，到达后遮挡仍不能读段',async t=>{
  const p=await fixture(t);
  for (const [overlay,status] of [
    ['<div role=dialog>请先登录</div>',{gate:'sign_in_requested'}],
    ['<div role=alert>请完成验证</div>',{gate:'site_challenge'}],
    ['<div role=alert>访问过于频繁</div>',{gate:'site_throttled'}],
    ['<div style="position:fixed;inset:0;pointer-events:none">本地遮挡</div>',{gate:'private'}],
    ['<div class=loading style="position:fixed;top:300px">正在加载</div>',{loading:true}]
  ]) {
    const v=await observe(p);
    await p.evaluate(html=>document.body.insertAdjacentHTML('afterbegin',html),overlay);
    assert.deepEqual(await act(p,v),{result:'stale'});
    assert.equal(await position(p),0);
    assert.deepEqual(await observe(p),status);
    await p.evaluate(()=>document.body.firstElementChild.remove());
  }
  const v=await observe(p);
  assert.deepEqual(await act(p,v),{result:'applied'});
  await p.evaluate(()=>document.body.insertAdjacentHTML('beforeend',
    '<div style="position:fixed;inset:0;pointer-events:none">私有内容</div>'));
  assert.deepEqual(await observe(p),{gate:'private'});
  assert.deepEqual(await act(p,v,'read_section'),{result:'stale'});
});

test('过高、隐藏、歧义、选款不明或途经弹层时不跨屏，不凭部分可见行出证',async t=>{
  for (const [i,content] of [
    body.replace('li{list-style:none}','li{list-style:none;line-height:52px}'),
    body.replace('<li>尺寸9','<li hidden>尺寸9'),
    body.replace('<h3>24V','<h3>12V'),
    body.replace('skuItem selected','skuItem'),
    body.replace('<div id="gap">','<div id="gap"><div role="dialog" style="position:absolute;top:1300px">等候</div>')
  ].entries()) {
    const p=await fixture(t,content);
    const initial=await observe(p);
    assert.equal(initial.table,undefined);
    assert.deepEqual(await act(p,initial),{result:'applied'});
    assert.equal(await position(p),Math.round(viewport.height*.55));
    const gap=await observe(p);
    assert.equal(gap.version,undefined);
    assert.equal(gap.regions,undefined);
    if (i===0) {
      await p.evaluate(()=>document.querySelector('h3:last-of-type').scrollIntoView());
      const partial=await settled(p);
      assert.ok(partial.regions.length>0 && partial.regions.length<16);
      assert.equal(partial.table,undefined);
      assert.deepEqual(await act(p,partial,'read_section'),{result:'denied'});
    }
  }
});
