'use strict';
// Exercise the normal workbench and DSH on a disposable copy of a published kit.
// node evaluations/weight-ui-recheck.cjs SOURCE_PROJECT EXISTING_OUTPUT_DIR
const fs=require('node:fs/promises');
const path=require('node:path');
const {once}=require('node:events');
const assert=require('node:assert/strict');
const {createHash,randomUUID}=require('node:crypto');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const root=path.resolve(__dirname,'..'), source=path.resolve(process.argv[2]), out=path.resolve(process.argv[3]);
const project=path.basename(source);
const sha=buf=>createHash('sha256').update(buf).digest('hex');
const read=(dir,file='.m1/state.json')=>fs.readFile(path.join(dir,file));

async function run(){
  const initial=await read(source), state=JSON.parse(initial), rev=state.revision;
  const release=state.history.at(-1), projectHash=sha(initial);
  assert.ok(rev && !state.work && release.revision===rev && !state.facts.length);
  const kit=path.join(release.path,'trial.zip');
  const proof=sha(await read(source,kit));
  const scratch=path.join(root,'.runs','weight-test-'+randomUUID().replaceAll('-',''));
  await fs.mkdir(scratch);
  const sandbox=path.join(scratch,project);
  const projectsDir=path.relative(root,scratch).split(path.sep).join('/');
  let server,browser;
  const issues=[],requests=[],observations=[];
  try{
    await fs.cp(source,sandbox,{recursive:true});
    const denied=()=>{throw new Error('No online tasks in this evaluation');};
    server=await createWorkbench({projectsDir,project,launchVisual:denied,launchMarket:denied});
    server.listen(0,'127.0.0.1');await once(server,'listening');
    const origin='http://127.0.0.1:'+server.address().port;
    browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
    const ctx=await browser.newContext({viewport:{width:1440,height:960}});
    await ctx.route('**/*',route=>{
      const req=route.request(), url=new URL(req.url());
      if(url.origin===origin){
        if(req.method()==='POST' && url.pathname==='/api')requests.push(req.postDataJSON().action);
        return route.continue();
      }
      issues.push('external request');return route.abort();
    });
    const page=await ctx.newPage();
    page.setDefaultTimeout(30000);
    page.on('pageerror',e=>issues.push(e.message));
    const panel=page.locator('#results'), card=panel.locator('.drive-review'), ledger=panel.locator('[data-trial-version]');
    const show=async()=>{
      await page.locator('#versions option[value="'+rev+'"]').waitFor({state:'attached'});
      await page.locator('[data-tab=making]').click();
      await card.waitFor();
    };
    await page.goto(origin+'/?project='+project);
    await show();
    const before=await card.innerText();
    const report=JSON.parse(await read(sandbox,path.join(release.path,'engineering.json')));
    const c=report.systems.drive_load.channels.find(c=>c.missing.length && c.included.length);
    assert.ok(c);
    const printed=c.included.find(t=>t.support_g>0) || c.included.find(t=>t.stl_sha256);
    const unweighed=c.missing[0].part;
    assert.ok(printed);
    assert.equal(await card.getAttribute('data-measured'),'false');
    await card.screenshot({path:path.join(out,'before-weighing.png')});
    await page.screenshot({path:path.join(out,'before-desktop.png')});
    async function record(part,mass){
      await card.getByRole('button',{name:'登记单件称重'}).click();
      await ledger.locator('[name=weigh_part]').selectOption(part);
      await ledger.locator('[name=mass_g]').fill(String(mass));
      await ledger.getByLabel('操作者或代号').fill('离线评估');
      await ledger.getByLabel('原始观察和实测值').fill('模拟称量反馈，非真实实物观察。');
      const pending=page.waitForResponse(r=>r.url()===origin+'/api' && r.request().postDataJSON()?.action==='trial_record');
      await ledger.getByRole('button',{name:/保存到/}).click();
      const r=await pending,body=await r.json();
      assert.equal(body.status,'recorded',String(body.message));
      assert.equal(body.revision,rev);
      assert.equal(body.trial_results.fit.outcome,'observed');
      assert.deepEqual(body.systems.drive_load,report.systems.drive_load);
      const load=body.measured_drive_load.channels.find(x=>x.pin===c.pin);
      assert.equal(load.status,'pending');
      assert.equal(load.included.find(x=>x.part===part).mass_g,mass);
      assert.equal(load.included.find(x=>x.part===part).measured_revision,rev);
      const label=Number(load.partial_torque_n_mm.toPrecision(4))+' N·mm';
      await card.getByText(label,{exact:false}).first().waitFor();
      assert.equal(await card.getAttribute('data-measured'),'true');
      observations.push({part,mass,load,summary:await card.innerText()});
    }
    await record(unweighed,1.75);
    assert.equal(observations[0].load.included.find(x=>x.part===printed.part).mass_g,printed.mass_g);
    await record(printed.part,Number((printed.mass_g*1.06).toFixed(3)));
    assert.equal(observations[1].load.included.find(x=>x.part===unweighed).mass_g,1.75);
    await page.reload();await show();
    assert.equal(await card.innerText(),observations.at(-1).summary);
    await card.screenshot({path:path.join(out,'simulated-weight-readback.png')});
    const saved=JSON.parse(await read(sandbox));
    assert.equal(saved.facts.length,2);
    assert.deepEqual(saved.history,state.history);
    assert.deepEqual(saved.purchase,state.purchase);
    assert.equal(sha(await read(sandbox,kit)),proof);
    assert.equal(sha(await read(source)),projectHash);
    assert.deepEqual(issues,[]);
    const summary={simulation:true,project,rev,sourceState:projectHash,kit:proof,originalUnchanged:true,issues,requests,before,observations};
    await fs.writeFile(path.join(out,'simulated-workbench.json'),JSON.stringify(summary,null,2));
    console.log('ok',rev,requests,observations.map(v=>v.load.partial_torque_n_mm));
  }finally{
    await browser?.close();
    if(server){server.closeAllConnections();server.close();}
    const actual=await fs.realpath(scratch);
    assert.equal(path.dirname(actual),await fs.realpath(path.join(root,'.runs')));
    assert.ok(/^weight-test-[A-Za-z0-9]+$/.test(path.basename(actual)));
    await fs.rm(actual,{recursive:true,force:true});
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
