'use strict';
const assert = require('node:assert/strict');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const {createWorkbench} = require('../tools/m1-workbench.cjs');
const {chromium} = require(require.resolve('playwright', {
  paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
}));

// Exercise the local server with an isolated project. No external page, browser profile or model.
async function fixture(t,options={}) {
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'sourcing-ui-'));
  const meta=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(meta,{recursive:true});
  const step='京东 · 1/2 · 微型轴承 · 请在专用窗口完成验证';
  if (!options.invoke) await fs.writeFile(path.join(meta,'state.json'),JSON.stringify({work:{step,plan:[]}}));
  const sheet={revision:0,id:'a'.repeat(32),items:['微型轴承','轴套'].map(name=>({
    name,query:name,quantity:'1 件',reference:'Example #9876',
    channels:[{platform:'JD',status:'not_searched',candidates:[]}]
  }))};
  const state={status:'answer',project:'trial',revision:0,history:[],purchase:sheet};
  const calls=[],errors=[];
  const reply=Promise.withResolvers();
  const server=await createWorkbench({root,invoke:async argv=>{
    if (options.invoke) return options.invoke(argv,root);
    if (argv.includes('purchase_switch')) { calls.push(argv); return {status:'stale_order',message:'意外的换站请求'}; }
    if (argv.includes('ask')) { calls.push(argv); await reply.promise; }
    if (argv.includes('purchase_study')) {
      calls.push(argv);
      const step='淘宝 · 查阅商品详情及尺寸图';
      state.procurement={...state.procurement,status:'running',step,run_id:'e'.repeat(32),
        study:{...state.procurement.study,active:true,screened:2}};
      await fs.writeFile(path.join(meta,'state.json'),JSON.stringify({
        work:state.work,purchase_job:{status:'running',step,progress:state.procurement}
      }));
      await reply.promise;
      const paused=calls.some(call=>call.includes('purchase_pause') || call.includes('purchase_cancel'));
      sheet.id='b'.repeat(32);
      state.entries=[{role:'assistant',text:'机械草稿保留',purchase_id:sheet.id}];
      state.procurement={...state.procurement,status:paused?'paused':'complete',
        step:paused?'已暂停选型':'选型已完成，待核对接口',study:{screened:2,read:paused?1:2,verified:0,remaining:paused?1:0,active:false}};
      if (!paused) sheet.items[1].study={stage:'read',verified:false,message:'需复核安装方式',choices:[]};
    }
    if (argv.includes('purchase_resume')) {
      calls.push(argv);
      const step='淘宝 · 正在重新定位搜索框 · 第 2 / 3 次';
      state.procurement={...state.procurement,status:'running',step,run_id:'d'.repeat(32)};
      await fs.writeFile(path.join(meta,'state.json'),JSON.stringify({
        work:state.work,purchase_job:{status:'running',step,progress:state.procurement}
      }));
      await reply.promise;
      if (options.reject) return {status:'stale_order',message:'清单已更新，请刷新后续查。'};
      const paused=calls.some(call=>call.includes('purchase_pause') || call.includes('purchase_cancel'));
      sheet.id='b'.repeat(32);
      state.entries=[{role:'assistant',text:'机械草稿保留',purchase_id:sheet.id}];
      state.procurement=paused ? {...state.procurement,status:'paused',step:'采购已暂停'} :
        {status:'complete',completed:2,pending:0,total:2,step:'采购检索已结束'};
      state.status=paused?'paused':'answer';
    }
    if (argv.includes('purchase_pause') || argv.includes('purchase_cancel')) {
      calls.push(argv); reply.resolve(); return {status:'pausing'};
    }
    return state;
  },launchMarket:async()=>errors.push('unexpected platform access'),
    launchVisual:options.launchVisual||async function(){errors.push('unexpected visual run');}});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(async()=>{
    reply.resolve();
    await browser.close();
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(root),os.tmpdir());
    await fs.rm(root,{recursive:true,force:true});
    assert.deepEqual(errors,[]);
  });
  const ctx=await browser.newContext({viewport:{width:375,height:812}});
  ctx.setDefaultTimeout(6500);
  ctx.on('page',tab=>tab.on('pageerror',error=>errors.push(error.message)));
  const page=await ctx.newPage();
  await ctx.route('**/*',route=>{
    if (new URL(route.request().url()).origin===origin) return route.continue();
    errors.push('unexpected external request');
    return route.abort();
  });
  return {page,calls,state,sheet,reply,step,origin,meta,root,url:origin+'/purchase?project=trial&r=0&id='+sheet.id};
}

test('单行视觉试查展示换款后的商家原文，停止时只中止本次读取',async t=>{
  let calls=0,aborted=false;
  const {page,url,meta,sheet,reply}=await fixture(t,{launchVisual:async ({part,revision,id,signal,update})=>{
    assert.equal(part,'bearing');
    assert.equal(revision,0);
    assert.equal(id,sheet.id);
    calls++;
    if (calls===1) {
      update('请在原窗口完成验证后点击扩展继续。');
      await reply.promise;
      return {status:'candidate',evidence:{product:'轴承 12mm',variant:'12mm',heading:'12mm',
          quotes:['外径：12mm','内径：5mm'],link:'https://item.jd.com/1234.html'}};
    }
    return new Promise(resolve=>signal.addEventListener('abort',()=>{aborted=true;resolve(null);}));
  }});
  const raw={revision:0,purchase:{revision:0,platforms:['JD'],items:sheet.items.map((v,i)=>({name:v.name,part:i?'':'bearing'}))}};
  await fs.writeFile(path.join(meta,'state.json'),JSON.stringify(raw));
  await page.goto(url);
  const trial=page.locator('.visual-trial').first();
  await trial.locator('summary').click();
  assert.equal(await page.locator('.visual-trial').count(),2);
  assert.match(await trial.innerText(),/不另行检索厂家资料/);
  await trial.getByRole('button',{name:'启动京东试查'}).click();
  await trial.getByText('请在原窗口完成验证后点击扩展继续。').waitFor();
  reply.resolve();
  await trial.getByText('内径：5mm').waitFor();
  assert.match(await trial.innerText(),/商家原文，接口待核实/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await trial.getByRole('button',{name:'启动京东试查'}).click();
  for (let i=0;calls<2 && i<45;i++) await new Promise(done=>setTimeout(done,50));
  await trial.getByRole('button',{name:'停止本次试查'}).click();
  await trial.getByText('已停止本次试查，清单未变。').waitFor();
  for (let i=0;!aborted && i<45;i++) await new Promise(done=>setTimeout(done,50));
  assert.equal(aborted,true);
  assert.equal(await trial.getByText('内径：5mm').count(),0);
  assert.deepEqual(JSON.parse(await fs.readFile(path.join(meta,'state.json'),'utf8')),raw);
});

function visualRecord(extra={}) {
  return {status:'candidate',retained:true,version:'c'.repeat(64),link:'https://item.jd.com/123456789.html',
    product:'微型轴承 5 mm 与 8 mm 5 mm',variant:'5 mm',heading:'5 mm',quotes:['内径：5 mm','类型：带法兰'],
    observed_at:new Date(Date.now()-1500).toISOString(),expires_at:new Date(Date.now()+120000).toISOString(),
    review:{status:'mismatch',summary:'商家标注的内径与要求冲突。',gaps:['额定转速'],
      checks:[{key:'rpm',hard:true,status:'unknown',label:'额定转速'},
              {key:'diameter',hard:true,status:'fail',label:'内径 = 4 mm',
                source:'商家参数 · 5 mm · 第1行',evidence:'5 mm',quotes:['内径：5 mm']}],
      notes:['配合轴仍需实测。']},...extra};
}

async function enableJD(meta,sheet) {
  await fs.writeFile(path.join(meta,'state.json'),JSON.stringify({
    revision:0,purchase:{revision:0,platforms:['JD'],items:sheet.items.map((v,i)=>({name:v.name,part:i?'':'bearing'}))}
  }));
}

test('京东视觉选型保存后核实当前行，刷新仅展示同款商家主张，链接可复制且无外部跳转',async t=>{
  const requests=[];
  const {page,sheet,meta,url,origin}=await fixture(t,{launchVisual:async ({index,part,retain})=>{
    requests.push({index,part,retain});
    const record=visualRecord();
    sheet.items[index].visual_review=record;
    sheet.next_expiry=record.expires_at;
    const {product,variant,heading,quotes,link}=record;
    return {status:'candidate',retained:true,version:record.version,evidence:{product,variant,heading,quotes,link}};
  }});
  await enableJD(meta,sheet);
  await page.goto(url);
  const row=page.locator('.item').first(), card=row.locator('.visual-evidence');
  const posted=page.waitForRequest(r=>r.method()==='POST' && r.postDataJSON().action==='purchase_visual');
  await row.getByRole('button',{name:'京东视觉选型并复核'}).click();
  assert.deepEqual((await posted).postDataJSON(),{project:'trial',action:'purchase_visual',id:sheet.id,item:0,revision:0,retain:true});
  await card.waitFor();
  assert.deepEqual(requests,[{index:0,part:'bearing',retain:true}]);
  assert.match(await row.innerText(),/选款后按本轮检索范围核查厂家公开资料/);
  assert.equal(await card.locator('.visual-technical').count(),0);
  assert.equal(await page.locator('.visual-evidence').count(),1);
  assert.match(await card.innerText(),/规格不符/);
  assert.match(await card.innerText(),/内径与要求冲突/);
  assert.match(await card.innerText(),/额定转速/);
  assert.doesNotMatch(await card.innerText(),/类型：带法兰/);
  assert.equal(await card.locator('a').count(),0);
  await page.context().grantPermissions(['clipboard-read','clipboard-write'],{origin});
  await card.getByRole('button',{name:'复制京东链接'}).click();
  await card.getByText('链接已复制').waitFor();
  assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),sheet.items[0].visual_review.link);
  await card.locator('summary').click();
  assert.match(await card.innerText(),/类型：带法兰/);
  assert.match(await card.innerText(),/商家参数 · 5 mm · 第1行/);
  assert.match(await card.innerText(),/配合轴仍需实测/);
  assert.match(await card.locator('.check').first().innerText(),/内径 = 4 mm/);
  assert.equal(await page.locator('#batchTitle').innerText(),'其他检索方式 · 0 / 2 项物料有候选商品');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.reload();
  await card.waitFor();
  assert.equal(await card.locator('details').evaluate(d=>d.open),false);
  assert.equal(requests.length,1);
});

function factoryRecord() {
  const r=visualRecord({product:'微型舵机 180° 与 360°',variant:'180°',heading:'180°',quotes:['工作电压：4.8V~6V']});
  r.review={status:'blocked',summary:'商家页面仅声明工作电压范围。',gaps:['逻辑电平'],
    checks:[{label:'工作电压 = 5 V',hard:true,status:'unknown',quotes:r.quotes}],
    technical:{status:'matched',summary:'此款电压符合，控制信号门限仍待确认。',documents:[{
      publisher:'DFRobot',model:'SER0006',url:'https://www.dfrobot.com/product-255.html',status:'matched',
      summary:'厂家电压范围与所选款式一致。',checks:[
        {label:'工作电压 = 5 V',status:'pass',source:'规格表第 1 行',evidence:'工作范围 4.8–6 V'},
        {label:'逻辑电平',status:'unknown',source:'',evidence:'缺少对应规格'}]}]}};
  return r;
}

test('同款方向建议仅来自唯一匹配资料，不在冲突款或同系列中显示',async t=>{
  const {page,sheet,meta,url}=await fixture(t);
  const r=sheet.items[0].visual_review=factoryRecord();
  const doc=r.review.technical.documents[0];
  doc.same_variant=true;
  r.review.layout_review={basis:'manufacturer',status:'reorient'};
  r.review.layout_note='沿 X 轴超出预留，可先试排，让长沿 Y 轴。';
  r.review.reservation_check='orientation_check';
  await enableJD(meta,sheet);
  await page.goto(url);
  const card=page.locator('.visual-evidence').first();
  assert.match(await card.innerText(),/先试着换个方向/);
  assert.match(await card.innerText(),/长沿 Y 轴/);
  assert.doesNotMatch(await card.innerText(),/至少一种方向/);
  for (const status of ['conflict','lead']) {
    doc.status=r.review.technical.status=status;
    await page.goto(url);
    assert.doesNotMatch(await card.innerText(),/先试着换个方向|长沿 Y 轴/);
  }
});

test('同款资料分别显示硬件条件和本版安装或控制提醒，不把试排写成确定规格',async t=>{
  const {page,sheet,meta,url}=await fixture(t);
  const r=sheet.items[0].visual_review=factoryRecord();
  const doc=r.review.technical.documents[0];
  Object.assign(doc,{publisher:'Panasonic',model:'EEUFR1C471',
    url:'https://industrial.panasonic.com/ww/products/pt/aluminum-cap-lead/models/EEUFR1C471'});
  r.review.design_reviews=[
    {area:'body',status:'check',summary:'本体直径 8 mm、长 11.5 mm。引脚、绝缘与泄压空间另核。'},
    {area:'panel',status:'resize',summary:'安装孔与商品标注不同，需复核。'},
    {area:'control',status:'resize',summary:'GPIO15 PWM 输出需核对。'}];
  await enableJD(meta,sheet);
  await page.goto(url);
  const card=page.locator('.visual-evidence').first();
  await card.locator('.visual-technical summary').click();
  const text=await card.innerText();
  assert.match(text,/Panasonic · EEUFR1C471/);
  assert.match(text,/安装孔与面板 · 比较换款与改版/);
  assert.match(text,/接线与控制 · 比较换款与改版/);
  assert.match(text,/本体与预留空间 · 按本版复核/);
  assert.ok(text.indexOf('本体与预留空间')<text.indexOf('查看厂家资料与规格对照'));
  assert.match(text,/接口待核实/);
  assert.doesNotMatch(text,/规格不符|可直接购买/);
  for (const width of [375,1280]) {
    await page.setViewportSize({width,height:900});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  }
});

test('厂家资料与商家原文独立展开，手机和桌面只复制公开链接，单项符合不提升整单进度',async t=>{
  const {page,sheet,meta,url,calls}=await fixture(t);
  const r=sheet.items[0].visual_review=factoryRecord();
  const alt=sheet.items[1].visual_review=factoryRecord();
  const conflict={...alt.review.technical.documents[0],model:'SER0043',url:'https://www.dfrobot.com/product-1579.html',
    status:'conflict',summary:'厂家标注 360°，与所选 180° 不一致。',checks:[]};
  const similar={...alt.review.technical.documents[0],url:'https://www.dfrobot.com.cn/goods-214.html',
    status:'lead',checks:[],summary:'仅有尺寸和供电范围相符。'};
  alt.review.technical={status:'lead',summary:'排除 360° 款，另有相近型号。',documents:[conflict,similar]};
  await enableJD(meta,sheet);
  await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async s=>window.lastCopy=s}}));
  await page.goto(url);
  const card=page.locator('.visual-evidence').first(), tech=card.locator('.visual-technical');
  const other=page.locator('.visual-technical').last();
  await tech.waitFor();
  assert.match(await card.innerText(),/接口待核实/);
  assert.match(await card.innerText(),/厂家资料 · 型号对应/);
  assert.match(await card.innerText(),/此款电压符合/);
  assert.match(await card.innerText(),/还需核对 · 逻辑电平/);
  assert.doesNotMatch(await card.innerText(),/已核实|SER0006|规格表第 1 行|商家页面仅声明|还需核对 · 工作电压/);
  assert.match(await other.innerText(),/厂家资料 · 货号待确认/);
  await tech.locator('summary').click();
  await other.locator('summary').click();
  assert.match(await other.innerText(),/SER0006/);
  assert.match(await tech.innerText(),/DFRobot · SER0006/);
  assert.match(await tech.innerText(),/工作范围 4.8–6 V/);
  assert.match(await tech.innerText(),/规格表第 1 行/);
  assert.match(await tech.locator('.check').first().innerText(),/符合/);
  assert.match(await tech.locator('.check').last().innerText(),/缺依据/);
  assert.match(await other.innerText(),/资料有冲突/);
  assert.match(await other.innerText(),/仅有尺寸和供电范围相符/);
  await tech.getByRole('button',{name:'复制厂家链接'}).click();
  await tech.getByText('链接已复制').waitFor();
  assert.equal(await page.evaluate(()=>window.lastCopy),r.review.technical.documents[0].url);
  await card.getByText(/查看商家原文与条件对照/).click();
  assert.match(await card.innerText(),/以下仅对照商家页面/);
  assert.match(await card.innerText(),/商家页面仅声明/);
  assert.match(await card.innerText(),/工作电压：4.8V~6V/);
  for (const width of [375,1280]) {
    await page.setViewportSize({width,height:812});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
      [...document.querySelectorAll('.visual-evidence,.visual-technical,.visual-link')].every(el=>el.scrollWidth<=el.clientWidth)),true);
  }
  assert.equal(await page.locator('.visual-evidence a').count(),0);
  assert.equal(await page.locator('#batchTitle').innerText(),'其他检索方式 · 0 / 2 项物料有候选商品');
  assert.equal(page.url(),url);
  assert.deepEqual(calls,[]);
});

test('厂家规格不符时优先说明冲突，商家未发现问题的初步结论留在原文中',async t=>{
  const {page,sheet,url}=await fixture(t);
  const r=sheet.items[0].visual_review=factoryRecord();
  r.review.status='mismatch';
  const tech=r.review.technical;
  tech.status=tech.documents[0].status='conflict';
  tech.summary=tech.documents[0].summary='厂家规格不支持本版 5 V 供电。';
  Object.assign(tech.documents[0].checks[0],{status:'fail',evidence:'工作范围 6–8 V'});
  await page.goto(url);
  const card=page.locator('.visual-evidence');
  await card.waitFor();
  assert.match(await card.innerText(),/规格不符/);
  assert.match(await card.innerText(),/厂家规格不支持本版 5 V/);
  assert.doesNotMatch(await card.innerText(),/商家页面仅声明/);
  await card.locator('.visual-technical summary').click();
  assert.match(await card.locator('.visual-technical .check').first().innerText(),/不符/);
  await card.getByText(/查看商家原文与条件对照/).click();
  assert.match(await card.innerText(),/商家页面仅声明/);
});

test('厂家复核缺资料、受检索范围限制或暂时不可用时，只显示可读结论，不显示虚构文档',async t=>{
  const {page,sheet,url}=await fixture(t);
  sheet.items=['restricted','unresolved','unavailable'].map((status,i)=>{
    const visual_review=factoryRecord();
    visual_review.review.technical={status,summary:'暂未确认同款型号。',documents:[]};
    return {...sheet.items[0],name:'项目'+i,visual_review};
  });
  await page.goto(url);
  const notes=page.locator('.visual-technical');
  await notes.first().waitFor();
  assert.equal(await notes.count(),3);
  for (const [i,text] of ['检索范围受限','资料不足','暂时无法核查'].entries()) {
    assert.ok((await notes.nth(i).innerText()).includes(text));
  }
  assert.equal(await notes.locator('details,button,a').count(),0);
});

test('厂家资料拒绝伪造发布者、非官方地址和越界结论，异常记录不影响商家原文及其他行',async t=>{
  const {page,sheet,url,calls}=await fixture(t);
  const r=factoryRecord(), data=r.review.technical, doc=data.documents[0];
  const corrupt=[
    {url:'https://www.dfrobot.com.bad.invalid/product-255.html'},
    {url:'https://www.dfrobot.com.cn.bad.invalid/goods-214.html'},
    {url:'https://www.dfrobot.com.cn/product-255.html'},
    {url:'https://www.dfrobot.com@bad.invalid/product-255.html'},
    {url:'http://www.dfrobot.com/product-255.html'},
    {url:'https://www.dfrobot.com/product-255.html?redirect=1'},
    {url:'https://www.dfrobot.com/../product-255.html'},{url:'javascript:alert(1)'},
    {url:'https://www.dfrobot.com/login'},{publisher:'Adafruit'},{publisher:'__proto__'},
    {status:'verified'},{summary:'a'.repeat(401)},{model:'SER\u202e0006'},
    {checks:Array(25).fill(doc.checks[0])},{checks:[{...doc.checks[0],status:'verified'}]},
    {checks:[null]},{checks:[{...doc.checks[1],source:{}}]}
  ].map(extra=>({documents:[{...doc,...extra}]}));
  corrupt.push({documents:[]},{documents:[null]},{documents:Array(4).fill(doc)},{documents:{}},
    {status:'verified'},{status:'toString'},{summary:'超长'.repeat(201)});
  sheet.items=corrupt.map((extra,i)=>({...sheet.items[0],name:'项目'+i,
    visual_review:{...r,review:{...r.review,technical:{...data,...extra}}}}));
  const plain=factoryRecord();
  plain.review.technical.documents[0].summary='<img src="https://bad.invalid/x"> 仅为文字';
  sheet.items.push({...sheet.items[0],name:'正常项目',visual_review:plain});
  await page.goto(url);
  const tech=page.locator('.visual-technical');
  await tech.waitFor();
  assert.equal(await tech.count(),1);
  assert.equal(await page.locator('.visual-evidence').count(),corrupt.length+1);
  await tech.locator('summary').click();
  assert.match(await tech.innerText(),/仅为文字/);
  assert.equal(await page.locator('.visual-evidence img,.visual-evidence a').count(),0);
  assert.equal(await page.getByRole('button',{name:'复制厂家链接'}).count(),1);
  assert.deepEqual(calls,[]);
});

test('同一行收到新记录后若同步中断，不会继续展示被替换的上一款',async t=>{
  let committed=false;
  const {page,sheet,meta,url}=await fixture(t,{launchVisual:async ({index})=>{
    const record=visualRecord();
    sheet.items[index].visual_review=record;
    committed=true;
    const {product,variant,heading,quotes,link}=record;
    return {status:'candidate',retained:true,version:record.version,evidence:{product,variant,heading,quotes,link}};
  }});
  sheet.items[0].visual_review=visualRecord({version:'d'.repeat(64),product:'旧款轴承 3 mm',variant:'3 mm'});
  await enableJD(meta,sheet);
  await page.route('**/api',route=>committed && route.request().postDataJSON().action==='status'?
    route.fulfill({status:503,json:{message:'读取中断'}}):route.continue());
  await page.goto(url);
  const row=page.locator('.item').first();
  await row.getByText('旧款轴承 3 mm').waitFor();
  await row.getByRole('button',{name:'京东视觉选型并复核'}).click();
  await row.getByText(/请刷新本页核对最新记录/).waitFor();
  assert.equal(await row.locator('.visual-evidence').count(),0);
  await page.unroute('**/api');
  await page.reload();
  await row.getByText('京东视觉候选 · 5 mm').waitFor();
  assert.doesNotMatch(await row.innerText(),/旧款轴承/);
});

test('没有试查按钮也能回显新鲜候选，到期自动隐藏并只刷新本机状态',async t=>{
  const {page,sheet,url,calls}=await fixture(t);
  const draft=visualRecord();
  draft.link='https://item.jd.com/product/abcdefghijklmnopqrstuv.html';
  draft.review={status:'blocked',summary:'本款待核实',gaps:['孔距','额定转速'],checks:[
    {status:'unknown',hard:true,label:'孔距',key:'pitch'}]};
  draft.review.power_check='本版按 5 V、峰值 1.1 A 估算。请核对堵转电流。';
  draft.product='<img src="https://bad.invalid/x"> '+ '仅为文字'.repeat(30);
  draft.expires_at=new Date(Date.now()+2200).toISOString();
  sheet.items[0].visual_review=draft;
  sheet.next_expiry=draft.expires_at;
  const card=page.locator('.visual-evidence');
  await page.goto(url);
  await card.waitFor();
  assert.equal(await page.locator('.visual-trial').count(),0);
  assert.equal(await card.locator('img,a').count(),0);
  assert.match(await card.innerText(),/接口待核实/);
  assert.match(await card.innerText(),/仅为文字/);
  assert.match(await card.innerText(),/峰值 1.1 A/);
  await card.locator('summary').click();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  delete sheet.next_expiry;
  delete sheet.items[0].visual_review;
  const updated=page.waitForRequest(r=>r.method()==='POST' && r.postDataJSON().action==='status');
  await card.waitFor({state:'detached'});
  await updated;
  assert.deepEqual(calls,[]);
  assert.doesNotMatch(await page.locator('#items').innerText(),/仅为文字/);
});

test('候选到期后即使已展开厂家资料，也清除整张卡片并刷新本机采购行，不重查电商',async t=>{
  const {page,sheet,url,meta,calls}=await fixture(t);
  await enableJD(meta,sheet);
  await page.clock.install();
  const record=sheet.items[0].visual_review=factoryRecord();
  sheet.next_expiry=record.expires_at;
  const row=page.locator('.item').first(), card=row.locator('.visual-evidence');
  await page.goto(url);
  await card.locator('.visual-technical summary').click();
  await card.getByText('DFRobot · SER0006').waitFor();
  delete sheet.items[0].visual_review;
  delete sheet.next_expiry;
  sheet.items[0].reference='本机记录已更新';
  const refresh=page.waitForResponse(r=>r.request().method()==='POST' && r.request().postDataJSON().action==='status');
  await page.clock.fastForward(125000);
  await card.waitFor({state:'detached'});
  assert.equal((await refresh).ok(),true);
  await row.getByText(/本机记录已更新/).waitFor();
  assert.doesNotMatch(await row.textContent(),/SER0006|DFRobot|复制厂家链接|复制京东链接/);
  assert.equal(await row.getByRole('button',{name:'京东视觉选型并复核'}).isEnabled(),true);
  assert.deepEqual(calls,[]);
});

test('视觉回读拒绝过期、超前、异站、伪造字段、跨款式参数和已核实结论',async t=>{
  const {page,sheet,url}=await fixture(t);
  const r=visualRecord(), review=r.review;
  const corrupt=[
    {retained:false},{observed_at:'not-a-date'},{expires_at:new Date(Date.now()-5).toISOString()},
    {observed_at:new Date(Date.now()+50000).toISOString()},{version:'bad'},
    {link:'https://item.jd.com/123.html?redirect=1'},{link:'javascript:alert(1)'},{link:'https://item.jd.com.bad.invalid/123.html'},
    {link:'https://item.jd.com/product/abcdefghijklmnopqrstu.html'},
    {review:{...review,status:'verified'}},{review:{...review,checks:[{...review.checks[1],status:'pass'}]}},
    {review:{...review,checks:[{...review.checks[1],quotes:['内径：8 mm']}]}},{review:{...review,gaps:{}}},
    {quotes:['名称：不合法\n第二行']},{quotes:[{}]}
  ];
  sheet.items=corrupt.map((extra,i)=>({...sheet.items[0],name:'项目'+i,visual_review:{...r,...extra}}));
  sheet.items.push({...sheet.items[0],channels:[{platform:'Taobao',status:'not_searched'}],visual_review:r});
  await page.goto(url);
  await page.locator('#batch').waitFor();
  assert.equal(await page.locator('.item').count(),corrupt.length+1);
  assert.equal(await page.locator('.visual-evidence').count(),0);
  assert.doesNotMatch(await page.locator('#items').innerText(),/jd\.com|类型：带法兰|规格不符/);
});

test('旧版回读不声称保存，取消保留选择仅停止本次任务',async t=>{
  let clicked=0;
  const aborted=Promise.withResolvers();
  const {page,sheet,meta,url}=await fixture(t,{launchVisual:async ({signal})=>{
    clicked++;
    if (clicked===1) return {status:'candidate',evidence:{product:'轴承 12mm',variant:'12mm',heading:'12mm',
      quotes:['外径：12mm'],link:'https://item.jd.com/1234.html'}};
    return new Promise(resolve=>signal.addEventListener('abort',()=>{aborted.resolve();resolve(null);}));
  }});
  await enableJD(meta,sheet);
  await page.goto(url);
  const row=page.locator('.item').first(), start=row.getByRole('button',{name:'京东视觉选型并复核'});
  await start.click();
  await row.getByText(/仅本页展示，未保存/).waitFor();
  assert.equal(await row.locator('.visual-evidence').count(),0);
  await start.click();
  await page.waitForFunction(()=>document.querySelector('.visual-review .compare').textContent==='停止本次选型');
  for (let i=0;clicked<2 && i<45;i++) await new Promise(done=>setTimeout(done,50));
  assert.equal(clicked,2);
  await row.getByRole('button',{name:'停止本次选型'}).click();
  await row.getByText(/已停止本次选型/).waitFor();
  await aborted.promise;
  assert.equal(await start.isEnabled(),true);
  assert.equal(await row.locator('.visual-evidence').count(),0);
});

async function studying(t) {
  const result=await interrupted(t);
  const {sheet,state}=result;
  const url='https://item.taobao.com/item.htm?id=31';
  sheet.items[0].channels[0].candidates[0].url=url;
  sheet.items[0].study={stage:'read',platform:'Taobao',part:'bearing',revision:0,observed_at:'2026-12-21T03:10:00Z',verified:false,message:'仅在详情图中读到孔径',
    choices:[{title:'微型轴承',url,reason:'标题含所需孔径',detail:{selected:'带法兰',options:['带法兰','平口'],
      verdict:'candidate',reason:'按图示可备选',observed_at:'2026-12-21T03:12:00Z',selection:{requested:'带法兰',reason:'需要限位'},
      fields:[{name:'内径',value:'3',unit:'mm',source:'详情图 2',quote:'<img src="https://bad.invalid/pixel"> Ø3',variant:'带法兰'}],
      unknown:['额定转速'],impact:['轴肩位置']}},
      {title:'外部地址',url:'https://bad.invalid/',reason:'仅为纯文本'}],
    rejected:[{title:'另一商品',reason:'孔径不符'}],recommendation:'仅建议试装',impact:['复核轴承座']};
  state.procurement={status:'paused',pending:0,completed:2,total:2,
    study:{screened:1,read:1,verified:0,remaining:1,active:false}};
  return result;
}

test('按物料展示选型与参数凭据，单项只传当前清单和行号，网页内容不能创建入口',async t=>{
  const {page,url,calls,reply}=await studying(t);
  await page.goto(url);
  await page.getByRole('button',{name:'继续选型'}).waitFor();
  assert.deepEqual(await page.locator('#studyStats span').allTextContents(),
    ['已搜索2 / 2','已初筛1 / 2','已查详情1 / 2','工程接口已核实0 / 2']);
  const review=page.locator('.study');
  assert.match(await review.innerText(),/待核实/);
  assert.match(await review.innerText(),/页面所选款式 · 带法兰/);
  assert.match(await review.innerText(),/额定转速/);
  assert.doesNotMatch(await review.innerText(),/设计影响 · 轴肩位置|初筛依据/);
  assert.equal(await review.locator('.product').count(),1);
  assert.equal(await review.locator('a,img').count(),0);
  await review.getByText('复核记录与原始证据').click();
  assert.match(await review.innerText(),/淘宝 · r000 · 零件 bearing/);
  assert.match(await review.innerText(),/设计影响 · 轴肩位置/);
  assert.match(await review.innerText(),/尝试查看 · 带法兰 · 需要限位/);
  const proof=await review.locator('.proof').innerText();
  for (const token of ['内径 3 mm','详情图 2','<img','款式 · 带法兰']) assert.ok(proof.includes(token));
  await review.getByText(/未入选商品/).click();
  assert.match(await review.innerText(),/孔径不符/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  const compare=page.getByRole('button',{name:'对比选型 · 轴套'});
  await compare.evaluate(b=>b.click());
  assert.equal(calls.length,0);
  await compare.click();
  await page.getByText(/查阅商品详情及尺寸图/).waitFor();
  assert.equal(await page.locator('#studyAll').isDisabled(),true);
  assert.equal(await compare.isDisabled(),true);
  assert.equal(await page.locator('#studyStats strong').nth(1).innerText(),'2 / 2');
  assert.deepEqual(calls[0].slice(-4),['m1','purchase_study','--','a'.repeat(32)+'@1']);
  reply.resolve();
  await page.locator('#live[data-state=done]').waitFor();
  assert.equal(await page.locator('#studyAll').isVisible(),false);
  await page.getByRole('button',{name:'重新选型 · 轴套'}).waitFor();
  assert.equal(await page.locator('#studyStats strong').last().innerText(),'0 / 2');
  assert.equal(calls.length,1);
});

test('在采购复核记录里按所选款式展开原文，商家参数仍标待核实',async t=>{
  const {page,url,sheet,calls}=await studying(t);
  const d=sheet.items[0].study.choices[0].detail;
  sheet.items[0].study.choices[0].review={status:'blocked',catalog_hint:'尺寸和电压范围与示例 A001 相同，厂家货号待确认。'};
  d.parameters=['内径：3 mm','长度：18 mm'];
  d.section={heading:'带法兰',variant:d.selected,rows:2};
  await page.goto(url);
  const review=page.locator('.study');
  await review.getByText(/厂家货号待确认/).waitFor();
  await review.getByText('复核记录与原始证据').click();
  const caption=review.getByText('查看商家「带法兰」分段原文（2 行）');
  await caption.waitFor();
  assert.equal(await review.getByText('长度：18 mm').isVisible(),false);
  await caption.click();
  assert.deepEqual(await review.locator('ol li').allTextContents(),d.parameters);
  assert.match(await review.innerText(),/待核实/);
  assert.match(await review.innerText(),/厂家资料或实测复核/);
  assert.deepEqual(calls,[]);
});

test('多个商品都缺少具体款式时只解释一次，候选突出各自的差别',async t=>{
  const {page,url,sheet}=await studying(t);
  const study=sheet.items[0].study;
  const requirements=['宽度≤20 mm','免焊','支持编程','插口','按键'].map(label=>({label,hard:true}));
  study.review={status:'blocked',summary:'已查 3 件',requirements,gaps:['具体款式']};
  study.choices=['板宽未标明','外形尺寸 30 × 19 mm','板载复位按键'].map((summary,i)=>({
    title:'商品 '+i,detail:{selected:'',fields:[]},review:{status:'blocked',summary,
    checks:requirements.map(r=>({...r,status:'unknown'}))}}));
  await page.goto(url);
  const review=page.locator('.study');
  const text=await review.innerText();
  assert.equal((text.match(/具体款式/g)||[]).length,1);
  assert.equal(await review.locator('.requirements span').count(),5);
  assert.equal(await review.locator('.option .check').count(),0);
  assert.match(text,/30 × 19 mm/);
  assert.match(text,/板载复位按键/);
  await review.getByText('复核记录与原始证据').click();
  assert.match(await review.innerText(),/缺依据/);
});

test('先列尺寸约束，区分冲突、证据不足和已核实，折叠证据并保留已验证入口',async t=>{
  const {page,url,state,sheet,calls,origin}=await studying(t);
  const item=sheet.items[0], study=item.study;
  item.name='微型法兰轴承';
  item.detail='按轴径和轴承座孔位选择，外圈与固定面贴合。';
  sheet.title='摆臂组件';
  state.procurement.status='complete';
  state.procurement.study.unresolved=1;
  const channel=item.channels[0];
  delete channel.stale;
  channel.candidates=[{title:'微型法兰轴承',url:study.choices[0].url},{title:'轴承组',url:'https://item.taobao.com/item.htm?id=30'}];
  study.search_query='微型法兰轴承 内径3mm 外径8mm';
  study.review={status:'blocked',summary:'第一款孔径符合，外径缺少对应款式的尺寸图。',
    envelope:['整机宽度≤120 mm'],
    requirements:[{label:'可拆卸',source:'用户需求',hard:true},{label:'内径 3 mm',source:'轴径实测',hard:true},{label:'外径 ≤ 8 mm',source:'轴承座图纸',hard:true}],
    gaps:['缺少第一款的外径尺寸','额定转速待核对'],actions:['对照两个款式的参数表','核查轴承座图纸'],
    next:'补查同款外形图后再确定轴承座尺寸。'};
  study.choices[0].title='不锈钢微型法兰轴承 · 带挡边内孔 3 毫米';
  study.choices[0].review={status:'blocked',summary:'外径待确认',checks:[
    {label:'内径 3 mm',status:'pass',evidence:'实测孔径 3 mm',source:'图纸第 2 页'},
    {label:'外径 ≤ 8 mm',status:'unknown',evidence:'未注明对应款式'}]};
  study.choices[1]={title:'微型轴承套装 · 4 mm 内孔',url:channel.candidates[1].url,
    detail:{selected:'标准款 4 × 8 × 3 mm',impact:['需更换轴'],unknown:[]},
    review:{status:'mismatch',summary:'孔径比要求大 1 mm',checks:[
      {label:'内径 3 mm',status:'fail',evidence:'标注 4 mm',source:'参数表第 1 行'},
      {label:'外径 ≤ 8 mm',status:'pass',evidence:'标注 8 mm'}]}};
  sheet.items[1].channels=[{platform:'Taobao',status:'candidates',candidates:[{title:'轴套'}]}];
  await page.goto(url);
  const review=page.locator('.study');
  await review.waitFor();
  assert.deepEqual(await review.locator('.requirements span').allTextContents(),['内径 3 mm','外径 ≤ 8 mm','可拆卸']);
  const visible=await review.innerText();
  assert.match(visible,/缺少依据/);
  assert.match(visible,/整机尺寸（仅供布局参考） · 整机宽度≤120 mm/);
  assert.match(visible,/缺少第一款的外径尺寸/);
  assert.match(visible,/孔径比要求大 1 mm/);
  assert.match(visible,/系统复核 · 1 \/ 2 项约束有明确结论/);
  assert.doesNotMatch(visible,/初筛依据|复核轴承座|额定转速|核查轴承座图纸|实测孔径|已核实|正在|下单/);
  assert.equal(await review.locator('.option .product').count(),2);
  assert.equal(await review.locator('details[open]').count(),0);
  assert.match(await page.locator('#studyHint').innerText(),/1 项/);
  for (const width of [375,768,1280]) {
    await page.setViewportSize({width,height:950});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    const [a,b]=await review.locator('.option').evaluateAll(els=>els.map(el=>el.getBoundingClientRect().top));
    assert.equal(a===b,width>=768);
    if (process.env.ZHIZAO_STUDY_SHOTS) await page.screenshot({path:path.join(process.env.ZHIZAO_STUDY_SHOTS,'purchase-'+width+'.png'),fullPage:true});
  }
  assert.ok(!visible.includes(item.detail));
  await review.getByText('设计说明（按实际款式复核）',{exact:true}).click();
  assert.ok((await review.innerText()).includes(item.detail));
  await review.getByText('复核记录与原始证据').click();
  for (const text of ['实际检索词 · 微型法兰轴承 内径3mm 外径8mm','系统已执行','核查轴承座图纸','轴径实测','实测孔径 3 mm','图纸第 2 页','额定转速','初筛依据'])
    assert.ok((await review.innerText()).includes(text));
  assert.equal(await review.locator('a,img').count(),0);
  await page.goto(origin+'/?project=trial');
  await page.locator('.order-card li').first().getByText(/第一款孔径符合/).waitFor();
  assert.match(await page.locator('.order-card li').first().innerText(),/缺少第一款的外径尺寸/);
  assert.match(await page.locator('.order-card').innerText(),/尚未核实 1/);
  study.stage='historical';
  study.verified=true;
  study.review={status:'verified',summary:'旧项目曾核实'};
  await page.goto(url);
  await review.getByText('历史选型',{exact:true}).waitFor();
  assert.doesNotMatch(await review.innerText(),/旧项目曾核实|接口已核实|外径待确认|孔径比要求大|系统复核/);
  assert.equal(await review.locator('.option .check').count(),0);
  await review.getByText('复核记录与原始证据').click();
  assert.match(await review.innerText(),/历史复核结论 · 旧项目曾核实/);
  assert.match(await review.innerText(),/历史复核结论 · 孔径比要求大 1 mm/);
  study.stage='read';
  study.choices[0].review={status:'verified'};
  study.review={status:'verified',summary:'对应实物和本版图纸一致。'};
  await page.reload();
  await review.getByText('接口已核实',{exact:true}).waitFor();
  assert.equal(calls.length,0);
});

test('在采购页确认换站后实际创建独立批次，原页失效，旧商品只保留在归档',async t=>{
  const {execFileSync}=require('node:child_process');
  const env=process.env;
  const preflight=env.LOCALAPPDATA && path.join(env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
  const python=env.ZHIZAO_PYTHON || (preflight && require('node:fs').existsSync(preflight)?preflight:'python');
  const program=`
import json,sys
from pathlib import Path
from unittest.mock import patch
from test_m2_market_switch import MarketSwitch
from zhizao import m1
from zhizao.m1_store import Store
root=Path(sys.argv[1])
args=json.loads(sys.argv[2])
assert args[:2]==["--project",".runs/m1/trial"]
op=args[args.index("m1")+1]
assert op in ("status","purchase_switch")
case=MarketSwitch()
case.setUp()
try:
    with patch("socket.socket.connect",side_effect=AssertionError("unexpected network")):
        case.store=Store(root/".runs/m1/trial")
        if not (case.store.meta/"state.json").exists():
            assert op=="status"
            case.bill()
        if op=="status":
            result=m1.execute(case.store.base,op)
        else:
            result=m1.execute(case.store.base,op,args[-1],int(args[args.index("--revision")+1]),
                              args[args.index("--request-id")+1])
        print(json.dumps([result,case.calls]))
finally:
    case.doCleanups()
`;
  const calls=[], observed=[];
  const hold=Promise.withResolvers();
  t.after(()=>hold.resolve());
  async function invoke(argv,root){
    if (argv.includes('purchase_switch')) {calls.push(argv);await hold.promise;}
    const [view,reads]=JSON.parse(execFileSync(python,['-B','-X','utf8','-c',program,root,JSON.stringify(argv)],{
      cwd:path.join(__dirname,'..'),windowsHide:true,encoding:'utf8',timeout:13000,
      env:{...env,PYTHONPATH:path.resolve(__dirname),ZHIZAO_LIBRARY:path.join(root,'library')}
    }));
    observed.push(...reads);
    return view;
  }
  const {page,origin,meta,root}=await fixture(t,{invoke});
  const initial=await invoke(['--project','.runs/m1/trial','m1','status'],root);
  const read=async()=>JSON.parse(await fs.readFile(path.join(meta,'state.json'),'utf8'));
  const before=await read();
  const old=origin+'/purchase?project=trial&r=0&id='+initial.purchase.id;
  await page.goto(old);
  const change=page.getByRole('button',{name:'改用京东整单选型'});
  await change.waitFor();
  assert.match(await page.locator('#switchHint').innerText(),/保留整单规格.*单独存档/);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await change.evaluate(button=>button.click());
  assert.equal(calls.length,0);
  const dispatch=page.waitForRequest(req=>req.method()==='POST' && req.postDataJSON().action==='purchase_switch');
  await change.click();
  const request=await dispatch;
  assert.deepEqual(request.postDataJSON(),{action:'purchase_switch',project:'trial',revision:0,id:initial.purchase.id,platform:'JD'});
  assert.ok(await change.isDisabled());
  hold.resolve();
  await page.getByRole('button',{name:'改用淘宝整单选型'}).waitFor();
  const after=await read();
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].slice(-4),['m1','purchase_switch','--',initial.purchase.id+':JD']);
  assert.match(calls[0][calls[0].indexOf('--request-id')+1],/^[0-9a-f-]{36}$/);
  assert.notEqual(after.purchase.batch,before.purchase.batch);
  assert.deepEqual(after.purchase_archive,[before.purchase]);
  assert.deepEqual(after.purchase.items,before.purchase.items.map(i=>({...i,urls:[]})));
  assert.deepEqual(after.purchase.platforms,['JD']);
  assert.equal(after.revision,before.revision);
  assert.deepEqual(observed.filter(r=>!r[2]).map(r=>r.slice(0,2)),before.purchase.items.map(i=>['JD',i.query]));
  assert.ok(observed.every(r=>r[0]==='JD'));
  const id=new URL(page.url()).searchParams.get('id');
  assert.notEqual(id,initial.purchase.id);
  assert.match(await page.locator('#items').innerText(),/JD 标准款/);
  assert.doesNotMatch(await page.locator('#items').innerText(),/Taobao 配件/);
  await page.goto(old);
  await page.locator('#latest').waitFor();
  assert.equal(new URL(await page.locator('#latest').evaluate(a=>a.href)).searchParams.get('id'),id);
  assert.ok(await page.locator('#switchMarket').isHidden());
  assert.equal(calls.length,1);
});

test('旧服务器、混合平台、离线单和变更后的清单不会触发换站',async t=>{
  const {page,url,calls,sheet,state}=await interrupted(t);
  state.switch_channels=['JD'];
  const button=page.locator('#switchMarket');
  const oldServer=async route=>{
    const response=await route.fetch();
    const json=await response.json();
    delete json.market_switch_controls;
    await route.fulfill({response,json});
  };
  await page.route('**/api',oldServer);
  await page.goto(url);
  await page.locator('#batch').waitFor();
  assert.ok(await button.isHidden());
  await page.unroute('**/api',oldServer);
  const task=state.procurement;
  state.procurement=null;
  await page.reload();
  await page.locator('#batch').waitFor();
  assert.ok(await button.isHidden());
  state.procurement=task;
  sheet.items[0].channels.push({platform:'JD',status:'not_searched',candidates:[]});
  await page.reload();
  await page.locator('#batch').waitFor();
  assert.ok(await button.isHidden());
  sheet.items[0].channels.pop();
  await page.reload();
  await button.waitFor();
  state.switch_channels=[];
  await button.click();
  await page.locator('#live').getByText(/允许的平台已变化/).waitFor();
  assert.ok(await button.isHidden());
  state.switch_channels=['JD'];
  await page.reload();
  await button.waitFor();
  sheet.id='c'.repeat(32);
  await button.click();
  await page.locator('#latest').waitFor();
  assert.deepEqual(calls,[]);
});

test('运行中的采购不可换站，普通继续选型只使用原平台清单',async t=>{
  const {page,url,calls,state,reply}=await studying(t);
  state.switch_channels=['JD'];
  await page.goto(url);
  const change=page.getByRole('button',{name:'改用京东整单选型'});
  await change.waitFor();
  state.procurement.status='running';
  await change.click();
  await page.locator('#live').getByText(/正在运行/).waitFor();
  assert.equal(calls.length,0);
  state.procurement.status='paused';
  await page.getByRole('button',{name:'继续选型'}).click();
  await page.getByRole('button',{name:'暂停采购'}).waitFor();
  assert.equal(await change.isDisabled(),true);
  assert.deepEqual(calls.map(c=>c.slice(-4)),[['m1','purchase_study','--','a'.repeat(32)]]);
  reply.resolve();
  await page.getByText('选型已完成，待核对接口',{exact:true}).waitFor();
});

test('离线采购页只在明确选择后启动本版允许的平台，保留原清单行',async t=>{
  const {page,url,calls,state,sheet,reply}=await fixture(t);
  state.revision=sheet.revision=1;
  state.study_channels=['Taobao'];
  for(const item of sheet.items)item.channels[0].platform='Taobao';
  state.procurement=null;
  await page.goto(url.replace('r=0','r=1'));
  const button=page.getByRole('button',{name:'淘宝整单选型'});
  await button.waitFor();
  assert.equal(calls.length,0);
  assert.equal(await page.locator('#onlineJD').isVisible(),false);
  assert.equal(await page.locator('#searchAll').isVisible(),false);
  state.procurement={study:{remaining:2},status:'idle'};
  await button.click();
  await page.getByRole('button',{name:'暂停采购'}).waitFor();
  assert.deepEqual(calls.map(c=>c.slice(-4)),[['m1','purchase_study','--','a'.repeat(32)+':Taobao']]);
  assert.equal(await button.isEnabled(),false);
  reply.resolve();
  await page.getByText('选型已完成，待核对接口',{exact:true}).waitFor();
  assert.equal(await page.locator('#items .item').count(),2);
});

test('从采购页启动整单选型，中断只暂停当前运行，仍可续选',async t=>{
  const {page,url,calls,state,sheet}=await studying(t);
  delete sheet.items[0].study;
  state.procurement.study={screened:0,read:0,verified:0,remaining:2,active:false};
  await page.goto(url);
  await page.getByRole('button',{name:'整单选型'}).click();
  await page.getByRole('button',{name:'暂停采购'}).click();
  await page.getByText('已暂停选型',{exact:true}).waitFor();
  assert.deepEqual(calls.map(c=>c.slice(-4)),[['m1','purchase_study','--','a'.repeat(32)],['m1','purchase_pause','--','e'.repeat(32)]]);
  assert.equal(await page.locator('#studyAll').isEnabled(),true);
});

test('工作台选型和设计任务分离，保留用户草稿并报告工程核实进度',async t=>{
  const {page,origin,calls,state}=await studying(t);
  const before=structuredClone(state.work);
  await page.goto(origin+'/?project=trial');
  await page.locator('#request').fill('请保留的设计草稿');
  await page.getByRole('button',{name:'继续选型'}).click();
  await page.locator('#step').getByText(/查阅商品详情及尺寸图/).waitFor();
  assert.match(await page.locator('#studyProgress').innerText(),/工程接口已核实 0/);
  await page.getByRole('button',{name:'暂停采购'}).click();
  await page.locator('#feedback').getByText(/已暂停选型/).waitFor();
  assert.deepEqual(calls[0].slice(-4),['m1','purchase_study','--','a'.repeat(32)]);
  assert.equal(await page.locator('#request').inputValue(),'请保留的设计草稿');
  assert.deepEqual(state.work,before);
});

test('清单显示当前卡片等待进度，保留历史结果，刷新后仍能看到选型中断原因',async t=>{
  const {page,meta,state,url,origin,calls}=await studying(t);
  const pathToState=path.join(meta,'state.json');
  const progress={...state.procurement,status:'running',run_id:'e'.repeat(32),step:'确认搜索按钮'};
  const job={status:'running',pid:process.pid,step:'正在等商品卡片加载，无需手动搜索',progress};
  const save=()=>fs.writeFile(pathToState,JSON.stringify({work:{step:'机械任务'},purchase_job:job}));
  await page.goto(url);
  await page.locator('#studyAll').waitFor();
  await save();
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
  await page.getByText(job.step,{exact:true}).waitFor();
  job.step='已保留当前页，读到后会自动继续';
  await save();
  await page.getByText(job.step,{exact:true}).waitFor();
  state.procurement.status=job.status='blocked';
  state.procurement.step=job.step='轴套 · 商品列表读取超时，未进入初筛。已保留原有清单，可稍后重试。';
  await save();
  await page.locator('#live[data-state=error]').getByText(/商品列表读取超时/).waitFor();
  await page.reload();
  await page.getByText(job.step,{exact:true}).waitFor();
  assert.equal(await page.locator('#studyAll').isEnabled(),true);
  await page.goto(origin+'/?project=trial');
  await page.getByText(job.step,{exact:true}).waitFor();
  assert.equal(calls.length,0);
});

test('命令行启动时采购页可跟进，同一进程结束后不重复发起任务',async t=>{
  const {page,meta,state,url,calls}=await studying(t);
  await page.goto(url);
  await page.locator('#studyAll').waitFor();
  const progress={...state.procurement,status:'running',run_id:'e'.repeat(32),step:'淘宝 · 从外部运行选型'};
  const pathToState=path.join(meta,'state.json');
  await fs.writeFile(pathToState,JSON.stringify({purchase_job:{status:'running',pid:process.pid,step:progress.step,progress}}));
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
  await page.getByText('淘宝 · 从外部运行选型',{exact:true}).waitFor();
  assert.equal(await page.locator('#studyAll').isDisabled(),true);
  await fs.writeFile(pathToState,JSON.stringify({purchase_job:{status:'complete',progress}}));
  state.procurement.status='complete';
  state.procurement.step='外部选型已结束';
  await page.locator('#live[data-state=done]').waitFor();
  assert.equal(await page.locator('#studyAll').isEnabled(),true);
  assert.equal(calls.length,0);
});

async function interrupted(t,options) {
  const result=await fixture(t,options);
  const {sheet,state}=result;
  state.work={status:'blocked',step:'驱动器尚未确定',plan:[]};
  state.status='blocked';
  state.entries=[{role:'assistant',text:'机械草稿保留',purchase_id:sheet.id}];
  state.procurement={pending:1,completed:1,total:2,status:'blocked',step:'搜索页发生变化'};
  sheet.items[0].channels=[{platform:'Taobao',status:'candidates',stale:true,candidates:[
    {title:'已选轴承',stale:true,observed_at:'2026-12-21T01:20:00Z'},
    {title:'未筛选轴承',stale:true,unfiltered:true,observed_at:'2026-12-21T01:21:00Z'}
  ]}];
  sheet.items[1].channels=[{platform:'Taobao',status:'cua_target_changed',candidates:[]}];
  return result;
}

test('采购清单保留过期选型并单独续查，工作台同步更新，未提交的设计文字不变',async t=>{
  const {page,origin,url,calls,reply}=await interrupted(t);
  const bench=await page.context().newPage();
  bench.setDefaultTimeout(6500);
  await bench.goto(origin+'/?project=trial');
  await bench.getByRole('button',{name:'继续设计'}).waitFor();
  await bench.locator('#request').fill('保留这个设计草稿');
  await bench.getByText(/1 项有历史结果，需重新核实/).waitFor();
  await page.goto(url);
  const resume=page.getByRole('button',{name:'继续未完成检索'});
  await resume.waitFor();
  assert.match(await page.locator('#batchTitle').innerText(),/已查 1 \/ 2 项.*1 项有历史结果/);
  await page.locator('#items summary').click();
  assert.match(await page.locator('.candidate').first().innerText(),/此前选中的候选.*2026.*需重新核实/);
  assert.match(await page.locator('.candidate').last().innerText(),/历史搜索结果.*需重新核实/);
  assert.equal(await page.locator('.product').count(),2);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await resume.evaluate(b=>b.click());
  assert.equal(calls.length,0);
  await resume.click();
  await page.getByText(/重新定位搜索框/).waitFor();
  assert.equal(await page.locator('#searchAll').isDisabled(),true);
  assert.equal(await page.locator('.product').first().isDisabled(),true);
  await bench.getByRole('button',{name:'暂停采购'}).waitFor();
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].slice(-4),['m1','purchase_resume','--','a'.repeat(32)]);
  reply.resolve();
  await page.locator('#live[data-state=done]').waitFor();
  await bench.locator('#purchaseLink[href*="id=bbbb"]').waitFor();
  assert.equal(await bench.locator('#request').inputValue(),'保留这个设计草稿');
  assert.equal(await bench.locator('#resumePurchase').isVisible(),false);
  assert.equal(await resume.isVisible(),false);
  assert.equal(await page.locator('#searchAll').isEnabled(),true);
  assert.equal(await page.locator('#pausePurchase').isVisible(),false);
  assert.equal(new URL(page.url()).searchParams.get('id'),'b'.repeat(32));
  assert.equal(calls.length,1);
});

test('工作台继续采购单独发送清单编号，暂停只作用于本次采购，续查入口保留',async t=>{
  const {page,calls,origin,sheet,state}=await interrupted(t);
  const task=structuredClone(state.work);
  await page.goto(origin+'/?project=trial');
  await page.locator('#request').fill('这段不要提交');
  const resume=page.getByRole('button',{name:'继续采购'});
  await resume.evaluate(b=>b.click());
  assert.equal(calls.length,0);
  await resume.click();
  await page.locator('#step').getByText(/重新定位搜索框/).waitFor();
  assert.deepEqual(calls[0].slice(-4),['m1','purchase_resume','--',sheet.id]);
  await page.getByRole('button',{name:'暂停采购'}).click();
  await page.locator('#feedback').getByText(/采购已暂停/).waitFor();
  assert.equal(await page.locator('#request').inputValue(),'这段不要提交');
  assert.equal(await resume.isEnabled(),true);
  assert.equal(calls.length,2);
  assert.ok(calls[1].includes('purchase_pause'));
  assert.ok(calls[1].includes('d'.repeat(32)));
  assert.deepEqual(task,state.work);
});

test('从清单暂停时不重放检索，失败时恢复操作按钮',async t=>{
  const {page,calls,url}=await interrupted(t,{reject:true});
  await page.goto(url);
  await page.locator('#resumePurchase').click();
  await page.getByRole('button',{name:'暂停采购'}).click();
  await page.locator('#live[data-state=error]').waitFor();
  assert.match(await page.locator('#live').innerText(),/清单已更新/);
  assert.equal(await page.locator('#resumePurchase').isEnabled(),true);
  assert.equal(await page.locator('#searchAll').isEnabled(),true);
  assert.equal(await page.locator('#pausePurchase').isVisible(),false);
  assert.equal(calls.length,2);
  assert.ok(calls[1].includes('purchase_pause'));
  assert.ok(calls[1].includes('d'.repeat(32)));
});

test('取消本次检索必须指定采购操作和对应任务，不能取消设计',async t=>{
  const {page,calls,origin}=await interrupted(t);
  await page.goto(origin+'/?project=trial');
  await page.locator('#resumePurchase').click();
  await page.locator('#step').getByText(/重新定位搜索框/).waitFor();
  page.once('dialog',async dlg=>{assert.match(dlg.message(),/设计进度将保留/); await dlg.accept();});
  await page.getByRole('button',{name:'取消本次检索'}).click();
  await page.getByRole('button',{name:'继续采购'}).waitFor();
  assert.equal(calls.length,2);
  assert.deepEqual(calls[1].slice(-4),['m1','purchase_cancel','--','d'.repeat(32)]);
});

test('保留工程比选时显式提示重查价格，旧包装不参与购买决策',async t=>{
  const {page,calls,sheet,url}=await fixture(t);
  sheet.items[0].study={stage:'read',offer_stale:true,platform:'Taobao',verified:true,
    review:{status:'verified',summary:'尺寸符合'},choices:[{title:'测试选择',
      detail:{selected:'内径 3 mm',version:'v1',offer_stale:true},
      review:{status:'verified',package:{source:'旧包装不应展示',variant:'内径 3 mm',evidence_version:'v1',
        piece_unit:'只',pack_unit:'包',pieces_per_pack:200}}}]};
  await page.goto(url);
  await page.getByText(/保留本次工程比选/).first().waitFor({state:'attached'});
  assert.doesNotMatch(await page.locator('#items').textContent(),/旧包装不应展示/);
  assert.equal(calls.length,0);
});

test('候选到期只读更新清单和工作台，展开的选型保留，未访问平台',async t=>{
  const {page,calls,sheet,state,url,origin}=await fixture(t);
  const bench=await page.context().newPage();
  const hit={title:'轴承商品'};
  sheet.items[0].channels=[{platform:'JD',status:'candidates',candidates:[hit]}];
  state.entries=[{role:'assistant',text:'检索记录',purchase_id:sheet.id}];
  sheet.next_expiry=new Date(Date.now()+1700).toISOString();
  await Promise.all([page.goto(url),bench.goto(origin+'/?project=trial')]);
  await page.locator('#items summary').click();
  await bench.getByText(/1 项有候选商品/).waitFor();
  assert.equal(await page.locator('.candidate').isVisible(),true);
  Object.assign(hit,{stale:true,observed_at:'2026-12-20T16:35:00Z'});
  delete sheet.next_expiry;
  await Promise.all([
    page.getByText(/此前选中的候选.*需重新核实/).waitFor(),
    bench.getByText(/1 项有历史结果，需重新核实/).waitFor()
  ]);
  assert.equal(await page.locator('.product').isEnabled(),true);
  assert.equal(await page.locator('#resumePurchase').isVisible(),false);
  assert.equal(calls.length,0);
});

test('整单重查按可见原文提交一次，显示验证进度并切换为新清单', async t=>{
  const {page,calls,sheet,reply,step,url}=await fixture(t);
  await page.goto(url);
  const button=page.locator('#searchAll');
  await button.waitFor();
  await page.getByText('查看整单重查范围').click();
  const message=await page.locator('#request').innerText();
  assert.match(message,/只查.*仅在京东重新检索.*不修改设计/);
  assert.doesNotMatch(message,/Example|9876|淘宝/);
  assert.match(await page.locator('.reference').first().innerText(),/设计参考.*替换前须核对接口/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await button.evaluate(b=>b.click());
  assert.equal(calls.length,0);
  await button.click();
  await page.getByText(step,{exact:true}).waitFor();
  assert.equal(await button.isDisabled(),true);
  assert.equal(await page.locator('.market').first().isDisabled(),true);
  assert.equal(calls.length,1);
  assert.equal(calls[0].at(-1),message);
  assert.equal(calls[0][calls[0].indexOf('--revision')+1],'0');
  assert.match(calls[0][calls[0].indexOf('--request-id')+1],/^[0-9a-f-]{36}$/);
  sheet.id='b'.repeat(32);
  sheet.items[0].channels[0]={platform:'JD',status:'candidates',candidates:[{title:'候选轴承'}]};
  reply.resolve();
  await page.locator('#live[data-state=done]').waitFor();
  assert.equal(new URL(page.url()).searchParams.get('id'),sheet.id);
  assert.match(await page.locator('#batchTitle').innerText(),/1 \/ 2 项物料有候选/);
  assert.equal(await page.locator('#items>li').count(),2);
  assert.equal(await button.isEnabled(),true);
  assert.equal(calls.length,1);
});

test('重查前核对同版清单，过期链接只能跳转至最新清单', async t=>{
  const {page,calls,sheet,url}=await fixture(t);
  sheet.items[0].query='';
  await page.goto(url);
  await page.locator('#searchAll').waitFor();
  assert.equal(await page.locator('#items>li').first().locator('button').count(),0);
  sheet.id='c'.repeat(32);
  await page.locator('#searchAll').click();
  await page.locator('#latest').waitFor();
  assert.equal(await page.locator('#items>li').count(),0);
  assert.equal(calls.length,0);
  await page.locator('#latest').click();
  await page.locator('#searchAll').waitFor();
  assert.equal(new URL(page.url()).searchParams.get('id'),sheet.id);
  assert.equal(calls.length,0);
});

test('没有任务计划时，工作台照常显示当前检索与登录提示', async t=>{
  const {page,origin,step,reply}=await fixture(t);
  await page.goto(origin+'/?project=trial');
  await page.locator('#request').fill('帮我查一份采购清单');
  await page.locator('#send').click();
  await page.getByText(step,{exact:true}).waitFor();
  assert.equal(await page.locator('#progress').isVisible(),false);
  assert.equal(await page.locator('#step').isVisible(),true);
  reply.resolve();
  await page.locator('#job').waitFor({state:'hidden'});
});
