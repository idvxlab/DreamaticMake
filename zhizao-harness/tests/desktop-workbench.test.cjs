'use strict';

// Loopback-only workbench, isolated state and an in-memory worker. Nothing opens a real storefront.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const {once}=require('node:events');
const path=require('node:path');
const os=require('node:os');
const {setTimeout:delay}=require('node:timers/promises');
const {createWorkbench}=require('../tools/m1-workbench.cjs');
const {cleanResult,options,candidateReference}=require('../tools/desktop-workbench.cjs');
const project='trial', id='a'.repeat(32), revision=0;
const start={action:'purchase_desktop',revision,id,item:0,platform:'JD'};
const product='https://item.jd.com/123456.html';
const scope='e'.repeat(64);
test('单件没有确认款式时保留有效任务范围，不据此生成候选',()=>{
  const row={status:'stopped',stage:'unconfirmed',scope,reviewed:[],url:product,variant:'其他版本'};
  const kept=cleanResult(row,'JD');
  assert.equal(kept.scope,scope);
  assert.equal(kept.reviewed,undefined);
  assert.equal(kept.url,undefined);
  assert.equal(kept.variant,undefined);
  for(const bad of [null,'',scope.toUpperCase(),scope+'0',[scope],{scope}])
    assert.equal(cleanResult({...row,scope:bad},'JD').scope,undefined);
  assert.equal(cleanResult({...row,stage:'account_abnormal'},'JD').scope,undefined);
});
test('已查看的同款可在下一件定位失败时保留，但不成为建议，也不跨平台、版本或账号异常',()=>{
  const reviewed={...result(),summary:'同款已回读，尺寸未确认。',heading:'5 V 焊针版',verified:true,recommended:true};
  const row={status:'stopped',stage:'obscured',scope,reviewed:[reviewed]};
  const kept=cleanResult(row,'JD');
  assert.equal(kept.url,undefined);
  assert.equal(kept.decision,undefined);
  assert.equal(kept.reviewed[0].url,product);
  assert.equal(kept.reviewed[0].recommended,false);
  assert.equal(kept.reviewed[0].verified,false);
  assert.deepEqual(kept.reviewed[0].rows,[{field:'工作电压',value:'5 V'}]);
  assert.equal(kept.reviewed[0].decision,undefined);
  const history=cleanResult({...row,stage:'comparison_return_unconfirmed'},'JD');
  assert.equal(history.status,'stopped');
  assert.deepEqual(history.reviewed,kept.reviewed);
  assert.equal(history.decision,undefined);
  assert.equal(history.url,undefined);
  assert.equal(cleanResult({...row,stage:'comparison_return_unconfirmed',status:'cancelled'},'JD').reviewed,undefined);
  assert.equal(cleanResult(row,'Taobao').reviewed,undefined);
  assert.equal(cleanResult({...row,scope:'b'.repeat(64)},'JD').reviewed,undefined);
  for(const stage of ['verification','account_abnormal','restricted','stale','scope_changed','cancelled'])
    assert.equal(cleanResult({...row,stage},'JD').reviewed,undefined);
  for(const edits of [{title:'账号:private'},{url:'https://item.jd.com/123.html?token=abc'},
          {query:'https://not-a-query'},{observed_at:'bad time'}])
    assert.equal(cleanResult({...row,reviewed:[{...reviewed,...edits}]},'JD').reviewed,undefined);
});
test('同图的适用款式保留原文、图号和选款，不能冒充具体款式证据',()=>{
  const selected='ZX54B 未焊',figure_id='b'.repeat(64);
  const drawing={scope:'drawing',page:8,heading:'外形图',field:'板宽',value:'12.7 mm',selected,
    applicability:'group',figure_id,source_page:8,source_figure:figure_id,model:'ZX-54B',
    basis:'ZX-54B 外形尺寸图',peer_variants:['ZX-54B 焊针']};
  const make=page=>({...result(),stage:'assessed',variant:selected,page_rows:[page],summary:'商品图公开标注',
    decision:{...result().decision,variant:selected}});
  const saved=cleanResult({...make(drawing),reviewed:[make(drawing)]},'JD');
  assert.deepEqual(saved.page_rows,[drawing]);
  assert.deepEqual(saved.reviewed[0].page_rows,[drawing]);
  assert.doesNotMatch(JSON.stringify(saved.rows),/12\.7/);
  assert.doesNotMatch(JSON.stringify(saved.decision),/12\.7/);
  for (const change of [{basis:'图纸'}, {source_figure:'c'.repeat(64)}, {source_page:3}, {model:'ZX-54'},
    {peer_variants:[]}, {peer_variants:['ZX-54B2 焊针']}, {peer_variants:['ZX-54B-9 焊针']},
    {peer_variants:['账号:private']}, {peer_variants:[selected]}, {applicability:'variant'}]){
    const [plain]=cleanResult(make({...drawing,...change}),'JD').page_rows;
    assert.equal(plain.applicability,'listing');
    assert.equal(plain.basis,undefined);
    assert.equal(plain.peer_variants,undefined);
  }
  for (const change of [{figure_id:'bad hash'},{selected:'ZX54B 焊针'}])
    assert.deepEqual(cleanResult(make({...drawing,...change}),'JD').page_rows,[]);
});
test('同型号摘要只取本次已复核的组资料，历史、冲突、撤销与账号异常不显示',()=>{
  const selected='ZX54B 未焊',figure_id='d'.repeat(64);
  const group={scope:'listing',page:3,heading:'接口',field:'输入接口',value:'双 USB',selected,
    applicability:'group',figure_id,source_page:3,source_figure:figure_id,model:'ZX-54B',
    basis:'ZX-54B 外形尺寸图',peer_variants:['ZX-54B 焊针']};
  const raw={...result(),stage:'assessed',variant:selected,rows:[],summary:'本款尚未确认',
    page_rows:[group,{...group,applicability:'listing',field:'板宽',value:'12.7 mm'}],
    gaps:[{label:'安装孔距',status:'unknown'}],decision:{status:'hold',recommended:false}};
  const r={...cleanResult({...raw,reviewed:[raw]},'JD'),run_id:'f'.repeat(32)};
  const show=latest=>candidateReference({latest,candidate:r});
  assert.equal(show(r).scope,'reference_only');
  assert.deepEqual(show(r).unresolved,['安装孔距']);
  assert.deepEqual(show(r).highlights.map(h=>h.field),['输入接口']);
  assert.equal(r.rows.length,0);
  assert.equal(r.decision.recommended,false);
  for(const changes of [{run_id:'b'.repeat(32)},{stage:'account_abnormal'},{observation:'异常'},
    {status:'cancelled'},{stale:true},{revoked:true},{observed_at:new Date(1).toISOString()},
    {reviewed:[{...r.reviewed[0],variant:'其他款式'}]},{reviewed:[{...r.reviewed[0],gaps:[{status:'conflict'}]}]},
    {page_rows:[{...group,value:'USB 转串口'}]}])assert.equal(show({...r,...changes}),undefined);
  assert.equal(candidateReference({latest:r,candidate:r,observation:'已撤销'}),undefined);
});
test('只有选项和同组选项允许型号紧邻克重，图纸引文与跨页标题仍需完整型号',()=>{
  const selected='JK509g有线',figure_id='c'.repeat(64);
  const drawing={scope:'drawing',page:2,heading:'JK50 控制图',field:'本体宽度',value:'27.8 mm',selected,
    applicability:'group',figure_id,source_page:1,source_figure:'a'.repeat(64),model:'JK50',
    basis:'JK50 外形图',peer_variants:['JK5011.5克其他套装']};
  const saved=(delta={})=>cleanResult({...result(),stage:'assessed',variant:selected,rows:[],page_rows:[{...drawing,...delta}],
    decision:{...result().decision,variant:selected}},'JD');
  assert.equal(saved().page_rows[0].applicability,'group');
  assert.equal(saved().rows.length,0);
  for(const delta of [{heading:'JK509g 商品'},{basis:'JK509g 控制图'},{peer_variants:['JK500g']},
    {peer_variants:['JK5010g2']},{peer_variants:['JK50s9g']},{peer_variants:['JK509V']}])
    assert.equal(saved(delta).page_rows[0].applicability,'listing');
});
test('商品页的共用图纸单独投影，拒绝将共用图数值加进具体款式的工程参数',()=>{
  const drawing={scope:'drawing',page:11,heading:'外形图',field:'含突出部分总长',value:'63.611 mm'};
  const event={...result(),stage:'assessed',page_rows:[drawing,{...drawing,page:15},
    {...drawing,scope:'variant'},{...drawing,value:'https://example.com'}]};
  const saved=cleanResult(event,'JD');
  assert.deepEqual(saved.page_rows,[drawing]);
  assert.deepEqual(saved.rows,result().rows);
  assert.doesNotMatch(JSON.stringify(saved.decision),/63\.611/);
});
function result(){
  return {type:'result',status:'candidate',stage:'reviewed',message:'有条件可用，未下单。',scope,
    query:'5 V 主控板',title:'小型开发板',variant:'5 V 焊针版',url:product,source:'merchant',
    observed_at:new Date().toISOString(),rows:[{field:'工作电压',value:'5 V'}],
    usage:{input_tokens:140,output_tokens:0,model_calls:2},
    decision:{status:'conditional',recommended:true,summary:'可先试排，打印前确认安装孔。',next:'核对安装面。',
      link:product,variant:'5 V 焊针版',stages:{power:{status:'hold',reason:'接线前检查极性。'},
        design:{status:'conditional',reason:'尺寸为估计值。'}},
      constraints:[{label:'工作电压=5 V',hard:true,status:'merchant',source:'用户要求',basis:'user',
        evidence:'商家写明 5 V',evidence_source:'页面规格，同款',affects:['power'],safety:true}],
      layout_estimate:{basis:'merchant',unordered_edges_mm:[12.2,23,29],scope:'仅供试排，安装耳待核实。'},
      actions:['核对安装面。','保留出线空间。']}};
}
async function setup(t,extra={}){
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'desktop-wb-'));
  const dir=path.join(root,'.runs','m1',project,'.m1'), savedPath=path.join(dir,'state.json');
  const seen=[],opened=[];
  const items=[{name:'主控板',part:'controller'},{name:'舵机',part:'servo'},{name:'开关',part:'button'},{name:'螺钉',part:''}];
  const saved={revision,_generation:3,purchase:{revision,platforms:['JD','Taobao'],items}};
  const sheet={revision,id,items:items.map(({name})=>({name,part:'',query:name,
    channels:[{platform:'JD',status:'not_searched'},{platform:'Taobao',status:'not_searched'}]}))};
  const view={project,revision,status:'answer',purchase:sheet};
  await fs.mkdir(dir,{recursive:true});
  const save=()=>fs.writeFile(savedPath,JSON.stringify(saved));
  await save();
  const server=await createWorkbench({root,planDesktop:extra.planDesktop,
    invoke:async argv=>{
      if(extra.onInvoke && argv.at(-1)!=='status')return extra.onInvoke(argv,view,saved,save);
      assert.deepEqual(argv,['--project','.runs/m1/trial','m1','status']);return view;
    },
    launchMarket:async url=>opened.push(url),
    launchDesktop:function launch(opts){
      let finish;
      const done=new Promise(resolve=>{finish=resolve;});
      const run={...opts,finish,controls:[]};
      seen.push(run);
      return {done,control:command=>run.controls.push(command),...(opts.batch?{
        next:row=>{run.controls.push('next');return launch(row);},
        finish:returnHome=>{run.controls.push(returnHome?'return_home':'finish');return returnHome?extra.homeReceipt:undefined;}}: {})};
    }});
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  t.after(async()=>{
    for(const run of seen)run.finish(null);
    await new Promise(resolve=>server.close(resolve));
    await fs.rm(root,{recursive:true,force:true});
  });
  const origin='http://127.0.0.1:'+server.address().port;
  const page=await fetch(origin+'/purchase?project='+project+'&r=0&id='+id);
  const token=page.headers.get('x-m1-token');
  const html=await page.text();
  const post=async (payload,status=200)=>{
    const res=await fetch(origin+'/api',{method:'POST',headers:{origin,'x-m1-token':token,'content-type':'application/json'},
      body:JSON.stringify({project,...payload})});
    const data=await res.json();
    assert.equal(res.status,status,JSON.stringify(data));
    return data;
  };
  const progress=()=>post({action:'progress'});
  const state=()=>post({action:'status'});
  const idle=async ()=>{
    for(let i=0;i<100;i++){if(!(await progress()).busy)return state(); await delay(10);}
    assert.fail('没有结束当前任务');
  };
  const control=(run_id,command,extra={},code)=>post({action:'purchase_desktop_control',id,revision,run_id,command,...extra},code);
  return {root,dir,html,opened,seen,post,idle,progress,state,control,saved,savedPath,save,sheet,view};
}

test('按当前工作单和行号绑定真实零件，检索和自己打开独立，拒绝额外地址、无效版本和越权渠道',async t=>{
  const {html,post,seen,opened,idle,state,saved,sheet}=await setup(t);
  assert.match(html,/让 AI 选这件/);
  assert.match(html,/自己打开/);
  assert.deepEqual((await state()).desktop_rows,[['JD','Taobao'],['JD','Taobao'],['JD','Taobao'],['JD','Taobao']]);
  await post({...start,action:'purchase_open',candidate:-1});
  assert.equal(opened.length,1);
  assert.equal(seen.length,0);
  for(const invalid of [{item:-1},{platform:'other'},{url:product},{part:'servo'},{query:'改词'}])
    await post({...start,...invalid},400);
  for(const invalid of [{item:20},{id:'0'.repeat(32)},{revision:2}]) await post({...start,...invalid},409);
  assert.equal(seen.length,0);
  for(const [item,part] of ['controller','servo','button',''].entries()){
    const answer=await post({...start,item});
    const run=seen.at(-1);
    assert.equal(answer.desktop.item,item);
    assert.equal(run.item,item); assert.equal(run.part,part);
    assert.equal(answer.desktop.part,part);
    run.finish({status:'no_match',stage:'done',message:'没有可用款式。'});
    await idle();
  }
  saved.purchase.items[1].specified=true;
  saved.purchase.items[0].part='button';
  assert.deepEqual(options(saved,sheet),[[],[],[],['JD','Taobao']]);
  saved.purchase.offline=true;
  assert.deepEqual(options(saved,sheet),[]);
});

test('单件和批量使用本版批准的下一次检索词，拒绝重放已失效的型号查询',async t=>{
  const {post,state,sheet,seen,idle}=await setup(t);
  const row=sheet.items[0];
  row.query='主控板 ZX-900 3.3V';
  for(const blocked of ['',null,'https://example.org/']){
    row.next_query=blocked;
    assert.deepEqual((await state()).desktop_rows[0],[]);
    assert.ok(!(await state()).desktop_batches.JD.pending.includes(0));
    await post(start,409);
    await post({action:'purchase_desktop_batch',revision,id,items:[0],platform:'JD'},409);
    assert.equal(seen.length,0);
  }
  row.next_query='单片机 开发板';
  assert.deepEqual((await state()).desktop_rows[0],['JD','Taobao']);
  for(const payload of [start,{action:'purchase_desktop_batch',revision,id,items:[0],platform:'Taobao'}]){
    await post(payload);
    const job=seen.at(-1);
    assert.equal(job.query,undefined);
    assert.doesNotMatch(JSON.stringify(job),/ZX-900/);
    job.finish({status:'no_match',stage:'done',message:'没有符合要求的款式。'});
    await idle();
  }
});

test('中途停下仍能按本次回执索引复核已确认款式，拒绝外来链接、越界和账号异常后的打开请求',async t=>{
  const {html,post,seen,idle,control,opened,state}=await setup(t);
  assert.match(html,/打开商品复核/);
  const {desktop:{run_id}}=await post(start);
  const reviewed={...result(),summary:'所选款式已回读，尚未读到可用尺寸。',rows:[]};
  seen[0].finish({status:'stopped',stage:'obscured',message:'已停止。',reviewed:[reviewed]});
  const history=(await idle()).desktop_history[0];
  assert.equal(history.candidate,undefined);
  assert.equal(history.latest.reviewed[0].variant,reviewed.variant);
  const open={...start,action:'purchase_desktop_open',run_id,review_index:0};
  for(const edits of [{review_index:-1},{review_index:6},{review_index:false},{url:product}]){
    await post({...open,...edits},400);
  }
  await post({...open,review_index:1},409);
  await post({...open,run_id:'b'.repeat(32)},409);
  await post(open);
  assert.deepEqual(opened,[product]);
  await control(run_id,'account_abnormal',{observation:'账号出现异常'});
  assert.equal((await state()).desktop_history[0].latest.reviewed,undefined);
  await post(open,409);
  assert.deepEqual(opened,[product]);
});

test('刷新跟随同一任务，验证暂停后重读，保留商家证据和分阶段判断，工程原件不变',async t=>{
  const {post,seen,opened,idle,state,control,savedPath,progress}=await setup(t);
  const original=await fs.readFile(savedPath,'utf8');
  const {desktop:{run_id}}=await post(start);
  const run=seen[0];
  run.event({type:'progress',stage:'search',message:'正在读列表。',query:'5 V 主控板'});
  run.event({type:'handoff',stage:'verification',message:'请在原页完成验证。'});
  assert.equal((await progress()).desktop.status,'waiting');
  assert.equal((await state()).desktop.run_id,run_id);
  await post({...start,item:1},409);
  await post({...start,action:'purchase_open',candidate:-1},409);
  await control('f'.repeat(32),'resume',{},409);
  assert.equal(seen.length,1);
  const pending=(await control(run_id,'resume')).desktop;
  assert.equal(pending.stage,'recheck');
  assert.equal(pending.status,'waiting');
  assert.equal(pending.recheck.stage,'verification');
  assert.match(pending.message,/正在复查.*切回原商城窗口.*前台/);
  run.event({type:'handoff',stage:'verification',message:'请在原页完成验证。'});
  run.event({type:'handoff',stage:'focus_changed',message:'焦点已变化。'});
  run.event({type:'progress',stage:'loading',message:'等待页面。'});
  assert.deepEqual((await state()).desktop,pending);
  assert.deepEqual((await progress()).desktop,pending);
  await control(run_id,'resume',{},409);
  assert.deepEqual(run.controls,['resume']);
  run.event({type:'progress',stage:'read',message:'正在查看同款规格。',title:'小型开发板'});
  const running=(await progress()).desktop;
  assert.equal(running.status,'running');
  assert.equal(running.stage,'read');
  assert.equal(running.recheck,undefined);
  run.finish(result());
  const report=(await idle()).desktop_history[0].candidate;
  assert.equal(report.decision.stages.power.status,'hold');
  assert.equal(report.decision.constraints[0].status,'merchant');
  assert.deepEqual(report.decision.layout_estimate.unordered_edges_mm,[12.2,23,29]);
  assert.deepEqual(report.usage,{input_tokens:140,output_tokens:0,model_calls:2});
  assert.equal(report.rows[0].value,'5 V');
  assert.equal(report.run_id,run_id);
  assert.deepEqual(report.events.map(e=>e.stage),['start','search','verification','recheck','read','reviewed']);
  assert.equal(await fs.readFile(savedPath,'utf8'),original);
  const open={...start,action:'purchase_desktop_open',run_id};
  await post({...open,url:product},400);
  await post({...open,item:1},409);
  await post({...open,run_id:'b'.repeat(32)},409);
  await post(open);
  assert.deepEqual(opened,[product]);
  assert.equal(seen.length,1);
});

test('复查中新的接管原因仍需本人处理，账号或平台限制不能借复查继续',async t=>{
  for(const stage of ['account_abnormal','restricted']){
    const {post,control,seen,progress,idle}=await setup(t);
    const {desktop:{run_id}}=await post(start);
    const run=seen.at(-1);
    run.event({type:'handoff',stage:'focus_changed',message:'请切回本次商城页面。'});
    await control(run_id,'resume');
    run.event({type:'handoff',stage:'signin',message:'请本人扫码登录。'});
    const sign=(await progress()).desktop;
    assert.equal(sign.status,'waiting'); assert.equal(sign.stage,'signin');
    assert.equal(sign.recheck,undefined);
    await control(run_id,'resume');
    run.event({type:'handoff',stage,message:'已停止本次会话。'});
    run.event({type:'progress',stage:'resumed',message:'不应恢复。'});
    const stopped=(await progress()).desktop;
    assert.equal(stopped.status,'stopping'); assert.equal(stopped.stage,stage);
    assert.equal(stopped.recheck,undefined);
    await control(run_id,'resume',{},409);
    assert.deepEqual(run.controls,['resume','resume','account_abnormal']);
    run.finish(result());
    assert.equal((await idle()).desktop_history[0].latest.stage,stage);
    await post(start,409);
  }
});

test('本人报告账号异常立即停止，同一任务后续失焦和迟到候选不能覆盖原话，不接受敏感信息',async t=>{
  const {post,seen,idle,control,state,dir}=await setup(t);
  const {desktop:{run_id}}=await post({...start,platform:'Taobao',item:2});
  const run=seen[0];
  assert.equal(run.platform,'Taobao');
  run.event({type:'handoff',stage:'signin',message:'请登录。'});
  await control(run_id,'account_abnormal',{observation:'验证码:123456'},400);
  const observation='我扫码登录好了，但显示账号异常';
  const stopped=await control(run_id,'account_abnormal',{observation});
  assert.equal(stopped.desktop.status,'stopping');
  assert.deepEqual(run.controls,['account_abnormal']);
  await control(run_id,'resume',{},409);
  run.event({type:'progress',stage:'focus_changed',message:'焦点变化。'});
  run.finish({...result(),url:'https://item.taobao.com/item.htm?id=10001'});
  const history=(await idle()).desktop_history[2];
  assert.equal(history.latest.stage,'account_abnormal');
  assert.equal(history.latest.observation,observation);
  assert.equal(history.candidate,undefined);
  assert.ok(history.latest.events.some(e=>e.kind==='operator'&&e.message===observation));
  assert.equal((await state()).desktop,undefined);
  const text=await fs.readFile(path.join(dir,'desktop-selection',run_id+'.json'),'utf8');
  assert.doesNotMatch(text,/123456|focus_changed/);
  assert.equal(seen.length,1);
});

test('平台明确限制时不再续查，允许补记中断前看到的提示，主动取消也不产生候选',async t=>{
  for(const stage of ['restricted','account_abnormal']){
    const {post,seen,idle,control}=await setup(t);
    const {desktop:{run_id}}=await post(start);
    const run=seen.at(-1);
    run.event({type:'progress',stage,message:'本次访问已停止。'});
    await control(run_id,'resume',{},409);
    const report='账号提示异常，页面正在关闭。';
    await control(run_id,'account_abnormal',{observation:report});
    assert.deepEqual(run.controls,['account_abnormal']);
    run.finish({status:'failed',stage:'navigation',message:'页面关闭。'});
    const latest=(await idle()).desktop_history[0].latest;
    assert.equal(latest.stage,stage);
    assert.equal(latest.observation,report);
    await post(start,409);
    assert.equal(seen.length,1);
  }
  const {post,seen,idle,control,state}=await setup(t);
  const {desktop:{run_id}}=await post(start);
  await control(run_id,'cancel');
  assert.deepEqual(seen.at(-1).controls,['cancel']);
  seen.at(-1).finish(result());
  const history=(await idle()).desktop_history[0];
  assert.equal(history.latest.status,'cancelled');
  assert.equal(history.candidate,undefined);
  const observation='账号异常提示一闪，随后窗口没了。';
  await control(run_id,'account_abnormal',{observation});
  const latest=(await state()).desktop_history[0].latest;
  assert.equal(latest.observation,observation);
  assert.equal(latest.status,'cancelled');
  assert.equal(latest.events.at(-1).kind,'operator');
  assert.equal(seen.length,1);
});

test('版本改变时废弃在途结果，之后也无法通过旧回执跳转',async t=>{
  const {post,seen,saved,save,idle,dir}=await setup(t);
  const {desktop:{run_id}}=await post(start);
  saved._generation++; await save();
  seen[0].finish(result());
  assert.equal((await idle()).desktop_history,undefined);
  const row=JSON.parse(await fs.readFile(path.join(dir,'desktop-selection',run_id+'.json'),'utf8'));
  assert.equal(row.stage,'stale'); assert.equal(row.url,undefined);
  await post({...start,action:'purchase_desktop_open',run_id},409);
});

test('收到事后账号异常报告，保留原判断和消耗记录，撤回可用推荐与商品入口',async t=>{
  const {post,seen,idle,dir,state,control,opened}=await setup(t);
  const {desktop:{run_id}}=await post(start);
  seen[0].finish(result());
  assert.equal((await idle()).desktop_history[0].candidate.decision.recommended,true);
  const observation='刚刚扫码后显示账号异常，提示已经消失。';
  await control(run_id,'account_abnormal',{observation});
  const row=(await state()).desktop_history[0];
  assert.equal(row.latest.stage,'account_abnormal');
  assert.equal(row.latest.observation,observation);
  assert.equal(row.candidate,undefined); assert.equal(row.latest.decision,undefined);
  assert.equal(row.latest.url,undefined);
  await post({...start,action:'purchase_desktop_open',run_id},409);
  assert.deepEqual(opened,[]);
  const saved=JSON.parse(await fs.readFile(path.join(dir,'desktop-selection',run_id+'.json'),'utf8'));
  assert.deepEqual(saved.usage,result().usage);
  assert.equal(saved.decision.recommended,true);
  assert.equal(saved.events.at(-1).kind,'operator');
});

test('窗口失焦后补记用户所见，真实上一步、终态和本人原话分别保存并可在清单中找回',async t=>{
  const env=await setup(t);
  const {desktop:{run_id}}=await env.post(start);
  const run=env.seen[0];
  run.event({type:'progress',stage:'search',message:'正在查看搜索栏。'});
  run.event({type:'handoff',stage:'signin',message:'请在原窗口扫码登录。'});
  await env.control(run_id,'resume');
  run.finish({status:'stopped',stage:'focus_changed',message:'原窗口已失去焦点。'});
  await env.idle();
  const observation='我扫码登录好了，但显示账号异常';
  await env.control(run_id,'account_abnormal',{observation});
  const row=(await env.state()).desktop_history[0];
  assert.equal(row.latest.stage,'focus_changed');
  assert.equal(row.observation,observation);
  assert.equal(row.observation_step.stage,'signin');
  assert.equal(row.observation_step.message,'请在原窗口扫码登录。');
  assert.equal(row.latest.events.at(-1).message,observation);
  assert.deepEqual(row.latest.events.at(-1).previous_step,row.observation_step);
  const saved=JSON.parse(await fs.readFile(path.join(env.dir,'desktop-selection',run_id+'.json'),'utf8'));
  assert.equal(saved.events.at(-2).stage,'focus_changed');
  assert.equal(saved.events.at(-1).message,observation);
  assert.deepEqual(saved.events.at(-1).previous_step,saved.events.find(e=>e.stage==='signin'));
  const {fields}=await localPage(env);
  const visible=contents(fields.items.children[0].desktopPanel);
  assert.ok(visible.includes('本人反馈 · '+observation));
  assert.match(visible,/反馈前的最后一步 · 请在原窗口扫码登录。/);
});

test('只有匹配平台和款式的工程判断可展示，凭据、无商品来源和非法目标不能进入选型证据',()=>{
  for(const input of [{url:'https://item.jd.com/100.html?auth=abc'},{url:'https://example.com'},
    {source:'search'},{scope:''},{title:'账号:example'},{variant:''},{stage:'restricted'},{observed_at:'bad'}])
    assert.equal(cleanResult({...result(),...input},'JD').status,'failed');
  const value=result();
  value.decision.variant='另一款';
  value.rows.push({field:'口令',value:'password=abc'});
  const clean=cleanResult(value,'JD');
  assert.equal(clean.decision,undefined);
  assert.equal(clean.rows.length,1);
  assert.equal(cleanResult(result(),'Taobao').status,'failed');
  const invalid={input_tokens:-1,output_tokens:0.75,model_calls:Infinity,private:'private'};
  assert.equal(cleanResult({...result(),usage:invalid},'JD').usage,undefined);
  assert.deepEqual(cleanResult({status:'failed',usage:{...invalid,model_calls:0}},'JD').usage,{model_calls:0});
  const badLayout=result();
  badLayout.decision.layout_estimate.unordered_edges_mm=[25,'3 mm',Infinity];
  assert.equal(cleanResult(badLayout,'JD').decision.layout_estimate,undefined);
});

test('同款的全半角括号、全角字符和空白按工程端相同规则比对，保留商家原文，不能混用不同款或不同链接',async t=>{
  const env=await setup(t);
  const value=result();
  value.variant='标准版（５Ｖ）　 白色';
  value.decision.variant='标准版(5V) 白色';
  assert.equal(cleanResult(value,'JD').decision.status,'conditional');
  for(const other of ['标准版(3V) 白色','标准版(5V) 黑色','标准版(5V) 白色 加配件','标准版(5v) 白色','',null,5]){
    assert.equal(cleanResult({...value,decision:{...value.decision,variant:other}},'JD').decision,undefined);
  }
  assert.equal(cleanResult({...value,decision:{...value.decision,link:'https://item.jd.com/654321.html'}},'JD').decision,undefined);
  await env.post(start);
  env.seen[0].finish(value);
  const candidate=(await env.idle()).desktop_history[0].candidate;
  assert.equal(candidate.variant,value.variant);
  assert.equal(candidate.decision.status,'conditional');
  assert.deepEqual(candidate.decision.layout_estimate.unordered_edges_mm,[12.2,23,29]);
  const {fields}=await localPage(env);
  const output=contents(fields.items.children[0].desktopPanel);
  assert.ok(output.includes(value.variant));
  assert.match(output,/有条件可用/);
  assert.match(output,/粗排参考/);
});

class Node {
  constructor(tag) {
    this.tag=tag; this.children=[]; this.dataset={}; this.textContent=''; this.value='';
    this.isConnected=true; this.className='';
    this.classList={toggle(){},add:n=>{this.className+=' '+n;}};
  }
  get firstChild(){return this.children[0];}
  setAttribute(name,value){this[name]=value;}
  append(...items){this.children.push(...items);}
  prepend(...items){this.children.unshift(...items);}
  replaceChildren(...items){this.children=items;}
  querySelectorAll(selector){
    const matches=n=>selector.split(',').some(s=>s.startsWith('.')?n.className.split(/\s+/).includes(s.slice(1)):s===n.tag);
    return this.children.flatMap(n=>[...(matches(n)?[n]:[]),...n.querySelectorAll(selector)]);
  }
  querySelector(selector){return this.querySelectorAll(selector)[0];}
}
const contents=n=>[n.textContent,...n.children.map(contents)].join(' ');
const batch={action:'purchase_desktop_batch',revision,id,platform:'JD',review_design:false};
const noMatch={type:'result',status:'no_match',stage:'no_match',message:'没有合适款式。'};
async function nextRow(env,n){
  for(let i=0;i<150 && !env.seen[n];i++)await delay(5);
  assert.ok(env.seen[n],'未进入第 '+(n+1)+' 个检索任务');
  return env.seen[n];
}
test('窗口只接受三种模式，旧请求仅开专用窗口，网页不能指定用户窗口句柄、地址或路径',async t=>{
  const env=await setup(t);
  for(const action of [start,batch]){
    for(const browser of ['auto','Edge','Chrome',1,null,['edge'],{mode:'edge'}])
      await env.post({...action,browser},400);
    for(const extra of [{url:product},{hwnd:12},{path:'test'}])
      await env.post({...action,browser:'edge',...extra},400);
  }
  await env.post({action:'purchase_desktop_review',revision,id,browser:'edge'},400);
  await env.post({...start,action:'purchase_desktop_open',run_id:'b'.repeat(32),browser:'edge'},400);
  assert.equal(env.seen.length,0);
  assert.equal((await env.post(start)).desktop.browser,'dedicated');
  assert.equal(env.seen[0].browser,'dedicated');
  env.seen[0].finish(noMatch);
  await env.idle();
});
test('Chrome 续查保持同一显式浏览器，输入保护不会自动换件',async t=>{
  const env=await setup(t);
  for(const stage of ['input_busy','pointer_changed','field_changed','field_focus_changed','query_changed']){
    const plan=(await env.state()).desktop_batches.JD;
    const run=(await env.post({...batch,browser:'chrome',batch_id:plan.resume})).desktop;
    assert.equal(run.browser,'chrome');
    assert.match(run.message,/25 秒.*京东.*Chrome/);
    env.seen.at(-1).finish({status:'stopped',stage,message:'输入位置暂时无法确认。'});
    const next=(await env.idle()).desktop_batches.JD;
    assert.equal(next.browser,'chrome');
    assert.equal(next.resume,run.batch.batch_id);
    assert.deepEqual(next.pending,[0,1,2,3]);
    await env.post({...batch,batch_id:next.resume},409);
  }
  assert.deepEqual(env.seen.map(r=>r.item),[0,0,0,0,0]);
});
async function stopQueuedRow(env,plan,stage,steps,extra={}){
  const row=(await env.post({...batch,browser:'edge',batch_id:plan?.resume,...extra})).desktop;
  const worker=env.seen.at(-1);
  for(const s of steps)worker.event({type:typeof s==='string'?'progress':'handoff',
    stage:typeof s==='string'?s:s.stage,message:'选型进度。'});
  worker.finish({status:'stopped',stage,message:'已中断。'});
  return {row,plan:(await env.idle()).desktop_batches.JD};
}
test('同批重复识别失败只调整续查顺序，不计完成，保留原边界并在其他物料后查回',async t=>{
  const env=await setup(t);
  const first=(await env.post({...batch,browser:'edge'})).desktop;
  env.seen[0].finish(noMatch);
  const second=await nextRow(env,1);
  second.event({type:'progress',stage:'search_sent',message:'已提交搜索。'});
  second.event({type:'progress',stage:'shortlist',message:'已进入比较。'});
  second.finish({status:'stopped',stage:'changes',message:'商品列表变化。'});
  let plan=(await env.idle()).desktop_batches.JD;
  assert.deepEqual(plan.pending,[1,2,3]);
  ({plan}=await stopQueuedRow(env,plan,'timeout',['search_focus']));
  assert.deepEqual(plan.pending,[1,2,3]);
  ({plan}=await stopQueuedRow(env,plan,'edge_ambiguous',['resume_results','shortlist','opening','identity_check','compare_next']));
  assert.equal(plan.deferred,1);
  assert.deepEqual(plan.pending,[2,3,1]);assert.deepEqual(plan.completed,[0]);
  assert.equal(plan.resume,first.batch.batch_id);assert.equal(plan.full_order,true);
  assert.equal(plan.checked,1);assert.equal(plan.accepted,0);
  assert.equal(plan.browser,'edge');assert.equal(plan.review_design,false);
  const {fields}=await localPage(env);
  assert.match(fields.desktopSummary.textContent,/舵机.*仍待查.*最后再查这件/);
  assert.equal(env.seen.length,4);
  const resumed=(await env.post({...batch,browser:'edge',batch_id:plan.resume})).desktop;
  assert.deepEqual(resumed.batch.items,[0,2,3,1]);
  assert.equal(resumed.batch.position,2);assert.equal(resumed.batch.total,4);
  assert.equal(resumed.batch.batch_id,first.batch.batch_id);
  env.seen[4].finish(noMatch);
  (await nextRow(env,5)).finish(noMatch);
  const last=await nextRow(env,6);
  assert.equal(last.item,1);
  last.event({type:'progress',stage:'choose',message:'选款。'});
  last.finish({status:'stopped',stage:'different_variant',message:'款式变化。'});
  plan=(await env.idle()).desktop_batches.JD;
  assert.deepEqual(plan.pending,[1]);assert.deepEqual(plan.completed,[0,2,3]);
  assert.equal(plan.deferred,undefined);assert.equal(plan.checked,3);
  assert.deepEqual(env.seen.map(r=>r.item),[0,1,1,1,2,3,1]);
});
test('有界调整只在本批子集内生效，剩余都实际查过就不再轮转',async t=>{
  const env=await setup(t);
  let {plan}=await stopQueuedRow(env,null,'different_variant',['choose'],{items:[0,2]});
  ({plan}=await stopQueuedRow(env,plan,'edge_scope',['shortlist','opening']));
  assert.equal(plan.deferred,0);assert.equal(plan.full_order,false);
  assert.deepEqual(plan.pending,[2,0]);assert.deepEqual(plan.completed,[]);
  ({plan}=await stopQueuedRow(env,plan,'changes',['search_sent']));
  ({plan}=await stopQueuedRow(env,plan,'edge_ambiguous',['opening']));
  assert.equal(plan.deferred,undefined);assert.deepEqual(plan.pending,[2,0]);
  assert.equal(plan.full_order,false);
  assert.deepEqual(env.seen.map(r=>r.item),[0,0,2,2]);
});
test('未提交、登录验证、安全中断、主动暂停或网站限制不能触发移到末尾',async t=>{
  const env=await setup(t);
  let {plan}=await stopQueuedRow(env,null,'edge_scope',['search_sent']);
  for(const [stage,steps] of [['edge_ambiguous',['search_focus','submit']],
      ['changes',[{stage:'verification'},'shortlist']],['verification',['opening']],
      ['signin',['search_sent']],['target_changed',['shortlist']],['user_input',['opening']]]){
    ({plan}=await stopQueuedRow(env,plan,stage,steps));
    assert.equal(plan.deferred,undefined);assert.equal(plan.pending[0],0);
  }
  const active=(await env.post({...batch,browser:'edge',batch_id:plan.resume})).desktop;
  await env.control(active.run_id,'pause');
  env.seen.at(-1).event({type:'progress',stage:'shortlist',message:'已进入比较。'});
  env.seen.at(-1).finish({status:'stopped',stage:'changes',message:'识别中断。'});
  plan=(await env.idle()).desktop_batches.JD;
  assert.equal(plan.deferred,undefined);assert.equal(plan.pending[0],0);
  ({plan}=await stopQueuedRow(env,plan,'restricted',['opening']));
  assert.equal(plan.blocked,true);assert.equal(plan.deferred,undefined);assert.deepEqual(plan.pending,[]);
});

test('跨平台只补查未选定的行，已确认设计采用项与新推荐分别计数',async t=>{
  const env=await setup(t);
  await env.post({...start,browser:'edge'});
  env.seen[0].finish({...result(),stage:'assessed'});
  const next=(await env.idle()).desktop_batches.Taobao;
  assert.deepEqual(next.pending,[1,2,3]);
  assert.equal(next.accepted,1);
  assert.equal(next.checked,0);
  assert.equal(next.unresolved,3);
  await env.post({...batch,browser:'chrome',platform:'Taobao',items:[1]});
  assert.equal(env.seen[1].item,1);
  env.seen[1].finish(noMatch);
  const done=(await env.idle()).desktop_batches.Taobao;
  assert.equal(done.checked,1);
  assert.equal(done.accepted,1);
  assert.equal(done.unresolved,3);
});
test('Edge 未就绪或回退无法确认时整单中断，续查须明确模式，全程不自动另开窗口',async t=>{
  const env=await setup(t);
  const args={...batch,browser:'edge'};
  const first=(await env.post({...args,items:[0,1]})).desktop;
  assert.equal(first.browser,'edge');
  assert.match(first.message,/25 秒.*京东.*Edge/);
  env.seen[0].finish({status:'stopped',stage:'edge_not_ready',message:'未找到前台京东首页。'});
  const stopped=await env.idle(),plan=stopped.desktop_batches.JD;
  assert.equal(stopped.desktop_history[0].latest.browser,'edge');
  assert.equal(plan.browser,'edge');
  assert.equal(plan.resume,first.batch.batch_id);
  assert.deepEqual(plan.pending,[0,1]);
  await env.post({...batch,batch_id:plan.resume},409);
  assert.equal(env.seen.length,1);
  await env.post({...args,batch_id:plan.resume});
  env.seen[1].finish(noMatch);
  const second=await nextRow(env,2);
  assert.deepEqual(env.seen[1].controls,['next']);
  assert.deepEqual(env.seen.map(s=>s.browser),['edge','edge','edge']);
  second.finish({status:'stopped',stage:'return_unconfirmed',message:'未确认已返回原商城。'});
  assert.deepEqual((await env.idle()).desktop_batches.JD.pending,[1]);
  assert.deepEqual(env.opened,[]);
});
test('整单只查合格行，复用窗口，缺证继续，完成后不能重复提交或注入行号',async t=>{
  const env=await setup(t);
  env.saved.purchase.items[1].specified='原款';
  env.saved.purchase.items[2].quantity='0 只';
  await env.save();
  const initial=(await env.state()).desktop_batches.JD;
  assert.deepEqual(initial.pending,[0,3]);
  for(const extra of [{item:2},{items:[2,2]},{items:[3,0]},{items:[]},{url:product},{review_design:'false'},{batch_id:''}])
    await env.post({...batch,...extra},400);
  await env.post({...batch,items:[2]},409);
  const first=(await env.post(batch)).desktop;
  assert.equal(first.batch.position,1);
  assert.equal(first.batch.total,2);
  await env.post(batch,409);
  await env.post(start,409);
  env.seen[0].finish({status:'stopped',stage:'unconfirmed',message:'款式未确认。'});
  const second=await nextRow(env,1);
  assert.equal(second.item,3);
  assert.deepEqual(env.seen[0].controls,['next']);
  const active=(await env.state()).desktop;
  assert.equal(active.batch.position,2);
  assert.equal(active.batch.batch_id,first.batch.batch_id);
  second.finish(result());
  const final=await env.idle();
  assert.equal(final.desktop_history[0].latest.stage,'unconfirmed');
  assert.equal(final.desktop_history[3].latest.decision.recommended,true);
  assert.deepEqual(second.controls,['return_home']);
  assert.equal(final.desktop_batches.JD.last.status,'complete');
  assert.deepEqual(final.desktop_batches.JD.pending,[]);
  assert.deepEqual(final.desktop_batches.Taobao.pending,[0,3]);
  await env.post(batch,409);
  assert.equal(env.seen.length,2);
});
test('自备和明确有库存的物料保留在清单，不因为其他配件需自备或原料共用而跳过本件',async t=>{
  const env=await setup(t),items=env.saved.purchase.items;
  items[0].quantity='自备1枚';
  items[1].detail='库存已足够，不另购。';
  items[2].detail='优先自备，缺少则买一件。';
  items[3].detail='需自备扳手。同卷共用原料，不重复采购。';
  await env.save();
  const state=await env.state();
  assert.deepEqual(state.desktop_batches.JD.pending,[2,3]);
  assert.equal(state.purchase.items.length,4);
  await env.post({...batch,items:[0,2]},409);
  assert.equal(env.seen.length,0);
});
test('用户已有的单件不重复检索，仍需补买、有其他配件或数量不明时保留',async t=>{
  const env=await setup(t),items=env.saved.purchase.items;
  for(const [index,detail] of ['用户已有，不重复采购。','用户已有，机外放置。','用户已有，需再买一件。','用户已有电源，需接头。'].entries()){
    items[index].quantity='1只';
    items[index].detail=detail;
  }
  await env.save();
  assert.deepEqual((await env.state()).desktop_batches.JD.pending,[2,3]);
  items[1].quantity='2台';
  await env.save();
  assert.deepEqual((await env.state()).desktop_batches.JD.pending,[1,2,3]);
  assert.equal(env.seen.length,0);
});
test('指定范围只能缩小待查集合，暂停后严格续查原集合，其他物料另行发起',async t=>{
  const env=await setup(t);
  const first=(await env.post({...batch,items:[0,2]})).desktop;
  assert.deepEqual(first.batch.items,[0,2]);
  await env.control(first.run_id,'pause');
  env.seen[0].finish(noMatch);
  const order=(await env.idle()).desktop_batches.JD;
  assert.deepEqual(order.pending,[2]);
  await env.post({...batch,batch_id:order.resume,items:[1]},400);
  await env.post({...batch,items:[1]},409);
  await env.post({...batch,batch_id:order.resume});
  assert.equal(env.seen[1].item,2);
  env.seen[1].finish(noMatch);
  assert.deepEqual((await env.idle()).desktop_batches.JD.pending,[1,3]);
});
test('首轮跳过单件的有效判断，过期、较新失败和其他平台历史不冒充本轮结果',async t=>{
  const env=await setup(t);
  for(const [i,output] of [[0,result()],[1,{...result(),observed_at:new Date(Date.now()-25*3600000).toISOString()}],
      [2,result()],[2,noMatch]]){
    await env.post({...start,item:i});
    env.seen.at(-1).finish(output);await env.idle();
  }
  const state=await env.state();
  assert.deepEqual(state.desktop_batches.JD.pending,[1,2,3]);
  assert.deepEqual(state.desktop_batches.Taobao.pending,[0,1,2,3]);
});
test('查完本件暂停，需原批次显式续查，取消立即停且不自动续跑',async t=>{
  const env=await setup(t);
  const first=(await env.post(batch)).desktop;
  const paused=await env.control(first.run_id,'pause');
  assert.equal(paused.desktop.batch.pausing,true);
  env.seen[0].finish(noMatch);
  const state=await env.idle(),order=state.desktop_batches.JD;
  assert.equal(order.resume,first.batch.batch_id);assert.equal(order.last.status,'paused');
  assert.deepEqual(order.pending,[1,2,3]);
  assert.deepEqual(env.seen[0].controls,['finish']);
  assert.equal(env.seen.length,1);
  await env.post(batch,409);
  await env.post({...batch,batch_id:'f'.repeat(32)},409);
  const second=(await env.post({...batch,batch_id:order.resume})).desktop;
  assert.equal(second.item,1);assert.equal(second.batch.position,2);
  await env.control(second.run_id,'cancel');
  env.seen[1].finish(result());
  const final=await env.idle();
  assert.equal(final.desktop_batches.JD.last.status,'cancelled');
  assert.equal(final.desktop_batches.JD.resume,undefined);assert.equal(env.seen.length,2);
  assert.equal(final.desktop_history[1].candidate,undefined);
});
test('平台风险停止整单，不能重试本平台，版本切换中丢弃所有在途数据',async t=>{
  const env=await setup(t);
  await env.post(batch);
  env.seen[0].event({type:'progress',stage:'restricted',message:'访问受限，已停。'});
  env.seen[0].finish(result());
  const final=await env.idle();
  assert.equal(final.desktop_batches.JD.blocked,true);
  assert.equal(final.desktop_batches.Taobao.blocked,false);
  assert.deepEqual(env.seen[0].controls,['account_abnormal','finish']);
  await env.post(batch,409);assert.equal(env.seen.length,1);
  await env.post({...batch,platform:'Taobao'});
  env.saved._generation++;
  await env.save();
  env.seen[1].finish(noMatch);
  const changed=await env.idle();
  assert.equal(changed.desktop_history,undefined);
  assert.equal(env.seen.length,2);
});
test('受限期间同平台各入口共享最长等待时间，版本变化不会解锁，其他商城仍可用',async t=>{
  const env=await setup(t);
  const before=Date.now(),hours=2;
  await env.post({...start,browser:'chrome'});
  env.seen[0].finish({status:'stopped',stage:'restricted',retry_after_seconds:hours*3600,message:'请稍后再试。'});
  const state=await env.idle();
  assert.ok(Date.parse(state.desktop_batches.JD.retry_after)-before>=hours*3600000-1000);
  assert.equal(state.desktop_batches.JD.needs_account_check,false);
  assert.equal(state.desktop_batches.Taobao.blocked,false);
  await env.post({...start,browser:'edge'},409);
  await env.post({...start,action:'purchase_open',candidate:-1},409);
  await env.post({...start,action:'purchase_visual',platform:undefined},409);
  await env.post({...batch,browser:'edge'},409);
  const newId='b'.repeat(32),v={revision:1,id:newId};
  env.saved.revision=env.view.revision=env.sheet.revision=env.saved.purchase.revision=1;
  env.sheet.id=newId;
  await env.save();
  const next=await env.state();
  assert.equal(next.desktop_history,undefined);
  assert.equal(next.desktop_batches.JD.blocked,true);
  await env.post({...start,...v},409);
  await env.post({...batch,...v},409);
  await env.post({...batch,...v,platform:'Taobao',browser:'edge',items:[0]});
  env.seen.at(-1).finish(noMatch);await env.idle();
  assert.deepEqual(env.seen.map(r=>r.platform),['JD','Taobao']);
});
test('等待结束后先试查一件，明确账号异常仍需单独核实，普通未命中不触发限制',async t=>{
  for(const stage of ['restricted','account_abnormal']){
    const env=await setup(t);
    const run=(await env.post(start)).desktop;
    env.seen[0].finish({status:'stopped',stage,message:'请稍后再试。'});
    await env.idle();
    const file=path.join(env.dir,'desktop-selection',run.run_id+'.json');
    const data=JSON.parse(await fs.readFile(file,'utf8'));
    data.started_at=data.finished_at=new Date(Date.now()-61*60*1000).toISOString();
    data.events.forEach(e=>e.at=data.started_at);
    await fs.writeFile(file,JSON.stringify(data));
    const plan=(await env.state()).desktop_batches.JD;
    assert.equal(plan.retry_after,undefined);
    if(stage==='restricted'){
      assert.equal(plan.probe,true);
      await env.post(batch);
      env.seen.at(-1).finish(noMatch);
      const paused=(await env.idle()).desktop_batches.JD;
      assert.equal(paused.last.status,'paused');
      assert.equal(paused.blocked,false);
      assert.equal(env.seen.length,2);
    }else{
      assert.equal(plan.needs_account_check,true);
      await env.post(batch,409);
      await env.post(start);
      env.seen.at(-1).finish({...result(),stage:'assessed'});
      const normal=(await env.idle()).desktop_batches.JD;
      assert.equal(normal.blocked,false);
      assert.equal(normal.probe,false);
    }
  }
});
test('补查中断行后恢复原整单的进度和可复核项',async t=>{
 for(const picked of [false,true]) {
  let plans=0;
  const env=await setup(t,{planDesktop:async()=>{plans++;return {status:'hold',message:'本地核查。'};}});
  const first=(await env.post({...batch,items:[0,2,3],review_design:true})).desktop;
  env.seen[0].finish(noMatch);
  (await nextRow(env,1)).finish({status:'stopped',stage:'return_unconfirmed',message:'回退未确认。'});
  await env.idle();
  await env.post({...start,item:2});
  env.seen[2].finish(picked?{...result(),stage:'assessed'}:noMatch);
  const part=(await env.idle()).desktop_batches.JD;
  assert.deepEqual(part.pending,[3]);
  assert.deepEqual(part.completed,[0,2]);
  const last=(await env.post({...batch,batch_id:first.batch.batch_id,review_design:true})).desktop;
  assert.equal(last.batch.position,3);
  env.seen.at(-1).finish(noMatch);
  await env.idle();
  assert.equal(plans,Number(picked));
 }
});
test('临时限制等待结束后，单件试查仍沿用原先限定的批次',async t=>{
 const env=await setup(t);
 const first=(await env.post({...batch,items:[0,2]})).desktop;
 env.seen[0].finish({status:'stopped',stage:'restricted',message:'暂时受限。'});
 await env.idle();
 const file=path.join(env.dir,'desktop-selection',first.run_id+'.json');
 const data=JSON.parse(await fs.readFile(file,'utf8'));
 data.started_at=data.finished_at=new Date(Date.now()-7200000).toISOString();
 data.events.forEach(e=>e.at=data.started_at);
 await fs.writeFile(file,JSON.stringify(data));
 await env.post(start);
 env.seen[1].finish({...result(),stage:'assessed'});
 const next=(await env.idle()).desktop_batches.JD;
 assert.equal(next.resume,first.batch.batch_id);
 assert.deepEqual(next.pending,[2]);
 assert.equal(next.full_order,false);
});
test('风控最终回执与换版或取消同时到达时不得丢失',async t=>{
 for(const mode of ['changed','cancel']){
  const env=await setup(t);
  const first=(await env.post(batch)).desktop;
  if(mode==='changed'){env.saved._generation++;await env.save();}
  else await env.control(first.run_id,'cancel');
  env.seen[0].finish({status:'stopped',stage:'restricted',retry_after_seconds:7200,message:'暂时限制。'});
  const next=(await env.idle()).desktop_batches.JD;
  assert.equal(next.blocked,true);
  assert.ok(Date.parse(next.retry_after)>Date.now()+7100000);
  await env.post(start,409);
 }
});

test('整单默认复核，按可信计划绑定原版，手动复核无依据保留原设计，无需重新发起采购',async t=>{
  let plan={status:'ready',plan_id:'2'.repeat(64),items:[0]},calls=[];
  const env=await setup(t,{planDesktop:async()=>plan,onInvoke:async argv=>{
    calls.push(argv);return {project,status:'waiting',revision,message:'请确认外观。'};
  }});
  env.saved.purchase.items.slice(1).forEach(r=>r.specified=true);
  await env.save();
  await env.post({...batch,review_design:undefined});
  env.seen[0].finish(result());
  const state=await env.idle();
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].slice(0,-1),['--project','.runs/m1/trial','--revision','0',
    '--request-id','desktop-'+plan.plan_id,'m1','ask','--']);
  assert.match(calls[0].at(-1),/不重复检索/);
  assert.equal(state.desktop_review.status,'hold');
  assert.match(state.desktop_review.message,/确认外观/);
  plan={status:'hold',message:'没有可调整的工程。'};
  const manual={action:'purchase_desktop_review',id,revision};
  await env.post({...manual,plan_id:'3'.repeat(64)},400);
  await env.post(manual);
  assert.match((await env.idle()).desktop_review.message,/没有可调整的工程/);
  assert.equal(calls.length,1);assert.equal(env.seen.length,1);
});

function optionOnly(){
  const variant='尺寸 20×18×12mm 材质 ABS',summary='仅回读所选规格，暂缓选用。';
  const event={...result(),stage:'assessed',variant,heading:'',rows:[],message:summary,
    decision:{status:'hold',recommended:false,summary,variant,link:product}};
  const option_reference={source:'selected_option',label:variant,figure_id:'f'.repeat(64),group_id:'b'.repeat(64),
    index:2,count:4,marker:'check',rows:[{field:'尺寸',value:'20×18×12mm'},{field:'材质',value:'ABS'}]};
  return {...event,reviewed:[{...event,summary,option_reference}]};
}
test('规格选项只保留原文、索引与来源，拒绝错款、伪造、超期、混入正式参数或未完成的记录',()=>{
  const event=optionOnly(),row=event.reviewed[0],ref=row.option_reference;
  const saved=cleanResult(event,'JD');
  assert.deepEqual(saved.reviewed[0].option_reference,ref);
  assert.equal(saved.option_reference,undefined);
  for(const r of [saved,saved.reviewed[0]]){
    assert.deepEqual(r.rows,[]);assert.equal(r.heading,undefined);
  }
  assert.equal(saved.reviewed[0].verified,false);
  assert.equal(saved.reviewed[0].recommended,false);
  assert.equal(saved.decision.recommended,false);
  assert.deepEqual(cleanResult(saved,'JD').reviewed[0].option_reference,ref);
  const read=(edits={},line={},root={})=>cleanResult({...event,...root,
    reviewed:[{...row,...line,option_reference:{...ref,...edits}}]},'JD').reviewed?.[0]?.option_reference;
  for(const edits of [{source:'title'},{label:row.variant+' '},{label:row.variant.replace('mm','MM')},
      {index:0},{index:5},{index:1.1},{count:1},{count:17},{count:'4'},{marker:'shape'},
      {figure_id:'a'.repeat(63)},{group_id:false},{rows:[]},{rows:[null]},
      {rows:[{field:'尺寸',value:'20×18×12 mm'}]},{rows:[{field:'材质',value:'abs'}]},
      {rows:[...ref.rows,ref.rows[0]]},{rows:[{...ref.rows[0],verified:true}]},{recommended:true}])
    assert.equal(read(edits),undefined);
  for(const line of [{rows:undefined},{rows:result().rows},{heading:row.variant},{variant:row.variant+' '},
    {scope:'8'.repeat(64)},{observed_at:new Date(Date.now()-90000000).toISOString()}])
    assert.equal(read({},line),undefined);
  for(const root of [{status:'stopped',stage:'unconfirmed'},{status:'stopped',stage:'review_limit'},
    {stage:'reviewed'},{stage:'private'},{stage:'restricted'},{observation:'账号异常'},{source:'title'}])
    assert.equal(read({},{},root),undefined);
  for(const marker of ['border','fill'])assert.equal(read({marker}).marker,marker);
});
test('仅规格文字也能触发本地试排复查，Python 没有确认的凭据不会进入设计或推荐计数',async t=>{
  for(const allow of [false,true]){
    let plans=0,calls=0;
    const plan_id='b'.repeat(64);
    const env=await setup(t,{homeReceipt:{ready:true},planDesktop:async()=>{
      plans++;
      return allow?{status:'ready',items:[0],option_items:[0],parts:[],sources:[],plan_id}:
        {status:'hold',message:'未通过同款原文复核。'};
    },onInvoke:async argv=>{
      calls++;
      assert.equal(argv[5],'desktop-'+plan_id);
      assert.doesNotMatch(argv.join(' '),/20×18×12mm/);
      return {project,status:'waiting',revision,message:'保留试排。'};
    }});
    await env.post({...batch,browser:'edge',items:[0],review_design:true});
    env.seen[0].finish(optionOnly());
    const state=await env.idle();
    assert.equal(plans,1);assert.equal(calls,Number(allow));
    assert.equal(state.desktop_history[0].latest.can_review,true);
    assert.equal(state.desktop_batches.JD.checked,1);
    assert.equal(state.desktop_batches.JD.accepted,0);assert.equal(state.desktop_batches.JD.carried,0);
    assert.equal(state.desktop_batches.JD.unresolved,4);
    const {fields}=await localPage(env);
    const panel=fields.items.children[0].desktopPanel;
    assert.equal(panel.querySelectorAll('.option-reference').length,1);
    const note=contents(panel.querySelector('.option-reference'));
    assert.match(note,/已选规格原文，仅供试排，未实测/);
    assert.match(note,/第 2 项，共 4 项/);assert.match(note,/尺寸 · 20×18×12mm/);
    assert.doesNotMatch(contents(panel),/已选定|可购买|商家标注吻合|工程规格符合/);
    assert.doesNotMatch(contents(panel),/f{64}|b{64}/);
    assert.deepEqual(state.desktop_history[0].candidate.rows,[]);
    const file=path.join(env.dir,'desktop-selection',state.desktop_history[0].latest.run_id+'.json');
    const raw=JSON.parse(await fs.readFile(file,'utf8'));
    assert.deepEqual(raw.reviewed[0].option_reference,optionOnly().reviewed[0].option_reference);
    assert.equal(raw.heading,undefined);
  }
});
test('仅试排记录在只比选、整批中断、错款、回执时间不匹配时均不触发自动设计',async t=>{
  for(const mode of ['compare','interrupted','mismatch','old']){
    let plans=0;
    const env=await setup(t,{planDesktop:async()=>{plans++;return {status:'hold'};}});
    await env.post({...batch,items:mode==='interrupted'?[0,1]:[0],review_design:mode!=='compare'});
    const event=optionOnly();
    if(mode==='mismatch')event.reviewed[0].option_reference.label='另一款';
    if(mode==='old')event.reviewed[0].observed_at=new Date(Date.now()-600000).toISOString();
    env.seen[0].finish(event);
    if(mode==='interrupted')(await nextRow(env,1)).finish({status:'stopped',stage:'private',message:'已安全停止。'});
    const state=await env.idle();
    assert.equal(plans,0);
    assert.equal(state.desktop_history[0].latest.can_review,['compare','interrupted'].includes(mode));
    assert.equal(state.desktop_batches.JD.accepted,0);
    assert.deepEqual(env.seen.at(-1).controls,[mode==='interrupted'?'finish':'return_home']);
  }
});

test('中途丢失后续候选时，先让本地计划重验证据，不用页面文字推断推荐',async t=>{
  for(const allow of [false,true]){
    let plans=0,calls=0;
    const env=await setup(t,{homeReceipt:{ready:true},planDesktop:async()=>{
      plans++;
      return allow?{status:'ready',plan_id:'4'.repeat(64),items:[3],parts:[]}:{status:'hold',message:'没有独立记录。'};
    },onInvoke:async()=>{calls++;return {project,status:'waiting',revision,message:'等待复核。'};}});
    env.saved.purchase.items.slice(0,3).forEach(r=>r.specified=true);
    await env.save();
    await env.post({...batch,review_design:true,browser:'edge'});
    const reviewed={...result(),summary:'已回读当前款式。',heading:'5 V 焊针版'};
    env.seen[0].finish({status:'stopped',stage:'unconfirmed',scope,message:'后续款式未确认。',reviewed:[reviewed]});
    const view=await env.idle();
    assert.equal(view.desktop_history[3].latest.can_review,true);
    assert.equal(view.desktop_history[3].candidate,undefined);
    assert.equal(view.desktop_batches.JD.accepted,0);
    assert.equal(plans,1);
    assert.equal(calls,Number(allow));
    assert.equal(env.seen.length,1);
  }
});
test('第 4 至 6 个已读款式也能回看，旧清单只计历史且不能拿来打开商品或供设计采用',async t=>{
  const env=await setup(t);
  const {desktop:{run_id}}=await env.post(start);
  const sample=result();
  const reviewed=Array.from({length:6},(_,i)=>({...sample,variant:'试验款'+i,
    url:'https://item.jd.com/'+(1100+i)+'.html',summary:'仅供比较。'}));
  env.seen[0].finish({...sample,stage:'assessed',reviewed});
  const state=await env.idle();
  assert.equal(state.desktop_history[0].latest.reviewed.length,6);
  const open={...start,action:'purchase_desktop_open',run_id,review_index:5};
  await env.post(open);
  assert.deepEqual(env.opened,[reviewed[5].url]);
  env.sheet.id='b'.repeat(32);
  const next=await env.state();
  assert.equal(next.desktop_history,undefined);
  assert.equal(next.desktop_archive[0].JD.variants.length,6);
  assert.equal(next.desktop_batches.JD.accepted,0);
  assert.doesNotMatch(JSON.stringify(next.desktop_archive),/https|1105|recommended|run_id/);
  await env.post({...open,id:env.sheet.id},409);
  env.saved.purchase.items[0].part='different';
  await env.save();
  assert.equal((await env.state()).desktop_archive,undefined);
});
test('采购清单把程序引脚和可调整条件单列，保留用户要求',async t=>{
  const env=await setup(t);
  Object.assign(env.sheet.items[0],{criteria:['用户要求 5 V','逻辑电平 3.3 V','支持某语言'],
    criteria_origins:['fixed','design','adjustable'],mounting_note:'程序引脚要求 · GPIO15'});
  const {fields}=await localPage(env);
  const text=contents(fields.items.children[0]);
  assert.match(text,/固定要求 · 用户要求 5 V/);
  assert.match(text,/当前接线与程序安排/);
  assert.match(text,/当前方案 · 逻辑电平 3.3 V/);
  assert.match(text,/可随设计调整 · 支持某语言/);
  assert.doesNotMatch(text,/筛选条件 · 用户要求 5 V、逻辑/);
});
test('只在同一桌面进程确认回到首页并正常退出后允许下一轮',async()=>{
  const {PassThrough}=require('node:stream'),{EventEmitter}=require('node:events');
  const workerFile=require.resolve('../tools/desktop-workbench.cjs'),src=await fs.readFile(workerFile,'utf8');
  const workerRequire=require('node:module').createRequire(workerFile);
  const ok={type:'returned',stage:'home_ready'};
  for(const [receipt,code,ready,browser='edge'] of [[ok,0,true],[ok,0,true,'dedicated'],[ok,3,false],[null,0,false],
      [{type:'return_failed',stage:'restricted',retry_after_seconds:7200},3,false]]){
    const child=Object.assign(new EventEmitter(),{stdout:new PassThrough(),stdin:new PassThrough(),exitCode:null});
    const context={module:{exports:{}},__dirname:path.dirname(workerFile),setTimeout,clearTimeout,
      process:{env:{ZHIZAO_PYTHON:'mock-only'}},
      require:name=>name==='node:child_process'?{spawn:()=>child}:workerRequire(name)};
    require('node:vm').runInNewContext(src,context);
    const handle=context.module.exports.launch({folder:'trial',revision,id,item:0,browser,platform:'JD',batch:true});
    child.stdout.write(JSON.stringify(result())+'\n');
    await handle.done;
    const done=handle.finish(true);
    assert.equal(JSON.parse(child.stdin.read().toString()).command,'return_home');
    if(receipt)child.stdout.write(JSON.stringify(receipt)+'\n');
    child.stdout.end();
    child.emit('close',code);
    const outcome=await done;
    assert.equal(outcome?.ready===true,ready);
    if(receipt?.stage==='restricted')assert.equal(outcome.retry_after_seconds,7200);
  }
});

// A real HTTP workbench and purchase-page script with a deterministic,
// isolated publication boundary. The fake worker never touches a browser.
async function revisionFixture(t,{receipt={ready:true},samePlan=false,offline=false,resize=false}={}){
  let n=0;
  const env=await setup(t,{homeReceipt:receipt,
    planDesktop:async({revision})=>({status:'ready',plan_id:(samePlan?'3':String(revision+3)).repeat(64),items:[revision]}),
    onInvoke:async(argv,view,saved,save)=>{
      assert.equal(argv[3],String(n));
      assert.equal(argv[6],'m1');
      n++;
      const key=String(n+3).repeat(32);
      saved.revision=saved.purchase.revision=view.revision=n;
      saved._generation++;
      saved.purchase.offline=offline;
      saved.purchase.items[n].specified=false;
      view.purchase={...view.purchase,revision:n,id:key,items:view.purchase.items.map((row,index)=>({
        ...row,...(resize && index===1?{reservation_mm:[18,21,30]}:{}),
        ...(index<n?{desktop_design:{adopted:true,recommended:true,checked_revision:n,revision:index,
          observed_at:new Date().toISOString(),variant:'本版复核保留'}}:{})
      }))};
      await save();
      return {project,status:'published',revision:n};
    }});
  env.saved.purchase.items.slice(1).forEach(raw=>raw.specified=true);
  await env.save();
  return {...env,publications:()=>n};
}
test('采购页面跟随原批次 r000 → r001 → r002，只查新版新增项，复核两轮后停止',async t=>{
  const env=await revisionFixture(t);
  const {fields,next}=await localPage(env);
  fields.desktopBrowser.value='chrome';
  fields.desktopBrowser.onchange();
  fields.desktopAuto.checked=true;
  const button=fields.desktopBatchActions.querySelectorAll('button').find(b=>b.dataset.desktopBatch==='JD');
  const work=button.onclick({isTrusted:true});
  await next();
  assert.equal(env.seen[0].browser,'chrome');
  env.seen[0].finish({...result(),stage:'assessed'});
  const newer=await nextRow(env,1);
  assert.deepEqual(env.seen[0].controls,['return_home']);
  assert.equal(newer.revision,1);
  assert.equal(newer.item,1);
  assert.equal(newer.browser,'chrome');
  assert.equal(newer.platform,'JD');
  assert.equal(newer.id,'4'.repeat(32));
  await next();
  for(let i=0;i<60 && !fields.version.textContent.includes('r001');i++)await delay(5);
  assert.match(fields.version.textContent,/r001/);
  assert.match(fields.desktopSummary.textContent,/新版沿用 1 件/);
  assert.equal((await env.progress()).busy,true);
  await env.post({...batch,revision:1,id:newer.id},409);
  newer.finish({...result(),stage:'assessed'});
  const state=await env.idle();
  await next();await work;
  assert.match(fields.version.textContent,/r002/);
  assert.match(fields.desktopSummary.textContent,/新版沿用 2 件/);
  assert.equal(state.desktop_review.status,'published');
  assert.equal(state.desktop_review.round,2);
  assert.equal(state.desktop_review.origin_id,id);
  assert.equal(state.desktop_review.result_id,'5'.repeat(32));
  assert.match(state.desktop_review.message,/两轮/);
  assert.deepEqual(state.desktop_batches.JD.pending,[2]);
  assert.deepEqual(env.seen.map(run=>run.item),[0,1]);
  assert.equal(env.publications(),2);
});
test('没有回到首页、平台受限、或新版为离线单时仍可复核，禁止自动启动新浏览器',async t=>{
  for(const opts of [{receipt:{ready:false}},{receipt:{ready:false,stage:'restricted',message:'访问频繁'}},
      {receipt:null},{offline:true}]){
    const env=await revisionFixture(t,opts);
    await env.post({...batch,review_design:true,browser:'edge'});
    env.seen[0].finish({...result(),stage:'assessed'});
    const state=await env.idle();
    assert.equal(env.publications(),1);
    assert.equal(env.seen.length,1);
    assert.equal(state.desktop_review.status,'published');
    if(opts.receipt?.stage==='restricted')assert.equal(state.desktop_batches.JD.blocked,true);
  }
});
test('未能选定的旧行继续显示，只有安装空间改变才在改版后自动补查原行',async t=>{
  for(const resize of [false,true]){
    const env=await revisionFixture(t,{resize});
    env.saved.purchase.items[1].specified=false;
    await env.save();
    await env.post({...batch,review_design:true,browser:'edge'});
    env.seen[0].finish({...result(),stage:'assessed'});
    (await nextRow(env,1)).finish(noMatch);
    if(resize){
      const next=await nextRow(env,2);
      assert.equal(next.item,1);
      assert.equal(next.revision,1);
      next.finish(noMatch);
    }
    const state=await env.idle();
    assert.equal(env.seen.length,resize?3:2);
    assert.equal(state.desktop_batches.JD.carried,1);
    assert.equal(state.desktop_batches.JD.unresolved,1);
    assert.equal(env.publications(),1);
  }
});
test('跨版补查不重复同平台较早批次已查且条件未变的行',async t=>{
  const env=await revisionFixture(t);
  env.saved.purchase.items[1].specified=false;
  await env.save();
  await env.post({...batch,items:[1]});
  env.seen[0].finish(noMatch);
  await env.idle();
  await env.post({...batch,review_design:true,browser:'edge'});
  env.seen[1].finish({...result(),stage:'assessed'});
  for(let n=0;n<100 && (await env.progress()).busy && env.seen.length===2;n++)await delay(8);
  if(env.seen[2])env.seen[2].finish(noMatch);
  const state=await env.idle();
  assert.equal(env.publications(),1);
  assert.deepEqual(env.seen.map(s=>s.item),[1,0]);
  assert.equal(state.desktop_batches.JD.unresolved,1);
});
test('等待结束后，旧的商品观察不算本次探测成功',async t=>{
 const env=await setup(t);
 const run=(await env.post(start)).desktop;
 env.seen[0].finish({status:'stopped',stage:'restricted',message:'暂时受限。'});
 await env.idle();
 const file=path.join(env.dir,'desktop-selection',run.run_id+'.json');
 const data=JSON.parse(await fs.readFile(file,'utf8'));
 data.started_at=data.finished_at=new Date(Date.now()-7200000).toISOString();
 data.events.forEach(e=>e.at=data.started_at);
 await fs.writeFile(file,JSON.stringify(data));
 await env.post({...batch,items:[0,1]});
 env.seen[1].finish({...result(),stage:'assessed',observed_at:new Date(Date.now()-10800000).toISOString()});
 for(let n=0;n<100 && (await env.progress()).busy && env.seen.length===2;n++)await delay(8);
 if(env.seen[2])env.seen[2].finish(noMatch);
 const next=(await env.idle()).desktop_batches.JD;
 assert.equal(env.seen.length,2);
 assert.equal(next.probe,true);
});

test('自动复核只接受本批、本平台、原行和仍生效的选型回执',async t=>{
  for(const mode of ['valid','batch','row','run','platform','extra']){
    let calls=[],first;
    const env=await setup(t,{planDesktop:async({batch_id})=>{
      assert.equal(batch_id,first.batch.batch_id);
      return {status:'ready',plan_id:'e'.repeat(64),items:mode==='extra'?[0,1]:[0],
        batch_id:mode==='batch'?'a'.repeat(32):batch_id,
        batch_runs:[{item:mode==='row'?1:0,platform:mode==='platform'?'Taobao':'JD',
          run_id:mode==='run'?'a'.repeat(32):first.run_id}]};
    },onInvoke:async args=>{calls.push(args);return {project,status:'waiting',revision};}});
    first=(await env.post({...batch,items:[0],review_design:true})).desktop;
    env.seen[0].finish({...result(),stage:'assessed'});
    const state=await env.idle();
    assert.equal(calls.length,Number(mode==='valid'),mode+JSON.stringify(state.desktop_review));
    if(calls.length)assert.ok(calls[0].includes('desktop-'+'e'.repeat(64)+'-'+first.batch.batch_id));
  }
});

test('重复计划不会触发第二次改版，用户手动复核和缩小范围不会自动复搜',async t=>{
  const env=await revisionFixture(t,{samePlan:true});
  await env.post({...batch,review_design:true,browser:'edge'});
  env.seen[0].finish({...result(),stage:'assessed'});
  (await nextRow(env,1)).finish({...result(),stage:'assessed'});
  const final=await env.idle();
  assert.equal(env.publications(),1);
  assert.equal(final.desktop_review.status,'hold');
  assert.match(final.desktop_review.message,/未重复改版/);
  for(const options of [{action:'purchase_desktop_review',revision,id},{...batch,browser:'edge',items:[0],review_design:true}]){
    const isolated=await revisionFixture(t);
    await isolated.post(options);
    isolated.seen[0]?.finish({...result(),stage:'assessed'});
    await isolated.idle();
    assert.equal(isolated.publications(),1);
    assert.equal(isolated.seen.length,options.items?1:0);
  }
});
test('离线单显式选择淘宝只准备工作单，不能伪造另一平台或自动发起旧检索',async t=>{
  const live='2'.repeat(32);
  const env=await setup(t,{onInvoke:async (argv,view,saved,save)=>{
    assert.deepEqual(argv.slice(-4),['m1','purchase_desktop_online','--',id+':Taobao']);
    saved.purchase.offline=false;
    saved.purchase.offline_origin={mode:'desktop',sheet:id,batch:saved.purchase.batch,platform:'Taobao',live_batch:'work',revision:1};
    saved.purchase.batch='work';
    view.purchase.id=live;view.status='prepared';view.study_channels=[];
    await save();return view;
  }});
  env.saved.revision=env.view.revision=env.sheet.revision=env.saved.purchase.revision=1;
  env.view.study_channels=['Taobao'];
  Object.assign(env.saved.purchase,{platforms:['Taobao'],offline:true,batch:'initial'});
  for(const item of env.sheet.items)item.channels=[{platform:'Taobao'}];
  await env.save();
  const cmd={action:'purchase_desktop_online',id,revision:1,platform:'Taobao'};
  assert.deepEqual((await env.state()).desktop_online_sites,[['Taobao'],['Taobao'],['Taobao'],['Taobao']]);
  await env.post({...cmd,platform:'JD'},409);
  await env.post({...cmd,item:0},400);
  assert.deepEqual(await env.post(cmd),{revision:1,id:live});
  assert.equal(env.seen.length,0);assert.equal(env.opened.length,0);
});
async function localPage({html,post}) {
  const vm=require('node:vm');
  const fields={},timers=[];
  for(const [,tag,key,rest] of html.matchAll(/<(\w+)\b[^>]*?\bid="([^"]+)"([^>]*)>/g)){
    fields[key]=new Node(tag);
    fields[key].hidden=rest.includes('hidden');
  }
  const script=html.match(/<script nonce="[^"]+">([\s\S]+?)<\/script>/)[1];
  const context={URLSearchParams,AbortSignal,AbortController,window:{addEventListener(){}},
    location:{search:'?project='+project+'&r=0&id='+id},history:{replaceState(){}},
    document:{getElementById:key=>fields[key],addEventListener(){},
      createElement:tag=>new Node(tag),createElementNS:(_,tag)=>new Node(tag)},
    setInterval(){},setTimeout(fn,ms){if(ms===1200)timers.push(fn);},clearTimeout(){},
    async fetch(url,init){
      assert.equal(url,'/api');
      const out=await post(JSON.parse(init.body));
      return {status:200,ok:true,json:async()=>out};
    }};
  await vm.runInNewContext(script.replace('load().catch(fail);','load();'),context);
  const next=async ()=>{
    for(let i=0;i<100 && !timers.length;i++)await delay(5);
    assert.ok(timers.length,contents(fields.live));
    timers.shift()();
  };
  return {fields,next,sharedDrawingNote:context.sharedDrawingNote,sharedPanelNote:context.sharedPanelNote};
}

test('旧服务动态载入新版采购页时可看清单但不可从旧端口启动桌面检索',async t=>{
  const env=await setup(t);
  const {fields}=await localPage({html:env.html,post:async payload=>{
    const state=await env.post(payload);
    delete state.desktop_protocol;
    return state;
  }});
  assert.match(fields.desktopSummary.textContent,/服务仍为旧版/);
  assert.equal(fields.desktopBatchActions.querySelectorAll('button').length,0);
  assert.equal(fields.desktopHint.hidden,true);
  assert.equal(env.seen.length,0);
});

test('面板参考值只比对来自工程配合的开孔，不混用筒径、固定孔、范围或相互冲突的标注',async t=>{
  const {sharedPanelNote:compare}=await localPage(await setup(t));
  const row=(field,value,heading='开孔图')=>({scope:'listing',page:1,heading,field,value});
  const rows=[row('安装孔径','22mm'),row('开孔尺寸','22MM')];
  assert.match(compare(rows,16.2),/如果该款.*22 mm.*16\.2 mm.*小了5\.8 mm/);
  assert.match(compare(rows,25),/大了3 mm/);
  assert.equal(compare(rows,22),'');
  assert.equal(compare(rows,null),'');
  assert.equal(compare([...rows,row('面板开孔','16 mm')],16.2),'');
  assert.equal(compare([row('安装孔径','16～22mm')],16.2),'');
  assert.equal(compare([row('安装孔径','3mm','螺钉孔')],16.2),'');
  assert.equal(compare([row('螺纹外径','16mm'),row('孔距','27.7mm')],16.2),'');
  assert.match(compare([row('安装开孔尺寸','16mm')],16.2,16),/单侧留量 0\.1 mm.*仍需核对/);
});

test('共用尺寸图只做相同图号内的条件试排，孔距、板身和总长不会混成三维尺寸',async t=>{
  const {sharedDrawingNote:compare}=await localPage(await setup(t));
  const entry=(field,value,page=12)=>({scope:'drawing',page,heading:'尺寸图',field,value});
  const rows=[entry('板身长度','57.150mm'),entry('含突出天线端的总长','63.611mm'),
              entry('板身宽度','27.940 mm'),entry('两排孔中心距','25.400mm')];
  const box=[21,51,6];
  assert.match(compare(rows,box),/如果这张共用图适用于该款.*63.611 × 27.94 mm.*12.611、6.94 mm/);
  assert.deepEqual(box,[21,51,6]);
  assert.equal(compare(rows,[100,100,5]),'');
  assert.equal(compare(rows,null),'');
  assert.equal(compare([...rows,entry('宽度','24mm')],box),'');
  assert.equal(compare([...rows,entry('高度','20mm',4)],box),'');
  assert.equal(compare([entry('总长','5cm'),entry('孔距','100mm'),entry('总宽','约60mm')],box),'');
  assert.equal(compare(rows.map(r=>({...r,scope:'listing'})),box),'');
});

test('双平台暂停后分别恢复原窗口和复核授权，新任务默认值或另一平台不能覆盖，仍可显式更改',async t=>{
  const env=await setup(t);
  const original={};
  for(const [platform,browser,review_design] of [['JD','chrome',false],['Taobao','dedicated',true]]){
    const row=(await env.post({...batch,platform,browser,review_design})).desktop;
    original[platform]=row.batch.batch_id;
    await env.control(row.run_id,'pause');
    env.seen.at(-1).finish(noMatch);
    await env.idle();
  }
  const {fields,next}=await localPage(env);
  const actions=fields.desktopBatchActions;
  const windowFor=p=>actions.querySelectorAll('select').find(x=>x.dataset.resumeBrowser===p);
  const reviewFor=p=>actions.querySelectorAll('input').find(x=>x.dataset.resumeReview===p);
  const continueWith=p=>actions.querySelectorAll('button').find(x=>x.dataset.desktopBatch===p);
  fields.desktopBrowser.value='edge';
  fields.desktopBrowser.onchange();
  fields.desktopAuto.checked=true;
  assert.equal(fields.desktopAutoLabel.hidden,true);
  assert.equal(windowFor('JD').value,'chrome');assert.equal(reviewFor('JD').checked,false);
  assert.equal(windowFor('Taobao').value,'dedicated');assert.equal(reviewFor('Taobao').checked,true);
  assert.match(contents(actions),/本次仅比选/);
  for(const [platform,browser,review] of [['JD','chrome',false],['Taobao','dedicated',true],['JD','edge',true]]){
    if(platform==='JD' && review){
      windowFor('JD').value='edge';windowFor('JD').onchange();
      reviewFor('JD').checked=true;reviewFor('JD').onchange();
    }
    const work=continueWith(platform).onclick({isTrusted:true});
    await next();
    const active=(await env.progress()).desktop;
    assert.equal(active.platform,platform);
    assert.equal(active.browser,browser);
    assert.equal(active.batch.batch_id,original[platform]);
    assert.equal(active.batch.review_design,review);
    assert.equal(active.item,1);
    assert.ok(windowFor('JD').disabled && reviewFor('Taobao').disabled);
    env.seen.at(-1).finish({status:'stopped',stage:'field_focus_changed',message:'焦点变化，没有提交检索。'});
    await env.idle();await next();await work;
    assert.match(fields.live.textContent,/入口检查停止.*焦点变化/);
    assert.doesNotMatch(fields.live.textContent,/本人处理|验证/);
    assert.equal(windowFor(platform).value,browser);
    assert.equal(reviewFor(platform).checked,review);
  }
  assert.equal(env.seen.length,5);
});

test('京东验证超时从完整回执恢复，历史、上轮和结束提示均可直接看到，原文件不变',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  const button=fields.desktopBatchActions.querySelectorAll('button').find(b=>b.dataset.desktopBatch==='JD');
  const work=button.onclick({isTrusted:true});
  await next();
  const worker=env.seen[0];
  const event=(type,stage,message='观察当前页面。')=>worker.event({type,stage,message});
  event('progress','search_sent');
  event('progress','switch');
  event('handoff','verification');
  for(let i=0;i<51;i++)event('progress','loading','仍在原页等待 '+i);
  worker.finish({status:'stopped',stage:'timeout',message:'等待页面恢复超时。'});
  const state=await env.idle();
  const row=state.desktop_history[0].latest;
  assert.equal(row.stage,'timeout');
  assert.equal(row.events.some(e=>e.stage==='verification'),false);
  assert.deepEqual(row.stop_context,{reason:'verification',lookup:'results',timed_out:true});
  assert.deepEqual(state.desktop_batches.JD.last.stop_context,row.stop_context);
  const file=path.join(env.dir,'desktop-selection',row.run_id+'.json'),before=await fs.readFile(file,'utf8');
  assert.equal(JSON.parse(before).stop_context,undefined);
  await next();await work;
  const visible=fields.items.children[0].desktopPanel.children.filter(e=>e.tag==='p').map(e=>e.textContent).join(' ');
  for(const text of [fields.live.textContent,fields.desktopSummary.textContent,visible]){
    assert.match(text,/本人验证.*超时.*已有检索结果页记录/);
    assert.doesNotMatch(text,/限频|账号封禁/);
  }
  assert.equal(await fs.readFile(file,'utf8'),before);
});

test('历史超时仅归到未恢复的最后一次交接，点击意向和缺失日志均不推断已发出或未发出',async t=>{
  const env=await setup(t);
  let plan;
  for(const [steps,reason,lookup,explanation] of [
    [[{stage:'verification'},'resumed','loading'],'timeout','unknown',/没有明确的受阻原因.*记录不足/],
    [['submit',{stage:'page_error'}],'page_error','intent',/页面显示异常.*原因未确定.*只记录了准备提交/],
    [['search_sent',{stage:'verification'},{stage:'obscured'}],'obscured','sent',/可能有遮挡.*已点击搜索/],
    [[{stage:'signin'},'loading'],'signin','unknown',/本人登录.*超时/],
    [['resume_results',{stage:'verification'},'resumed','reading_titles'],'timeout','results',/没有明确的受阻原因.*结果页记录/],
    [[{stage:'signin'},'detail'],'timeout','results',/没有明确的受阻原因.*结果页记录/],
    [[], 'timeout','unknown',/没有明确的受阻原因.*记录不足/]
  ]){
    ({plan}=await stopQueuedRow(env,plan,'timeout',steps));
    assert.deepEqual(plan.last.stop_context,{reason,lookup,timed_out:true});
    const {fields}=await localPage(env);
    assert.match(fields.desktopSummary.textContent,explanation);
    assert.doesNotMatch(fields.desktopSummary.textContent,/本人验证|未发出检索|账号封禁|限频/);
  }
});

test('入口保护、平台限频和本人反馈使用不同的原因，历史反馈不会改变检索证据',async t=>{
  const env=await setup(t);
  const first=await stopQueuedRow(env,null,'location_unconfirmed',['storefront_check']);
  assert.equal(first.plan.last.stop_context.lookup,'unknown');
  assert.match((await localPage(env)).fields.desktopSummary.textContent,/入口检查停止.*地址栏.*记录不足/);
  const limited=await stopQueuedRow(env,first.plan,'site_throttled',['search_sent']);
  assert.equal(limited.plan.blocked,true);
  assert.match((await localPage(env)).fields.desktopSummary.textContent,/访问过于频繁.*已点击搜索/);
  const second=(await env.post({...batch,platform:'Taobao'})).desktop;
  await env.control(second.run_id,'account_abnormal');
  env.seen.at(-1).finish(noMatch);
  const report=(await env.idle()).desktop_batches.Taobao;
  assert.equal(report.blocked,true);
  assert.equal(report.last.stop_context.reason,'account_report');
  assert.match((await localPage(env)).fields.desktopSummary.textContent,/本人报告账号异常.*记录不足/);
});

test('结束返回时的平台限制与该件的商品候选分开呈现',async t=>{
  const env=await setup(t,{homeReceipt:{ready:false,stage:'restricted',message:'访问受限。'}});
  await env.post({...batch,items:[0]});
  env.seen[0].event({type:'progress',stage:'shortlist',message:'已获取结果。'});
  env.seen[0].finish({...result(),stage:'assessed'});
  const state=await env.idle(),row=state.desktop_history[0].latest;
  assert.equal(row.status,'candidate');
  assert.equal(row.stage,'assessed');
  assert.equal(row.stop_context.reason,'restricted');
  assert.equal(state.desktop_batches.JD.blocked,true);
  const {fields}=await localPage(env);
  assert.match(fields.desktopSummary.textContent,/页面提示访问受限.*结果页记录/);
  assert.match(contents(fields.items.children[0].desktopPanel),/返回检索入口时.*访问受限.*结果页记录/);
});

test('历史准备点击不当作已搜索，单件和批次入口停止均不误报手动干预或验证',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  const work=fields.items.children[0].querySelector('.desktop-select').onclick({isTrusted:true});
  await next();
  const worker=env.seen[0];
  worker.event({type:'progress',stage:'submit',message:'已核对输入，检索「测试物料」并等待商品列表。'});
  worker.finish({status:'stopped',stage:'input_unreadable',message:'搜索框已有未能核对的内容。'});
  await env.idle();await next();await work;
  const panel=contents(fields.items.children[0].desktopPanel);
  assert.match(panel,/准备提交检索，尚未确认点击/);
  assert.doesNotMatch(panel,/等待商品列表|已点击搜索按钮|搜索框已有|手动输入/);
  assert.match(fields.live.textContent,/入口检查停止.*无法读取.*未确认其中是否有文字/);
  const html=await fs.readFile(path.join(__dirname,'../tools/m1-workbench.html'),'utf8');
  const context={};
  require('node:vm').runInNewContext(html.slice(html.indexOf('function desktopWaitLabel('),html.indexOf('function purchaseCard(')),context);
  assert.match(context.desktopText({stage:'submit'}),/准备提交/);
  assert.match(context.desktopText({stage:'search_sent'}),/已点击搜索按钮/);
  assert.match(context.desktopText({stage:'unknown_input'}),/可能与自动填充/);
  for(const stage of ['field_focus_changed','field_changed','input_unreadable','unknown_input',
    'store_field_obscured','store_button_obscured','entry_input_focused','location_unconfirmed','obscured','page_error']){
    assert.doesNotMatch(context.desktopWaitLabel(stage),/本人|验证|登录/);
  }
  assert.match(context.desktopWaitLabel('verification'),/本人验证/);
  assert.match(context.desktopWaitLabel('signin'),/本人登录/);
});
test('普通页面未就绪和平台要求验证分别提示，已点击搜索才显示提交进度',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  const work=fields.items.children[0].querySelector('.desktop-select').onclick({isTrusted:true});
  await next();
  const worker=env.seen[0],panel=fields.items.children[0].desktopPanel;
  worker.event({type:'progress',stage:'search_sent',message:'已点击。'});
  worker.event({type:'handoff',stage:'obscured',message:'暂时不能确认目标。'});
  await next();
  for(let n=0;n<100 && !panel.view.heading.textContent.includes('已暂停');n++)await delay(5);
  assert.match(panel.view.heading.textContent,/等待确认页面状态/);
  assert.doesNotMatch(panel.view.heading.textContent+panel.view.hint.textContent,/本人|验证|登录/);
  assert.match(contents(panel.view.trace),/已点击搜索按钮/);
  assert.equal(panel.view.resume.textContent,'复查原页面');
  worker.event({type:'handoff',stage:'verification',message:'需完成平台验证。'});
  await next();
  for(let n=0;n<100 && !panel.view.heading.textContent.includes('本人验证');n++)await delay(5);
  assert.match(panel.view.heading.textContent,/等待本人验证/);
  assert.equal(panel.view.resume.textContent,'已处理，继续检查');
  worker.finish({status:'stopped',stage:'verification_timeout',message:'验证未完成，已停止。'});
  await env.idle();await next();await work;
});

test('旧输入判断只作历史记录，新一件进度不显示旧批次的操作指令，原回执不变',async t=>{
  const env=await setup(t);
  const message='检测到手动输入，已停止整单。';
  const run=(await env.post(batch)).desktop;
  env.seen[0].event({type:'handoff',stage:'user_input',message});
  env.seen[0].finish({status:'stopped',stage:'user_input',message});
  const history=await env.idle();
  const file=path.join(env.dir,'desktop-selection',run.run_id+'.json'),original=await fs.readFile(file,'utf8');
  assert.equal(history.desktop_history[0].latest.message,message);
  assert.equal(history.desktop_batches.JD.last.message,message);
  const {fields,next}=await localPage(env);
  const row=fields.items.children[0].desktopPanel;
  assert.match(contents(row),/历史记录.*京东.*整单第 1 \/ 4 件.*已停止/);
  assert.match(contents(row),/原因未确认.*浏览器自动填充/);
  assert.doesNotMatch(contents(row),/检测到手动输入|点上方的“继续选型”/);
  assert.equal(row.dataset.warn,'false');
  const work=fields.items.children[1].querySelector('.desktop-select').onclick({isTrusted:true});
  await next();
  assert.equal(fields.desktopSummary.hidden,true);
  assert.doesNotMatch(fields.live.textContent,/手动输入|上轮|已停止/);
  assert.match(contents(row),/历史记录/);
  assert.match(fields.items.children[1].desktopPanel.view.heading.textContent,/正在选型/);
  env.seen[1].finish(noMatch);
  await env.idle();await next();await work;
  assert.equal(fields.desktopSummary.hidden,false);
  assert.match(fields.live.textContent,/单件选型已结束/);
  assert.equal(await fs.readFile(file,'utf8'),original);
});
test('旧 worker 的输入变化提示在接管、整单终态和主工作台均不归因用户',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  const message='检测到手动输入，本轮已停止。';
  const button=fields.desktopBatchActions.querySelectorAll('button').find(b=>b.dataset.desktopBatch==='JD');
  const work=button.onclick({isTrusted:true});
  await next();
  env.seen[0].event({type:'handoff',stage:'user_input',message});
  await next();
  const panel=fields.items.children[0].desktopPanel;
  for(let n=0;n<100 && !panel.view.heading.textContent.includes('已暂停');n++)await delay(5);
  assert.match(panel.view.current.textContent,/原因未确认/);
  assert.doesNotMatch(contents(panel)+fields.live.textContent,/检测到手动输入/);
  env.seen[0].finish({status:'stopped',stage:'user_input',message});
  const state=await env.idle();
  await next();await work;
  assert.match(fields.live.textContent,/本轮已中断.*自动填充/);
  assert.doesNotMatch(fields.live.textContent,/检测到手动输入/);
  const html=await fs.readFile(path.join(__dirname,'../tools/m1-workbench.html'),'utf8');
  const source=html.slice(html.indexOf('function progress(data)'),html.indexOf('let expiryTimer;'));
  const ui={},context={state,project,URLSearchParams,rev:String,controls(){},
    $:key=>ui[key]??=new Node('div'),node:(tag,text)=>Object.assign(new Node(tag),{textContent:text||''})};
  require('node:vm').runInNewContext(source,context);
  const out=contents(context.purchaseCard());
  assert.match(out,/历史选型.*京东.*整单第 1 \/ 4 件.*原因未确认/);
  assert.doesNotMatch(out,/检测到手动输入|单件选型 · 检测/);
  context.progress({busy:true,desktop:{project,revision,stage:'user_input',status:'waiting',message}});
  assert.match(ui.step.textContent,/原因未确认/);
  context.progress({busy:true,desktop:{project,revision,stage:'search',status:'running',message:'核对新物料。'},visual_step:message});
  assert.equal(ui.step.textContent,'核对新物料。');
  assert.equal(state.desktop_history[0].latest.message,message);
});

test('采购页整单入口支持仅比选，显示逐件进度，暂停后继续，手动设计复核无需再搜索',async t=>{
  let checked=0;
  const env=await setup(t,{planDesktop:async()=>{checked++;return {status:'hold',message:'尚无可复核的已发布设计。'};}});
  env.saved.purchase.items.slice(2).forEach(row=>row.specified='已指定');
  await env.save();
  const {fields,next}=await localPage(env);
  const choose=()=>fields.desktopBatchActions.querySelectorAll('button').find(btn=>btn.dataset.desktopBatch==='JD');
  assert.equal(fields.desktopBatch.hidden,false);
  fields.desktopAuto.checked=false;
  assert.match(choose().textContent,/让 AI 选整单.*2 件/);
  const work=choose().onclick({isTrusted:true});
  await next();
  assert.equal(env.seen[0].batch,true);
  assert.equal(env.seen[0].browser,'edge');
  assert.equal(fields.desktopBrowser.disabled,true);
  assert.match(fields.desktopCurrent.textContent,/第 1 \/ 2 件.*主控板/);
  const controls=fields.items.children[0].desktopPanel.querySelectorAll('button');
  await controls.find(btn=>btn.dataset.desktopCommand==='pause').onclick({isTrusted:true});
  env.seen[0].finish(result());
  await env.idle();await next();await work;
  assert.match(choose().textContent,/继续选型.*1 件/);
  const work2=choose().onclick({isTrusted:true});
  await next();
  assert.match(fields.desktopCurrent.textContent,/第 2 \/ 2 件.*舵机/);
  assert.equal(env.seen[1].browser,'edge');
  env.seen[1].finish(noMatch);
  await env.idle();await next();await work2;
  assert.equal(checked,0);assert.equal(choose(),undefined);
  assert.match(contents(fields.items.children[0].desktopPanel),/有条件可用/);
  assert.match(contents(fields.items.children[1].desktopPanel),/本次未确认合适款式/);
  const review=fields.desktopBatchActions.querySelectorAll('button').find(b=>b.dataset.desktopDesign==='review');
  const work3=review.onclick({isTrusted:true});
  await next();await work3;
  assert.equal(checked,1);
  assert.match(fields.desktopDesign.textContent,/尚无可复核/);
  assert.equal(env.seen.length,2);
});
test('上一件的页面按钮在换件瞬间报告风险也会停止整单，不会把继续指令交给下一件',async t=>{
  const env=await setup(t);
  const first=(await env.post(batch)).desktop;
  env.seen[0].finish(noMatch);
  const second=await nextRow(env,1);
  await env.control(first.run_id,'resume',{},409);
  await env.control(first.run_id,'account_abnormal',{observation:'页面提示异常'});
  second.finish(result());
  const end=await env.idle();
  assert.equal(end.desktop_batches.JD.blocked,true);
  assert.equal(end.desktop_history[1].observation,'页面提示异常');
  assert.equal(env.seen.length,2);
});
test('已查未定款式在采购页显示未核实条件，并可点击原回执打开，不替换已选商品',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  const start=fields.items.children[0].querySelector('.desktop-select');
  const running=start.onclick({isTrusted:true});
  await next();
  env.seen[0].finish({status:'stopped',stage:'identity',message:'下一商品标题未对上。',
    reviewed:[{...result(),summary:'这款的外形尚未确认。',heading:'5 V 焊针版',
        page_rows:[{scope:'drawing',page:11,heading:'尺寸图',field:'板宽',value:'27.940 mm'}],
        gaps:[{label:'安装宽度≤25 mm',status:'unknown',origin:'fixed'}]}]});
  await env.idle();await next();await running;
  const panel=fields.items.children[0].desktopPanel;
  assert.match(contents(panel),/已查看 1 个款式，尚未采纳/);
  assert.match(contents(panel),/安装宽度≤25 mm · 缺少依据 · 必要条件/);
  assert.match(contents(panel),/工作电压 · 5 V/);
  assert.match(contents(panel),/商品页参考标注.*尚未确认适用于所选款式.*板宽 · 27.940 mm/);
  assert.doesNotMatch(contents(panel),/建议选用|有条件可用/);
  assert.deepEqual(env.opened,[]);
  const open=panel.querySelector('.product');
  await open.onclick({isTrusted:false});
  assert.deepEqual(env.opened,[]);
  await open.onclick({isTrusted:true});
  assert.deepEqual(env.opened,[product]);
});
test('真实采购页脚本只启动所点行，接管时保留输入，恢复复查并显示来源、款式、结论和只读链接',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  const row=fields.items.children[1];
  const button=row.querySelector('.desktop-select');
  assert.match(button.textContent,/让 AI 选这件 · 京东/);
  assert.equal(button.dataset.desktopSelect,'1');
  assert.equal(button.dataset.desktopPlatform,'JD');
  assert.equal(row.querySelector('.market').textContent,'自己打开京东');
  const run=button.onclick({isTrusted:true});
  await next();
  const worker=env.seen[0];
  assert.equal(worker.part,'servo');
  worker.event({type:'handoff',stage:'verification',message:'请本人完成验证。'});
  await next();
  const panel=row.desktopPanel;
  const get=(command)=>panel.querySelectorAll('button').find(btn=>btn.dataset.desktopCommand===command);
  for(let i=0;i<100 && get('resume').hidden;i++)await delay(5);
  assert.match(contents(panel),/切回原商城窗口/);
  const input=panel.querySelector('input');
  input.value='我看见的临时提示';
  await next();
  assert.equal(panel.querySelector('input').value,input.value);
  await get('resume').onclick({isTrusted:true});
  assert.deepEqual(worker.controls,['resume']);
  assert.match(panel.view.heading.textContent,/等待原页面恢复/);
  assert.match(panel.view.current.textContent,/正在复查.*切回原商城窗口.*前台/);
  assert.equal(get('resume').hidden,true);
  assert.ok(!get('cancel').hidden && !get('cancel').disabled);
  assert.equal(panel.view.fields.hidden,false);
  worker.event({type:'handoff',stage:'verification',message:'请本人完成验证。'});
  await next();
  assert.match(panel.view.heading.textContent,/等待原页面恢复/);
  worker.event({type:'progress',stage:'resumed',message:'已重新核对原页，继续当前步骤。'});
  await next();
  for(let i=0;i<100 && !panel.view.heading.textContent.includes('正在选型');i++)await delay(5);
  assert.match(panel.view.heading.textContent,/正在选型/);
  assert.match(panel.view.current.textContent,/已重新核对原页/);
  const reviewed=result();
  reviewed.decision.status='recommend';
  reviewed.decision.stages.purchase={status:'conditional',reason:'库存及配送待核实。'};
  worker.finish(reviewed);
  await env.idle();
  await next();
  await run;
  const line=fields.items.children[1];
  const output=contents(line.desktopPanel);
  assert.match(output,/工程规格符合/); assert.match(output,/5 V 焊针版/); assert.match(output,/通电 · 先暂停/);
  assert.match(output,/购买前仍须核对同款的包装、价格、库存及配送/);
  assert.match(output,/商家标注吻合/); assert.match(output,/页面规格，同款/);
  assert.match(output,/粗排参考.*12.2 × 23 × 29 mm.*仅供试排/);
  assert.match(output,/下一步 · 核对安装面。/);
  assert.match(output,/保留出线空间/);
  assert.doesNotMatch(output,/input_tokens|model_calls/);
  assert.ok(output.includes(product));
  assert.equal(fields.items.children[0].desktopPanel.hidden,true);
  assert.equal(env.seen.length,1);
  assert.deepEqual(env.opened,[]);
  await line.desktopPanel.querySelector('.product').onclick({isTrusted:true});
  assert.deepEqual(env.opened,[product]);
});

test('用户可从页面明确切换到专用窗口进行单件和整单选型',async t=>{
  const env=await setup(t);
  const {fields,next}=await localPage(env);
  assert.match(contents(fields.desktopBrowserHint),/25 秒.*不新开窗口.*不读取其他标签/);
  fields.desktopBrowser.value='dedicated';
  fields.desktopBrowser.onchange();
  assert.match(contents(fields.desktopBrowserHint),/独立的采购窗口/);
  const run=fields.items.children[0].querySelector('.desktop-select').onclick({isTrusted:true});
  await next();
  assert.equal(env.seen[0].browser,'dedicated');
  env.seen[0].finish(noMatch);
  await env.idle();await next();await run;
  const order=fields.desktopBatchActions.querySelectorAll('button').find(btn=>btn.dataset.desktopBatch==='JD');
  const work=order.onclick({isTrusted:true});
  await next();
  assert.equal(env.seen[1].browser,'dedicated');
  env.seen[1].finish({status:'cancelled',stage:'cancelled',message:'已取消。'});
  await env.idle();await next();await work;
});

for(const platform of ['JD','Taobao']){
  test('现有 '+platform+' 单平台清单默认使用已打开的 Edge，可直接启动任一合格行，无需扩展或另建采购单',async t=>{
    const env=await setup(t);
    env.saved.purchase.platforms=[platform];
    for(const line of env.sheet.items)line.channels=line.channels.filter(c=>c.platform===platform);
    await env.save();
    const {fields,next}=await localPage(env);
    assert.equal(fields.desktopHint.hidden,false);
    for(const [i,line] of fields.items.children.entries()){
      const buttons=line.querySelectorAll('.desktop-select');
      assert.equal(buttons.length,1);
      assert.equal(buttons[0].dataset.desktopPlatform,platform);
      assert.equal(buttons[0].dataset.desktopSelect,String(i));
      assert.match(contents(line),/本机桌面操作，无需扩展/);
    }
    const button=fields.items.children[2].querySelector('.desktop-select');
    const run=button.onclick({isTrusted:true});
    await next();
    assert.equal(env.seen.length,1);
    assert.equal(env.seen[0].platform,platform);
    assert.equal(env.seen[0].browser,'edge');
    assert.equal(env.seen[0].part,'button');
    assert.equal(env.seen[0].id,id);
    assert.deepEqual(env.opened,[]);
    env.seen[0].finish({status:'no_match',stage:'done',message:'未找到符合要求的商品。'});
    await env.idle();
    await next();
    await run;
    assert.equal(env.seen.length,1);
  });
}
