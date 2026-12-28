'use strict';
// These product pages and all technical values are synthetic. No user profile,
// account, service, site requests or model is needed for this surface test.
const test=require('node:test'),assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
require('../tools/visual-extension/surface.js');
const surface=globalThis.zhizaoSurface, url='https://item.jd.com/892000.html';
const options=['微型舵机 180°','微型舵机 360°'],headings=['180°','360°'];
const variant='<div class="skuPanel" data-group="规格">'+
  options.map((name,i)=>'<span class="skuItem'+(i?'':' selected')+'">'+name+'</span>').join('')+'</div>';
const title='<h1>桌面执行器 '+options[0]+'</h1>';
const rows=headings.map((h,i)=>['工作电压：'+(i?'6V':'5V'),'重量：9g','旋转范围：'+h,
  ...Array.from({length:i?9:12},(_,j)=>'尺寸'+(j+1)+'：'+(j+2)+' mm')]);
const list=text=>'<ul>'+text.map(line=>'<li>'+line+'</li>').join('')+'</ul>';
const pairs=fn=>headings.map((h,i)=>'<h3>'+h+'</h3>'+fn(i)).join('');
const intro='<h2>产品介绍</h2>'+pairs(i=>'<p>'+(i?'方便演示。':'适用于桌面作品。')+'</p>');
const specs=pairs(i=>list(rows[i])),parameters='<h2>规格参数</h2>'+specs;
const inventory='<h2>包装清单</h2>'+pairs(()=>list(['9g 舵机 1个','舵机盘及附件 1套']));
function markup(parts,flat=false) {
  return title+variant+'<div id="description">'+parts.map(s=>flat?s:'<section>'+s+'</section>').join('')+
    '</div><aside>隐私区域</aside><button id="cart">加入购物车</button>';
}
let browser;
test.before(async()=>{
  browser=await chromium.launch({headless:true,...process.env.PLAYWRIGHT_BROWSERS_PATH
    ?{executablePath:chromium.executablePath()}:{channel:'chrome'},proxy:{server:'http://127.0.0.1:1'}});
});
test.after(async()=>browser?.close());
async function pageFor(t,html) {
  const p=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1120,height:870}});
  t.after(()=>p.close());
  await p.route('**/*',r=>r.request().url()===url && r.request().resourceType()==='document'
    ?r.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><style>body{font:16px/20px sans-serif}'+
      'h1,h2,h3,p,ul,li{margin:0;padding:0;line-height:22px}h1{font-size:20px}h2{font-size:18px}h3{font-size:16px}'+
      'li{list-style:none}.skuItem{display:inline-block;margin:8px;padding:4px}.selected{color:blue}</style>'+
      '<body>'+html+'<script>window.clicks=0;document.addEventListener("click",()=>clicks++)</script></body>'})
    :r.abort());
  await p.goto(url);
  return p;
}
const observe=p=>p.evaluate(surface,{});
const act=(p,v,action='read_section',heading='180°')=>p.evaluate(surface,{version:v.version,action,heading,x:0,y:0});
async function settled(p) {
  const first=await observe(p);
  if(!first.loading)return first;
  await p.waitForTimeout(395);
  return observe(p);
}

for(const flat of [true,false])test('重复款式标题只绑定明确规格区，忽略介绍及清单中的数量 · '+(flat?'平铺':'独立分区'),async t=>{
  const p=await pageFor(t,markup([intro,parameters,inventory],flat));
  const v=await settled(p);
  const expected={link:url,title:'桌面执行器 '+options[0],selected:options[0],options,
    sections:headings.map((heading,i)=>({heading,lines:rows[i]}))};
  assert.deepEqual(v.table,expected);
  assert.equal(v.regions.length,19);
  assert.doesNotMatch(JSON.stringify(v),/舵机盘及附件|1个|桌面作品|方便演示|隐私区域/);
  const safeRows=await p.locator('h1,.skuItem,h3,li').evaluateAll(nodes=>nodes.filter(n=>
    n.matches('h1,.skuItem') || n.matches('h3') && n.nextElementSibling?.firstElementChild?.innerText==='工作电压：5V' ||
    n.parentElement.firstElementChild?.innerText==='工作电压：5V').map(n=>{
      const b=n.getBoundingClientRect();return [b.left,b.top,b.right,b.bottom];}));
  for(const r of v.regions)assert.ok(safeRows.some(([l,t,x,y])=>r.x>=l&&r.y>=t&&r.x+r.width<=x&&r.y+r.height<=y));
  assert.equal((await act(p,v,'read_section','360°')).result,'denied');
  const verified=await settled(p);
  for(const action of ['read_section','confirm_section'])
    assert.deepEqual(await act(p,verified,action),{result:'applied',table:expected});
  assert.equal(await p.evaluate(()=>clicks),0);
});
test('一套完整技术参数和独立有名清单可回读，只有已选款式可取证',async t=>{
  const p=await pageFor(t,markup([specs,inventory]));
  const first=await settled(p);
  assert.deepEqual(first.table?.sections.map(s=>s.lines.length),[15,12]);
  await p.evaluate(([a,b])=>{
    document.querySelector('h1').textContent='桌面执行器 '+b;
    const controls=document.querySelectorAll('.skuItem');
    controls[0].classList.remove('selected');controls[1].classList.add('selected');
  },options);
  assert.equal((await act(p,first)).result,'stale');
  const second=await settled(p);
  assert.equal(second.table?.selected,options[1]);
  assert.equal((await act(p,second,'read_section','360°')).result,'applied');
});

test('技术规格与配送清单只按明确文字分区，两个标题均不入表或截图',async t=>{
  const p=await pageFor(t,markup([intro,parameters.replace('规格参数','技术规格'),inventory.replace('包装清单','配送清单')]));
  const v=await settled(p);
  assert.deepEqual(v.table?.sections.map(s=>s.lines),rows);
  assert.doesNotMatch(JSON.stringify(v),/配送清单|技术规格|附件/);
  const headers=await p.locator('h2').evaluateAll(nodes=>nodes.map(n=>{
    const b=n.getBoundingClientRect();return [b.top,b.bottom];}));
  assert.ok(v.regions.every(r=>headers.every(([top,bottom])=>r.y>=bottom||r.y+r.height<=top)));
});

test('重复规格区、简介含其他技术信息、混合字段、不明确数量或边界都拒绝',async t=>{
  const p=await pageFor(t,markup([intro,parameters,inventory]));
  const bad=[
    [intro,parameters,parameters,inventory],
    [intro,parameters,inventory.replace('包装清单','规格参数')],
    [intro,parameters,inventory.replace('包装清单','更多信息')],
    [intro,parameters,inventory.replace('包装清单','配送地址')],
    [intro,parameters.replace('规格参数','<img alt="技术规格">'),inventory.replace('包装清单','<img alt="配送清单">')],
    [intro,parameters.replace('规格参数','<img>'),inventory.replace('包装清单','<img>')],
    [intro,parameters,inventory.replace('包装清单','配送清单：收货地址')],
    [intro,parameters,inventory.replace('包装清单','<span hidden>地址</span>配送清单')],
    [intro,parameters,inventory.replace('包装清单','配送清单').replace('9g 舵机 1个','配送地址 1个')],
    [intro,parameters,inventory.replace('<h2>包装清单</h2>','')],
    [intro,parameters,inventory.replace('180°','360°')],
    [intro,parameters,inventory.replace('180°','270°')],
    [intro.replace('<p>方便演示。</p>','说明文字'),parameters,inventory],
    [intro.replace('产品介绍','<img>'),parameters],
    [parameters,inventory.replace('包装清单','<img>').replaceAll('<ul>','<div>').replaceAll('</ul>','</div>')],
    [intro,parameters,inventory.replace('9g 舵机 1个','180° 舵机 1个')],
    [intro,parameters,inventory.replace('<li>9g','<li hidden>9g')],
    [intro,parameters,inventory.replace('9g 舵机 1个','工作电压：24V')],
    [intro,parameters,inventory.replace('9g 舵机 1个','工作电压 24V 1个')],
    [intro,parameters,inventory.replace('9g 舵机 1个','13g 舵机 1个')],
    [intro,parameters,inventory.replace('9g 舵机 1个','XX32 舵机 1个')],
    [intro,parameters,inventory.replace('舵机盘及附件 1套','舵机盘及附件')],
    [intro,parameters,inventory.replace('舵机盘及附件 1套','舵机盘及附件 0套')],
    [intro,parameters,inventory.replace('舵机盘及附件 1套','<a href="/x">附件 1套</a>')],
    [intro,parameters,inventory.replace('舵机盘及附件 1套','收货地址 1套')],
    [intro.replace('方便演示。','工作电压：12V'),parameters,inventory],
    [intro.replace('方便演示。','工作电压为十二伏。'),parameters,inventory],
    [intro.replace('方便演示。','另有型号 AC10。'),parameters,inventory],
    [intro.replace('方便演示。','<img alt="另一型号尺寸图">'),parameters,inventory],
    [intro.replace('产品介绍','其他说明'),parameters,inventory],
    [intro,parameters.replace('工作电压：5V','包装清单：舵机一个'),inventory],
    [intro,parameters.replace('工作电压：5V','9g 舵机 1个'),inventory],
    [intro,parameters.replace('尺寸1：2 mm','工作电压：24V'),inventory],
    [intro,parameters.replace('180°','360°'),inventory],
    [intro,parameters.replace('工作电压：5V','旋转范围：360°'),inventory],
    [intro,parameters.replace('尺寸1：2 mm','尺寸1：2 mm；电压：12V'),inventory],
    [intro,parameters.replace('尺寸1：2 mm','尺寸1：参数见其他款'),inventory],
    [intro,parameters.replace('尺寸1：2 mm','附注：仅360°适用'),inventory],
    [intro,parameters,inventory,'<h2>资料</h2><p>其他型号</p>']
  ];
  for(const flat of [false,true])for(const [i,parts] of bad.entries()){
    await p.locator('body').evaluate((b,html)=>b.innerHTML=html,markup(parts,flat));
    const v=await settled(p);
    assert.equal(v.table,undefined,'例 '+i+' flat='+flat);
    assert.doesNotMatch(JSON.stringify(v),/收货地址|12V|24V|XX32|另一型号|舵机盘及附件/);
  }
});
test('隔开三屏的介绍和技术规格只按模型要求滚到选中段，途中增添另一份规格使旧操作失效',async t=>{
  const html=markup([intro,parameters,inventory]).replace('<section>','<section style="height:2700px">');
  const p=await pageFor(t,html);
  const first=await observe(p);
  assert.ok(first.choice);
  assert.equal(first.table,undefined);
  assert.doesNotMatch(JSON.stringify(first),/桌面作品|电压|舵机盘|方便演示|配送/);
  await p.locator('#description').evaluate(n=>n.children[1].after(n.children[1].cloneNode(true)));
  assert.equal((await act(p,first,'scroll_down')).result,'stale');
  assert.equal(await p.evaluate(()=>scrollY),0);
  await p.goto(url);
  const top=await observe(p);
  assert.equal((await act(p,top,'scroll_down')).result,'applied');
  assert.ok(await p.evaluate(()=>scrollY)>2200);
  const page=await settled(p);
  assert.deepEqual(page.table?.sections.map(s=>s.lines),rows);
  assert.equal(page.regions.length,16);
  for(const action of ['read_section','confirm_section'])
    assert.deepEqual(await act(p,page,action),{result:'applied',table:page.table});
});
test('未提交的简介与配套行仍绑定文档，内容改变或整块替换后拒绝回执',async t=>{
  const p=await pageFor(t,markup([intro,parameters,inventory]));
  for(const mutate of [
    ()=>document.querySelector('p').textContent='用于展示。',
    ()=>document.querySelector('section:last-child li').textContent='9g 舵机 2个',
    ()=>{const n=document.querySelector('section:last-child');n.replaceWith(n.cloneNode(true));},
    ()=>document.querySelector('section:last-child h2').textContent='其他资料'
  ]){
    await p.goto(url);
    const v=await settled(p);
    assert.equal((await act(p,v)).result,'applied');
    await p.evaluate(mutate);
    assert.equal((await act(p,v,'confirm_section')).result,'stale');
  }
});

// The images are inert fixtures. Their text alternatives are deliberately
// misleading. Only complete, independent text blocks can define a group.
const bar='<img width="560" height="32" style="display:block" alt="未经核对图片" '+
  'src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==">';
const imageIntro=bar+intro.replace('<h2>产品介绍</h2>','');
const imageSpec=bar+specs.replaceAll('重量：9g','重量：9±1g');
const imagePack=bar+inventory.replace('<h2>包装清单</h2>','');
const imageParts=[imageIntro,imageSpec,imagePack];
test('独立图片分隔块只采集两种款式的完整文字规格，保留质量公差与原单位',async t=>{
  for (const blocks of [imageParts,[imagePack,imageSpec]]) {
    const p=await pageFor(t,markup(blocks));
    assert.ok(await p.locator('img').evaluateAll(nodes=>nodes.every(n=>n.complete&&n.naturalWidth>0)));
    await p.locator('img').evaluateAll(nodes=>nodes.forEach(n=>Object.defineProperty(n,'alt',{
      get(){throw Error('Do not use alt text');}
    })));
    const v=await settled(p);
    assert.deepEqual(v.table?.sections.map(s=>s.lines),rows.map(group=>group.map(s=>s.replace('重量：9g','重量：9±1g'))));
    assert.equal(v.table.selected,options[0]);
    assert.doesNotMatch(JSON.stringify(v),/未经核对图片|image\/gif|base64|附件|1个|1套|方便演示|桌面作品/);
    const bounds=await p.locator('img,aside,button,p').evaluateAll(nodes=>nodes.map(n=>{
      const r=n.getBoundingClientRect();return [r.top,r.bottom];}));
    for(const r of v.regions)assert.ok(bounds.every(([top,bottom])=>r.y+r.height<=top || r.y>=bottom));
    for(const action of ['read_section','confirm_section'])
      assert.deepEqual(await act(p,v,action),{result:'applied',table:v.table});
    assert.equal(await p.evaluate(()=>clicks),0);
  }
});
test('图片块不能采信相邻图示、重复规格、非参数信息、未知文字、隐藏或可点击分隔图',async t=>{
  const p=await pageFor(t,markup(imageParts));
  const wrong=bar.replace('未经核对图片','其他型号 ACT17-B 尺寸图');
  const invalid=[
    [imageIntro,imageSpec,imagePack,imagePack],[imageIntro,imageSpec,imageSpec,imagePack],
    [imageIntro,imageSpec,imagePack,wrong],[imageIntro,imageSpec+wrong,imagePack],
    [imageIntro,wrong+imageSpec,imagePack],[imageIntro+wrong,imageSpec,imagePack],
    [imageIntro,imageSpec.replace('<ul>',wrong+'<ul>'),imagePack],
    [imageIntro,imageSpec.replace('<li>工作电压', '<li>'+wrong+'工作电压'),imagePack],
    [imageIntro,imageSpec.replace('工作电压：5V','工作电压：5V；另一型号：24V'),imagePack],
    [imageIntro,imageSpec.replace('180°','360°'),imagePack],
    [imageIntro,imageSpec,imagePack.replace('180°','360°')],
    [imageIntro,imageSpec,imagePack.replace('附件 1套','附件 1套另配 9g')],
    [imageIntro,imageSpec,imagePack.replace('附件 1套','附件：1套')],
    [imageIntro,imageSpec,imagePack.replace('舵机盘及附件','9g 舵机盘及附件')],
    [imageIntro,bar+pairs(()=>list(['状态：良好','款式：默认'])),imagePack],
    [imageIntro,bar+pairs(()=>list(['工作电压：9g','重量：9±1g'])),imagePack],
    [imageIntro,bar+pairs(()=>list(['重量：9±1g'])),imagePack],
    [imageIntro.replace('桌面作品','其他型号'),imageSpec,imagePack],
    [imageIntro,imageSpec,inventory],
    ...['hidden','aria-hidden="true"','onclick="void 0"','onpointerup="void 0"','tabindex="0"',
       'role="button"','usemap="#link"','ismap','data-href="/x"','style="position:absolute"',
       'style="pointer-events:none;opacity:0"','style="cursor:pointer"','style="clip-path:inset(100%)"',
       'style="height:300px"','style="transform:translateY(42px)"'].map(s=>
      [imageIntro,imageSpec.replace('<img ','<img '+s+' '),imagePack]),
    [imageIntro,imageSpec.replace(bar,'<a href="/x">'+bar+'</a>'),imagePack],
    [imageIntro,imageSpec.replace(bar,'<img src="data:image/gif;base64,xxx" width=560 height=32>'),imagePack],
    [imageIntro,imageSpec.replace(bar,''),imagePack],
    [imageIntro,imageSpec,imagePack.replace(bar,'')]
  ];
  for (const [i,parts] of invalid.entries()) {
    await p.locator('body').evaluate((b,html)=>b.innerHTML=html,markup(parts));
    await p.locator('img').evaluateAll(nodes=>Promise.all(nodes.map(n=>n.decode().catch(()=>{}))));
    const v=await settled(p);
    assert.equal(v.table,undefined,'例 '+i);
    assert.doesNotMatch(JSON.stringify(v),/ACT17|base64|未经核对图片/);
  }
  await p.locator('body').evaluate((b,html)=>b.innerHTML=html,markup(imageParts,true));
  assert.equal((await settled(p)).table,undefined,'flat image-only headings have no independent boundaries');
});
test('单一明确标称克重可带公差，标称不一致、多重量、范围、单位冲突不跨区拼接',async t=>{
  const p=await pageFor(t,markup([parameters,inventory]));
  for(const gram of ['9±1g','9.0 ± 0.5 g']) {
    await p.locator('body').evaluate((b,html)=>b.innerHTML=html,markup([parameters.replace('9g',gram),inventory]));
    assert.equal((await settled(p)).table?.sections[0].lines[1],'重量：'+gram);
  }
  for(const gram of ['8±1g','9±10g','9±9g','9±0g','9±.g','9±-1g','9±1kg','9±100mg','9kg','9 0g','8~10g',
      '9±1g；另有12g','9±1g</li><li>净重：9g','9g</li><li>质量：12g','9g</li><li>Weight：9g']){
    await p.locator('body').evaluate((b,html)=>b.innerHTML=html,markup([parameters.replace('9g',gram),inventory]));
    assert.equal((await settled(p)).table,undefined,gram);
  }
});
test('独立区块横条、清单或参数内容改动后，旧证据不能确认',async t=>{
  const p=await pageFor(t,markup(imageParts));
  for(const mutate of [
    ()=>{const n=document.querySelector('img');n.replaceWith(n.cloneNode());},
    ()=>{document.querySelector('img').src+='=';},
    ()=>document.querySelector('section:last-child img').hidden=true,
    ()=>document.querySelector('section:last-child li').textContent='9g 舵机 2个',
    ()=>document.querySelector('section:nth-child(2) li').textContent='工作电压：3V'
  ]){
    await p.goto(url);
    const v=await settled(p);
    assert.equal((await act(p,v)).result,'applied');
    await p.evaluate(mutate);
    assert.equal((await act(p,v,'confirm_section')).result,'stale');
  }
});

test('多区块规则不适用于只有一个选项或无选项的页面',async t=>{
  for(const control of ['','<div class="skuPanel" data-group="规格"><span class="skuItem selected">ACT17-A</span></div>']){
    const html='<h1>微型舵机 ACT17-A</h1>'+control+'<div id="description">'+
      '<section><h2>规格参数</h2><h3>ACT17-A</h3><ul><li>型号：ACT17-A</li><li>工作电压：5V</li></ul></section>'+
      '<section><h2>包装清单</h2><h3>ACT17-A</h3><ul><li>附件 1套</li></ul></section></div>';
    const p=await pageFor(t,html);
    assert.equal((await settled(p)).table,undefined);
  }
});
