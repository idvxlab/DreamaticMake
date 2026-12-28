'use strict';
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {createHash}=require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const {createWorkbench} = require('../tools/m1-workbench.cjs');
const {chromium} = require(require.resolve('playwright', {
  paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
}));

// A local 50×50 oval. The real server verifies each delivered asset using the
// fixture manifest. The model is deliberately replaced with an inbox reader.
const oval=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAADIAAAAyCAIAAACRXR/mAAAA10lEQVR4nN2Y0Q3DMAhEL6eM5OEyQoZjJ3eBVDUE20ffZyTOLyAh2UfvHXoQkhCSEJIQkhCSEJIQkpzhynZdj9/tvvGaI7BO2xehRDmfVhsQSpHjPCeESnxa4QNihZzqFC7nbKdYiOje4oJWBaK4xskbWHOIclote4Ku2Grd2gshCSEJIQkhCSEJUUvLMm4K4dhq3dLVsuw52nDgj24lmpknquAQExtmzpChbr00M3/56BDDZrFCTj3Aoj/zFy820u9bCyi7t7ZASEJIQkhCSEJIwt0Cz3wAXNZLT701eAQAAAAASUVORK5CYII=','base64');
const sha=data=>createHash('sha256').update(data).digest('hex');
async function fixture(t, revision=2) {
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'visual-workbench-'));
  const project=path.join(root,'.runs/m1/trial');
  const meta=path.join(project,'.m1');
  await fs.mkdir(meta,{recursive:true});
  const state={status:revision?'published':'idle',project:'trial',revision,history:[],entries:[],visual:{}};
  for(let n=1;n<=revision;n++){
    const folder='deliveries/r00'+n;
    await fs.mkdir(path.join(project,folder,'appearance'),{recursive:true});
    state.appearance={summary:'第 '+n+' 版投影',views:{},locks:[],references:[]};
    const files={'preview.html':'<p>Model</p>'};
    for(const view of ['front','top','side','back']){
      const image='appearance/'+view+'.png';
      state.appearance.views[view]={image,mm_per_pixel:0.1};
      files[image]=oval;
    }
    files['appearance.json']=JSON.stringify(state.appearance);
    const hashes={};
    for(const [key,value] of Object.entries(files)){
      await fs.writeFile(path.join(project,folder,key),value);hashes[key]=sha(value);
    }
    const manifest=JSON.stringify({revision:n,hashes});
    await fs.writeFile(path.join(project,folder,'manifest.json'),manifest);
    state.history.push({revision:n,path:folder,sha256:sha(manifest)});
  }
  await fs.writeFile(path.join(meta,'state.json'),JSON.stringify(state));
  const calls=[],errors=[];
  const server=await createWorkbench({root,invoke:async argv=>{
    if(argv.includes('ask')){
      const id=argv[argv.indexOf('--request-id')+1];
      const visual=JSON.parse(await fs.readFile(path.join(meta,'inputs',id+'.json'),'utf8'));
      calls.push({visual,text:argv.at(-1)});
      Object.assign(state.visual,visual);
      for(const lock of state.visual.locks||[])lock.revision=revision;
    }
    return state;
  }});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(async()=>{
    await browser.close();
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(root),os.tmpdir());
    await fs.rm(root,{recursive:true,force:true});
    assert.deepEqual(errors,[]);
  });
  const page=await browser.newPage({viewport:{width:1240,height:900}});
  page.setDefaultTimeout(6000);
  page.on('pageerror',err=>errors.push(err.message));
  await page.route('**/*',route=>{
    if(new URL(route.request().url()).origin===origin)return route.continue();
    errors.push('unexpected external request');return route.abort();
  });
  await page.goto(origin);
  await page.locator('#look:enabled').waitFor();
  return {page,calls,meta};
}

test('参考图随对话提交，圈选反馈和版本锁定可分别撤销，历史版只读',async t=>{
  const {page,calls,meta}=await fixture(t);
  await page.click('#look');
  await page.selectOption('#lookView','side');
  await page.locator('#lookLock:enabled').waitFor();
  assert.match(await page.locator('#lookMask').getAttribute('src'),/r=2&name=appearance%2Fside.png/);
  await page.fill('#lookPart','case');
  await page.fill('#lookMin','92');
  await page.setInputFiles('#lookFile',{name:'shape.png',mimeType:'image/png',buffer:oval});
  await page.locator('#lookItems img').waitFor();
  assert.deepEqual(await fs.readFile(path.join(meta,'references',sha(oval)+'.png')),oval);
  const b=await page.locator('#lookImage').boundingBox();
  await page.mouse.move(b.x+b.width*.15,b.y+b.height*.3);
  await page.mouse.down();
  await page.mouse.move(b.x+b.width*.6,b.y+b.height*.8);
  await page.mouse.up();
  await page.locator('#lookRect').waitFor();
  await page.check('#lookColor');
  await page.check('#lookFeatures');
  await page.click('#lookLock');
  await page.fill('#lookText','保留底部轮廓，正面把手加宽。');
  await page.click('#lookApply');
  assert.equal(calls.length,0);
  await page.fill('#request','按图调整。');
  await page.press('#request','Enter');
  await page.locator('#look[data-edited=false]:enabled').waitFor();
  assert.equal(calls.length,1);
  assert.equal(calls[0].text,'按图调整。');
  const {references,locks,feedback}=calls[0].visual;
  assert.deepEqual(references,[{file:sha(oval)+'.png',view:'side',min_iou:.92,part:'case'}]);
  assert.equal(locks[0].color,true);
  assert.equal(locks[0].features,true);
  assert.equal(locks[0].min_iou,.995);
  assert.deepEqual(locks[0].rect,feedback[0].rect);
  locks[0].rect.forEach((n,i)=>assert.ok(Math.abs(n-[.15,.3,.45,.5][i])<.01));
  await page.selectOption('#versions','1');
  await page.click('#look');
  await page.getByText('第 1 版投影').waitFor();
  assert.equal(await page.isVisible('#lookApply'),false);
  assert.equal(await page.isVisible('#lookLock'),false);
  await page.click('#lookClose');
  await page.selectOption('#versions','2');
  await page.click('#look');
  await page.getByRole('button',{name:/解锁/}).click();
  await page.getByRole('button',{name:/移除/}).click();
  await page.click('#lookApply');
  await page.click('#send');
  await page.locator('#look[data-edited=false]:enabled').waitFor();
  assert.deepEqual(calls[1].visual,{locks:[],references:[]});
});

test('首版可仅作风格参考，拒收伪图，移动端不出现横向滚动',async t=>{
  const {page,calls}=await fixture(t,0);
  await page.setViewportSize({width:375,height:812});
  await page.click('#look');
  assert.equal(await page.isDisabled('#lookLock'),true);
  await page.setInputFiles('#lookFile',{name:'fake.png',mimeType:'image/png',buffer:Buffer.from('invalid')});
  await page.locator('#lookError').getByText(/PNG/).waitFor();
  await page.setInputFiles('#lookFile',{name:'face.png',mimeType:'image/png',buffer:oval});
  await page.locator('#lookItems img').waitFor();
  assert.equal(await page.locator('#lookBox').evaluate(b=>b.scrollWidth<=b.clientWidth),true);
  await page.click('#lookApply');
  await page.click('#send');
  await page.locator('#look[data-edited=false]:enabled').waitFor();
  assert.deepEqual(calls[0].visual,{references:[{file:sha(oval)+'.png',view:'front'}]});
});
