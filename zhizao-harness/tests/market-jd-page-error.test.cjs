// In-memory documents and request receipts only. No browser, model, real
// profile or network is used, including the exercise of the session loop.
const {test}=require('node:test'),assert=require('node:assert/strict');
const {EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const root=fs.mkdtempSync(path.join(os.tmpdir(),'jd-notice-'));
const profile=path.join(root,'chrome-profile');
fs.mkdirSync(profile);
fs.writeFileSync(path.join(root,'procurement-platforms.json'),JSON.stringify({profile}));
const before=process.env.ZHIZAO_WEB_STATE;
process.env.ZHIZAO_WEB_STATE=root;
const {pageGate,runSession}=require('../tools/market-check.cjs');
if (before===undefined) delete process.env.ZHIZAO_WEB_STATE;
else process.env.ZHIZAO_WEB_STATE=before;
test.after(()=>{
  assert.equal(path.dirname(fs.realpathSync(root)),fs.realpathSync(os.tmpdir()));
  fs.rmSync(root,{recursive:true,force:true});
});

const home='https://www.jd.com/',list='https://search.jd.com/Search?keyword=shaft',detail='https://item.jd.com/123.html';
const message='当前页面异常，请刷新或切换账户试试';
const pause={event:'gate',platform:'JD',reason:'site_page_error'};
test('京东明确异常优先于登录页标题，不替代真实验证、限流或其它站点的提示',()=>{
  assert.equal(pageGate(home,'京东登录',message),pause.reason);
  assert.equal(pageGate('https://passport.jd.com/login','京东用户登录',message),pause.reason);
  assert.equal(pageGate(list,'','商品'.repeat(2000)+'当前页面异常, 请刷 新\n或切换账号试试'),pause.reason);
  assert.equal(pageGate(detail,'',message+' 请完成安全验证'),'site_challenge');
  assert.equal(pageGate(home,'',message+' 操作过于频繁'),'site_throttled');
  assert.equal(pageGate(home,'京东用户登录',''),'sign_in_requested');
  assert.equal(pageGate(home,'','当前页面异常'),'page_interrupted');
  assert.equal(pageGate('https://www.taobao.com/','',message),'page_interrupted');
  assert.equal(pageGate(home,'','切换账号 查看订单'),null);
});

function classify(href,title,innerText,{dialogs=[],center=null}={}) {
  // Serialization mirrors evaluate(pageGate), without importing a DOM library.
  return vm.runInNewContext('('+pageGate.toString()+')()',{
    URL,location:{href},innerWidth:1024,innerHeight:768,
    document:{title,body:{innerText},elementFromPoint:()=>center,
      querySelectorAll:selector=>selector.startsWith('iframe')?[]:dialogs},
    getComputedStyle:el=>({visibility:'visible',position:el.position || 'static'}),
  });
}

const homeTitle='京东(JD.COM)-正品低价、品质保障、配送及时、轻松购物！';
const loginMethods='登录可得66京豆\n手机扫码安全登录\n支持 京东APP 微信扫一扫 查看教程\n密码登录 短信登录';
const layer=(innerText,extra={})=>({innerText,getClientRects:()=>[{}],...extra});
test('京东首页的登录方式组合可识别，安全验证与页面异常优先',()=>{
  const text='你好，请登录\n免费注册\n商品 搜索\n'+loginMethods;
  assert.equal(classify(home,homeTitle,text),'sign_in_requested');
  assert.equal(classify(home,homeTitle,text,{dialogs:[layer(loginMethods,{checkVisibility:()=>false})]}),null);
  assert.equal(pageGate(home,homeTitle,text),'sign_in_requested');
  assert.equal(classify(home,homeTitle,text+' 请完成安全验证'),'site_challenge');
  assert.equal(classify(home,homeTitle,text+' '+message),'site_page_error');
  for (const title of ['京东登录','京东欢迎登录','京东用户登录','欢迎登录京东'])
    assert.equal(classify(home,title,''),'sign_in_requested');
});
test('京东长列表、商品详情中的当前弹窗独立判断，忽略隐藏弹窗与分散的商品文字',()=>{
  const body='京东 商品'.repeat(1000);
  const split=loginMethods.replace('手机扫码安全登录','手机 扫码\n安全\u200b登录');
  const panel=layer(split,{position:'fixed'});
  for (const href of [home,list,detail]) {
    assert.equal(classify(href,'京东',body,{dialogs:[layer(split)]}),'sign_in_requested');
    assert.equal(classify(href,'京东',body,{center:{parentElement:panel}}),'sign_in_requested');
    assert.equal(classify(href,'京东',body,{dialogs:[layer(split,{checkVisibility:()=>false})]}),null);
    assert.equal(classify(href,'京东',body,{dialogs:[layer('手机扫码安全登录'),layer('密码登录 短信登录')]}),null);
    assert.equal(classify(href,'京东',body,{center:layer(split)}),null);
  }
});
test('登录奖励、普通登录入口和登录设备商品不会触发交接，单行扫码提示仍会暂停',()=>{
  for (const href of [home,list,detail]) {
    assert.equal(classify(href,homeTitle,'你好，请登录 免费注册 我的订单 登录可得66京豆'),null);
    assert.equal(classify(href,'京东 免登录测试设备','扫码登录设备 支持密码登录和短信登录'),null);
    assert.equal(classify(href,'京东登录设备','密码登录 短信登录 登录可得66京豆'),null);
    assert.equal(classify(href,homeTitle,'扫码登录领优惠券'),null);
    assert.equal(classify(href,homeTitle,'扫码登录\n搜索'), 'sign_in_requested');
  }
  assert.equal(classify(detail,'京东用户登录设备','操作说明\n'+loginMethods),null);
  assert.equal(classify('https://www.taobao.com/','淘宝网',loginMethods),null);
});
for (const url of [home,list,detail]) test('京东页面异常只交接一次，原操作不重发 '+new URL(url).host,
  {timeout:5000},async t=>{
    const ctx=new EventEmitter(),page=new EventEmitter(),sent=[],events=[];
    let blocked=true,closed=false,raised=0,observed=0,childChecks=0;
    const child={
      url:()=>'https://passport.jd.com/notice',
      frameElement:async()=>({evaluate:async()=>true,dispose:async()=>{}}),
      evaluate:async fn=>{
        assert.equal(fn,pageGate);
        childChecks++;
        return classify(child.url(),'京东登录',message);
      },
    };
    const main={page:()=>page,childFrames:()=>url===home && blocked?[child]:[]};
    Object.assign(page,{
      context:()=>ctx,url:()=>sent.at(-1) || 'about:blank',mainFrame:()=>main,
      title:async()=>'联轴器',isClosed:()=>closed,close:async()=>{closed=true;},
      bringToFront:async()=>{raised++;},
      async goto(target) {
        sent.push(target);
        const request={isNavigationRequest:()=>true};
        ctx.emit('response',{frame:()=>main,request:()=>request,ok:()=>true,status:()=>200,url:()=>target});
      },
      async evaluate(fn) {
        if (fn===pageGate) {
          observed++;
          return classify(url,url===home?'京东登录':'京东',blocked && url!==home?message:'');
        }
        assert.ok(!blocked,'no visual observations while the notice is present');
        assert.equal(fn.name,'inspectStatus');
        return {};
      },
      locator:selector=>({evaluateAll:async()=>{
        assert.ok(!blocked);
        if (url===list) return [{href:detail,text:'联轴器'}];
        return selector.includes('sku-name')?['联轴器']:[];
      }}),
      async waitForTimeout() {
        if (observed>=2) {
          if (url===home) closed=true;
          else blocked=false;
        }
        await new Promise(resolve=>setTimeout(resolve,25));
      },
    });
    Object.assign(ctx,{pages:()=>[page],newPage:async()=>page,close:async()=>{}});
    t.mock.method(chromium,'launchPersistentContext',async()=>ctx);
    // Model a search that has already been submitted. Home uses the real
    // stableSearch branch, detail uses the direct item navigation branch.
    if (url===list) t.mock.method(require('../tools/market-cua.cjs'),'navigate',async p=>{
      await p.goto(list);
      return p;
    });
    const input=new PassThrough();
    const row={platform:'JD',discovery:true,visualWait:true,query:'shaft'};
    if (url===detail) row.url=detail;
    const run=runSession(input,event=>{
      events.push(event);
      if (event.event==='result') {
        if (url===home && events.length===2) input.write(JSON.stringify({...row,query:'other'})+'\n');
        else input.end();
      }
    },1600);
    input.write(JSON.stringify(row)+'\n');
    await run;
    assert.deepEqual(sent,[url]);
    assert.deepEqual(events[0],pause);
    assert.equal(raised,url===home?2:1,'one handoff in addition to opening the home tab');
    if (url===home) {
      assert.ok(childChecks>=2);
      assert.deepEqual(events.slice(1).map(e=>e.result.status),[pause.reason,pause.reason]);
    } else {
      assert.equal(events.length,2);
      assert.equal(events[1].result.status,'results_observed');
      assert.equal(events[1].result.candidates[0].url,detail);
    }
  });
