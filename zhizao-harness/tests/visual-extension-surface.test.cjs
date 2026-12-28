'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
require('../tools/visual-extension/surface.js');
const run=globalThis.zhizaoSurface;
const home='https://www.jd.com/';
const query='微型舵机 5V';
const list='https://search.jd.com/Search?keyword='+encodeURIComponent(query);
const item='https://item.jd.com/1234567890.html';
const search='<div id="search"><input type="search" id="key" placeholder="不应显示" value="不应显示">'+
  '<button id="submit">搜索</button><button id="cart">加入购物车</button></div>'+
  '<script>window.clicks=[];document.addEventListener("click",e=>clicks.push(e.target.id))</script>';
const products='<a id="result" href="'+item+'?source=tracking" target="_blank"><h3>微型舵机 5 V</h3></a>'+
  '<a id="related" href="https://item.jd.com.invalid/2.html">伪装的商品页</a>'+
  '<a href="https://item.jd.com/234.html">收件人 13800138000</a>'+
  '<a href="https://item.jd.com/235.html">立即购买</a><div style="height:2000px"></div>';
const a='DF9GMS 180° 微型舵机',b='DF9GMS 360度微型舵机 (1.6Kg)';
const title='DFROBOT DF9GMS 180° -360°微型舵机 ';
const description='<h1>'+title+a+'</h1><div class="skuPanel" data-group="规格">'+
  '<span class="skuItem selected" data-vid="71">'+a+'</span><span class="skuItem" data-vid="72">'+b+'</span></div>'+
  '<div id="description"><h3>180°</h3><ul><li>工作电压：4.8V~6V</li><li>产品尺寸：<b>22.9*12.2*30mm</b></li></ul>'+
  '<h3>360°</h3><ul><li>工作电压：4.8V~6V</li><li>产品尺寸：22.6*12.2*27.3</li></ul></div>'+
  '<button id="buy">立即购买</button><aside>收货地址 13800138000</aside>'+
  '<script>window.clicks=0;document.addEventListener("click",e=>{clicks++;if(!e.target.dataset.vid)return;'+
  'document.querySelectorAll(".skuItem").forEach(n=>n.classList.toggle("selected",n===e.target));'+
  'document.querySelector("h1").innerText="'+title+'"+e.target.innerText})</script>';

let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});
async function fixture(t,start,html,more={}) {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1100,height:800}});
  t.after(()=>page.close());
  const pages=new Map(Object.entries({[start]:html,...more}));
  await page.route('**/*',route=>{
    const content=pages.get(route.request().url());
    if (content===undefined || route.request().resourceType()!=='document') return route.abort();
    return route.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><style>'+
      'input,button,.skuItem{display:inline-block;font-size:16px;padding:8px;margin:5px}.selected{color:red}</style><body>'+
      content+'</body>'});
  });
  await page.goto(start);
  return page;
}
const observe=page=>page.evaluate(run,{});
async function stable(page) {
  let view=await observe(page);
  if (view.loading) {
    await page.waitForTimeout(370);
    view=await observe(page);
  }
  return view;
}
async function at(page,view,selector,action='click',value=query) {
  const b=await page.locator(selector).boundingBox();
  return page.evaluate(run,{version:view.version,action,x:Math.floor(b.x+b.width/2),y:Math.floor(b.y+b.height/2),query:value});
}
const has=(r,x,y)=>!!r&&x>=r.x&&y>=r.y&&x<r.x+r.width&&y<r.y+r.height;
async function masked(page,view,selector) {
  const b=await page.locator(selector).boundingBox();
  assert.ok(view.regions.every(r=>!has(r,b.x+b.width/2,b.y+b.height/2)),selector);
}

test('同屏可比较各款的空载速度和测速电压，其他未选款字段仍遮盖且不能点击',async t=>{
  const f=require('./visual-servo-fixture.json');
  const detail='<h1>'+f.title+'</h1><div class="skuPanel" data-group="规格">'+
    f.options.map((n,i)=>'<span class="skuItem'+(i?'':' selected')+'">'+n+'</span>').join('')+'</div>'+
    '<div id="description">'+f.sections.map((s,i)=>'<h4 id="h'+i+'">'+s.heading+'</h4><ul>'+
    s.lines.map(q=>'<li>'+q+'</li>').join('')+
    '</ul>').join('')+'</div><style>h4,ul,li{margin:0;font-size:18px;line-height:26px}li,h4{width:max-content}</style>';
  const page=await fixture(t,item,detail);
  let view=await stable(page);
  assert.deepEqual(view.table?.options,f.options);
  const seen=async selector=>{
    const b=await page.locator(selector).boundingBox();
    return view.regions.some(r=>has(r,b.x+b.width/2,b.y+b.height/2));
  };
  for(const i of [0,1,2]) {
    assert.ok(await seen('#h'+i));
    assert.ok(await seen('#h'+i+'+ul li:last-child'));
    if(i) await masked(page,view,'#h'+i+'+ul li:first-child');
  }
  assert.equal((await at(page,view,'#h1+ul li:last-child')).result,'denied');
  for (const line of ['空载速度：0.12s/60°(6V) 补充文字','空载速度：0.12s/60°','帧周期：20ms']) {
    await page.locator('#h1+ul li:last-child').evaluate((e,s)=>{e.textContent=s},line);
    view=await stable(page);
    await masked(page,view,'#h1+ul li:last-child');
    await masked(page,view,'#h2+ul li:last-child');
  }
});

test('首页不发搜索框正文或购物控件，输入和提交均绑定任务与单次观察',async t=>{
  const p=await fixture(t,home,search);
  const initial=await observe(p);
  assert.ok(initial.inputBox,JSON.stringify(initial));
  assert.equal(initial.regions.length,1);
  for (const el of ['#key','#cart']) await masked(p,initial,el);
  assert.doesNotMatch(JSON.stringify(initial),/不应显示|购物|搜索/);
  assert.deepEqual(await observe(p),initial);
  assert.deepEqual(await at(p,initial,'#submit'),{result:'denied'});
  assert.deepEqual(await at(p,initial,'#key','input_query'),{result:'stale'});
  assert.deepEqual(await at(p,await observe(p),'#key','input_query'),{result:'applied'});
  assert.equal(await p.locator('#key').inputValue(),query);
  const typed=await observe(p);
  assert.doesNotMatch(JSON.stringify(typed),/微型舵机/);
  assert.deepEqual(await at(p,typed,'#submit','click','别的词'),{result:'denied'});
  assert.deepEqual(await at(p,await observe(p),'#cart'),{result:'denied'});
  assert.deepEqual(await at(p,await observe(p),'#submit'),{result:'applied',effect:{kind:'submit'}});
  assert.deepEqual(await at(p,await observe(p),'#submit'),{result:'denied'});
  assert.deepEqual(await p.evaluate(()=>clicks),['submit']);
});

test('登录、滑块、异常页、隐藏外层和穿透遮挡均不发图且撤回旧操作',async t=>{
  const p=await fixture(t,home,search);
  for (const [node,reason] of [
    ['<div role=dialog>手机扫码安全登录 密码登录</div>','sign_in_requested'],
    ['<div role=dialog>请拖动滑块完成验证</div>','site_challenge'],
    ['<div>当前界面异常，请刷新</div>','site_page_error'],
    ['<div>访问过于频繁</div>','site_throttled'],
    ['<div role=dialog>本地遮挡层</div>','private'],
    ['<div style="position:fixed;inset:0;pointer-events:none">收件人</div>','private'],
  ]) {
    const view=await observe(p);
    await p.evaluate(n=>document.body.insertAdjacentHTML('beforeend',n),node);
    assert.deepEqual(await at(p,view,'#key','input_query'),{result:'stale'});
    assert.deepEqual(await observe(p),{gate:reason},node);
    await p.evaluate(()=>document.body.lastElementChild.remove());
  }
  await p.locator('#search').evaluate(n=>n.style.opacity='0');
  assert.deepEqual(await observe(p),{waiting:'unknown'});
  assert.deepEqual(await p.evaluate(()=>clicks),[]);
});

test('骨架、页面无内容和不支持的布局分别等待，明确异常和限频提示立即停止',async t=>{
  const p=await fixture(t,item,description);
  for(const [html,state] of [
    ['',{waiting:'unknown'}],
    ['<main>只显示图片规格</main>',{waiting:'layout'}],
    ['<p>正在加载搜索结果…</p>',{loading:true}],
    ['<div>网络不给力，请稍后重试</div>',{gate:'site_page_error'}],
    ['<div class="loading">正在加载</div>',{loading:true}],
    ['<div role="status">参数加载中…</div>',{loading:true}],
    [description+'<div class="skuPanel" data-group="包装"><span class="skuItem selected">单个</span></div>',
      {waiting:'layout'}],
    ['<div class="loading">正在加载</div><div role="alert">商品详情加载失败，请稍后重试</div>',
      {gate:'site_page_error'}],
    ['<div role="alert">系统繁忙，请稍后重试</div>',{gate:'site_page_error'}],
    ['<div>访问次数过多，请稍后再试</div>',{gate:'site_throttled'}],
    ['<div class="loading">搜索过于频繁</div>',{gate:'site_throttled'}],
    ['<div style="display:none">页面加载失败</div><main>暂无详情</main>',{waiting:'layout'}],
    ['<div style="display:none">访问频率过高</div><div class="loading">加载中</div>',{loading:true}]
  ]) {
    await p.locator('body').evaluate((el,html)=>el.innerHTML=html,html);
    assert.deepEqual(await observe(p),state,html);
  }
  await p.locator('body').evaluate(el=>el.innerHTML='<div style="position:absolute;left:-9999px">'+
    '商品'.repeat(2000)+'</div><div role="alert">访问频率过高</div>');
  assert.deepEqual(await observe(p),{gate:'site_throttled'});
  await p.locator('body').evaluate((el,html)=>el.innerHTML=html,description);
  assert.equal((await stable(p)).table.selected,a);
});

test('暂未识别的搜索框和商品列表不给出空结果或公开画面',async t=>{
  for(const [url,body] of [[home,'<div id="search">正在显示新的搜索框</div>'],
                            [list,'<main>商品卡片未知布局</main>']]){
    const p=await fixture(t,url,body);
    assert.deepEqual(await observe(p),{waiting:'layout'});
    await p.locator('body').evaluate(el=>el.innerHTML='');
    assert.deepEqual(await observe(p),{waiting:'unknown'});
  }
});

test('页面输入被改写、表单被重定向及未知域名均拒绝提交',async t=>{
  const other='https://www.jd.com.invalid/';
  const p=await fixture(t,home,search,{[other]:search});
  assert.equal((await at(p,await observe(p),'#key','input_query')).result,'applied');
  const before=await observe(p);
  await p.locator('#key').evaluate(n=>n.value='改写');
  assert.equal((await at(p,before,'#submit')).result,'stale');
  assert.equal((await at(p,await observe(p),'#submit')).result,'denied');
  await p.locator('#submit').evaluate(n=>n.setAttribute('formaction','https://outside.invalid/submit'));
  assert.deepEqual(await observe(p),{gate:'private'});
  assert.deepEqual(await p.evaluate(()=>clicks),[]);
  await p.goto(other);
  assert.deepEqual(await observe(p),{gate:'outside_scope'});
});

test('列表只读公开标题，拒绝已替换控件，同一标签页进入实际命中商品且去掉跟踪参数',async t=>{
  const p=await fixture(t,list,products,{[item]:description});
  const view=await observe(p);
  assert.equal(view.regions?.length,1,JSON.stringify(view));
  assert.doesNotMatch(JSON.stringify(view),/item.jd|1380013|微型舵机|tracking/);
  await masked(p,view,'#related');
  await p.locator('#result').evaluate(n=>n.replaceWith(n.cloneNode(true)));
  const r=view.regions[0];
  const action=v=>p.evaluate(run,{action:'click',version:v.version,x:r.x+6,y:r.y+6,query});
  assert.deepEqual(await action(view),{result:'stale'});
  const ready=await observe(p);
  assert.notEqual(view.version,ready.version);
  await Promise.all([p.waitForURL(item,{timeout:3000}),action(ready)]);
  assert.equal(p.url(),item);
  assert.equal(p.context().pages().length,1);
});

test('详情分段必须稳定，先核对选中款，再取证，每次回读重查每行',async t=>{
  const p=await fixture(t,item,description);
  assert.deepEqual(await observe(p),{loading:true});
  const v=await stable(p);
  assert.equal(v.table?.selected,a,JSON.stringify(v));
  assert.deepEqual(v.table.options,[a,b]);
  assert.deepEqual(v.table.sections[0],{heading:'180°',lines:['工作电压：4.8V~6V','产品尺寸：22.9*12.2*30mm']});
  assert.equal(v.table.link,item);
  for (const selector of ['aside','#buy']) await masked(p,v,selector);
  const read=(view,heading='180°')=>p.evaluate(run,{version:view.version,heading,action:'read_section',x:0,y:0});
  assert.deepEqual(await read(v,'360°'),{result:'denied'});
  const verified=await stable(p);
  assert.deepEqual(await read(verified),{result:'applied',table:v.table});
  const before=await stable(p);
  await p.locator('#description li').last().evaluate(n=>n.textContent='产品尺寸：20*20*30mm');
  assert.deepEqual(await read(before),{result:'stale'});
  assert.equal(await p.evaluate(()=>clicks),0);
});

const oneOption='<div class="skuPanel" data-group="规格">'+
  '<span class="skuItem selected" data-sku="1234567890">SG90-A</span></div>';
const oneHeading='<h1>微型位置舵机 SG90-A</h1>';
const oneSection='<div id="description"><h4>SG90-A</h4><ul>'+
  '<li>型号：SG90-A</li><li>工作电压：4.8V~6V</li></ul></div>';
for (const single of ['selected','model']) test('单款要明确绑定、不可切换、原页两次回读 · '+single,async t=>{
  const html=oneHeading+(single==='selected'?oneOption:'')+oneSection+
    '<button id="pay">立即购买</button><aside>收货地址 13800138000</aside>'+
    '<script>window.clicks=0;document.addEventListener("click",()=>++clicks)</script>';
  const p=await fixture(t,item,html);
  assert.deepEqual(await observe(p),{loading:true});
  const v=await stable(p);
  const table={link:item,title:'微型位置舵机 SG90-A',options:['SG90-A'],selected:'SG90-A',
    sections:[{heading:'SG90-A',lines:['型号：SG90-A','工作电压：4.8V~6V']}],single};
  assert.deepEqual(v.table,table);
  assert.equal(v.choice,undefined);
  for (const selector of ['aside','#pay']) await masked(p,v,selector);
  const read={version:v.version,heading:'SG90-A',action:'read_section',x:0,y:0};
  assert.deepEqual(await p.evaluate(run,read),{result:'applied',table});
  assert.deepEqual(await p.evaluate(run,{...read,action:'confirm_section'}),{result:'applied',table});
  const selector=single==='selected'?'.skuItem':'#description h4';
  assert.equal((await at(p,await stable(p),selector)).result,'denied');
  assert.equal(await p.evaluate(()=>clicks),0);
  const again=await stable(p);
  assert.equal((await p.evaluate(run,{...read,version:again.version})).result,'applied');
  await p.locator('#description li').first().evaluate(n=>n.textContent='型号：SG90-B');
  assert.equal((await p.evaluate(run,{...read,version:again.version,action:'confirm_section'})).result,'stale');
  assert.equal((await stable(p)).table,undefined);
});

test('单一选中项有独立参数可省型号行，未选、重复、隐藏或换款过渡均拒绝',async t=>{
  const section=oneSection.replace('<li>型号：SG90-A</li>','');
  const p=await fixture(t,item,oneHeading+oneOption+section);
  assert.equal((await stable(p)).table?.single,'selected');
  const set=async html=>p.locator('body').evaluate((el,markup)=>el.innerHTML=markup,html);
  for (const option of [oneOption.replace(' selected',''),oneOption.replace('selected','selected disabled'),
    oneOption.replace(' selected',' selected" aria-checked="false'),oneOption.replace('规格','发票'),
    oneOption.replace('data-group','data-sku="321" data-group'),
    oneOption.replace('data-sku="1234567890"','data-sku="x"'),oneOption.replace('SG90-A','SG90-B'),
    oneOption+'<div data-group="颜色" hidden></div>',oneOption+'<select hidden><option>另一款</option></select>']) {
    await set(oneHeading+option+section);
    assert.equal((await stable(p)).table,undefined,option);
  }
  await set(oneHeading+oneOption.replace('1234567890','770')+section);
  assert.deepEqual(await observe(p),{loading:true});
  await set(oneHeading+oneOption.replace('</div>','<span class="skuItem" hidden>SG90-B</span></div>')+section);
  assert.equal((await stable(p)).table,undefined);
  await set(oneHeading+oneOption+section);
  assert.equal((await stable(p)).table,undefined,'a disappearing option must not reset identity');
  await set(oneHeading+oneSection);
  assert.equal((await stable(p)).table,undefined,'never downgrade a rendered group to a standalone item');
});

test('多组重绘丢失控件时，不把剩余的一项当成单款，也不借其型号保存',async t=>{
  const p=await fixture(t,item,oneHeading+oneOption+oneOption+oneSection);
  assert.equal((await stable(p)).table,undefined);
  for (let i=0;i<2;i++) {
    await p.locator('.skuPanel').first().evaluate(node=>node.remove());
    assert.equal((await stable(p)).table,undefined);
  }
});

test('无规格控件须有独立型号和其他参数，任何歧义、隐藏控件、遮挡或私密行都不给表',async t=>{
  const html=oneHeading+oneSection;
  const p=await fixture(t,item,html);
  for (const invalid of [
    html.replace('<li>型号：SG90-A</li>',''),html.replace('<li>工作电压：4.8V~6V</li>',''),
    html.replace('型号：SG90-A','型号：SG90-B'),html.replace('型号：','系列：'),
    html.replace('型号：','适配型号：'),html.replace('型号：','型号：SG90-A</li><li>产品型号：'),
    html.replace('型号：','型号：SG90-A</li><li>厂商料号：'),
    html.replaceAll('SG90-A','180mm'),html.replaceAll('SG90-A','470uF'),html.replaceAll('SG90-A','默认款'),html.replaceAll('SG90-A','90'),
    html.replace('<h1>','<h1 data-sku-id="321">'),html.replace('微型位置舵机 ','|| '),
    html.replace('舵机 SG90-A','舵机 SG90-B'),html.replace('微型位置舵机 ',''),
    html.replace('工作电压：4.8V~6V','账号：13800138000'),html.replace('<li>型号','<li hidden>型号'),
    html.replace('<h4>SG90-A','<h4>SG90-B'),html.replace('<ul>','<ul style="opacity:0">'),
    html+'<div id="detail-content" hidden></div>',html+'<div hidden data-group="规格"></div>',
    html+'<div role="radiogroup"><span role="radio">另一型号</span></div>',
    html+'<div hidden class="option">黑色</div>',html+'<div id="choose-attr-1" hidden></div>',
    html+'<button hidden aria-pressed="false">另一型号</button>',html+'<span hidden data-variant="another">其他</span>',
    html+'<input type="radio" hidden>',html+'<div hidden class="skuItem">SG90-B</div>'
  ]) {
    await p.locator('body').evaluate((el,markup)=>el.innerHTML=markup,invalid);
    const v=await stable(p);
    assert.equal(v.table,undefined,invalid);
    assert.doesNotMatch(JSON.stringify(v),/1380013|账号/);
  }
  const opaque=await fixture(t,'https://item.jd.com/product/abcdefghijklmnopqrstuv.html',html);
  assert.equal((await stable(opaque)).table,undefined);
});

test('同一款型号字段必须精确，读取后换掉参数容器也要拒绝确认',async t=>{
  const p=await fixture(t,item,oneHeading+oneSection);
  for (const name of ['产品型号','商品型号','Model','Model No.','Model Number']) {
    await p.locator('#description li').first().evaluate((n,name)=>n.textContent=name+' : SG90-A',name);
    const v=await stable(p);
    assert.equal(v.table?.single,'model',name);
    const command={version:v.version,heading:'SG90-A',action:'read_section',x:0,y:0};
    assert.equal((await p.evaluate(run,command)).result,'applied');
    await p.locator('#description').evaluate(n=>{
      const r=n.cloneNode(false);
      r.append(...n.children);
      n.replaceWith(r);
    });
    assert.equal((await p.evaluate(run,{...command,action:'confirm_section'})).result,'stale');
  }
});

test('候选保存要在原文档用同一批节点再次回读，重放、覆盖和换页拒绝确认',async t=>{
  const p=await fixture(t,item,description);
  const start=async()=>{
    const view=await stable(p);
    const command={version:view.version,heading:'180°',action:'read_section',x:0,y:0};
    assert.deepEqual(await p.evaluate(run,command),{result:'applied',table:view.table});
    return {proof:{result:'applied',table:view.table},request:{...command,action:'confirm_section'}};
  };
  const {proof,request}=await start();
  assert.deepEqual(await p.evaluate(run,request),proof);
  assert.deepEqual(await p.evaluate(run,request),{result:'stale'});
  for (const mutate of [
    ()=>p.locator('#description li').last().evaluate(n=>n.replaceWith(n.cloneNode(true))),
    ()=>p.locator('#description li').last().evaluate(n=>n.textContent='电压：24V'),
    ()=>observe(p),
    ()=>p.evaluate(()=>{const n=document.createElement('div');n.setAttribute('role','dialog');n.textContent='请先登录';document.body.append(n);})
  ]) {
    const old=await start();
    await mutate();
    assert.deepEqual(await p.evaluate(run,old.request),{result:'stale'});
  }
});

test('模型可按画面切换规格，未实际选中的分段不可作为已选款',async t=>{
  const p=await fixture(t,item,description);
  const first=await stable(p);
  assert.deepEqual(await at(p,first,'[data-vid="72"]'),{result:'applied',effect:{kind:'variant',url:item,selected:b}});
  const second=await stable(p);
  assert.equal(second.table?.selected,b,JSON.stringify(second));
  assert.deepEqual(await at(p,second,'#buy'),{result:'denied'});
  assert.deepEqual(await at(p,await stable(p),'[data-vid="72"]'),{result:'denied'});
  assert.equal(await p.evaluate(()=>clicks),1);
  await p.locator('h1').evaluate((el,text)=>el.innerText=text,title+a);
  assert.equal((await observe(p)).table,undefined);
});

test('款式缩略图只暴露旁边的纯文字，编号改动使旧点击失效',async t=>{
  const thumb='<img width="22" height="18" style="margin-right:8px" alt="舵机" '+
    'src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==">';
  const p=await fixture(t,item,description.replace('data-vid="71">','data-vid="71" data-sku="1234567890">'+thumb)
    .replace('data-vid="72">','data-vid="72" data-sku-id="67890">'+thumb));
  const view=await stable(p);
  assert.deepEqual(view.choice,{link:item,prefix:title,options:[a,b],selected:a,skuIds:['1234567890','67890']});
  await masked(p,view,'[data-vid="71"] img');
  await masked(p,view,'[data-vid="72"] img');
  assert.equal((await at(p,view,'[data-vid="72"] img')).result,'denied');
  const old=await stable(p);
  await p.locator('[data-vid="72"]').evaluate(n=>n.dataset.skuId='43210');
  assert.equal((await at(p,old,'[data-vid="72"]')).result,'stale');
  assert.equal(await p.evaluate(()=>clicks),0);
  assert.equal((await at(p,await stable(p),'[data-vid="72"]')).result,'applied');
  assert.equal(await p.evaluate(()=>clicks),1);
  assert.equal((await observe(p)).loading,true,'仍为原商品编号，不能当成新款');
});

test('非数字商品地址可以同页读取，不从选项编号推算一个新地址',async t=>{
  const opaque='https://item.jd.com/product/abcdefghijklmnopqrstuv.html';
  const p=await fixture(t,opaque,description.replace('data-vid="71"','data-vid="71" data-sku="123"')
    .replace('data-vid="72"','data-vid="72" data-sku="456"'));
  const v=await stable(p);
  assert.equal(v.table?.link,opaque);
  assert.deepEqual(v.choice,{link:opaque,prefix:title,selected:a,options:[a,b]});
  assert.equal((await at(p,v,'[data-vid="72"]')).effect.url,opaque);
  assert.equal((await stable(p)).table?.selected,b);
});

test('叠在款式文字上的图片或带动作的缩略图不能点击',async t=>{
  const p=await fixture(t,item,description.replace('data-vid="72">','data-vid="72">'+
    '<img width="20" height="16" style="position:absolute" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==">'));
  const v=await stable(p);
  assert.equal((await at(p,v,'[data-vid="72"]')).result,'denied');
  await p.locator('img').evaluate(n=>{n.removeAttribute('style');n.setAttribute('role','button')});
  const changed=await stable(p);
  assert.equal(changed.choice,undefined);
  assert.equal(changed.table,undefined);
  assert.equal(await p.evaluate(()=>clicks),0);
});

test('混入私密文字、隐藏行、交易链接和缺失段时不交出半张表',async t=>{
  const p=await fixture(t,item,description);
  for (const html of ['<li>电话：13800138000</li>','<li style="opacity:0">电压：9V</li>',
    '<li><a href="https://outside.invalid/">选型：查看详情</a></li>','<li>账号：其他</li>','<li>型号：</li>']) {
    await p.locator('#description li').last().evaluate((el,html)=>el.outerHTML=html,html);
    const result=await stable(p);
    assert.equal(result.table,undefined,html);
    assert.doesNotMatch(JSON.stringify(result),/1380013|outside\.invalid|账号/);
  }
  await p.locator('#description h3').last().evaluate(n=>n.remove());
  assert.equal((await stable(p)).table,undefined);
});

test('滚动后重取可见分段，旧坐标失效，标签页失焦不给操作',async t=>{
  const p=await fixture(t,item,description.replace('<div id="description">','<div style="height:620px"></div><div id="description">')+
    '<div style="height:1200px"></div>');
  const before=await observe(p);
  assert.ok(before.version,JSON.stringify(before));
  assert.equal(before.table,undefined);
  assert.deepEqual(await p.evaluate(run,{action:'scroll_down',version:before.version}),{result:'applied'});
  assert.deepEqual(await p.evaluate(run,{action:'click',version:before.version,x:25,y:25}),{result:'stale'});
  const after=await stable(p);
  assert.equal(after.table?.selected,a,JSON.stringify(after));
  assert.notEqual(after.version,before.version);
  await p.evaluate(()=>{Object.defineProperty(document,'hasFocus',{value:()=>false});});
  assert.deepEqual(await p.evaluate(run,{action:'scroll_up',version:after.version}),{result:'stale'});
  assert.deepEqual(await observe(p),{gate:'page_interrupted'});
});

test('疑似配送、部分交易选项和重复高亮不能触发点击或读取规格',async t=>{
  const p=await fixture(t,item,description);
  for (const body of [
    description.replace('data-group="规格"','data-group="配送地址"'),
    description.replace('class="skuItem"','class="skuItem selected"'),
    description.replace('class="skuItem"','class="skuItem" onclick="window.purchase=true"'),
    description.replace('class="skuItem"','class="skuItem checkout"'),
    description.replace(b,'立即抢购'),
  ]) {
    await p.locator('body').evaluate((el,markup)=>el.innerHTML=markup,body);
    const view=await stable(p);
    assert.ok(view.version,JSON.stringify(view));
    assert.equal(view.table,undefined);
    await masked(p,view,'[data-vid="72"]');
    assert.equal((await at(p,view,'[data-vid="72"]')).result,'denied');
    assert.equal(await p.evaluate(()=>clicks),0);
  }
});

test('伪装的内联提交与捎带其他信息的搜索表单不进入公开画面',async t=>{
  const p=await fixture(t,home,'<form action="https://search.jd.com/Search">'+search+'</form>');
  assert.ok((await observe(p)).inputBox);
  await p.locator('#submit').evaluate(n=>n.setAttribute('onclick','window.purchase=true'));
  assert.deepEqual(await observe(p),{gate:'private'});
  await p.locator('#submit').evaluate(n=>n.removeAttribute('onclick'));
  await p.locator('form').evaluate(n=>n.insertAdjacentHTML('beforeend','<input type="hidden" name="aux" value="sensitive">'));
  assert.deepEqual(await observe(p),{gate:'private'});
});

test('旧参数旁出现占位条时先等待，退去后重新稳定并读取已更新的值',async t=>{
  const p=await fixture(t,item,description);
  const before=await stable(p);
  await p.locator('#description').evaluate(el=>el.insertAdjacentHTML('beforebegin','<div class="skuSkeleton" style="height:12px"></div>'));
  const action={action:'read_section',heading:'180°',version:before.version};
  assert.deepEqual(await p.evaluate(run,action),{result:'stale'});
  assert.deepEqual(await observe(p),{loading:true});
  await p.evaluate(()=>{
    document.querySelector('.skuSkeleton').remove();
    document.querySelector('#description li').textContent='工作电压：5V~6V';
  });
  assert.deepEqual(await observe(p),{loading:true});
  const again=await stable(p);
  assert.equal(again.table.sections[0].lines[0],'工作电压：5V~6V');
  assert.notEqual(again.version,before.version);
  assert.deepEqual(await p.evaluate(run,action),{result:'stale'});
});

test('明确无结果时仅展示公开提示，不能点击，长列表尾部的无角色登录层抢先中断',async t=>{
  const empty='<p role="status">暂无搜索结果</p>';
  const p=await fixture(t,list,empty);
  const view=await observe(p);
  assert.equal(view.regions.length,1);
  const {x,y}=view.regions[0];
  assert.deepEqual(await p.evaluate(run,{version:view.version,action:'click',x:x+5,y:y+5}),{result:'denied'});
  await p.evaluate(()=>document.body.insertAdjacentHTML('beforeend','<div>'+'标题'.repeat(1500)+
    '</div><div style="position:fixed;background:white;inset:35%;">手机扫码安全登录 密码登录</div>'));
  assert.deepEqual(await observe(p),{gate:'sign_in_requested'});
});
