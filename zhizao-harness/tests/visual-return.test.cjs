'use strict';
// Run the extension's session with a virtual clock and a single local tab.
// Each simulated document and each captured public frame have a unique ID.
const test=require('node:test');
const assert=require('node:assert/strict');
require('../tools/visual-extension/session.js');
const create=globalThis.zhizaoSession;
delete globalThis.zhizaoSession;

const query='微型电机 12V', home='https://www.jd.com/';
const list='https://search.jd.com/Search?keyword='+encodeURIComponent(query);
const item=n=>'https://item.jd.com/'+n+'.html';
const rect={x:0,y:0,width:250,height:45};
const click={action:'click',x:25,y:20}, back={action:'back',target:'https://else.invalid/'};

function scenario(commands=[click,back,click]) {
  const f={time:0,shots:[],acks:[],holds:[],backs:[],clicks:[],tab:{active:true,loading:false},
    show(url,doc,extra={}) {
      Object.assign(f.tab,{url,loading:false});
      f.doc=doc;
      f.view={version:'v-'+doc,width:960,height:640,regions:[rect],...extra};
    }};
  f.show(list+'&source=listing#card','start');
  const io={
    now:()=>f.time,
    sleep:async ms=>{
      f.time+=ms;
      assert.ok(f.time<150000,'unbounded simulated navigation');
      f.tick?.(ms);
    },
    tab:async()=>structuredClone(f.tab),
    inspect:async(doc,url)=>!doc||doc===f.doc?{doc:f.doc,
      view:url!==undefined && url!==(f.address??f.tab.url)?{gate:'outside_scope'}:structuredClone(f.view)}:null,
    snap:async()=>{
      f.shots.push({doc:f.doc,at:f.time});
      return {ok:true,width:960,height:640,png:'public-'+f.shots.length};
    },
    badge:()=>{}, check:async()=>{},
    pause:reason=>f.holds.push(reason),
    keepAlive:async()=>{
      if (!f.session.isHeld()) return;
      if (f.onHold) f.onHold();
      else f.session.stop();
    },
    act:async(doc,command)=>{
      assert.equal(command.action,'click');
      assert.equal(command.query,query);
      assert.equal(doc,f.doc);
      f.clicks.push(doc);
      const n=f.clicks.length;
      f.show(item(n),'detail-'+n,{table:{link:item(n),selected:n===1?'24V':'12V'}});
      return {result:'applied',effect:{kind:'product',url:item(n)}};
    },
    back:async(doc,url,target)=>{
      f.backs.push({doc,url,target});
      f.started=f.time;
      f.onDispatch?.();
      return 'applied';
    },
    post:async(op,data)=>{
      assert.equal(op,'step');
      if ('result' in data) {
        f.acks.push({result:data.result,at:f.time});
        f.onAck?.(data);
        return {status:'observed',serial:data.serial};
      }
      assert.doesNotMatch(JSON.stringify(data),/keyword|source=|else\.invalid/);
      const serial=data.serial+1, command=commands[data.serial];
      return command?{serial,status:'proposal',command:{...command,version:'proposal'+serial}}:
        {serial,status:'incomplete'};
    },
  };
  f.session=create(io,query);
  f.run=()=>f.session.run();
  f.docs=()=>f.shots.map(s=>s.doc);
  return f;
}

test('从旧详情返回原检索词，新地址和旧文档并存时仍等待，再从稳定列表改选另一件',async()=>{
  const f=scenario();
  f.tick=()=>{
    if (!f.backs.length || f.clicks.length>1) return;
    const t=f.time-f.started;
    if (t<1200) return;
    if (t<2400) f.show(list,'detail-1');
    else if (t<3600) f.show(list,'wrong-view',{table:{selected:'24V'}});
    else if (t<4000) f.show(list,'transient-list');
    else f.show(list+'&source=refreshed','new-list');
  };
  await f.run();
  assert.deepEqual(f.backs,[{doc:'detail-1',url:item(1),target:list}]);
  assert.deepEqual(f.clicks,['start','new-list']);
  assert.deepEqual(f.docs(),['start','detail-1','new-list','detail-2']);
  assert.ok(f.acks[1].at-f.started>=4400);
  assert.deepEqual(f.acks.map(a=>a.result),['applied','applied','applied']);
  assert.deepEqual(f.holds,[]);
});

test('从列表返回固定首页也等待新文档和搜索框，回执之后若页面又变化则重新稳定',async()=>{
  const f=scenario([back]);
  f.tick=()=>{
    if (!f.backs.length) return;
    const t=f.time-f.started;
    if (t<1200) f.show(home,'start',{inputBox:rect});
    else if (t<2400) f.show(home,'skeleton');
    else f.show(home,f.acks.length?'settled-home':'initial-home',{inputBox:rect});
  };
  await f.run();
  assert.equal(f.backs.length,1);
  assert.equal(f.backs[0].target,home);
  assert.ok(f.acks[0].at-f.started>=2800);
  assert.deepEqual(f.docs(),['start','settled-home']);
  assert.ok(f.shots[1].at-f.acks[0].at>=900);
});

test('标签网址已显示原词而文档仍是不同查询时，不截取该列表',async()=>{
  const f=scenario([click,back]);
  f.onDispatch=()=>{
    f.show(list,'other-search');
    f.address=list+'X';
  };
  f.tick=()=>{
    if (f.backs.length && f.time-f.started>=2000) {
      f.address=list;
      f.show(list,'original-search');
    }
  };
  await f.run();
  assert.deepEqual(f.docs(),['start','detail-1','original-search']);
  assert.deepEqual(f.holds,[]);
  assert.ok(f.acks[1].at-f.started>=2400);
  assert.equal(f.backs.length,1);
});

test('返回后验证、失焦、错误词或重复原词仅暂停，按原词恢复且不重复下发返回',async()=>{
  for(const reason of ['site_challenge','sign_in_requested','focus','wrong','duplicate']) {
    const f=scenario([click,back]);
    f.onDispatch=()=>{
      if (reason==='focus') f.tab.active=false;
      else if (reason==='wrong') f.show(list+'X','other');
      else if (reason==='duplicate') f.show(list+'&keyword='+encodeURIComponent(query),'other');
      else {f.tab.loading=true;f.view={gate:reason};}
    };
    f.onHold=()=>{
      assert.deepEqual(f.docs(),['start','detail-1']);
      assert.equal(f.acks.length,1);
      assert.equal(f.backs.length,1);
      f.tab.active=true;
      f.show(list,'after-user');
      f.session.resume();
    };
    await f.run();
    assert.deepEqual(f.holds,[['wrong','duplicate'].includes(reason)?'unexpected_query':reason]);
    assert.deepEqual(f.docs(),['start','detail-1','after-user']);
    assert.deepEqual(f.acks.map(a=>a.result),['applied','applied']);
    assert.deepEqual(f.backs,[{doc:'detail-1',url:item(1),target:list}]);
  }
});

test('返回请求已送达时用户切走，旧回执作废，恢复仍只接受稳定的目标列表',async()=>{
  const f=scenario([click,back]);
  f.onDispatch=()=>f.session.hold('focus');
  f.onHold=()=>{
    assert.equal(f.acks[1].result,'stale');
    f.session.resume();
  };
  f.tick=()=>{
    if (!f.backs.length) return;
    const t=f.time-f.started;
    if (t>=2500 && t<2900) f.show(list,'transient');
    if (t>=2900) f.show(list,'stable');
  };
  await f.run();
  assert.deepEqual(f.holds,['focus']);
  assert.deepEqual(f.docs(),['start','detail-1','stable']);
  assert.equal(f.backs.length,1);
  assert.ok(f.shots[2].at-f.started>=3300);
});

test('返回后页面始终不变，手动恢复仍只检查原目标，停止后没有假回执',async()=>{
  const f=scenario([click,back]);
  f.onHold=()=>{
    if (f.holds.length===1) f.session.resume();
    else f.session.stop();
  };
  assert.equal((await f.run()).status,'interrupted');
  assert.deepEqual(f.holds,['action_pending','action_pending']);
  assert.deepEqual(f.docs(),['start','detail-1']);
  assert.equal(f.backs.length,1);
  assert.equal(f.acks.length,1);
  assert.ok(f.time-f.started>=60000);
});
