'use strict';
// Run with node --test evaluations/visual-catalog-ui.cjs after visual-catalog-recheck.py.
// Freeze only the evaluation clock. Nobody viewing an old order gets a renewed validity period.
const assert=require('node:assert/strict'),test=require('node:test');
const {once}=require('node:events');
const path=require('node:path'),os=require('node:os'),fs=require('node:fs/promises');
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const folder=path.resolve(__dirname,'../.runs/coordination-1222');
async function openSample(t,sample,title){
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'visual-catalog-ui-'));
  const meta=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(meta,{recursive:true});
  await fs.writeFile(path.join(meta,'state.json'),JSON.stringify({work:{plan:[]}}));
  const purchase={revision:0,id:'a'.repeat(32),title,
    items:[{...sample,channels:[{platform:'JD',status:'not_searched',candidates:[]}]}]};
  const errors=[];
  const server=await createWorkbench({root,invoke:async argv=>{
    assert.ok(argv.includes('status'));
    return {status:'answer',project:'trial',revision:0,history:[],purchase};
  },launchVisual:()=>assert.fail('live visual attempt'),launchMarket:()=>assert.fail('live market attempt')});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(async()=>{
    await browser.close();
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(root),os.tmpdir());
    assert.ok(path.basename(root).startsWith('visual-catalog-ui-'));
    await fs.rm(root,{recursive:true,force:true});
    assert.deepEqual(errors,[]);
  });
  const page=await browser.newPage({viewport:{width:1200,height:880},locale:'zh-CN',timezoneId:'Asia/Shanghai'});
  page.setDefaultTimeout(7000);
  await page.clock.setFixedTime(new Date(Date.parse(sample.visual_review.observed_at)+2000));
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>{
    if(new URL(r.request().url()).origin===origin)return r.continue();
    errors.push('unexpected external request');
    return r.abort();
  });
  await page.goto(origin+'/purchase?project=trial&r=0&id='+purchase.id);
  const card=page.locator('.visual-evidence');
  await card.locator('.visual-technical summary').click();
  return {page,card};
}
test('历史截图回放 · 泡泡鲸视觉候选对应的厂家资料与未核项',async t=>{
  const sample=JSON.parse(await fs.readFile(path.join(folder,'visual-catalog-sample.json'),'utf8'));
  const {page,card}=await openSample(t,sample,'历史观察回放 · 泡泡鲸 r000 · 第 2 行（演练）');
  const copy=await card.innerText();
  for(const needle of ['SER0043','SER0006','180°','360°','5 V','3.3 V','货号待确认','8000mA','安装方向、出线和运动间隙']) assert.ok(copy.includes(needle),needle);
  assert.doesNotMatch(copy,/可以购买|已完成选型|确认适配成功/);
  // Make the test provenance travel with the capture, leaving the live
  // component, timestamps and displayed data unmodified.
  await card.evaluate(node=>{
    const frame=document.createElement('section');
    frame.id='archive-frame';
    frame.style.cssText='background:white;min-width:0';
    const note=document.createElement('div');
    note.textContent='泡泡鲸 r000 · 舵机 · 历史回放　下方时间为隔离演练时间，未重新访问京东。';
    note.style.cssText='background:#183f42;color:white;font:600 14px/1.6 system-ui;padding:12px 15px';
    node.before(frame);
    frame.append(note,node);
  });
  for(const width of [1200,375]){
    await page.setViewportSize({width,height:880});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
       [...document.querySelectorAll('.visual-evidence,.visual-technical,.visual-link')].every(el=>el.scrollWidth<=el.clientWidth)));
    await page.locator('#archive-frame').screenshot({path:path.join(folder,'visual-catalog-'+width+'.png')});
  }
});

// ZHIZAO_VARIANT_LAB names a completed, isolated variant-engineering-check run.
if(process.env.ZHIZAO_VARIANT_LAB) test('小企鹅 r022 · 同一预留空间的两组厂家尺寸',async t=>{
  const lab=process.env.ZHIZAO_VARIANT_LAB;
  assert.match(lab,/^[a-z0-9-]+$/);
  const dir=path.join(folder,lab);
  const result=JSON.parse(await fs.readFile(path.join(dir,'offline.json'),'utf8'));
  assert.equal(result.merchant_live,false);
  assert.equal(result.revision,22);
  assert.equal(result.bill[6].part,'cap');
  assert.equal(result.catalog.length,2);
  for(const doc of result.catalog) await t.test(doc.model,async t=>{
    assert.match(doc.model,/^EEUFR1[CH]471$/);
    const sample={...result.bill[6],quantity:'1 个',visual_review:{...doc.preview,link:'https://item.jd.com/2024.html'}};
    const {page,card}=await openSample(t,sample,'小企鹅 r022 · 第 7 行 · 隔离回放');
    const text=await card.innerText();
    for(const key of ['Panasonic · '+doc.model,'10 × 10 × 16 mm','引脚、绝缘与泄压空间另核',
      '2 项硬性条件有厂家依据','尚未确认适配',doc.model==='EEUFR1C471'?'至少有一种轴向可容纳':'三个轴换向都超出预留'])
      assert.ok(text.includes(key),key+' / '+text);
    assert.doesNotMatch(text,/可以购买|已完成选型|可直接购买|还需核对 · 电容量/);
    assert.equal(text.split('2 项硬性条件有厂家依据').length,2);
    assert.match(text,/规格表第 \d+ 行/);
    assert.ok(text.indexOf('本体与预留空间')<text.indexOf('查看厂家资料与规格对照'));
    assert.equal(await card.locator('.visual-technical .check').count(),2);
    // Keep the real result and source visible in the capture, excluding
    // the test-only mock address and the synthetic offer time below it.
    await card.evaluate(node=>{
      const frame=document.createElement('section');
      frame.id='comparison';
      frame.style.cssText='background:#fff;padding-bottom:8px';
      const note=document.createElement('div');
      note.textContent='小企鹅 r022 · 电容 · 商家款式为模拟输入，尺寸与电气参数取自松下资料。';
      note.style.cssText='background:#183f42;color:white;font:600 14px/1.6 system-ui;padding:12px 15px';
      node.before(frame);
      const copy=node.cloneNode(true);
      const end=copy.querySelector(':scope > small');
      if(!end) throw Error('missing offer boundary');
      while(end.nextElementSibling) end.nextElementSibling.remove();
      end.remove();
      frame.append(note,copy);
    });
    const display=page.locator('#comparison');
    assert.doesNotMatch(await display.innerText(),/item\.jd\.com|复制京东链接/);
    for(const width of [1200,375]){
      await page.setViewportSize({width,height:980});
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
        [...document.querySelectorAll('.visual-evidence,.visual-technical,.visual-link')].every(el=>el.scrollWidth<=el.clientWidth)));
      await display.screenshot({path:path.join(dir,doc.model+'-'+width+'.png')});
    }
  });
});
