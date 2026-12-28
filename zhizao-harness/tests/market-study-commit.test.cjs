'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {study}=require('../tools/market-study.cjs');

const url='https://item.taobao.com/item.htm?id=71';
let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});

// Model answers and every browser response are local fixtures. A selected
// item is kept as-is. No real account, search, navigation or order is used.
async function fixture(t,{duringReview,pictures=0,variant=true,changeAfterRead,unavailable=false,
    refreshDetail,choose=0}={}) {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:940,height:660}});
  t.after(()=>page.close());
  const events=[],hit={url,title:'安装组件'};
  const options=unavailable?'':'<div class="skuPanel"><span class="skuItem selected" data-vid="71">短款</span>'+
    '<span class="skuItem" data-vid="72">长款</span></div>';
  const html='<meta charset="utf-8"><h1>安装组件</h1>'+options+
    '<ul id="attributes"><li>孔距 12 mm</li></ul><div id="description">'+
    Array.from({length:pictures},(_,i)=>'<img width="300" height="120" src="https://img.alicdn.com/part-'+i+'.svg">').join('')+
    (pictures?'':'参数')+'</div><div style="height:1500px"></div>'+
    '<script>window.clicks=0;document.addEventListener("click",()=>window.clicks++)</script>';
  await page.route('**/*',async route=>{
    const raw=route.request().url();
    if(raw===url) return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
    const n=raw.match(/^https:\/\/img\.alicdn\.com\/part-(\d)\.svg$/);
    if (!n) return route.abort();
    return route.fulfill({contentType:'image/svg+xml',body:
      '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120"><rect width="300" height="120" fill="rgb('+
      (20*Number(n[1]))+',100,175)"/></svg>'});
  });
  await page.goto(url,{waitUntil:'load'});
  if (unavailable) t.mock.method(page,'waitForTimeout',async()=>{});
  if (changeAfterRead) {
    const evaluate=page.evaluate.bind(page);
    t.mock.method(page,'evaluate',async(fn,arg)=>{
      const value=await evaluate(fn,arg);
      if (arg?.paramSelector) await changeAfterRead(page);
      return value;
    });
  }
  const run=()=>study(page,{url,platform:'Taobao',visualSKU:variant},[hit],{
    refreshDetail,
    canonical:href=>new URL(href).searchParams.get('id')==='71'?url:null,
    async guard(){assert.ok(!page.isClosed());},
    async decide(event){
      events.push(event);
      assert.doesNotMatch(JSON.stringify(event),/part-\d\.svg|spm=|skuId=/);
      if (event.stage==='variant') return {event:'study',index:choose};
      if (['detail','supplement'].includes(event.stage) && duringReview)
        await duringReview(page,event);
      return {event:'study',index:event.stage==='detail' && pictures>4?0:-1};
    },
  });
  return {run,page,events,hit};
}

const blocks='<h3>短款</h3><ul><li>孔距：12 mm</li></ul><h3>长款</h3><ul><li>孔距：22 mm</li></ul>';
async function groupedFixture(t,options={},html=blocks) {
  const ctx=await fixture(t,options);
  ctx.hit.title+=' 短款';
  await ctx.page.locator('h1').evaluate((el,title)=>el.textContent=title,ctx.hit.title);
  await ctx.page.locator('#description').evaluate((el,s)=>el.innerHTML=s,html);
  return ctx;
}

test('分段表不再压成无款式的参数行，保留完整顺序用于宿主绑定',async t=>{
  const {run,events}=await groupedFixture(t);
  await run();
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.deepEqual(events[1].parameters,[]);
  assert.deepEqual(events[1].sections,[{heading:'短款',lines:['孔距：12 mm']},{heading:'长款',lines:['孔距：22 mm']}]);
  assert.deepEqual(events[1].sku.actions,['kept']);
});

test('单个通用参数标题仍按普通表读取，未齐的款式分段保持隔离',async t=>{
  for (const [heading,expected] of [['商品参数',['孔距 12 mm','净重：8 g']],['短款',['孔距 12 mm']]]) {
    const {run,events}=await groupedFixture(t,{},'<h3>'+heading+'</h3><ul><li>净重：8 g</li></ul>');
    await run();
    assert.equal(events[1].sections,undefined);
    assert.deepEqual(events[1].parameters,expected);
  }
});

test('只交换分段标题也必须重读，原有选项不再点击',async t=>{
  let changed=false,resets=0;
  const {run,events,page}=await groupedFixture(t,{
    refreshDetail:async()=>{resets++;return true;},
    duringReview:async p=>{
      if (changed) return;
      changed=true;
      await p.locator('h3').evaluateAll(([a,b])=>{[a.innerText,b.innerText]=[b.innerText,a.innerText];});
    }
  });
  await run();
  assert.equal(resets,1);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','detail']);
  assert.equal(events[1].sections[0].heading,'短款');
  assert.equal(events[2].sections[0].heading,'长款');
  assert.equal(await page.evaluate(()=>window.clicks),0);
});

test('分段校验失败时不能把隐蔽子项和其他款式数据作为普通表行重新送审',async t=>{
  const {run,events}=await groupedFixture(t,{},blocks.replace('22 mm','22 mm<span hidden>失效</span>'));
  await run();
  assert.equal(events[1].sections,undefined);
  assert.deepEqual(events[1].parameters,['孔距 12 mm']);
});

for (const variant of [true,false]) test('仅详情锚点、追踪标记和滚动变化时保留同款原参数 '+variant,async t=>{
  const {run,page,events}=await fixture(t,{variant,duringReview:p=>p.evaluate(()=>{
    window.scrollTo(0,900);
    history.replaceState(null,'',location.href+'&spm=product.item-3#detail');
  })});
  await run();
  assert.equal(await page.evaluate(()=>window.clicks),0);
  assert.equal(events.at(-1).selected,'短款');
  assert.deepEqual(events.at(-1).parameters,['孔距 12 mm']);
});

for (const [name,change] of [
  ['原网址重载',p=>p.reload()],
  ['同页换标题',p=>p.locator('h1').evaluate(el=>el.textContent='其他商品')],
  ['同页换号',p=>p.evaluate(()=>history.replaceState(null,'','?id=72'))],
  ['新 SKU',p=>p.evaluate(()=>history.replaceState(null,'',location.href+'&skuId=8'))],
  ['未知参数',p=>p.evaluate(()=>history.replaceState(null,'',location.href+'&key=1'))],
  ['未知锚点',p=>p.evaluate(()=>history.replaceState(null,'','#variant=9'))],
  ['重复追踪字段',p=>p.evaluate(()=>history.replaceState(null,'',location.href+'&spm=a&spm=b'))],
  ['同名选项变号',p=>p.locator('.selected').evaluate(el=>el.dataset.vid='321')],
  ['锚点变化同时修改参数',p=>p.evaluate(()=>{
    history.replaceState(null,'','#detail');document.querySelector('li').textContent='孔距 22 mm';
  })],
  ['滚出视野的参数区又在加载',p=>p.evaluate(()=>{
    window.scrollTo(0,900);document.querySelector('ul').insertAdjacentHTML('beforeend','<li>加载中</li>');
  })],
  ['商品图替换',p=>p.locator('img').evaluate(async el=>{
    el.src='https://img.alicdn.com/part-9.svg';await el.decode();
  })],
]) test('模型答复时丢弃整批旧证据 · '+name,async t=>{
  const {run,events,hit}=await fixture(t,{duringReview:change,pictures:name==='商品图替换'?1:0});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(hit.options,undefined);
});

test('未识别出款式时，锚点变化也不能掩盖审阅中的参数更新',async t=>{
  const {run,events}=await fixture(t,{unavailable:true,duringReview:page=>page.evaluate(()=>{
    history.replaceState(null,'','#detail');document.querySelector('li').textContent='孔距 22 mm';
  })});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.equal(events.at(-1).sku.status,'unavailable');
  assert.equal(events.filter(e=>e.stage==='detail').length,1);
});

test('未提交的静默刷新只重读一次，不重复选择或提交',async t=>{
  let updated=false;
  const {run,events,page}=await fixture(t,{changeAfterRead:async p=>{
    if (updated) return;
    updated=true;
    await p.locator('li').evaluate(el=>el.textContent='孔距 22 mm');
  }});
  await run();
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.deepEqual(events.at(-1).parameters,['孔距 22 mm']);
  assert.equal(await page.evaluate(()=>window.clicks),0);
});

test('采集等待中出现未知款式编号，不能把新地址作为下一轮基准',async t=>{
  const {run,events,page}=await fixture(t);
  await page.locator('#attributes').evaluate(el=>el.innerHTML='<li>加载中</li>');
  const wait=page.waitForTimeout.bind(page);
  t.mock.method(page,'waitForTimeout',async ms=>{
    if (ms!==200) return wait(ms);
    await page.evaluate(()=>{
      history.replaceState(null,'',location.href+'&skuId=changed');
      document.querySelector('li').textContent='孔距 22 mm';
    });
  });
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(events.map(e=>e.stage),['variant']);
});

test('持续变化的表格达三轮后终止，不提交混合证据',async t=>{
  let reads=0;
  const {run,events}=await fixture(t,{changeAfterRead:p=>p.locator('li').evaluate((el,n)=>el.textContent='孔距 '+n+' mm',++reads)});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(events.map(e=>e.stage),['variant']);
  assert.equal(reads,6);
});

test('补查期间参数被替换时，既不沿用首批也不接纳补图',async t=>{
  const {run,events,hit}=await fixture(t,{pictures:5,duringReview:async(p,event)=>{
    if (event.stage==='supplement') await p.locator('li').evaluate(el=>el.textContent='孔距 22 mm');
  }});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','supplement']);
  assert.equal(hit.options,undefined);
});

const changeRow=p=>p.locator('li').evaluate(el=>el.textContent='孔距 22 mm');

test('宿主明确替换首批后重新采集文字和图片，选款只点击一次',async t=>{
  const resets=[];
  const {run,page,events}=await fixture(t,{pictures:1,choose:1,
    refreshDetail:async target=>{resets.push(target);return true;},
    async duringReview(p) {
      if (resets.length) return;
      await changeRow(p);
      await p.locator('img').evaluate(async el=>{el.src='https://img.alicdn.com/part-9.svg';await el.decode();});
    }});
  await page.evaluate(()=>document.addEventListener('click',e=>{
    if (e.isTrusted && e.target.matches('.skuItem')) {
      document.querySelector('.selected').classList.remove('selected');
      e.target.classList.add('selected');
    }
  }));
  await run();
  assert.deepEqual(resets,[url]);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','detail']);
  assert.equal(await page.evaluate(()=>window.clicks),1);
  const [,first,last]=events;
  assert.equal(last.selected,'长款');
  assert.equal(last.sku.status,'confirmed');
  assert.deepEqual(first.sku,last.sku);
  assert.deepEqual(first.parameters,['孔距 12 mm']);
  assert.deepEqual(last.parameters,['孔距 22 mm']);
  assert.equal(last.images.length,1);
  assert.notEqual(first.images[0].png,last.images[0].png);
});

test('唯一在售款式在首批后进入加载，等待同款最新表格且不点击',async t=>{
  let resets=0;
  const {run,page,events}=await fixture(t,{refreshDetail:async()=>{resets++;return true;},
    async duringReview(p) {
      if (!resets) await p.locator('li').evaluate(el=>{
        el.textContent='加载中';
        setTimeout(()=>{el.textContent='孔距 22 mm';},510);
      });
    }});
  await page.locator('.skuPanel').evaluate(el=>el.innerHTML='<span>唯一在售款式：预焊长款</span>');
  await run();
  assert.equal(resets,1);
  assert.deepEqual(events.map(e=>e.stage),['detail','detail']);
  assert.equal(events[1].sku.status,'single');
  assert.deepEqual(events[1].parameters,['孔距 22 mm']);
  assert.equal(await page.evaluate(()=>window.clicks),0);
});

test('宿主准许重读后，首张图片出现变化即使文字相同也不沿用旧图',async t=>{
  let resets=0;
  const {run,events}=await fixture(t,{pictures:1,refreshDetail:async()=>{resets++;return true;},
    async duringReview(p) {
      if (!resets) await p.locator('img').evaluate(async el=>{
        el.src='https://img.alicdn.com/part-9.svg';await el.decode();
      });
    }});
  await run();
  assert.equal(resets,1);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','detail']);
  assert.deepEqual(events[1].parameters,events[2].parameters);
  assert.notEqual(events[1].images[0].png,events[2].images[0].png);
});

for (const response of [false,1]) test('未经明确授权不得重发已审阅详情 '+response,async t=>{
  const resets=[];
  const {run,events,hit}=await fixture(t,{duringReview:changeRow,
    refreshDetail:async target=>{resets.push(target);return response;}});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(resets,[url]);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(hit.options,undefined);
});

for (const [name,settings,change] of [
  ['未确认款式',{choose:-1}],
  ['未知款式',{unavailable:true}],
  ['无独立款式证明',{variant:false}],
  ['同名异号',{},p=>p.locator('.selected').evaluate(el=>el.dataset.vid='333')],
  ['新增分组',{},p=>p.locator('.skuPanel').evaluate(el=>el.insertAdjacentHTML('afterend',
    '<div class="skuPanel"><span>颜色</span><span class="skuItem selected" data-vid="9">绿色</span></div>'))],
  ['原网址重载',{},p=>p.reload()],
  ['未知商品参数',{},p=>p.evaluate(()=>history.replaceState(null,'',location.href+'&skuId=8'))],
  ['商品标题不符',{},p=>p.locator('h1').evaluate(el=>el.textContent='不同商品')],
]) test('首批身份不稳时不请求授权 · '+name,async t=>{
  const {run,events,hit}=await fixture(t,{...settings,refreshDetail:()=>assert.fail('不应请求重读'),
    async duringReview(p) {if (change) await change(p);await changeRow(p);}});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.equal(events.filter(e=>e.stage==='detail').length,1);
  assert.equal(hit.options,undefined);
});

test('授权期间换款，未发第二批也不再次选款',async t=>{
  const {run,page,events}=await fixture(t,{duringReview:changeRow,
    async refreshDetail() {
      await page.locator('.selected').evaluate(el=>el.classList.remove('selected'));
      return true;
    }});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(await page.evaluate(()=>window.clicks),0);
});

test('替换后仍在变化，不能申请第三批或交付第二批旧数据',async t=>{
  let resets=0;
  const {run,events,hit}=await fixture(t,{refreshDetail:async()=>{resets++;return true;},
    duringReview:p=>p.locator('li').evaluate((el,value)=>el.textContent='孔距 '+value+' mm',22+resets)});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.equal(resets,1);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','detail']);
  assert.equal(hit.options,undefined);
});

test('已提交补图后即使宿主支持重读，也不能替换或混合证据',async t=>{
  const {run,events,hit}=await fixture(t,{pictures:5,refreshDetail:()=>assert.fail('已提交补图'),
    async duringReview(p,event) {if (event.stage==='supplement') await changeRow(p);}});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','supplement']);
  assert.equal(hit.options,undefined);
});

test('已请求补图但尚未交付时刷新，按新首批重新决定补查',async t=>{
  let resets=0,firstRead=false;
  const {run,page,events}=await fixture(t,{pictures:5,refreshDetail:async()=>{resets++;return true;},
    async duringReview() {firstRead=true;}});
  const capture=page.screenshot.bind(page);
  t.mock.method(page,'screenshot',async opt=>{
    const data=await capture(opt);
    if (firstRead && !resets) await changeRow(page);
    return data;
  });
  await run();
  assert.equal(resets,1);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail','detail','supplement']);
  assert.deepEqual(events[2].parameters,['孔距 22 mm']);
  assert.equal(events[2].images.length,4);
  assert.equal(events[3].images.length,1);
});

test('替换首批时新分组才出现，不再次发起选款或沿用原组',async t=>{
  let resets=0;
  const {run,events,page}=await fixture(t,{duringReview:changeRow,refreshDetail:async()=>{resets++;return true;},
    async changeAfterRead(p) {
      if (resets) await p.locator('.skuPanel').evaluate(el=>el.insertAdjacentHTML('afterend',
        '<div class="skuPanel"><span>材质</span><span class="skuItem" data-vid="8">铝</span></div>'));
    }});
  await assert.rejects(run(),{cua:'cua_target_changed'});
  assert.equal(resets,1);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(await page.evaluate(()=>window.clicks),0);
});
