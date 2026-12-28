'use strict';
// Isolated Chrome for Testing only. No existing profile or remote debugger,
// no vendor network. The test controls browser startup, the local HTML
// fixtures and a toolbar invocation. It never sends merchandise actions,
// debugger commands to the extension worker or pixels to the Python host.
const {test}=require('node:test'),assert=require('node:assert/strict');
const path=require('node:path'),os=require('node:os'),fs=require('node:fs/promises');
const {spawn}=require('node:child_process'),{once}=require('node:events');
const {setTimeout:delay}=require('node:timers/promises');
const {home,list,item,docs,html,host,alternate,otherProducts,gridPages,gridComparison}=require('./visual-extension-fixture.cjs');
const batch=require('./visual-batch-fixture.cjs');
const root=path.resolve(__dirname,'../tools/visual-extension');
const id='obphfkhmiejoggfgedkdnhaekhomajmd';
const enabled=process.env.ZHIZAO_NATIVE_EXTENSION_TEST==='1';
const real=process.env.ZHIZAO_TEST_REAL_VISUAL==='1';
const slow=process.env.ZHIZAO_NATIVE_SLOW==='1';
const handoff=process.env.ZHIZAO_NATIVE_HANDOFF==='1';
const power=process.env.ZHIZAO_NATIVE_POWER==='1';
const servo=process.env.ZHIZAO_NATIVE_SERVO==='1';
const continuous=process.env.ZHIZAO_NATIVE_CONTINUOUS==='1';
async function browser(t,{documents=docs,render=html,height=600}={}) {
  // Use the project's testing binary, never a system Chrome/Edge.
  const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
  const exe=chromium.executablePath();
  await fs.access(exe);
  assert.ok(!root.includes(','));
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'zhizao-extension-test-'));
  const p=spawn(exe,['--headless=new','--no-first-run','--no-default-browser-check',
    '--disable-sync','--disable-default-apps','--disable-background-networking',
    '--disable-component-update','--proxy-server=http://127.0.0.1:1',
    '--window-size=960,'+height,'--force-device-scale-factor=1','--remote-debugging-pipe',
    '--disable-extensions-except='+root,'--load-extension='+root,'--user-data-dir='+dir,'about:blank'],
    {stdio:['ignore','ignore','ignore','pipe','pipe'],windowsHide:true});
  let seq=0,buf='',pageId,session;
  const pending=new Map(),visited=[],issues=[],blocked=[];
  const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{
    const id=++seq;
    const timer=setTimeout(()=>{pending.delete(id);reject(Error('Timeout in '+method));},6000);
    pending.set(id,r=>{
      clearTimeout(timer);
      if (r.error) reject(Error(method+' '+r.error.message)); else resolve(r.result);
    });
    p.stdio[3].write(JSON.stringify({id,method,params,sessionId})+'\0');
  });
  const page=(m,params)=>send(m,params,session);
  t.after(async()=>{
    if (p.exitCode==null) {
      await send('Browser.close').catch(()=>{});
      if (p.exitCode==null) await Promise.race([once(p,'close'),delay(2500)]);
      if (p.exitCode==null) p.kill();
    }
    assert.ok(path.dirname(dir)===os.tmpdir() && path.basename(dir).startsWith('zhizao-extension-test-'));
    await fs.rm(dir,{recursive:true,force:true,maxRetries:6,retryDelay:250});
  });
  p.stdio[4].setEncoding('utf8');
  p.stdio[4].on('data',data=>{
    buf+=data;
    let n;
    while ((n=buf.indexOf('\0'))>=0) {
      const r=JSON.parse(buf.slice(0,n));buf=buf.slice(n+1);
      if (r.id) {const answer=pending.get(r.id);pending.delete(r.id);answer?.(r);}
      if (r.method==='Fetch.requestPaused') {
        const {requestId,request,resourceType}=r.params;
        if (resourceType==='Document' && Object.hasOwn(documents,request.url)) {
          visited.push(request.url);
          const loading=handoff && request.url===home?
            '<div class="loading">加载中</div><script>setTimeout(()=>document.querySelector(".loading").remove(),3500)</script>':'';
          void page('Fetch.fulfillRequest',{requestId,responseCode:200,
            responseHeaders:[{name:'Content-Type',value:'text/html; charset=utf-8'}],
            body:Buffer.from(render(loading+documents[request.url])).toString('base64')}).catch(e=>issues.push(e.message));
        } else {
          if (resourceType==='Document') blocked.push('unexpected document');
          void page('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'}).catch(()=>{});
        }
      }
    }
  });
  const {product}=await send('Browser.getVersion');
  const targets=async()=>(await send('Target.getTargets')).targetInfos;
  for (let i=0;i<90;i++) {
    const ts=await targets();
    pageId=ts.find(t=>t.type==='page' && t.url==='about:blank')?.targetId;
    if (pageId && ts.some(t=>t.type==='service_worker' && t.url==='chrome-extension://'+id+'/worker.js')) break;
    await delay(75);
  }
  assert.ok(pageId && (await targets()).some(t=>t.url==='chrome-extension://'+id+'/worker.js'),'extension did not load');
  session=(await send('Target.attachToTarget',{targetId:pageId,flatten:true})).sessionId;
  await page('Page.enable');
  await page('Fetch.enable',{patterns:[{urlPattern:'https://*'},{urlPattern:'http://*.jd.com/*'}]});
  await page('Page.bringToFront');
  const read=async expression=>(await page('Runtime.evaluate',{expression,returnByValue:true})).result.value;
  const box=await read('[innerWidth,innerHeight,outerWidth,outerHeight]');
  if (box[0]!==960 || box[1]!==height) {
    const {windowId}=await send('Browser.getWindowForTarget',{targetId:pageId});
    await send('Browser.setWindowBounds',{windowId,bounds:{width:box[2]+960-box[0],height:box[3]+height-box[1]}});
    await delay(250);
  }
  const viewport=await read('[innerWidth,innerHeight,devicePixelRatio]');
  assert.deepEqual(viewport,[960,height,1]);
  t.diagnostic(JSON.stringify({product,viewport,extension:id,workerDebugger:false,fixtureOnly:true,realModel:real,slow}));
  return {page,send,read,targets,visited,blocked,issues,
    async activate(){
      const {targetInfos}=await send('Target.getTargets',{filter:[{type:'tab'}]});
      assert.equal(targetInfos.length,1);
      await send('Extensions.triggerAction',{id,targetId:targetInfos[0].targetId});
    }};
}

async function startTab(app,base,checkLaunch) {
  await app.page('Page.navigate',{url:base+'/start'});
  for(let i=0;i<60 && !await app.read("!!document.querySelector('meta[name=zhizao-pair]')");i++) await delay(80);
  assert.equal(await app.read("document.hasFocus() && !!document.querySelector('meta[name=zhizao-pair]')"),true);
  if(checkLaunch)await checkLaunch();
  await app.activate();
}

for (const unloaded of [false,true]) test('原生扩展'+(unloaded?'白屏':'下架')+'自动恢复 · 同词列表换商品后只保留第二件', {
  skip:!enabled||slow||handoff||power||continuous,timeout:real?750000:unloaded?155000:65000
},async t=>{
  if(real) assert.ok(Number(process.env.ZHIZAO_QUOTA_MIN)>=50);
  // The first card opened is unavailable, regardless of which one the model picks.
  let unavailable;
  const detail=url=>{
    unavailable??=url;
    const shell='<div id="app"></div><aside class="right-toolbar" style="position:fixed;right:0;top:100px;width:50px">返回顶部</aside>';
    return url===unavailable?(unloaded?shell:'<main><h1>该商品已下架</h1></main>'):otherProducts[alternate];
  };
  const documents={
    [home]:docs[home],
    [list]:'<a href="'+item+'"><h3>微型电机 12V 多款可选</h3></a>'+
      '<a href="'+alternate+'" style="top:190px"><h3>直流微型电机 12V</h3></a>',
    get [item](){return detail(item);},get [alternate](){return detail(alternate);}
  };
  // The generic fixture adds a visible privacy marker. Such a document
  // is not blank. Use an empty app container and only a fixed utility rail.
  const render=body=>unloaded && body.startsWith('<div id="app">')?
    '<!doctype html><meta charset="utf-8"><title>商品详情</title><body style="background:#f5f7fa">'+body+'</body>':html(body);
  const app=await browser(t,{documents,render});
  const {base,closed,lines}=await host(t,true,false,real,false,false,false,{native:true,delisted:!unloaded,unloaded});
  await startTab(app,base);
  let result,offscreen=false,last=0;
  for(let i=0;i<(real?1500:unloaded?275:95);i++){
    result=await Promise.race([closed,delay(450)]);
    if(last!==lines.length){
      const events=lines.slice(last).filter(v=>v.model_step||v.turn||v.hold||v.waiting||v.inference);
      if(events.length)console.log(JSON.stringify({seconds:Math.round(process.uptime()),pages:app.visited.length,events}));
      last=lines.length;
    }
    if(result) break;
    if(!offscreen)offscreen=(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');
    assert.ok(!lines.some(v=>v.hold),'不能用手动恢复替代自动返回 '+JSON.stringify(lines.filter(v=>v.hold)));
  }
  t.diagnostic(JSON.stringify({visited:app.visited,offscreen,errors:result?.errors.slice(-500),
    results:lines.filter(v=>v.turn).map(v=>v.turn.result),real}));
  assert.ok(result);
  assert.equal(result.code,0,result.errors);
  assert.ok(offscreen);
  assert.deepEqual(app.blocked,[]);
  assert.deepEqual(app.issues,[]);
  const next=unavailable===item?alternate:item;
  assert.deepEqual(app.visited,[home,list,unavailable,list,next]);
  assert.equal(lines.filter(v=>v.turn?.result==='item_unavailable').length,unloaded?0:1);
  assert.equal(lines.filter(v=>v.turn?.result==='detail_not_loaded').length,unloaded?1:0);
  if(unloaded) {
    assert.ok(lines.some(v=>v.waiting==='detail_wait'));
    assert.equal(lines.filter(v=>v.waiting==='detail_not_loaded_return').length,1);
  }
  assert.equal(lines.filter(v=>v.hold).length,0);
  if(real)assert.ok(lines.some(v=>v.model_step?.skipped===1 && v.model_step.action==='click'));
  assert.equal(lines.at(-1).unchanged,true);
  const chosen=lines.at(-1).projected;
  assert.equal(chosen.link,next);
  assert.equal(chosen.variant,'标准款 12V');
  assert.deepEqual(chosen.quotes,['工作电压：12V','产品尺寸：20*30*40mm']);
  assert.equal(chosen.review.technical.status,'unresolved');
  assert.ok(!JSON.stringify(chosen).includes(unavailable));
});

test('原生扩展摘录后续查 · 同一行由模型返回原列表，首件摘录与第二件款式各自确认',{
  skip:!enabled||slow||handoff||power||continuous,timeout:real?800000:80000
},async t=>{
  if(real) assert.ok(Number(process.env.ZHIZAO_QUOTA_MIN)>=50);
  const app=await browser(t,{documents:gridComparison()});
  const {base,closed,lines}=await host(t,true,false,real,false,false,false,
    {native:true,single:'grid',compareGrid:true});
  await startTab(app,base);
  let result,offscreen=false,last=0;
  for(let i=0;i<(real?1650:135);i++){
    result=await Promise.race([closed,delay(450)]);
    const events=lines.slice(last).filter(e=>e.inference||e.model_step||e.hold||e.turn||e.waiting||
      e.excerpt_continued||e.excerpt_view||e.visual_version||e.identical_list_on_return!==undefined);
    if(events.length) console.log(JSON.stringify({compareGrid:true,events}));
    last=lines.length;
    if(result)break;
    if(!offscreen)offscreen=(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');
    assert.ok(!lines.some(e=>e.hold),'unexpected handoff');
  }
  const steps=lines.filter(e=>e.turn).map(e=>e.turn);
  t.diagnostic(JSON.stringify({visited:app.visited,offscreen,turns:steps.map(e=>[e.action,e.result])}));
  assert.ok(result,'native comparison timed out');
  assert.equal(result.code,0,result.errors);
  assert.ok(offscreen);
  assert.deepEqual([app.issues,app.blocked],[[],[]]);
  const saved=lines.at(-1),excerpt=saved.excerpt,candidate=saved.projected;
  assert.deepEqual(app.visited,[home,list,excerpt.link,list,candidate.link]);
  assert.notEqual(excerpt.link,candidate.link);
  assert.deepEqual(steps.map(s=>s.step),steps.map((_,i)=>i+1));
  assert.equal(saved.serial,steps.length);
  const applied=steps.filter(s=>s.result==='applied').map(s=>s.action);
  assert.equal(applied.filter(s=>s==='read_section').length,2);
  assert.equal(applied.filter(s=>s==='back').length,1);
  if(!real){
    assert.deepEqual(app.visited,[home,list,item,list,alternate]);
    assert.deepEqual(applied,['input_query','click','click','read_section','back','click','read_section']);
    assert.equal(saved.serial,7);
    assert.equal(saved.grid_step,4);
  }
  const versions=lines.filter(v=>v.visual_version);
  assert.deepEqual(versions.map(v=>v.visual_version),[excerpt.version,candidate.version]);
  assert.ok(versions[0].excerpt && !versions[1].excerpt);
  assert.equal(lines.filter(e=>e.excerpt_continued).length,1);
  assert.ok(lines.some(e=>e.excerpt_view?.on_saved_page===true));
  assert.ok(lines.some(e=>e.excerpt_view?.on_saved_page===false));
  assert.ok(!steps.some(s=>['item_unavailable','detail_not_loaded'].includes(s.result)));
  assert.equal(excerpt.heading,'商品详情');
  assert.deepEqual(excerpt.quotes,['额定电流：1A','额定功率：1 W']);
  assert.equal(candidate.variant,'标准款 12V');
  assert.equal(candidate.heading,'12V');
  assert.deepEqual(candidate.quotes,['工作电压：12V','产品尺寸：20*30*40mm']);
  assert.equal(saved.unchanged,true);
  assert.equal(await app.read('window.variantClicks'),0);
});

test('原生扩展单款表格 · 默认款只保存商家摘录，不生成选型结果',{
  skip:!enabled||slow||handoff||power||continuous,timeout:real?570000:60000
},async t=>{
  if(real) assert.ok(Number(process.env.ZHIZAO_QUOTA_MIN)>=50);
  const app=await browser(t,{documents:gridPages});
  const {base,closed,lines}=await host(t,true,false,real,false,false,false,{native:true,single:'grid'});
  await startTab(app,base);
  let result,offscreen=false,last=0;
  for(let i=0;i<(real?1100:100);i++){
    result=await Promise.race([closed,delay(450)]);
    const events=lines.slice(last).filter(e=>e.inference||e.model_step||e.hold||e.turn||e.waiting);
    if(events.length) console.log(JSON.stringify({grid:true,events}));
    last=lines.length;
    if(result)break;
    if(!offscreen)offscreen=(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');
    assert.ok(!lines.some(e=>e.hold),'unexpected handoff');
  }
  t.diagnostic(JSON.stringify({visited:app.visited,offscreen,turns:lines.filter(e=>e.turn).map(e=>e.turn.result)}));
  assert.ok(result,'native grid review timed out');
  assert.equal(result.code,0,result.errors);
  assert.ok(offscreen);
  assert.deepEqual(app.visited,[home,list,item]);
  assert.deepEqual([app.issues,app.blocked],[[],[]]);
  assert.equal(await app.read('window.clicks'),0);
  assert.ok(lines.some(e=>e.extension==='retained'));
  assert.equal(lines.filter(e=>e.turn?.action==='read_section'&&e.turn.result==='applied').length,1);
  const saved=lines.at(-1);
  assert.equal(saved.unchanged,true);
  assert.equal(saved.projected,null);
  const excerpt=saved.excerpt;
  assert.equal(excerpt.status,'excerpt');
  assert.equal(excerpt.product,'微型直流电机 默认');
  assert.equal(excerpt.link,item);
  assert.equal(excerpt.variant,'默认');
  assert.equal(excerpt.heading,'商品详情');
  assert.deepEqual(excerpt.quotes,['额定电流：1A','额定功率：1 W']);
  assert.doesNotMatch(JSON.stringify(excerpt),/扭矩|定位精度|额定转速|试验样品|876543210111|产品类型|隐私/);
  assert.ok(!Object.hasOwn(excerpt,'review'));
});

for(const distant of [false,true]) for(const single of ['selected','model']) test('原生扩展单款 '+single+
    (distant?' · 跨屏核对参数':'')+' · 确认型号且不触发换款',{
  skip:!enabled||slow||handoff||power||continuous,timeout:real?570000:60000
},async t=>{
  if(real) assert.ok(Number(process.env.ZHIZAO_QUOTA_MIN)>=50);
  const fields=['型号：AX-501','工作电压：12V','产品尺寸：20*30*40mm'];
  const documents={
    [home]:docs[home],
    [list]:'<a href="'+item+'"><h3>微型电机 12V</h3></a>',
    [item]:'<h1>微型直流电机 AX-501</h1>'+
      (single==='selected'?'<div class="skuPanel" data-group="规格"><span class="skuItem selected" data-sku="2312">AX-501</span></div>':'')+
      (distant?'<style>#description{margin-top:2000px}</style>':'')+
      '<div id="description"><h4>AX-501</h4><ul>'+fields.map(v=>'<li>'+v+'</li>').join('')+'</ul></div>'+
      '<script>window.clicks=0;document.addEventListener("click",()=>window.clicks++)</script>'
  };
  const app=await browser(t,{documents});
  const {base,closed,lines}=await host(t,true,false,real,false,false,false,{native:true,single,distant});
  await startTab(app,base);
  let result,offscreen=false,last=0;
  for(let i=0;i<(real?1100:98);i++){
    result=await Promise.race([closed,delay(450)]);
    if(lines.length>last) {
      const events=lines.slice(last).filter(e=>e.inference||e.model_step||e.hold||e.turn||e.waiting);
      if(events.length) console.log(JSON.stringify({single,distant,events}));
      last=lines.length;
    }
    if(result)break;
    if(!offscreen)offscreen=(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');
    assert.ok(!lines.some(e=>e.hold),'unexpected handoff');
  }
  assert.ok(result);
  assert.equal(result.code,0,result.errors);
  assert.ok(offscreen);
  assert.deepEqual(app.visited,[home,list,item]);
  assert.deepEqual([app.issues,app.blocked],[[],[]]);
  assert.equal(await app.read('window.clicks'),0);
  if(distant){
    assert.ok(lines.some(e=>e.turn?.action==='scroll_down'&&e.turn.result==='applied'));
    assert.ok(await app.read('scrollY>1200 && document.querySelector("h1").getBoundingClientRect().bottom<0'));
  }
  assert.equal(lines.at(-1).unchanged,true);
  const chosen=lines.at(-1).projected;
  assert.equal(chosen.link,item);
  assert.equal(chosen.variant,'AX-501');
  assert.deepEqual(chosen.quotes,fields);
  assert.equal(chosen.review.technical.status,'restricted');
  assert.deepEqual(chosen.review.technical.documents,[]);
  assert.equal(chosen.review.status,'blocked');
  assert.ok(lines.some(e=>e.extension==='retained'));
  assert.equal(lines.filter(e=>e.turn?.action==='read_section' && e.turn.result==='applied').length,1);
});

// Three repetitions of each heading with very different content. A taller
// viewport isolates grouping and variant choice from cross-screen scrolling.
for (const images of [false,true]) test('原生扩展分区 · '+(images?'图片分界':'文字分界')+' · 换款后只读所选规格表',{
  skip:!enabled||slow||handoff||power||continuous,timeout:real?570000:60000
},async t=>{
  if(real) assert.ok(Number(process.env.ZHIZAO_QUOTA_MIN)>=50);
  const labels=['12V','24V'];
  const fields=labels.map((v,i)=>['工作电压：'+v,'重量：'+(images?'9±1g':'9g'),'产品尺寸：'+(i?'25':'20')+'*30*40mm',
    ...Array.from({length:i?9:12},(_,j)=>'尺寸'+(j+1)+'：'+(j+2)+' mm')]);
  const banner=label=>images
    ?'<img width="560" height="32" alt="" src="data:image/svg+xml,'+encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="560" height="32"><rect width="560" height="32" fill="#eee"/>'+
      '<text x="8" y="22">'+label+'</text></svg>')+'">'
    :'<h2>'+label+'</h2>';
  const section=(name,content)=>'<section>'+banner(name)+
    labels.map((h,i)=>'<h3>'+h+'</h3>'+content(i)).join('')+'</section>';
  const ul=rows=>'<ul>'+rows.map(v=>'<li>'+v+'</li>').join('')+'</ul>';
  const markup=section('产品介绍',i=>'<p>'+(i?'平稳运行。':'用于桌面作品。')+'</p>')+
    section('技术规格',i=>ul(fields[i]))+section('配送清单',()=>ul(['9g 电机 1个','线束及附件 1套']));
  const css='<style>#description{width:710px;margin-top:120px;font:14px/18px sans-serif}'+
    'section :is(h2,h3,ul,p,li){padding:0;margin:0;font-size:14px;line-height:18px;list-style:none}'+
    'section img{display:block}</style>';
  const documents={[home]:docs[home],[list]:'<a href="'+item+'"><h3>微型电机 12V</h3></a>',
    [item]:css+docs[item].replace(/<div id="description">.*?<\/div>/,
    '<div id="description">'+markup+'</div>')};
  const app=await browser(t,{documents,height:900});
  const {base,closed,lines}=await host(t,true,false,real,false,false,false,{native:true,groups:true});
  await startTab(app,base);
  let result,last=0;
  for(let i=0;i<(real?1100:110);i++) {
    result=await Promise.race([closed,delay(450)]);
    const events=lines.slice(last).filter(e=>e.inference||e.model_step||e.hold||e.turn||e.waiting);
    if(events.length) console.log(JSON.stringify({images,events}));
    last=lines.length;
    if(result)break;
    assert.ok(!lines.some(e=>e.hold),'unexpected handoff');
  }
  assert.ok(result);
  assert.equal(result.code,0,result.errors);
  assert.deepEqual(app.visited,[home,list,item]);
  assert.deepEqual([app.issues,app.blocked],[[],[]]);
  assert.equal(await app.read('window.variantClicks'),1);
  assert.equal(lines.at(-1).unchanged,true);
  const candidate=lines.at(-1).projected;
  assert.equal(candidate.link,item);
  assert.equal(candidate.variant,'标准款 12V');
  assert.deepEqual(candidate.quotes,fields[0]);
  assert.equal(candidate.review.status,'blocked');
  assert.ok(lines.some(e=>e.extension==='retained'));
  assert.equal(lines.filter(e=>e.turn?.action==='read_section'&&e.turn.result==='applied').length,1);
});

async function twoRows(t,extended,useModel){
  const app=await browser(t,{documents:Object.fromEntries(batch.pages),render:batch.html});
  const {base,closed,lines}=await host(t,false,false,useModel,false,false,false,{batch:true,continuous:extended});
  const version=JSON.parse(await fs.readFile(path.join(root,'manifest.json'),'utf8')).version;
  await startTab(app,base,async()=>{
    const grant=await app.read(`[document.querySelector('#zhizao-batch')?.getAttribute('data-minutes'),
      [...document.querySelectorAll('#zhizao-batch > li')].map(n=>n.innerText),
      document.body.innerText.includes('整批最长 24 分钟')]`);
    assert.deepEqual(grant,[extended?'24':null,batch.rows.map(r=>r.query),extended]);
    t.diagnostic(JSON.stringify({version,extended,minutes:grant[0]??'20',queries:grant[1],realModel:useModel}));
  });
  let result,last=0;
  for (let i=0;i<(useModel?3300:135);i++){
    result=await Promise.race([closed,delay(450)]);
    if (last!==lines.length) {
      const events=lines.slice(last).filter(e=>e.batch_capture||e.batch_inference||e.batch_row||
        e.turn||e.hold||e.extension||e.waiting||e.batch_saved||e.outcome);
      last=lines.length;
      if(events.length)console.log(JSON.stringify({seconds:Math.round(process.uptime()),pages:app.visited.length,events}));
    }
    if (result || lines.some(r=>r.hold)) break;
  }
  const stages=lines.map(r=>r.hold||r.waiting||r.turn?.action||r.extension||r.batch_saved).filter(Boolean);
  t.diagnostic(JSON.stringify({stages,pages:app.visited.length,errors:result?.errors.slice(-300)}));
  assert.equal(result?.code,0,result?.errors.slice(-1200));
  const summary=lines.at(-1);
  assert.ok(summary.batch_test && summary.unchanged);
  assert.equal(summary.continuous,extended);
  assert.equal(summary.real,useModel);
  assert.deepEqual(lines.filter(e=>e.batch_row).map(e=>e.batch_row),[1,2]);
  assert.deepEqual(lines.filter(e=>e.batch_saved).map(e=>e.batch_saved),[1,2]);
  assert.deepEqual(app.visited,batch.rows.flatMap(r=>[home,batch.list(r),r.link]));
  assert.deepEqual(app.issues,[]);
  assert.deepEqual(app.blocked,[]);
  assert.deepEqual(summary.proofs.map(r=>r.variant),['标准款 12V','小型款 5V']);
  assert.equal(new Set(summary.proofs.map(r=>r.scope)).size,2);
  assert.equal((await app.targets()).filter(x=>x.type==='page').length,1);
  for(let i=0;i<30 && (await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');i++)await delay(80);
  assert.ok(!(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html'));
  if(useModel){
    const first=lines.filter(e=>e.batch_capture?.step===1).map(e=>e.batch_capture);
    assert.deepEqual(first.map(e=>[e.line,e.prior,e.query]),[[1,0,batch.rows[0].query],[2,0,batch.rows[1].query]]);
    for (const index of [1,2]){
      const model=lines.filter(e=>e.batch_inference?.line===index);
      assert.ok(model.length>=5 && model.length<=9);
      assert.equal(model.at(-1).batch_inference.action,'read_section');
    }
  }
  t.diagnostic(JSON.stringify({fixtureOnly:true,unchanged:summary.unchanged,proofs:summary.proofs,
      attempted:summary.runs[0].attempted,rerunAttempts:summary.runs[1].attempted,captureClosed:true}));
}

test('实际扩展一次授权处理两行，独立核对不同款式，页面与决策均为本地夹具',
  {skip:!enabled||real||slow||handoff||power,timeout:85000},t=>twoRows(t,false,false));

// The live-model mode is separate from the single-item native checks.
// Never silently dispatch a second live experiment when selecting this test.
test('实际扩展连续授权 24 分钟，两行分别切换规格并清空上行状态',
  {skip:!enabled||!continuous||slow||handoff||power,timeout:real?1530000:85000},t=>twoRows(t,true,real));

test('临时 Chrome 实际扩展、单标签捕获、换款与候选回读（隔离商品页）',
  {skip:!enabled||power||continuous,timeout:real?650000:slow||handoff?135000:60000},async t=>{
  const app=await browser(t);
  const {base,closed,lines}=await host(t,true,false,real,false,false,false,{native:true,slow});
  const stages=()=>lines.map(r=>r.captured?'capture '+r.captured:r.turn?.action||r.hold||r.extension||r.waiting).filter(Boolean);
  const diagnose=()=>JSON.stringify({visited:app.visited,stages:stages(),issues:app.issues,blocked:app.blocked});
  await startTab(app,base);
  let result,offscreen=false;
  try {
    if(handoff) {
      for(let i=0;i<120 && !app.visited.length;i++) await delay(80);
      assert.deepEqual(app.visited,[home]);
      await delay(700);
      const {targetId}=await app.send('Target.createTarget',{url:'about:blank'});
      for(let i=0;i<60 && !lines.some(r=>r.hold==='focus');i++) await delay(80);
      assert.ok(lines.some(r=>r.hold==='focus'),diagnose());
      await delay(800);
      assert.ok(!(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html'));
      await delay(45000);
      assert.ok((await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/worker.js'),'worker lost on hold');
      assert.ok(!(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html'));
      assert.ok(!lines.some(r=>r.captured || r.turn));
      await app.send('Target.closeTarget',{targetId});
      await app.page('Page.bringToFront');
      await delay(550);
      assert.ok(!lines.some(r=>r.captured || r.turn));
      await app.activate();
      for(let i=0;i<80 && !lines.some(r=>r.hold==='resumed');i++) await delay(80);
      assert.deepEqual(lines.filter(r=>r.hold).map(r=>r.hold),['focus','resumed']);
    }
    let last=-1;
    for (let i=0;i<(real?1200:slow?224:75);i++){
      result=await Promise.race([closed,delay(450)]);
      if (result) break;
      if (stages().length!==last) {
        last=stages().length;
        console.log(JSON.stringify({seconds:Math.round(process.uptime()),stages:stages(),pages:app.visited.length}));
      }
      if (lines.filter(v=>v.hold && v.hold!=='resumed').length>Number(handoff)) {
        t.diagnostic(JSON.stringify(await app.read('[document.hasFocus(),document.visibilityState,visualViewport.scale,document.readyState]')));
        throw Error('Paused '+diagnose());
      }
      if (!offscreen) offscreen=(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');
      if (offscreen && i%15===0 && !lines.some(r=>r.extension==='retained')) {
        assert.ok((await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/worker.js'),
          'Worker lost while waiting '+diagnose());
      }
    }
    assert.ok(result,diagnose());
    assert.equal(result.code,0,result.errors.slice(-800)+' '+diagnose());
    assert.ok(offscreen,'no real offscreen capture document');
    assert.deepEqual(app.issues,[]);
    assert.deepEqual(app.blocked,[]);
    assert.deepEqual(app.visited,[home,list,item]);
    assert.equal(await app.read('window.variantClicks'),1);
    assert.ok(lines.filter(r=>r.captured).length>=5);
    assert.equal(lines.at(-1).unchanged,true);
    const v=lines.at(-1).projected;
    assert.equal(v.variant,'标准款 12V');
    assert.deepEqual(v.quotes,['工作电压：12V','产品尺寸：20*30*40mm']);
    assert.equal(v.review.technical.status,'unresolved');
    assert.ok(lines.some(r=>r.extension==='retained'));
    for(let i=0;i<30 && (await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');i++) await delay(80);
    assert.equal((await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html'),false);
    t.diagnostic(JSON.stringify({stages:stages(),variant:v.variant,quotes:v.quotes,technical:v.review.technical.status,
      inference:lines.filter(v=>v.inference).map(v=>v.inference),captureClosed:true,unchanged:true}));
  } finally {
    if (!result || result.code) {
      t.diagnostic(diagnose());
      t.diagnostic(JSON.stringify(lines.filter(r=>r.inference || r.model_step || r.extension)));
    }
  }
});

// Optional real-model profile: set ZHIZAO_NATIVE_EXTENSION_TEST, ZHIZAO_TEST_REAL_VISUAL
// and ZHIZAO_NATIVE_POWER to 1, ZHIZAO_QUOTA_MIN to at least 50, and
// ZHIZAO_NATIVE_POWER_SOURCE to the offline orange-wave r003 test project.
// With just the source set, visual_power_host.py --preflight checks the inputs offline.
test(servo?'企鹅 r031 首行，真实模型比较同电压舵机速度后换款并读回':
  '橘猫 r003 第四行，真实模型在隔离扩展中按 USB-A 和 5V 档的电流改选并读回',
  {skip:!enabled||!real||!(servo||power)||slow||handoff,timeout:850000},async t=>{
  const f=servo?require('./visual-servo-fixture.json'):require('./visual-power-fixture.json');
  const product=servo?'微型位置舵机':'USB电源适配器';
  const search='https://search.jd.com/Search?keyword='+encodeURIComponent(f.query);
  // Static page state changes only when an option is actually clicked.
  // The delay exposes both a stale selection and a late title update.
  const detail='<h1>'+f.title+'</h1><div class="skuPanel" data-group="规格">'+
    f.options.map((name,i)=>'<span style="left:'+(75+230*i)+'px;width:192px" class="skuItem'+
      (name===f.selected?' selected':'')+'">'+name+'</span>').join('')+
    '</div><div id="description">'+f.sections.map(s=>'<h4>'+s.heading+'</h4><ul>'+
      s.lines.map(q=>'<li>'+q+'</li>').join('')+'</ul>').join('')+'</div>'+
    '<style>#description{position:absolute;margin:0;top:152px;left:75px;width:620px}'+
    '#description h4,#description ul{margin:0;font-size:19px;line-height:32px}</style>'+
    '<script>window.changes=[];document.querySelectorAll(".skuItem").forEach(option=>'+
    'option.addEventListener("click",()=>{window.changes.push(option.innerText);setTimeout(()=>{'+
    'document.querySelector(".selected").classList.remove("selected");option.classList.add("selected");'+
    'setTimeout(()=>document.querySelector("h1").textContent="'+product+' "+option.innerText,600);'+
    '},1200)}))</script>';
  const documents={[home]:docs[home],[search]:'<a href="'+f.link+'"><h3>'+product+' 多种输出规格</h3></a>',[f.link]:detail};
  const app=await browser(t,{documents});
  const {base,closed,lines}=await host(t,true,false,true,false,false,false,{native:true,power:true});
  await startTab(app,base);
  let result,offscreen=false,last=0;
  const trace=()=>lines.filter(e=>e.model_step||e.inference||e.turn||e.extension||e.hold||e.captured||e.outcome);
  try {
    for(let i=0;i<1700;i++) {
      result=await Promise.race([closed,delay(450)]);
      const events=trace();
      if(events.length!==last) {
        console.log(JSON.stringify({seconds:Math.round(process.uptime()),pages:app.visited.length,events:events.slice(last)}));
        last=events.length;
      }
      if(result) break;
      assert.ok(!lines.some(e=>e.hold),'Unexpected handoff on local public page');
      if (!offscreen) offscreen=(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');
    }
    assert.ok(result,'isolated trial expired');
    assert.equal(result.code,0,result.errors.slice(-1200));
    assert.ok(offscreen,'No native offscreen capture');
    assert.deepEqual(app.visited,[home,search,f.link]);
    assert.deepEqual(app.issues,[]);
    assert.deepEqual(app.blocked,[]);
    const changes=await app.read('window.changes');
    assert.deepEqual(changes,[f.options[2]]);
    assert.equal(await app.read('document.querySelector(".selected").innerText'),f.options[2]);
    assert.ok(lines.some(r=>r.extension==='retained'));
    assert.ok(lines.filter(r=>r.captured).length>=5);
    const actions=lines.filter(e=>e.model_step).map(e=>e.model_step);
    const conflict=actions.find(x=>x.variant_review);
    assert.deepEqual(conflict?.variant_review,servo?
      {conflicts:[],alternatives:1,layout_or_control:['servo_speed']}:
      {conflicts:['输出电流≥2 A'],alternatives:1,layout_or_control:[]});
    assert.ok(actions.some(x=>x.action==='click' && x.step>=conflict.step));
    assert.equal(actions.at(-1).action,'read_section');
    const final=lines.at(-1),record=final.projected;
    assert.ok(final.unchanged && final.source_unchanged && record.retained);
    assert.equal(record.variant,f.options[2]);
    assert.deepEqual(record.quotes,f.sections[2].lines);
    assert.equal(record.review.technical.status,'unresolved');
    assert.equal(record.review.status,'blocked');
    for(let i=0;i<30 && (await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html');i++) await delay(80);
    assert.ok(!(await app.targets()).some(t=>t.url==='chrome-extension://'+id+'/frame.html'));
    assert.equal((await app.targets()).filter(x=>x.type==='page').length,1);
    t.diagnostic(JSON.stringify({fixtureOnly:true,input:final.public_input,changes,retained:record.retained,
      variant:record.variant,quotes:record.quotes,status:record.review.status,technical:record.review.technical.status,
      checks:record.review.checks,captureClosed:true,sourceUnchanged:true,copyUnchanged:true}));
  } finally {
    if (!result || result.code) t.diagnostic(JSON.stringify({pages:app.visited.length,issues:app.issues,
      blocked:app.blocked,errors:result?.errors.slice(-1200),trace:trace()}));
  }
});
