'use strict';
// All site requests are fulfilled locally. No extension installation or real
// browser profile. Only an explicit opt-in replaces scripted model decisions.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createHash}=require('node:crypto');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const root=path.join(__dirname,'../tools/visual-extension');
const read=file=>fs.readFileSync(path.join(root,file),'utf8');
const manifest=JSON.parse(read('manifest.json'));
const id=createHash('sha256').update(Buffer.from(manifest.key,'base64')).digest('hex').slice(0,32)
  .replace(/./g,v=>'abcdefghijklmnop'[parseInt(v,16)]);
const origin='chrome-extension://'+id;
test('只声明本机与京东三个公开来源，无调试、全站、账号、自动注入或后台存储权限',()=>{
  assert.deepEqual(manifest.permissions.sort(),['activeTab','offscreen','scripting','tabCapture']);
  assert.deepEqual(manifest.host_permissions.sort(),['http://127.0.0.1/*','https://item.jd.com/*','https://search.jd.com/*','https://www.jd.com/*']);
  assert.equal(manifest.content_scripts,undefined);
  assert.equal(manifest.externally_connectable,undefined);
  assert.equal(manifest.background.service_worker,'worker.js');
  assert.doesNotMatch(read('worker.js')+read('session.js'),/playwright|chrome\.debugger|document\.cookie|localStorage/);
});
const {home,list,item,docs,html,alternate,otherProducts,sibling,siblingPages,host}=require('./visual-extension-fixture.cjs');

for(const [retain,rejected,title,premature,cross,variantUrl] of [
  [false,false,'只读试查仅回读所选分段，清单不变'],
  [true,false,'明确保存时最终回读成功，清单旁独立投影工程复核结果'],
  [true,false,'提前读取不合格款时重新观察，再由视觉决策切款，只保存最后的独立回读',true],
  [true,false,'本页两款均不合适，返回原列表改选另一商品，仅保留新款和先前排除理由',true,true],
  [true,false,'换款导致商品编号变化，等标题与高亮一致后下滚，只保留新编号的分款参数',false,false,true],
  [true,true,'最终回读中其他款参数变化，不保留任何候选']
]) test('扩展与本机回环在本地页面搜索、进详情、从 24V 切至 12V · '+title,
  {timeout:process.env.ZHIZAO_TEST_REAL_VISUAL==='1'?660000:30000},async t=>{
  const real=process.env.ZHIZAO_TEST_REAL_VISUAL==='1' && retain && !rejected && !variantUrl && (!premature || cross);
  const {base,closed}=await host(t,retain,rejected,real,premature,cross,variantUrl);
  // In the live-model exercise the best title match has no usable option.
  // The fallback has a generic title. Neither the model nor the extension
  // receives URLs, an action sequence or a suggested click target.
  const pages=cross && real ? {...otherProducts,[list]:
    '<a href="'+item+'"><h3>微型电机 12V 多种电压可选</h3></a>'+
    '<a href="'+alternate+'" style="top:190px"><h3>直流电机 多规格</h3></a>'} : cross?otherProducts:variantUrl?siblingPages:docs;
  const selected=cross?alternate:variantUrl?sibling:item;
  const browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:960,height:600},offline:true,serviceWorkers:'block'});
  const visited=[],badges=[],events={},requests=[],faults=[],itemFrames=[];
  const start=base+'/start';
  const welcome=await (await fetch(start,{headers:{'Sec-Fetch-Dest':'document'}})).text();
  assert.match(welcome,/zhizao-pair/);
  await page.route('**/*',route=>{
    const url=route.request().url();
    if (url!==start && !Object.hasOwn(pages,url)) return route.abort();
    visited.push(url);
    return route.fulfill({contentType:'text/html; charset=utf-8',body:url===start?welcome:html(pages[url])});
  });
  let doc=0;
  page.on('framenavigated',()=>doc++);
  await page.goto(start);
  // This second page processes only the synthetic fixture screenshot.
  const frame=await browser.newPage({offline:true,serviceWorkers:'block'});
  await frame.route('**/*',route=>route.abort());
  await frame.evaluate(({id,origin})=>{
    const canvas=document.createElement('canvas');
    canvas.width=960;canvas.height=600;
    const ctx=canvas.getContext('2d');
    const stream=canvas.captureStream(25);
    const track=stream.getVideoTracks()[0];
    globalThis.put=async b64=>{
      const image=new Image();image.src='data:image/png;base64,'+b64;
      await image.decode();ctx.drawImage(image,0,0);track.requestFrame();
    };
    setInterval(()=>{ctx.fillRect(0,0,1,1);track.requestFrame();},45);
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>stream}});
    globalThis.chrome={runtime:{id,getURL:s=>origin+'/'+s,onMessage:{addListener:f=>{
      globalThis.message=m=>new Promise(resolve=>f(m,{id,url:origin+'/worker.js'},resolve));
    }}}};
  },{id,origin});
  await frame.addScriptTag({content:read('frame.js')});
  await page.bringToFront();
  const tab=()=>({id:12,windowId:8,active:true,url:page.url(),status:'complete'});
  const listen=key=>({addListener:callback=>events[key]=callback});
  const chrome={
    action:{onClicked:listen('click'),setBadgeText:async({text})=>badges.push(text),setTitle:async()=>{},setBadgeBackgroundColor:async()=>{}},
    windows:{get:async()=>({focused:true}),onFocusChanged:listen('focus')},
    tabs:{get:async()=>tab(),onActivated:listen('activate'),onDetached:listen('detach'),onRemoved:listen('remove'),
      update:async(i,{url})=>{assert.equal(i,12);assert.equal(url,home);await page.goto(url);}},
    offscreen:{createDocument:async o=>assert.equal(o.url,'frame.html'),closeDocument:async()=>{}},
    tabCapture:{getMediaStreamId:async args=>{assert.equal(args.targetTabId,12);return 'fixture-stream';}},
    scripting:{executeScript:async({target,func,args})=>{
      assert.equal(target.tabId,12);
      if (target.documentIds && target.documentIds[0]!==String(doc)) throw Error('Stale');
      const before=String(doc);
      // The worker's back navigation passes both the current and the destination URL.
      const result=await page.evaluate(new Function('argv','return ('+func.toString()+')(...argv)'),args);
      if (result?.gate || result?.result==='denied') faults.push(result.gate||result.result);
      return [{frameId:0,documentId:before,result}];
    }},
    runtime:{sendMessage:async m=>{
      if (m.op==='snap') {
        if(variantUrl && [item,sibling].includes(page.url())) itemFrames.push(await page.evaluate(()=>[
          location.href,document.querySelector('.selected').textContent,document.querySelector('h1').textContent,scrollY>0
        ]));
        else if(page.url()===item || page.url()===alternate) itemFrames.push(await page.evaluate(()=>[
          window.variantClicks,document.querySelector('.selected').textContent,document.querySelector('h1').textContent
        ]));
        await frame.evaluate(b=>put(b),(await page.screenshot()).toString('base64'));
      }
      const result=await frame.evaluate(m=>message(m),m);
      if (!result.ok) faults.push(m.op);
      return result;
    }}
  };
  const context=vm.createContext({chrome,setTimeout,URL,AbortSignal,
    importScripts:(...files)=>files.forEach(file=>vm.runInContext(read(file),context)),
    fetch:async(url,options)=>{
      assert.equal(new URL(url).origin,base);
      const route=new URL(url).pathname;
      requests.push(route);
      if (route==='/confirm' && rejected) {
        const data=JSON.parse(options.body);
        data.table.sections[1].lines[1]='产品尺寸：28*30*40mm';
        options={...options,body:JSON.stringify(data)};
      }
      try {
        const response=await fetch(url,{...options,headers:{...options.headers,Origin:origin}});
        if (!response.ok) faults.push(route+response.status);
        return response;
      } catch(e) {if(route!=='/stop')faults.push(route);throw e;}
    }});
  vm.runInContext(read('worker.js'),context);
  const watchdog=setTimeout(()=>events.remove(12),real?630000:cross?21000:14000);
  try {await events.click(tab());} finally {clearTimeout(watchdog);}
  const out=await closed;
  if(real) console.log(JSON.stringify({mode:'real_model_local_fixture',badges,faults,
    decisions:out.lines.filter(s=>s.model_step).map(s=>s.model_step),excluded:out.lines.at(-1)?.projected?.excluded,
    calls:out.lines.filter(s=>s.inference).map(s=>s.inference),turns:out.lines.filter(s=>s.turn).map(s=>s.turn),
    outcome:out.lines.find(s=>s.outcome)?.outcome,review:out.lines.at(-1)?.projected?.review}));
  const debug=JSON.stringify({badges,visited,faults,requests,errors:out.errors,turns:out.lines.map(v=>v.turn?.result||v.outcome?.reason)});
  assert.equal(badges.at(-1),rejected?'中断':retain?'已存':'候选',debug);
  assert.equal(out.code,0,debug);
  assert.equal(out.lines.at(-1).unchanged,true);
  assert.deepEqual(visited,[start,home,list,item,...cross?[list,alternate]:variantUrl?[sibling]:[]]);
  if(variantUrl) assert.deepEqual(itemFrames,[
    [item,'标准款 24V','直流电机 标准款 24V',false],
    [sibling,'标准款 12V','直流电机 标准款 12V',false],
    [sibling,'标准款 12V','直流电机 标准款 12V',true]
  ]);
  else if(!real) assert.deepEqual(itemFrames,[
    ...premature?[[0,'标准款 24V','直流电机 标准款 24V']]:[],
    [0,'标准款 24V','直流电机 标准款 24V'],[cross?0:1,'标准款 12V','直流电机 标准款 12V']
  ]);
  assert.ok(requests.includes('/poll'));
  if (real) {
    const steps=out.lines.filter(s=>s.turn?.result==='applied').map(s=>s.turn.action);
    assert.deepEqual(steps.filter(s=>!['wait','scroll_down','scroll_up'].includes(s)),
      ['input_query','click','click',...cross?['back']:[],'click','read_section']);
  } else if(variantUrl) {
    assert.deepEqual(out.lines.filter(s=>s.turn).map(s=>[s.turn.action,s.turn.result]),
      ['input_query','click','click','click','scroll_down','read_section'].map(action=>[action,'applied']));
  } else if(cross) {
    assert.deepEqual(out.lines.filter(s=>s.turn).map(s=>[s.turn.action,s.turn.result]),[
      ['input_query','applied'],['click','applied'],['click','applied'],['read_section','reconsider_product'],
      ['back','applied'],['click','applied'],['read_section','applied']
    ]);
  } else assert.deepEqual(out.lines.filter(s=>s.turn).map(s=>s.turn.result),
    premature?['applied','applied','applied','reconsider_variant','applied','applied']:Array(5).fill('applied'));
  const result=out.lines.find(s=>s.outcome).outcome;
  assert.equal(requests.filter(s=>s==='/confirm').length,Number(retain));
  assert.equal(out.lines.find(s=>s.extension==='delivered')?.frame_sha256,rejected?undefined:result.frame_sha256);
  assert.equal(out.lines.find(s=>s.extension==='retained')?.frame_sha256,retain&&!rejected?result.frame_sha256:undefined);
  const candidate=out.lines.at(-1).projected;
  if(retain&&!rejected) {
    assert.equal(candidate.link,selected);
    if(cross) {
      assert.deepEqual(candidate.excluded,[{conflicts:['工作电压=12 V'],different_product:true}]);
      assert.doesNotMatch(JSON.stringify(candidate),/2312\.html|36V/);
    }
    assert.equal(candidate.variant,'标准款 12V');
    assert.match(candidate.version,/^[a-f0-9]{64}$/);
    assert.equal(candidate.version,out.lines.find(s=>s.visual_version).visual_version);
    assert.equal(candidate.review.status,'blocked');
    assert.equal(candidate.review.technical.status,'unresolved');
    assert.deepEqual(candidate.review.technical.documents,[]);
    assert.equal(out.lines.find(v=>v.catalog==='complete').tools,0);
    assert.ok(Array.isArray(candidate.review.checks));
    assert.deepEqual(candidate.quotes,result.evidence.quotes);
    assert.doesNotMatch(JSON.stringify(candidate),/24V|隐私|png|token_urlsafe/);
  } else assert.equal(candidate,null);
  assert.equal(result.evidence.variant,'标准款 12V');
  assert.deepEqual(result.evidence.quotes,['工作电压：12V','产品尺寸：20*30*40mm']);
  assert.doesNotMatch(JSON.stringify(result),/24V|隐私|png|token_urlsafe/);
  assert.equal(page.url(),selected);
});
