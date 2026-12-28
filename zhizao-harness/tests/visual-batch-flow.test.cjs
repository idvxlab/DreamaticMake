'use strict';
// The review server and the extension code are real. JD pages, tab capture
// and model decisions are isolated fixtures. No installed extension or profile.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createHash}=require('node:crypto'),{spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const read=name=>fs.readFileSync(path.join(__dirname,'../tools/visual-extension',name),'utf8');
const id=createHash('sha256').update(Buffer.from(JSON.parse(read('manifest.json')).key,'base64')).digest('hex')
  .slice(0,32).replace(/./g,c=>'abcdefghijklmnop'[parseInt(c,16)]);
const origin='chrome-extension://'+id;
const {home,rows,pages,list,html}=require('./visual-batch-fixture.cjs');

async function offscreen(browser,page) {
  const frame=await browser.newPage({offline:true,serviceWorkers:'block'});
  await frame.route('**/*',r=>r.abort());
  await frame.evaluate(({id,origin})=>{
    const canvas=document.createElement('canvas');
    canvas.width=960; canvas.height=600;
    const ctx=canvas.getContext('2d');
    let track;
    globalThis.put=async data=>{
      const img=new Image();
      img.src='data:image/png;base64,'+data;
      await img.decode();
      ctx.drawImage(img,0,0);
      track.requestFrame();
    };
    setInterval(()=>{ctx.fillRect(0,0,1,1);track?.requestFrame();},45);
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{
      const stream=canvas.captureStream(25);
      track=stream.getVideoTracks()[0];
      return stream;
    }}});
    globalThis.chrome={runtime:{id,getURL:url=>origin+'/'+url,onMessage:{addListener:listener=>{
      globalThis.message=m=>new Promise(resolve=>listener(m,{id,url:origin+'/worker.js'},resolve));
    }}}};
  },{id,origin});
  await frame.addScriptTag({content:read('frame.js')});
  await page.bringToFront();
  return frame;
}

async function drive(browser,base,{interrupt,onlySecond,empty}) {
  const page=await browser.newPage({viewport:{width:960,height:600},offline:true,serviceWorkers:'block'});
  const start=base+'/start',visited=[],steps=[],proposals=[],confirmations=[],badges=[],events={},faults=[];
  const startHTML=await (await fetch(start,{headers:{'Sec-Fetch-Dest':'document'}})).text();
  assert.match(startHTML,/zhizao-pair/);
  await page.route('**/*',route=>{
    const url=route.request().url();
    if(route.request().resourceType()!=='document'||url!==start&&!pages.has(url))return route.abort();
    visited.push(url);
    const content=empty&&url===list(rows[0])?'<div role="status">暂无搜索结果</div>':pages.get(url);
    return route.fulfill({contentType:'text/html; charset=utf-8',body:url===start?startHTML:html(content)});
  });
  let doc=0,starts=0,pairs=0,hops=0,activeKey,nextNonce,removed=false;
  let emptyNonce,emptyVersion,emptyRechecks=0,emptyPosts=0;
  page.on('framenavigated',()=>doc++);
  await page.goto(start);
  const frame=await offscreen(browser,page);
  const tab=()=>({id:12,windowId:8,active:true,url:page.url(),status:'complete'});
  const listen=key=>({addListener:callback=>events[key]=callback});
  const chrome={
    action:{onClicked:listen('click'),setBadgeText:async({text})=>badges.push(text),setTitle:async()=>{},setBadgeBackgroundColor:async()=>{}},
    windows:{get:async()=>({focused:true}),onFocusChanged:listen('focus')},
    tabs:{get:async i=>{assert.equal(i,12);return tab();},onActivated:listen('activate'),onDetached:listen('detach'),onRemoved:listen('remove'),
      update:async(i,{url})=>{assert.equal(i,12);assert.equal(url,home);await page.goto(url);return tab();}},
    offscreen:{createDocument:async o=>assert.equal(o.url,'frame.html'),closeDocument:async()=>{}},
    tabCapture:{getMediaStreamId:async a=>{assert.equal(a.targetTabId,12);return 'fixture-stream';}},
    scripting:{executeScript:async({target,func,args})=>{
      assert.equal(target.tabId,12);
      if(target.documentIds && target.documentIds[0]!==String(doc))throw Error('Stale');
      const before=String(doc);
      // Chrome spreads the worker's argument list. The navigation guard
      // takes two arguments, unlike the single-argument observation calls.
      const result=await page.evaluate(new Function('argv','return ('+func.toString()+')(...argv)'),args);
      if(result?.empty){
        assert.ok(empty && page.url()===list(rows[0]));
        if(emptyNonce){
          assert.equal(result.version,emptyVersion);
          emptyRechecks++;
        }else if(!emptyPosts)emptyVersion=result.version;
      }
      if(result?.gate||result?.result==='denied')faults.push(result.gate||result.result);
      return [{frameId:0,documentId:before,result}];
    }},
    runtime:{sendMessage:async m=>{
      if(m.op==='snap')await frame.evaluate(b=>put(b),(await page.screenshot()).toString('base64'));
      return frame.evaluate(m=>message(m),m);
    }}
  };
  const context=vm.createContext({chrome,setTimeout,URL,AbortSignal,
    importScripts:(...files)=>files.forEach(f=>vm.runInContext(read(f),context)),
    fetch:async(url,options)=>{
      assert.equal(new URL(url).origin,base);
      const route=new URL(url).pathname,data=JSON.parse(options.body);
      try{
        if(route!=='/pair')assert.ok(activeKey && options.headers.Authorization==='Bearer '+activeKey,'wrong row key');
        if(route==='/next')assert.ok(nextNonce && data.nonce===nextNonce,'not the confirmed one-use transition');
        const response=await fetch(url,{...options,headers:{...options.headers,Origin:origin}});
        if(route==='/stop')return response;
        assert.ok(response.ok,route+' '+response.status);
        const reply=await response.clone().json();
        if(route==='/pair'||route==='/next'){
          const first=route==='/pair';
          if(first)pairs++;
          else{hops++;assert.equal(reply.status,'next');nextNonce=null;}
          assert.ok(/^[\w-]{43}$/.test(reply.key) && reply.key!==activeKey,'missing key rotation');
          activeKey=reply.key;
          const which=onlySecond||!first?1:0;
          assert.equal(reply.query,rows[which].query);
          assert.deepEqual(reply.batch,onlySecond?undefined:{count:2,position:which+1});
          steps.push([]);proposals.push([]);
        }
        if(route==='/step' && data.public)steps.at(-1).push(data.serial);
        if(reply.status==='proposal')proposals.at(-1).push(reply.command.action);
        if(reply.status==='empty_check'){
          assert.ok(empty && !hops && emptyVersion && !emptyNonce && !emptyPosts);
          assert.equal(reply.serial,3);
          assert.ok(/^[\w-]{43}$/.test(reply.nonce));
          emptyNonce=reply.nonce;
        }
        if(route==='/empty'){
          assert.ok(empty && !hops && emptyRechecks>0 && emptyNonce && data.nonce===emptyNonce);
          assert.deepEqual(Object.keys(data).sort(),['nonce','serial']);
          assert.equal(data.serial,3);
          assert.equal(reply.serial,3);
          assert.equal(reply.status,'empty');
          assert.ok(/^[\w-]{43}$/.test(reply.next) && reply.next!==emptyNonce);
          nextNonce=reply.next;
          emptyNonce=null;
          emptyPosts++;
        }
        if(route==='/confirm'){
          const which=onlySecond||empty?1:confirmations.length;
          assert.equal(reply.status,'candidate');
          assert.equal(reply.retained,true);
          assert.equal(data.table.link,rows[which].link);
          assert.equal(data.table.selected,rows[which].sku+' '+rows[which].want);
          assert.equal(reply.serial,data.serial);
          if(which===0){assert.ok(/^[\w-]{43}$/.test(reply.next));nextNonce=reply.next;}
          else assert.equal(reply.next,undefined);
          confirmations.push(data.frame_sha256);
        }
        // Remove the dedicated tab after line 2's first acknowledged action.
        // No final comparison for that line can have been delivered yet.
        if(interrupt && hops===1 && route==='/step' && data.serial===1 && data.result==='applied'){
          removed=true;
          events.remove(12);
        }
        return response;
      }catch(err){if(route!=='/stop')faults.push(route+': '+err.message);throw err;}
    }});
  vm.runInContext(read('worker.js'),context);
  const timeout=setTimeout(()=>{faults.push('worker timeout');events.remove(12);},28000);
  try{
    starts++;
    await events.click(tab());
    const msg=JSON.stringify({visited,steps,proposals,badges,faults});
    assert.deepEqual(faults,[],msg);
    assert.equal(starts,1);
    assert.equal(pairs,1,msg);
    assert.equal(hops,onlySecond?0:1,msg);
    assert.equal(removed,interrupt,msg);
    const expected=onlySecond?[rows[1]]:rows;
    assert.equal(emptyPosts,Number(empty),msg);
    assert.deepEqual(visited,[start,...expected.flatMap(r=>interrupt&&r===rows[1]?[home]:
      empty&&r===rows[0]?[home,list(r)]:[home,list(r),r.link])],msg);
    const order=['input_query','click','click','click','read_section'];
    assert.deepEqual(proposals,expected.map(r=>interrupt&&r===rows[1]?order.slice(0,1):
      empty&&r===rows[0]?order.slice(0,2):order),msg);
    assert.deepEqual(steps,proposals.map((row,n)=>empty&&n===0?[0,1,2]:row.map((_,i)=>i)),msg);
    assert.equal(confirmations.length,interrupt||onlySecond||empty?1:2,msg);
    assert.equal(page.context().pages().length,1);
    return confirmations;
  }finally{
    clearTimeout(timeout);
    await Promise.all([page.close(),frame.close()]);
  }
}

for(const [mode,title] of [
  ['normal','只点一次启动，在一个标签页中为两行独立选款、归零序号并核对原文'],
  ['restart','选型中断后同一清单只重启未确认行，已保存回执不变'],
  ['empty','原生无结果提示二次确认后自动核对第二行，首行无回执且仍待查']
])test(title,{timeout:80000},async t=>{
  const restart=mode==='restart',empty=mode==='empty';
  const browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
  t.after(()=>browser.close());
  const python=process.env.ZHIZAO_PYTHON||path.join(process.env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
  const child=spawn(python,['-X','utf8','-B',path.join(__dirname,'visual_batch_host.py'),...mode==='normal'?[]:['--'+mode]],
    {windowsHide:true,stdio:['ignore','pipe','pipe']});
  t.after(()=>{if(child.exitCode===null)child.kill();});
  const closed=new Promise((resolve,reject)=>{child.on('error',reject);child.on('close',resolve);});
  let errors='',launches=0,summary;
  const frames=[];
  child.stderr.on('data',s=>errors+=s);
  for await(const line of createInterface({input:child.stdout})){
    const data=JSON.parse(line);
    if(data.port){
      assert.equal(data.attempt,launches);
      assert.ok(launches<(restart?2:1),'unexpected additional start page');
      frames.push(...await drive(browser,'http://127.0.0.1:'+data.port,
        {interrupt:restart&&launches===0,onlySecond:launches===1,empty}));
      launches++;
    }
    if(data.batch_test)summary=data;
  }
  assert.equal(await closed,0,errors);
  assert.equal(launches,restart?2:1);
  assert.equal(summary.unchanged,true);
  assert.deepEqual(summary.proofs.map(r=>r.digest),frames);
  assert.deepEqual(summary.proofs.map(r=>r.link),rows.slice(empty?1:0).map(r=>r.link));
  assert.deepEqual(summary.proofs.map(r=>r.line),empty?[2]:[1,2]);
  assert.deepEqual(summary.runs[0].empty,empty?[0]:[]);
});
