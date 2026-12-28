const {test}=require('node:test'), assert=require('node:assert/strict');
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const {PassThrough}=require('node:stream');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));

// Never open the operator's browser profile, even if a test fails before launch.
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'zhizao-jd-cua-'));
const profile=path.join(temp,'chrome-profile');
fs.mkdirSync(profile);
fs.writeFileSync(path.join(temp,'procurement-platforms.json'),JSON.stringify({profile}));
const previous=process.env.ZHIZAO_WEB_STATE;
process.env.ZHIZAO_WEB_STATE=temp;
const {runSession}=require('../tools/market-check.cjs');
if (previous===undefined) delete process.env.ZHIZAO_WEB_STATE;
else process.env.ZHIZAO_WEB_STATE=previous;

const home='https://www.jd.com/';
const query={platform:'JD',query:'微型轴套 6mm',discovery:true};
const listing='<a href="https://item.jd.com/919.html?tracking=discard">微型轴套</a>';
const detail='<div class="sku-name">微型轴套详情</div><div id="choose-attr-1"><span class="item">6mm</span></div>';
// Offsetting the form tests translation from image pixels to viewport coordinates.
// A direct navigation, synthetic DOM click or Enter shortcut cannot produce this proof.
const searchForm=`
  <style>
    #search {position:absolute; left:185px; top:103px}
    form {display:flex}
    input,button {box-sizing:border-box; width:440px; height:40px}
    button {width:80px}
  </style>
  <header>模拟个人区域，不应出现在裁图内</header>
  <div id="search"><form action="https://search.jd.com/Search" method="get">
    <input id="key" name="keyword" type="text" autocomplete="off">
    <button class="button" type="submit">搜索</button>
    <input type="hidden" name="proof">
  </form></div>
  <script>
    const proof=document.querySelector('[name=proof]');
    for (const [selector,type,mark] of [['#key','click','F'],['#key','input','I'],['button','click','S']]) {
      document.querySelector(selector).addEventListener(type,event=>{
        if (event.isTrusted && (mark!=='S' || event.detail>0)) proof.value+=mark;
      });
    }
  </script>`;

let browser;
test.before(async()=>{
  browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
});
test.after(async()=>{
  await browser?.close();
  assert.equal(path.dirname(fs.realpathSync(temp)),fs.realpathSync(os.tmpdir()));
  fs.rmSync(temp,{recursive:true,force:true});
});

async function fixture(t,{cua,listingWaitMs,homepage=searchForm,first=query,results=listing}={}) {
  const input=new PassThrough(), output=new PassThrough({objectMode:true});
  const events=output[Symbol.asyncIterator](), seen=[];
  let page;
  t.mock.method(chromium,'launchPersistentContext',async (dir,options)=>{
    assert.equal(dir,fs.realpathSync(profile));
    assert.equal(options.headless,false);
    assert.equal(options.acceptDownloads,false);
    const context=await browser.newContext({serviceWorkers:'block'});
    context.on('page',p=>{page=p;t.mock.method(p,'bringToFront');});
    await context.route('**/*',route=>{
      if (route.request().url()==='https://img.360buyimg.com/fixture.svg')
        return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="185" height="112">'+
          '<rect width="185" height="112" fill="green"/></svg>'});
      if (!route.request().isNavigationRequest()) return route.abort();
      const url=route.request().url();
      seen.push(url);
      const body=url===home?homepage:new URL(url).hostname==='item.jd.com'?detail:results;
      return route.fulfill({contentType:'text/html; charset=utf-8',body});
    });
    return context;
  });
  const finished=runSession(input,event=>output.write(event),4000,{cua,listingWaitMs});
  t.after(async()=>{input.end();await finished;});
  const send=row=>input.write(JSON.stringify(row)+'\n');
  send(first);
  return {next:async()=>(await events.next()).value,send,seen,page:()=>page};
}

test('京东工程选型可读取可见的商品选项，不把未选项当作已选款式',{timeout:10000},async t=>{
  const url='https://item.jd.com/919.html';
  const f=await fixture(t,{first:{...query,study:true,url}});
  const variant=await f.next();
  assert.deepEqual(variant,{event:'study',platform:'JD',stage:'variant',url,title:'微型轴套详情',options:['6mm']});
  f.send({event:'study',index:-1});
  const detail=await f.next();
  assert.equal(detail.stage,'detail');
  assert.equal(detail.selected,'');
  assert.deepEqual(detail.options,['6mm']);
  f.send({event:'study',index:-1});
  assert.equal((await f.next()).result.status,'results_observed');
  assert.deepEqual(f.seen,[url]);
});

async function frame(f,stage) {
  const event=await f.next();
  assert.equal(event.event,'vision',event.result?.status || event.reason);
  assert.equal(event.platform,'JD');
  assert.equal(event.stage,stage);
  const png=Buffer.from(event.png,'base64');
  assert.equal(png.toString('ascii',1,4),'PNG');
  assert.equal(png.readUInt32BE(16),event.width);
  assert.equal(png.readUInt32BE(20),event.height);
  assert.ok(event.width<=536 && event.height<=56,'only the search controls and padding may be captured');
  return {event:'action',action:'click',x:stage==='submit'?event.width-45:Math.floor(event.width/2),
    y:Math.floor(event.height/2)};
}

test('京东结果页先等待登录，登录耗时不占商品加载时间，原页只提交一次',{timeout:13000},async t=>{
  const f=await fixture(t,{first:{...query,study:true},listingWaitMs:2300,
    results:'<main><div>扫码登录</div><div>暂无搜索结果</div></main>'});
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'sign_in_requested'});
  const page=f.page();
  await page.waitForTimeout(2550);
  await page.evaluate(html=>{
    const main=document.querySelector('main');
    main.textContent='';
    setTimeout(()=>main.innerHTML=html,1100);
  },listing);
  const screen=await f.next();
  assert.equal(screen.stage,'screen',screen.reason || screen.result?.status);
  assert.deepEqual(screen.cards,[{url:'https://item.jd.com/919.html',title:'微型轴套'}]);
  f.send({event:'study',index:-1});
  assert.equal((await f.next()).result.status,'results_observed');
  assert.equal(f.page(),page);
  assert.equal(f.seen.length,2);
  assert.equal(new URL(f.seen[1]).searchParams.get('proof'),'FIS');
});

test('京东持续空白在超时后保留原页，关闭才结束并保留原因',{timeout:10000},async t=>{
  const f=await fixture(t,{first:{...query,study:true},listingWaitMs:2300,results:'<main></main>'});
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  assert.deepEqual(await f.next(),{event:'progress',platform:'JD',stage:'waiting_listings'});
  const page=f.page();
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'listing_timeout'});
  assert.equal(page.isClosed(),false);
  assert.equal(f.page(),page);
  await page.close();
  const {result}=await f.next();
  assert.equal(result.status,'listing_timeout');
  assert.deepEqual(result.candidates,[]);
  assert.equal(f.seen.length,2);
  assert.equal(new URL(f.seen[1]).searchParams.get('proof'),'FIS');
});

test('京东无链接卡片选型不按 data-sku 拼接地址，只认实际点击后到达的商品页',{timeout:14000},async t=>{
  const f=await fixture(t,{first:{...query,study:true},results:
    '<li class="gl-item" data-sku="919" role="link"><img src="https://img.360buyimg.com/fixture.svg">'+
    '<h2>轴套组件</h2></li><script>document.querySelector("li").addEventListener("click",e=>{'+
    'if(e.isTrusted&&e.target.matches("img")) location.href="https://item.jd.com/919.html?ref=fromPicture"})</script>'});
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  const screen=await f.next();
  assert.deepEqual(screen.cards,[{card:'919',title:'轴套组件'}]);
  assert.equal(f.seen.length,2);
  f.send({event:'study',index:0});
  assert.equal((await f.next()).stage,'product');
  f.send({event:'action',action:'click',x:89,y:56});
  const {result}=await f.next();
  assert.equal(result.candidates[0].url,'https://item.jd.com/919.html');
  assert.deepEqual(f.seen.slice(2),['https://item.jd.com/919.html?ref=fromPicture']);
});

test('京东默认通过 CUA 两次坐标点击提交原查询，随后从可见卡片进入指定商品',{timeout:15000},async t=>{
  const f=await fixture(t);
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  const hit=await f.next();
  assert.equal(hit.event,'result');
  assert.equal(hit.result.status,'results_observed');
  assert.equal(hit.result.query,query.query);
  assert.deepEqual(hit.result.candidates,[{title:'微型轴套',url:'https://item.jd.com/919.html',
    status:'search_result',selectedSkuVerified:false}]);
  assert.equal(f.seen.length,2);
  assert.equal(f.seen[0],home);
  const target=new URL(f.seen[1]);
  assert.equal(target.origin,'https://search.jd.com');
  assert.equal(target.searchParams.get('keyword'),query.query);
  assert.match(target.searchParams.get('proof'),/^FI+S$/);
  f.send({...query,url:hit.result.candidates[0].url});
  f.send(await frame(f,'product'));
  const product=await f.next();
  assert.equal(product.event,'result');
  assert.equal(product.result.status,'results_observed');
  assert.deepEqual(product.result.candidates,[{title:'微型轴套详情',url:'https://item.jd.com/919.html',
    options:['6mm'],status:'product_page_observed',selectedSkuVerified:false}]);
  assert.equal(f.seen.length,3);
  assert.equal(f.seen[2],'https://item.jd.com/919.html?tracking=discard');
});

test('预填推荐词仅在原搜索框中替换，支持有搜索标签的图标按钮',{timeout:13000},async t=>{
  const homepage=searchForm.replace('id="key"','id="key" value="平台推荐词"')
    .replace('type="submit">搜索','type="submit" aria-label="搜索"><span>🔍</span>');
  const f=await fixture(t,{homepage});
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  const hit=await f.next();
  assert.equal(hit.result.status,'results_observed');
  assert.equal(new URL(f.seen[1]).searchParams.get('keyword'),query.query);
});

test('用户编辑中或站点修改按钮用途时放弃原坐标',{timeout:12000},async t=>{
  const f=await fixture(t);
  const click=await frame(f,'focus');
  await f.page().locator('#key').fill('用户改动');
  f.send(click);
  const outcome=await f.next();
  assert.equal(outcome.result.status,'cua_target_changed');
  assert.deepEqual(f.seen,[home]);
});

test('提交前按钮变为其他操作时停止',{timeout:12000},async t=>{
  const f=await fixture(t);
  f.send(await frame(f,'focus'));
  const click=await frame(f,'submit');
  await f.page().locator('button').evaluate(el=>{el.textContent='其他操作';});
  f.send(click);
  const outcome=await f.next();
  assert.equal(outcome.result.status,'cua_target_changed');
  assert.deepEqual(f.seen,[home]);
});

test('等待视觉判断期间按钮被遮挡，丢弃旧坐标，仅重新定位提交按钮',{timeout:12000},async t=>{
  const f=await fixture(t);
  f.send(await frame(f,'focus'));
  const click=await frame(f,'submit');
  await f.page().evaluate(()=>{
    const overlay=document.createElement('a');
    overlay.href='https://item.jd.com/123.html';
    overlay.style.cssText='position:fixed;inset:0;z-index:10;background:white';
    document.body.append(overlay);
  });
  f.send(click);
  assert.deepEqual(await f.next(),{event:'retry',platform:'JD',attempt:1});
  await f.page().locator('a').evaluate(el=>el.remove());
  f.send(await frame(f,'submit'));
  const outcome=await f.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'results_observed');
  assert.equal(f.seen.length,2);
  assert.match(new URL(f.seen[1]).searchParams.get('proof'),/^FI+S$/);
});

test('重新定位时用户改了搜索词，停止且不覆盖用户输入',{timeout:12000},async t=>{
  const f=await fixture(t);
  const focus=await frame(f,'focus');
  await f.page().locator('#key').evaluate(el=>el.replaceWith(el.cloneNode()));
  f.send(focus);
  assert.equal((await f.next()).attempt,1);
  await f.page().locator('#key').fill('不同的词');
  assert.equal((await f.next()).result.status,'cua_target_changed');
  assert.deepEqual(f.seen,[home]);
});

test('原搜索页刷新后抛弃整份旧文档，仅用新控件重新定位',{timeout:13000},async t=>{
  const f=await fixture(t);
  const first=await frame(f,'focus');
  await f.page().reload();
  f.send(first);
  assert.deepEqual(await f.next(),{event:'retry',platform:'JD',attempt:1});
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  assert.equal((await f.next()).result.status,'results_observed');
  assert.deepEqual(f.seen.slice(0,2),[home,home]);
  assert.equal(f.seen.length,3);
  assert.match(new URL(f.seen[2]).searchParams.get('proof'),/^FI+S$/);
});

test('商品卡片被替换后只重新识别原商品，不能自动打开新货号',{timeout:14000},async t=>{
  const f=await fixture(t);
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  const {result}=await f.next();
  f.send({...query,url:result.candidates[0].url});
  const first=await frame(f,'product');
  await f.page().locator('a').evaluate(el=>{
    el.insertAdjacentHTML('beforebegin','<a href="https://item.jd.com/920.html">其它型号</a>');
    el.replaceWith(el.cloneNode(true));
  });
  f.send(first);
  assert.deepEqual(await f.next(),{event:'retry',platform:'JD',attempt:1});
  f.send(await frame(f,'product'));
  assert.equal((await f.next()).result.status,'results_observed');
  assert.equal(f.seen.length,3);
  assert.equal(new URL(f.seen[2]).pathname,'/919.html');
});

test('京东固定登录面板盖住搜索区时暂停，解除后普通京豆提示和设备名称不会再拦住搜索',{timeout:15000},async t=>{
  const homepage='<title>京东(JD.COM)-正品低价、品质保障、配送及时、轻松购物！</title>'+
    '<p>你好，请登录 免费注册 登录可得66京豆</p>'+searchForm+
    '<main>扫码登录设备 免登录测试设备 '+ '商品 '.repeat(1000)+'</main>'+
    '<section id="panel" style="position:fixed;inset:0;z-index:10;background:white">'+
    '<strong>登录可得66京豆</strong><h2>手机扫码安全登录</h2>支持 京东APP 微信扫一扫 查看教程'+
    '<button>密码登录</button><button>短信登录</button></section>';
  const f=await fixture(t,{homepage});
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'sign_in_requested'});
  assert.deepEqual(f.seen,[home]);
  const original=f.page();
  await original.locator('#panel').evaluate(el=>el.remove());
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  const hit=await f.next();
  assert.equal(hit.event,'result',hit.reason);
  assert.equal(hit.result.status,'results_observed');
  assert.equal(hit.result.query,query.query);
  assert.equal(f.page(),original);
  assert.equal(f.seen.length,2);
});

test('用户解除登录后继续原任务，识别搜索按钮打开的新标签及小写路径',{timeout:15000},async t=>{
  const homepage='<div id="login">扫码登录</div>'+
    searchForm.replace('<form action="https://search.jd.com/Search"','<form target="_blank" action="https://search.jd.com/search"');
  const f=await fixture(t,{homepage});
  const gate=await f.next();
  assert.equal(gate.event,'gate');
  assert.equal(gate.reason,'sign_in_requested');
  const original=f.page();
  await original.locator('#login').evaluate(el=>el.remove());
  f.send(await frame(f,'focus'));
  f.send(await frame(f,'submit'));
  const hit=await f.next();
  assert.equal(hit.event,'result',hit.reason);
  assert.equal(hit.result.status,'results_observed');
  assert.equal(hit.result.query,query.query);
  assert.notEqual(f.page(),original);
  assert.equal(f.seen.length,2);
  assert.equal(new URL(f.seen[1]).pathname,'/search');
});

async function interruptSubmit(t) {
  const f=await fixture(t,{cua:true});
  f.send(await frame(f,'focus'));
  const click=await frame(f,'submit');
  const page=f.page();
  await page.evaluate(()=>document.body.insertAdjacentHTML('afterbegin','<div id="verify">请完成安全验证</div>'));
  f.send(click);
  const event=await f.next();
  assert.equal(event.event,'gate');
  assert.deepEqual(event,{event:'gate',platform:'JD',reason:'site_challenge'});
  assert.equal(page.isClosed(),false);
  return f;
}

test('定位提交按钮期间出现安全验证时交还页面，关闭后保留验证原因',{timeout:12000},async t=>{
  const f=await interruptSubmit(t);
  await f.page().close();
  const outcome=await f.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'site_challenge');
  assert.deepEqual(f.seen,[home]);
});

test('用户解除临时验证后再次请求视觉判断，丢弃旧坐标',{timeout:12000},async t=>{
  const f=await interruptSubmit(t);
  await f.page().evaluate(()=>{
    document.querySelector('#verify').remove();
    document.querySelector('#search').style.left='50px';
  });
  const renewed=await frame(f,'submit');
  assert.deepEqual(f.seen,[home]);
  f.send(renewed);
  const outcome=await f.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'results_observed');
  assert.equal(f.seen.length,2);
  assert.equal(new URL(f.seen[1]).searchParams.get('keyword'),query.query);
});

const assistFocus={event:'action',action:'stop',x:0,y:0,handoff:true};
for (const [name,change] of [
  ['请求缺字段',{y:undefined}],['额外授权',{handoff:true}],['坐标非零',{x:1}],['事件不符',{event:'vision'}],
]) test('京东拒绝重拍消息中'+name+'，不重新识别也不后台直搜',{timeout:9000},async t=>{
  const f=await fixture(t);
  await frame(f,'focus');
  f.send({event:'action',action:'recapture',x:0,y:0,...change});
  assert.equal((await f.next()).result.status,'cua_target_changed');
  assert.deepEqual(f.seen,[home]);
});

for (const [name,change] of [
  ['普通停止',{handoff:undefined}],['非布尔授权',{handoff:'true'}],
  ['坐标不为零',{y:1}],['字段不全',{x:undefined}],
  ['包含额外指令',{url:'https://www.jd.com/'}],['事件类型不符',{event:'other'}],
]) test('京东搜索框遇到'+name+'时直接停止，不接管、不输入、不后台直搜',{timeout:9000},async t=>{
  const f=await fixture(t);
  await frame(f,'focus');
  f.send({...assistFocus,...change});
  const outcome=await f.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'cua_stopped');
  assert.deepEqual(f.seen,[home]);
});

test('京东点击协助中出现站点验证，验证期间的点击无效，用户解除后点击原框可恢复',{timeout:12000},async t=>{
  const f=await fixture(t);
  await frame(f,'focus');
  const original=f.page();
  f.send(assistFocus);
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'cua_focus_help'});
  const help=f.page();
  await help.locator('#go').click();
  if (!help.isClosed()) await help.waitForEvent('close',{timeout:2000});
  await original.evaluate(()=>document.body.insertAdjacentHTML('afterbegin','<div id="verify">请完成安全验证</div>'));
  assert.deepEqual(await f.next(),{event:'gate',platform:'JD',reason:'site_challenge'});
  await original.locator('#key').click();
  await original.locator('#verify').evaluate(el=>el.remove());
  await original.waitForTimeout(650);
  assert.equal(await original.locator('#key').inputValue(),'');
  assert.deepEqual(f.seen,[home]);
  await original.locator('#key').click();
  f.send(await frame(f,'submit'));
  assert.equal((await f.next()).result.status,'results_observed');
  assert.equal(new URL(f.seen[1]).searchParams.get('keyword'),query.query);
});

for (const [description,action,status] of [
  ['越界坐标',click=>({...click,x:-1}),'cua_target_changed'],
  ['提交时误点输入框',click=>({...click,x:50}),'cua_target_changed'],
  ['视觉模型要求停止',()=>({event:'action',action:'stop',x:0,y:0}),'cua_stopped'],
]) {
  test('京东 CUA 遇到'+description+'时不回退到后台直搜',{timeout:12000},async t=>{
    const f=await fixture(t);
    f.send(await frame(f,'focus'));
    f.send(action(await frame(f,'submit')));
    const outcome=await f.next();
    assert.equal(outcome.event,'result');
    assert.equal(outcome.result.status,status);
    assert.deepEqual(outcome.result.candidates,[]);
    assert.deepEqual(f.seen,[home]);
  });
}

for (const [marker,reason] of [
  ['扫码登录','sign_in_requested'],['请完成安全验证','site_challenge'],['当前界面异常','page_interrupted'],
  ['访问过于频繁，请稍后再试','site_throttled'],['操作过于频繁，请完成安全验证','site_challenge'],
]) {
  test('京东首页出现'+marker+'时只交给用户，不拍摄登录或验证页',{timeout:12000},async t=>{
    const f=await fixture(t,{homepage:'<p>'+marker+'</p>'+searchForm});
    const event=await f.next();
    assert.equal(event.event,'gate');
    assert.deepEqual(event,{event:'gate',platform:'JD',reason});
    const foreground=f.page().bringToFront.mock.callCount();
    assert.ok(foreground>=1);
    await f.page().waitForTimeout(600);
    assert.equal(f.page().bringToFront.mock.callCount(),foreground);
    assert.equal(f.page().isClosed(),false);
    await f.page().close();
    const outcome=await f.next();
    assert.equal(outcome.event,'result');
    assert.equal(outcome.result.status,reason);
    assert.deepEqual(f.seen,[home]);
  });
}

test('显式关闭 CUA 后仍可按原查询直达京东搜索页',{timeout:12000},async t=>{
  const f=await fixture(t,{cua:false});
  const outcome=await f.next();
  assert.equal(outcome.event,'result');
  assert.equal(outcome.result.status,'results_observed');
  assert.equal(f.seen.length,1);
  const url=new URL(f.seen[0]);
  assert.equal(url.origin,'https://search.jd.com');
  assert.equal(url.searchParams.get('keyword'),query.query);
});
