'use strict';

// In-memory Playwright-shaped pages only. No browser launch or real requests.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {PassThrough}=require('node:stream');
const path=require('node:path'),vm=require('node:vm');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const resolver=require('../tools/market-browser.cjs');
const original=resolver.resolveBrowser;
resolver.resolveBrowser=async()=>({profile:path.join(__dirname,'unused-guard-fixture')});
const {pageGate,runSession}=require('../tools/market-check.cjs');
resolver.resolveBrowser=original;
const {watcher}=require('../tools/market-wait.cjs');

test('明确的账号异常、平台限制和普通界面异常分别处理，登录入口不触发交接',()=>{
  for (const host of ['www.jd.com','passport.jd.com','login.taobao.com','detail.tmall.com']) {
    const url='https://'+host+'/';
    for (const message of ['您的账号已被冻结','账 户存在安 全风 险','帐户出现异常','账号已被限制登录']) {
      assert.equal(pageGate(url,'请完成安全验证',message),'account_abnormal');
    }
    assert.equal(pageGate(url,'扫码登录','当前网络环境存在风险'),'restricted');
    assert.equal(pageGate(url,'访问受限','请登录'),'restricted');
  }
  assert.equal(pageGate('https://www.jd.com/','京东','你好，请登录 账号安全'),null);
  assert.equal(pageGate('https://www.taobao.com/','淘宝','你好，请登录 免费注册'),null);
  assert.equal(pageGate('https://www.jd.com/','京东','当前页面异常，请刷新或切换账户试试'),'site_page_error');
  assert.equal(pageGate('https://www.jd.com/','京东','访问过于频繁'),'site_throttled');
  assert.equal(pageGate('https://www.taobao.com/','淘宝','请完成安全验证'),'site_challenge');
});

test('长商品列表上的账号弹窗优先于验证框，隐藏弹窗不算当前风险',()=>{
  const visible={innerText:'账号异常',getClientRects:()=>[{}],checkVisibility:()=>true};
  const hidden={...visible,checkVisibility:()=>false};
  const frame={src:'https://verify.jd.com/verify',offsetWidth:100,offsetHeight:100};
  const run=dialog=>vm.runInNewContext('('+pageGate.toString()+')()',{
    URL,location:{href:'https://www.jd.com/'},getComputedStyle:()=>({visibility:'visible'}),
    document:{title:'京东',body:{innerText:'商品'.repeat(4000)},
              querySelectorAll:s=>s.startsWith('iframe')?[frame]:[dialog]},
  });
  assert.equal(run(visible),'account_abnormal');
  assert.equal(run(hidden),'site_challenge');
});

for (const [platform,url,warning,reason] of [
  ['JD','https://item.jd.com/123.html','账号当前异常','account_abnormal'],
  ['Taobao','https://item.taobao.com/item.htm?id=123','访问已受限','restricted'],
]) test(platform+' 阻断后不重试、不截图、不提交第二个请求',{timeout:4000},async t=>{
  const ctx=new EventEmitter(),page=new EventEmitter(),events=[],sent=[];
  let front=0,observed=0;
  const main={page:()=>page,childFrames:()=>[]};
  Object.assign(page,{
    context:()=>ctx,mainFrame:()=>main,isClosed:()=>false,url:()=>sent.at(-1),
    async goto(target) {
      sent.push(target);
      ctx.emit('response',{frame:()=>main,request:()=>({isNavigationRequest:()=>true}),
        status:()=>429,ok:()=>false,url:()=>target});
    },
    async evaluate(fn) {
      assert.equal(fn,pageGate);
      observed++;
      return pageGate(url,'请完成安全验证',warning+' 账号标识不外传');
    },
    async bringToFront(){front++;},async close(){},async waitForTimeout(){assert.fail('no retry');},
  });
  Object.assign(ctx,{pages:()=>[page],newPage:async()=>page,close:async()=>{}});
  const launch=t.mock.method(chromium,'launchPersistentContext',async()=>ctx);
  const input=new PassThrough(),row={platform,url,discovery:true,query:'shaft',visualWait:true};
  const run=runSession(input,event=>{
    events.push(event);
    if (event.event==='result') {
      if (events.length===2) input.write(JSON.stringify({...row,query:'other'})+'\n');
      else input.end();
    }
  },500);
  input.write(JSON.stringify(row)+'\n');
  await run;
  assert.deepEqual(sent,[url]);
  assert.equal(front,1);
  assert.equal(observed,1);
  assert.equal(launch.mock.callCount(),1);
  assert.deepEqual(events,[{event:'gate',platform,reason},
    ...['shaft','other'].map(query=>({event:'result',result:{platform,query,status:reason,candidates:[]}}))]);
});

test('观察等待中出现限制时不会向模型发送状态截图',async()=>{
  const wait=watcher({platform:'JD',visualWait:true,observeMs:0,notify:()=>{},
    decide:()=>assert.fail('model requested')});
  const page={evaluate:()=>assert.fail('DOM inspected')};
  assert.equal(await wait.check(page,async()=>false,{busy:true}),'recheck');
});
