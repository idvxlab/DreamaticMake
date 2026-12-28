'use strict';
// Exercise the extension's own session against an in-memory tab and review
// transport. No wall-clock sleeps, browser, network, credentials or model.
const test = require('node:test');
const assert = require('node:assert/strict');
require('../tools/visual-extension/session.js');
const make = globalThis.zhizaoSession;
delete globalThis.zhizaoSession;
const query = '微型电机 12V';
const home = 'https://www.jd.com/';
const list = 'https://search.jd.com/Search?keyword=' + encodeURIComponent(query);
const item = 'https://item.jd.com/345.html';
const field = {x:60,y:60,width:350,height:45};
const submit = {x:420,y:60,width:90,height:45};
const click = {action:'click',x:155,y:28};
const input = {action:'input_query',query,x:55,y:28};
const copy = value => structuredClone(value);
const hint = n => Buffer.from('public image ' + n).toString('base64');

function fixture(...commands) {
  const f = {
    clock:0, tab:{url:home,active:true,loading:false},
    screen:{doc:'doc1',view:{width:1920,height:1080,version:'v1',regions:[submit],inputBox:field}},
    shots:0, checks:[], sent:[], actions:[], acks:[], backs:[], recoveries:[], pauses:[], delays:[], polls:0,
    jump(url,doc='doc2') {
      f.tab.url=url;
      f.screen.doc=doc;
      f.screen.view.version='v-'+doc;
    }
  };
  const io=f.io={
    now:()=>f.clock,
    sleep:async ms=>{
      if (f.delays.length>1600) assert.fail('unbounded wait');
      f.clock+=ms;
      f.delays.push(ms);
      f.onDelay?.(ms);
    },
    pause:reason=>f.pauses.push(reason),
    keepAlive:async()=>f.onHold?f.onHold():f.session.stop(),
    tab:async()=>copy(f.tab),
    inspect:async doc=>{f.checks.push(doc);return copy(f.screen);},
    badge:()=>{},
    snap:async view=>{
      const n=++f.shots;
      const shot={ok:true,width:640,height:360,png:hint(n)};
      f.onSnap?.(n,shot,view);
      return shot;
    },
    act:async(doc,r)=>{
      f.actions.push({doc,...r});
      return f.onAct?f.onAct(r):{result:'applied'};
    },
    back:async(doc,from,to,term,reason)=>{
      f.backs.push([doc,from,to]);
      return f.onBack?f.onBack(term,reason):'applied';
    },
    post:async(op,data)=>{
      if(op==='recover') {
        f.recoveries.push(copy(data));
        return f.onRecover?f.onRecover(data):{status:'manual',serial:data.serial,version:data.version};
      }
      if(op==='poll') {
        f.polls++;
        return f.onPoll();
      }
      assert.equal(op,'step');
      if ('result' in data) {
        f.acks.push(copy(data));
        f.onAck?.(data);
        return {status:f.sent.length<commands.length?'observed':'incomplete',serial:data.serial};
      }
      f.sent.push(copy(data));
      const serial=data.serial+1, command=commands[f.sent.length-1];
      const response=command?{serial,status:'proposal',command:{version:'proposal-'+serial,...command}}:
        {serial,status:'incomplete'};
      return f.onDecide?.(response) ?? response;
    }
  };
  f.session=make(io,query);
  f.run=()=>f.session.run();
  return f;
}

test('模型等待期间失焦，恢复后作废旧点击，只有新的观察可以执行',async()=>{
  for (const immediately of [false,true]) {
    const f=fixture(click,input);
    let proposal;
    f.onDecide=reply=>{
      if(reply.serial===1) {
        proposal=reply;
        return {status:'pending'};
      }
    };
    f.onPoll=()=>{
      if(f.polls===1) {
        f.session.hold('focus');
        f.session.hold('private');
        if(immediately) f.session.resume();
        return {status:'pending'};
      }
      return proposal;
    };
    f.onHold=()=>f.session.resume();
    await f.run();
    assert.deepEqual(f.pauses,['focus']);
    assert.equal(f.polls,2);
    assert.deepEqual(f.sent.map(p=>p.serial),[0,1]);
    assert.deepEqual(f.acks,[
      {serial:1,version:'proposal-1',result:'stale'},
      {serial:2,version:'proposal-2',result:'applied'}
    ]);
    assert.deepEqual(f.actions.map(c=>c.action),['input_query']);
  }
});

test('截帧期间切换文档、商品、视口、遮罩或参数时丢掉旧帧，拒绝跨页拼接',async()=>{
  for (const change of [
    f=>{f.screen.doc='replacement';}, f=>{f.screen.view.version='v2';},
    f=>{f.tab.url=item;}, f=>{f.screen.view.height=1010;},
    f=>{f.screen.view.regions=[];}, f=>{f.screen.view.inputBox={...field,x:50};},
    f=>{f.screen.view.table={selected:'12V'};}
  ]) {
    const f=fixture();
    f.onSnap=n=>{if(n===1) change(f);};
    await f.run();
    assert.equal(f.shots,2);
    assert.deepEqual(f.sent.map(p=>p.png),[hint(2)]);
    assert.equal(f.sent[0].serial,0);
    assert.deepEqual(f.actions,[]);
  }
});

test('截帧后发现验证码、需登录或失焦，本地暂停，重新观察正常页才发图',async()=>{
  for (const reason of ['site_challenge','sign_in_requested','private','site_page_error','focus']) {
    const f=fixture(click);
    f.onSnap=n=>{
      if(n!==1) return;
      if(reason==='focus') f.tab.active=false;
      else f.screen.view={gate:reason};
    };
    const clean=copy(f.screen);
    f.onHold=()=>{
      assert.ok(f.session.isHeld());
      assert.deepEqual(f.sent,[]);
      assert.deepEqual(f.actions,[]);
      f.tab.active=true;
      f.screen=copy(clean);
      f.jump(home,'after-login');
      f.session.resume();
    };
    await f.run();
    assert.deepEqual(f.pauses,[reason]);
    assert.deepEqual(f.sent,[{serial:0,public:true,width:640,height:360,png:hint(2)}]);
    assert.equal(f.actions[0].doc,'after-login');
  }
});

test('看到登录弹窗、缺帧或准备超时安全暂停，未自行尝试验证码或关闭页面',async()=>{
  for(const reason of ['sign_in_requested','frame','not_ready']){
    const f=fixture(input);
    if(reason==='sign_in_requested') f.screen.view={gate:reason};
    if(reason==='frame') f.onSnap=(_n,s)=>{s.ok=false;};
    if(reason==='not_ready') f.screen.view={waiting:'unknown'};
    assert.equal((await f.run()).status,'interrupted');
    assert.deepEqual(f.pauses,[reason]);
    assert.equal(f.shots,reason==='frame'?1:0);
    assert.deepEqual(f.sent,[]);
    assert.deepEqual(f.actions,[]);
    if(reason==='not_ready') assert.ok(f.clock>30000 && f.clock<33000);
  }
});

test('慢加载超过 30 秒及短暂无控件均能自行恢复，不重复发送画面或误报失败',async()=>{
  const f=fixture(input), original=copy(f.screen), updates=[];
  f.io.waiting=kind=>updates.push(kind);
  f.tab.loading=true;
  f.onDelay=()=>{
    if(f.clock>=45000) {
      f.tab.loading=false;
      f.screen.view={waiting:'layout'};
    }
    if(f.clock>=63000) f.screen=copy(original);
  };
  assert.equal((await f.run()).status,'incomplete');
  assert.deepEqual(f.pauses,[]);
  assert.deepEqual(updates,['loading','layout','ready']);
  assert.equal(f.actions.length,1);
  assert.equal(f.shots,1);
  assert.equal(f.sent.length,1);
});

test('持续骨架、未知布局和空白分别暂停，等待进度只按状态变化汇报',async()=>{
  for(const [hint,seconds,reason] of [['loading',90,'loading_timeout'],['layout',30,'unsupported_layout'],
                                    ['unknown',30,'not_ready']]){
    const f=fixture(input), updates=[];
    f.screen.view=hint==='loading'?{loading:true}:{waiting:hint};
    f.io.waiting=kind=>updates.push(kind);
    assert.equal((await f.run()).status,'interrupted');
    assert.deepEqual(updates,[hint]);
    assert.deepEqual(f.pauses,[reason]);
    assert.ok(f.clock>=seconds*1000 && f.clock<seconds*1000+2500);
    assert.equal(f.shots,0);
    assert.deepEqual(f.sent,[]);
    assert.deepEqual(f.actions,[]);
  }
});

test('交替骨架和无控件的累计等待有上限，限频与页面异常不自动请求或重试',async()=>{
  const f=fixture(input);
  f.tab.loading=true;
  f.onDelay=()=>{f.tab.loading=!f.tab.loading;f.screen.view={waiting:'layout'};};
  assert.equal((await f.run()).status,'interrupted');
  assert.equal(f.pauses.length,1);
  assert.ok(f.clock>=120000 && f.clock<=122000);
  assert.equal(f.shots,0);
  for(const gate of ['site_page_error','site_throttled','sign_in_requested','site_challenge']){
    const g=fixture(input);
    g.tab.loading=true;
    g.screen.view={gate};
    assert.equal((await g.run()).status,'interrupted');
    assert.deepEqual(g.pauses,[gate]);
    assert.ok(g.clock<2000);
    assert.equal(g.shots,0);
    assert.deepEqual(g.sent,[]);
  }
});

test('模型返回后再验证文档、页面、选型和窗口状态，旧提议一律作废',async()=>{
  for (const change of [
    f=>{f.screen.doc='new';}, f=>{f.tab.url=item;}, f=>{f.screen.view.version='v-new';},
    f=>{f.tab.loading=true;}, f=>{f.screen.view.loading=true;}, f=>{f.screen.view.table={selected:'24V'};},
    f=>{f.tab.active=false;}, f=>{f.screen.view={gate:'site_challenge'};},
    f=>{f.io.inspect=async()=>null;}
  ]) {
    const f=fixture(click);
    f.onDecide=()=>{change(f);};
    await f.run();
    assert.deepEqual(f.actions,[]);
    assert.deepEqual(f.acks,[{serial:1,version:'proposal-1',result:'stale'}]);
  }
});

test('只允许指定目的地和唯一原始检索词，域名伪装、重复关键词或错误关键词不送审',async()=>{
  for(const url of ['https://www.jd.com.evil.invalid/','https://www.jd.com@evil.invalid/',
    'http://item.jd.com/1234.html','https://pay.jd.com/', 'https://item.jd.com/1234.html/checkout',
    'https://www.jd.com/account', 'https://search.jd.com/Search?q=test',
    list+'&keyword='+encodeURIComponent(query),list+'x']){
    const f=fixture(click);
    f.tab.url=url;
    await f.run();
    assert.equal(f.shots,0);
    assert.deepEqual(f.checks,[]);
    assert.deepEqual(f.sent,[]);
    assert.deepEqual(f.actions,[]);
    assert.deepEqual(f.pauses,[url.startsWith('https://search.jd.com/')?'unexpected_query':'outside_scope']);
  }
  for(const bad of ['',' ','https://evil.invalid','a//b','token23','密码 01','电话 13800138000','a'.repeat(99)])
    assert.throws(()=>make({},bad),/Invalid search/);
});

test('截帧尺寸或数据不合法时在本地暂停，未交给模型',async()=>{
  for(const bad of [{width:0},{height:-1},{width:640.25},{height:'360'},{width:1601},{height:901},
    {png:null},{png:''},{png:'x'.repeat(1200001)}]){
    const f=fixture(input);
    f.onSnap=(_n,shot)=>Object.assign(shot,bad);
    await f.run();
    assert.deepEqual(f.pauses,['frame']);
    assert.deepEqual(f.sent,[]);
    assert.deepEqual(f.actions,[]);
  }
});

test('已停任务或等待模型期间到期，不再向本地服务轮询也不重新提交',async()=>{
  for(const stop of [true,false]) {
    const f=fixture(input);
    f.onDecide=()=>({status:'pending'});
    f.onDelay=ms=>{
      assert.equal(ms,350);
      if(stop) f.session.stop();
      else f.clock=1200000;
    };
    await assert.rejects(f.run(),/Review ended/);
    assert.equal(f.polls,0);
    assert.equal(f.sent.length,1);
    assert.deepEqual(f.actions,[]);
    assert.deepEqual(f.acks,[]);
  }
});

test('返回、滚动和等待期间暂停后旧回执失效，未知返回结果不重试',async()=>{
  for(const action of ['back','scroll_up','scroll_down','wait']){
    const f=fixture({action});
    f.tab.url=list;
    const during=()=>{
      f.session.hold('focus');
      f.session.resume();
    };
    f.onBack=()=>{during();return 'applied';};
    f.onAct=()=>{during();return {result:'applied'};};
    f.onDelay=ms=>{if(ms===900) during();};
    await f.run();
    assert.deepEqual(f.pauses,['focus']);
    assert.deepEqual(f.acks.map(a=>a.result),['stale']);
    assert.equal(f.backs.length,Number(action==='back'));
    assert.equal(f.actions.length,Number(action.startsWith('scroll_')));
  }
  const f=fixture({action:'back'});
  f.tab.url=list;
  f.onBack=()=>undefined;
  await f.run();
  assert.deepEqual(f.acks.map(a=>a.result),['interrupted']);
  assert.equal(f.backs.length,1);
});

test('缩放后按像素中心换算坐标，送审包不携带浏览器内部信息，模型无法改写输入',async()=>{
  const f=fixture(input,{...click,query:'另一个词',url:'https://evil.invalid/'});
  f.screen.view.privateNote='hidden';
  f.onAct=r=>{
    if (r.action==='input_query') return {result:'applied'};
    f.jump(list);
    return {result:'applied',effect:{kind:'submit'}};
  };
  await f.run();
  assert.deepEqual(f.sent,[0,1].map(n=>({serial:n,public:true,width:640,height:360,png:hint(n+1)})));
  assert.deepEqual(f.actions,[
    {doc:'doc1',version:'v1',action:'input_query',x:166,y:85,query},
    {doc:'doc1',version:'v1',action:'click',x:466,y:85,query}
  ]);
  assert.deepEqual(f.checks,[undefined,'doc1','doc1',undefined,'doc1','doc1',undefined,undefined]);
  assert.equal(f.acks[1].result,'applied');
});

test('搜索和商品跳转必须到达正确的新文档，旧页再稳定也不送审，不透传目标网址',async()=>{
  for(const submit of [true,false]){
    const f=fixture(click,{action:'wait'});
    f.tab.url=submit?home:list;
    const target=submit?list:item;
    const effect=submit?{kind:'submit'}:{kind:'product',url:item};
    f.onAct=()=>({result:'applied',effect});
    f.onDelay=()=>{
      if(f.clock>=1600) f.tab.url=target; // the URL commits before the document
      if(f.clock>=4000) f.jump(submit?list:'https://item.jd.com/678.html','other');
      if(f.clock>=6400) f.jump(target,'right');
    };
    f.onAck=ack=>{
      if(ack.serial!==1) return;
      assert.equal(ack.result,'applied');
      assert.equal(f.shots,1);
      assert.ok(f.clock>=(submit?4400:6800));
    };
    await f.run();
    assert.equal(f.actions.length,1);
    assert.equal(f.sent.length,2);
    assert.deepEqual(f.pauses,[]);
    assert.doesNotMatch(JSON.stringify([f.acks,f.sent]),/jd\.com|effect|doc1/);
  }
});

function unavailableProduct(...commands) {
  const f=fixture(click,...commands);
  f.jump(list,'results');
  delete f.screen.view.inputBox;
  const original=copy(f.screen.view);
  f.restore=(url=list,doc='restored')=>{
    f.screen.view=copy(original);
    f.jump(url,doc);
  };
  f.onAct=()=>{
    f.jump(item,'gone');
    f.screen.view={gate:'item_unavailable'};
    return {result:'applied',effect:{kind:'product',url:item}};
  };
  return f;
}

test('商品确已下架，回到同词列表双读后报告失败，新一帧才能改选，不再进同一商品',async()=>{
  const f=unavailableProduct({...click,x:184},{action:'wait'});
  f.onHold=()=>{
    assert.deepEqual(f.pauses,['item_unavailable']);
    assert.equal(f.clock,1400); // 400 ms confirmation and the first held heartbeat.
    assert.equal(f.shots,1);
    assert.equal(f.session.resumeGate(home),'item_unavailable');
    assert.equal(f.session.resumeGate(list+'&keyword=test'),'unexpected_query');
    assert.equal(f.session.resumeGate(list),'');
    f.restore();
    f.onAct=req=>{
      assert.deepEqual(req.unavailable,['/345.html']);
      const url='https://item.jd.com/678.html';
      f.jump(url,'second-item');
      return {result:'applied',effect:{kind:'product',url}};
    };
    f.session.resume();
  };
  f.onAck=ack=>{
    if (ack.serial===1) {
      assert.equal(f.shots,1);
      assert.ok(f.clock>=1800);
    }
  };
  await f.run();
  assert.deepEqual(f.acks.map(a=>a.result),['item_unavailable','applied','applied']);
  assert.deepEqual(f.actions.map(a=>a.doc),['results','restored']);
  assert.equal(f.shots,3);
  assert.equal(f.backs.length,0);
  assert.doesNotMatch(JSON.stringify([f.sent,f.acks]),/jd\.com|345\.html|678\.html|gone|results/);
});

const approve=({serial,version})=>({status:'return_once',serial,version});
function blankDetail() {
  const f=unavailableProduct({action:'wait'});
  f.blank=()=>{f.screen.view={waiting:'detail_wait',shell:'original'};};
  f.onAct=()=>{
    f.jump(item,'blank');
    f.blank();
    return {result:'applied',effect:{kind:'product',url:item}};
  };
  f.onRecover=approve;
  f.onBack=(term,reason)=>{
    assert.equal(term,query);
    assert.equal(reason,'detail_not_loaded');
    f.returnedAt=f.clock;
    f.restore();
    return 'applied';
  };
  f.notifications=[];
  f.io.waiting=reason=>f.notifications.push(reason);
  return f;
}

test('详情页连续空白满一分钟且原页再读仍空才返回一次，留在同词列表不当作下架或缺货',async()=>{
  const f=blankDetail();
  f.onAck=ack=>{
    if (ack.serial===1) {
      assert.equal(f.shots,1);
      assert.ok(f.clock>=61200);
    }
  };
  await f.run();
  assert.deepEqual(f.recoveries,[{serial:1,version:'proposal-1',reason:'detail_not_loaded'}]);
  assert.deepEqual(f.acks.map(a=>a.result),['detail_not_loaded','applied']);
  assert.deepEqual(f.backs,[['blank',item,list]]);
  assert.equal(f.returnedAt,60400);
  assert.deepEqual(f.notifications,['detail_wait','ready']);
  assert.equal(f.shots,2);
  assert.deepEqual(f.pauses,[]);
  assert.doesNotMatch(JSON.stringify([f.sent,f.acks,f.recoveries]),/item_unavailable|jd\.com|shell|original/);
});

test('一分钟中的任何正常详情和最后复读恢复都继续原商品，不发返回请求',async()=>{
  for (const at of [400,4000,24000,59600,60000,60400]) {
    const f=blankDetail();
    f.onDelay=()=>{if (f.clock===at) f.restore(item,'blank');};
    await f.run();
    assert.deepEqual(f.recoveries,[],String(at));
    assert.deepEqual(f.acks.map(a=>a.result),['applied','applied']);
    assert.deepEqual(f.backs,[]);
    assert.deepEqual(f.pauses,[]);
    assert.equal(f.shots,2);
  }
});

test('旧页、错误商品、不同款式、已经有过可读内容、失焦、验证、限频与空白假信号均不可自动返回',async()=>{
  for (const issue of ['old','other','query','variant','valid','layout','preexisting','spoof','stalled',
                       'site_challenge','sign_in_requested','site_page_error','site_throttled','private','focus']) {
    const f=blankDetail();
    const go=f.onAct;
    f.onAct=()=>{
      const result=go();
      if (issue==='old')f.screen.doc='results';
      if (issue==='other')f.tab.url='https://item.jd.com/999.html';
      if (issue==='query')f.tab.url=list;
      if (issue==='variant')result.effect={kind:'variant',url:item,selected:'12V'};
      if (issue==='valid')f.restore(item,'blank');
      if (issue==='layout')f.screen.view={waiting:'layout'};
      if (issue==='spoof')f.screen.view.regions=[submit];
      return result;
    };
    if(issue==='variant')f.tab.url=item;
    if(issue==='preexisting') {f.tab.url=item;f.blank();}
    f.onDelay=()=>{
      if(f.clock===400 && ['valid','layout'].includes(issue)) f.blank();
      if(f.clock===59600 && issue==='focus') f.tab.active=false;
      if(f.clock===60400 && ['site_challenge','sign_in_requested','site_page_error','site_throttled','private'].includes(issue))
        f.screen.view={gate:issue};
      if(issue==='stalled')f.clock+=3000;
    };
    await f.run();
    assert.deepEqual(f.backs,[],issue);
    assert.deepEqual(f.recoveries,[],issue);
    assert.deepEqual(f.acks,[],issue);
    assert.equal(f.shots,issue==='preexisting'?0:1,issue);
  }
});

test('详情页切换文档、重绘、临时加载或采样中断会清零空白时长',async()=>{
  for(const change of ['doc','redraw','loading','resource','gap']) {
    const f=blankDetail();
    f.onDelay=()=>{
      if(f.clock===8000) {
        if(change==='doc')f.screen.doc='updated';
        if(change==='redraw')f.screen.view.shell='redrawn';
        if(change==='loading')f.screen.view={loading:true};
        if(change==='resource')f.tab.loading=true;
        if(change==='gap')f.clock+=4000;
      }
      if(f.clock===8400) {
        if(change==='loading') f.blank();
        if(change==='resource') f.tab.loading=false;
      }
    };
    await f.run();
    assert.equal(f.recoveries.length,1,change);
    assert.ok(f.returnedAt>=68400,change);
    assert.deepEqual(f.acks.map(a=>a.result),['detail_not_loaded','applied']);
  }
});

test('空白已确认但单次授权退回人工时，同词恢复后只报告详情未加载',async()=>{
  const f=blankDetail();
  f.onRecover=data=>({...approve(data),status:'manual'});
  f.onHold=()=>{
    assert.deepEqual(f.pauses,['detail_not_loaded']);
    assert.equal(f.session.resumeGate(item),'detail_not_loaded');
    f.restore();
    f.session.resume();
  };
  await f.run();
  assert.deepEqual(f.backs,[]);
  assert.deepEqual(f.acks.map(a=>a.result),['detail_not_loaded','applied']);
  assert.equal(f.recoveries.length,1);
});

test('受限自动返回只用本行固定地址一次，等待真正新列表和稳定画面，期间不发下架页或模拟人工恢复',async()=>{
  for(const holdOld of [false,true]) {
    const f=unavailableProduct({action:'wait'});
    f.onRecover=approve;
    f.onBack=term=>{
      assert.equal(term,query);
      if(!holdOld) f.restore();
      return 'applied';
    };
    f.onDelay=()=>{
      if (!holdOld || !f.backs.length) return;
      if (f.clock===800) f.tab.url=list;
      if (f.clock===1200) f.restore(list,'results');
      if (f.clock===2000) f.restore(list,'new-list');
      if (f.clock===2400) f.screen.view.version='redrawn';
    };
    const inspect=f.io.inspect;
    f.io.inspect=async(doc,url)=>url===list && f.screen.doc==='gone'?
      {doc:'gone',view:{gate:'outside_scope'}}:inspect(doc,url);
    f.onAck=ack=>{
      if (ack.serial!==1) return;
      assert.equal(f.shots,1);
      assert.ok(f.clock>=(holdOld?2800:1200));
    };
    await f.run();
    assert.deepEqual(f.recoveries,[{serial:1,version:'proposal-1',reason:'item_unavailable'}]);
    assert.deepEqual(f.backs,[['gone',item,list]]);
    assert.deepEqual(f.pauses,[]);
    assert.deepEqual(f.acks.map(a=>a.result),['item_unavailable','applied']);
    assert.equal(f.shots,2);
    assert.equal(f.actions.length,1);
  }
});

test('未获授权、授权错位、页面切换、登录和验证都不会自动退回，已发出的请求不重试',async()=>{
  for (const reason of ['serial','version','extra','wrong-site','focus','expired','sign_in_requested',
                        'site_challenge','site_throttled','site_page_error','private','uncertain','denied','stuck']) {
    const f=unavailableProduct({action:'wait'});
    f.onRecover=data=>{
      const grant=approve(data);
      if (reason==='serial') grant.serial++;
      if (reason==='version') grant.version+='x';
      if (reason==='extra') grant.target='https://example.invalid/';
      if (reason==='wrong-site') f.tab.url='https://example.invalid/';
      if (reason==='focus') f.tab.active=false;
      if (reason==='expired') f.clock=1200000;
      return grant;
    };
    f.onBack=()=>{
      if(reason==='uncertain') throw Error('lost acknowledgement');
      return reason==='stuck'?'applied':reason;
    };
    if (['serial','version','extra'].includes(reason))
      await assert.rejects(f.run(),/Invalid recovery grant/);
    else await f.run();
    assert.equal(f.actions.length,1,reason);
    assert.equal(f.recoveries.length,1,reason);
    assert.equal(f.backs.length,['serial','version','extra','wrong-site','focus','expired'].includes(reason)?0:1,reason);
    assert.equal(f.shots,1,reason);
    assert.deepEqual(f.acks,[],reason);
    if (['private','sign_in_requested','site_challenge','site_throttled','site_page_error','focus'].includes(reason))
      assert.deepEqual(f.pauses,[reason],reason);
    if (['uncertain','denied','stuck'].includes(reason)) assert.deepEqual(f.pauses,['item_unavailable']);
  }
});

test('自动退回遇到验证，人工处理并回到原文档后仍可双读恢复，不会再次导航',async()=>{
  const f=unavailableProduct({action:'wait'});
  f.onRecover=approve;
  f.onBack=()=>{
    f.screen.view={gate:'site_challenge'};
    return 'applied';
  };
  f.onHold=()=>{
    assert.deepEqual(f.pauses,['site_challenge']);
    assert.deepEqual(f.acks,[]);
    assert.equal(f.shots,1);
    f.restore(list,'results');
    f.session.resume();
  };
  await f.run();
  assert.equal(f.recoveries.length,1);
  assert.deepEqual(f.backs,[['gone',item,list]]);
  assert.deepEqual(f.acks.map(a=>a.result),['item_unavailable','applied']);
  assert.equal(f.shots,2);
});

test('下架提示不能替代普通失败、登录、验证、限频或跨商品确认',async()=>{
  for(const reason of ['site_page_error','site_throttled','sign_in_requested','site_challenge','private',
                        'focus','wrong-item','old-doc','repaint']){
    const f=unavailableProduct({action:'wait'});
    const go=f.onAct;
    f.onAct=()=>{
      const receipt=go();
      if (reason==='wrong-item') f.tab.url='https://item.jd.com/678.html';
      if (reason==='old-doc') f.screen.doc='results';
      return receipt;
    };
    f.onDelay=()=>{
      if (f.clock!==400) return;
      if(reason==='focus')f.tab.active=false;
      else if(reason==='repaint') f.restore(item,'new-doc');
      else f.screen.view={gate:reason};
    };
    await f.run();
    if (reason==='repaint') {
      assert.deepEqual(f.pauses,[]);
      assert.deepEqual(f.acks.map(a=>a.result),['applied','applied']);
    } else {
      assert.deepEqual(f.pauses,[['wrong-item','old-doc'].includes(reason)?'site_page_error':reason],reason);
      assert.equal(f.shots,1);
      assert.deepEqual(f.acks,[]);
    }
  }
});

test('恢复下架项只接受同词的稳定原列表，不自动搜索、重试或把异常当成空结果',async()=>{
  for (const reason of ['mismatch','duplicate','wrong-doc','item','auth','expire','focus']) {
    const f=unavailableProduct({action:'wait'});
    f.onHold=()=>{
      if(f.pauses.length>1) return f.session.stop();
      f.restore();
      if (reason==='mismatch') f.tab.url=list+'X';
      if (reason==='duplicate') f.tab.url=list+'&keyword=Y';
      if (reason==='wrong-doc') f.screen.doc='gone';
      if (reason==='item') f.tab.url=item;
      if (reason==='auth') f.screen.view={gate:'site_challenge'};
      if (reason==='expire') f.clock=1200000;
      if (reason==='focus') f.tab.active=false;
      f.session.resume();
    };
    await f.run();
    assert.equal(f.actions.length,1,reason);
    assert.equal(f.shots,1,reason);
    assert.equal(f.acks.length,0,reason);
    assert.equal(f.backs.length,0,reason);
    assert.equal(f.pauses[0],'item_unavailable',reason);
  }
});

test('切款后等待同一商品选中目标款且参数稳定，确认后又回退也不送旧表',async()=>{
  const f=fixture(click,{action:'wait'});
  f.tab.url=item;
  const table=(selected,value)=>({link:item,selected,sections:[{heading:selected,lines:['电压：'+value]}]});
  f.screen.view.table=table('旧款','5V');
  f.onAct=()=>({result:'applied',effect:{kind:'variant',url:item,selected:'新款'}});
  f.onDelay=()=>{
    if(f.clock<2000)return;
    if(f.clock<3200) delete f.screen.view.table;
    else if(f.clock<4400) f.screen.view.table={...table('新款','12V'),link:'https://item.jd.com/678.html'};
    else if(f.clock<4800) f.screen.view.table=table('新款','临时');
    else if(f.clock<5600 || f.clock>=8000) f.screen.view.table=table('新款','12V');
  };
  f.onAck=ack=>{
    if(ack.serial!==1)return;
    assert.equal(f.clock,5200);
    assert.equal(f.shots,1);
    f.screen.view.table=table('旧款','5V');
  };
  f.onSnap=n=>{if(n===2) assert.ok(f.clock>=8000);};
  await f.run();
  assert.deepEqual(f.sent.map(p=>p.table),[table('旧款','5V'),table('新款','12V')]);
  assert.deepEqual(f.actions.map(r=>r.action),['click']);
  assert.equal(f.acks[0].result,'applied');
});

test('跨编号换款仅接受点击前声明的映射，拒绝同名错款和串页，编号不送决策端',async()=>{
  const next='https://item.jd.com/631412.html';
  const source={prefix:'测试 电机 ',link:item,options:['标准','增强'],selected:'标准',skuIds:['345','631412']};
  const target={...source,link:next,selected:'增强'};
  for (const issue of ['wrongId','wrongFamily','wrongGroup','wrongMapping','wrongSelection','noMapping','wrongTable','changedAfter','none']) {
    const f=fixture(click,{action:'scroll_down'},{action:'wait'});
    f.tab.url=item;
    f.screen.view.choice=copy(source);
    if(issue==='noMapping') delete f.screen.view.choice.skuIds;
    f.onAct=r=>{
      if(r.action==='scroll_down'){
        if(issue==='changedAfter')f.jump('https://item.jd.com/981.html','unrelated');
        return {result:'applied'};
      }
      const c=f.screen.view.choice=copy(target);
      if(issue==='wrongFamily')c.prefix='替换的电机 ';
      if(issue==='wrongGroup')c.options[0]='第三款';
      if(issue==='wrongId')c.link='https://item.jd.com/981.html';
      if(issue==='wrongMapping')c.skuIds[0]='349';
      if(issue==='wrongSelection')c.selected='标准';
      if(issue==='wrongTable')f.screen.view.table={link:item,selected:'标准'};
      f.jump(c.link);
      return {result:'applied',effect:{kind:'variant',url:item,selected:'增强'}};
    };
    await f.run();
    assert.equal(f.actions.filter(r=>r.action==='click').length,1,issue);
    assert.doesNotMatch(JSON.stringify([f.sent,f.acks]),/631412|skuIds|增强|choice/);
    if(issue==='none') {
      assert.equal(f.acks[0].result,'applied');
      assert.equal(f.shots,3);
      assert.deepEqual(f.pauses,[]);
    } else if(issue==='changedAfter'){
      assert.deepEqual(f.pauses,['outside_scope']);
      assert.equal(f.shots,2);
    } else {
      assert.deepEqual(f.pauses,['action_pending'],issue);
      assert.equal(f.shots,1,issue);
      assert.deepEqual(f.acks,[]);
    }
  }
});

test('点击后未见变化会在本地暂停，点击继续只核对原目标，不重复提交',async()=>{
  const f=fixture(click,{action:'wait'});
  f.onAct=()=>({result:'applied',effect:{kind:'submit'}});
  f.onHold=()=>{
    assert.equal(f.shots,1);
    assert.deepEqual(f.acks,[]);
    assert.equal(f.actions.length,1);
    assert.equal(f.pauses.at(-1),'action_pending');
    assert.ok(f.clock>=30000);
    if(f.pauses.length===2)f.jump(list);
    f.session.resume();
  };
  await f.run();
  assert.deepEqual(f.pauses,['action_pending','action_pending']);
  assert.equal(f.actions.length,1);
  assert.deepEqual(f.acks.map(a=>a.result),['applied','applied']);
  assert.equal(f.shots,2);
});

test('点击已经发出时失焦或进入验证，回到同一标签后先核对目标而不执行旧点击',async()=>{
  for(const gate of ['focus','site_challenge']){
    const f=fixture(click,{action:'wait'});
    f.onAct=()=>{
      if(gate==='focus')f.session.hold('focus');
      else f.screen.view={gate};
      return {result:'applied',effect:{kind:'submit'}};
    };
    f.onHold=()=>{
      assert.equal(f.shots,1);
      assert.deepEqual(f.acks,[]);
      f.screen.view={width:1920,height:1080,regions:[submit],version:'new'};
      f.jump(list,'after-user');
      f.session.resume();
    };
    await f.run();
    assert.deepEqual(f.pauses,[gate]);
    assert.equal(f.actions.length,1);
    assert.deepEqual(f.acks.map(a=>a.result),['applied','applied']);
    assert.equal(f.shots,2);
  }
});

test('跳转时只等待原文档隐藏的短暂过渡，不重复提交，换文档、失焦和异常仍暂停',async()=>{
  for (const mode of ['departing','new','foreground','inactive','challenge']) {
    const f=fixture(click);
    f.onAct=()=>{
      f.tab.loading=true;
      if(mode==='new') f.jump(list);
      if(mode==='inactive') f.tab.active=false;
      f.screen.view={gate:mode==='challenge'?'site_challenge':'page_interrupted',hidden:mode!=='foreground'};
      return {result:'applied',effect:{kind:'submit'}};
    };
    f.onDelay=()=>{
      if (mode!=='departing' || !f.tab.loading || f.clock<850) return;
      f.tab.loading=false;
      f.screen.view={width:1920,height:1080,regions:[submit]};
      f.jump(list);
    };
    await f.run();
    assert.equal(f.actions.length,1);
    assert.equal(f.shots,1);
    if(mode==='departing') {
      assert.deepEqual(f.pauses,[]);
      assert.equal(f.acks[0].result,'applied');
    } else {
      assert.deepEqual(f.pauses,[mode==='inactive'?'focus':mode==='challenge'?'site_challenge':'page_interrupted']);
      assert.deepEqual(f.acks,[]);
    }
  }
});

test('点击后慢加载有独立等待期，验证、错误或失焦优先暂停，停止时不补发回执',async()=>{
  const slow=fixture(click);
  slow.onAct=()=>{slow.tab.loading=true;return {result:'applied',effect:{kind:'submit'}};};
  slow.onDelay=()=>{if(slow.clock>=60000){slow.tab.loading=false;slow.jump(list);}};
  await slow.run();
  assert.deepEqual(slow.pauses,[]);
  assert.equal(slow.acks[0].result,'applied');
  assert.equal(slow.actions.length,1);
  for(const gate of ['focus','site_challenge','sign_in_requested','site_page_error','site_throttled',
    'unexpected_query','outside_scope','cancel']){
    const f=fixture(click);
    f.onAct=()=>{
      if(gate==='focus')f.tab.active=false;
      else if(gate==='cancel')f.session.stop();
      else if(gate==='unexpected_query')f.jump(list+'&keyword=other');
      else if(gate==='outside_scope')f.jump('https://passport.jd.com/');
      else {f.tab.loading=true;f.screen.view={gate};}
      return {result:'applied',effect:{kind:'submit'}};
    };
    assert.equal((await f.run()).status,'interrupted');
    assert.deepEqual(f.pauses,gate==='cancel'?[]:[gate]);
    assert.deepEqual(f.acks,[]);
    assert.equal(f.shots,1);
    assert.equal(f.actions.length,1);
    assert.ok(f.clock<=1000);
  }
});

test('未授权动作、非固定输入、非整数和超出绘制范围的坐标都不能执行',async()=>{
  const bad=[{action:'purchase'},{action:'read'},{action:'type_text'},{action:'navigate'},
    {...input,query:'不同需求'}, {...input,query:undefined}, {...input,x:0.25},
    {...click,x:-1},{...click,x:640},{...click,y:360},{...click,y:'2'},{...click,x:true}];
  const f=fixture(...bad);
  await f.run();
  assert.equal(f.acks.length,bad.length);
  assert.ok(f.acks.every(a=>a.result==='denied'));
  assert.deepEqual(f.actions,[]);
  assert.deepEqual(f.backs,[]);
});

test('返回只使用实际访问过的同词列表和固定首页，剥离跟踪信息，不接受模型提供的目标',async()=>{
  const back={action:'back',target:'https://evil.invalid/'};
  for(const url of [home,item]) {
    const f=fixture(back);
    f.tab.url=url;
    await f.run();
    assert.deepEqual(f.backs,[]);
    assert.equal(f.acks[0].result,'denied');
  }
  const f=fixture(click,back,back);
  f.tab.url=list+'&tracking=secret#section';
  f.onAct=()=>{f.jump(item,'item');return {result:'applied',effect:{kind:'product',url:item}};};
  f.onBack=()=>{
    if (f.backs.length===1) {
      f.jump(list,'list');
      delete f.screen.view.inputBox;
    } else {
      f.jump(home,'home');
      f.screen.view.inputBox=field;
    }
    return 'applied';
  };
  await f.run();
  assert.deepEqual(f.backs,[['item',item,list],['list',list,home]]);
  assert.deepEqual(f.acks.map(a=>a.result),['applied','applied','applied']);
});

test('读取资料必须有同次读回，屏幕命令没有确定回执时不重试',async()=>{
  const table={selected:'12V'};
  for (const [ack,want] of [[{result:'applied',table},'applied'],[{result:'applied'},'stale'],
    [{result:'not_known'},'interrupted'],[null,'interrupted'],[{result:'denied'},'denied']]){
    const f=fixture({action:'read_section',heading:'12V'});
    f.tab.url=item;
    f.screen.view.table=table;
    f.onAct=()=>ack;
    await f.run();
    assert.deepEqual(f.actions,[{doc:'doc1',version:'v1',action:'read_section',x:0,y:0,heading:'12V'}]);
    assert.deepEqual(f.acks,[{serial:1,version:'proposal-1',result:want,...want==='applied'&&{table}}]);
  }
  const uncertain=fixture(click);
  uncertain.onAct=()=>{throw Error('lost acknowledgement');};
  await assert.rejects(uncertain.run(),/lost acknowledgement/);
  assert.equal(uncertain.actions.length,1);
  assert.deepEqual(uncertain.acks,[]);
});

function challengeFixture(action={action:'read_section',heading:'12V'}) {
  const f=fixture(action);
  f.tab.url=item;
  f.screen.view.table={link:item,title:'标准电机 12V',selected:'12V',
    options:['12V','24V'],sections:[{heading:'12V',lines:['电流：1 A']},{heading:'24V',lines:['电流：2 A']}]};
  f.onAct=command=>{
    if (command.action==='confirm_section') f.onFinalRead?.();
    return {result:'applied',table:copy(f.screen.view.table)};
  };
  f.confirmations=[];
  const original=f.io.post;
  f.io.post=async(op,data)=>{
    if(op==='confirm'){
      f.confirmations.push(copy(data));
      return f.onConfirm?f.onConfirm():{status:'candidate',serial:data.serial,retained:true};
    }
    const response=await original(op,data);
    if('result' in data) {
      const challenge={serial:response.serial,status:'confirm',version:data.version,
        nonce:'q'.repeat(43),frame_sha256:'1'.repeat(64)};
      f.onChallenge?.(challenge);
      return challenge;
    }
    return response;
  };
  return f;
}

test('只在同一详情页、同一批节点和同一张表最终回读后确认一次，不提交图像',async()=>{
  const f=challengeFixture();
  assert.deepEqual(await f.run(),{status:'candidate',serial:1,retained:true});
  assert.deepEqual(f.actions.map(a=>[a.doc,a.version,a.action,a.heading]),[
    ['doc1','v1','read_section','12V'],['doc1','v1','confirm_section','12V']]);
  assert.deepEqual(f.confirmations,[{serial:1,nonce:'q'.repeat(43),frame_sha256:'1'.repeat(64),
    version:'proposal-1',table:f.screen.view.table}]);
  assert.equal(f.shots,1);
  const lost=challengeFixture();
  lost.onConfirm=()=>{throw Error('lost confirmation');};
  await assert.rejects(lost.run(),/lost confirmation/);
  assert.equal(lost.confirmations.length,1);
});

test('确认前后切换窗口、换款、改变参数、超时、终止或非读取动作均不保存',async()=>{
  const changes=[
    f=>{f.tab.active=false;}, f=>{f.tab.url='https://item.jd.com/346.html';}, f=>{f.tab.loading=true;},
    f=>{f.screen.view.table.selected='24V';}, f=>{f.screen.view.table.sections[1].lines[0]='电流：3 A';},
    f=>{f.session.hold('focus');f.session.resume();}
  ];
  for(const timing of ['onChallenge','onFinalRead']){
    for(const change of changes){
      const f=challengeFixture();
      f[timing]=()=>change(f);
      assert.equal((await f.run()).status,'stale_scope');
      assert.deepEqual(f.confirmations,[]);
    }
    for(const end of [f=>f.session.stop(),f=>{f.clock+=1200001;}]){
      const f=challengeFixture();
      f[timing]=()=>end(f);
      if(timing==='onChallenge') await assert.rejects(f.run(),/Review ended/);
      else assert.equal((await f.run()).status,'stale_scope');
      assert.deepEqual(f.confirmations,[]);
    }
  }
  for(const change of [{version:'old'},{nonce:'short'},{frame_sha256:'invalid'}]){
    const f=challengeFixture();
    f.onChallenge=c=>Object.assign(c,change);
    assert.equal((await f.run()).status,'stale_scope');
    assert.deepEqual(f.confirmations,[]);
  }
  const unrelated=challengeFixture(click);
  assert.equal((await unrelated.run()).status,'stale_scope');
  assert.deepEqual(unrelated.confirmations,[]);
});

test('不接受过期序号，模型响应超过任务期限时没有后续动作',async()=>{
  const stale=fixture(input);
  stale.onDecide=reply=>({...reply,serial:0});
  await assert.rejects(stale.run(),/Out of sequence/);
  assert.deepEqual(stale.actions,[]);
  const deadline=fixture(click);
  deadline.onDecide=()=>{deadline.clock+=1200000;};
  await assert.rejects(deadline.run(),/Review ended/);
  assert.deepEqual(deadline.actions,[]);
  const idle=fixture();
  idle.onHold=()=>{};
  idle.session.hold('focus');
  assert.equal((await idle.run()).status,'interrupted');
  assert.equal(idle.clock,1200000);
  assert.deepEqual(idle.sent,[]);
});
