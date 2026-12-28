'use strict';
// Actual status and HTTP handler in an isolated project. No external launch.
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const fs=require('node:fs/promises'),os=require('node:os'),{once}=require('node:events');
const execFile=require('node:util').promisify(require('node:child_process').execFile);
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const root=path.resolve(__dirname,'..'),project='tide-1221',relative='.runs/m1/'+project;
const out=path.join(root,'.runs/coordination-1222');
const python=path.join(process.env.LOCALAPPDATA,'ZhizaoHarness/preflight/cad-env/Scripts/python.exe');

test('采购页从项目中取出待查行，点击一次启动，停止后释放工作台',async t=>{
  const temp=await fs.mkdtemp(path.join(os.tmpdir(),'jd-batch-ui-'));
  const target=path.join(temp,relative,'.m1'),original=path.join(root,relative,'.m1');
  const state=await fs.readFile(path.join(original,'state.json'));
  const file=path.join(target,'state.json');
  await fs.mkdir(target,{recursive:true});
  await fs.writeFile(file,state);
  await fs.cp(path.join(original,'operations'),path.join(target,'operations'),{recursive:true});
  const commands=[],launches=[],errors=[];
  const stopped=Promise.withResolvers();
  const invoke=async args=>{
    assert.deepEqual(args,['--project',relative,'m1','status']);
    commands.push('status');
    const r=await execFile(python,['-B','-X','utf8',path.join(root,'tools/zhizao.py'),...args],
      {cwd:temp,windowsHide:true,maxBuffer:32e6,env:{...process.env,ZHIZAO_LIVE_RESEARCH:'0'}});
    return JSON.parse(r.stdout);
  };
  const server=await createWorkbench({root:temp,project,invoke,
    launchMarket:()=>assert.fail('unexpected external search'),
    launchVisual:async job=>{
      launches.push(job.indices);
      job.update('第 1/18 项 · 清单第 1 行 · 等待页面稳定');
      if (!job.signal.aborted) await once(job.signal,'abort');
      stopped.resolve();
      return null;
    }});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(async()=>{
    await browser.close();
    await new Promise(done=>server.close(done));
    assert.deepEqual(await fs.readFile(file),state);
    assert.deepEqual(await fs.readFile(path.join(original,'state.json')),state);
    assert.equal(path.dirname(temp),os.tmpdir());
    assert.ok(path.basename(temp).startsWith('jd-batch-ui-'));
    await fs.rm(temp,{recursive:true,force:true});
    assert.deepEqual(errors,[]);
  });
  const page=await browser.newPage({viewport:{width:1260,height:900},locale:'zh-CN'});
  page.setDefaultTimeout(15000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
    if(new URL(route.request().url()).origin===origin)return route.continue();
    errors.push('external request');return route.abort();
  });
  const sheet=(await invoke(['--project',relative,'m1','status'])).purchase;
  await page.goto(origin+'/purchase?project='+project+'&r=0&id='+sheet.id);
  const batch=page.locator('#visualBatch');
  await batch.waitFor();
  assert.match(await batch.innerText(),/18 项物料/);
  assert.equal(launches.length,0);
  for (const width of [1260,390]){
    await page.setViewportSize({width,height:900});
    assert.ok(await batch.evaluate(e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth));
    await batch.screenshot({path:path.join(out,'visual-batch-'+width+'.png')});
  }
  await page.locator('#startVisualBatch').click();
  await page.locator('#live').filter({hasText:'等待页面稳定'}).waitFor();
  assert.deepEqual(launches,[Array.from({length:18},(_,i)=>i)]);
  await page.locator('#stopVisualBatch').click();
  await page.locator('#startVisualBatch:enabled').waitFor();
  await stopped.promise;
  assert.ok(commands.length>=4);
});
