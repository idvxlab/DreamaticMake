const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {PassThrough}=require('node:stream');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));

// No real profile, marketplace traffic, or model. All navigation and image
// responses below come from a local in-memory route in a fresh context.
const root=fs.mkdtempSync(path.join(os.tmpdir(),'zhizao-card-delay-'));
const profile=path.join(root,'chrome-profile');
fs.mkdirSync(profile);
fs.writeFileSync(path.join(root,'procurement-platforms.json'),JSON.stringify({profile}));
const previous=process.env.ZHIZAO_WEB_STATE;
process.env.ZHIZAO_WEB_STATE=root;
const {runSession}=require('../tools/market-check.cjs');
if (previous===undefined) delete process.env.ZHIZAO_WEB_STATE;
else process.env.ZHIZAO_WEB_STATE=previous;
let browser;
test.before(async()=>{
  browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
});
test.after(async()=>{
  await browser?.close();
  assert.equal(path.dirname(fs.realpathSync(root)),fs.realpathSync(os.tmpdir()));
  fs.rmSync(root,{recursive:true,force:true});
});

const item='https://item.taobao.com/item.htm?id=7123';
const destination=item+'&spm=private-fixture';
const login='https://login.taobao.com/member/login.jhtml?fixture=private-fixture';
const detail='<h1>联轴器详情</h1><span class="skuItem">3mm</span>';
const home='<style>form{position:absolute;left:125px;top:113px;display:flex}'+
  'input,button{box-sizing:border-box;width:410px;height:38px}button{width:90px}</style>'+
  '<form id="J_TSearchForm" action="https://s.taobao.com/search" method="get">'+
  '<input type="text" id="q" name="q"><button class="btn-search" type="submit">搜 索</button></form>';
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function exercise(t,{mode='same',delay=0,commitWaitMs=1200,listingWaitMs=3000}={}) {
  const input=new PassThrough(), events=[], requests=[];
  let page,clicks=0,release,finish;
  const blocked=new Promise(resolve=>{release=resolve;});
  const done=new Promise(resolve=>{finish=resolve;});
  const url=mode==='wrong'?item.replace('7123','9999'):mode==='login-page'?login:destination;
  const effect=mode==='silent'?'':mode==='popup'?'window.open("'+url+'","_blank")':'location.href="'+url+'"';
  const card='<article role="link" class="product-card" data-item-id="7123">'+
    '<img width="160" height="118" src="https://img.alicdn.com/test.svg"><h2>精密联轴器</h2></article>'+
    '<script>document.querySelector("article").addEventListener("click",e=>{'+
    'if(e.isTrusted && e.target.matches("img")){console.log("product-click");'+effect+'}})</script>';
  t.mock.method(chromium,'launchPersistentContext',async dir=>{
    assert.equal(dir,fs.realpathSync(profile));
    const ctx=await browser.newContext({serviceWorkers:'block'});
    ctx.on('page',p=>{page=p;p.on('console',m=>{if (m.text()==='product-click') clicks++;});});
    await ctx.route('**/*',async route=>{
      const req=route.request();
      if (req.url()==='https://img.alicdn.com/test.svg') return route.fulfill({contentType:'image/svg+xml',
        body:'<svg xmlns="http://www.w3.org/2000/svg" width="160" height="118"><rect width="160" height="118" fill="blue"/></svg>'});
      if (!req.isNavigationRequest()) return route.abort();
      const html=body=>route.fulfill({contentType:'text/html; charset=utf-8',body});
      if (req.url()==='https://www.taobao.com/') return html(home);
      if (req.url().startsWith('https://s.taobao.com/search?')) return html(card);
      if (mode==='login-page' && req.url()===destination) {
        requests.push(req.url());
        return html(detail);
      }
      if (req.url()!==url) return route.abort();
      requests.push(req.url());
      if (mode==='handoff' || mode==='close') await blocked;
      else await sleep(delay);
      if (mode==='close') return route.abort().catch(()=>{});
      if (mode==='bad-status') return route.fulfill({status:404,contentType:'text/html; charset=utf-8',body:detail});
      await html(mode.startsWith('login')?'<main>扫码登录</main>':detail);
    });
    return ctx;
  });
  const send=value=>input.write(JSON.stringify(value)+'\n');
  const running=runSession(input,e=>{
    events.push(e);
    if (e.event==='vision') send({event:'action',action:'click',
      x:e.stage==='submit'?e.width-49:Math.floor(e.width/2),y:Math.floor(e.height/2)});
    if (e.event==='study') send({event:'study',index:0});
    if (e.event==='observe') send({event:'observation',state:'loading'});
    if (e.stage==='waiting_product' && mode==='close') page.close().finally(release);
    if (e.event==='gate' && mode==='handoff') release();
    if (e.reason==='sign_in_requested' && mode==='login')
      page.evaluate(html=>document.body.innerHTML=html,detail);
    if (e.reason==='sign_in_requested' && mode==='login-page')
      page.evaluate(url=>location.replace(url),destination);
    if (e.event==='result') finish(e.result);
  },4500,{commitWaitMs,listingWaitMs,observeMs:900});
  t.after(async()=>{release();input.end();await running;});
  send({platform:'Taobao',query:'小型联轴器 3mm',discovery:true,study:true,visualWait:true});
  const result=await done;
  assert.equal(clicks,1,'only one trusted click on the card');
  assert.equal(events.filter(e=>e.stage==='product').length,1);
  assert.deepEqual(requests,mode==='silent'?[]:mode==='login-page'?[url,destination]:[url]);
  assert.ok(!JSON.stringify(events).includes('private-fixture'));
  return {result,progress:events.filter(e=>e.stage==='waiting_product').length,
    gates:events.filter(e=>e.event==='gate').map(e=>e.reason),
    observations:events.filter(e=>e.event==='observe').map(e=>e.stage)};
}
for (const [mode,delay] of [['same',1000],['popup',1800],['login',1650],['login-page',1650],['handoff',0]]) {
  test('无链接商品导航期间保留原点击和进度 '+mode,{timeout:16000},async t=>{
    const {result,progress,gates,observations}=await exercise(t,{mode,delay});
    assert.deepEqual(gates,mode.startsWith('login')?['sign_in_requested']:mode==='handoff'?['page_interrupted']:[]);
    assert.equal(progress,1);
    assert.deepEqual(observations,[],'no visual reads until the target document has been verified');
    assert.equal(result.status,'results_observed');
    assert.deepEqual(result.candidates.map(c=>c.url),[item]);
  });
}
for (const mode of ['silent','close','wrong','bad-status']) {
  test('无有效落地凭据时不接受商品 '+mode,{timeout:12000},async t=>{
    const {result,gates,progress,observations}=await exercise(t,{mode});
    assert.equal(result.status,mode==='close'?'cua_target_changed':'no_extractable_listing');
    assert.deepEqual(result.candidates,[]);
    assert.deepEqual(gates,[]);
    assert.deepEqual(observations,[]);
    if (mode==='silent' || mode==='wrong') assert.equal(progress,0);
  });
}
