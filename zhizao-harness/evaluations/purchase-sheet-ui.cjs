'use strict';
// Exercise the real pages, status projection, HTTP handler and downloaded
// document. Only copied project data is visible to the test workbench.
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const fs=require('node:fs/promises'),{once}=require('node:events');
const execFile=require('node:util').promisify(require('node:child_process').execFile);
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const root=path.resolve(__dirname,'..'),out=path.join(root,'.runs/coordination-1222');
const python=path.join(process.env.LOCALAPPDATA,'ZhizaoHarness/preflight/cad-env/Scripts/python.exe');
const cases=[
  {project:'flipper-1221',rev:23,count:17,source:path.join(out,'seat-release/flipper-1221')},
  {project:'tide-1221',rev:0,count:18,source:path.join(root,'.runs/m1/tide-1221')}
];

async function fixture(tmp,entry) {
  const {project,source,rev,count}=entry;
  const relative='.runs/m1/'+project,dest=path.join(tmp,relative),stateFile='.m1/state.json';
  const original=await fs.readFile(path.join(source,stateFile));
  const state=JSON.parse(original);
  assert.equal(state.revision,rev);
  assert.equal(state.purchase.items.length,count);
  await fs.mkdir(path.join(dest,'.m1'),{recursive:true});
  await fs.writeFile(path.join(dest,stateFile),original);
  if (rev) {
    await fs.cp(path.join(source,'deliveries'),path.join(dest,'deliveries'),{recursive:true});
  } else {
    const ready=state.work?.ready?.id;
    const parts=['operations','research'];
    if (ready) {
      assert.match(ready,/^[a-f0-9]{32}$/);
      parts.push('staging/'+ready);
    }
    for(const part of parts)
      await fs.cp(path.join(source,'.m1',part),path.join(dest,'.m1',part),{recursive:true});
  }
  return async()=>{
    assert.deepEqual(await fs.readFile(path.join(dest,stateFile)),original);
    assert.deepEqual(await fs.readFile(path.join(source,stateFile)),original);
  };
}

async function inspect(context,download,entry,scope,from) {
  const {project,rev,count}=entry;
  const filename=download.suggestedFilename();
  assert.ok(filename.startsWith(project+'-r'+String(rev+Number(scope==='candidate')).padStart(3,'0')+'-'+scope+'-purchase-'),filename);
  assert.equal(await download.failure(),null);
  const file=path.join(out,'purchase-sheet-ui-'+project+'-'+from+'.html');
  await download.saveAs(file);
  const html=await fs.readFile(file,'utf8');
  assert.doesNotMatch(html,/<script\b/i);
  const doc=await context.newPage();
  await doc.setContent(html);
  const rows=doc.locator('tbody article');
  assert.equal(await rows.count(),count);
  assert.deepEqual(await doc.locator('article .num').allTextContents(),Array.from({length:count},(_,n)=>'第 '+(n+1)+' 行'));
  const heading=await doc.locator('.scope').innerText();
  const legend=await doc.locator('.legend').innerText();
  assert.ok(legend.includes('共 '+count+' 项') && legend.includes('不证明实物'));
  assert.match(await doc.locator('.dates').innerText(),/生成于 \d{4}-\d\d-\d\d/);
  if (rev) {
    assert.match(heading,/r023 正式版/);
    const screw=await rows.nth(16).innerText();
    assert.match(screw,/试样\s*02/);
    assert.match(screw,/加工后头径须为\s*3\.5～3\.6\s*mm/);
    assert.match(screw,/毛坯/);
  } else if(scope==='order') {
    assert.match(heading,/尚未对应试制版.*r000/);
    assert.doesNotMatch(await doc.locator('body').innerText(),/相关试样|装配演示第|试制包核对项/);
  } else assert.match(heading,/r001 未发布草稿/);
  for (const width of [1280,390]) {
    await doc.setViewportSize({width,height:850});
    assert.ok(await doc.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    if(from==='purchase')
      await doc.screenshot({path:path.join(out,'purchase-sheet-ui-'+project+'-snapshot-'+width+'.png')});
  }
  const contents=await rows.allTextContents();
  await doc.close();
  return {filename,heading,count,contents};
}

test('本机隔离副本 · 试制区和采购页下载真实同版采购核对单',async t=>{
  const tmp=await fs.mkdtemp(path.join(out,'purchase-sheet-ui-sandbox-'));
  const immutable=[],faults=[],commands=[],proof=[];
  let server,browser;
  t.after(async()=>{
    await browser?.close();
    if (server?.listening) await new Promise(done=>server.close(done));
    try { for(const check of immutable) await check(); }
    finally {
      assert.equal(path.dirname(tmp),out);
      assert.ok(path.basename(tmp).startsWith('purchase-sheet-ui-sandbox-'));
      await fs.rm(tmp,{recursive:true,force:true});
    }
    assert.deepEqual(faults,[]);
  });
  for(const item of cases) immutable.push(await fixture(tmp,item));
  const invoke=async argv=>{
    assert.ok(cases.some(c=>argv[1]==='.runs/m1/'+c.project));
    assert.deepEqual(argv,['--project',argv[1],'m1','status']);
    commands.push(argv[1]);
    const result=await execFile(python,['-B','-X','utf8',path.join(root,'tools/zhizao.py'),...argv],
      {cwd:tmp,windowsHide:true,maxBuffer:32e6,env:{...process.env,ZHIZAO_LIVE_RESEARCH:'0'}});
    return JSON.parse(result.stdout);
  };
  const block=()=>{faults.push('unexpected external launch');throw new Error('offline only');};
  server=await createWorkbench({root:tmp,invoke,project:cases[0].project,launchVisual:block,launchMarket:block});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  browser=await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--disable-features=ServiceWorker',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']});
  for(const item of cases) {
    const {project,rev,count}=item;
    // Playwright's serviceWorkers:block injects a navigator shim into the
    // sandboxed CAD iframe, which intentionally has no same-origin access.
    const context=await browser.newContext({acceptDownloads:true,locale:'zh-CN',viewport:{width:1280,height:900}});
    context.setDefaultTimeout(25000);
    context.on('page',p=>p.on('pageerror',e=>faults.push(e.message)));
    const gets=[];
    const record=req=>{
      const url=new URL(req.url,origin);
      if(req.method==='GET' && url.pathname==='/purchase-check')gets.push(url);
    };
    server.on('request',record);
    await context.route('**/*',route=>{
      const req=route.request(),url=new URL(req.url());
      if(url.origin===origin) {
        if(req.method()==='POST' && url.pathname==='/api' &&
            ['status','progress','projects'].includes(req.postDataJSON().action)) return route.continue();
        if(req.method()==='GET' && ['/','/artifact','/candidate','/purchase','/purchase-check'].includes(url.pathname)) {
          return route.continue();
        }
      }
      faults.push('unexpected request: '+url.pathname);
      return route.abort();
    });
    const page=await context.newPage();
    const read=page.waitForResponse(r=>r.url()===origin+'/api' && r.request().postDataJSON().action==='status');
    await page.goto(origin+'/?project='+project);
    const status=await (await read).json();
    assert.equal(status.project,project);
    assert.equal(status.revision,rev);
    const check=status.purchase_check;
    assert.ok(check,'missing snapshot for '+project);
    assert.equal(check.sheet,status.purchase.id);
    assert.equal(check.revision,rev);
    assert.ok(rev ? check.scope==='release' : ['candidate','order'].includes(check.scope));
    assert.ok(!Object.hasOwn(check,'rows'));
    console.log(project,check.scope,check.summary);
    await page.locator('#purchaseLink').waitFor();
    await page.locator('[data-tab="making"]').click();
    const button=page.getByRole('button',{name:'下载采购核对单',exact:true});
    const results=[];
    const capture=async (view,locator,from)=>{
      const response=view.waitForEvent('download');
      await locator.click();
      const downloaded=await response;
      const url=gets.at(-1);
      assert.equal(downloaded.url(),url?.href);
      assert.equal(url.pathname,'/purchase-check');
      assert.deepEqual(Object.fromEntries(url.searchParams),{p:project,r:String(rev),id:check.sheet,v:check.version});
      results.push(await inspect(context,downloaded,item,check.scope,from));
    };
    if (check.scope==='order') assert.equal(await button.count(),0);
    else {
      await button.waitFor();
      assert.ok(await page.locator('#results a[href^="/trial?"]').isVisible());
      await page.locator('.trial-check').screenshot({path:path.join(out,'purchase-sheet-ui-'+project+'-trial.png')});
      await capture(page,button,'trial');
    }
    const newPage=context.waitForEvent('page');
    await page.locator('#purchaseLink').click();
    const purchase=await newPage;
    const panel=purchase.locator('#purchaseCheck');
    await panel.waitFor();
    assert.equal(await panel.locator('#checkSummary').innerText(),check.summary);
    for (const width of [1280,390]) {
      await purchase.setViewportSize({width,height:900});
      assert.ok(await panel.evaluate(n=>n.scrollWidth<=n.clientWidth+1 && n.getBoundingClientRect().right<=innerWidth));
      await panel.screenshot({path:path.join(out,'purchase-sheet-ui-'+project+'-purchase-'+width+'.png')});
    }
    await capture(purchase,panel.getByRole('button',{name:'下载采购核对单',exact:true}),'purchase');
    assert.equal(gets.length,results.length);
    if(results.length===2) assert.deepEqual(results[0],results[1]);
    proof.push({project,rev,scope:check.scope,count,sources:results.length===2?['trial','purchase']:['purchase'],
      heading:results[0].heading,download:results[0].filename,summary:check.summary,
      ...(rev?{sample:'02',processed_head_mm:[3.5,3.6]}:{})});
    await context.close();
    server.off('request',record);
  }
  assert.deepEqual(faults,[]);
  for(const check of immutable) await check();
  await fs.writeFile(path.join(out,'purchase-sheet-ui-result.json'),JSON.stringify({proof,statusReads:commands.length,faults},null,2));
});
