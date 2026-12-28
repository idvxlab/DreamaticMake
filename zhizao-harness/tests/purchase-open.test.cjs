'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { once } = require('node:events');
const { randomUUID } = require('node:crypto');
const os = require('node:os');
const path = require('node:path');
const { createWorkbench } = require('../tools/m1-workbench.cjs');

const product = 'https://item.jd.com/123456789012.html';
const taobao = 'https://item.taobao.com/item.htm?id=100008';
const tmall = 'https://detail.tmall.com/item.htm?id=876';
const query = '微型齿轮 + 电机 150:1';
const args = {project:'fixture', action:'purchase_open', revision:2, id:'a'.repeat(32),
  item:0, platform:'JD', candidate:-1};

async function serve(t) {
  const calls = [], opened = [];
  const list = {revision:2,id:args.id,items:[
    {name:'微型齿轮电机',quantity:'1 个',query,channels:[{platform:'JD',status:'site_challenge',candidates:[]},
      {platform:'Taobao',status:'not_searched',candidates:[]}]},
    {name:'有源蜂鸣器',quantity:'2 只',query:'有源蜂鸣器',channels:[
      {platform:'Taobao',status:'candidates',candidates:[{title:'甲款',url:taobao},{title:'乙款',url:tmall}]},
      {platform:'JD',status:'candidates',candidates:[{title:'<img src=x onerror=alert(1)>',url:product}]}]},
    {name:'螺钉',quantity:'4 颗',query:'M3×8',channels:[{platform:'JD',status:'deferred',candidates:[]}]}
  ]};
  const state={project:'fixture',revision:2,status:'answer',purchase:list};
  const server = await createWorkbench({
    root:path.join(os.tmpdir(),randomUUID()),
    invoke:async argv=>{calls.push(argv);return state;},
    launchMarket:async target=>{opened.push(target); if (target===tmall) throw new Error('private detail');}
  });
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  t.after(()=>new Promise(resolve=>server.close(resolve)));
  const origin='http://127.0.0.1:'+server.address().port;
  const response=await fetch(origin);
  const token=response.headers.get('x-m1-token');
  await response.text();
  const post=(fields={},headers={})=>fetch(origin+'/api',{method:'POST',
    headers:{origin,'x-m1-token':token,'Content-Type':'application/json',...headers},
    body:JSON.stringify({...args,...fields})});
  return {origin,token,calls,opened,post,list,state};
}

test('采购跳转页沿用工作台会话，只在点击时请求平台',async t=>{
  const {origin,token,opened,calls}=await serve(t);
  const response=await fetch(origin+'/purchase?project=fixture&r=2');
  assert.equal(response.status,200);
  assert.equal(response.headers.get('x-m1-token'),token);
  assert.equal(response.headers.get('cache-control'),'no-store');
  assert.equal(response.headers.get('referrer-policy'),'no-referrer');
  const csp=response.headers.get('content-security-policy');
  assert.ok(csp.includes("script-src 'nonce-"+token+"'") && csp.includes("frame-ancestors 'none'"));
  const html=await response.text();
  assert.ok(html.includes('<script nonce="'+token+'"'));
  assert.doesNotMatch(html,/__M1_TOKEN__/);
  assert.deepEqual(opened,[]);
  assert.deepEqual(calls,[]);
});

test('真实采购页面点击搜索和商品详情，同版清单被替换后拒绝旧按钮',async t=>{
  const {chromium}=require(require.resolve('playwright',{
    paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
  }));
  const {origin,list,opened,calls}=await serve(t);
  list.items[0].next_query=query;
  list.items[0].query='旧版试排尺寸 14×32×34mm';
  list.items[0].previous_query=list.items[0].query;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:375,height:812}});
  page.setDefaultTimeout(5000);
  const external=[],errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  await page.route('**/*',route=>{
    const url=new URL(route.request().url());
    if (url.origin===origin) return route.continue();
    external.push(url.origin);
    return route.abort();
  });
  const url=origin+'/purchase?project=fixture&r=2&id='+list.id;
  await page.goto(url);
  const row=page.locator('#items > li').first();
  const jd=row.getByRole('button',{name:'去京东搜索'});
  await jd.waitFor();
  assert.equal(await page.locator('#items > li').count(),3);
  assert.equal(await row.locator('.query').innerText(),query);
  assert.match(await row.innerText(),/旧版试排尺寸/);
  assert.equal(await page.locator('a[href^="https://"],img').count(),0);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await jd.evaluate(b=>b.click());
  assert.equal(calls.length,1);
  assert.deepEqual(opened,[]);
  await jd.click();
  await row.getByText(/已请求在专用浏览器打开京东搜索页/).waitFor();
  await row.getByRole('button',{name:'去淘宝搜索'}).click();
  await row.getByText(/已请求在专用浏览器打开淘宝搜索页/).waitFor();
  const next=page.locator('#items > li').nth(1);
  await next.locator('summary').click();
  await next.getByText('<img src=x onerror=alert(1)>',{exact:true}).waitFor();
  await next.getByRole('button',{name:'查看京东商品'}).click();
  await next.getByText(/已请求在专用浏览器打开京东商品页/).waitFor();
  assert.deepEqual(opened,['https://search.jd.com/Search?keyword='+encodeURIComponent(query),
    'https://s.taobao.com/search?q='+encodeURIComponent(query),product]);
  list.id='f'.repeat(32);
  await jd.click();
  await row.getByText(/采购清单或项目版本已变化/).waitFor();
  await page.goto(url);
  await page.locator('#retry').waitFor();
  assert.equal(await page.locator('#items > li').count(),0);
  assert.equal(opened.length,3);
  assert.deepEqual(external,[]);
  assert.deepEqual(errors,[]);
});

test('未核实的物料仍可按搜索词跳转，直达仅取清单指定平台的商品',async t=>{
  const {post,opened,calls}=await serve(t);
  for(const fields of [{},{platform:'Taobao'},{item:2},{item:1,candidate:0},{item:1,platform:'Taobao',candidate:0}]) {
    const response=await post(fields);
    assert.equal(response.status,200);
    assert.deepEqual(await response.json(),{status:'opened'});
  }
  assert.deepEqual(opened,['https://search.jd.com/Search?keyword='+encodeURIComponent(query),
    'https://s.taobao.com/search?q='+encodeURIComponent(query),
    'https://search.jd.com/Search?keyword='+encodeURIComponent('M3×8'),product,taobao]);
  assert.equal(calls.length,opened.length);
  for(const argv of calls) assert.deepEqual(argv,['--project','.runs/m1/fixture','m1','status']);
  const failure=await post({item:1,platform:'Taobao',candidate:1});
  assert.equal(failure.status,503);
  assert.equal(opened.at(-1),tmall);
  assert.doesNotMatch(await failure.text(),/private detail/);
});

test('过期选型允许用户只读查看原商品，入口按清单和索引重新验证',async t=>{
  const {post,opened,list}=await serve(t);
  const channel=list.items[1].channels[0];
  channel.stale=true;
  channel.last_status='cua_target_changed';
  Object.assign(channel.candidates[0],{stale:true,observed_at:'2026-12-01T00:00:00Z'});
  assert.equal((await post({item:1,platform:'Taobao',candidate:0})).status,200);
  assert.deepEqual(opened,[taobao]);
  channel.candidates[0].url=taobao+'&redirect=unknown';
  assert.equal((await post({item:1,platform:'Taobao',candidate:0})).status,409);
  assert.deepEqual(opened,[taobao]);
});

test('拒绝伪造目标、错误令牌、跨项目、正在运行和已替换的清单',async t=>{
  const {post,opened,calls,state,list}=await serve(t);
  for (const headers of [{origin:'https://other.example'},{'x-m1-token':'bad'}])
    assert.equal((await post({},headers)).status,403);
  for (const extra of [{url:product},{query:'replacement'},{project:'../other'},{platform:'Amazon'},
    {id:'../escape'},{revision:-1},{revision:'2'},{item:-1},{item:'1'},{item:1.5},
    {candidate:-2},{candidate:'0'},{candidate:undefined}])
    assert.equal((await post(extra)).status,400);
  assert.equal(calls.length,0);
  for(const pos of [{project:'other'},{revision:3},{id:'b'.repeat(32)},{item:8},
    {item:2,platform:'Taobao'},{candidate:0},{item:1,candidate:1}])
    assert.equal((await post(pos)).status,409);
  assert.ok((await post({item:1})).ok);
  list.id='f'.repeat(32);
  assert.equal((await post({item:1})).status,409);
  list.id=args.id;
  list.revision=3;
  assert.equal((await post()).status,409);
  list.revision=2;
  state.work={status:'running'};
  assert.equal((await post()).status,409);
  state.work=null;
  state.purchase=null;
  assert.equal((await post()).status,409);
  assert.equal(opened.length,1);
});

test('平台地址与搜索词再次校验，不向浏览器发送私密信息或站外地址',async t=>{
  const {post,opened,list}=await serve(t);
  for (const value of ['','账号 abc','cookie abc','12345678901','https://example.com','A'.repeat(105),'test&extra=1']) {
    list.items[0].query=value;
    assert.equal((await post()).status,409);
  }
  const jd=list.items[1].channels[1];
  for (const url of [taobao,'https://item.jd.com/123.html?ref=tracking','https://item.jd.com.evil.test/123.html',
      'https://www.pololu.com/product/123/specs','https://cart.jd.com/123.html','http://item.jd.com/123.html',
      'https://user:password@item.jd.com/123.html','file:///c:/test']) {
    jd.candidates[0].url=url;
    assert.equal((await post({item:1,candidate:0})).status,409);
  }
  jd.candidates[0].url=product;
  jd.status='site_challenge';
  assert.equal((await post({item:1,candidate:0})).status,409);
  list.items[1].channels[0].candidates[0].url=tmall+'&tracking=token';
  assert.equal((await post({item:1,candidate:0,platform:'Taobao'})).status,409);
  assert.deepEqual(opened,[]);
});
