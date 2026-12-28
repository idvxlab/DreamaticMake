'use strict';
// Disposable offline Chromium. All requests, including the origin itself,
// are answered in memory. No running workbench or project is used.
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const {createHash}=require('node:crypto');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{
  paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
}));
const artifacts=process.env.M1_WEIGHT_UI_EVIDENCE==='1' &&
  path.resolve(__dirname,'../.runs/coordination-1223/weight-ui');
const release='b'.repeat(64),prior='a'.repeat(64),project='weight-fixture';
const tests=[
  {id:'size',parts:['paw'],criterion:'检查尺寸'},
  {id:'fit',parts:['paw','horn','body'],criterion:'断电试装，逐个检查定位、止退和拆卸空间。'},
  {id:'unloaded',parts:['servo','ctrl'],criterion:'检查空载舵机'}
];
const baseline={revision:3,channels:[{part:'servo',pin:15,seconds_per_60deg:.674,
  included:[{part:'paw',mass_g:7.12,basis:'试切估算'}],partial_torque_n_mm:1.209,
  missing:[{part:'horn',reason:'净质量待核'}]}]};
const updated={revision:3,channels:[{part:'servo',pin:15,seconds_per_60deg:.674,
  included:[{part:'paw',mass_g:7.48,basis:'操作者实测'},{part:'link',mass_g:2.11,basis:'试切估算'}],
  partial_torque_n_mm:3.2134,missing:[{part:'horn',reason:'总装 STEP 质量分布未能复核'}]}]};
const fact=(revision=2,i=1)=>({revision,release:revision===2?prior:release,fact_id:String(i).padStart(32,'0'),
  operator:'称量员'+i,text:'保留原话 '+i,parts:tests[1].parts,test_id:'fit',outcome:'observed',
  weighing:{part:'paw',mass_g:6+i/100},
  criterion_sha256:createHash('sha256').update(tests[1].criterion).digest('hex')});
let browser,html;
before(async()=>{
  html=await fs.readFile(path.resolve(__dirname,'../tools/m1-workbench.html'),'utf8');
  browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
  if(artifacts)await fs.mkdir(artifacts,{recursive:true});
});
after(async()=>browser?.close());

async function fixture(t,{width=1200,patch={},recalc=updated,rejectFirst=false}={}){
  // The loopback origin enables crypto.subtle. Do not inject a worker shim
  // into the sandboxed preview frame, which intentionally has no origin.
  const context=await browser.newContext({offline:true,viewport:{width,height:900}});
  const page=await context.newPage(),calls=[],errors=[];
  page.setDefaultTimeout(4000);
  page.on('pageerror',e=>errors.push(e.message));
  t.after(async()=>{await context.close();assert.deepEqual(errors,[]);});
  const state={project,title:'摆动装配',revision:3,status:'published',facts:[],
    history:[{revision:2,sha256:prior},{revision:3,sha256:release}],
    parts:[{id:'servo',name:'舵机'},{id:'paw',name:'活动爪'},{id:'horn',name:'舵盘'},{id:'link',name:'连杆'}],
    workshop:{summary:'核对零件及断电试装记录。'},
    systems:{drive_load:baseline,prints:{paw:{material:'PLA',up:'+Z',slice_status:'pass',
      estimates:{filament_g:8.24,duration:'24 分钟'},support_layers:12,extrusion_mass:{object_g:7.12,support_g:1.12}}}},
    weighable_parts:[{part:'paw',name:'活动爪',mass_g:7.12,basis:'试切估算'},
                     {part:'horn',name:'舵盘',mass_g:null,basis:'待称量'}],...patch};
  const origin='http://127.0.0.1:48771';
  await context.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.origin===origin){
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html});
      if(url.pathname==='/candidate')return route.fulfill({contentType:'text/html',body:'local draft'});
      if(url.pathname==='/artifact'){
        const revision=Number(url.searchParams.get('r'));
        switch(url.searchParams.get('name')){
          case 'preview.html':return route.fulfill({contentType:'text/html',body:'local preview'});
          case 'manifest.json':return route.fulfill({json:{hashes:{'workshop.json':release}}});
          case 'workshop.json':return route.fulfill({json:{revision,project,tests}});
        }
      }
      if(url.pathname==='/api'){
        const payload=req.postDataJSON();
        if(payload.action==='status')return route.fulfill({json:state});
        if(payload.action==='projects')return route.fulfill({json:{projects:[project]}});
        if(payload.action==='trial_record'){
          calls.push(payload);
          if(rejectFirst && calls.length===1)return route.fulfill({status:400,json:{message:'本次未保存，请核对读数。'}});
          const rec=payload.record;
          state.facts.push({...fact(rec.revision,state.facts.length+1),weighing:undefined,...rec});
          if(rec.weighing){
            state.measured_drive_load=recalc;
            const part=state.weighable_parts.find(r=>r.part===rec.weighing.part);
            if(part)Object.assign(part,{mass_g:rec.weighing.mass_g,basis:'操作者实测'});
          }
          return route.fulfill({json:{...state,status:'recorded'}});
        }
      }
    }
    errors.push('Unmocked request '+req.url());return route.abort();
  });
  await page.goto(origin+'/?project='+project);
  await page.locator('#versions option[value="3"]').waitFor({state:'attached'});
  await page.locator('[data-tab=making]').click();
  const ledger=page.locator('[data-trial-version]'),summary=page.locator('.drive-review');
  const testId=ledger.getByLabel('试验项目'),outcome=ledger.getByLabel('本次结论');
  const pick=ledger.locator('select[name=weigh_part]'),mass=ledger.locator('input[name=mass_g]');
  const note=ledger.getByLabel('原始观察和实测值'),operator=ledger.getByLabel('操作者或代号');
  const save=ledger.getByRole('button',{name:/保存到/});
  async function fill(){
    await operator.fill('小明');await note.fill('拆除支撑后单称，读数稳定。');
  }
  async function open(){
    await ledger.locator('summary').first().click();
    await testId.selectOption('fit');
  }
  const capture=async name=>{
    if(!artifacts)return;
    await page.locator('#results').screenshot({path:path.join(artifacts,name+'.png')});
  };
  return {page,calls,ledger,summary,testId,outcome,pick,mass,save,open,fill,note,operator,capture};
}

test('按本版单件称重，提交原话与精确读数，优先呈现复算和未计原因',async t=>{
  const {page,ledger,summary,pick,mass,save,fill,calls,capture}=await fixture(t);
  assert.match(await summary.innerText(),/试切估算/);
  assert.match(await page.locator('#results').innerText(),/本体估算 7.12 克，支撑耗材估算 1.12 克/);
  await summary.getByRole('button',{name:'登记单件称重'}).click();
  await pick.waitFor();
  assert.deepEqual(await pick.locator('option').evaluateAll(o=>o.map(e=>e.value)),['','paw','horn']);
  await pick.selectOption('paw');
  assert.equal(await mass.inputValue(),'');
  assert.match(await ledger.innerText(),/去掉支撑，勿称整组/);
  await fill();await mass.fill('7.48');await save.scrollIntoViewIfNeeded();
  await capture('entry');
  await save.click();
  await page.locator('.drive-review[data-measured=true]').waitFor();
  assert.equal(calls.length,1);
  const {id,...payload}=calls[0];
  assert.match(id,/^[\da-f-]{36}$/);
  assert.deepEqual(payload,{action:'trial_record',project,revision:3,record:{revision:3,release,test_id:'fit',
    outcome:'observed',operator:'小明',text:'拆除支撑后单称，读数稳定。',weighing:{part:'paw',mass_g:7.48}}});
  const text=await summary.innerText();
  for(const s of ['r003','按称重复算负载','分项峰值之和约 3.213 N·mm','已计入 · 活动爪','7.48 克 · 操作者实测',
    '2.11 克 · 试切估算','未计入 · 舵盘','总装 STEP 质量分布未能复核','未改变交付文件和试验结论'])assert.ok(text.includes(s),s);
  assert.doesNotMatch(text,/1\.209|7\.12|通过|已验收/);
  assert.equal(await summary.evaluate(e=>e===document.activeElement),true);
  await capture('recalculated');
  if(artifacts)await fs.writeFile(path.join(artifacts,'submitted.json'),JSON.stringify(payload,null,2));
  await summary.getByRole('button').click();
  await pick.selectOption('paw');
  assert.match(await ledger.innerText(),/单件净质量 · paw · 7.48 克/);
  assert.match(await ledger.innerText(),/本版当前依据为操作者实测 · 7.48 克/);
  assert.equal(await mass.inputValue(),'');
});

test('无需称重也能提交观察，试验结论、试验项目或零件切换会清除旧读数',async t=>{
  const {open,ledger,testId,outcome,pick,mass,save,calls,fill}=await fixture(t);
  await open();assert.equal(await mass.count(),0);
  await pick.selectOption('paw');await mass.fill('6.1');
  await pick.selectOption('horn');assert.equal(await mass.inputValue(),'');
  assert.match(await ledger.innerText(),/待称量/);
  await mass.fill('4.5');await pick.selectOption('');assert.equal(await mass.count(),0);
  await pick.selectOption('paw');await mass.fill('7.12');
  for(const result of ['pass','fail']){
    await outcome.selectOption(result);assert.equal(await pick.count(),0);
  }
  await outcome.selectOption('observed');assert.equal(await pick.inputValue(),'');
  await pick.selectOption('paw');await mass.fill('7.12');
  await testId.selectOption('size');assert.equal(await pick.count(),0);
  await testId.selectOption('fit');await fill();await save.click();
  await ledger.locator('form').waitFor({state:'hidden'});
  assert.equal(calls.length,1);assert.equal('weighing' in calls[0].record,false);
});

test('不允许空值或越界，支持小数和两个端点。保存失败保留表单及请求标识',async t=>{
  const {open,ledger,pick,mass,save,fill,calls}=await fixture(t,{rejectFirst:true,recalc:null});
  await open();await fill();await pick.selectOption('paw');
  for(const invalid of ['','-1','0','0.0009','1000000.01']){
    await mass.fill(invalid);assert.equal(await mass.evaluate(e=>e.checkValidity()),false);
    await save.click();assert.equal(calls.length,0);
  }
  for(const valid of ['1000000','7.48931','0.001']){
    await mass.fill(valid);assert.equal(await mass.evaluate(e=>e.checkValidity()),true);
  }
  await save.click();await ledger.getByText('本次未保存，请核对读数。').waitFor();
  assert.equal(await mass.inputValue(),'0.001');
  await save.click();await ledger.getByText('单件净质量 · paw · 0.001 克').waitFor();
  assert.equal(calls.length,2);assert.deepEqual(calls[0],calls[1]);
  assert.equal(calls[0].record.weighing.mass_g,.001);
});

test('历史试验按原版显示，旧版或未发布草稿不能引用当前复算或称重选项',async t=>{
  const candidate={id:'a'.repeat(32),revision:4,title:'草稿',systems:{drive_load:baseline}};
  const facts=[fact(),...Array.from({length:5},(_,i)=>fact(3,i+2))];
  const {page,open,ledger,summary,pick}=await fixture(t,{patch:{facts,measured_drive_load:updated,work:{candidate}}});
  await open();await ledger.getByText(/更早的称重记录/).click();
  assert.match(await ledger.innerText(),/r002 · 称量员1[\s\S]*保留原话 1[\s\S]*6\.01 克/);
  await page.locator('#versions').selectOption('2');
  await page.locator('[data-trial-version="2"]').waitFor();await open();
  assert.equal(await pick.count(),0);assert.equal(await summary.count(),0);
  assert.doesNotMatch(await ledger.innerText(),/r003|称量员2|7\.48/);
  assert.match(await ledger.innerText(),/r002 · 称量员1/);
  await page.locator('#versions').selectOption('0');await page.locator('[data-tab=making]').click();
  assert.equal(await ledger.count(),0);
  assert.match(await summary.innerText(),/草稿.*舵机负载初筛/);
  assert.doesNotMatch(await summary.innerText(),/按称重复算|7\.48|登记单件/);
});

test('无允许列表时保留原试验流程，其他版本的负载复算不覆盖本版',async t=>{
  const {open,pick,summary}=await fixture(t,{patch:{weighable_parts:[],measured_drive_load:{...updated,revision:2}}});
  await open();assert.equal(await pick.count(),0);
  assert.match(await summary.innerText(),/1\.209/);
  assert.doesNotMatch(await summary.innerText(),/按称重复算|7\.48|登记单件/);
});

test('已称量但未能核对质量分布时，不宣称该件已计入负载',async t=>{
  const {page,open,fill,pick,mass,save,summary}=await fixture(t);
  await open();await fill();await pick.selectOption('horn');await mass.fill('1.52');await save.click();
  await page.locator('.drive-review[data-measured=true]').waitFor();
  assert.match(await page.locator('#feedback').textContent(),/已保存 r003.*尚未计入负载/);
  assert.match(await summary.innerText(),/未计入 · 舵盘.*质量分布未能复核/);
});

test('沿用旧版打印件称量时显示原版号，快捷入口不清除未提交的观察',async t=>{
  const {open,summary,ledger,testId,note,pick,page}=await fixture(t,{patch:{
    facts:[{...fact(),release:'c'.repeat(64)}],
    measured_drive_load:{...updated,channels:[{...updated.channels[0],included:[
      {part:'paw',mass_g:7.48156,measured_revision:2,basis:'操作者实测'},
      {part:'link',mass_g:2.11234567,basis:'试切本体挤出量估算'}]}]}}});
  assert.match(await summary.innerText(),/7\.48156 克 · 操作者实测 · r002 称量，重印后请复称/);
  assert.match(await summary.innerText(),/2\.112 克 · 试切本体挤出量估算/);
  await open();assert.doesNotMatch(await ledger.innerText(),/称量员1/);
  await testId.selectOption('size');await note.fill('尺寸原话');
  await summary.getByRole('button').click();
  assert.equal(await note.inputValue(),'尺寸原话');
  assert.equal(await testId.inputValue(),'size');assert.equal(await pick.count(),0);
  assert.match(await page.locator('#feedback').innerText(),/已保留正在填写的内容/);
  await note.fill('');await summary.getByRole('button').click();
  assert.equal(await testId.inputValue(),'fit');assert.equal(await pick.inputValue(),'');
});

test('窄屏长名称与分项来源能换行，未核验的通道不显示通过',async t=>{
  const wide='加长安装件'.repeat(15);
  const unreal={channels:[...updated.channels,{part:'other',scope:'缺少同版运动记录，待复核。',included:[],missing:[]}]};
  const {open,pick,ledger,summary,page,capture}=await fixture(t,{width:390,patch:{measured_drive_load:unreal,
    weighable_parts:[{part:'paw',name:wide,basis:'待称量',mass_g:null}]}});
  await open();await pick.selectOption('paw');
  assert.match(await summary.innerText(),/缺少同版运动记录，待复核/);
  assert.doesNotMatch(await summary.innerText(),/通过|已验收/);
  for(const target of [ledger,summary,page.locator('#results')])
    assert.equal(await target.evaluate(e=>e.scrollWidth<=e.clientWidth+1),true);
  await summary.scrollIntoViewIfNeeded();await capture('mobile');
});
