'use strict';
// Exercise the workbench's real HTTP and Python measurement path on a disposable
// copy of the paused project. No DSH profile writes, planner or external sites.
const assert=require('node:assert/strict'),test=require('node:test');
const path=require('node:path'),os=require('node:os'),fs=require('node:fs/promises');
const {once}=require('node:events');
const execFile=require('node:util').promisify(require('node:child_process').execFile);
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const root=path.resolve(__dirname,'..'),folder=path.join(root,'.runs','coordination-1222');
const preview=process.env.ZHIZAO_TEST_FIT_PREVIEW==='1',rev=preview?23:21;
const project='flipper-1221',scenario=path.join(folder,preview?'seat-release':'home-choice',project);
const python=path.join(process.env.LOCALAPPDATA,'ZhizaoHarness/preflight/cad-env/Scripts/python.exe');

test('小企鹅 r0'+rev+' 本地工作台 · 两段配合模拟实测'+(preview?'及局部改图预览':'在副本保存并回读'),async t=>{
  const temp=await fs.mkdtemp(path.join(os.tmpdir(),'located-ui-'));
  const copy=path.join(temp,'.runs','m1',project);
  const source=path.join(scenario,'.m1','state.json');
  const old=await fs.readFile(source);
  const out=path.join(folder,preview?'radial-ui':'located-ui');
  await fs.mkdir(out,{recursive:true});
  await fs.cp(scenario,copy,{recursive:true});
  const actions=[],errors=[];
  const server=await createWorkbench({root:temp,project,invoke:async args=>{
    const mode=['status','measure',...(preview?['fit_preview','cancel']:[])].find(m=>args.includes(m));
    assert.ok(mode,args.join(' ').slice(0,80));
    assert.deepEqual(args.slice(0,2),['--project','.runs/m1/'+project]);
    actions.push(mode);
    const {stdout}=await execFile(python,['-B','-X','utf8',path.join(root,'tools/zhizao.py'),...args],
       {cwd:temp,windowsHide:true,maxBuffer:32e6,env:{...process.env,ZHIZAO_LIVE_RESEARCH:'0'}});
    return JSON.parse(stdout);
  },launchVisual:()=>assert.fail('unexpected visual session'),launchMarket:()=>assert.fail('unexpected external search')});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(async()=>{
    await browser.close();
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(temp),os.tmpdir());
    assert.ok(path.basename(temp).startsWith('located-ui-'));
    await fs.rm(temp,{recursive:true,force:true});
    assert.deepEqual(await fs.readFile(source),old);
    assert.deepEqual(errors,[]);
  });
  const page=await browser.newPage({viewport:{width:1260,height:924},locale:'zh-CN'});
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(14000);
  await page.route('**/*',route=>{
    if(new URL(route.request().url()).origin===origin)return route.continue();
    errors.push('unexpected external request');return route.abort();
  });
  const box=page.locator('.measured-part');
  const points=box.locator('.measure-locations input');
  async function open(){
    await page.goto(origin+'/?project='+project);
    await page.locator('#versions option[value="'+rev+'"]').waitFor({state:'attached'});
    await page.locator('#versions').selectOption(String(rev));
    await page.locator('[data-tab=making]').click();
    await box.locator('summary').click();
    await box.locator('select').selectOption('servo');
    assert.equal(await points.count(),2);
    assert.ok(await box.locator('.fit-reference').innerText().then(text=>text.includes('11.8 mm')&&text.includes('4.8 mm')));
    assert.deepEqual(await points.evaluateAll(els=>els.map(e=>e.value)),['','']);
  }
  await open();
  for (const width of [1260,390]){
    await page.setViewportSize({width,height:924});
    assert.ok(await box.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    const group=box.locator('.measure-locations');
    await group.evaluate(el=>el.scrollIntoView({block:'center'}));
    assert.ok(await group.evaluate(el=>{
      const r=el.getBoundingClientRect(),p=el.closest('#results').getBoundingClientRect();
      return r.top>=Math.max(0,p.top) && r.bottom<=Math.min(innerHeight,p.bottom);
    }));
    await group.screenshot({path:path.join(out,'inputs-'+width+'.png')});
  }
  await box.locator('input[name="location.shaft_diameter.body.y"]').fill('12.00');
  await box.locator('input[name="location.shaft_diameter.horn.y"]').fill('4.800');
  await box.getByLabel('操作者或代号').fill('offline-eval');
  await box.getByLabel('实物版本与测量位置').fill('仅测试，模拟两处轴径，未测实物');
  const result=page.waitForResponse(r=>r.url()===origin+'/api'&&r.request().postDataJSON()?.action==='measure');
  await box.getByRole('button',{name:'保存实测值，准备复核'}).click();
  const reply=await (await result).json();
  assert.equal(reply.status,'bound',reply.message);
  const readings=reply.interface.facts.mounting_locations;
  assert.deepEqual(readings.map(r=>[r.peer,r.axis,r.mm]),[['body','y',12],['horn','y',4.8]]);
  assert.deepEqual(JSON.parse(reply.interface.scope).locations.map(r=>r.value),['12.00','4.800']);
  if(preview){
    const fit=page.locator('#fitTask');
    await fit.waitFor();
    assert.match(await fit.innerText(),/13\.2 mm/);
    await fit.screenshot({path:path.join(out,'offer.png')});
    assert.equal(actions.includes('fit_preview'),false);
    await page.setViewportSize({width:1260,height:924});
    const done=page.waitForResponse(r=>r.url()===origin+'/api'&&r.request().postDataJSON()?.action==='fit_preview',{timeout:330000});
    await page.locator('#fitPreview').click();
    const data=await (await done).json();
    assert.equal(data.status,'waiting',data.message||data.error);
    assert.equal(data.metrics.calls,0);
    assert.equal(data.metrics.builds,1);
    assert.equal(data.revision,rev);
    assert.ok(data.work.fit_preview && data.work.candidate && !data.work.candidate.previous);
    const draft=page.locator('#draftReview');
    await draft.filter({hasText:'改图预览'}).waitFor();
    assert.equal(await page.locator('#resume').isVisible(),false);
    assert.equal(await page.locator('#versions').inputValue(),'0');
    await draft.screenshot({path:path.join(out,'review.png')});
    const file=path.join(copy,'.m1','state.json'),state=JSON.parse(await fs.readFile(file));
    assert.deepEqual(state.purchase,JSON.parse(old).purchase);
    const {stdout}=await execFile(python,['-B','-X','utf8',path.join(root,'evaluations','radial-check.py'),copy],{cwd:temp,windowsHide:true});
    const audit=JSON.parse(stdout);
    assert.equal(data.purchase_check.scope,'candidate');
    await page.locator('[data-tab="making"]').click();
    const ready=page.waitForEvent('download');
    await page.locator('.trial-check button').click();
    const fileCheck=await ready;
    assert.match(fileCheck.suggestedFilename(),/r024-candidate-purchase-/);
    const html=await fs.readFile(await fileCheck.path(),'utf8');
    assert.match(html,/r024 未发布草稿/);
    assert.match(html,/多处配合外圆直径 12、4\.8 mm/);
    assert.doesNotMatch(html,/11\.8、4\.8|offline-eval|仅测试，模拟/);
    assert.ok(html.includes('本次变更需复核试样 '+audit.recheck_samples.map(x=>x.split('/')[1]).join('、')));
    const used=origin+'/purchase-check?'+new URLSearchParams({p:project,r:String(rev),id:data.purchase_check.sheet,v:data.purchase_check.version});
    audit.checkDownload=fileCheck.suggestedFilename();
    const cancelled=page.waitForResponse(r=>r.url()===origin+'/api'&&r.request().postDataJSON()?.action==='cancel');
    page.once('dialog',d=>d.accept());
    await page.locator('#cancel').click();
    assert.equal((await (await cancelled).json()).work,null);
    assert.equal((await fetch(used)).status,409);
    audit.cancelledCheckInvalid=true;
    const after=JSON.parse(await fs.readFile(file));
    assert.deepEqual(after.purchase,JSON.parse(old).purchase);
    assert.deepEqual(after.history,JSON.parse(old).history);
    assert.equal(actions.filter(s=>s==='fit_preview').length,1);
    await fs.writeFile(path.join(out,'check.json'),JSON.stringify({project,revision:rev,actions,readings,
      synthetic:true,published:false,external:false,cancelled:true,metrics:data.metrics,...audit},null,2));
    return;
  }
  await page.locator('#fitTask').waitFor({state:'hidden'});
  await open();
  assert.deepEqual(await points.evaluateAll(els=>els.map(e=>e.required)),[true,true]);
  assert.equal(actions.filter(s=>s==='measure').length,1);
  assert.equal(JSON.parse(await fs.readFile(path.join(copy,'.m1','state.json'))).revision,21);
  await fs.writeFile(path.join(out,'check.json'),JSON.stringify({project,revision:21,actions,readings,
    synthetic:true,published:false,planner:false,external:false,reloadRequiredBoth:true},null,2));
});
