'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { once } = require('node:events');
const { createHash, randomUUID } = require('node:crypto');
const { createWorkbench } = require('../tools/m1-workbench.cjs');

async function withServer(t, invoke, launchMarket = async () => assert.fail('unexpected Chrome launch'),projectsDir,
                          launchVisual=async()=>assert.fail('unexpected visual launch')) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'm1-ui-'));
  const server = await createWorkbench({ root, invoke, launchMarket, projectsDir, launchVisual });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(async () => {
    await new Promise(done => server.close(done));
    assert.equal(path.dirname(root), os.tmpdir());
    await fs.rm(root, { recursive: true, force: true });
  });
  const origin = 'http://127.0.0.1:' + server.address().port;
  const html = await (await fetch(origin)).text();
  const token = html.match(/<script nonce="([^"]+)"/)[1];
  const post = (args, override={}) => fetch(origin + '/api', {method:'POST',
    headers:{'content-type':'application/json',origin,'X-M1-Token':token,...override},
    body:JSON.stringify({project:'trial', ...args})});
  return {root, post, origin, token, server};
}

test('采购核对单只从当前清单生成，校验同源、参数、候选、时效和下载时发生的变更',async t=>{
  const id='b'.repeat(32), v='c'.repeat(64), draft='d'.repeat(32);
  const check={project:'trial',revision:1,sheet:id,version:v,scope:'order',candidate:'',expires_at:'',
    title:'测试<装置>',summary:'共 1 项',rows:[{line:1,name:'舵机',quantity:'1个',status:'unsearched'}]};
  const state={revision:1,_generation:1,active:'releases/one'};
  const view={status:'waiting',project:'trial',revision:1,active:state.active,purchase:{revision:1,id,items:[{}]},
    purchase_check:check,trial:{available:true,revision:1}};
  let calls=0, hook;
  const {origin,root,post}=await withServer(t,async argv=>{
    assert.deepEqual(argv,['--project','.runs/m1/trial','m1','status']);
    calls++;
    if (hook) await hook();
    return structuredClone(view);
  });
  const folder=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(folder,{recursive:true});
  const save=()=>fs.writeFile(path.join(folder,'state.json'),JSON.stringify(state));
  await save();
  const address=origin+'/purchase-check?p=trial&r=1&id='+id+'&v='+v;
  for(const url of [address+'&id='+id,address+'&path=other',address.replace('r=1','r=01'),address.slice(0,-1)])
    assert.equal((await fetch(url)).status,400);
  assert.equal((await fetch(address,{headers:{origin:'https://example.org'}})).status,403);
  assert.equal(calls,0);
  const response=await fetch(address);
  assert.equal(response.status,200);
  assert.match(response.headers.get('content-disposition'),/^attachment; filename="trial-r001-order-purchase-/);
  assert.match(response.headers.get('content-security-policy'),/default-src 'none'/);
  assert.match(await response.text(),/测试&lt;装置&gt;/);
  assert.equal(calls,2);
  const info=(await (await post({action:'status'})).json()).purchase_check;
  assert.equal(info.version,v);
  assert.equal(info.rows,undefined);
  const stale=async()=>assert.equal((await fetch(address)).status,409);
  check.expires_at='2024-01-01T00:00:00Z';
  await stale();
  check.expires_at='';
  check.scope='release';
  assert.equal((await fetch(address)).status,200);
  view.trial.available=false;
  await stale();
  check.scope='candidate';
  check.candidate=draft;
  await stale();
  state.work={revision:1,status:'waiting',ready:{id:draft}};
  await save();
  view.work={candidate:{revision:2,previous:false,id:draft,trial:{available:true}}};
  assert.match((await fetch(address)).headers.get('content-disposition'),/r002-candidate/);
  view.work.candidate.previous=true;
  await stale();
  view.work.candidate.previous=false;
  let count=0;
  hook=()=>{if (++count===2) check.version='e'.repeat(64);};
  await stale();
  check.version=v;
  hook=async()=>{state._generation++;await save();};
  await stale();
});

test('尺寸实测保留当前独立项目、版号和原始精度，拒绝调用方改写项目路径',async t=>{
  const calls=[];
  const {post,root}=await withServer(t,async argv=>{
    calls.push(argv);return {status:'bound',revision:3};
  },undefined,'.runs/qa/measurements');
  await fs.mkdir(path.join(root,'.runs/qa/measurements/trial'),{recursive:true});
  const record={part:'drive',release:'b'.repeat(64),previous:'',readings:{pitch:'29.000'},
    operator:'试验者',text:'第一组\n两处中心'};
  const body={action:'measure',revision:3,record};
  assert.equal((await post(body)).status,200);
  for(const extra of [{revision:0},{projectsDir:'.runs/m1'},{record:null},{record:[]},{record:{text:'x'.repeat(3100)}}])
    assert.equal((await post({...body,...extra})).status,400);
  assert.deepEqual(calls,[['--project','.runs/qa/measurements/trial','--revision','3','interface','measure','--',JSON.stringify(record)]]);
});

test('offline bill accepts one explicit domestic channel only for whole-order study',async t=>{
  const calls=[];
  const {post,root}=await withServer(t,async argv=>{
    calls.push(argv);return {status:'answer',revision:3};
  });
  await fs.mkdir(path.join(root,'.runs/m1/trial'),{recursive:true});
  const id='a'.repeat(32), body={action:'purchase_study',revision:3,id,platform:'Taobao'};
  for(const extra of [{revision:0},{item:0},{platform:'Amazon'},{platform:'taobao'},{action:'purchase_resume'},
                     {url:'https://example.org/'},{query:'board'},{id:id+':JD'}])
    assert.equal((await post({...body,...extra})).status,400);
  for(const platform of ['Taobao','JD']){
    assert.equal((await post({...body,platform})).status,200);
    assert.deepEqual(calls.at(-1).slice(-4),['m1','purchase_study','--',id+':'+platform]);
  }
  assert.equal(calls.length,2);
});

test('换站接口绑定清单、版本和目标平台，拒绝外部入口和运行中的项目',async t=>{
  const calls=[];
  const {post,root}=await withServer(t,async argv=>{
    calls.push(argv);
    return argv.at(-1).startsWith('b') ? {status:'stale_order',message:'原单已归档'} : {status:'answer',revision:0};
  });
  const dir=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(dir,{recursive:true});
  const body={action:'purchase_switch',revision:0,id:'a'.repeat(32),platform:'JD'};
  for (const extra of [{platform:undefined},{platform:'Amazon'},{platform:'jd'},{platform:['JD']},
      {revision:-1},{revision:'0'},{id:body.id+'@0:JD'},{item:100},{item:-1},{item:'1'},{item:null},
      {url:'https://item.jd.com/32.html'},{query:'轴承'},{candidate:0},{requestId:'other'},
      {action:'purchase_study',item:0},{action:'purchase_resume'}])
    assert.equal((await post({...body,...extra})).status,400,JSON.stringify(extra));
  const state=path.join(dir,'state.json');
  for (const key of ['purchase_job','work']){
    await fs.writeFile(state,JSON.stringify({[key]:{status:'running',pid:process.pid}}));
    assert.equal((await post(body)).status,409);
  }
  assert.equal(calls.length,0);
  await fs.writeFile(state,'{}');
  assert.equal((await post({...body,id:'b'.repeat(32)})).status,409);
  assert.equal((await post({...body,item:0})).status,200);
  assert.equal((await post({...body,platform:'Taobao',revision:2})).status,200);
  assert.deepEqual(calls.map(c=>c.slice(-4)),['b'.repeat(32)+':JD',body.id+'@0:JD',body.id+':Taobao']
    .map(arg=>['m1','purchase_switch','--',arg]));
  assert.equal(new Set(calls.map(c=>c[c.indexOf('--request-id')+1])).size,3);
});

test('trial observations retain the release, test and original wording in a startup-selected project tree',async t=>{
  const calls=[];
  const {post,root,origin}=await withServer(t,async argv=>{
    calls.push(argv);return {status:'recorded',revision:2};
  },undefined,'.runs/qa/example');
  await fs.mkdir(path.join(root,'.runs/qa/example/trial'),{recursive:true});
  await fs.mkdir(path.join(root,'.runs/m1/unrelated'),{recursive:true});
  assert.deepEqual((await (await post({action:'projects'})).json()).projects,['trial']);
  assert.match(await (await fetch(origin)).text(),/独立项目 · example/);
  const record={revision:1,release:'3'.repeat(64),test_id:'sample/01',outcome:'fail',
    operator:'测试',text:'  保留原话\n有裂纹  '};
  const id=randomUUID(),body={action:'trial_record',revision:2,record,id};
  assert.equal((await post(body)).status,200);
  assert.deepEqual(calls,[['--project','.runs/qa/example/trial','--revision','2','--request-id',id,'m1',
    'trial_record','--',JSON.stringify(record)]]);
  for(const extra of [{projectsDir:'.runs/m1'},{record:null},{id:'bad'},{record:{text:'x'.repeat(7000)}}]){
    assert.equal((await post({...body,...extra})).status,400);
  }
  assert.equal(calls.length,1);
  const apply={action:'calibrate',revision:2,id:randomUUID(),fact_id:'f'.repeat(32)};
  for (const fields of [{revision:0},{fact_id:'invalid'},{low_us:1200},{record}])
    assert.equal((await post({...apply,...fields})).status,400);
  assert.equal((await post(apply)).status,200);
  assert.deepEqual(calls.at(-1),['--project','.runs/qa/example/trial','--revision','2','--request-id',apply.id,
    'm1','calibrate','--',apply.fact_id]);
  for(const projectsDir of ['.runs/m1/../qa','C:/private','.runs/aux','../../outside','.runs/qa/']){
    await assert.rejects(createWorkbench({root,projectsDir}),/项目目录/);
  }
});

test('local file guides users to the server, Enter and Send submit once and keep drafts after restart', async t => {
  const { chromium } = require(require.resolve('playwright', {
    paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')]
  }));
  const browser = await chromium.launch({channel:'chrome', headless:true});
  t.after(() => browser.close());
  const page = await browser.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const file = pathToFileURL(path.resolve(__dirname,'../tools/m1-workbench.html'));
  file.searchParams.set('project','trial');
  await page.goto(file.href);
  assert.equal(await page.locator('#request').count(),0);
  assert.equal(await page.locator('#launch a').getAttribute('href'),'http://127.0.0.1:56287/?project=trial');

  const messages = [];
  const invoke = async args => {
    if (args.includes('ask')) messages.push(args.at(-1));
    return {status:'waiting', revision:0, work:{status:'waiting'},
      entries:messages.map(text => ({role:'user',text}))};
  };
  const {server, root, origin} = await withServer(t,invoke);
  await page.goto(origin);
  const box = page.locator('#request');
  await box.fill('表盘直径 100 mm');
  await box.dispatchEvent('keydown',{key:'Enter',isComposing:true});
  await box.press('Shift+Enter');
  await box.pressSequentially('12');
  assert.equal(await box.inputValue(),'表盘直径 100 mm\n12');
  await box.press('Enter');
  await page.getByText('待确认',{exact:true}).waitFor();
  assert.deepEqual(messages,['表盘直径 100 mm\n12']);

  await new Promise(resolve => server.close(resolve));
  const replacement = await createWorkbench({root,invoke});
  replacement.listen(Number(new URL(origin).port),'127.0.0.1');
  await once(replacement,'listening');
  t.after(() => new Promise(resolve => replacement.close(resolve)));
  await box.fill('只要两根指针');
  await page.locator('#send').click();
  await page.getByText('连接中断',{exact:true}).waitFor();
  assert.equal(await box.inputValue(),'只要两根指针');
  assert.equal(await page.locator('.turn.user').count(),1);
  await page.locator('#reconnect').click();
  await page.getByText('待确认',{exact:true}).waitFor();
  assert.equal(messages.length,1);
  assert.equal(await box.inputValue(),'只要两根指针');
  await page.locator('#send').click();
  await page.getByText('待确认',{exact:true}).waitFor();
  assert.deepEqual(messages,['表盘直径 100 mm\n12','只要两根指针']);
  assert.deepEqual(errors,[]);
});

test('采购答复只链接本机清单，厂商网址只在技术资料中可点',async t=>{
  const {chromium}=require(require.resolve('playwright',{
    paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
  }));
  const id='a'.repeat(32);
  const spec='https://spec.example.org/detail/23';
  const text='[配件]('+spec+') [未知商铺](https://shop.example.org/some-item)';
  const state={project:'trial',status:'answer',revision:0,history:[],
    entries:[{role:'assistant',text,procurement:true,purchase_id:id}],
    interfaces:{unit:{name:'配件',url:spec}},
    purchase:{id,revision:0,items:[{name:'配件',quantity:'1 件',query:'小轴套',
      channels:[{platform:'JD',status:'site_challenge',candidates:[]}]}]}};
  const {origin}=await withServer(t,async()=>state);
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:390,height:830}});
  page.setDefaultTimeout(6000);
  await page.goto(origin+'/?project=trial');
  const link=page.locator('#chat .order-card a');
  await link.waitFor();
  const purchasePath='/purchase?project=trial&r=0&id='+id;
  assert.equal(await link.getAttribute('href'),purchasePath);
  assert.equal(await page.locator('#purchaseLink').getAttribute('href'),purchasePath);
  assert.equal(await page.locator('#chat a').count(),1);
  assert.match(await link.innerText(),/京东采购清单/);
  await page.locator('[data-tab="resources"]').click();
  assert.equal(await page.locator('.source-link').getAttribute('href'),spec);
});

test('research shows read-only leads, distinguishes site gates and never opens external pages', async t => {
  const {chromium} = require(require.resolve('playwright', {
    paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
  }));
  const browser = await chromium.launch({channel:'chrome',headless:true});
  t.after(() => browser.close());
  const page = await browser.newPage({viewport:{width:375,height:820}});
  page.setDefaultTimeout(5000);
  await page.addInitScript(() => {
    Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{window.copied=value;}}});
  });
  const product='https://item.jd.com/12345678.html';
  const tools=[
    {name:'research_cache',status:'no_match',query:'机械部件'},
    {name:'web_search',status:'unavailable',reason:'timeout',query:'precision slider'},
    {name:'market_read',status:'blocked',platform:'Taobao',reason:'sign_in_requested'},
    {name:'market_search',status:'site_challenge',platform:'JD'},
    {name:'web_read',status:'ok',url:'https://docs.example.com/measure.pdf',cached:true},
    {name:'market_search',status:'ok',platform:'JD',query:'不锈钢微型滑轨',elapsed_s:1.2,leads:[
      {title:'<img src=x onerror=alert(1)>',url:product},
      ...['javascript:alert(1)','https://127.0.0.1/a','https://user:pwd@shop.example.com',
        'https://example.com/?token=secret','https://private.local','http://example.com']
        .map(url=>({title:'不应展示',url}))]}
  ];
  const {origin}=await withServer(t,async()=>({revision:0,status:'answer',research:{tools}}));
  const external=[];
  page.on('request',req=>{if(!req.url().startsWith(origin+'/'))external.push(req.url());});
  await page.goto(origin);
  await page.getByText('已答复',{exact:true}).waitFor();
  await page.locator('[data-tab=resources]').click();
  const results=page.locator('#results'), newest=results.locator('.lookup').first();
  assert.equal(await results.locator('.lookup').count(),6);
  assert.match(await newest.innerText(),/京东 · 商品搜索 · 不锈钢微型滑轨[\s\S]+1 条来源线索 · 规格待核实/);
  const text=await results.innerText();
  for (const word of ['来自缓存','需完成站点验证','需登录','未找到匹配项','读取超时'])assert.ok(text.includes(word),text);
  await newest.locator('summary').click();
  assert.equal(await newest.locator('bdi').textContent(),'<img src=x onerror=alert(1)>');
  assert.equal(await results.locator('a,img').count(),0);
  assert.doesNotMatch(await results.textContent(),/不应展示|secret/);
  await newest.getByRole('button',{name:'复制链接'}).click();
  await newest.getByText('已复制').waitFor();
  assert.equal(await page.evaluate(()=>window.copied),product);
  assert.ok(await results.evaluate(panel=>panel.scrollWidth<=panel.clientWidth));
  assert.deepEqual(external,[]);
});

test('workbench checks origin and project names, keeps natural language in one argument', async t => {
  const calls = [];
  const {post} = await withServer(t, async argv => { calls.push(argv); return {status:'answer'}; });
  const action = 'ask', id = randomUUID(), revision = 3, message = '--revision 7 & 输出 "孔位"\n第二行';
  for (const project of ['../outside','test/other','CON','trial.','aux','..']) {
    assert.equal((await post({action,project,message,id,revision})).status,400);
  }
  assert.equal((await post({action,message,id,revision},{origin:'http://foreign.invalid'})).status,403);
  assert.equal((await post({action,message,id,revision},{'X-M1-Token':'invalid'})).status,403);
  assert.equal((await post({action,message,id,revision})).status,200);
  assert.deepEqual(calls,[['--project','.runs/m1/trial','--revision','3','--request-id',id,'m1','ask','--',message]]);
});

test('manual marketplace help opens only the exact recorded search or product, never from the model', async t => {
  const { chromium } = require(require.resolve('playwright', {
    paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')]
  }));
  const blocked = {id:'a'.repeat(32),name:'market_search',project:'trial',revision:0,status:'blocked',
    reason:'site_challenge',platform:'JD',query:'薄型齿轮 + 支架',observed_at:'2026-01-05T12:45:10Z'};
  const details = {...blocked,id:'b'.repeat(32),name:'market_read',reason:'sign_in_requested',
    query:undefined,platform:'Taobao',url:'https://detail.tmall.com/item.htm?id=654321'};
  const records = [blocked,details,{...blocked,id:'c'.repeat(32),platform:'Amazon'},
    {...blocked,id:'d'.repeat(32),reason:'project_profile_in_use'}, {...blocked,id:'e'.repeat(32),observed_at:undefined}];
  const launches=[];
  const {root,origin,post} = await withServer(t,async args=>{
    assert.deepEqual(args,['--project','.runs/m1/trial','m1','status']);
    return {revision:0,status:'blocked',research:{tools:records}};
  }, async target=>launches.push(target));
  const folder=path.join(root,'.runs','m1','trial','.m1');
  await fs.mkdir(path.join(folder,'operations'),{recursive:true});
  const save = async trace => {
    const {platform,query,url,name:tool,status,reason}=trace;
    const result={tool,status,reason,request:{platform,query,url}};
    await fs.writeFile(path.join(folder,'operations',trace.id+'.json'),JSON.stringify({trace,result}));
  };
  const state=()=>fs.writeFile(path.join(folder,'state.json'),
    JSON.stringify({revision:0,work:{status:'blocked',tool_history:[blocked]},last_run:{tools:records.slice(1)}}));
  await state();
  await Promise.all(records.map(save));
  const args={action:'market_assist',id:blocked.id,revision:0};
  for (const override of [{origin:'https://foreign.invalid'},{'X-M1-Token':'bad'}])
    assert.equal((await post(args,override)).status,403);
  for (const extra of [{revision:1},{id:'f'.repeat(32)},{id:'../../escape'},{url:details.url},
    {project:'../other'},{project:'other'},{id:records[2].id},{id:records[3].id}])
    assert.equal((await post({...args,...extra})).ok,false);
  await save({...blocked,query:'replaced'});
  assert.equal((await post(args)).status,409);
  await save(blocked);
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:375,height:820}});
  page.setDefaultTimeout(5000);
  await page.goto(origin);
  await page.locator('[data-tab=resources]').click();
  const buttons=page.getByRole('button',{name:'用专用浏览器打开'});
  await buttons.first().waitFor();
  assert.equal(await buttons.count(),2);
  await buttons.last().evaluate(b=>b.click());
  assert.deepEqual(launches,[]);
  await buttons.last().click();
  await page.getByText(/已请求打开/).waitFor();
  assert.deepEqual(launches,['https://search.jd.com/Search?keyword='+encodeURIComponent(blocked.query)]);
  assert.equal((await post({...args,id:details.id})).status,200);
  assert.equal(launches[1],details.url);
  for(const url of ['https://detail.tmall.com/item.htm?id=42&token=private','https://item.jd.com/45.html',
    'https://detail.tmall.com.evil.test/item.htm?id=3','file:///C:/test']) {
    details.url=url;
    await state();await save(details);
    assert.equal((await post({...args,id:details.id})).status,409);
  }
  assert.equal(launches.length,2);
});

test('选型接口只允许同版清单 ID 和有效索引，原样拒绝旧清单，不接收外部目标',async t=>{
  const calls=[];
  const {post}=await withServer(t,async args=>{
    calls.push(args);
    return {status:'stale_order',message:'清单已更新'};
  });
  const data={action:'purchase_study',revision:0,id:'a'.repeat(32)};
  for (const extra of [{revision:-1},{id:data.id+'@0'},{item:'1'},{item:-1},{item:0.5},{item:null},{item:100},
     {item:0,platform:'JD'},{candidate:0},{url:'https://item.jd.com/32.html'},{message:'ignored'},{action:'purchase_resume',item:0}])
    assert.equal((await post({...data,...extra})).status,400);
  assert.equal(calls.length,0);
  assert.equal((await post({...data,item:0})).status,409);
  assert.deepEqual(calls[0].slice(-4),['m1','purchase_study','--',data.id+'@0']);
});

test('离线发布单只准备同版的京东工作单，另行绑定视觉长连接，全程不用旧检索',async t=>{
  const old='d'.repeat(32),live='e'.repeat(32), revision=2;
  const incoming={project:'trial',revision,status:'published',study_channels:['JD'],purchase:{id:old,revision,
    items:['控制板','线材'].map((name,i)=>({name,part:i?'':'board',quantity:'1',query:name,channels:[{platform:'JD'}]}))}};
  const source={_generation:4,revision,active:'deliveries/r002',purchase:{revision,offline:true,
    platforms:['JD'],batch:'origin',items:incoming.purchase.items.map(({part,name})=>({name,part}))}};
  const cmd={action:'purchase_visual_online',id:old,revision},calls=[],batches=[];
  let view,saved,dir,mutate,save,waiting;
  const {root,post}=await withServer(t,async args=>{
    if (args.at(-1)==='status') return structuredClone(view);
    assert.deepEqual(args.slice(0,5),['--project','.runs/m1/trial','--revision','2','--request-id']);
    assert.match(args[5],/^[a-f0-9-]{36}$/);
    assert.deepEqual(args.slice(6),['m1','purchase_visual_online','--',old]);
    calls.push(args);
    if (waiting) { waiting.enter.resolve(); await waiting.finish.promise; }
    view={...view,status:'prepared',study_channels:[],purchase:{...view.purchase,id:live}};
    saved.purchase={...saved.purchase,offline:false,batch:'working',offline_origin:{
      sheet:old,platform:'JD',batch:'origin',live_batch:'working',mode:'visual',revision}};
    saved._generation++;
    mutate?.(saved,view);
    await save();
    return structuredClone(view);
  },undefined,undefined,async job=>{batches.push(job);return null;});
  dir=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(dir,{recursive:true});
  save=()=>fs.writeFile(path.join(dir,'state.json'),JSON.stringify(saved));
  const reset=async()=>{saved=structuredClone(source);view=structuredClone(incoming);mutate=null;await save();};
  await reset();
  const status=async()=> (await post({action:'status'})).json();
  const original=await status();
  assert.equal(original.online_visual_controls,true);
  assert.deepEqual(original.visual_online_rows,[0,1]);
  assert.equal(original.visual_review_rows,undefined);
  for(const extra of [{revision:0},{item:1},{platform:'JD'},{url:'https://www.jd.com/'},{query:'注入'},{indices:[1]}])
    assert.equal((await post({...cmd,...extra})).status,400);
  for(const extra of [{id:live},{revision:1},{action:'purchase_visual_batch'}])
    assert.equal((await post({...cmd,...extra})).status,409);
  view.study_channels=['Taobao'];
  assert.equal((await status()).online_visual_controls,undefined);
  assert.equal((await post(cmd)).status,409);
  assert.equal(calls.length,0);
  for (const change of [
    d=>d.active='different',d=>d.purchase.offline_origin.sheet=live,d=>d.purchase.offline_origin.live_batch='other',
    d=>d.purchase.platforms.push('Taobao'),(d,v)=>v.purchase.items[1].next_query='不同检索',
    (d,v)=>v.purchase.items[0].quantity='2',(d,v)=>v.purchase.id=old,(d,v)=>v.replayed=true
  ]) {
    await reset();
    mutate=change;
    assert.equal((await post(cmd)).status,409);
  }
  await reset();
  waiting={enter:Promise.withResolvers(),finish:Promise.withResolvers()};
  const first=post(cmd);
  await waiting.enter.promise;
  assert.equal((await post(cmd)).status,409);
  waiting.finish.resolve();
  assert.deepEqual(await (await first).json(),{id:live,revision});
  const fresh=await status();
  assert.deepEqual(fresh.visual_batch_rows,[0,1]);
  assert.equal(fresh.prefer_visual_batch,true);
  assert.equal(fresh.online_visual_controls,undefined);
  assert.equal((await post(cmd)).status,409);
  assert.equal(batches.length,0);
  await post({...cmd,id:live,action:'purchase_visual_batch'});
  assert.equal(batches.length,1);
  assert.deepEqual(batches[0].indices,[0,1]);
  assert.equal(batches[0].id,live);
  assert.equal(batches[0].retain,true);
});

test('逐项视觉批次只取本版有效待查行，先查未见行，服务端按候选版本回读',async t=>{
  const id='d'.repeat(32),version='a'.repeat(64),calls=[];
  const candidate={status:'candidate',retained:true,version,link:'https://item.jd.com/10038667813365.html',
    observed_at:new Date(Date.now()-2000).toISOString(),expires_at:new Date(Date.now()+60000).toISOString(),
    review:{status:'blocked'}};
  const items=['主板','舵机','跳线','接线端子','螺钉','USB线','弹簧'].map((name,i)=>({
    name,query:name,part:i!==2?'part'+i:'',channels:[{platform:'JD'}]}));
  items[0].visual_refresh_due=new Date(Date.now()-3600000).toISOString();
  items[1].visual_review=candidate;
  items[3].next_query='';
  items[4].study={review:{status:'verified'}};
  items[5].channels=[{platform:'Taobao'}];
  const projection={revision:2,project:'trial',status:'waiting',purchase:{revision:2,id,items}};
  const {root,post}=await withServer(t,async()=>structuredClone(projection),undefined,undefined,async job=>{
    calls.push(job);
    const read=async()=> (await (await post({action:'progress'})).json()).visual_checkpoint;
    job.checkpoint(1,'a'.repeat(64));
    job.checkpoint(job.indices[0],'从标题伪造的记录');
    assert.equal(await read(),undefined);
    job.checkpoint(job.indices[0],'b'.repeat(64));
    assert.deepEqual(await read(),{revision:2,id,index:job.indices[0],version:'b'.repeat(64)});
    items[2].visual_review={...candidate,version:'b'.repeat(64)};
    return {status:'batch',reason:'interrupted',total:3,attempted:2,versions:{2:'b'.repeat(64),6:'c'.repeat(64)}};
  });
  const dir=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(dir,{recursive:true});
  await fs.writeFile(path.join(dir,'state.json'),JSON.stringify({_generation:1,revision:2,
    purchase:{revision:2,platforms:['JD'],items:items.map(({name,part})=>({name,part}))}}));
  const command={action:'purchase_visual_batch',id,revision:2};
  for (const change of [{indices:[1]},{query:'自填'},{part:'part1'},{retain:false},{platform:'JD'},
                         {url:'https://www.jd.com/'},{item:0},{version},{batch:true}])
    assert.equal((await post({...command,...change})).status,400);
  assert.equal((await post({...command,id:'f'.repeat(32)})).status,409);
  const rows=async()=> (await (await post({action:'status'})).json()).visual_batch_rows;
  assert.deepEqual(await rows(),[2,6,0]);
  for (const value of [true,false,null,20,'28',360,23.5])
    assert.equal((await post({...command,continuousMinutes:value})).status,400);
  assert.equal((await post({...command,continuousMinutes:24})).status,409);
  assert.equal(calls.length,0);
  const outcome=await (await post(command)).json();
  assert.ok(!calls[0].continuous);
  assert.deepEqual(calls[0].indices,[2,6,0]);
  assert.equal(calls[0].retain,true);
  assert.equal(outcome.saved,1);
  assert.equal(outcome.attempted,2);
  assert.ok(!JSON.stringify(outcome).includes('b'.repeat(64)));
  assert.deepEqual(await rows(),[6,0]);
  assert.equal((await post({...command,continuousMinutes:28})).status,409);
  assert.equal((await post({...command,continuousMinutes:24})).status,200);
  assert.equal(calls.length,2);
  assert.equal(calls[1].continuous,true);
  assert.deepEqual(calls[1].indices,[6,0]);
  assert.equal((await (await post({action:'progress'})).json()).visual_checkpoint,undefined);
});

test('京东视觉试查只接受本版清单行，拒绝外部目标、并发操作、跨版本结果与非京东来源',async t=>{
  const start=Promise.withResolvers(),release=Promise.withResolvers(),calls=[];
  const id='5'.repeat(32),row={name:'跳线',part:'',query:'连接线',channels:[{platform:'JD'}]};
  const sheet={revision:2,id,items:[row]};
  const projection={revision:2,project:'trial',status:'waiting',purchase:sheet};
  const {root,post}=await withServer(t,async()=>projection,undefined,undefined,async info=>{
    calls.push(info);
    start.resolve();
    await release.promise;
    return {status:'candidate',evidence:{link:'https://item.jd.com/543.html',product:'接线',variant:'标准',
      heading:'标准',quotes:['长度：150mm']}};
  });
  const dir=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(dir,{recursive:true});
  const save=(generation,platforms)=>fs.writeFile(path.join(dir,'state.json'),JSON.stringify({
    _generation:generation,revision:2,purchase:{revision:2,platforms,items:[{...row,channels:undefined}]}}));
  const command={action:'purchase_visual',id,revision:2,item:0};
  await save(1,['Taobao']);
  assert.equal((await post(command)).status,409);
  await save(2,['JD']);
  for (const change of [{url:'https://item.jd.com/1.html'},{item:-1},{item:'0'},{part:'servo'},
                        {platform:'JD'},{query:'我输入的词'},{port:40123},{retain:1},{retain:'true'},
                        {version:'e'.repeat(64)},{table:{}},{evidence:{}}])
    assert.equal((await post({...command,...change})).status,400);
  for (const change of [{item:1},{id:'4'.repeat(32)},{revision:3}])
    assert.equal((await post({...command,...change})).status,409);
  assert.equal(calls.length,0);
  const request=post(command);
  await start.promise;
  try {
    assert.equal(calls[0].index,0);
    assert.equal(calls[0].part,'');
    assert.equal((await post(command)).status,409);
    await save(3,['JD']);
  } finally {release.resolve();}
  const out=await (await request).json();
  assert.equal(out.status,'incomplete');
  assert.match(out.message,/变更/);
  assert.equal(out.quotes,undefined);
  const review=require('../tools/visual-workbench.cjs');
  assert.equal(review.show({status:'candidate',evidence:{link:'https://other.example/4',product:'接线',
    variant:'标准',heading:'标准',quotes:['长度：150mm']}}).status,'incomplete');
  assert.match(review.describe({hold:'site_challenge'}),/完成验证/);
  assert.match(review.describe({hold:'site_throttled'}),/访问频繁/);
  assert.match(review.describe({hold:'site_page_error'}),/页面异常/);
  assert.match(review.describe({hold:'unsupported_layout'}),/暂时无法确认/);
  assert.match(review.describe({hold:'loading_timeout'}),/已保留窗口/);
  assert.match(review.describe({hold:'action_pending'}),/已点击.*请勿重复提交.*扩展继续/);
  assert.match(review.describe({turn:{step:7,action:'read_section',result:'not_grounded'}}),/重新查看画面/);
  assert.match(review.describe({waiting:'loading'}),/仍在加载/);
  assert.match(review.describe({waiting:'layout'}),/商品或完整规格/);
  assert.match(review.describe({waiting:'ready'}),/已稳定/);
  assert.match(review.describe({waiting:'deciding'}),/当前画面.*模型/);
  assert.match(review.describe({waiting:'poll_gap'}),/20 秒.*扩展.*无需重复搜索/);
  assert.match(review.describe({waiting:'poll_restored'}),/扩展已恢复连接/);
  assert.equal(review.describe({waiting:'__proto__'}),'');
  assert.match(review.describe({turn:{step:3,result:'stale',action:'click'}}),/重新观察/);
});

test('cooperative cancellation bypasses an active command, concurrent edits are rejected', async t => {
  let active, finish;
  const started = new Promise(resolve => { active = resolve; });
  const {post} = await withServer(t, async args => {
    if (args.at(-1)==='cancel') return {status:'cancelled'};
    active();
    return new Promise(resolve => { finish = resolve; });
  });
  const command = {action:'resume',id:randomUUID(),revision:0};
  const wait = post(command);
  await started;
  try {
    assert.equal((await post(command)).status,409);
    assert.equal((await (await post({action:'progress'})).json()).busy,true);
    assert.equal((await (await post({action:'cancel'})).json()).status,'cancelled');
  } finally { finish({status:'cancelled'}); await wait; }
  assert.equal((await (await post({action:'progress'})).json()).busy,false);
});

for (const purchaseFirst of [true,false]) test('独立试排锁定采购和设计进程，先暂停'+(purchaseFirst?'采购':'试排'), async t=>{
  const {chromium}=require(require.resolve('playwright',{
    paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
  }));
  const purchaseRun='a'.repeat(32), designRun='b'.repeat(32);
  const orders=Promise.withResolvers(), drafts=Promise.withResolvers();
  const calls=[];
  const state={revision:0,project:'trial',status:'waiting',history:[],
    work:{status:'waiting'},procurement:{status:'paused',pending:1},
    purchase:{id:'c'.repeat(32),revision:0,items:[{name:'驱动',channels:[]}]}};
  const save=()=>fs.writeFile(path.join(dir,'state.json'),JSON.stringify({
    revision:0,work:state.work,purchase_job:{...state.procurement,progress:state.procurement}
  }));
  const {post,origin,root}=await withServer(t, async argv=>{
    const op=argv[argv.indexOf('m1')+1];
    if (op==='status') return structuredClone(state);
    calls.push(argv.slice(argv.indexOf('m1')));
    if (op==='purchase_resume') {
      state.procurement={status:'running',pid:process.pid,step:'等待专用窗口登录',run_id:purchaseRun};
      state.work.parallel_available=true;
      await save();
      await orders.promise;
      state.procurement={status:'paused',step:'采购已暂停',pending:1};
      state.work.parallel_available=false;
      await save();
    } else if (op==='resume') {
      state.work={status:'running',parallel_draft:true,step:'检查零件间隙',run_id:designRun,
        pid:process.pid,metrics:{builds:2},layout:{strategy:'parallel',slots:[{}]}};
      await save();
      await drafts.promise;
      state.work={status:'paused',step:'已暂停试排',parallel_available:state.procurement.status==='running'};
      await save();
    } else if (op==='pause') {
      drafts.resolve();
      return {status:'pausing'};
    } else if (op==='purchase_pause') {
      orders.resolve();
      return {status:'pausing'};
    } else throw new Error('Unexpected operation '+op);
    return structuredClone(state);
  });
  const dir=path.join(root,'.runs/m1/trial/.m1');
  await fs.mkdir(dir,{recursive:true});
  await save();
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(async()=>{orders.resolve();drafts.resolve();await browser.close();});
  const page=await browser.newPage({viewport:{width:375,height:812}});
  page.setDefaultTimeout(8500);
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
  try {
    await page.goto(origin);
    await page.locator('#request').fill('保留草稿且不发出');
    await page.locator('#resumePurchase').click();
    await page.locator('#startDraft').waitFor();
    const resume={action:'resume',revision:0,id:randomUUID(),run_id:purchaseRun};
    assert.equal((await post({...resume,run_id:'bad'})).status,400);
    assert.equal((await post({...resume,run_id:designRun})).status,409);
    assert.equal((await post({...resume,message:'额外指令'})).status,400);
    await page.locator('#startDraft').evaluate(button=>button.click());
    assert.equal(calls.length,1);
    await page.locator('#startDraft').click();
    await page.getByText(/试排 · 检查零件间隙/).waitFor();
    assert.equal(await page.locator('#step').textContent(),'等待专用窗口登录');
    assert.match(await page.locator('#counts').textContent(),/2 次构建/);
    assert.equal(await page.locator('#request').isDisabled(),true);
    assert.equal(await page.locator('#library').isDisabled(),true);
    for(const payload of [resume,{...resume,action:'ask',message:'新输入'},{action:'cancel'},
                           {action:'pause',revision:0,run_id:purchaseRun}])
      assert.equal((await post(payload)).status,409);
    const design=page.locator('#pauseDraft'), buyer=page.getByRole('button',{name:'暂停采购'});
    if (purchaseFirst) {
      await buyer.click();
      await buyer.waitFor({state:'hidden'});
      assert.equal(await design.isVisible(),true);
      assert.equal(await page.locator('#request').isDisabled(),true);
      await design.click();
    } else {
      await page.reload();
      await design.click();
      await page.locator('#startDraft').waitFor();
      assert.equal(await buyer.isVisible(),true);
      assert.equal(await page.locator('#request').isDisabled(),true);
      await buyer.click();
    }
    await page.locator('#job').waitFor({state:'hidden'});
    if (purchaseFirst) assert.equal(await page.locator('#request').inputValue(),'保留草稿且不发出');
    const pauseDesign=['m1','pause','--',designRun],pausePurchase=['m1','purchase_pause','--',purchaseRun];
    assert.deepEqual(calls,[['m1','purchase_resume','--',state.purchase.id],['m1','resume','--',purchaseRun],
      ...(purchaseFirst?[pausePurchase,pauseDesign]:[pauseDesign,pausePurchase])]);
    assert.equal((await post(resume)).status,409);
    assert.deepEqual(errors,[]);
  } finally { orders.resolve(); drafts.resolve(); }
});

test('only previously published, digest-matching files are served', async t => {
  const {origin,root} = await withServer(t, async () => { throw new Error('unexpected call'); });
  const digest = data => createHash('sha256').update(data).digest('hex');
  const folder = path.join(root,'.runs','m1','trial');
  const relative = 'deliveries/r001-m1-'+'a'.repeat(32), dir = path.join(folder,relative);
  await fs.mkdir(path.join(folder,'.m1'),{recursive:true});
  await fs.mkdir(dir,{recursive:true});
  const manifest = JSON.stringify({revision:1,hashes:{'preview.html':digest('view'),'part.stl':digest('body')}});
  const history = [{revision:1,path:relative,sha256:digest(manifest)}];
  await fs.writeFile(path.join(folder,'.m1/state.json'), JSON.stringify({history}));
  await fs.writeFile(path.join(dir,'manifest.json'),manifest);
  await fs.writeFile(path.join(dir,'preview.html'),'view');
  await fs.writeFile(path.join(dir,'part.stl'),'body');
  const file = (name,rev=1) => fetch(origin+'/artifact?p=trial&r='+rev+'&name='+encodeURIComponent(name));
  const view=await file('preview.html');
  assert.match(view.headers.get('content-security-policy'),/sandbox allow-scripts/);
  assert.equal(await view.text(),'view');
  assert.equal((await file('preview.html',2)).status,404);
  assert.equal((await file('../../.m1/state.json')).status,404);
  assert.match((await file('part.stl')).headers.get('content-disposition'),/^attachment/);
  await fs.writeFile(path.join(dir,'part.stl'),'tampered');
  assert.equal((await file('part.stl')).status,409);
  await fs.appendFile(path.join(dir,'manifest.json'),' ');
  assert.equal((await file('preview.html')).status,409);
});

test('external STEP import uses a private random file, bounded user names, and same-origin request tokens', async t => {
  let imported;
  const {origin,token,post} = await withServer(t,async args=>{
    const data=JSON.parse(args.at(-1));
    if(args.includes('import')){
      imported=data;
      assert.equal(path.basename(path.dirname(data.path)),'inbox');
      assert.equal((await fs.readFile(data.path,'utf8')).startsWith('ISO-10303-21;'),true);
      return {status:'imported',asset:{id:'b'.repeat(64)}};
    }
    return {status:'bound'};
  });
  const upload = (name,secret=token,body='ISO-10303-21;\nEND-ISO-10303-21;')=>fetch(origin+'/step?p=trial&name='+encodeURIComponent(name),{
    method:'POST',headers:{origin,'content-type':'application/octet-stream','x-m1-token':secret},body});
  assert.equal((await upload('part.step','bad-token')).status,403);
  assert.equal((await upload('../part.step')).status,400);
  assert.equal((await upload('part.py')).status,400);
  assert.equal((await upload('part.stp',token,'other')).status,400);
  assert.equal((await upload('样件.STEP')).status,200);
  assert.equal(imported.shared,false);
  assert.equal(imported.name,'样件');
  await assert.rejects(fs.access(imported.path),{code:'ENOENT'});
  assert.equal((await post({action:'bind',part:'foo',asset:'../bar',revision:0,previous:''})).status,400);
  assert.equal((await post({action:'bind',part:'foo',asset:'b'.repeat(64),revision:0,previous:''})).status,200);
});

test('预留空间复核跟随版本和器件，在小屏区分余量试排、遮挡及过期草稿',async t=>{
  const {chromium}=require(require.resolve('playwright',{
    paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
  }));
  const project='trial', size=[24,10,15];
  const parts=[{id:'base',name:'安装座'},{id:'board',name:'控制板'},{id:'shaft',name:'转轴'},
    {id:'cap',name:'电容'},{id:'button',name:'按钮'},{id:'switch',name:'行程开关'}];
  const slots=parts.slice(1).map(p=>({part:p.id,size,mount:'base',access:'从上方试装'}));
  const integration=revision=>({project,revision,slots,layout:{strategy:'parallel',reason:'比较每个支撑位置。'},
    reserve_checks:[
      {part:'board',status:'clear',note:'朝 +Z 多留 3.1 mm。<img src=x>'},
      {part:'shaft',status:'obstructed',note:'试过的 3 种分配均有遮挡，涉及安装座。'},
      {part:'cap',status:'clear',shared_with:['board'],note:'与控制板的预留重叠，同一处空间不能重复计算。'},
      {part:'button',status:'oversize',note:'X 方向超出 1.125 mm。'},
      {part:'switch',status:'unknown',note:'需补齐模型。'+'x'.repeat(110)}
    ].map(r=>({...r,project,revision,reserved_mm:size}))});
  const candidate={project,revision:4,id:'e'.repeat(32),title:'装配草稿',parts,integration:integration(4)};
  candidate.integration.reserve_checks[0]={...candidate.integration.reserve_checks[0],
    note:'重新分配后，已与电容的预留错开。朝 +Y 多留 2 mm。',rebalanced_with:['cap']};
  const state={project,revision:3,status:'waiting',parts,history:[{revision:3}],
    integration:integration(3),work:{status:'waiting',revision:3,candidate}};
  const {origin}=await withServer(t,async()=>structuredClone(state));
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:375,height:812}});
  page.setDefaultTimeout(5000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
    const url=new URL(route.request().url());
    if(url.origin!==origin)return route.abort();
    if(['/artifact','/candidate'].includes(url.pathname))return route.fulfill({contentType:'text/html',body:'preview'});
    return route.continue();
  });
  const open=async()=>{
    await page.goto(origin);
    await page.locator('#versions option[value="3"]').waitFor({state:'attached'});
    await page.locator('[data-tab=making]').click();
  };
  const panel=page.locator('#results'),notes=panel.locator('.reserve-note');
  await open();
  assert.match(await panel.innerText(),/外观与内部布局[\s\S]+预留空间复核 · r003[\s\S]+零件位置不动[\s\S]+异形实物仍可能放得下[\s\S]+壳内边界、装入路径、插拔和弯线空间/);
  assert.equal(await notes.count(),5);
  assert.deepEqual(await notes.locator('strong').allTextContents(),['余量试排','长方体受阻','预留重叠','超出预留','空间待核']);
  assert.equal(await panel.locator('.reserve-note[data-state=wait]').count(),4);
  assert.match(await notes.first().innerText(),/\+Z 多留 3\.1 mm。<img src=x>/);
  assert.equal(await notes.locator('img').count(),0);
  assert.match(await notes.nth(1).innerText(),/涉及安装座/);
  assert.match(await notes.nth(2).innerText(),/同一处空间不能重复计算/);
  assert.match(await notes.nth(3).innerText(),/1\.125 mm/);
  assert.match(await notes.first().evaluate(el=>el.previousElementSibling.innerText),/控制板[\s\S]+预留 24 × 10 × 15 mm/);
  assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await page.selectOption('#versions','0');
  assert.match(await panel.innerText(),/草稿 r004[\s\S]+已错开余量[\s\S]+\+Y 多留 2 mm/);
  assert.doesNotMatch(await panel.innerText(),/\+Z 多留/);
  candidate.previous=true;
  await open();
  await page.selectOption('#versions','0');
  assert.match(await panel.innerText(),/上轮草稿的预留空间待复核/);
  assert.equal(await notes.count(),0);
  await page.selectOption('#versions','3');
  assert.match(await panel.innerText(),/\+Z 多留/);
  delete candidate.previous;
  candidate.revision=candidate.integration.revision=5;
  for(const r of candidate.integration.reserve_checks)r.revision=5;
  const rows=state.integration.reserve_checks;
  rows[0].revision=2;
  await open();
  assert.equal(await notes.count(),5);
  assert.match(await notes.first().innerText(),/缺少本版匹配的试排记录/);
  assert.doesNotMatch(await panel.innerText(),/\+Z 多留/);
  rows[1].project='other';
  rows[2].reserved_mm=[25,10,15];
  rows[3].part='stale';
  rows.push(rows[4]);
  await open();
  assert.match(await panel.innerText(),/记录与当前版本或尺寸不符/);
  assert.equal(await notes.count(),0);
  await page.selectOption('#versions','0');
  assert.equal(await notes.count(),0);
  delete state.integration.reserve_checks;
  await open();
  assert.match(await panel.innerText(),/预留 24 × 10 × 15 mm/);
  assert.doesNotMatch(await panel.innerText(),/预留空间复核|记录与当前版本或尺寸不符/);
  assert.deepEqual(errors,[]);
});

test('暂缓采购只对可接续的草稿发起一次离线设计，不覆盖待发需求或触发采购', async t => {
  const id='a'.repeat(32), sheet='b'.repeat(32);
  const candidate={id,previous:true,title:'装配草稿',parts:[],checks:[],
    preview_sha256:createHash('sha256').update('draft').digest('hex')};
  const work={revision:0,status:'paused',candidate,can_continue_offline:true,requests:['装配试验']};
  const view={project:'trial',revision:0,status:'paused',work,history:[],parts:[],checks:[],
    purchase:{revision:0,id:sheet,items:[{name:'电机',quantity:'1 个',query:'电机'}]}};
  const calls=[];
  const {origin,root}=await withServer(t,async argv=>{
    if(!argv.includes('status')){
      calls.push(argv);
      return {...view,work:null,status:'published',purchase:undefined};
    }
    return structuredClone(view);
  });
  const meta=path.join(root,'.runs','m1','trial','.m1');
  await fs.mkdir(path.join(meta,'staging',id),{recursive:true});
  await fs.writeFile(path.join(meta,'state.json'),JSON.stringify({...view,work:{...work,ready:{id}}}));
  await fs.writeFile(path.join(meta,'staging',id,'preview.html'),'draft');
  const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:390,height:844}});
  page.setDefaultTimeout(5000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(origin+'/?project=trial');
  const button=page.locator('#continueOffline');
  await button.waitFor();
  assert.match(await page.locator('#offlineScope').innerText(),/未核实的零件仍待选型/);
  await page.locator('#request').fill('我正在写另一条需求');
  assert.equal(await button.isVisible(),false);
  assert.equal(await page.locator('#request').inputValue(),'我正在写另一条需求');
  await page.locator('#request').fill('');
  await button.waitFor();
  work.can_continue_offline=false;
  await page.reload();
  await page.locator('#resume').waitFor();
  assert.equal(await button.isVisible(),false);
  work.can_continue_offline=true;
  await page.reload();
  await button.click();
  await page.waitForFunction(()=>document.querySelector('#offlineTask').hidden);
  await page.locator('#send:not([hidden])').waitFor();
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].slice(-4,-1),['m1','ask','--']);
  assert.match(calls[0].at(-1),/^沿用当前草稿，先离线继续设计，暂缓采购。/);
  assert.deepEqual(errors,[]);
});

test('a checked draft is previewable while waiting and stays separate from published files', async t => {
  const digest = data => createHash('sha256').update(data).digest('hex');
  const id = 'c'.repeat(32);
  const tasks=[
    {id:'fastening/0',parts:['clip','base'],summary:'设计还需确定卡扣和底座之间两个孔的用途。',action:'补充 systems.fasteners'},
    {id:'disconnect',parts:['drive'],summary:'设计还需确定调试时从哪里拔开接线。',name:'drive.signal',action:'补充 systems.isolation'},
    {id:'tap/cap',parts:['cap','drive'],summary:'设计还需确定滤波电容接在舵机插头的哪一侧。',action:'补充 tap_side'}
  ];
  const candidate = {id, title:'卡扣草稿', preview_sha256:digest('draft view'),
    parts:[{id:'clip',name:'卡扣',size:[20,10,5]},{id:'base',name:'底座'},{id:'drive',name:'舵机'},{id:'cap',name:'滤波电容'}],
    integration:{design_tasks:tasks,gaps:[...tasks.map(t=>t.summary),'还需核对支架的装入路径。']},
    assumptions:['假设材料厚度 2 mm'],
    pending:['需核实杆径'], checks:[{status:'pass', name:'实体检查'}, {status:'pending', name:'需核实杆径'}]};
  const plan = [
    {id:'base',task:'建立支架',status:'done',after:[],detail:'三维读回通过'},
    {id:'width',task:'测量杆径',status:'user',after:[],detail:'需要现场测量'},
    {id:'fit',task:'调整内孔',status:'open',after:['width'],detail:''}
  ];
  const work = {status:'waiting', revision:0, ready:{id}, built_pins:{}, plan};
  const state = {revision:0, history:[], work, plan, title:'已发布装配', parts:[], checks:[{status:'pass',name:'发布版检查'}]};
  const {origin,root} = await withServer(t, async () => ({...state, work:{...work,candidate},status:work.status}));
  const folder = path.join(root,'.runs','m1','trial');
  const meta = path.join(folder,'.m1');
  const stage = path.join(meta,'staging',id);
  const save = () => fs.writeFile(path.join(meta,'state.json'),JSON.stringify(state));
  await fs.mkdir(stage,{recursive:true});
  await fs.writeFile(path.join(stage,'preview.html'),'draft view');
  await save();
  const url = origin+'/candidate?p=trial&r=0&id='+id;
  assert.equal((await fetch(url)).status,404);

  const {chromium} = require(require.resolve('playwright', {
    paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]
  }));
  const browser = await chromium.launch({channel:'chrome',headless:true});
  t.after(() => browser.close());
  const page = await browser.newPage();
  page.setDefaultTimeout(5000);
  await page.goto(origin);
  const frame = page.frameLocator('#preview');
  await frame.getByText('draft view').waitFor();
  assert.equal(await page.locator('#resume').isVisible(),true);
  assert.match(await page.locator('#progress').innerText(),/1\/3 项完成[\s\S]+需要先完成「测量杆径」/);
  assert.equal(await page.locator('#draftLabel').isVisible(),true);
  assert.equal(await page.locator('#expand').isVisible(),false);
  assert.equal(await page.locator('#results').getByText('需核实杆径').count(),1);
  assert.equal(await page.getByRole('button',{name:'文件',exact:true}).isDisabled(),true);
  await page.locator('[data-tab=parts]').click();
  assert.match(await page.locator('#results').innerText(),/卡扣[\s\S]+20 × 10 × 5/);
  await page.locator('[data-tab=basis]').click();
  assert.match(await page.locator('#results').innerText(),/假设材料厚度/);
  await page.locator('[data-tab=making]').click();
  const making=page.locator('#results');
  assert.equal(await making.getByText('设计待补',{exact:true}).count(),3);
  for(const task of tasks)assert.equal(await making.getByText(task.summary,{exact:true}).count(),1);
  assert.match(await making.innerText(),/紧固与装拆[\s\S]+调试时断开接线 · 舵机[\s\S]+电容接线位置/);
  assert.match(await making.innerText(),/整机待补齐[\s\S]+还需核对支架的装入路径/);
  assert.doesNotMatch(await making.innerText(),/systems\.|tap_side|drive\.signal/);

  candidate.previous=true;
  const reason='采购依据有变化，草稿待复核。';
  state.completion={state:'limit',recheck_reason:reason,reason:reason+'本轮构建已达上限。'};
  await page.reload();
  await frame.getByText('draft view').waitFor();
  assert.equal(await page.locator('#resume').isVisible(),false);
  assert.match(await page.locator('#draftReview').innerText(),/待复核.*上限.*新要求/);
  assert.match(await page.locator('#results').innerText(),/上轮检查/);
  state.completion={state:'working',recheck_reason:reason,reason};
  await page.reload();
  await frame.getByText('draft view').waitFor();
  assert.equal(await page.locator('#resume').isVisible(),true);
  assert.match(await page.locator('#draftReview').innerText(),/继续任务/);
  delete state.completion;
  delete candidate.previous;

  const response = await fetch(url);
  assert.match(response.headers.get('content-security-policy'),/sandbox allow-scripts/);
  assert.equal(await response.text(),'draft view');
  for (const invalid of [url+'&name=assembly.step',url+'&download=1',url.replace(id,'../x'),url.replace('r=0','r=1')])
    assert.equal((await fetch(invalid)).status,404);
  await fs.writeFile(path.join(stage,'preview.html'),'changed');
  assert.equal((await fetch(url+'&digest='+digest('changed'))).status,409);
  await fs.writeFile(path.join(stage,'preview.html'),'draft view');
  await fs.writeFile(path.join(meta,'bindings.json'),'{"clip":{"binding":"changed"}}');
  assert.equal((await fetch(url)).status,409);
  await fs.writeFile(path.join(meta,'bindings.json'),'{}');
  work.status='running';
  await save();
  assert.equal((await fetch(url)).status,409);

  const relative = 'deliveries/r001-m1-'+'a'.repeat(32);
  const dir = path.join(folder,relative);
  const manifest = JSON.stringify({revision:1,hashes:{'preview.html':digest('release view')}});
  await fs.mkdir(dir,{recursive:true});
  await fs.writeFile(path.join(dir,'manifest.json'),manifest);
  await fs.writeFile(path.join(dir,'preview.html'),'release view');
  state.history.push({revision:1,path:relative,sha256:digest(manifest)});
  state.revision=work.revision=1;
  work.status='paused';
  await save();
  assert.equal((await fetch(url)).status,409);
  await page.reload();
  await frame.getByText('release view').waitFor();
  assert.equal(await page.locator('#versions').inputValue(),'1');
  assert.match(await page.locator('#results').innerText(),/发布版检查/);
  await page.locator('[data-tab=making]').click();
  assert.doesNotMatch(await making.innerText(),/设计待补|卡扣和底座|调试时断开接线|电容接线位置/);
  await page.locator('[data-tab=checks]').click();
  await page.locator('#versions').selectOption('0');
  await frame.getByText('draft view').waitFor();
  assert.equal(await page.locator('#verify').isDisabled(),true);
  assert.doesNotMatch(await page.locator('#results').innerText(),/发布版检查/);
  await page.locator('#versions').selectOption('1');
  await frame.getByText('release view').waitFor();
  assert.equal(await page.locator('#verify').isEnabled(),true);
});
