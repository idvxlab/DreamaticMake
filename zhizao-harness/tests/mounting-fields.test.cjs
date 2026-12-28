'use strict';
// Run the full workbench in disposable Chromium contexts. Every URL is
// intercepted while offline. There is no project directory or live server.
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{
  paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
}));
const release='b'.repeat(64);
const source='操作者实测 · 工作台录入';
const shaft=(peer,mm,axis='y')=>({key:'shaft_diameter',peers:[peer],mm,axis,locatable:true,ambiguous:true});
const reading=(peer,mm,axis='y')=>({key:'shaft_diameter',peer,axis,mm});
const two=()=>[shaft('case',11.8),shaft('hub',4.8)];
const pin=facts=>({name:'驱动件',source,binding:'old-binding',facts});
let browser,html;
before(async()=>{
  html=await fs.readFile(path.resolve(__dirname,'../tools/m1-workbench.html'),'utf8');
  browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
});
after(async()=>{await browser?.close();});

async function open(t,{features=two(),old,more=[],width=390}={}){
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width,height:820}});
  const page=await context.newPage(),errors=[],calls=[];
  page.setDefaultTimeout(3500);
  page.on('pageerror',error=>errors.push(error.message));
  t.after(async()=>{await context.close();assert.deepEqual(errors,[]);});
  const project='fixture';
  const slots=[{part:'drive',fit_references:features},...more].map(s=>({
    size:[12,30,31],mount:'case',access:'按装配图核对',...s
  }));
  const state={project,status:'published',revision:22,history:[{revision:22,sha256:release}],
    parts:[{id:'drive',name:'驱动件'},{id:'case',name:'支撑壳'},{id:'hub',name:'轮毂'}],
    integration:{slots},bindings:old?{drive:old}:{}};
  const origin='http://workbench.invalid';
  await context.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.origin===origin){
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
      if(url.pathname==='/artifact')return route.fulfill({contentType:'text/html',body:'local preview'});
      if(url.pathname==='/api'){
        const data=req.postDataJSON();
        if(data.action==='status')return route.fulfill({json:state});
        if(data.action==='projects')return route.fulfill({json:{projects:[project]}});
        if(data.action==='measure'){
          calls.push(data);
          const {part,readings,locations}=data.record;
          const facts=Object.fromEntries(Object.entries(readings).map(([key,val])=>[key+'_mm',Number(val)]));
          if(locations)facts.mounting_locations=locations.map(({value,...row})=>({...row,mm:Number(value)}));
          state.bindings[part]={...pin(facts),binding:'next-binding'};
          return route.fulfill({json:{status:'bound',pins:state.bindings}});
        }
      }
    }
    errors.push('Unexpected offline request '+req.url());
    return route.abort();
  });
  await page.goto(origin+'/?project='+project);
  await page.locator('#versions option[value="22"]').waitFor({state:'attached'});
  await page.locator('[data-tab=making]').click();
  const box=page.locator('.measured-part');
  await box.locator('summary').click();
  const save=box.getByRole('button',{name:'保存实测值，准备复核'});
  const detail=async()=>{
    await box.getByLabel('操作者或代号').fill('试装者');
    await box.getByLabel('实物版本与测量位置').fill('件 A，测量两段配合处');
  };
  const send=async()=>{
    await detail();
    await save.click();
    await box.locator('form').waitFor({state:'hidden'});
    return calls.at(-1);
  };
  return {page,box,calls,save,send,detail,select:box.locator('select'),
    shaft:box.locator('input[name=shaft_diameter]'),points:box.locator('.measure-locations input')};
}

test('分段位置按本版对件和世界轴提交，只填分段也可保存，绝不从模型预填',async t=>{
  const {page,box,shaft,points,send,calls}=await open(t);
  assert.equal(await shaft.isVisible(),false);
  assert.equal(await points.count(),2);
  assert.match(await box.locator('.fit-reference').innerText(),/11\.8 mm.*支撑壳[\s\S]*4\.8 mm.*轮毂/);
  assert.deepEqual(await points.evaluateAll(els=>els.map(e=>[e.value,e.placeholder])),[['','未测留空'],['','未测留空']]);
  assert.equal(await box.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  await box.getByLabel(/支撑壳.*Y 轴/).fill('11.75');
  await box.getByLabel(/轮毂.*Y 轴/).fill('4.80');
  const sent=await send();
  assert.equal(calls.length,1);
  assert.deepEqual(sent,{action:'measure',project:'fixture',revision:22,record:{
    part:'drive',operator:'试装者',release,previous:'',text:'件 A，测量两段配合处',readings:{},
    locations:[{key:'shaft_diameter',peer:'case',axis:'y',value:'11.75'},
               {key:'shaft_diameter',peer:'hub',axis:'y',value:'4.80'}]}});
  assert.match(await page.locator('#request').inputValue(),/复核安装位置/);
  await box.locator('summary').click();
  assert.deepEqual(await points.evaluateAll(els=>els.map(e=>[e.value,e.required])),[['',true],['',true]]);
});

test('上次读数按位置匹配，与展示顺序无关，每处必须复填',async t=>{
  const old=pin({height_mm:9.8,mounting_locations:[reading('hub',4.76),reading('case',11.7)]});
  const {box,points,send,calls,save,detail}=await open(t,{old});
  await detail();
  assert.deepEqual(await points.evaluateAll(els=>els.map(e=>[e.value,e.placeholder,e.required])),
    [['','上次 11.7，请复填',true],['','上次 4.76，请复填',true]]);
  await box.locator('[name=height]').fill('9.870');
  await points.first().fill('11.71');
  await save.click();
  assert.equal(await points.last().evaluate(el=>el.validity.valueMissing),true);
  assert.equal(calls.length,0);
  await points.last().fill('4.790');
  const {record}=await send();
  assert.deepEqual(record.readings,{height:'9.870'});
  assert.equal(record.previous,old.binding);
  assert.equal(record.locations[1].value,'4.790');
});

test('只有一处已测时，其余位置留空。共用配合面使用第一个对件，轴向不同可分别定位',async t=>{
  const features=[{...shaft('case',8,'x'),peers:['case','hub']},shaft('case',10,'z')];
  const {box,points,send}=await open(t,{features,width:1050});
  assert.equal(await points.count(),2);
  await box.getByLabel(/支撑壳.*轮毂.*X 轴/).fill('8.05');
  await box.locator('[name=pitch]').fill('28.00');
  const {record}=await send();
  assert.deepEqual(record.locations,[{key:'shaft_diameter',peer:'case',axis:'x',value:'8.05'}]);
  assert.deepEqual(record.readings,{pitch:'28.00'});
});

test('已有未分段读数时只沿用原字段，提示核对原位置并保留原读数精度',async t=>{
  const {box,shaft,points,send}=await open(t,{old:pin({shaft_diameter_mm:4.7})});
  assert.equal(await points.count(),0);
  assert.equal(await shaft.isVisible(),true);
  assert.equal(await shaft.inputValue(),'');
  assert.equal(await shaft.evaluate(el=>el.required),true);
  assert.match(await box.innerText(),/核对原测量位置/);
  await shaft.fill('4.710');
  const {record}=await send();
  assert.deepEqual(record.readings,{shaft_diameter:'4.710'});
  assert.equal('locations' in record,false);
});

test('切换零件清空分段读数。定位证据不全、重名或轴向无效时不猜对应关系',async t=>{
  const more=[{part:'single',fit_references:[shaft('case',7)]},
    ...[{axis:'q'},{peers:[]},{locatable:false},{peers:['case']}].map((change,n)=>({
      part:'other'+n,fit_references:[shaft('case',9),{...shaft('hub',7),...change}]}))];
  const {box,shaft:scalar,points,select,send}=await open(t,{more});
  await points.first().fill('9.77');
  for(const slot of more){
    await select.selectOption(slot.part);
    assert.equal(await points.count(),0);
    assert.equal(await scalar.isVisible(),true);
    assert.equal(await scalar.inputValue(),'');
  }
  await select.selectOption('drive');
  assert.equal(await points.first().inputValue(),'');
  await box.locator('[name=length]').fill('21');
  const {record}=await send();
  assert.deepEqual(record.readings,{length:'21'});
  assert.equal('locations' in record,false);
});

test('旧读数无法唯一对应时阻止覆盖，切换零件不会解锁原记录',async t=>{
  const old=pin({mounting_locations:[reading('hub',4.7,'z')]});
  const {box,select,save,detail,calls}=await open(t,{old,more:[{part:'other'}]});
  assert.equal(await save.isDisabled(),true);
  assert.match(await box.innerText(),/上次登记的测量位置无法与本版逐一对应/);
  await select.selectOption('other');
  assert.equal(await save.isEnabled(),true);
  await select.selectOption('drive');
  assert.equal(await save.isDisabled(),true);
  await detail();
  await box.locator('[name=length]').fill('12.58');
  await box.locator('form').evaluate(el=>el.requestSubmit());
  assert.deepEqual(calls,[]);
});
