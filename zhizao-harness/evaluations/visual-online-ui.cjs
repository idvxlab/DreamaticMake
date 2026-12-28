'use strict';
// Exercise the real local workbench, DSH and Python against an isolated copy
// of a published offline project. Stop at the extension consent boundary.
const path=require('node:path'),fs=require('node:fs/promises'),assert=require('node:assert/strict');
const {once}=require('node:events'),{randomUUID}=require('node:crypto');
const execFile=require('node:util').promisify(require('node:child_process').execFile);
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const root=path.resolve(__dirname,'..');
const python=process.env.ZHIZAO_PYTHON||path.join(process.env.LOCALAPPDATA,'ZhizaoHarness/preflight/cad-env/Scripts/python.exe');
async function run(source,out) {
  const project=path.basename(source);
  const state=p=>fs.readFile(path.join(p,'.m1/state.json'));
  const orig=await state(source), prior=JSON.parse(orig);
  assert.ok(prior.revision>0 && prior.purchase.offline && !prior.work);
  const base=path.join(root,'.runs'),tmp=path.join(base,'visual-run-'+randomUUID()),folder=path.join(tmp,project);
  const errors=[],events=[],scopes=[],stopped=[];
  let browser,server;
  try {
    await fs.mkdir(tmp);
    await fs.mkdir(out,{recursive:true});
    await fs.cp(source,folder,{recursive:true,filter:src=>!['writer.lock','staging','rejected'].includes(path.basename(src))});
    const projectsDir=path.relative(root,tmp).split(path.sep).join('/');
    server=await createWorkbench({root,project,projectsDir,
      launchMarket:()=>assert.fail('unexpected marketplace search'),
      launchVisual:async job=>{
        try {
          assert.equal(path.resolve(job.folder),folder);
          assert.equal(job.revision,prior.revision);
          assert.ok(job.retain && job.indices.length);
          const task=await execFile(python,['-B','-X','utf8',path.join(__dirname,'visual-online-check.py'),
            folder,String(job.revision),job.id,JSON.stringify(job.indices)],
            {cwd:root,windowsHide:true,maxBuffer:8e6,env:{...process.env,ZHIZAO_LIVE_RESEARCH:'0'}});
          scopes.push(JSON.parse(task.stdout));
          job.update('本地验收 · 等待扩展授权，未发起站点请求');
          if (!job.signal.aborted) await once(job.signal,'abort');
          stopped.push(job.id);
          return null;
        } catch(e){errors.push(String(e));throw e;}
      }});
    server.listen(0,'127.0.0.1'); await once(server,'listening');
    const origin='http://127.0.0.1:'+server.address().port;
    browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1',bypass:'127.0.0.1'}});
    // Keep the viewer iframe sandbox intact. Playwright's optional worker
    // blocking init script reads navigator.serviceWorker even in that iframe.
    // All traffic is restricted to this fresh loopback server by the route
    // below and an unreachable proxy for other sites.
    const context=await browser.newContext({viewport:{width:1240,height:940},locale:'zh-CN'});
    const page=await context.newPage();
    page.setDefaultTimeout(30000);
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const request=route.request();
      if (new URL(request.url()).origin!==origin) {errors.push('external request');return route.abort();}
      if (request.method()==='POST') events.push(request.postDataJSON().action);
      return route.continue();
    });
    const token=(await (await fetch(origin)).text()).match(/<script nonce="([^"]+)"/)[1];
    const status=async()=> (await fetch(origin+'/api',{method:'POST',body:JSON.stringify({project,action:'status'}),
      headers:{'content-type':'application/json',origin,'X-M1-Token':token}})).json();
    const before=await status();
    assert.equal(before.online_visual_controls,true,JSON.stringify([before.message,before.status,before.study_channels]));
    assert.equal(before.visual_online_rows.length,prior.purchase.items.length);
    const bench=await page.context().newPage();
    bench.setDefaultTimeout(25000);
    bench.on('pageerror',e=>errors.push(e.message));
    await bench.route('**/*',route=>{
      if(new URL(route.request().url()).origin===origin)return route.continue();
      errors.push('external request from bench');return route.abort();
    });
    await bench.goto(origin+'/?project='+project);
    const orderLink=bench.locator('#visualOrderLink');
    await orderLink.waitFor();
    const firstLink=await orderLink.getAttribute('href');
    assert.equal(new URL(firstLink,origin).searchParams.get('id'),before.purchase.id);
    assert.equal(await bench.locator('#studyJD').isVisible(),false);
    await bench.locator('#request').fill('未提交的设计草稿');
    await page.goto(origin+firstLink);
    const batch=page.locator('#visualBatch'),start=page.locator('#startVisualBatch');
    await batch.waitFor();
    assert.equal(await start.innerText(),'用京东逐项选型');
    await page.locator('#visualOnlineScope summary').click();
    assert.equal(await page.locator('#visualOnlineQueries li').count(),before.visual_online_rows.length);
    for(const width of [1240,390]){
      await page.setViewportSize({width,height:940});
      assert.ok(await batch.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth+1));
      await batch.screenshot({path:path.join(out,'initial-'+width+'.png')});
    }
    assert.deepEqual(await state(folder),orig);
    await page.setViewportSize({width:1240,height:940});
    for (const i of [0,1]) {
      await start.click();
      try {await page.locator('#live').filter({hasText:'本地验收'}).waitFor();}
      catch(e){throw Error(JSON.stringify({events,errors,ui:(await page.locator('body').innerText()).slice(0,500),reason:e.message}));}
      assert.equal(scopes.length,i+1);
      assert.equal(new URL(page.url()).searchParams.get('id'),scopes[i].working);
      assert.equal(scopes[i].issued,before.purchase.id);
      if (!i) {
        await page.screenshot({path:path.join(out,'working.png')});
        await batch.screenshot({path:path.join(out,'working-controls.png')});
        await bench.locator('#status').filter({hasText:'视觉选型中'}).waitFor();
        assert.equal(await bench.locator('#cancel').isVisible(),false);
        assert.equal(await bench.locator('#pause').isVisible(),false);
      }
      await page.locator('#stopVisualBatch').click();
      await page.locator('#startVisualBatch:enabled').waitFor();
      await page.locator('#live').filter({hasText:'已停止'}).waitFor();
      assert.equal(stopped.length,i+1);
      assert.equal(await start.innerText(),'继续京东逐项选型');
      await orderLink.filter({hasText:'继续京东逐项选型'}).waitFor();
      assert.equal(new URL(await orderLink.getAttribute('href'),origin).searchParams.get('id'),scopes[i].working);
      assert.equal(await bench.locator('#request').inputValue(),'未提交的设计草稿');
      assert.equal(await bench.locator('#resumePurchase').isVisible(),false);
      if (!i)await bench.locator('#purchaseTask').screenshot({path:path.join(out,'bench.png')});
      if(!i){await page.reload();await start.waitFor();}
    }
    const current=JSON.parse(await state(folder)),after=await status();
    assert.deepEqual(scopes[0],scopes[1]);
    assert.equal(after.purchase.id,scopes[0].working);
    assert.equal(after.prefer_visual_batch,true);
    assert.equal(after.purchase_check.scope,'release');
    assert.equal(current.active,prior.active);
    assert.equal(current.revision,prior.revision);
    assert.deepEqual(current.purchase_archive.at(-1),prior.purchase);
    assert.deepEqual(current.purchase.items,prior.purchase.items);
    assert.deepEqual(events.filter(a=>!['status','progress'].includes(a)),
      ['purchase_visual_online','purchase_visual_batch','purchase_visual_batch']);
    assert.deepEqual(errors,[]);
    const result={project,events,stopped:stopped.length,scope:scopes[0],original_unchanged:true};
    await fs.writeFile(path.join(out,'scope.json'),JSON.stringify(result,null,2));
    console.log(JSON.stringify({project,rows:scopes[0].rows.length,stopped:stopped.length,events}));
  } finally {
    await browser?.close();
    if (server?.listening){server.closeAllConnections();await new Promise(done=>server.close(done));}
    assert.deepEqual(await state(source),orig);
    assert.equal(path.dirname(tmp),base);
    assert.match(path.basename(tmp),/^visual-run-[a-f0-9-]{36}$/);
    await fs.rm(tmp,{recursive:true,force:true});
  }
}
if (require.main===module) run(path.resolve(process.argv[2]),path.resolve(process.argv[3])).catch(e=>{console.error(e);process.exitCode=1;});
