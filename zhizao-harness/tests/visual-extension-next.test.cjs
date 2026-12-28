'use strict';
// Execute the real worker and row state machines with an in-memory transport,
// a virtual clock and synthetic public surfaces. No browser or HTTP server.
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');

const read=name=>fs.readFileSync(path.join(__dirname,'..','tools','visual-extension',name),'utf8');
const origin='http://127.0.0.1:17854', start=origin+'/start', home='https://www.jd.com/';
const token=n=>String(n).padStart(43,'x');
const key=n=>token(100+n), nonce=n=>token(200+n), challenge=n=>token(300+n);
const query=n=>'安装配件 '+n;
const item=n=>'https://item.jd.com/'+(7000+n)+'.html';
const batch=(position,count=2)=>({count,position});
const copy=x=>structuredClone(x);

async function exercise(options={}) {
  const count=options.count??2;
  const f={time:0,events:{},row:1,url:start,doc:'launch',active:true,focused:true,
    shots:[],calls:[],actions:[],captures:[],jumps:[],badges:[],errors:[],delays:0};
  const listen=k=>({addListener:fn=>{f.events[k]=fn;}});
  const tab=()=>({id:7,windowId:3,active:f.active,url:f.url,status:f.loading?'loading':'complete'});
  function arrive(kind,n) {
    f.kind=kind;f.doc=kind+n;
    f.url=kind==='home'?home:kind==='list'?'https://search.jd.com/Search?keyword='+encodeURIComponent(query(n)):item(n);
    f.view={width:800,height:600,version:'seen-'+f.doc,regions:[{x:50,y:50,width:200,height:50}]};
    if(kind==='home')f.view.inputBox={x:20,y:20,width:60,height:20};
    if(kind==='list' && options.empty?.includes(n))f.view.empty=true;
    if(kind==='item')f.view.table={link:item(n),title:'配件 '+n,selected:'规格'+n,
      options:['规格'+n,'另一种'],sections:[{heading:'规格'+n,lines:['外径：'+n+'mm']}]};
  }
  f.arrive=arrive;
  const delay=(callback,ms)=>{
    f.time+=ms;
    if(++f.delays>900)throw Error('unbounded wait');
    if (f.leaving && !options.neverLeave) {
      if (f.leaving===1) {
        // The tab already reports the destination, the injected document
        // still belongs to the previous product.
        f.url=home;
        f.leaving++;
      } else {
        f.leaving=0;
        arrive('home',++f.row);
      }
    }
    options.onDelay?.(f);
    queueMicrotask(callback);
  };
  function surface(doc,req) {
    if (!req.action) {
      if (f.gate)return {gate:f.gate};
      if (f.cold) {f.cold=false;return {loading:true};}
      return copy(f.view);
    }
    f.actions.push({doc,action:req.action,query:req.query});
    if (req.version!==f.view.version)return {result:'stale'};
    if(req.action==='input_query')f.typed=req.query;
    if(req.action==='click') {
      const kind=f.kind==='home'?'submit':'product';
      arrive(kind==='submit'?'list':'item',f.row);
      options.onNavigate?.(f,kind,req);
      return {result:'applied',effect:kind==='submit'?{kind}:{kind,url:f.url}};
    }
    if(req.action==='confirm_section'){
      // surface.js consumes its previous view on final comparison.
      f.cold=true;
      f.view.version='post-confirm-'+doc;
    }
    return {result:'applied',...f.view.table&&{table:copy(f.view.table)}};
  }
  const chrome={
    action:{onClicked:listen('click'),setBadgeText:async({text})=>f.badges.push(text),
      setTitle:async()=>{},setBadgeBackgroundColor:async()=>{}},
    windows:{get:async()=>({focused:f.focused}),onFocusChanged:listen('focus')},
    tabs:{get:async()=>tab(),onActivated:listen('activate'),onRemoved:listen('remove'),onDetached:listen('detach'),
      update:async(id,{url})=>{f.jumps.push({id,url,doc:f.doc});arrive('home',1);}},
    tabCapture:{getMediaStreamId:async({targetTabId})=>{f.captures.push(targetTabId);return 'test-stream';}},
    runtime:{sendMessage:async msg=>{
      if(msg.op!=='snap')return {ok:true};
      f.shots.push(f.doc);
      return {ok:true,width:800,height:600,png:'public-pixels-'+f.doc};
    }},
    offscreen:{createDocument:async()=>{},closeDocument:async()=>{}},
    scripting:{executeScript:async({target,world,func,args})=>{
      const doc=f.doc;
      if(target.tabId!==7 || world!=='ISOLATED' || target.documentIds && target.documentIds[0]!==doc)
        throw Error('stale document');
      let result;
      if(func===context.zhizaoSurface)result=args[1]!==undefined && args[1]!==f.url?
        {gate:'outside_scope'}:args[2]!==undefined?options.onReturn?.(f,args[2],doc,args[3]):surface(doc,args[0]);
      else {
        // Exercise the worker's launch and same-document navigation guards.
        const listed=options.listed??Array.from({length:count},(_,i)=>query(i+1));
        const list={tagName:'OL',getAttribute:key=>key==='data-minutes'?(options.minutes??null):null,
          children:listed.map((innerText,i)=>({tagName:'LI',innerText,childElementCount:0,
          getClientRects:()=>[{}],checkVisibility:()=>options.hidden!==i}))};
        const document={hidden:false,hasFocus:()=>f.focused&&f.active,
          querySelector:s=>s==='meta[name=zhizao-pair]'?{content:token(1)}:
            s==='#zhizao-batch' && !options.noList?list:null};
        const location={href:f.url,assign:url=>{
          f.jumps.push({id:target.tabId,url,doc});
          f.leaving=1;
          options.onLeave?.(f);
        }};
        result=vm.runInNewContext('('+func.toString()+')(...args)',{args,document,location,innerWidth:800,innerHeight:600});
      }
      return [{frameId:0,documentId:doc,result}];
    }}
  };
  async function response(op,data) {
    const n=f.row;
    if(op==='pair')return {key:key(1),query:query(1),batch:batch(1,count)};
    if(op==='check')return {status:'active'};
    if(op==='recover')return {status:'manual',serial:data.serial,version:data.version};
    if(op==='step'){
      if ('result' in data) {
        if(data.table)return {status:'confirm',serial:data.serial,version:data.version,
          nonce:challenge(n),frame_sha256:'a'.repeat(64)};
        return {status:'observed',serial:data.serial};
      }
      if (f.kind==='list' && options.empty?.includes(n))
        return {status:'empty_check',serial:data.serial+1,nonce:challenge(n)};
      const action=f.kind==='home' && f.typed!==query(n)?'input_query':f.kind==='item'?'read_section':'click';
      return {status:'proposal',serial:data.serial+1,command:{action,query:query(n),x:40,y:30,
        version:'proposal-'+n+'-'+data.serial,heading:'规格'+n}};
    }
    if(op==='confirm')return {status:'candidate',retained:true,serial:data.serial,next:nonce(n)};
    if(op==='empty')return {status:'empty',serial:data.serial,next:nonce(n)};
    if(op==='next')return {status:'next',query:query(n+1),key:key(n+1),batch:batch(n+1,count)};
    return {status:'ok'};
  }
  const context=vm.createContext({chrome,URL,AbortSignal,Date:{now:()=>f.time},setTimeout:delay,
    importScripts:(...files)=>files.forEach(file=>vm.runInContext(read(file),context)),
    fetch:async(url,config)=>{
      const op=new URL(url).pathname.slice(1),data=JSON.parse(config.body);
      f.calls.push({op,data,auth:config.headers.Authorization,row:f.row,url,method:config.method,
        redirect:config.redirect,credentials:config.credentials});
      const result=await response(op,data);
      const replacement=await options.route?.(op,f,result,data,tab);
      return {ok:true,json:async()=>replacement??result};
    }});
  vm.runInContext(read('worker.js'),context);
  await f.events.click(tab());
  await new Promise(resolve=>setImmediate(resolve));
  f.forOp=op=>f.calls.filter(c=>c.op===op);
  return f;
}

test('一次明确授权连续三行，每行轮换密钥、清零序号，仅一份原标签捕获',async()=>{
  const f=await exercise({count:3,route(op,f,response){
    if(op==='next'||op==='confirm')response.url='https://not-a-destination.invalid/';
  }});
  assert.deepEqual(f.captures,[7]);
  assert.deepEqual(f.jumps.map(x=>[x.id,x.url,x.doc]),[[7,home,'launch'],[7,home,'item1'],[7,home,'item2']]);
  assert.deepEqual(f.forOp('next').map(c=>[c.data,c.auth]),[1,2].map(n=>[{nonce:nonce(n)},'Bearer '+key(n)]));
  assert.deepEqual(f.forOp('confirm').map(c=>c.auth),[1,2,3].map(n=>'Bearer '+key(n)));
  assert.deepEqual(f.forOp('stop').map(c=>c.auth),['Bearer '+key(3)]);
  assert.equal(f.badges.at(-1),'已存');
  assert.deepEqual(f.shots,[1,2,3].flatMap(n=>['home'+n,'home'+n,'list'+n,'item'+n]));
  assert.deepEqual(f.actions.filter(x=>x.action==='input_query').map(x=>x.query),[1,2,3].map(query));
  for(const n of [1,2,3]){
    const calls=f.forOp('step').filter(c=>c.auth==='Bearer '+key(n));
    assert.deepEqual(calls.map(c=>c.data.serial),[0,1,1,2,2,3,3,4]);
    assert.equal(calls[0].data.png,'public-pixels-home'+n);
    assert.ok(calls.every(c=>!c.data.table || c.data.table.link===item(n)));
  }
  assert.ok(f.calls.every(c=>c.url===origin+'/'+c.op && c.method==='POST' && c.redirect==='error' && c.credentials==='omit'));
  assert.ok(f.forOp('next').every(c=>Object.keys(c.data).length===1));
});

test('只有原标签回到同词列表且两次通知均已确认，才结算下架点击并继续下一件',async()=>{
  for (const [fail,challenge] of [[''],['item_unavailable'],['resumed'],['',true],['secondResume',true]]) {
    const f=await exercise({
      onNavigate(f,kind,req){
        if(kind!=='product' || f.row!==1)return;
        if(!f.unavailable) {
          f.unavailable=true;
          f.gate='item_unavailable';
          f.doc='gone';
          return;
        }
        f.blocked=[...req.unavailable];
        f.url=item(99);
        f.doc='alternative';
        f.view.table.link=f.url;
      },
      async route(op,f,r,data,tab){
        if(op==='hold') {
          if (['item_unavailable','site_challenge'].includes(data.reason)) f.waitingForUser=true;
          if (challenge && data.reason==='resumed') {
            if (!f.challengeSeen) {
              f.challengeSeen=true;
              f.gate='site_challenge';
            } else if(fail==='secondResume') return {status:'rejected'};
          }
          return {status:data.reason===fail?'rejected':'noted'};
        }
        if (op==='check' && f.waitingForUser) {
          f.waitingForUser=false;
          delete f.gate;
          // A click on an unrelated, otherwise normal list cannot resume capture.
          f.arrive('list',2);
          await f.events.click(tab());
          f.capturesBeforeResume??=f.captures.length;
          f.arrive('list',1);
          await f.events.click(tab());
        }
      }
    });
    assert.equal(f.capturesBeforeResume,1);
    assert.deepEqual(f.forOp('hold').map(c=>c.data.reason),
      fail==='item_unavailable'?['item_unavailable']:['item_unavailable','resumed',
         ...challenge?['site_challenge','resumed']:[]]);
    assert.ok(!f.shots.includes('gone'));
    const acks=f.forOp('step').filter(c=>c.data.result==='item_unavailable');
    assert.equal(acks.length,fail?0:1);
    assert.equal(f.forOp('confirm').length,fail?0:2);
    if (fail) {
      assert.equal(f.badges.at(-1),'中断');
      continue;
    }
    assert.deepEqual(acks[0].data,{serial:3,version:'proposal-1-2',result:'item_unavailable'});
    assert.deepEqual(f.blocked,['/7001.html']);
    assert.deepEqual(f.captures,challenge?[7,7,7]:[7,7]);
    assert.equal(f.forOp('confirm')[0].data.table.link,item(99));
    assert.deepEqual(f.actions.filter(x=>x.action==='input_query').map(x=>x.query),[query(1),query(2)]);
    assert.equal(f.badges.at(-1),'已存');
  }
});

test('自动回原检索词只授权一次，不发伪造的人工恢复，不把下架商品带入下一行',async()=>{
  for(const grant of ['ok','redirect','frozen','different-doc','stale']) {
    const f=await exercise({
      onNavigate(f,kind,req){
        if (kind!=='product') return;
        if (f.row!==1) {f.leak=req.unavailable;return;}
        if(!f.unavailable) {
          f.unavailable=true;
          f.gate='item_unavailable';
          f.doc='gone';
          return;
        }
        f.omitted=[...req.unavailable];
        f.url=item(99);
        f.doc='alternative';
        f.view.table.link=f.url;
      },
      onReturn(f,term,doc) {
        f.returns=[...(f.returns||[]),{term,doc}];
        if (grant==='frozen') return {gate:'site_challenge'};
        delete f.gate;
        f.arrive('list',1);
        f.doc='new-list';
        return {result:'applied'};
      },
      route(op,f,r,data) {
        if(op==='recover') {
          r.status='return_once';
          if(grant==='redirect') r.redirect='https://example.invalid/';
          if(grant==='different-doc')f.doc='changed';
          if(grant==='stale')r.version='wrong';
        }
        if (op==='hold') {
          f.time=1200000;
          return {status:'noted'};
        }
      }
    });
    assert.deepEqual(f.forOp('recover').map(c=>c.data),[
      {serial:3,version:'proposal-1-2',reason:'item_unavailable'}]);
    assert.deepEqual(f.returns||[],['ok','frozen'].includes(grant)?[{term:query(1),doc:'gone'}]:[]);
    assert.equal(f.forOp('hold').some(c=>c.data.reason==='resumed'),false);
    assert.equal(f.shots.includes('gone'),false);
    if(grant!=='ok') {
      assert.equal(f.forOp('confirm').length,0);
      assert.equal(f.forOp('next').length,0);
      assert.equal(f.forOp('step').some(c=>c.data.result==='item_unavailable'),false);
      continue;
    }
    assert.deepEqual(f.omitted,['/7001.html']);
    assert.deepEqual(f.captures,[7]);
    assert.equal(f.leak,undefined);
    assert.equal(f.forOp('hold').length,0);
    assert.deepEqual(f.forOp('confirm').map(c=>c.data.table.link),[item(99),item(2)]);
    assert.equal(f.forOp('step').filter(c=>c.data.result==='item_unavailable').length,1);
    assert.equal(f.badges.at(-1),'已存');
  }
});

test('白屏等待和失败回执独立于下架，受限返回后交给模型重选，换行时清除本行状态',async()=>{
  const f=await exercise({
    onNavigate(f,kind,req){
      if(kind!=='product')return;
      if(f.row!==1) {f.leak=req.unavailable;return;}
      if(f.blankSince===undefined) {
        f.blankSince=f.time;
        f.doc='blank';
        f.view={waiting:'detail_wait',shell:'marker'};
        return;
      }
      f.omitted=[...req.unavailable];
      f.url=item(99);
      f.doc='alternative';
      f.view.table.link=f.url;
    },
    onReturn(f,term,doc,reason){
      f.returns=[...(f.returns||[]),{term,doc,reason}];
      f.elapsed=f.time-f.blankSince;
      f.arrive('list',1);
      f.doc='new-list';
      return {result:'applied'};
    },
    route(op,f,r){if(op==='recover')r.status='return_once';}
  });
  assert.deepEqual(f.forOp('waiting').map(c=>c.data.reason),['detail_wait','ready']);
  assert.deepEqual(f.forOp('recover').map(c=>c.data),[
    {serial:3,version:'proposal-1-2',reason:'detail_not_loaded'}]);
  assert.deepEqual(f.returns,[{term:query(1),doc:'blank',reason:'detail_not_loaded'}]);
  assert.ok(f.elapsed>=60400 && f.elapsed<=64000);
  assert.deepEqual(f.forOp('step').filter(c=>['item_unavailable','detail_not_loaded'].includes(c.data.result))
    .map(c=>c.data),[{serial:3,version:'proposal-1-2',result:'detail_not_loaded'}]);
  assert.deepEqual(f.omitted,['/7001.html']);
  assert.equal(f.leak,undefined);
  assert.equal(f.forOp('hold').length,0);
  assert.equal(f.shots.includes('blank'),false);
  assert.ok(f.shots.includes('new-list'));
  assert.deepEqual(f.captures,[7]);
  assert.deepEqual(f.forOp('confirm').map(c=>c.data.table.link),[item(99),item(2)]);
  assert.equal(f.badges.at(-1),'已存');
});

test('缺少有效批次声明时仍按单行执行，商品或普通回复里的 next 无权换行',async()=>{
  for(const metadata of [undefined,null,{},batch(2),batch(1,1),batch(1,65),batch(1,2.5),batch(1,'2')]){
    const f=await exercise({route(op,f,response){if(op==='pair')response.batch=metadata;}});
    assert.equal(f.forOp('confirm').length,1);
    assert.equal(f.forOp('next').length,0);
    assert.equal(f.jumps.length,1);
  }
  const f=await exercise({route(op,f,response){
    if(op==='step')return {status:'candidate',serial:response.serial,retained:true,next:nonce(1)};
  }});
  assert.equal(f.forOp('confirm').length,0);
  assert.equal(f.forOp('next').length,0);
  assert.equal(f.jumps.length,1);
});

test('多行授权绑定启动时可见的有序清单，禁止替换为另一条正常格式的搜索词',async()=>{
  for (const options of [{noList:true},{hidden:1},{listed:[query(1),query(2),query(3)]},
                          {listed:[query(2),query(1)]}]){
    const f=await exercise(options);
    assert.equal(f.captures.length,0);
    assert.equal(f.jumps.length,0);
  }
  const f=await exercise({route(op,f,response){if(op==='next')response.query='未经授权的零件';}});
  assert.equal(f.forOp('next').length,1);
  assert.equal(f.jumps.length,1);
  assert.equal(f.shots.length,4);
  const single=await exercise({noList:true,route(op,f,response){if(op==='pair')delete response.batch;}});
  assert.equal(single.forOp('confirm').length,1);
  assert.equal(single.forOp('next').length,0);
});

test('只有本行同一序号的已保存确认可以领取一次，丢失响应也不重试',async()=>{
  for(const patch of [{status:'interrupted'},{retained:false},{retained:1},{serial:3},
                      {next:undefined},{next:'bad'},{next:key(1)},{next:challenge(1)},{next:token(1)}]){
    const f=await exercise({route(op,f,response){if(op==='confirm')Object.assign(response,patch);}});
    assert.equal(f.forOp('next').length,0);
    assert.equal(f.jumps.length,1);
  }
  const f=await exercise({route(op){if(op==='next')throw Error('response lost');}});
  assert.equal(f.forOp('next').length,1);
  assert.equal(f.jumps.length,1);
});

test('确认后及领取后复核同文档、焦点、加载、选中项和完整表格，变化即停止',async()=>{
  for (const timing of ['confirm','next'])for(const change of [
    f=>{f.doc='replacement';},f=>{f.url=item(99);},f=>{f.active=false;},f=>{f.loading=true;},
    f=>{f.view.table.selected='其他款';},f=>{f.view.table.sections[0].lines[0]='外径：90mm';},
    f=>{f.view.regions=[];},f=>{f.gate='sign_in_requested';},f=>{f.gate='site_challenge';},
    f=>{f.events.focus(999);f.events.focus(3);},f=>{f.time+=1200000;}
  ]){
    const f=await exercise({route(op,f){if(op===timing)change(f);}});
    assert.equal(f.forOp('next').length,Number(timing==='next'),timing+' '+change);
    assert.equal(f.jumps.length,1,timing+' '+change);
    assert.equal(f.shots.length,4);
  }
  const changed=await exercise({route(op,f){if(op==='next')f.view.version='replaced-nodes';}});
  assert.equal(changed.jumps.length,1);
});

test('下一行凭据、顺序、总数和检索词先检查，越权或重复密钥不能导航',async()=>{
  for(const patch of [{status:'candidate'},{key:'bad'},{key:key(1)},{key:nonce(1)},{batch:batch(3)},
                      {batch:batch(2,3)},{batch:null},{query:'https://invalid.example/'},{query:'手机号 12345678901'}]){
    const f=await exercise({route(op,f,response){if(op==='next')Object.assign(response,patch);}});
    assert.equal(f.jumps.length,1);
    assert.equal(f.forOp('next').length,1);
    assert.equal(f.shots.length,4);
  }
  const reused=await exercise({count:3,route(op,f,response){if(op==='next'&&f.row===2)response.key=key(1);}});
  assert.equal(reused.jumps.length,2);
  assert.equal(reused.forOp('confirm').length,2);
});

test('交接时点击停止、网站验证、旧页面滞留或整批超时均不捕获下一行',async()=>{
  const stop=await exercise({async route(op,f,response,data,tab){
    if(op==='next')await f.events.click(tab());
  }});
  assert.equal(stop.jumps.length,1);
  assert.equal(stop.badges.at(-1),'停止');
  assert.deepEqual(stop.forOp('stop').map(c=>c.auth),[key(1),key(2)].map(k=>'Bearer '+k));
  for (const options of [
    {neverLeave:true},
    {onLeave:f=>{f.gate='site_challenge';}},
    {onLeave:f=>{f.url='https://passport.jd.com/';}},
    {onLeave:f=>{f.events.activate({tabId:42,windowId:3});}},
    {route(op,f){if(op==='next')f.time=1199999;}}
  ]){
    const f=await exercise(options);
    assert.equal(f.shots.length,4);
    assert.equal(f.forOp('next').length,1);
    assert.equal(f.forOp('confirm').length,1);
    assert.equal(f.badges.at(-1),'中断');
  }
});

test('两行原生无结果经二次确认后继续第三行，空行无选款回执且不传表格或页面数据',async()=>{
  const f=await exercise({count:3,empty:[1,2]});
  assert.deepEqual(f.forOp('empty').map(c=>[c.row,c.auth,c.data]),[1,2].map(n=>[n,'Bearer '+key(n),
    {serial:3,nonce:challenge(n)}]));
  assert.deepEqual(f.forOp('next').map(c=>[c.row,c.auth,c.data]),[1,2].map(n=>[n,'Bearer '+key(n),{nonce:nonce(n)}]));
  assert.deepEqual(f.jumps.map(x=>[x.doc,x.url]),[['launch',home],['list1',home],['list2',home]]);
  assert.deepEqual(f.shots,['home1','home1','list1','home2','home2','list2','home3','home3','list3','item3']);
  assert.deepEqual(f.forOp('confirm').map(c=>c.row),[3]);
  assert.deepEqual(f.forOp('step').filter(c=>c.data.public && !c.data.serial).map(c=>c.row),[1,2,3]);
  assert.ok(f.forOp('step').filter(c=>c.row<3).every(c=>!('table' in c.data)&&!('empty' in c.data)));
  assert.deepEqual(f.captures,[7]);
});

test('单行、末行、非当前屏幕、仅有模型结论或普通动作回执均不可确认空结果',async()=>{
  for (const options of [
    {count:1,noList:true,empty:[1]}, {empty:[2]},
    {route(op,f,r,data){if(op==='step' && data.public && f.kind==='list')
      return {status:'empty_check',serial:r.serial,nonce:challenge(1)};}},
    {route(op,f,r,data){if(op==='step' && data.public && f.kind==='home')
      return {status:'empty_check',serial:r.serial,nonce:challenge(1)};}},
    {empty:[1],route(op,f,r,data){if(op==='step' && data.result && f.kind==='list')
      return {status:'empty_check',serial:r.serial,nonce:challenge(1)};}},
    ...[{nonce:'invalid'},{serial:0},{status:'empty',next:nonce(1)}].map(patch=>({empty:[1],
      route(op,f,r){if(r.status==='empty_check')Object.assign(r,patch);}}))
  ]){
    const f=await exercise(options);
    assert.equal(f.forOp('empty').length,0);
    assert.equal(f.forOp('next').length,Number(options.empty?.[0]===2));
  }
});

test('单项试查不会接受收尾请求，剩一项的批次须有配对标记',async()=>{
  for(const enabled of [true,false]){
    const f=await exercise({noList:true,empty:[1],route(op,f,r,data){
      if(op==='pair')return {key:r.key,query:r.query,...(enabled?{empty_final:true}:{})};
      if(r.status==='empty_check')return {...r,status:'empty_final_check',terminal:true};
      if(op==='empty')return {status:'empty_final',serial:data.serial};
    }});
    assert.equal(f.forOp('empty').length,Number(enabled));
    assert.equal(f.forOp('next').length,0);
    assert.equal(f.badges.at(-1)==='查完',enabled);
  }
});

test('批次末行只接受显式收尾的二读确认，不能授权下一行',async()=>{
  for(const mode of ['ok','changed','unexpected_next','wrong_position','no_flag']){
    const n=mode==='wrong_position'?1:2;
    const f=await exercise({empty:[n],route(op,f,r,data){
      if(r.status==='empty_check'){
        r.status='empty_final_check';
        if(mode!=='no_flag')r.terminal=true;
        if(mode==='changed')f.view.version='changed';
      }
      if(op==='empty'){
        assert.equal(data.terminal,true);
        return {status:'empty_final',serial:r.serial,...(mode==='unexpected_next'?{next:nonce(2)}:{})};
      }
    }});
    assert.equal(f.forOp('empty').length,Number(mode==='ok'||mode==='unexpected_next'),mode);
    assert.equal(f.forOp('next').length,n-1,mode);
    assert.equal(f.badges.at(-1)==='查完',mode==='ok',mode);
  }
});

test('空结果原文、文档、关键词或授权有变化时在下一次请求前中断',async()=>{
  for (const timing of ['empty_check','empty','next'])for(const change of [
    f=>{delete f.view.empty;},f=>{f.view.version='another';},f=>{f.view.loading=true;},
    f=>{f.view.waiting='unknown';},f=>{f.view.table={selected:'unexpected'};},
    f=>{f.view.regions[0].x++;},f=>{f.doc='another';},f=>{f.url+='&keyword=extra';},
    f=>{f.url='https://search.jd.com/Search?keyword=wrong';},f=>{f.active=false;},
    f=>{f.gate='site_challenge';},f=>{f.gate='sign_in_requested';},f=>{f.gate='site_page_error';},
    f=>{f.events.focus(999);f.events.focus(3);},f=>{f.time+=1200000;}
  ]) {
    const f=await exercise({empty:[1],route(op,f,r){if(r.status===timing)change(f);}});
    assert.equal(f.forOp('empty').length,Number(timing!=='empty_check'),timing+' '+change);
    assert.equal(f.forOp('next').length,Number(timing==='next'),timing+' '+change);
    assert.equal(f.forOp('confirm').length,0);
    assert.equal(f.jumps.length,1);
    assert.equal(f.shots.length,3);
  }
});

test('无结果确认的回执必须匹配序号、状态及下一次令牌，失败不重发',async()=>{
  for(const patch of [null,{status:'candidate'},{serial:2},{next:'bad'},{next:challenge(1)},
                      {next:key(1)},{retained:true},{table:{}}]){
    const f=await exercise({empty:[1],route(op,f,r){
      if(op!=='empty')return;
      if(!patch)throw Error('lost');
      Object.assign(r,patch);
    }});
    assert.equal(f.forOp('empty').length,1);
    assert.equal(f.forOp('next').length,0);
    assert.equal(f.jumps.length,1);
  }
});

// These are the real extension worker and session scripts. Only the page,
// clock and host replies are synthetic. No profile, Chrome or model is used.
const minute=60000;
function extended(count,minutes,route,more={}) {
  return exercise({count,minutes:String(minutes),...more,route(op,f,response,data,tab){
    if(op==='pair'||op==='next')response.batch.minutes=minutes;
    return route?.(op,f,response,data,tab);
  }});
}

test('默认整批仍限 20 分钟，显式授权的 19 行共享 92 分钟且只捕获原标签',async t=>{
  // Four public decisions at 42 s simulate the order of magnitude observed
  // in the isolated power-adapter case. Time also advances on every UI wait.
  const latency=(op,f,r,data)=>{if(op==='step' && data.public)f.time+=42000;};
  const first=await exercise({count:19,route:latency});
  assert.equal(first.forOp('confirm').length,7);
  assert.equal(first.badges.at(-1),'中断');
  const full=await extended(19,92,latency);
  assert.deepEqual(full.forOp('confirm').map(c=>c.row),Array.from({length:19},(_,i)=>i+1));
  assert.equal(full.forOp('next').length,18);
  assert.equal(full.forOp('pair').length,1);
  assert.deepEqual(full.captures,[7]);
  assert.equal(full.badges.at(-1),'已存');
  assert.ok(full.time>50*minute && full.time<60*minute);
  assert.deepEqual(full.forOp('stop').map(c=>c.auth),['Bearer '+key(19)]);
  t.diagnostic(JSON.stringify({virtualClock:true,defaultSaved:first.forOp('confirm').length,
    extendedSaved:full.forOp('confirm').length,elapsedMs:full.time,grantedMinutes:92}));
});

test('首配必须有可见清单与后台完全一致的十进制时长，单行、单边、畸形与越界都不能加时',async()=>{
  for(const [display,offer,count=2,noList=false] of [
    [undefined,24],['24',undefined],['',24],['24 ',24],[' 24',24],['024',24],['+24',24],
    ['24.0',24],['24','24'],['24',true],['24',null],['24',24.5],['23',23],['25',25],
    ['120',120,2],['121',121,64],['24',24,1,true],['24',24,2,true]
  ]){
    const f=await exercise({count,minutes:display,noList,route(op,f,r){
      if(op==='pair' && offer!==undefined)r.batch.minutes=offer;
    }});
    assert.deepEqual(f.captures,[],JSON.stringify({display,offer,count}));
    assert.deepEqual(f.jumps,[]);
    assert.deepEqual(f.shots,[]);
    assert.equal(f.badges.at(-1),'中断');
  }
  for (const patch of [undefined,null,{count:1,position:1,minutes:24},{count:2,position:2,minutes:24}]){
    const f=await exercise({minutes:'24',route(op,f,r){if(op==='pair')r.batch=patch;}});
    assert.deepEqual(f.captures,[]);
  }
});

test('后续行不可悄悄增减、取消或引入长时授权，拒绝时撤销刚领到的密钥',async()=>{
  for (const minutes of [23,25,120,undefined,null,'24',false]){
    const f=await extended(2,24,(op,f,r)=>{
      if(op==='next'){
        if(minutes===undefined)delete r.batch.minutes;
        else r.batch.minutes=minutes;
      }
    });
    assert.equal(f.forOp('next').length,1);
    assert.equal(f.jumps.length,1);
    assert.deepEqual(f.forOp('stop').map(c=>c.auth),['Bearer '+key(2)]);
    assert.equal(f.badges.at(-1),'中断');
  }
  const silent=await exercise({route(op,f,r){if(op==='next')r.batch.minutes=24;}});
  assert.equal(silent.forOp('confirm').length,1);
  assert.equal(silent.jumps.length,1);
  assert.equal(silent.badges.at(-1),'中断');
});

test('配对与单行都不得超过 20 分钟，暂停后不重置单行时限',async()=>{
  const latePair=await extended(19,92,(op,f)=>{if(op==='pair')f.time=20*minute;});
  assert.deepEqual(latePair.captures,[]);
  assert.deepEqual(latePair.jumps,[]);
  const lateRow=await extended(19,92,(op,f,r,data)=>{
    if(op==='step' && data.public && f.row===2)f.time+=20*minute;
  });
  assert.equal(lateRow.forOp('confirm').length,1);
  assert.deepEqual(lateRow.actions.filter(x=>x.action==='input_query').map(x=>x.query),[query(1)]);
  assert.equal(lateRow.badges.at(-1),'中断');
  const paused=await extended(19,92,(op,f,r,data)=>{
    if (op==='step' && data.public && !f.pausing) {
      f.pausing=true;
      f.events.focus(999);
    }
  },{onDelay(f){if(f.pausing)f.time+=20*minute;}});
  assert.ok(paused.forOp('hold').some(c=>c.data.reason==='focus'));
  assert.deepEqual(paused.actions,[]);
  assert.equal(paused.shots.length,1);
  assert.equal(paused.badges.at(-1),'中断');
});

test('换行只更新单行计时，整批在授权边界停止且不会操作过期画面',async()=>{
  const stopped=await extended(2,24,(op,f,r,data)=>{
    if(op==='step' && data.public && !data.serial)f.time=f.row===1?14*minute:24*minute;
  });
  assert.equal(stopped.forOp('confirm').length,1);
  assert.deepEqual(stopped.actions.filter(x=>x.action==='input_query').map(x=>x.query),[query(1)]);
  assert.equal(stopped.badges.at(-1),'中断');
  const capped=await extended(64,120,(op,f,r,data)=>{
    if(op==='step' && data.public && !data.serial)f.time=f.row*10*minute;
  });
  assert.equal(capped.forOp('confirm').length,11);
  assert.equal(capped.forOp('next').length,11);
  assert.equal(capped.badges.at(-1),'中断');
});

test('延长模式仍要求本行有效确认，换行时失焦、验证、主动停止都不得继续',async()=>{
  for(const block of [
    f=>{f.events.focus(999);},f=>{f.gate='site_challenge';},f=>{f.gate='sign_in_requested';},
    (f,tab)=>f.events.click(tab()),f=>{f.doc='changed';}
  ]){
    const f=await extended(2,24,(op,f,r,data,tab)=>{if(op==='next')return block(f,tab);});
    assert.equal(f.forOp('confirm').length,1);
    assert.equal(f.jumps.length,1);
    assert.equal(f.shots.length,4);
  }
  const denied=await extended(2,24,(op,f,r)=>{if(op==='confirm')r.retained=false;});
  assert.equal(denied.forOp('next').length,0);
  const empty=await extended(3,28,null,{empty:[1]});
  assert.deepEqual(empty.forOp('empty').map(c=>c.row),[1]);
  assert.deepEqual(empty.forOp('confirm').map(c=>c.row),[2,3]);
});

test('配对中主动停止会撤回新密钥，重新聚焦也不能重新获得过期的 20 分钟',async()=>{
  const stopped=await extended(2,24,(op,f,r,data,tab)=>{if(op==='pair')return f.events.click(tab());});
  assert.deepEqual(stopped.forOp('stop').map(c=>c.auth),['Bearer '+key(1)]);
  assert.deepEqual(stopped.captures,[]);
  assert.deepEqual(stopped.jumps,[]);
  for(const expired of [false,true]){
    const f=await extended(19,92,async(op,f,r,data,tab)=>{
      if(op==='step' && data.public && !f.pausing){
        f.pausing=true;
        f.time=19*minute;
        f.events.focus(999);
        f.events.focus(3);
        f.time+=expired?minute:1000;
        await f.events.click(tab());
      } else if (!expired && op==='step' && data.public && f.pausing) {
        // A resume at minute 19 must not grant this old row until minute 39.
        f.time=20*minute;
      }
    });
    assert.equal(f.captures.length,expired?1:2);
    assert.equal(f.forOp('hold').some(c=>c.data.reason==='resumed'),!expired);
    assert.deepEqual(f.actions,[]);
    assert.equal(f.jumps.length,1);
    assert.equal(f.badges.at(-1),'中断');
  }
});
