const {test}=require('node:test'), assert=require('node:assert/strict'), path=require('node:path');
const fs=require('node:fs'),os=require('node:os');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
// Never use a real signed-in browser profile in the fixture tests.
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'zhizao-market-test-'));
const profile=path.join(temp,'chrome-profile');
fs.mkdirSync(profile);
fs.writeFileSync(path.join(temp,'procurement-platforms.json'),JSON.stringify({profile}));
const previous=process.env.ZHIZAO_WEB_STATE;
process.env.ZHIZAO_WEB_STATE=temp;
const {checkDirect,inspect,probe,runSession}=require('../tools/market-check.cjs');
if (previous===undefined) delete process.env.ZHIZAO_WEB_STATE;
else process.env.ZHIZAO_WEB_STATE=previous;
test.after(()=>fs.rmSync(temp,{recursive:true,force:true}));

// Playwright only intercepts the first request of an HTTP redirect chain.
// A new document navigation keeps both mock pages inside our route handler.
const fakeRedirect=url=>'<script>setTimeout(()=>location.replace('+JSON.stringify(url)+'),80)</script>';
const fixtureBrowser=()=>chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});

async function sessionFixture(t,route,gateMs=5000) {
  const {PassThrough}=require('node:stream');
  const input=new PassThrough(), output=new PassThrough({objectMode:true});
  const events=output[Symbol.asyncIterator]();
  const browser=await fixtureBrowser();
  const seen=[];
  let page,closed=false;
  const launch=t.mock.method(chromium,'launchPersistentContext',async (dir,options)=>{
    assert.equal(dir,fs.realpathSync(profile));
    assert.equal(options.headless,false);
    assert.equal(options.acceptDownloads,false);
    const ctx=await browser.newContext({serviceWorkers:'block'});
    ctx.on('page',p=>{
      page=p;
      // Spy on the real Playwright call within the isolated test browser.
      t.mock.method(p,'bringToFront');
    });
    ctx.on('close',()=>{closed=true;});
    await ctx.route('**/*',intercept=>{
      if (!intercept.request().isNavigationRequest()) return intercept.abort();
      const url=intercept.request().url();
      seen.push(url);
      const response=route(url);
      return intercept.fulfill(typeof response==='string'?{contentType:'text/html; charset=utf-8',body:response}:response);
    });
    return ctx;
  });
  const finished=runSession(input,event=>output.write(event),gateMs,{cua:false,taobaoCua:false});
  t.after(async()=>{input.end();await finished;await browser.close();});
  return {send:row=>input.write(JSON.stringify(row)+'\n'),next:async()=>(await events.next()).value,
    page:()=>page,launch,seen,closed:()=>closed,end:()=>{input.end();return finished;}};
}

test('旧手动窗口占用专用配置时先提示，锁释放后才访问原检索页',
  {skip:process.platform!=='win32',timeout:15000},async t=>{
  const f=await sessionFixture(t,()=>'<a href="https://item.jd.com/2145.html">轴套</a>');
  const io=require('node:fs/promises'), open=io.open;
  let busy=true;
  t.mock.method(io,'open',async (file,...args)=>{
    if (path.basename(file)==='lockfile' && busy) throw Object.assign(new Error(),{code:'EBUSY'});
    return open(file,...args);
  });
  f.send({discovery:true,platform:'JD',query:'轴套'});
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'project_profile_in_use'});
  assert.equal(f.launch.mock.callCount(),0);
  busy=false;
  assert.equal((await f.next()).result.status,'results_observed');
  assert.equal(f.launch.mock.callCount(),1);
  assert.equal(f.seen.length,1);
});

test('一批共享一个专用窗口，人工完成登录返回原检索后继续下一件，过滤账号和跟踪参数',{timeout:15000},async t=>{
  let signedIn=false;
  const fixture=await sessionFixture(t,url=>{
    if (url.startsWith('https://passport.jd.com/'))
      return '<h1>私密登录名</h1><a href="https://item.jd.com/99.html">推荐商品</a>';
    if (!signedIn) return fakeRedirect('https://passport.jd.com/new/login.aspx?private=1');
    if (url.startsWith('https://item.jd.com/'))
      return '<div class="sku-name">红色指示灯</div><div id="choose-attr-1"><span class="item">6V</span></div>';
    if (url.startsWith('https://s.taobao.com/'))
      return '<a href="https://detail.tmall.com/item.htm?id=12&tracking=private">螺母</a>';
    return '<a href="https://item.jd.com/21.html?track=private">指示灯</a><a href="https://item.jd.com/32.html">个人中心</a>';
  });
  const first={platform:'JD',query:'微型 指示灯 6V',discovery:true};
  fixture.send(first);
  assert.deepEqual(await fixture.next(),{event:'gate',platform:'JD',reason:'sign_in_requested'});
  assert.equal(fixture.seen.length,2);
  signedIn=true;
  await fixture.page().goto(fixture.seen[0]);
  const hit=await fixture.next();
  assert.equal(hit.event,'result');
  assert.equal(hit.result.status,'results_observed');
  assert.deepEqual(hit.result.candidates,[{title:'指示灯',url:'https://item.jd.com/21.html',status:'search_result',selectedSkuVerified:false}]);
  fixture.send({...first,url:hit.result.candidates[0].url});
  const detail=await fixture.next();
  assert.deepEqual(detail.result.candidates[0].options,['6V']);
  fixture.send({platform:'Taobao',query:'螺母',discovery:true});
  assert.equal((await fixture.next()).result.candidates[0].url,'https://detail.tmall.com/item.htm?id=12');
  assert.equal(fixture.launch.mock.callCount(),1);
  await fixture.end();
  assert.equal(fixture.closed(),true);
});

test('京东安全验证和登录各唤起原标签一次，返回原查询后继续且不再抢焦点',{timeout:15000},async t=>{
  let verified=false;
  const fixture=await sessionFixture(t,url=>{
    const host=new URL(url).hostname;
    if (host==='cfe.m.jd.com') return '<p>请完成安全验证</p>';
    if (host==='passport.jd.com') return '<p>扫码登录</p>';
    if (!verified) return fakeRedirect('https://cfe.m.jd.com/verify');
    return '<a href="https://item.jd.com/2145.html">轴套</a>';
  },8000);
  const first={platform:'JD',query:'轴套',discovery:true};
  fixture.send(first);
  assert.deepEqual(await fixture.next(),{event:'gate',platform:'JD',reason:'site_challenge'});
  const original=fixture.page();
  assert.equal(original.bringToFront.mock.callCount(),1);
  // Keep the same challenge active across at least one more polling cycle.
  await original.waitForTimeout(750);
  assert.equal(original.bringToFront.mock.callCount(),1);
  await original.goto('https://passport.jd.com/new/login.aspx');
  assert.deepEqual(await fixture.next(),{event:'gate',platform:'JD',reason:'sign_in_requested'});
  assert.equal(fixture.page(),original);
  assert.equal(original.bringToFront.mock.callCount(),2);
  verified=true;
  await original.goto(fixture.seen[0]);
  const hit=await fixture.next();
  assert.equal(hit.result.status,'results_observed');
  assert.equal(hit.result.query,first.query);
  assert.equal(hit.result.candidates[0].url,'https://item.jd.com/2145.html');
  fixture.send({...first,query:'黄铜轴套'});
  assert.equal((await fixture.next()).result.status,'results_observed');
  assert.equal(original.bringToFront.mock.callCount(),2);
  assert.equal(fixture.page().bringToFront.mock.callCount(),0);
  assert.equal(fixture.launch.mock.callCount(),1);
});

test('验证后换词、重复关键词或换商品不计入原查询，同平台不再尝试',{timeout:15000},async t=>{
  const fixture=await sessionFixture(t,url=>{
    if (url.startsWith('https://cfe.m.jd.com/')) return '<p>请验证</p>';
    if (url.includes('keyword=other')) return '<a href="https://item.jd.com/22.html">其他物品</a>';
    if (url.includes('id=33')) return '<div class="sku-name">其他商品</div>';
    if (url.includes('taobao.com/')) return '<title>登录淘宝</title><h1>欢迎登录</h1>';
    return fakeRedirect('https://cfe.m.jd.com/verify');
  },1400);
  const first={platform:'JD',query:'轴承',discovery:true};
  fixture.send(first);
  assert.deepEqual(await fixture.next(),{event:'gate',platform:'JD',reason:'site_challenge'});
  await fixture.page().goto(fixture.seen[0]+'&keyword=other');
  const outcome=await fixture.next();
  assert.equal(outcome.result.status,'site_challenge');
  assert.deepEqual(outcome.result.candidates,[]);
  fixture.send({...first,query:'垫片'});
  assert.equal((await fixture.next()).result.status,'site_challenge');
  assert.equal(fixture.seen.length,3);
  fixture.send({platform:'Taobao',query:'商品详情',url:'https://item.taobao.com/item.htm?id=22',discovery:true});
  assert.equal((await fixture.next()).reason,'sign_in_requested');
  await fixture.page().goto('https://item.taobao.com/item.htm?id=33');
  assert.deepEqual((await fixture.next()).result.candidates,[]);
  assert.equal(fixture.launch.mock.callCount(),1);
});

test('验证时关闭页面停止同站点，等待另一平台登录期间收到 EOF 立即关闭',{timeout:10000},async t=>{
  const fixture=await sessionFixture(t,url=>url.includes('jd.com')?
    '<p>请完成安全验证</p><a href="https://item.jd.com/77.html">不得采用</a>':'<title>登录淘宝</title>',120000);
  const row={platform:'JD',query:'紧固件',discovery:true};
  fixture.send(row);
  assert.equal((await fixture.next()).reason,'site_challenge');
  await fixture.page().close();
  assert.equal((await fixture.next()).result.status,'site_challenge');
  fixture.send(row);
  assert.equal((await fixture.next()).result.status,'site_challenge');
  assert.equal(fixture.seen.length,1);
  fixture.send({...row,platform:'Taobao'});
  assert.equal((await fixture.next()).reason,'sign_in_requested');
  await fixture.end();
  assert.equal(fixture.closed(),true);
});

test('迟到的登录层优先于推荐卡片，人工解除后仅上报当前检索结果',{timeout:10000},async t=>{
  const fixture=await sessionFixture(t,url=>url.includes('taobao.com')?
    '<p>暂无搜索结果</p><a href="https://item.taobao.com/item.htm?id=42">猜你喜欢</a>':
    '<a href="https://item.jd.com/90.html">推荐</a><script>setTimeout(()=>document.title="京东欢迎登录",120)</script>');
  const row={platform:'JD',query:'测试支架',discovery:true};
  fixture.send(row);
  assert.equal((await fixture.next()).reason,'sign_in_requested');
  await fixture.page().evaluate(()=>{
    document.body.innerHTML='<a href="https://item.jd.com/91.html">支架</a>';
    document.title='搜索';
  });
  const hit=await fixture.next();
  assert.deepEqual(hit.result.candidates.map(item=>item.url),['https://item.jd.com/91.html']);
  fixture.send({...row,platform:'Taobao'});
  const empty=await fixture.next();
  assert.equal(empty.result.status,'no_results');
  assert.deepEqual(empty.result.candidates,[]);
  assert.equal(fixture.seen.length,2);
});

test('京东 HTTP 200 明确提示访问存在风险时锁止本次会话，不恢复搜索',{timeout:12000},async t=>{
  const f=await sessionFixture(t,()=>'<main>当前界面异常，您的访问存在风险，请稍后再试</main>'+
    '<a href="https://item.jd.com/646.html">推荐</a>',11000);
  const row={platform:'JD',query:'减速电机',discovery:true};
  f.send(row);
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'restricted'});
  assert.equal((await f.next()).result.status,'restricted');
  f.send({...row,query:'轴承'});
  assert.equal((await f.next()).result.status,'restricted');
  assert.equal(f.seen.length,1);
});

test('京东 HTTP 200 普通异常提示保留原页，超过旧时限后仍可回到同一搜索',{timeout:16000},async t=>{
  const f=await sessionFixture(t,()=>'<main>当前界面异常，请稍后再试</main>'+
    '<a href="https://item.jd.com/646.html">推荐</a>',11000);
  f.send({platform:'JD',query:'减速电机',discovery:true});
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'page_interrupted'});
  const page=f.page();
  await page.waitForTimeout(4750);
  assert.equal(page.isClosed(),false);
  assert.equal(page.bringToFront.mock.callCount(),1);
  assert.equal(f.seen.length,1);
  await page.evaluate(()=>{document.body.innerHTML='<a href="https://item.jd.com/647.html">减速电机</a>';});
  const result=(await f.next()).result;
  assert.deepEqual(result.candidates.map(c=>c.url),['https://item.jd.com/647.html']);
});

test('京东空壳页面不静默关闭，用户关页后不对同一站点反复尝试',{timeout:17000},async t=>{
  const f=await sessionFixture(t,()=>'<main>页面载入中</main>',9000);
  const row={platform:'JD',query:'滚珠轴承',discovery:true};
  f.send(row);
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'page_interrupted'});
  await f.page().close();
  assert.equal((await f.next()).result.status,'page_interrupted');
  f.send({...row,query:'滑轨'});
  assert.equal((await f.next()).result.status,'page_interrupted');
  assert.equal(f.seen.length,1);
});

test('京东登录自检只按公开状态判断，异常后返回首页再核验',{timeout:14000},async t=>{
  const {checkLogin}=require('../tools/jd-login.cjs');
  const browser=await fixtureBrowser();
  t.after(()=>browser.close());
  const ctx=await browser.newContext({serviceWorkers:'block'});
  let logged=false;
  const events=[];
  await ctx.route('**/*',r=>{
    const host=new URL(r.request().url()).hostname;
    const body=host==='passport.jd.com'?'<p>扫码登录</p>':logged?
      '<div id="shortcut"><a class="nickname">不可输出</a></div>'+'公开内容'.repeat(60):
      '<a href="https://passport.jd.com/">你好，请登录</a>';
    return r.fulfill({contentType:'text/html; charset=utf-8',body});
  });
  const promise=checkLogin(ctx,reason=>events.push(reason),9000);
  const page=await ctx.waitForEvent('page');
  await page.waitForURL('https://passport.jd.com/**',{timeout:5000});
  await page.waitForTimeout(800);
  assert.deepEqual(events,['sign_in_requested']);
  logged=true;
  await page.goto('https://www.jd.com/');
  assert.equal(await promise,'signed_in');
  assert.deepEqual(events,['sign_in_requested']);
});

test('会话拒绝任意导航、账户字段、脚本和其他平台，完全不启动浏览器',async t=>{
  const launch=t.mock.method(chromium,'launchPersistentContext',async()=>{throw new Error('unexpected browser');});
  const {Readable}=require('node:stream');
  const row={platform:'JD',query:'直流电机',discovery:true};
  const bad=[{...row,platform:'Amazon'},{...row,query:'password'},{...row,action:'click'},
    {...row,url:'https://item.jd.com.evil.com/123.html'},{...row,url:'https://item.jd.com/123.html?token=123'},
    {...row,url:'https://passport.jd.com/login'},{...row,discovery:false}];
  const results=[];
  await runSession(Readable.from(bad.map(r=>JSON.stringify(r)+'\n')),e=>results.push(e));
  assert.equal(results.length,bad.length);
  assert.ok(results.every(e=>e.event==='result' && e.result.status==='invalid_request'));
  assert.equal(launch.mock.callCount(),0);
});

test('任意京东搜索词只访问京东，候选不要求标题完全匹配，详情仅限公开字段',async t=>{
  const browser=await fixtureBrowser();
  const seen=[];
  let html='';
  t.mock.method(chromium,'launchPersistentContext',async dir=>{
    assert.equal(dir,fs.realpathSync(profile));
    const ctx=await browser.newContext();
    await ctx.route('**/*',route=>{
      const req=route.request();
      if (req.isNavigationRequest()) seen.push(req.url());
      return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
    });
    return ctx;
  });
  const anon=t.mock.method(chromium,'launch',async()=>{throw new Error('unexpected browser');});
  const row={platform:'JD',query:'静音 石英机芯 轴长 16 mm & 指针',discovery:true};
  const product='https://item.jd.com/123.html';
  try {
    html='<p>私密账号示例</p><a href="'+product+'?track=privacy">挂钟用跳秒机心</a>'+
      '<a href="'+product+'">更多选项</a><div data-skuid="456"><div class="goodsTitle">扫秒配件 + 3 针</div></div>'+
      '<a style="display:none" href="https://item.jd.com/88.html">隐藏</a>'+
      '<a href="https://item.jd.com.evil.com/77.html">无效网站</a>';
    const found=await probe([row]);
    assert.equal(found.length,1);
    assert.equal(found[0].status,'results_observed');
    assert.deepEqual(found[0].candidates.map(r=>r.title),['挂钟用跳秒机心','扫秒配件 + 3 针']);
    assert.equal(found[0].candidates[0].url,product);
    assert.equal(found[0].candidates[0].selectedSkuVerified,false);
    assert.ok(!JSON.stringify(found).match(/隐私|私密|privacy|modelMention/));
    assert.equal(seen.length,1);
    assert.equal(new URL(seen[0]).hostname,'search.jd.com');
    assert.equal(new URL(seen[0]).searchParams.get('keyword'),row.query);
    html='<h1>个人中心</h1><div class="sku-name">挂钟用跳秒机心</div><div id="choose-attr-1"><span class="item">短轴</span>'+
      '<span class="item">长轴</span><span class="item" hidden>隐藏</span><span class="item">收货地址</span></div><input name="skuId" value="123">'+
      '<button aria-checked="true">私密账号示例</button>';
    const [detail]=await probe([{...row,url:product+'?ref=privacy#other'}]);
    assert.deepEqual(detail.candidates,[{url:product,title:'挂钟用跳秒机心',
      status:'product_page_observed',options:['短轴','长轴'],selectedSkuVerified:false}]);
    assert.deepEqual(seen.slice(1),[product]);
    html='<title>京东欢迎登录</title><h1>登录</h1><a href="'+product+'">推荐商品</a>';
    const [gate]=await probe([row]);
    assert.equal(gate.status,'sign_in_requested');
    assert.deepEqual(gate.candidates,[]);
    assert.equal(seen.length,3);
    assert.equal(anon.mock.callCount(),0);
  } finally { await browser.close(); }
});

test('京东跳转到验证站点时停止，不把推荐或验证内容当搜索结果',async()=>{
  const browser=await fixtureBrowser();
  try {
    const ctx=await browser.newContext();
    await ctx.route('**/*',route=>new URL(route.request().url()).hostname==='search.jd.com' ?
      route.fulfill({contentType:'text/html',body:fakeRedirect('https://cfe.m.jd.com/verify')}) :
      route.fulfill({contentType:'text/html',body:'<a href="https://item.jd.com/123.html">sample</a>'}));
    const result=await inspect(ctx,'JD',{query:'滑轨',discovery:true});
    assert.equal(result.status,'site_challenge');
    assert.deepEqual(result.candidates,[]);
  } finally { await browser.close(); }
});

test('仅允许单平台发现，禁止混入核对和非商品地址',async t=>{
  const local=t.mock.method(chromium,'launchPersistentContext',async()=>{throw new Error('unexpected browser');});
  const anon=t.mock.method(chromium,'launch',async()=>{throw new Error('unexpected browser');});
  const row={platform:'JD',query:'微型 linear rail',discovery:true};
  for (const input of [[row,{query:'other'}],[{...row,platform:'Other'}],[{...row,direct:{platform:'Amazon'}}],
    [{...row,discovery:false}]]) await assert.rejects(probe(input),/discovery/);
  for (const url of ['https://item.jd.com.evil.com/88.html','https://item.jd.com/cart',
    'https://x:y@item.jd.com/88.html','https://detail.tmall.com/item.htm?id=123','http://127.0.0.1:4567/']) {
    assert.equal((await probe([{...row,url}]))[0].status,'unsupported_product_url');
  }
  assert.equal(local.mock.callCount(),0);
  assert.equal(anon.mock.callCount(),0);
});

test('淘宝仅用本地专用会话，Amazon 仅用匿名会话，保留旧型号匹配路径',async t=>{
  const browser=await fixtureBrowser();
  const visited=[];
  async function routedContext() {
    const ctx=await browser.newContext();
    await ctx.route('**/*',route=>{
      const host=new URL(route.request().url()).hostname;
      if (route.request().isNavigationRequest()) visited.push(host);
      const body=host==='s.taobao.com'?
        '<a href="//detail.tmall.com/item.htm?id=12&tracking=x">直线导轨套装</a>':
        '<a href="/some-rail/dp/B0012A3456?tag=ref">Miniature rail kit</a>';
      return route.fulfill({contentType:'text/html; charset=utf-8',body});
    });
    return ctx;
  }
  const local=t.mock.method(chromium,'launchPersistentContext',routedContext);
  const anon=t.mock.method(chromium,'launch',async()=>({newContext:routedContext,close:async()=>{}}));
  try {
    const row={query:'导轨 滑块',discovery:true};
    const [domestic]=await probe([{...row,platform:'Taobao'}]);
    assert.equal(domestic.candidates[0].url,'https://detail.tmall.com/item.htm?id=12');
    assert.equal(anon.mock.callCount(),0);
    const [intl]=await probe([{...row,platform:'Amazon'}]);
    assert.equal(intl.candidates[0].url,'https://www.amazon.com/dp/B0012A3456');
    assert.equal(local.mock.callCount(),1);
    assert.equal(anon.mock.callCount(),1);
    assert.deepEqual(visited,['s.taobao.com','www.amazon.com']);
    const old=await inspect(await routedContext(),'Amazon',{query:row.query,listing_terms:['M4']},{searchOnly:true});
    assert.equal(old.status,'no_model_match');
    assert.deepEqual(old.candidates,[]);
  } finally {await browser.close();}
});

test('京东商品公开链接支持识别 M4，公开标识不会充作已选 SKU',async()=>{
  const browser=await fixtureBrowser();
  const ctx=await browser.newContext();
  const url='https://item.jd.com/product/8r8l-A5C3u36Tgq83WjyTA.html';
  let size='M4';
  await ctx.route('**/*',route=>route.fulfill({contentType:'text/html; charset=utf-8',body:
    '<title>东明 DIN985 '+size+' 尼龙锁紧螺母</title><h1>东明 DIN985 '+size+' 尼龙锁紧螺母</h1><span aria-checked="true">'+size+'</span>'}));
  const row={query:'M4 尼龙锁紧螺母',direct:{platform:'JD',url,variant:'M4',sku:''},modelSpecified:true,listing_terms:['DIN985','M4']};
  try {
    const result=await checkDirect(ctx,row,{withEvidence:true});
    assert.equal(result.evidence.finalProduct,url);
    assert.equal(result.evidence.requestedOptionLabelObserved,true);
    assert.equal(result.status,'option_label_observed_sku_unconfirmed');
    assert.equal(result.selectedSkuVerified,false);
    for (size of ['M40','M4.5']) assert.equal((await checkDirect(ctx,row)).status,'model_unconfirmed');
  } finally {await browser.close();}
});

test('搜索后出现验证时留存公开信号并停止，无详情跳转',async()=>{
  const browser=await fixtureBrowser();
  const ctx=await browser.newContext();
  const seen=[];
  await ctx.route('**/*',route=>{
    seen.push(new URL(route.request().url()).hostname);
    return route.fulfill({contentType:'text/html; charset=utf-8',body:'<body>正在加载<script>setTimeout(()=>{document.body.innerHTML=\'<p>请完成安全验证</p><a href="https://item.jd.com/125.html">M4</a>\'},120)</script></body>'});
  });
  try {
    const r=await inspect(ctx,'JD',{query:'M4'},{searchOnly:true,withEvidence:true});
    assert.equal(r.status,'site_challenge');assert.ok(r.evidence.publicMarkers.includes('安全验证'));
    assert.ok(seen.every(host=>host==='search.jd.com'));
  } finally {await browser.close();}
});

test('已选规格、当前 SKU、标题各自提供证据', async()=>{
  const browser=await fixtureBrowser();
  const context=await browser.newContext();
  let sku='111', option='5V 三针', title='NF-A4x10 5V';
  await context.route('**/*',route=>route.fulfill({contentType:'text/html; charset=utf-8',body:
    '<title>'+title+'</title><h1>'+title+'</h1><input name="skuId" value="'+sku+'">'+
    '<span aria-checked="true">'+option+'</span>'}));
  const input={query:'NF-A4x10 5V',listing_terms:['NF-A4x10','5V'],other_variants:['12V','PWM'],modelSpecified:true,
    direct:{platform:'Taobao',url:'https://detail.tmall.com/item.htm?id=44&skuId=111',sku:'111',variant:'5V 三针'}};
  try {
    let r=await checkDirect(context,input);
    assert.equal(r.status,'sku_and_model_observed');assert.equal(r.selectedSkuVerified,true);
    sku='222';
    r=await checkDirect(context,input);
    assert.equal(r.selectedSkuVerified,false);assert.equal(r.status,'option_label_observed_sku_unconfirmed');
    sku='111';option='12V 四针';
    r=await checkDirect(context,input);
    assert.equal(r.selectedSkuVerified,false);assert.equal(r.status,'selected_option_conflicts_with_model');
    input.modelSpecified=false;
    r=await checkDirect(context,input);
    assert.equal(r.status,'product_page_opened_no_model_reference');
    input.modelSpecified=true;title='NF-A4x10 15V';option='黑色';input.direct.variant='黑色';
    r=await checkDirect(context,input);
    assert.equal(r.status,'model_unconfirmed');
    title='NF-A4x10 5V / 12V PWM';
    input.mixed_selection_groups=[['NF-A4x10'],['5V'],['三针']];
    r=await checkDirect(context,input);
    assert.equal(r.status,'model_observed_variant_unconfirmed');
    option='NF-A4x10 5V 三针';input.direct.variant='5V 三针';
    r=await checkDirect(context,input);
    assert.equal(r.status,'sku_and_model_observed');
  } finally {await browser.close();}
});
