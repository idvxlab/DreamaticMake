'use strict';
// Exercise the real tab session with deterministic local I/O, no services.
const test=require('node:test'),assert=require('node:assert/strict');
require('../tools/visual-extension/session.js');
const make=globalThis.zhizaoSession;
const query='测试驱动器',list='https://search.jd.com/Search?keyword='+encodeURIComponent(query);
const link=id=>'https://item.jd.com/'+id+'.html';
const a='800000009991',b='800000009992';
const table=id=>({single:'grid',link:link(id),title:'驱动器 默认',options:['默认'],selected:'默认',item_number:id,
  sections:[{heading:'商品详情',lines:['额定电流：1A']}]});
const first={action:'click',x:60,y:30},second={action:'click',x:60,y:120},
  read={action:'read_section',heading:'商品详情'},back={action:'back'},scroll={action:'scroll_down'};
const nonce=s=>s.repeat(43);
function fixture(commands=[first,read,back,first,scroll,second,read]) {
  const f={time:0,doc:'list-0',url:list,active:true,other:true,version:0,shot:0,serial:0,
    packets:[],acts:[],acks:[],backs:[],confirmed:[],continued:[],pauses:[],badges:[],events:[]};
  const view=()=>({width:640,height:360,version:'v'+f.version,
    regions:[{x:10,y:10,width:160,height:40},{x:10,y:100,width:160,height:40}],
    ...f.table&&{table:structuredClone(f.table)}});
  const io={
    now:()=>f.time,sleep:async n=>{f.time+=n;assert.ok(f.time<1300000);},
    tab:async()=>({active:f.active,url:f.url,loading:false}),
    badge:v=>f.badges.push(v),pause:r=>f.pauses.push(r),keepAlive:async()=>{if(f.session.isHeld())f.session.stop();},
    inspect:async(doc,url)=>{
      f.events.push('inspect');f.beforeInspect?.(doc,url);
      return {doc:f.doc,view:f.gate?{gate:f.gate}:view()};
    },
    snap:async()=>({ok:true,width:640,height:360,png:'frame-'+(++f.shot)}),
    act:async(doc,request)=>{
      assert.equal(doc,f.doc);
      f.acts.push(structuredClone(request));f.events.push(request.action);
      if(request.action==='click') {
        const id=request.y>80?b:a;
        if(request.priorGrid==='/'+id+'.html') return {result:'denied'};
        f.url=link(id);f.doc='detail-'+id;f.version++;f.table=table(id);f.onOpen?.();
        return {result:'applied',effect:{kind:'product',url:f.url,...f.other!==undefined&&{otherProducts:f.other}}};
      }
      if(request.action==='scroll_down')return {result:'applied'};
      assert.ok(['read_section','confirm_section'].includes(request.action));
      const ack={result:'applied',table:structuredClone(f.table)};
      if(request.action==='confirm_section' && request.verifyGrid===true) {
        f.version++;ack.recheckVersion='v'+f.version;
      }
      f.afterAct?.(request,ack);
      return ack;
    },
    back:async(doc,from,to,term,reason)=>{
      assert.equal(doc,f.doc);assert.equal(from,f.url);assert.equal(to,list);
      assert.equal(term,undefined);assert.equal(reason,undefined);
      f.backs.push(to);f.events.push('back');delete f.table;
      f.url=to;f.doc='list-new';f.version++;return 'applied';
    },
    post:async(op,p)=>{
      f.events.push(op);
      if(op==='confirm'){
        f.confirmed.push(structuredClone(p));
        const reply=p.more_products===true?{status:'excerpt_saved',serial:p.serial,nonce:nonce('x')}:
          {status:'candidate',serial:p.serial,retained:true};
        return f.onConfirm?.(reply,p)??reply;
      }
      if(op==='continue') {
        f.continued.push(structuredClone(p));
        const reply={status:'observed',serial:p.serial};
        return f.onContinue?.(reply,p)??reply;
      }
      assert.equal(op,'step','never use recovery or a batch handoff');
      if('result' in p) {
        f.acks.push(structuredClone(p));assert.equal(p.serial,f.serial);
        f.afterAck?.(p);
        return p.table?{status:'confirm',serial:p.serial,nonce:nonce('c'),version:p.version,frame_sha256:'7'.repeat(64)}:
          {status:'observed',serial:p.serial};
      }
      assert.equal(p.serial,f.serial);f.packets.push(structuredClone(p));
      const next=commands[f.serial++];
      return next?{status:'proposal',serial:f.serial,command:{version:'step-'+f.serial,...next}}:
        {status:'incomplete',serial:f.serial};
    }
  };
  f.session=make(io,query);
  f.run=()=>f.session.run();
  return f;
}
test('已确认摘录后仍在原详情页观察，只有模型选择返回才回同词列表，本行至多继续一次',async()=>{
  const f=fixture();
  assert.deepEqual(await f.run(),{status:'candidate',serial:7,retained:true});
  assert.deepEqual(f.confirmed.map(r=>[r.serial,r.more_products]),[[2,true],[7,undefined]]);
  assert.deepEqual(f.continued,[{serial:2,nonce:nonce('x')}]);
  assert.deepEqual(f.packets.map(p=>p.serial),[0,1,2,3,4,5,6]);
  assert.deepEqual(f.packets[2].table,table(a));
  assert.deepEqual(f.packets[6].table,table(b));
  assert.deepEqual(f.acks.map(p=>p.result),['applied','applied','applied','denied','applied','applied','applied']);
  assert.deepEqual(f.backs,[list]);
  assert.equal(f.acts.find(r=>r.priorGrid).priorGrid,'/'+a+'.html');
  assert.ok(f.acts.every(r=>!r.unavailable));
  assert.ok(f.events.indexOf('continue')<f.events.indexOf('back'));
  assert.ok(f.events.slice(f.events.indexOf('confirm')+1,f.events.indexOf('continue')).includes('inspect'));
  assert.equal(f.session.takeNext(),null);
});
test('只发一次继续请求，不重置时间，不自动点击、返回或接受其他导航指令',async()=>{
  const f=fixture([first,read]);
  assert.equal((await f.run()).status,'incomplete');
  assert.equal(f.continued.length,1);assert.deepEqual(f.backs,[]);
  assert.deepEqual(f.acts.map(r=>r.action),['click','read_section','confirm_section']);
  assert.deepEqual(f.packets[2].table,f.packets[1].table);
  const g=fixture();
  g.onConfirm=()=>({status:'candidate',serial:2,retained:true});
  assert.deepEqual(await g.run(),{status:'candidate',serial:2,retained:true});
  assert.deepEqual(g.continued,[]);assert.equal(g.acts.length,3);
});
test('无其他可点商品、见证非真值、绑定已断开、不同编号或非 grid 时不提供继续能力',async()=>{
  for (const edit of [
    f=>f.other=false,f=>f.other=undefined,f=>f.other=1,
    f=>f.onOpen=()=>{f.table.single='selected';},
    f=>f.onOpen=()=>{f.table.item_number=b;},
    f=>f.onOpen=()=>{f.table.link=link(b);},
    f=>f.afterAck=p=>{if(p.serial===1)f.doc='replacement';},
    f=>f.afterAck=p=>{if(p.serial===1){f.session.hold('focus');f.session.resume();}}
  ]){
    const f=fixture();edit(f);
    await f.run();
    assert.ok(f.confirmed.every(p=>!('more_products' in p)));
    assert.deepEqual(f.continued,[]);assert.deepEqual(f.backs,[]);
  }
});
test('当前页已确认后如换页、遮盖、验证、换值、同文替换、失焦或过期，不领取继续授权',async()=>{
  for(const change of [
    f=>f.doc='other',f=>f.url=link(b),f=>f.gate='site_challenge',f=>f.gate='private',
    f=>f.table.sections[0].lines=['额定电流：2A'],f=>f.version++,f=>f.active=false,
    f=>{f.session.hold('focus');f.session.resume();},f=>f.time=1200001
  ]){
    const f=fixture();
    f.onConfirm=()=>{change(f);};
    await f.run();
    assert.equal(f.confirmed.length,1);assert.equal(f.confirmed[0].more_products,true);
    assert.deepEqual(f.continued,[]);assert.deepEqual(f.backs,[]);
  }
});
test('无授权、旧序号、重复令牌、附带 next 或篡改继续应答均不跳转或重试',async()=>{
  for (const [phase,change] of [
    ['onConfirm',r=>r.serial++],['onConfirm',r=>r.nonce=nonce('c')],['onConfirm',r=>r.nonce='bad'],
    ['onConfirm',r=>r.next=nonce('n')],['onConfirm',r=>r.query='new'],
    ['onContinue',r=>r.serial++],['onContinue',r=>r.status='next'],
    ['onContinue',r=>r.next=nonce('n')],['onContinue',r=>r.status='candidate']
  ]){
    const f=fixture();f[phase]=r=>{change(r);};
    assert.equal((await f.run()).status,'interrupted');
    assert.equal(f.continued.length,phase==='onContinue'?1:0);
    assert.equal(f.packets.length,2);assert.equal(f.session.takeNext(),null);assert.deepEqual(f.backs,[]);
  }
  const f=fixture();f.other=false;
  f.onConfirm=r=>({status:'excerpt_saved',nonce:nonce('x'),serial:r.serial});
  assert.equal((await f.run()).status,'interrupted');assert.deepEqual(f.continued,[]);
  const g=fixture();g.onContinue=()=>{throw Error('lost acknowledgement');};
  await assert.rejects(g.run(),/lost acknowledgement/);
  assert.equal(g.continued.length,1);assert.deepEqual(g.backs,[]);
});
