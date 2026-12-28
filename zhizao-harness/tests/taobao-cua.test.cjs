const {test}=require('node:test'), assert=require('node:assert/strict');
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const {PassThrough}=require('node:stream');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));

// The live procurement profile is never opened. Resolve the module against
// a throwaway configuration and route all browser traffic into this fixture.
const root=fs.mkdtempSync(path.join(os.tmpdir(),'zhizao-taobao-cua-'));
const profile=path.join(root,'chrome-profile');
fs.mkdirSync(profile);
fs.writeFileSync(path.join(root,'procurement-platforms.json'),JSON.stringify({profile}));
const previous=process.env.ZHIZAO_WEB_STATE;
process.env.ZHIZAO_WEB_STATE=root;
const {runSession}=require('../tools/market-check.cjs');
if (previous===undefined) delete process.env.ZHIZAO_WEB_STATE;
else process.env.ZHIZAO_WEB_STATE=previous;

const home='https://www.taobao.com/';
const item='https://item.taobao.com/item.htm?id=7123';
const query={discovery:true,platform:'Taobao',query:'小型联轴器 3mm'};
const form=`<style>
  form {position:absolute;left:125px;top:113px;display:flex}
  input,button {box-sizing:border-box;width:410px;height:38px}
  button {width:90px}
  </style>
  <header>模拟用户信息</header>
  <form id="J_TSearchForm" action="https://s.taobao.com/search" method="get">
    <input type="text" id="q" name="q" autocomplete="off">
    <button class="btn-search" type="submit">搜 索</button>
    <input type="hidden" name="events">
  </form>
  <script>
    const events=document.querySelector('[name=events]');
    for (const [selector,type,c] of [['#q','click','F'],['#q','input','I'],['button','click','S']])
      document.querySelector(selector).addEventListener(type,e=>{
        if (e.isTrusted && (type!=='click' || e.detail>0)) events.value+=c;
      });
  </script>`;
const listing='<a href="'+item+'&amp;spm=test">联轴器</a>';
const detail='<h1>联轴器详情</h1><span class="skuItem">3mm</span>';
let browser;
test.before(async()=>{
  browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
});
test.after(async()=>{
  await browser?.close();
  assert.equal(path.dirname(fs.realpathSync(root)),fs.realpathSync(os.tmpdir()));
  fs.rmSync(root,{recursive:true,force:true});
});

async function session(t,{homepage=form,settings,results=listing,product=detail,first=query,redirectOnce=false,firstDelayMs=0,waitForRoute,resultsStatus=200}={}) {
  const input=new PassThrough(), output=new PassThrough({objectMode:true});
  const events=output[Symbol.asyncIterator](), seen=[];
  let page;
  t.mock.method(chromium,'launchPersistentContext',async (dir,options)=>{
    assert.equal(dir,fs.realpathSync(profile));
    assert.equal(options.headless,false);
    assert.equal(options.acceptDownloads,false);
    const ctx=await browser.newContext({serviceWorkers:'block'});
    ctx.on('page',p=>{page=p;t.mock.method(p,'bringToFront');});
    await ctx.route('**/*',async route=>{
      const panel=/^https:\/\/img\.alicdn\.com\/size-(\d+)\.svg$/.exec(route.request().url());
      if (panel) return route.fulfill({contentType:'image/svg+xml',body:
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120">'+
        '<rect width="300" height="120" fill="rgb('+Number(panel[1])+',120,200)"/></svg>'});
      if (route.request().url()==='https://img.alicdn.com/detail.svg')
        return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="350" height="1500">'+
          '<rect width="350" height="750" fill="green"/><rect y="750" width="350" height="750" fill="blue"/></svg>'});
      if (!route.request().isNavigationRequest()) return route.abort();
      const url=route.request().url();
      const body=url===home?(typeof homepage==='function'?homepage(seen.filter(u=>u===home).length+1):homepage):
        url.startsWith(item) || url.startsWith(item.replace('.htm?','.html?'))?product:
        url==='https://item.taobao.com/item.htm?id=9812'?'<h1>另一款商品</h1>':
        url.startsWith('https://s.taobao.com/search?')?(typeof results==='function'?results(seen.filter(u=>u===url).length+1):results):null;
      seen.push(url);
      if (waitForRoute) await waitForRoute(url);
      if (firstDelayMs && seen.length===1) await new Promise(resolve=>setTimeout(resolve,firstDelayMs));
      if (redirectOnce && url.startsWith(item)) {
        redirectOnce=false;
        // A client-side redirect commits a second navigation through the
        // fixture router even when Chrome coalesces HTTP redirect requests.
        return route.fulfill({contentType:'text/html',body:
          '<script>location.replace("https://item.taobao.com/item.htm?id=9812")</script>'});
      }
      if (body===null) return route.abort();
      return route.fulfill({contentType:'text/html; charset=utf-8',body,
        status:url.startsWith('https://s.taobao.com/search?')?resultsStatus:200});
    });
    return ctx;
  });
  const finished=runSession(input,e=>output.write(e),4500,settings);
  t.after(async()=>{input.end();await finished;});
  const send=row=>input.write(JSON.stringify(row)+'\n');
  send(first);
  async function next(){
    const {value:e}=await events.next();
    if (e.result?.status!=='invalid_request') assert.equal(e.event==='result'?e.result.platform:e.platform,'Taobao');
    return e;
  }
  return {send,next,seen,page:()=>page};
}

async function click(s,stage) {
  const e=await s.next();
  assert.equal(e.event,'vision',e.reason || e.result?.status);
  assert.equal(e.stage,stage);
  const png=Buffer.from(e.png,'base64');
  assert.equal(png.toString('ascii',1,4),'PNG');
  assert.equal(png.readUInt32BE(16),e.width);
  assert.equal(png.readUInt32BE(20),e.height);
  assert.ok(e.width<=516 && e.height<=(stage==='product'?390:54),'only the public control crop is allowed');
  return {event:'action',action:'click',x:stage==='submit'?e.width-49:Math.floor(e.width/2),y:Math.floor(e.height/2)};
}

for (const dest of ['_self','_blank']) test('自动提交后忽略干扰弹窗，按真实响应找回原词结果 '+dest,{timeout:12000},async t=>{
  const homepage=form.replace('<form ','<form target="'+dest+'" ')+
    '<script>document.querySelector("button").addEventListener("click",()=>window.open("'+home+'","_blank"))</script>';
  const s=await session(t,{homepage,first:{...query,visualWait:true}});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  const event=await s.next();
  assert.equal(event.result?.status,'results_observed',event.reason || event.event);
  const hits=s.seen.filter(url=>url.startsWith('https://s.taobao.com/search?'));
  assert.equal(hits.length,1);
  assert.equal(new URL(hits[0]).searchParams.get('q'),query.query);
  assert.equal(s.seen.filter(url=>url===home).length,2);
});

test('淘宝默认使用首页 CUA 和原词，通过实际点击进入对应商品',{timeout:18000},async t=>{
  const s=await session(t);
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.equal(result.query,query.query);
  assert.deepEqual(result.candidates,[{title:'联轴器',url:item,status:'search_result',selectedSkuVerified:false}]);
  assert.equal(s.seen[0],home);
  assert.equal(s.seen.length,2);
  const target=new URL(s.seen[1]);
  assert.equal(target.origin,'https://s.taobao.com');
  assert.equal(target.searchParams.get('q'),query.query);
  assert.match(target.searchParams.get('events'),/^FI+S$/);
  s.send({...query,url:item});
  s.send(await click(s,'product'));
  const product=await s.next();
  assert.equal(product.result.status,'results_observed');
  assert.deepEqual(product.result.candidates,[{url:item,title:'联轴器详情',options:['3mm'],
    status:'product_page_observed',selectedSkuVerified:false}]);
  assert.equal(s.seen[2],item+'&spm=test');
});

const study={...query,study:true}, ack={event:'study',index:-1};
const studyCard='<header>登录名 13812345678</header><a style="display:block;width:185px;" href="'+item+'&amp;spm=test">'+
  '<img width="160" height="118" src="https://img.alicdn.com/detail.svg"><h2>精密联轴器</h2>'+
  '<div style="height:280px"></div><button>加入购物车</button></a>';
const studyPage='<h1>联轴器详情</h1><header>模拟用户信息</header>'+
  '<div id="skuOptions"><span class="skuItem selected">2mm</span>'+
  '<span id="pick" class="skuItem">3mm</span><span class="skuItem" aria-disabled="true">4mm</span>'+
  '<span class="skuItem">立即购买</span><span class="skuItem"><button>5mm</button></span></div>'+
  '<ul id="J_AttrUL"><li id="value">孔径 2 mm</li><li>收货地址 样例</li><li>配送至北京市</li></ul>'+
  '<div style="height:980px"></div><div id="description"><img width="350" height="1500" src="https://img.alicdn.com/detail.svg"></div>'+
  '<script>document.querySelector("#pick").onclick=e=>{if(e.isTrusted){document.querySelector(".selected").classList.remove("selected");'+
  'e.target.classList.add("selected");document.querySelector("#value").textContent="孔径 3 mm";}}</script>';

async function screened(t,results,settings={}) {
  const s=await session(t,{first:study,results,...settings});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  const event=await s.next();
  assert.equal(event.stage,'screen');
  assert.equal(event.cards.length,1);
  assert.equal(event.cards[0].url,item);
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  return s;
}
async function readDetail(s,beforeAck) {
  const event=await s.next();
  assert.equal(event.stage,'detail');
  assert.equal(event.url,item);
  assert.equal(event.title,'联轴器详情');
  beforeAck?.();
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
}

test('工程选型优先点击初筛时实际看到的卡片，忽略新插入的同货号副本',{timeout:13000},async t=>{
  const s=await screened(t,studyCard);
  await s.page().locator('a').evaluate(a=>{
    const copy=a.cloneNode(true);
    copy.href=copy.href.replace('spm=test','spm=copy');
    copy.style='position:fixed;top:50px;left:600px;width:190px';
    a.before(copy);
  });
  s.send({...study,url:item});
  const confirmed=await click(s,'product');
  assert.ok(confirmed.y<35,'the original exact product heading is preferred over its image');
  s.send(confirmed);
  await readDetail(s);
  assert.equal(s.seen[2],item+'&spm=test');
});

test('读完商品返回原列表遇到限流，保留窗口，关闭后不发起下一行',{timeout:15000},async t=>{
  const s=await screened(t,n=>n===1?studyCard:'<p>请求过于频繁</p>'+studyCard);
  s.send({...study,url:item});
  s.send(await click(s,'product'));
  assert.equal((await s.next()).stage,'detail');
  s.send(ack);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_throttled'});
  assert.equal(s.page().isClosed(),false);
  await s.page().close();
  assert.equal((await s.next()).result.status,'site_throttled');
  const count=s.seen.length;
  s.send({...query,query:'下一行'});
  assert.equal((await s.next()).result.status,'site_throttled');
  assert.equal(s.seen.length,count);
});

test('等视觉定位时原商品标题变成交易文字，放弃点击',{timeout:12000},async t=>{
  const s=await screened(t,studyCard);
  s.send({...study,url:item});
  const decision=await click(s,'product');
  await s.page().locator('a h2').evaluate(h=>h.textContent='立即购买');
  s.send(decision);
  const reply=await s.next();
  assert.equal(reply.result?.status,'cua_target_changed');
  assert.equal(s.seen.length,2);
});

test('卡片重绘后绕开被遮挡的图片，直接点击同一商品可见标题，接受合法详情路径',{timeout:13000},async t=>{
  const s=await screened(t,studyCard);
  const alias=item.replace('.htm?','.html?');
  await s.page().locator('a').evaluate((a,href)=>{
    const copy=a.cloneNode(true);
    copy.href=href;
    copy.style.position='relative';
    copy.querySelector('h2').outerHTML='<span style="display:block;height:26px">精密联轴器</span>';
    copy.insertAdjacentHTML('beforeend','<div style="position:absolute;top:0;left:0;width:170px;height:118px;background:white">遮罩</div>');
    a.replaceWith(copy);
  },alias);
  s.send({...study,url:item});
  const decision=await click(s,'product');
  assert.ok(decision.y<35,'the title, not the covered picture, was cropped');
  s.send(decision);
  await readDetail(s);
  assert.equal(s.seen[2],alias);
});

test('工程选型排除同编号的操作地址、歧义编号和非详情链接',{timeout:10000},async t=>{
  const fake=[item+'&action=buy',item+'&id=7124',item.replace('item.htm','checkout.htm'),
    item.replace('item.htm','cart.htm')].map(url=>'<a href="'+url+'">错误操作</a>').join('');
  const s=await screened(t,fake+studyCard);
  s.send({...study,url:item});
  s.send(await click(s,'product'));
  await readDetail(s);
  assert.equal(s.seen[2],item+'&spm=test');
});

async function productHelp(t,redirectOnce=false,options={}) {
  const s=await screened(t,studyCard+'<div style="position:fixed;inset:0;background:white"></div>',{redirectOnce,...options});
  s.send({...study,url:item,...(options.settings?{visualWait:true}:{}),...(options.reviewOptions?{visualSKU:true}:{})});
  for (const attempt of [1,2,3]) assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_handoff'});
  const help=s.page();
  assert.equal(await help.locator('strong').innerText(),'精密联轴器');
  assert.equal(await help.locator('#go').innerText(),'打开这件商品并继续');
  assert.ok(!(await help.locator('body').innerText()).includes('https://'));
  await help.locator('#go').evaluate(el=>el.click());
  assert.ok(!await help.evaluate(()=>document.body.dataset.choice));
  assert.equal(s.seen.length,2);
  return {s,help};
}
test('商品卡片受阻时只凭用户确认打开原商品，无需复制或再搜索',{timeout:16000},async t=>{
  const {s,help}=await productHelp(t);
  await help.locator('#go').click();
  await readDetail(s);
  assert.deepEqual(s.seen.slice(2),[item]);
});

test('确认打开原候选后恢复该商品的选款，始终不重新提交检索',{timeout:19000},async t=>{
  const {s,help}=await productHelp(t,false,{reviewOptions:true,product:studyPage});
  assert.match(await help.locator('#note').innerText(),/选择可见款式/);
  await help.locator('#go').click();
  assert.deepEqual(await s.next(),{event:'confirmed_product',platform:'Taobao',url:item});
  const offer=await s.next();
  assert.equal(offer.stage,'variant');
  assert.equal(offer.url,item);
  s.send({event:'study',index:1});
  const result=await s.next();
  assert.equal(result.stage,'detail');
  assert.equal(result.sku.status,'confirmed');
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.deepEqual(s.seen.slice(2),[item]);
});

test('手动确认商品后等待首个响应，仍只打开一次',{timeout:16000},async t=>{
  const {s,help}=await productHelp(t,false,{settings:{commitWaitMs:550},waitForRoute:async url=>{
    if (url===item) await new Promise(resolve=>setTimeout(resolve,1100));
  }});
  await help.locator('#go').click();
  assert.equal((await s.next()).stage,'waiting_product');
  assert.equal((await s.next()).reason,'page_interrupted');
  assert.ok(!help.isClosed() && !s.page().isClosed());
  await readDetail(s);
  assert.deepEqual(s.seen.slice(2),[item]);
});

for (const mode of ['same','popup']) test('搜索及有链接商品的首响应慢时保留已发请求 '+mode,
  {timeout:19000},async t=>{
  const first={...study,visualWait:true};
  const popup=html=>mode==='popup'?html.replace('<form ','<form target="_blank" ').replace('<a ','<a target="_blank" '):html;
  const s=await session(t,{first,homepage:popup(form),results:popup(studyCard),
    settings:{commitWaitMs:600,listingWaitMs:1000},waitForRoute:async url=>{
      if (url!==home) await new Promise(resolve=>setTimeout(resolve,mode==='popup'?2100:1050));
    }});
  const waiting=async stage=>{
    assert.deepEqual(await s.next(),{event:'progress',stage,platform:'Taobao'});
    if (mode==='popup') assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'page_interrupted'});
  };
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  await waiting('waiting_listings');
  assert.equal((await s.next()).stage,'screen');
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  s.send({...first,url:item});
  s.send(await click(s,'product'));
  await waiting('waiting_product');
  await readDetail(s,()=>{
    assert.equal(s.seen.filter(url=>url.startsWith('https://s.taobao.com/search?')).length,1);
    assert.deepEqual(s.seen.slice(2),[item+'&spm=test']);
  });
  // After accepting the detail, the same-tab path uses browser history to
  // restore the original listing so that the next card can be inspected.
  assert.deepEqual(s.seen.slice(3),mode==='same'?[s.seen[1]]:[]);
});
test('手动打开后跳转到其他商品，会回到确认页并允许重新打开原商品',{timeout:19000},async t=>{
  const {s,help}=await productHelp(t,true);
  await help.locator('#go').click();
  await help.getByText(/未能确认打开的是这件商品/).waitFor({timeout:4500});
  assert.equal(help.isClosed(),false);
  await help.locator('#go').click();
  await readDetail(s);
  assert.deepEqual(s.seen.slice(2),[item,'https://item.taobao.com/item.htm?id=9812',item]);
});
test('普通点击误跳其他商品时显示重选提示，稍后再查不会打开该候选',{timeout:13500},async t=>{
  const s=await screened(t,studyCard,{redirectOnce:true});
  s.send({...study,url:item});
  s.send(await click(s,'product'));
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'page_interrupted'});
  const help=s.page();
  assert.match(await help.locator('#reason').innerText(),/未能确认原商品/);
  await help.locator('#skip').click();
  const {result}=await s.next();
  assert.equal(result.status,'cua_target_changed');
  assert.deepEqual(result.candidates,[]);
  assert.deepEqual(s.seen.slice(2),[item+'&spm=test','https://item.taobao.com/item.htm?id=9812']);
});

function imageOnlyCard({id='7123',mode='normal',extra=''}={}) {
  const destination=mode==='wrong'?'https://item.taobao.com/item.htm?id=9812':item+'&spm=isolated';
  const tag='<article role="link" class="product-card" data-item-id="'+id+'" '+extra+'>'+
    '<img width="160" height="118" src="https://img.alicdn.com/detail.svg"><h2>原卡片精密联轴器</h2></article>';
  return tag+'<script>document.querySelector("article").addEventListener("click",e=>{if(e.isTrusted && e.target.matches("img")){'+
    (mode==='popup'?'window.open("'+destination+'","_blank")':'location.href="'+destination+'"')+'}})</script>';
}
async function screenOnly(t,results,settings) {
  const s=await session(t,{first:study,results,settings});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  return s;
}
const listingProgress={event:'progress',platform:'Taobao',stage:'waiting_listings'};
const listingTimeout={event:'gate',platform:'Taobao',reason:'listing_timeout'};
function singleSearch(s) {
  assert.equal(s.seen.length,2,'waiting must not reload or submit a second query');
  assert.equal(s.seen[0],home);
  const url=new URL(s.seen[1]);
  assert.equal(url.searchParams.get('q'),query.query);
  assert.equal(url.searchParams.get('events'),'FIS');
}
async function acceptListing(s) {
  const event=await s.next();
  assert.equal(event.stage,'screen',event.reason || event.result?.status);
  assert.deepEqual(event.cards,[{url:item,title:'联轴器'}]);
  s.send(ack);
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.deepEqual(result.candidates.map(c=>c.url),[item]);
  singleSearch(s);
}
function mountLater(initial,html,delay) {
  return '<main>'+initial+'</main><script>setTimeout(()=>{document.querySelector("main").innerHTML='+
    JSON.stringify(html).replaceAll('<','\\u003c')+'},'+delay+')</script>';
}

const seeing={...study,visualWait:true};
const observing={observeMs:900,listingWaitMs:3000};
const productProgress={event:'progress',platform:'Taobao',stage:'waiting_product'};
const pageInterrupted={event:'gate',platform:'Taobao',reason:'page_interrupted'};
const homeProgress={event:'progress',platform:'Taobao',stage:'waiting_home'};
const homeSearch={...query,visualWait:true};
async function assertSearchResumed(s) {
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  singleSearch(s);
}
test('首页首个响应迟到时保留原请求，验证交还用户后只提交一次',{timeout:10000},async t=>{
  const s=await session(t,{first:homeSearch,firstDelayMs:950,settings:{commitWaitMs:400},
    homepage:'<p id="verify">请完成安全验证</p>'+form});
  assert.deepEqual(await s.next(),homeProgress);
  assert.deepEqual(await s.next(),pageInterrupted);
  assert.equal(s.page().isClosed(),false);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  assert.deepEqual(s.seen,[home]);
  await s.page().evaluate(()=>document.querySelector('#verify').remove());
  await assertSearchResumed(s);
});

test('详情首个响应迟到时只报一次进度，原页观察商品标题直到完成',{timeout:10000},async t=>{
  const s=await session(t,{first:{...homeSearch,url:item},firstDelayMs:950,settings:{...observing,commitWaitMs:400},
    product:'<main><h1>正在加载商品详情</h1></main>'});
  assert.deepEqual(await s.next(),productProgress);
  assert.deepEqual(await s.next(),pageInterrupted);
  await waitObservation(s,'detail_wait');
  s.send({event:'observation',state:'loading'});
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,detail);
  const result=(await s.next()).result;
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].url,item);
  assert.deepEqual(s.seen,[item]);
});

test('首个请求明确断网时直接报告失败，不伪造等待或重新请求',{timeout:6000},async t=>{
  const s=await session(t,{first:{...homeSearch,url:item},product:null});
  assert.equal((await s.next()).result.status,'network_unavailable');
  assert.deepEqual(s.seen,[item]);
});

test('首个响应未到，交还后关闭原页即停止，不自动打开替代页',{timeout:6000},async t=>{
  const s=await session(t,{first:{...homeSearch,url:item},firstDelayMs:1300,settings:{commitWaitMs:400}});
  assert.deepEqual(await s.next(),productProgress);
  assert.deepEqual(await s.next(),pageInterrupted);
  await s.page().close();
  assert.equal((await s.next()).result.status,'page_interrupted');
  assert.deepEqual(s.seen,[item]);
});

test('首页等待控件挂载，加载超过旧时限后只定位、输入、提交一次',{timeout:15000},async t=>{
  const homepage=form+'<style id="hide">form{display:none}</style><p id="loading">正在加载...</p>';
  const s=await session(t,{homepage,first:homeSearch,settings:{observeMs:3500,listingWaitMs:7500}});
  assert.deepEqual(await s.next(),homeProgress);
  const original=s.page();
  await waitObservation(s,'home_wait');
  s.send({event:'observation',state:'loading'});
  await original.waitForTimeout(2300);
  await original.evaluate(()=>{document.getElementById('hide').remove();document.getElementById('loading').remove();});
  assert.equal(s.page(),original);
  await assertSearchResumed(s);
});

test('第三次查询首页被遮挡后继续原任务，每个词只提交一次',{timeout:18000},async t=>{
  const homepage=n=>n<3?form:form+'<div id="loading" style="position:fixed;inset:0;z-index:2">正在加载</div>';
  const s=await session(t,{homepage,first:homeSearch,settings:{observeMs:1200,listingWaitMs:4500}});
  for (let i=0;i<3;i++) {
    const q=i?query.query+' '+i:query.query;
    if (i) s.send({...homeSearch,query:q});
    if (i===2) {
      assert.deepEqual(await s.next(),homeProgress);
      const page=s.page();
      await waitObservation(s,'home_wait');
      await page.locator('#loading').evaluate(el=>el.remove());
      s.send({event:'observation',state:'obscured'});
      assert.equal(s.page(),page);
    }
    s.send(await click(s,'focus'));
    s.send(await click(s,'submit'));
    assert.equal((await s.next()).result.status,'results_observed');
    assert.equal(s.seen.length,2*i+2);
    assert.equal(s.seen[2*i],home);
    const url=new URL(s.seen[2*i+1]);
    assert.equal(url.searchParams.get('q'),q);
    assert.equal(url.searchParams.get('events'),'FIS');
  }
});

test('首页等待时用户在原标签刷新，重取空白控件且不重复提交',{timeout:11000},async t=>{
  const homepage=n=>n===1?form+'<div style="position:fixed;inset:0;z-index:2">正在加载</div>':form;
  const s=await session(t,{homepage,first:homeSearch,settings:observing});
  assert.deepEqual(await s.next(),homeProgress);
  const page=s.page();
  await waitObservation(s,'home_wait');
  await page.reload();
  s.send({event:'observation',state:'loading'});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.page(),page);
  assert.equal(s.seen[0],home);
  singleSearch({seen:s.seen.slice(1)});
});

test('首页等待时刷新后出现非空输入，不能自动覆盖',{timeout:11000},async t=>{
  const homepage=n=>n===1?form+'<div style="position:fixed;inset:0;z-index:2">正在加载</div>':
    form.replace('name="q"','name="q" value="其他搜索词"');
  const s=await session(t,{homepage,first:homeSearch,settings:observing});
  assert.deepEqual(await s.next(),homeProgress);
  await waitObservation(s,'home_wait');
  await s.page().reload();
  s.send({event:'observation',state:'loading'});
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[home,home]);
});

test('首页搜索框局部遮挡不消耗点击重试，用户移除后自动恢复',{timeout:11000},async t=>{
  const homepage=form+'<div id="promo" style="position:fixed;left:125px;top:113px;width:410px;height:38px;z-index:2" '+
    'onclick="window.promoClicked=true">点击购买</div>';
  const s=await session(t,{homepage,first:homeSearch,settings:observing});
  assert.deepEqual(await s.next(),homeProgress);
  const original=s.page();
  await waitObservation(s,'home_wait');
  s.send({event:'observation',state:'obscured'});
  assert.deepEqual(await s.next(),pageInterrupted);
  assert.equal(s.page(),original);
  assert.equal(await original.locator('#q').inputValue(),'');
  assert.equal(await original.evaluate(()=>!!window.promoClicked),false);
  await original.locator('#promo').evaluate(el=>el.remove());
  await assertSearchResumed(s);
});

test('首页提交前出现遮挡，原搜索词只输入一次且不会重复定位焦点',{timeout:11000},async t=>{
  const homepage=form+'<script>document.getElementById("q").addEventListener("input",()=>document.body.insertAdjacentHTML('+
    '"beforeend",\'<div id="curtain" style="position:fixed;inset:0;background:white;z-index:2"></div>\'))</script>';
  const s=await session(t,{homepage,first:homeSearch,settings:observing});
  s.send(await click(s,'focus'));
  assert.deepEqual(await s.next(),homeProgress);
  await waitObservation(s,'home_wait');
  assert.equal(await s.page().locator('#q').inputValue(),query.query);
  await s.page().locator('#curtain').evaluate(el=>el.remove());
  s.send({event:'observation',state:'obscured'});
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  singleSearch(s);
});

test('首页等待搜索按钮挂载时用户已编辑，绝不把输入视为原有推荐词',{timeout:9500},async t=>{
  const s=await session(t,{homepage:form+'<style>button{display:none}</style>',first:homeSearch,settings:observing});
  assert.deepEqual(await s.next(),homeProgress);
  await s.page().locator('#q').fill('手动选择的词');
  const out=await s.next();
  assert.equal(out.result?.status,'cua_target_changed',out.reason || out.stage);
  assert.deepEqual(s.seen,[home]);
});

test('首页识别等待时出现验证则只交还原页，恢复后才定位输入框',{timeout:11000},async t=>{
  const homepage=form+'<div id="loading" style="position:fixed;inset:0;background:white;z-index:1">正在加载</div>';
  const s=await session(t,{homepage,first:homeSearch,settings:observing});
  assert.deepEqual(await s.next(),homeProgress);
  await waitObservation(s,'home_wait');
  await s.page().locator('#loading').evaluate(el=>el.textContent='请完成安全验证');
  s.send({event:'observation',state:'failed'});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  assert.equal(await s.page().locator('#q').inputValue(),'');
  await s.page().locator('#loading').evaluate(el=>el.remove());
  await assertSearchResumed(s);
});

test('首页同时显示搜索框和加载失败时不点击，用户恢复后继续原页',{timeout:11000},async t=>{
  const s=await session(t,{homepage:form+'<p id="error">页面加载失败</p>',first:homeSearch,settings:observing});
  assert.deepEqual(await s.next(),homeProgress);
  await waitObservation(s,'home_wait');
  s.send({event:'observation',state:'failed'});
  assert.deepEqual(await s.next(),pageInterrupted);
  assert.equal(await s.page().locator('input[name=events]').inputValue(),'');
  assert.deepEqual(s.seen,[home]);
  await s.page().locator('#error').evaluate(el=>el.remove());
  await assertSearchResumed(s);
});

test('首页定位模型返回时按钮临时被挡，原页重定位只补做提交',{timeout:13000},async t=>{
  const s=await session(t,{first:homeSearch,settings:{observeMs:1300,listingWaitMs:4500}});
  s.send(await click(s,'focus'));
  const proposal=await click(s,'submit');
  const original=s.page();
  await original.evaluate(()=>document.body.insertAdjacentHTML('beforeend',
    '<div id="shade" style="position:fixed;inset:0;z-index:2">加载中</div>'));
  s.send(proposal);
  assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:1});
  assert.deepEqual(await s.next(),homeProgress);
  await waitObservation(s,'home_wait');
  assert.equal(await original.locator('input[name=events]').inputValue(),'FI');
  await original.locator('#shade').evaluate(el=>el.remove());
  s.send({event:'observation',state:'loading'});
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  singleSearch(s);
});

test('首页重复栏优先选择可点击的原搜索表单，屏幕外副本不触发交还',{timeout:9000},async t=>{
  const homepage=form.replace('<header>','<form style="top:-500px"><input name="q"><button>搜索</button></form><header>')
    .replace("['button','click'","['#J_TSearchForm button','click'");
  const s=await session(t,{homepage,first:homeSearch,settings:observing});
  await assertSearchResumed(s);
});
async function delayedSearch(t,results,settings=observing,first=seeing) {
  const s=await session(t,{first,results,settings});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  return s;
}
async function waitObservation(s,stage) {
  const frame=await s.next();
  assert.deepEqual(Object.keys(frame).sort(),['event','height','platform','png','stage','width']);
  assert.equal(frame.event,'observe');
  assert.equal(frame.stage,stage);
  const png=Buffer.from(frame.png,'base64');
  assert.equal(png.readUInt32BE(16),frame.width);
  assert.equal(png.readUInt32BE(20),frame.height);
  assert.ok(frame.width<=768 && frame.height<=440);
  return frame;
}
test('视觉加载观察不提交搜索，出现真实结果时忽略旧帧和模型的空结果猜测',{timeout:11000},async t=>{
  const s=await delayedSearch(t,'<header>我的账户</header><main><a href="'+item+'">加载中…</a><p>正在加载...</p></main>');
  assert.deepEqual(await s.next(),listingProgress);
  await waitObservation(s,'list_wait');
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,listing);
  s.send({event:'observation',state:'empty'});
  await acceptListing(s);
});

test('无文案的旋转加载环也交给视觉判断，识别后等待同一页返回',{timeout:11000},async t=>{
  const s=await delayedSearch(t,'<style>@keyframes r{to{transform:rotate(360deg)}}</style>'+
    '<main><i style="display:block;margin:100px auto;width:38px;height:38px;border-radius:50%;'+
    'border:5px solid #aaa;border-left-color:black;animation:r 1s linear infinite"></i></main>');
  assert.deepEqual(await s.next(),listingProgress);
  await waitObservation(s,'list_wait');
  s.send({event:'observation',state:'loading'});
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,listing);
  await acceptListing(s);
  assert.equal(s.seen.filter(url=>url.startsWith('https://s.taobao.com/search?')).length,1);
});

test('遮挡已到达的卡片时保留原页，移除弹层后自动继续，无广告或交易点击',{timeout:11000},async t=>{
  const s=await delayedSearch(t,listing+
    '<div role="dialog" style="position:fixed;inset:15%;background:white"><input value="private">'+
    '<button onclick="window.clicked=true">立即抢购</button></div>');
  assert.deepEqual(await s.next(),listingProgress);
  const frame=await waitObservation(s,'list_wait');
  s.send({event:'observation',state:'obscured'});
  assert.deepEqual(await s.next(),pageInterrupted);
  assert.equal(s.page().isClosed(),false);
  assert.equal(await s.page().evaluate(()=>document.querySelector("input").value),'private');
  assert.equal(await s.page().evaluate(()=>!!window.clicked),false);
  assert.ok(frame.png.length);
  await s.page().locator('[role=dialog]').evaluate(el=>el.remove());
  await acceptListing(s);
});

test('页面明确加载失败时只交还原页，用户修复后普通检索可继续',{timeout:11000},async t=>{
  const s=await delayedSearch(t,'<main><p>加载失败</p></main>',observing,{...query,visualWait:true});
  assert.deepEqual(await s.next(),listingProgress);
  await waitObservation(s,'list_wait');
  s.send({event:'observation',state:'failed'});
  assert.deepEqual(await s.next(),pageInterrupted);
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,listing);
  assert.equal((await s.next()).result.status,'results_observed');
  singleSearch(s);
});

test('等待期间出现验证时优先交还验证，不根据上一帧刷新或退出',{timeout:11000},async t=>{
  const s=await delayedSearch(t,'<main><p>加载失败</p></main>');
  assert.deepEqual(await s.next(),listingProgress);
  await waitObservation(s,'list_wait');
  await s.page().evaluate(()=>document.querySelector('main').innerHTML='<p>请完成安全验证</p><p>加载失败</p>');
  s.send({event:'observation',state:'failed'});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,listing);
  await acceptListing(s);
});

test('商品明确失效时只报告当前详情未确认，不请求用户重新登录',{timeout:9000},async t=>{
  const s=await session(t,{first:{...query,url:item,visualWait:true},product:'<h1>商品已下架</h1>'});
  assert.deepEqual(await s.next(),productProgress);
  await waitObservation(s,'detail_wait');
  s.send({event:'observation',state:'empty'});
  const event=await s.next();
  assert.equal(event.result?.status,'product_page_unconfirmed');
  assert.deepEqual(event.result.candidates,[]);
  assert.deepEqual(s.seen,[item]);
});

test('临时下架文字出现 2.6 秒后恢复同一商品，不能提前关闭原页',{timeout:9000},async t=>{
  const s=await session(t,{first:{...homeSearch,url:item},product:mountLater('<h1>商品已下架</h1>',detail,2600)});
  assert.deepEqual(await s.next(),productProgress);
  const result=(await s.next()).result;
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].title,'联轴器详情');
  assert.deepEqual(s.seen,[item]);
});

test('识别下架文字期间出现登录页则丢弃旧帧，原商品恢复后继续',{timeout:9000},async t=>{
  const s=await session(t,{first:{...homeSearch,url:item},product:'<h1>商品已下架</h1>',settings:observing});
  assert.deepEqual(await s.next(),productProgress);
  await waitObservation(s,'detail_wait');
  await s.page().evaluate(()=>document.body.innerHTML='<p>请登录后查看</p>');
  s.send({event:'observation',state:'empty'});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'sign_in_requested'});
  await s.page().evaluate(html=>document.body.innerHTML=html,detail);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.deepEqual(s.seen,[item]);
});

test('商品标题仍是加载占位时等待实际名称，模型耗时不算页面超时',{timeout:13000},async t=>{
  const s=await session(t,{first:{...query,url:item,visualWait:true},
    product:'<main><h1>正在加载商品详情</h1></main>',settings:observing});
  assert.deepEqual(await s.next(),productProgress);
  await waitObservation(s,'detail_wait');
  await s.page().waitForTimeout(3150);
  s.send({event:'observation',state:'loading'});
  await s.page().waitForTimeout(450);
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,detail);
  const result=(await s.next()).result;
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].title,'联轴器详情');
  assert.deepEqual(s.seen,[item]);
});

test('真实无结果要求稳定的可见提示，隐藏文本和过渡零结果均不提前退出',{timeout:12000},async t=>{
  const s=await delayedSearch(t,mountLater('<span hidden>暂无搜索结果</span><p>暂无搜索结果</p>',listing,2600),
    {observeMs:3300,listingWaitMs:5000});
  assert.deepEqual(await s.next(),listingProgress);
  await acceptListing(s);
  s.send(seeing);
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  await s.page().waitForTimeout(450);
  await s.page().evaluate(()=>document.body.innerHTML='<p>暂无搜索结果</p>');
  assert.deepEqual(await s.next(),listingProgress);
  await waitObservation(s,'list_wait');
  s.send({event:'observation',state:'empty'});
  const out=await s.next();
  assert.equal(out.result?.status,'no_results');
});

test('视觉仍判加载时，暂时空结果超过稳定窗口也不关页或再次搜索',{timeout:11000},async t=>{
  const s=await delayedSearch(t,'<p>暂无搜索结果</p>',{observeMs:900,listingWaitMs:4500});
  assert.deepEqual(await s.next(),listingProgress);
  for (let i=0;i<2;i++) {
    await waitObservation(s,'list_wait');
    s.send({event:'observation',state:'loading'});
  }
  await s.page().waitForTimeout(2200);
  await s.page().evaluate(html=>document.body.innerHTML=html,listing);
  await acceptListing(s);
});

test('加载延长等待后仅观察两次，保持原标签并接收后来的卡片',{timeout:13000},async t=>{
  const s=await delayedSearch(t,'<main><div aria-busy="true" style="height:90px">正在加载</div></main>',
    {observeMs:900,listingWaitMs:2800});
  assert.deepEqual(await s.next(),listingProgress);
  const before=await waitObservation(s,'list_wait');
  assert.equal(before.stage,'list_wait');
  s.send({event:'observation',state:'loading'});
  await waitObservation(s,'list_wait');
  s.send({event:'observation',state:'loading'});
  assert.deepEqual(await s.next(),listingTimeout);
  assert.ok(await s.page().evaluate(()=>performance.now()>4500));
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,listing);
  await acceptListing(s);
});

test('脱敏只保留公开状态区域，输入、账户和广告内容的变化不进入观察帧',{timeout:11000},async t=>{
  const s=await delayedSearch(t,
    '<section id="cover" role="dialog" style="position:fixed;inset:20%;background:olive">'+
    '<div id="personal" style="color:red;background:orange">私密文字111</div>'+
    '<input value="private"><img width=45 height=45 src="https://img.alicdn.com/detail.svg"></section>');
  assert.deepEqual(await s.next(),listingProgress);
  const first=await waitObservation(s,'list_wait');
  await s.page().evaluate(()=>{
    document.getElementById('personal').textContent='不同私人数据';
    document.querySelector('input').value='second';
    document.querySelector('img').style.filter='invert(100%)';
  });
  s.send({event:'observation',state:'unknown'});
  const second=await waitObservation(s,'list_wait');
  assert.equal(first.png,second.png);
  await s.page().evaluate(html=>document.body.innerHTML=html,listing);
  s.send({event:'observation',state:'obscured'});
  await acceptListing(s);
});

test('无链接卡片在等待商品标题时保留真实落地页，不需要再打开一次',{timeout:12000},async t=>{
  const s=await session(t,{first:seeing,settings:observing,results:imageOnlyCard(),product:'<main><p>加载中</p></main>'});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.deepEqual(await s.next(),listingProgress);
  assert.equal((await s.next()).stage,'screen');
  s.send({event:'study',index:0});
  assert.equal((await s.next()).stage,'product');
  s.send({event:'action',action:'click',x:80,y:59});
  assert.deepEqual(await s.next(),productProgress);
  await waitObservation(s,'detail_wait');
  await s.page().evaluate(html=>document.querySelector('main').innerHTML=html,detail);
  s.send({event:'observation',state:'loading'});
  const result=(await s.next()).result;
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].url,item);
  s.send({...seeing,url:item});
  await readDetail(s);
  assert.deepEqual(s.seen.slice(2),[item+'&spm=isolated']);
});

for (const [kind,initial,delay] of [
  ['空白','',2800],['骨架屏','<div aria-busy="true"><div class="item-skeleton"></div></div>',7100],
]) test('淘宝'+kind+'等到 '+delay+' ms 后才出现真实卡片，只提示一次且不重发搜索',{timeout:16500},async t=>{
  const s=await screenOnly(t,mountLater(initial,listing,delay));
  assert.deepEqual(await s.next(),listingProgress);
  assert.ok(await s.page().evaluate(()=>performance.now()>=1950),'wait before notifying');
  await acceptListing(s);
});

test('淘宝已显示商品时直接进入初筛，不等待超时或显示等待提示',{timeout:8500},async t=>{
  const s=await screenOnly(t,listing);
  await acceptListing(s);
  assert.ok(await s.page().evaluate(()=>performance.now()<3000),'do not wait out the listing window');
});

test('淘宝无链接图卡延迟出现后只初筛一次，模型放弃时明确结束',{timeout:11000},async t=>{
  const s=await screenOnly(t,mountLater('',imageOnlyCard().split('<script>')[0],2900));
  assert.deepEqual(await s.next(),listingProgress);
  const event=await s.next();
  assert.equal(event.stage,'screen');
  assert.deepEqual(event.cards,[{card:'7123',title:'原卡片精密联轴器'}]);
  assert.equal(event.images.length,1);
  s.send(ack);
  const outcome=await s.next();
  assert.equal(outcome.event,'result','a declined card must not trigger another screen or wait');
  assert.equal(outcome.result.status,'no_extractable_listing');
  assert.deepEqual(outcome.result.candidates,[]);
  singleSearch(s);
});

test('淘宝明确显示没有搜索结果时直接结束，不触发空白页等待',{timeout:9000},async t=>{
  const s=await screenOnly(t,'<p>暂无搜索结果</p>');
  const outcome=await s.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'no_results');
  assert.deepEqual(outcome.result.candidates,[]);
  singleSearch(s);
});

test('淘宝等待中出现验证时优先交还原页，解除后重新计时且不重复提示',{timeout:13500},async t=>{
  const s=await screenOnly(t,'<main></main>',{listingWaitMs:3100});
  assert.deepEqual(await s.next(),listingProgress);
  const page=s.page();
  await page.evaluate(()=>document.querySelector('main').innerHTML='<p>请完成安全验证</p><p>暂无搜索结果</p>');
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  await page.waitForTimeout(1450);
  await page.evaluate(html=>{
    const main=document.querySelector('main');
    main.textContent='';
    setTimeout(()=>main.innerHTML=html,1150);
  },listing);
  await acceptListing(s);
  assert.equal(s.page(),page);
});

test('淘宝等待超时后保留原页，迟到的卡片仍能完成初筛',{timeout:11500},async t=>{
  const s=await screenOnly(t,'<main></main>',{listingWaitMs:2300});
  assert.deepEqual(await s.next(),listingProgress);
  const page=s.page();
  assert.deepEqual(await s.next(),listingTimeout);
  assert.equal(s.page(),page);
  assert.equal(page.isClosed(),false);
  assert.ok(page.bringToFront.mock.callCount()>0);
  await page.evaluate(html=>document.querySelector('main').innerHTML=html,listing);
  await acceptListing(s);
  assert.equal(s.page(),page);
});

async function inspectImageOnly(t,settings={}) {
  const s=await screenOnly(t,imageOnlyCard(settings));
  const screen=await s.next();
  assert.equal(screen.stage,'screen',JSON.stringify(screen.result));
  assert.deepEqual(screen.cards,[{card:'7123',title:'原卡片精密联轴器'}]);
  assert.equal(screen.images.length,1);
  assert.equal(screen.images[0].index,0);
  assert.deepEqual(s.seen.slice(2),[]);
  return s;
}

for (const mode of ['normal','popup']) test('无链接卡片只点击原图，核对落地商品后复用'+(mode==='normal'?'原页':'新标签')+'读取详情',{timeout:14000},async t=>{
  const s=await inspectImageOnly(t,{mode});
  s.send({event:'study',index:0});
  const frame=await s.next();
  assert.equal(frame.stage,'product');
  assert.deepEqual([frame.width,frame.height],[160,118]);
  s.send({event:'action',action:'click',x:80,y:59});
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.deepEqual(result.candidates,[{url:item,title:'原卡片精密联轴器',status:'search_result',selectedSkuVerified:false}]);
  assert.deepEqual(s.seen.slice(2),[item+'&spm=isolated']);
  s.send({...study,url:item});
  await readDetail(s);
  assert.deepEqual(s.seen.slice(2),[item+'&spm=isolated']);
});

test('无链接卡片未选中时不打开网页也不拼接商品链接',{timeout:9500},async t=>{
  const s=await inspectImageOnly(t);
  s.send(ack);
  const {result}=await s.next();
  assert.equal(result.status,'no_extractable_listing');
  assert.deepEqual(result.candidates,[]);
  assert.equal(s.seen.length,2);
});

test('无链接卡片的商品编号被更改后不会点击',{timeout:9500},async t=>{
  const s=await inspectImageOnly(t);
  s.send({event:'study',index:0});
  assert.equal((await s.next()).stage,'product');
  await s.page().locator('article').evaluate(el=>el.dataset.itemId='999');
  s.send({event:'action',action:'click',x:80,y:59});
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.equal(s.seen.length,2);
});

test('无链接卡片错误落地不能冒充原商品',{timeout:15500},async t=>{
  const s=await inspectImageOnly(t,{mode:'wrong'});
  s.send({event:'study',index:0});
  assert.equal((await s.next()).stage,'product');
  s.send({event:'action',action:'click',x:80,y:59});
  const {result}=await s.next();
  assert.equal(result.status,'no_extractable_listing');
  assert.deepEqual(result.candidates,[]);
  assert.deepEqual(s.seen.slice(2),['https://item.taobao.com/item.htm?id=9812']);
});

test('无链接卡片落地后的同址重载使旧主文档凭据失效，详情读取不重开页面',{timeout:13000},async t=>{
  const s=await inspectImageOnly(t);
  s.send({event:'study',index:0});
  assert.equal((await s.next()).stage,'product');
  s.send({event:'action',action:'click',x:80,y:59});
  assert.equal((await s.next()).result.status,'results_observed');
  await s.page().reload();
  const before=s.seen.length;
  s.send({...study,url:item});
  const {result}=await s.next();
  assert.equal(result.status,'cua_target_changed');
  assert.deepEqual(result.candidates,[]);
  assert.equal(s.seen.length,before);
});

test('无链接卡片视觉判断期间出现验证须等待，用户恢复后仅点击原图一次',{timeout:14500},async t=>{
  const s=await inspectImageOnly(t);
  s.send({event:'study',index:0});
  assert.equal((await s.next()).stage,'product');
  const p=s.page();
  await p.evaluate(()=>document.body.insertAdjacentHTML('beforeend','<p id="gate">请完成安全验证</p>'));
  s.send({event:'action',action:'click',x:80,y:59});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  assert.equal(s.seen.length,2);
  await p.locator('#gate').evaluate(el=>el.remove());
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.seen.length,3);
});

test('无链接降级拒绝重复编号、交易控件、脚本和无语义区域',{timeout:9500},async t=>{
  const results=imageOnlyCard()+imageOnlyCard()+imageOnlyCard({id:'319',extra:'data-action="checkout"'})+
    imageOnlyCard({id:'317',extra:'onclick="alert(1)"'})+imageOnlyCard({id:'55'}).replace('role="link"','');
  const s=await screenOnly(t,results,{listingWaitMs:2300});
  assert.deepEqual(await s.next(),listingProgress);
  assert.deepEqual(await s.next(),listingTimeout);
  assert.equal(s.page().isClosed(),false);
  await s.page().close();
  const {result}=await s.next();
  assert.equal(result.status,'listing_timeout');
  assert.deepEqual(result.candidates,[]);
  singleSearch(s);
});

test('同时有真实链接时不会触发无链接卡片降级',{timeout:9000},async t=>{
  const s=await screenOnly(t,imageOnlyCard({id:'923'})+listing);
  const screen=await s.next();
  assert.deepEqual(screen.cards,[{url:item,title:'联轴器'}]);
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.seen.length,2);
});

test('工程选型在原结果页初筛并点击商品，切换可确认款式后读取参数和详情长图',{timeout:17000},async t=>{
  const s=await session(t,{first:study,results:studyCard,product:studyPage});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  const screen=await s.next();
  assert.equal(screen.stage,'screen');
  assert.deepEqual(screen.cards,[{url:item,title:'精密联轴器'}]);
  assert.deepEqual(screen.images.map(({index,width,height})=>({index,width,height})),[{index:0,width:160,height:118}]);
  assert.ok(!JSON.stringify(screen).includes('13812345678'));
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  s.send({...study,url:item});
  s.send(await click(s,'product'));
  const variant=await s.next();
  assert.deepEqual(variant,{event:'study',platform:'Taobao',stage:'variant',url:item,title:'联轴器详情',options:['2mm','3mm']});
  s.send({event:'study',index:1});
  const event=await s.next();
  assert.equal(event.stage,'detail');
  assert.equal(event.selected,'3mm');
  assert.deepEqual(event.parameters,['孔径 3 mm']);
  assert.deepEqual(event.options,['2mm','3mm']);
  assert.ok(!JSON.stringify(event).includes('收货地址'));
  assert.ok(event.images.length>=2 && event.images.length<=4);
  for (const [i,image] of event.images.entries()) {
    assert.equal(image.index,i);
    assert.ok(image.width===350 && image.height<=900);
    assert.ok(Buffer.from(image.png,'base64').length<=1024*1024);
  }
  assert.ok(await s.page().evaluate(()=>window.scrollY>0));
  const colors=await s.page().evaluate(async images=>{
    const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');
    const colors=[];
    for (const {png} of images) {
      const img=new Image();
      img.src='data:image/png;base64,'+png;
      await img.decode();
      ctx.drawImage(img,0,0,10,10);
      colors.push([...ctx.getImageData(5,5,1,1).data].slice(0,3));
    }
    return colors;
  },event.images);
  assert.ok(colors.some(c=>c.join()==='0,128,0') && colors.some(c=>c.join()==='0,0,255'));
  s.send(ack);
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].selectedSkuVerified,false);
  assert.ok(!JSON.stringify(result).includes('png'));
  assert.equal(s.seen[2],item+'&spm=test');
  assert.ok(s.page().url().startsWith('https://s.taobao.com/search?'));
});

const panel=n=>'<img style="display:block" width="300" height="120" src="https://img.alicdn.com/size-'+n+'.svg">';
const inspectMore={event:'study',index:0};
const detailPanels=(tail='')=>'<h1>联轴器详情</h1><div id="skuOptions"><span class="skuItem selected" data-vid="21">短款</span>'+
  '<span class="skuItem" data-vid="22">长款</span></div>'+
  '<ul id="attributes"><li>材料 铝合金</li></ul><div id="description">'+[1,2,3,4].map(panel).join('')+tail+'</div>'+
  '<script>window.clicks=0;document.addEventListener("click",()=>window.clicks++)</script>';
async function firstPanels(t,tail) {
  const s=await session(t,{first:{...study,url:item},product:detailPanels(tail)});
  const variant=await s.next();
  assert.deepEqual(variant.options,['短款','长款']);
  s.send(ack);
  const event=await s.next();
  assert.equal(event.stage,'detail',event.result?.status);
  assert.equal(event.selected,'短款');
  assert.deepEqual(event.parameters,['材料 铝合金']);
  assert.deepEqual(event.images.map(i=>i.index),[0,1,2,3]);
  return {s,event};
}

test('首批四图后可续读一次，跳过重复图、链接和非商品区域，补查最多四张',{timeout:14000},async t=>{
  const tail=panel(4)+'<a href="/checkout">'+panel(81)+'</a>'+
    '<div class="account">'+panel(82)+'</div><aside>'+panel(83)+'</aside>'+
    '<div class="recommend">'+panel(84)+'</div>'+[5,6,7,8,9].map(panel).join('');
  const {s,event}=await firstPanels(t,tail);
  s.send(inspectMore);
  const more=await s.next();
  assert.deepEqual({...more,images:[]},{event:'study',platform:'Taobao',stage:'supplement',url:item,
    title:'联轴器详情',options:['短款','长款'],selected:'短款',parameters:[],images:[]});
  assert.deepEqual(more.images.map(i=>i.index),[0,1,2,3]);
  const all=event.images.concat(more.images);
  assert.equal(new Set(all.map(im=>im.png)).size,8);
  const colors=await s.page().evaluate(async images=>{
    const canvas=document.createElement('canvas'), ctx=canvas.getContext('2d'), ids=[];
    for (const {png} of images) {
      const img=new Image();
      img.src='data:image/png;base64,'+png;
      await img.decode();
      ctx.drawImage(img,0,0);
      ids.push(ctx.getImageData(100,60,1,1).data[0]);
    }
    return ids;
  },all);
  assert.deepEqual(colors,[1,2,3,4,5,6,7,8]);
  assert.equal(await s.page().evaluate(()=>window.clicks),0);
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.deepEqual(s.seen,[item]);
});

for (const [name,tail,reply] of [
  ['没有新图',panel(1)+panel(4),inspectMore],['主机未请求',panel(5),ack],
]) test('详情首批满四图，但'+name+'时直接结束',{timeout:11000},async t=>{
  const {s}=await firstPanels(t,tail);
  s.send(reply);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.deepEqual(s.seen,[item]);
});

test('首批详情图未满四张时拒绝补查请求',{timeout:9000},async t=>{
  const s=await session(t,{first:{...study,url:item},product:
    '<h1>联轴器详情</h1><div id="description">'+panel(1)+'</div>'});
  const event=await s.next();
  assert.equal(event.stage,'detail');
  assert.equal(event.images.length,1);
  s.send(inspectMore);
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[item]);
});

test('补查拍照时换款会丢弃整批新图，不提交给模型',{timeout:10000},async t=>{
  const {s}=await firstPanels(t,panel(5));
  await s.page().evaluate(()=>{
    const monitor=new MutationObserver(records=>{
      if (!records.some(r=>[...r.addedNodes].some(n=>n.tagName==='STYLE'))) return;
      monitor.disconnect();
      document.querySelector('.selected').dataset.vid='99';
    });
    monitor.observe(document.documentElement,{childList:true});
  });
  s.send(inspectMore);
  const outcome=await s.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[item]);
});

for (const mode of ['首批回复期间变款','补查回复期间同名换款','尝试第三批']) test('补查拒绝'+mode,{timeout:13000},async t=>{
  const {s}=await firstPanels(t,panel(5));
  if (mode==='首批回复期间变款') {
    await s.page().locator('.selected').evaluate(el=>el.classList.remove('selected'));
    s.send(inspectMore);
  } else {
    s.send(inspectMore);
    const extra=await s.next();
    assert.equal(extra.stage,'supplement');
    assert.deepEqual(extra.images.map(im=>im.index),[0]);
    if (mode==='补查回复期间同名换款') await s.page().locator('.selected').evaluate(el=>el.dataset.vid='27');
    s.send(mode==='尝试第三批'?inspectMore:ack);
  }
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[item]);
});

test('颜色分类面板仅识别独立选项，切换模式、客服、定制和交易入口都不参与选款',{timeout:10000},async t=>{
  const s=await session(t,{first:{...study,url:item},product:
    '<h1>联轴器详情</h1><div class="skuPanel"><div class="skuItem--123">颜色分类 切换大图模式'+
    '<span class="skuValue--aa" data-vid="5" aria-selected="true">标准款</span>'+
    '<span class="valueItem--bb" data-vid="6" aria-selected="false">加长款</span>'+
    '<span role="option">切换大图模式</span><span data-vid="8">联系客服</span>'+
    '<span class="propValue--cc">特殊定制</span><span class="valueItem">拍下订制</span>'+
    '<a href="/checkout"><span data-vid="9">限时款</span></a></div></div>'+
    '<script>document.querySelector(".valueItem--bb").addEventListener("click",e=>{'+
    'if(e.isTrusted){document.querySelector("[aria-selected=true]").setAttribute("aria-selected","false");'+
    'e.target.setAttribute("aria-selected","true");}});</script>'});
  const variant=await s.next();
  assert.equal(variant.stage,'variant');
  assert.deepEqual(variant.options,['标准款','加长款']);
  s.send({event:'study',index:1});
  const event=await s.next();
  assert.equal(event.stage,'detail');
  assert.equal(event.selected,'加长款');
  assert.deepEqual(event.options,['标准款','加长款']);
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.deepEqual(s.seen,[item]);
});

test('只有整组颜色分类和客服入口时不产生选款步骤或候选款式',{timeout:10000},async t=>{
  const s=await session(t,{first:{...study,url:item},product:
    '<h1>联轴器详情</h1><div class="skuPanel"><div class="skuItem">颜色分类 切换大图模式 短款 长款</div>'+
    '<span class="skuItem">客服定制</span></div>'});
  const event=await s.next();
  assert.equal(event.stage,'detail');
  assert.deepEqual(event.options,[]);
  assert.equal(event.selected,'');
  s.send(ack);
  assert.deepEqual((await s.next()).result.candidates[0].options,[]);
});

for (const mode of ['控件被改成购买按钮','给出越界下标','回复混入额外点击指令']) test('工程选型拒绝'+mode,{timeout:10000},async t=>{
  const s=await session(t,{first:{...study,url:item},product:studyPage});
  assert.equal((await s.next()).stage,'variant');
  const p=s.page();
  if (mode==='控件被改成购买按钮') await p.locator('#pick').evaluate(el=>{el.innerText='立即购买';});
  s.send({event:'study',index:mode==='给出越界下标'?99:1,...(mode==='回复混入额外点击指令'?{action:'click'}:{})});
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[item]);
});

test('工程选型不在登录弹层中点击，恢复原商品后才提供公开详情',{timeout:10000},async t=>{
  const s=await session(t,{first:{...study,url:item},product:studyPage});
  assert.equal((await s.next()).stage,'variant');
  const p=s.page();
  await p.evaluate(()=>document.body.insertAdjacentHTML('afterbegin','<div id="gate">扫码登录</div>'));
  s.send(ack);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'sign_in_requested'});
  await p.locator('#gate').evaluate(el=>el.remove());
  const event=await s.next();
  assert.equal(event.stage,'detail');
  assert.equal(event.selected,'2mm');
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
});

test('工程选型拒绝退回后台直搜',{timeout:9000},async t=>{
  const s=await session(t,{settings:{taobaoCua:false},first:study});
  assert.equal((await s.next()).result.status,'invalid_request');
  assert.deepEqual(s.seen,[]);
});

test('工程选型缺少安全选项时仍提供参数，不推断所选款式或读取推荐区',{timeout:9000},async t=>{
  const s=await session(t,{first:{...study,url:item},product:
    '<h1>精密转轴</h1><div class="skuItem">无来源的选项</div>'+
    '<div id="skuOptions"><span class="skuItem"><a href="/checkout">加购</a></span></div>'+
    '<table class="params"><tr><th>材质</th><td>合金</td></tr></table>'+
    '<aside><div id="description"><img src="https://img.alicdn.com/detail.svg"></div></aside>'});
  const evt=await s.next();
  assert.equal(evt.stage,'detail');
  assert.equal(evt.selected,'');
  assert.deepEqual(evt.images,[]);
  assert.deepEqual(evt.parameters,['材质 合金']);
  s.send(ack);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.deepEqual(s.seen,[item]);
});

test('淘宝扫码页不发截图，用户解除后仍通过视觉操作打开搜索结果新标签',{timeout:16000},async t=>{
  const homepage='<p id="login">扫码登录</p>'+form.replace('<form ','<form target="_blank" ');
  const s=await session(t,{homepage,settings:{cua:false}});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'sign_in_requested'});
  const page=s.page();
  assert.equal(page.isClosed(),false);
  assert.ok(page.bringToFront.mock.callCount());
  await page.locator('#login').evaluate(el=>el.remove());
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  assert.notEqual(s.page(),page);
  assert.equal(new URL(s.seen[1]).searchParams.get('q'),query.query);
});

for (const [name,results,resultsStatus,reason] of [
  ['访问频率提示','<p>访问过于频繁，请稍后再试</p>',200,'site_throttled'],
  ['无文案 HTTP 429','',429,'site_throttled'],
  ['长列表后的验证弹层','<p>'+('商品 '.repeat(800))+'</p><div role="dialog">操作过于频繁，请拖动下方滑块完成验证</div>',429,'site_challenge'],
  ['限流同时出现登录','<p>请求过于频繁，请扫码登录</p>',429,'sign_in_requested'],
]) test('淘宝'+name+'不再出图或发起下一行搜索',{timeout:14000},async t=>{
  const s=await session(t,{results:listing+results,resultsStatus});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason});
  await s.page().close();
  assert.equal((await s.next()).result.status,reason);
  s.send({...query,query:'备用导线'});
  assert.equal((await s.next()).result.status,reason);
  assert.equal(s.seen.length,2);
});

test('无链接卡片点击后原列表弹出限频提示，暂停且不重复访问商品',{timeout:13000},async t=>{
  const s=await inspectImageOnly(t);
  await s.page().evaluate(()=>document.addEventListener('click',e=>{
    e.preventDefault();
    e.stopImmediatePropagation();
    const dialog=document.createElement('dialog');
    dialog.textContent='操作过于频繁';
    document.body.appendChild(dialog);
    dialog.showModal();
  },{capture:true,once:true}));
  s.send({event:'study',index:0});
  assert.equal((await s.next()).stage,'product');
  s.send({event:'action',action:'click',x:80,y:59});
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_throttled'});
  await s.page().close();
  assert.equal((await s.next()).result.status,'site_throttled');
  assert.equal(s.seen.length,2);
});

test('淘宝提交后出现验证则保留当前标签，关页结束并保留受阻原因',{timeout:16000},async t=>{
  const s=await session(t,{results:'<p>请完成安全验证</p>'+listing});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  assert.equal(s.page().isClosed(),false);
  await s.page().close();
  const {result}=await s.next();
  assert.equal(result.status,'site_challenge');
  assert.deepEqual(result.candidates,[]);
  assert.equal(s.seen.length,2);
});

for (const [name,status,change] of [
  ['误点输入框','cua_target_changed',{x:50}],
  ['视觉判断停止','cua_stopped',{action:'stop',x:0,y:0}],
]) test('淘宝 CUA '+name+'不回退到网址直搜',{timeout:13000},async t=>{
  const s=await session(t);
  s.send(await click(s,'focus'));
  s.send({...await click(s,'submit'),...change});
  const {result}=await s.next();
  assert.equal(result.status,status);
  assert.deepEqual(result.candidates,[]);
  assert.deepEqual(s.seen,[home]);
});

test('只有淘宝显式关闭视觉模式时才直搜，即使京东保持 CUA',{timeout:12000},async t=>{
  const s=await session(t,{settings:{taobaoCua:false,cua:true}});
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.deepEqual(s.seen,['https://s.taobao.com/search?q='+encodeURIComponent(query.query)]);
});

test('首页搜索控件一开始被挡住也会重新定位，无需先有视觉回执',{timeout:11000},async t=>{
  const s=await session(t,{homepage:form+'<div id="promo" style="position:fixed;inset:0;z-index:1"></div>'});
  assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:1});
  await s.page().locator('#promo').evaluate(el=>el.remove());
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.seen.length,2);
  assert.equal(new URL(s.seen[1]).searchParams.get('q'),query.query);
});

const recapture={event:'action',action:'recapture',x:0,y:0};
function onFirstMask(script) {
  return form+`<script>
    const observer=new MutationObserver(entries=>{
      if(!entries.some(e=>[...e.addedNodes].some(n=>n.tagName==='STYLE' &&
          n.textContent.includes('visibility:hidden'))))return;
      observer.disconnect();
      ${script}
    });
    observer.observe(document.documentElement,{childList:true});
  </script>`;
}

test('跳过透明搜索栏副本，动态插入的相邻节点不会替代裁片原控件，拍完即清除标记',{timeout:12000},async t=>{
  const homepage=onFirstMask(`
    const next=document.querySelector('#J_TSearchForm');
    next.insertAdjacentHTML('beforebegin','<div id="private" style="position:fixed;top:113px;left:125px;background:magenta;width:500px;height:38px;z-index:10;pointer-events:none">私有区域</div>');
  `).replace('<header>','<form style="top:15px;opacity:0"><input name="q"><input type="submit" value="搜索"></form><header>');
  const s=await session(t,{homepage});
  const event=await s.next();
  assert.equal(event.stage,'focus',event.reason || event.result?.status);
  assert.equal(await s.page().locator('#private').count(),1);
  const stats=await s.page().evaluate(async png=>{
    const bitmap=await createImageBitmap(new Blob([Uint8Array.from(atob(png),c=>c.charCodeAt(0))],{type:'image/png'}));
    const canvas=new OffscreenCanvas(bitmap.width,bitmap.height), g=canvas.getContext('2d');
    g.drawImage(bitmap,0,0);
    const data=g.getImageData(0,0,bitmap.width,bitmap.height).data;
    let fill=0,privatePixels=0;
    for(let i=0;i<data.length;i+=4) {
      if(data[i]===241 && data[i+1]===247 && data[i+2]===252)fill++;
      if(data[i]===255 && data[i+1]===0 && data[i+2]===255)privatePixels++;
    }
    const leftover=[...document.querySelectorAll('*')].some(el=>el.getAttributeNames().some(a=>a.startsWith('data-zhizao-clip-')));
    return {fill,privatePixels,leftover};
  },event.png);
  assert.ok(stats.fill>10000,'the actual field must be visible');
  assert.equal(stats.privatePixels,0);
  assert.equal(stats.leftover,false);
  s.send({event:'action',action:'click',x:130,y:25});
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  assert.match(new URL(s.seen[1]).searchParams.get('events'),/^FI+S$/);
});

test('拍摄时搜索控件移动，拒绝错位图，仅向模型发送重拍后的裁片',{timeout:12000},async t=>{
  const s=await session(t,{homepage:onFirstMask('document.querySelector("form").style.top="232px";')});
  assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:1});
  assert.ok(await s.page().evaluate(()=>![...document.querySelectorAll('*')].some(
    el=>el.getAttributeNames().some(key=>key.startsWith('data-zhizao-clip-')))));
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  assert.match(new URL(s.seen[1]).searchParams.get('events'),/^FI+S$/);
});

test('拍摄时按钮的用途改变，裁片不发给模型，停止搜索',{timeout:10000},async t=>{
  const s=await session(t,{homepage:onFirstMask('document.querySelector("button").textContent="购买";')});
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[home]);
});

test('空白裁片只在原阶段重拍，定位和提交共用重拍次数，不重放已执行的操作',{timeout:13000},async t=>{
  const s=await session(t);
  for (const [index,stage] of ['focus','submit'].entries()) {
    await click(s,stage);
    s.send(recapture);
    assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:index+1});
    s.send(await click(s,stage));
  }
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(new URL(s.seen[1]).searchParams.get('events'),'FIS');
});

test('空白裁片连续重拍三次仍失败时交给用户，不再拍摄也不直接搜索',{timeout:12000},async t=>{
  const s=await session(t);
  for (let i=1;i<=4;i++) {
    await click(s,'focus');
    s.send(recapture);
    if(i<=3)assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:i});
  }
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_handoff'});
  await s.page().locator('#skip').click();
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[home]);
});

test('商品阶段收到重拍消息不会重试或打开商品',{timeout:12000},async t=>{
  const s=await screened(t,studyCard);
  s.send({...study,url:item});
  await click(s,'product');
  s.send(recapture);
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.equal(s.seen.length,2);
});

test('首页定位与提交共享重试次数，不在重试时重复输入或提交',{timeout:14000},async t=>{
  const s=await session(t);
  const first=await click(s,'focus');
  await s.page().locator('button').evaluate(el=>el.replaceWith(el.cloneNode(true)));
  s.send(first);
  assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:1});
  s.send(await click(s,'focus'));
  for (const attempt of [2,3]) {
    const submit=await click(s,'submit');
    await s.page().locator('button').evaluate(el=>el.replaceWith(el.cloneNode(true)));
    s.send(submit);
    assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt});
  }
  s.send(await click(s,'submit'));
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.seen.length,2);
  assert.equal(new URL(s.seen[1]).searchParams.get('q'),query.query);
});

async function exhaust(t,blank=false) {
  const homepage=form.replace('<form ',blank?'<form target="_blank" ':'<form ')+
    '<div id="promo" style="position:fixed;inset:0;z-index:1"></div>';
  const s=await session(t,{homepage});
  for (const attempt of [1,2,3]) assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt});
  const original=s.page();
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_handoff'});
  const help=s.page();
  assert.notEqual(help,original);
  assert.equal(help.url(),'about:blank');
  assert.ok(help.bringToFront.mock.callCount());
  assert.equal(await help.locator('strong').innerText(),query.query);
  assert.deepEqual(s.seen,[home]);
  return {s,help,original};
}

async function startManual(help) {
  await help.locator('#go').click();
  if (!help.isClosed()) await help.waitForEvent('close',{timeout:2000});
}

const askHelp={event:'action',action:'stop',x:0,y:0,handoff:true};
async function focusHelp(t,homepage=form) {
  const s=await session(t,{homepage});
  await click(s,'focus');
  const original=s.page();
  s.send(askHelp);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_focus_help'});
  const help=s.page();
  assert.equal(help.url(),'about:blank');
  assert.equal(await help.locator('#go').innerText(),'我来点搜索框');
  assert.equal(await help.locator('#skip').innerText(),'稍后再查');
  const prompt=await help.locator('body').innerText();
  assert.match(prompt,/无需打字/);
  assert.doesNotMatch(prompt,/重新定位|模拟用户信息|推荐词/);
  assert.deepEqual(s.seen,[home]);
  return {s,original,help};
}

test('搜索框视觉不确定时，用户只点一次原输入框，系统继续输入、视觉提交并核对结果',{timeout:12000},async t=>{
  const {s,original,help}=await focusHelp(t,form.replace('id="q"','id="q" value="推荐词"'));
  await help.locator('#go').evaluate(el=>el.click());
  assert.ok(!await help.evaluate(()=>document.body.dataset.choice));
  await startManual(help);
  const input=original.locator('#q');
  await input.evaluate(el=>{el.focus();el.click();el.dispatchEvent(new MouseEvent('click',{detail:1}));});
  await original.waitForTimeout(350);
  assert.equal(await input.inputValue(),'推荐词');
  assert.deepEqual(s.seen,[home]);
  await input.click();
  const submit=await click(s,'submit');
  assert.equal(await input.inputValue(),query.query);
  assert.deepEqual(s.seen,[home]);
  s.send(submit);
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.seen.length,2);
  assert.match(new URL(s.seen[1]).searchParams.get('events'),/^FI+S$/);
});

for (const [name,change] of [
  ['原输入框被替换',el=>el.replaceWith(el.cloneNode())],
  ['原值发生改变',el=>{el.value='人工修改';}],
  ['点击后被遮挡',el=>el.addEventListener('click',()=>document.body.insertAdjacentHTML(
    'beforeend','<div style="position:fixed;inset:0;background:white"></div>'))],
  ['搜索按钮用途被更改',el=>{el.form.querySelector('button').textContent='购买';}],
]) test('点击协助期间'+name+'，不输入、不提交也不重试',{timeout:10000},async t=>{
  const {s,original,help}=await focusHelp(t);
  await startManual(help);
  await original.locator('#q').evaluate(change);
  if (name==='点击后被遮挡' || name==='搜索按钮用途被更改') await original.locator('#q').click();
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[home]);
});

for (const method of ['稍后再查','关闭提示','关闭原页']) test('首次搜索框协助可'+method+'退出',{timeout:10000},async t=>{
  const {s,original,help}=await focusHelp(t);
  if (method==='稍后再查') await help.locator('#skip').click();
  else if (method==='关闭提示') await help.close();
  else {await startManual(help);await original.close();}
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.deepEqual(s.seen,[home]);
});

test('提交按钮视觉不确定时原词已在框内，明确接管后用户可直接点击提交',{timeout:12000},async t=>{
  const s=await session(t);
  s.send(await click(s,'focus'));
  await click(s,'submit');
  const original=s.page();
  s.send(askHelp);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_visual_help'});
  const help=s.page();
  assert.match(await help.locator('#reason').innerText(),/未能确认搜索按钮/);
  assert.doesNotMatch(await help.locator('body').innerText(),/重新定位/);
  await startManual(help);
  assert.equal(await original.locator('#q').inputValue(),query.query);
  assert.deepEqual(s.seen,[home]);
  await original.locator('button').click();
  assert.equal((await s.next()).result.status,'results_observed');
  assert.equal(s.seen.length,2);
  assert.match(new URL(s.seen[1]).searchParams.get('events'),/^FI+S$/);
});

test('商品点击视觉不确定时需用户单独确认原候选，提示不声称已重试',{timeout:14000},async t=>{
  const s=await screened(t,studyCard);
  s.send({...study,url:item});
  await click(s,'product');
  s.send(askHelp);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_visual_help'});
  const help=s.page();
  assert.match(await help.locator('#reason').innerText(),/未能确认商品卡片/);
  assert.doesNotMatch(await help.locator('body').innerText(),/重新定位|https:/);
  assert.equal(await help.locator('strong').innerText(),'精密联轴器');
  assert.equal(s.seen.length,2);
  await help.locator('#go').click();
  await readDetail(s);
  assert.deepEqual(s.seen.slice(2),[item]);
});

test('商品协助期间原页出现安全验证，确认按钮不绕过验证，仍可稍后再查',{timeout:13000},async t=>{
  const s=await screened(t,studyCard);
  s.send({...study,url:item});
  await click(s,'product');
  const original=s.page();
  s.send(askHelp);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'cua_visual_help'});
  const help=s.page();
  await original.evaluate(()=>document.body.insertAdjacentHTML('afterbegin','<div>请完成安全验证</div>'));
  await help.locator('#go').click();
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  await help.locator('#skip').click();
  assert.equal((await s.next()).result.status,'cua_target_changed');
  assert.equal(s.seen.length,2);
});

const exactSearch='https://s.taobao.com/search?q='+encodeURIComponent(query.query);

test('接管后专用窗口新增无 opener 的原词结果页可继续',{timeout:12000},async t=>{
  const {s,help,original}=await exhaust(t);
  await startManual(help);
  const tab=await original.context().newPage();
  assert.equal(await tab.opener(),null);
  await tab.goto(exactSearch);
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].url,item);
  assert.deepEqual(s.seen,[home,exactSearch]);
});

test('接管前同词旧页和仅改地址的页面都不能冒充本次主文档回执',{timeout:14000},async t=>{
  const {s,help,original}=await exhaust(t);
  const ctx=original.context();
  const stale=await ctx.newPage();
  await stale.goto(exactSearch);
  await stale.locator('a').evaluate(el=>{el.href='https://item.taobao.com/item.htm?id=8001';});
  await startManual(help);
  const fake=await ctx.newPage();
  await fake.route('https://s.taobao.com/landing',route=>route.fulfill({
    contentType:'text/html',body:'<a href="https://item.taobao.com/item.htm?id=8002">fake</a>'
  }));
  await fake.goto('https://s.taobao.com/landing');
  await fake.evaluate(url=>history.replaceState(null,'',url),exactSearch);
  // Give the handoff loop a full polling interval with only ineligible tabs.
  await fake.waitForTimeout(500);
  await original.goto(exactSearch);
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.deepEqual(result.candidates.map(hit=>hit.url),[item]);
});

test('接管后另一个首页弹窗不会覆盖较早打开的原词结果标签',{timeout:12000},async t=>{
  const {s,help,original}=await exhaust(t);
  await startManual(help);
  async function popup(url) {
    const [tab]=await Promise.all([original.waitForEvent('popup'),
      original.evaluate(url=>{window.open(url,'_blank');},url)]);
    return tab;
  }
  const first=await popup('about:blank');
  await popup(home);
  await first.goto(exactSearch);
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].url,item);
});

for (const blank of [false,true]) test('人工完成原词检索后继续，支持'+(blank?'新开':'原有')+'标签',{timeout:16000},async t=>{
  const {s,help,original}=await exhaust(t,blank);
  await startManual(help);
  await original.locator('#promo').evaluate(el=>el.remove());
  await original.locator('#q').fill(query.query);
  await original.locator('button').click();
  const {result}=await s.next();
  assert.equal(result.status,'results_observed');
  assert.equal(result.candidates[0].url,item);
  assert.equal(s.seen.length,2);
  s.send({...query,query:'轴承'});
  assert.deepEqual(await s.next(),{event:'retry',platform:'Taobao',attempt:1});
});

for (const method of ['稍后再查','关闭提示','关闭购物标签']) test('接管时选择'+method+'即可保留受阻原因',{timeout:14000},async t=>{
  const {s,help,original}=await exhaust(t);
  if (method==='稍后再查') await help.locator('#skip').click();
  else if (method==='关闭提示') await help.close();
  else await original.close();
  const {result}=await s.next();
  assert.equal(result.status,'cua_target_changed');
  assert.deepEqual(result.candidates,[]);
  assert.deepEqual(s.seen,[home]);
});

test('接管时搜索不同词不冒充原词结果',{timeout:14000},async t=>{
  const {s,help,original}=await exhaust(t);
  await startManual(help);
  await original.locator('#promo').evaluate(el=>el.remove());
  await original.locator('#q').fill('别的零件');
  await original.locator('button').click();
  const {result}=await s.next();
  assert.equal(result.status,'cua_target_changed');
  assert.deepEqual(result.candidates,[]);
});

// A marketplace can intercept a trusted click with a modal. No navigation
// event exists until the user completes the interaction in this same tab.
async function blockedCard(t,marker) {
  const s=await screened(t,studyCard,{settings:{commitWaitMs:400}});
  const original=s.page();
  await original.locator('a').evaluate((link,marker)=>{
    link.addEventListener('click',event=>{
      event.preventDefault();
      if (event.isTrusted) link.dataset.hits=String(Number(link.dataset.hits || 0)+1);
      if (marker) document.body.insertAdjacentHTML('afterbegin',
        '<div role="dialog" id="block">'+marker+'<input id="manual"></div>');
    });
  },marker);
  s.send({...study,url:item,visualWait:true});
  s.send(await click(s,'product'));
  return {s,original};
}

for (const [marker,reason,destination] of [
  ['请完成安全验证','site_challenge','same'],
  ['访问过于频繁，请稍后再试','site_throttled','popup'],
]) test('原标签页内拦截商品点击，解除后仅接收本次点击的响应 '+destination,{timeout:14000},async t=>{
  const {s,original}=await blockedCard(t,marker);
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason});
  const raised=original.bringToFront.mock.callCount();
  await original.locator('#manual').fill('正在操作');
  // The normal redirect deadline expires while this field is being used.
  await original.waitForTimeout(950);
  assert.equal(original.bringToFront.mock.callCount(),raised);
  assert.equal(s.page(),original);
  assert.equal(await original.locator('#manual').evaluate(el=>el===document.activeElement && el.value==='正在操作'),true);
  assert.equal(await original.locator('a').getAttribute('data-hits'),'1');
  singleSearch(s);
  await original.evaluate(({destination,item})=>{
    document.querySelector('#block').remove();
    if (destination==='popup') window.open(item,'_blank');
    else location.assign(item);
  },{destination,item});
  await readDetail(s,()=>assert.deepEqual(s.seen.slice(2),[item]));
});

for (const outcome of ['close','no-landing'])
  test('原标签页内拦截商品点击，无新回执时不再发起重定向 '+outcome,{timeout:12000},async t=>{
    const {s,original}=await blockedCard(t,'操作过于频繁');
    assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_throttled'});
    if (outcome==='close') await original.close();
    else await original.locator('#block').evaluate(el=>el.remove());
    assert.equal((await s.next()).result?.status,'site_throttled');
    s.send({...query,query:'不同物料'});
    assert.equal((await s.next()).result?.status,'site_throttled');
    assert.equal(s.page(),original);
    singleSearch(s);
  });

test('重定向确认期间原标签页出现限流，解除后不执行早先的确认',{timeout:12000},async t=>{
  const {s,original}=await blockedCard(t,'');
  assert.deepEqual(await s.next(),pageInterrupted);
  const help=s.page();
  assert.notEqual(help,original);
  await original.evaluate(()=>document.body.insertAdjacentHTML('afterbegin','<p id="block">访问过于频繁</p>'));
  await help.locator('#go').click();
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_throttled'});
  await original.locator('#block').evaluate(el=>el.remove());
  assert.equal((await s.next()).result?.status,'site_throttled');
  assert.equal(s.page(),help);
  singleSearch(s);
});

test('提交后原标签页弹出验证时不抢用户输入，等同词新标签且不重复下发搜索',{timeout:13000},async t=>{
  const homepage=form+'<script>document.querySelector("form").onsubmit=e=>{e.preventDefault();'+
    'document.body.insertAdjacentHTML("beforeend","<div role=dialog id=block>请完成安全验证</div>")}</script>';
  const s=await session(t,{homepage,first:{...query,visualWait:true},settings:{commitWaitMs:550}});
  s.send(await click(s,'focus'));
  s.send(await click(s,'submit'));
  assert.deepEqual(await s.next(),{event:'gate',platform:'Taobao',reason:'site_challenge'});
  const original=s.page(),raised=original.bringToFront.mock.callCount();
  await original.locator('#q').fill('人正在输入');
  await original.waitForTimeout(1000);
  assert.equal(original.bringToFront.mock.callCount(),raised);
  assert.equal(await original.locator('#q').inputValue(),'人正在输入');
  assert.equal(await original.locator('[name=events]').inputValue(),'FISI');
  assert.deepEqual(s.seen,[home]);
  await original.evaluate(url=>{
    document.querySelector('#block').remove();
    window.open(url,'_blank');
  },exactSearch);
  assert.equal((await s.next()).result?.status,'results_observed');
  assert.deepEqual(s.seen,[home,exactSearch]);
});

test('同页首响应挂起时原标签检查不阻塞搜索和商品的进度、交接与恢复',{timeout:20000},async t=>{
  let resumeSearch,resumeProduct;
  const searchHeld=new Promise(resolve=>{resumeSearch=resolve;});
  const productHeld=new Promise(resolve=>{resumeProduct=resolve;});
  const first={...study,visualWait:true};
  const s=await session(t,{first,results:studyCard,settings:{commitWaitMs:500,listingWaitMs:650},
    waitForRoute:async url=>{
      if (url.startsWith('https://s.taobao.com/search?')) await searchHeld;
      if (url.startsWith(item)) await productHeld;
    }});
  try {
    s.send(await click(s,'focus'));
    s.send(await click(s,'submit'));
    assert.deepEqual(await s.next(),listingProgress);
    assert.deepEqual(await s.next(),pageInterrupted);
    singleSearch(s);
    resumeSearch();
    assert.equal((await s.next()).stage,'screen');
    s.send(ack);
    assert.equal((await s.next()).result?.status,'results_observed');
    s.send({...first,url:item});
    s.send(await click(s,'product'));
    assert.deepEqual(await s.next(),{event:'progress',platform:'Taobao',stage:'waiting_product'});
    assert.deepEqual(await s.next(),pageInterrupted);
    assert.deepEqual(s.seen.slice(2),[item+'&spm=test']);
    resumeProduct();
    await readDetail(s,()=>assert.deepEqual(s.seen.slice(2),[item+'&spm=test']));
  } finally {
    resumeSearch();
    resumeProduct();
  }
});
