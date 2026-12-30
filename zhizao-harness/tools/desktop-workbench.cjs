// One foreground owner, JSONL worker and scoped, local-only read receipts.
// A recommendation is never merged into the verified order or its BOM.
'use strict';
const fs=require('node:fs/promises');
const path=require('node:path');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID,createHash}=require('node:crypto');
const {productTarget}=require('./market-open.cjs');
const repo=path.resolve(__dirname,'..');
const terminal=new Set(['candidate','stopped','handoff','failed','cancelled','no_match']);
const blocked=new Set(['account_abnormal','restricted','site_throttled']);
const browsers=['edge','chrome','dedicated'];
const attachedBrowser=b=>b==='edge'||b==='chrome';
const browserName=b=>b==='chrome'?'Chrome':'Edge';
const hour=60*60*1000;
function waitSeconds(value){
  return Number.isSafeInteger(value) && value>0 && value<=315360000?value:undefined;
}
function restrictionUntil(at,notice,seconds){
  // Never shorten an explicit platform cooldown. No request is scheduled here.
  const wait=String(notice||'').match(/(\d{1,5})\s*(分钟|小时|天|秒)\s*(?:以后|之后|后|内)/);
  const ms=wait?Number(wait[1])*{'分钟':60000,'小时':hour,'天':24*hour,'秒':1000}[wait[2]]:0;
  return at+Math.max(hour,ms,1000*(waitSeconds(seconds)||0));
}
const token=x=>typeof x==='string' && /^[a-f0-9]{32}$/.test(x);
const safe=(value,max=280)=>typeof value==='string' && value.trim().length>0 && value.length<=max &&
  !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u202a-\u202e\u2066-\u2069]|(?:cookie|pass(?:word|wd)|authorization|bearer|token|密码|验证码|手机号|账号|帐号)\s*[=:：]\s*\S|1[3-9]\d{9}|[\w.-]+@[\w.-]+\.[A-Za-z]{2,}|(?:https?|javascript|data):|<\/?[a-z!][^>]*>/i.test(value) ? value.trim():undefined;
function message(value) {return safe(value,520)||'正在查看当前商品。';}
function noPurchase(raw,item){
  if(raw.purchase_needed===false || raw.remaining===0 || raw.self_supplied===true || raw.included_with)return true;
  if(raw.purchase_needed===true || Number.isFinite(raw.remaining) && raw.remaining>0)return false;
  const quantity=String(raw.quantity??item.quantity??'').normalize('NFKC').replace(/\s/g,'');
  const detail=String(raw.detail??item.detail??'').normalize('NFKC').replace(/\s/g,'');
  // “需自备螺钉” describes another part, and “原料不重复采购” still needs one purchase.
  // An ambiguous fallback remains visible to the buyer and eligible for search.
  if(/缺少|若缺|缺件|不足|不够|按需|或(?:另)?(?:购|买)|则(?:另)?(?:购|买)|如(?:无|没有)|优先自备|可自备|(?:无法|不能)自备/.test(quantity+detail))return false;
  if(/^(?:用户|本人)已有(?=$|[。，,;])/.test(detail)){
    const needs=detail.replace(/(?:无须|无需|不必|不用|不需|不)(?:再)?(?:另购|购买|采购|买)/g,'');
    if(/补购|补买|再买|追加|另买|换购|另购|需(?:要)?(?:购|买)|数量待核|不确定|损坏|备份|备用|替换/.test(needs))return false;
    if(/^(?:1|一)[个件只台块枚支颗套片根条张对组包盒]?$/.test(quantity))return true;
  }
  if(/^(?:(?:由)?(?:用户|本人))?自备(?:$|[\d一二三四五六七八九十两(])/.test(quantity) ||
     /[(（](?:用户)?自备[)）]$/.test(quantity))return true;
  return /(?:^|[。，、,;:(])(?:本项|该件|本件|由用户|用户|本人)?(?:自备|无须另购|无需(?:另购|购买|采购)|不(?:需|用)(?:再)?(?:另购|买|购买|采购)|不另购|库存(?:已)?(?:足够|充足|够用)|已有足够库存)(?=$|[。，、,;:)])/.test(detail);
}
// The saved query identifies earlier receipts. An explicit next_query,
// even an empty/invalid one, supersedes it for both individual and batch jobs.
function plannedQuery(item) {
  return safe(Object.hasOwn(item,'next_query') ? item.next_query : item.query,96);
}
function options(state,sheet) {
  const record=state?.purchase;
  if (!record || !sheet || record.offline || record.revision!==state.revision || sheet.revision!==state.revision ||
      !token(sheet.id) || !Array.isArray(record.items) || !Array.isArray(record.platforms) ||
      !Array.isArray(sheet.items) || record.items.length!==sheet.items.length) return [];
  return record.items.map((raw,index)=>{
    const item=sheet.items[index], part=raw?.part;
    if (!raw || raw.specified || item?.specified || !item?.name || item.name!==raw.name || !Array.isArray(item.channels) ||
        noPurchase(raw,item) ||
        [raw.quantity,item.quantity].some(q=>/^\s*(?:[-−]|0+(?:\.0+)?(?=$|[^\d.]))/.test(String(q))) ||
        (item.part && item.part!==part) || !plannedQuery(item) ||
        (part!=null && part!=='' && (typeof part!=='string' || !/^[a-zA-Z][a-zA-Z0-9_]{0,47}$/.test(part) ||
          record.items.filter(x=>x?.part===part).length!==1))) return [];
    return ['JD','Taobao'].filter(p=>record.platforms.includes(p) && item.channels.some(ch=>ch?.platform===p));
  });
}
const stageNames=['design','fabrication','purchase','power','release'];
function constraint(c){
  if(!c || !['pass','fail','unknown','merchant','conflict','reference'].includes(c.status) || !safe(c.label,300))return;
  return {label:safe(c.label,300),key:safe(c.key,60),basis:safe(c.basis,40),hard:c.hard===true,source:safe(c.source,140),
    status:c.status,evidence:safe(c.evidence,560),evidence_source:safe(c.evidence_source,200),
    affects:stageNames.filter(k=>Array.isArray(c.affects) && c.affects.includes(k)),remedy:safe(c.remedy,440),
    origin:safe(c.origin,40),safety:c.safety===true,geometry:c.geometry===true};
}
function decision(d){
  if (!d || !['recommend','conditional','revise','hold','reject'].includes(d.status)) return;
  const stages={};
  for(const key of stageNames){
    const v=d.stages?.[key];
    if(['continue','conditional','hold','not_applicable'].includes(v?.status))
      stages[key]={status:v.status,reason:safe(v.reason,460)};
  }
  const recommended=d.recommended===true && ['recommend','conditional','revise'].includes(d.status);
  const layout=d.layout_estimate, edges=layout?.unordered_edges_mm;
  const layout_estimate=recommended && layout?.basis==='merchant' && Array.isArray(edges) && edges.length===3 &&
    edges.every(x=>Number.isFinite(x) && x>0 && x<=1e6) ? {
      basis:'merchant',unordered_edges_mm:[...edges],scope:safe(layout.scope,300)
    }:undefined;
  return {status:d.status,summary:safe(d.summary,540),next:safe(d.next,540),recommended,layout_estimate,
    constraints:Array.isArray(d.constraints)?d.constraints.slice(0,36).map(constraint).filter(Boolean):[],
    actions:Array.isArray(d.actions)?d.actions.slice(0,8).map(a=>safe(a,300)).filter(Boolean):[],stages};
}
function usageCounts(value){
  const result={};
  for(const key of ['input_tokens','output_tokens','model_calls'])
    if(Number.isSafeInteger(value?.[key]) && value[key]>=0) result[key]=value[key];
  return Object.keys(result).length?result:undefined;
}
function details(event,platform) {
  const title=safe(event.title,320),variant=safe(event.variant,200),url=productTarget(platform,event.url)||undefined;
  const count=Number.isSafeInteger(event.count) && event.count>=0 && event.count<=10000 ? event.count:undefined;
  return {query:safe(event.query,180),title,variant,url,count,route:safe(event.route,66)};
}
// Mirror m2_requirements._clean for identity checks only. Keep the selected
// text as displayed by the merchant and compare product URLs byte-for-byte.
function variantKey(value){
  return typeof value==='string'?value.normalize('NFKC').replace(/\p{White_Space}+/gu,' ').trim():undefined;
}
function pageReferences(value,variant){
  const digest=x=>typeof x==='string' && /^[a-f0-9]{64}$/.test(x);
  return Array.isArray(value)?value.slice(0,24).flatMap(r=>{
    if(!['listing','drawing'].includes(r?.scope) || !Number.isSafeInteger(r.page) || r.page<1 || r.page>14)return [];
    const heading=safe(r.heading,125),field=safe(r.field,45),text=safe(r.value,160);
    if(!heading || !field || !text)return [];
    const row={scope:r.scope,page:r.page,heading,field,value:text};
    // Earlier receipts remain displayable without an applicability claim.
    if(!r.selected && !r.figure_id)return [row];
    const selected=safe(r.selected,125);
    if(!selected || selected!==variant || !digest(r.figure_id))return [];
    Object.assign(row,{selected,figure_id:r.figure_id,applicability:'listing'});
    const model=safe(r.model,64),basis=safe(r.basis,160),peers=r.peer_variants;
    if(!model || !basis || !['model','group'].includes(r.applicability) ||
       !Number.isSafeInteger(r.source_page) || r.source_page<1 || r.source_page>14 || Math.abs(r.page-r.source_page)>1 ||
       !digest(r.source_figure) || (r.page===r.source_page && r.source_figure!==r.figure_id) ||
       !Array.isArray(peers) || peers.length>48 || (peers.length>0)!==(r.applicability==='group') ||
       peers.some(x=>!safe(x,125) || variantKey(x)===variantKey(selected)))return [row];
    const code=variantKey(model).toLowerCase().replace(/[-_ ]/g,'');
    if(!/^[a-z0-9./]{4,64}$/.test(code) || !/[a-z]/.test(code) || !/\d/.test(code))return [row];
    const prefix='(?<![a-z0-9.])'+[...code].map(c=>c==='.'?'\\.':c).join('[-_ ]*');
    const suffix='(?![a-z0-9]|\\.\\d|[-_][a-z0-9])';
    const pattern=new RegExp(prefix+suffix,'i');
    // Match the engineering reviewer's mass boundary in option names only.
    // The figure/basis still needs the complete standalone model designator.
    const option=/^[a-z]{1,8}\d+$/.test(code)?
      new RegExp(prefix+'(?:'+suffix+'|(?=[1-9]\\d*(?:\\.\\d+)?(?:g|克)(?![a-z0-9])))','i'):pattern;
    if(![selected,...peers].every(x=>option.test(variantKey(x))) ||
       ![basis,...(r.page===r.source_page?[]:[heading])].every(x=>pattern.test(variantKey(x))))return [row];
    return [{...row,model,basis,applicability:r.applicability,source_page:r.source_page,
      source_figure:r.source_figure,peer_variants:[...peers]}];
  }):[];
}
// Only transport literal text from the independently observed option. The
// engine reparses it and checks its own proof before any trial layout.
const maxReviewed=6; // Shared receipt boundary with m2_desktop_proof.MAX_REVIEWED.
function optionReference(event,r) {
  const ref=r.option_reference,hash=x=>typeof x==='string' && /^[a-f0-9]{64}$/.test(x);
  if(!ref || typeof ref!=='object' || Array.isArray(ref) || Object.keys(ref).length!==8 ||
      event.status!=='candidate' || event.stage!=='assessed' || event.source!=='merchant' ||
      event.observation || event.reviewed.length>maxReviewed || event.scope!==r.scope ||
      !fresh(event.observed_at) || !fresh(r.observed_at) || r.heading ||
      !Array.isArray(r.rows) || r.rows.length || safe(r.query,96)!==r.query ||
      ref.source!=='selected_option' || !ref.label || safe(ref.label,115)!==ref.label || ref.label!==r.variant ||
      !hash(ref.figure_id) || !hash(ref.group_id) || !['check','border','fill'].includes(ref.marker) ||
      !Number.isSafeInteger(ref.count) || ref.count<2 || ref.count>16 ||
      !Number.isSafeInteger(ref.index) || ref.index<1 || ref.index>ref.count ||
      !Array.isArray(ref.rows) || !ref.rows.length || ref.rows.length>8)return;
  const rows=[],seen=new Set();
  for(const cell of ref.rows){
    if(!cell || Object.keys(cell).length!==2 || !cell.field || safe(cell.field,45)!==cell.field ||
        seen.has(cell.field) || !cell.value || safe(cell.value,115)!==cell.value ||
        !ref.label.includes(cell.value))return;
    seen.add(cell.field);
    rows.push({field:cell.field,value:cell.value});
  }
  return {source:ref.source,label:ref.label,figure_id:ref.figure_id,group_id:ref.group_id,
    index:ref.index,count:ref.count,marker:ref.marker,rows};
}
function reviewedListings(event,platform,stage){
  // Public observations are not proof. The local planner can use them as
  // locators for a separate immutable record issued by the review worker.
  const historyOnly=stage==='comparison_return_unconfirmed' && event.status==='stopped';
  if(!Array.isArray(event.reviewed) || (!historyOnly &&
     !['assessed','identity','obscured','review_limit','unconfirmed','different_variant','changes','private'].includes(stage)))
    return;
  const rows=[];
  const scope=event.scope??event.reviewed[0]?.scope;
  for(const r of event.reviewed.slice(0,maxReviewed)){
    if(!r || !/^[a-f0-9]{64}$/.test(r.scope||'') || r.scope!==scope ||
       typeof r.observed_at!=='string' || r.observed_at.length>40 || !Number.isFinite(Date.parse(r.observed_at)) ||
       Date.parse(r.observed_at)>Date.now()+30000)continue;
    const {url,title,variant,query}=details(r,platform),summary=safe(r.summary,520);
    if(!url || !title || !variant || !query || !summary)continue;
    const heading=safe(r.heading,160);
    const fields=heading && Array.isArray(r.rows)?r.rows.slice(0,48).map(cell=>({
      field:safe(cell?.field,45),value:safe(cell?.value,160)})).filter(cell=>cell.field&&cell.value):[];
    const gaps=Array.isArray(r.gaps)?r.gaps.slice(0,24).flatMap(g=>{
      const label=safe(g?.label,180);
      return label && ['unknown','fail','conflict'].includes(g.status)?
        [{label,status:g.status,origin:safe(g.origin,24)}]:[];
    }):[];
    const option=optionReference(event,r);
    rows.push({scope:r.scope,observed_at:r.observed_at,title,variant,query,url,summary,heading,
      ...(option?{option_reference:option}:{}),
      rows:fields,page_rows:pageReferences(r.page_rows,variant),gaps,verified:false,recommended:false});
  }
  return rows.length?rows:undefined;
}
function cleanResult(event,platform) {
  const data=details(event,platform);
  const status=terminal.has(event.status)?event.status:'failed';
  const stage=/^[a-z_0-9]{1,68}$/.test(event.stage)?event.stage:'ended';
  const usage=usageCounts(event.usage);
  const reviewed=reviewedListings(event,platform,stage);
  if(status!=='candidate') return {status,stage,message:message(event.message),query:data.query,usage,reviewed,
    ...(blocked.has(stage) && waitSeconds(event.retry_after_seconds)?{retry_after_seconds:event.retry_after_seconds}:{}),
    // A stopped visual search may have reached the original list without
    // producing a confirmed variant. Keep its scope, never a candidate.
    scope:reviewed?.[0]?.scope ?? (status==='stopped' && !blocked.has(stage) &&
      typeof event.scope==='string' && /^[a-f0-9]{64}$/.test(event.scope) ? event.scope : undefined)};
  if(!data.url || !data.title || !data.variant || !safe(event.message,520) || event.source!=='merchant' ||
      !/^[a-f0-9]{64}$/.test(event.scope||'') || typeof event.observed_at!=='string' ||
      event.observed_at.length>40 || !Number.isFinite(Date.parse(event.observed_at)) ||
      Date.parse(event.observed_at)>Date.now()+30000 || blocked.has(stage))
    return {status:'failed',stage:'incomplete',message:'候选与当前商品、款式或来源无法匹配，未保留为推荐。',usage};
  const advice=event.decision;
  const matches=(advice?.link===undefined || advice.link===data.url) &&
    (advice?.variant===undefined || variantKey(advice.variant)===variantKey(data.variant));
  return {status,stage,message:message(event.message),...data,observed_at:event.observed_at,scope:event.scope,usage,reviewed,
    heading:safe(event.heading,160),page_rows:pageReferences(event.page_rows,data.variant),
    source:'merchant',rows:Array.isArray(event.rows)?event.rows.slice(0,60).map(r=>({
      field:safe(r?.field,80),value:safe(r?.value,300)})).filter(r=>r.field&&r.value):[],decision:matches?decision(advice):undefined};
}
function launch({folder,revision,id,part,item,platform,browser='dedicated',event,batch}) {
  if(!browsers.includes(browser))throw new Error('请选择选型窗口。');
  const python=process.env.ZHIZAO_PYTHON || path.join(process.env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
  const args=['-B','-X','utf8','-u',path.join(__dirname,'desktop-select.py'),'--project',folder,
    '--revision',String(revision),'--sheet',id,...(part?['--part',part]:['--row-index',String(item)]),'--platform',platform,
    '--browser',browser];
  if(batch)args.push('--batch');
  const child=spawn(python,args,{cwd:repo,windowsHide:true,shell:false,stdio:['pipe','pipe','ignore']});
  const lines=createInterface({input:child.stdout});
  let ended,stopping,resolveRow,closed=false,returnRequested=false,receipt;
  const waitRow=()=>new Promise(resolve=>{resolveRow=resolve;});
  const first=waitRow();
  child.stdin.on('error',()=>{});
  lines.on('line',line=>{
    if (line.length>128000) return;
    let e;
    try{e=JSON.parse(line);} catch{return;}
    if(returnRequested && ended && !receipt && (e?.type==='returned' || e?.type==='return_failed')){
      receipt=e.type==='returned' && e.stage==='home_ready'?{ready:true}:
        {ready:false,stage:/^[a-z_]{1,64}$/.test(e.stage)?e.stage:'return_unconfirmed',message:message(e.message),
          retry_after_seconds:waitSeconds(e.retry_after_seconds)};
      return;
    }
    if (!e || ended) return;
    if (e.type==='result') {ended=e;if(batch)resolveRow(e);}
    else if (['handoff','progress'].includes(e.type)) event(e);
  });
  const exit=new Promise(resolve=>{
    child.once('error',()=>resolveRow(null));
    child.once('close',code=>{
      closed=true;clearTimeout(stopping);
      resolveRow(ended && (code===0 || ended.status!=='candidate')?ended:null);
      resolve(receipt?.ready && code!==0?{ready:false}:receipt);
    });
  });
  function control(command,observation){
    if(closed || child.exitCode!==null) return;
    if(child.stdin.writable) child.stdin.write(JSON.stringify({command,observation})+'\n');
    if(command!=='resume'&&!stopping) stopping=setTimeout(()=>child.kill(),command==='return_home'?60000:4000).unref();
  }
  function next(row){
    if(row.browser!==browser || row.platform!==platform)throw new Error('选型窗口或平台已变化。');
    if(closed || child.exitCode!==null || !ended || !child.stdin.writable)throw new Error('选型窗口已结束。');
    ended=null;event=row.event;
    const done=waitRow();
    child.stdin.write(JSON.stringify({command:'next',row_index:row.item,part:row.part})+'\n');
    return {done,control,next,finish};
  }
  function finish(returnHome=false){
    returnRequested=!!(returnHome && ended && batch);
    control(returnRequested?'return_home':'finish');
    return exit;
  }
  return {done:first,control,...(batch?{next,finish}:{})};
}
function designPlan({folder,revision,id,batch_id}){
  return new Promise((resolve,reject)=>{
    const python=process.env.ZHIZAO_PYTHON || path.join(process.env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
    const child=spawn(python,['-B','-X','utf8',path.join(__dirname,'desktop-plan.py'),'--project',folder,
      '--revision',String(revision),'--sheet',id,...(batch_id?['--batch-id',batch_id]:[])],
      {cwd:repo,windowsHide:true,shell:false,stdio:['ignore','pipe','ignore'],timeout:60000});
    let output='';
    child.stdout.setEncoding('utf8').on('data',chunk=>{output+=chunk;if(output.length>2e6)child.kill();});
    child.once('error',reject);
    child.once('close',code=>{
      if(code===0)try{
        const plan=JSON.parse(output);
        if(plan.status==='ready' && (plan.batch_id!==batch_id || (batch_id && !Array.isArray(plan.batch_runs))))
          return reject(new Error('复核范围与原选型批次不符。'));
        return resolve(plan);
      }catch{}
      reject(new Error('无法核对设计复核范围。'));
    });
  });
}
function bindKey(saved,sheet,index){
  return createHash('sha256').update(JSON.stringify([saved._generation??0,saved.active??null,
    sheet.revision,sheet.id,saved.purchase?.items?.[index],sheet.items?.[index] && plannedQuery(sheet.items[index])])).digest('hex');
}
const validFor=24*60*60*1000;
const fresh=when=>Number.isFinite(Date.parse(when)) && Date.parse(when)<=Date.now()+30000 && Date.now()-Date.parse(when)<validFor;
// A prior observation can still be useful for design but cannot establish
// that access has recovered. Some worker times have only second precision.
const observedInRun=row=>Date.parse(row.observed_at)+999>=Date.parse(row.started_at) &&
  Date.parse(row.observed_at)<=Date.parse(row.finished_at)+999;
// Display only. Rebuild from the last live receipt, never trust a saved summary.
function candidateReference({latest:r,candidate,observation}){
  if(!r || !candidate || observation || r.observation || r.stale || r.revoked ||
     r.run_id!==candidate.run_id || r.url!==candidate.url || r.variant!==candidate.variant ||
     r.status!=='candidate' || r.stage!=='assessed' || !fresh(r.observed_at) ||
     r.decision?.status!=='hold' || r.decision?.recommended || r.rows?.length ||
     r.decision.constraints?.some(c=>['conflict','fail'].includes(c.status)))return;
  const matches=r.reviewed?.filter(x=>x.url===r.url && x.variant===r.variant && x.scope===r.scope &&
    x.query===r.query && x.observed_at===r.observed_at && !x.rows?.length);
  if(matches?.length!==1 || matches[0].gaps?.some(g=>g.status!=='unknown'))return;
  const rows=pageReferences(r.page_rows,r.variant);
  if(!rows.length || JSON.stringify(rows)!==JSON.stringify(pageReferences(matches[0].page_rows,r.variant)))return;
  const figures=new Map(), fields=new Map(), models=new Set();
  for(const x of rows){
    if(figures.has(x.page) && figures.get(x.page)!==x.figure_id)return;
    figures.set(x.page,x.figure_id);
  }
  for(const x of rows){
    if(!['group','model'].includes(x.applicability) || figures.get(x.source_page)!==x.source_figure)continue;
    models.add(x.model);
    const key=variantKey(x.field).toLowerCase(),last=fields.get(key);
    // Ambiguous labels, including multiple supply rails, stay in the detail.
    if(!fields.has(key))fields.set(key,x);
    else if(!last || last.value!==x.value)fields.set(key,null);
  }
  if(models.size!==1)return;
  const highlights=[...fields.values()].filter(x=>x && !/短接|跨接|跳线|焊盘|严禁|禁止/.test(x.field+x.value))
    .slice(0,4).map(({field,value,page,figure_id})=>({field,value,page,figure_id}));
  if(!highlights.length)return;
  const unresolved=[...new Set((matches[0].gaps||[]).map(g=>safe(g.label,180)).filter(Boolean))];
  return {model:[...models][0],selected:r.variant,highlights,unresolved,scope:'reference_only'};
}
const recommended=e=>e?.status==='candidate' && e.decision?.recommended && fresh(e.observed_at);
function canReview(row){
  if(!row || row.observation)return false;
  if(recommended(row))return true;
  if(row.status==='candidate' && row.stage==='assessed' && row.source==='merchant' &&
      fresh(row.observed_at) && row.reviewed?.some(r=>r.option_reference && fresh(r.observed_at) &&
        Date.parse(row.started_at)<=Date.parse(r.observed_at) && Date.parse(r.observed_at)<=Date.parse(row.finished_at)))
    return true;
  const eligible=row.status==='candidate' && row.stage==='assessed' ||
    row.status==='stopped' && ['identity','different_variant','unconfirmed','review_limit','changes'].includes(row.stage);
  return eligible && !!row.reviewed?.some(r=>r.heading && r.rows?.length && fresh(r.observed_at));
}
function adopted(row,revision) {
  const d=row?.desktop_design;
  return d?.adopted===true && d.recommended===true && d.checked_revision===revision &&
    Number.isSafeInteger(d.revision) && d.revision>=0 && d.revision<revision && fresh(d.observed_at);
}
const localStop=new Set(['query','not_supported','review_limit','unconfirmed','contradiction','no_match']);
function mayAdvance(row){
  return !row.observation && !blocked.has(row.stage) && (['candidate','no_match'].includes(row.status) ||
    (['stopped','failed'].includes(row.status) && localStop.has(row.stage)));
}
function batchBinding(saved,sheet){
  return createHash('sha256').update(JSON.stringify(sheet.items.map((_,i)=>bindKey(saved,sheet,i)))).digest('hex');
}
function offlineOptions(saved,view){
  const order=saved?.purchase;
  if(order?.offline!==true || !Number.isSafeInteger(saved.revision) || saved.revision<1 ||
      saved.work || view.revision!==saved.revision || !Array.isArray(view.study_channels) ||
      ['error','changed','running'].includes(view.status) || view.busy || view.procurement?.status==='running')return [];
  return options({...saved,purchase:{...order,offline:false}},view.purchase)
    .map(sites=>sites.filter(p=>view.study_channels.includes(p)));
}
function readBatch(data,saved,sheet){
  const b=data.batch;
  if(!b || !token(b.batch_id) || !Array.isArray(b.items) || b.items.length>sheet.items.length ||
      !b.items.every(i=>Number.isSafeInteger(i) && i>=0 && i<sheet.items.length) ||
      new Set(b.items).size!==b.items.length || !Number.isSafeInteger(b.position) ||
      b.items[b.position-1]!==data.item || b.binding!==batchBinding(saved,sheet) ||
      !['running','paused','cancelled','complete','blocked','interrupted','stale'].includes(b.status))return;
  return {batch_id:b.batch_id,items:b.items,position:b.position,total:b.items.length,
    ...(b.pausing===true?{pausing:true}:{}),
    ...(Number.isSafeInteger(b.round) && b.round>0 ? {round:b.round}:{}),
    full_order:b.full_order===true || b.full_order===undefined && b.items.length===sheet.items.length,
    ...(typeof b.home_ready==='boolean'?{home_ready:b.home_ready}:{}),
    review_design:b.review_design===true,status:!data.finished_at?'interrupted':b.status};
}
// Only reorder an explicitly resumed queue. A click intention ("submit") or
// focusing the search box is not evidence that a lookup actually took place.
const lookupStages=new Set(['search_sent','resume_results','reading_titles','shortlist','opening',
  'identity_check','compare_next','choose','switch','selected','reading','crosscheck','reviewed']);
// Display only. Read the full receipt before trimming the visible event log.
// Never use this reconstruction for dispatch, cooldowns, evidence or retries.
function stopContext(entry,data){
  const stage=entry.observation?'account_report':
    blocked.has(data.batch?.return_stage)?data.batch.return_stage:entry.stage;
  if(!blocked.has(stage) && !entry.observation && !['failed','stopped','handoff','cancelled'].includes(entry.status))return;
  let pending,lookup='unknown';
  for(const e of data.events){
    if(e?.kind==='handoff'){
      pending=e.stage;
      continue;
    }
    if(e?.kind!=='progress')continue;
    // A confirmation request or a loading frame does not prove recovery.
    const observed=lookupStages.has(e.stage) ||
      ['empty_results','observe_results','observe_screen','browse_results','detail','opening_specs','read_sheet'].includes(e.stage);
    if(observed || ['resumed','attached','search_ready','search_readback','submit','home_ready'].includes(e.stage))
      pending=undefined;
    if(e.stage==='search_sent'){
      if(lookup!=='results')lookup='sent';
    }else if(observed){
      lookup='results';
    }else if(e.stage==='submit' && lookup==='unknown')lookup='intent';
  }
  const waiting=stage==='timeout' && ['signin','verification','page_error','browser_prompt','obscured',
    'location_unconfirmed','entry_input_focused','store_field_obscured','store_button_obscured',
    'user_input','focus_changed','target_changed'].includes(pending);
  return {reason:waiting?pending:stage,lookup,timed_out:['timeout','verification_timeout','signin_timeout'].includes(stage)};
}
const recognitionStops=new Set(['edge_ambiguous','edge_scope','changes','different_variant','identity',
  'cards_unavailable','results_unreadable']);
function deferRepeatedRow(records,latest,pending){
  if(pending.length<2 || pending[0]!==latest.item)return;
  const sameBatch=records.filter(r=>r.batch?.batch_id===latest.batch.batch_id);
  const attempted=r=>r.events.some(e=>e.kind==='progress' && lookupStages.has(e.stage));
  const localFailure=r=>r.batch.status==='interrupted' && !r.batch.pausing && !r.observation &&
    r.status==='stopped' && recognitionStops.has(r.stage) && r.finished_at && attempted(r) &&
    !r.events.some(e=>e.kind==='operator' || e.kind==='handoff' || blocked.has(e.stage) ||
      ['verification','signin','cancelled','pause','browser_prompt','page_error'].includes(e.stage));
  if(!localFailure(latest) || !sameBatch.some(r=>r.item===latest.item && r.run_id!==latest.run_id &&
      localFailure(r)))return;
  // Once every remaining row has had a turn, retain the original breakpoint.
  if(!pending.slice(1).some(i=>!sameBatch.some(r=>r.item===i && (mayAdvance(r)||attempted(r)))))return;
  pending.push(pending.shift());
  return latest.item;
}
function plans(saved,sheet,list,limits){
  const allowed=options(saved,sheet),result={};
  for(const platform of ['JD','Taobao']){
    const eligible=allowed.flatMap((sites,i)=>sites.includes(platform)?[i]:[]);
    if(!eligible.length)continue;
    const records=list.filter(r=>r.platform===platform);
    const latest=records.find(r=>r.batch);
    const prior=latest?.batch;
    const limit=limits[platform];
    // Browser changes and publication never shorten a platform's waiting time.
    // An account warning additionally needs a successful, explicit single check.
    const waiting=!!limit && limit.until>Date.now();
    const stopped=waiting || !!limit?.account;
    const retry_after=waiting?new Date(limit.until).toISOString():undefined;
    const probe=!!(limit && !stopped);
    let accepted=0,carried=0,checked=0;
    const rows=eligible.filter(i=>{
      const item=sheet.items[i],latest=list.find(r=>r.item===i);
      if(records.some(r=>r.item===i && mayAdvance(r) && fresh(r.finished_at)))checked++;
      if(adopted(item,sheet.revision)){carried++;return false;}
      if(item.study?.review?.status==='verified' ||
          (platform==='JD' && item.visual_review?.review?.status==='verified' && fresh(item.visual_review.observed_at)) ||
          (recommended(latest) && (latest.platform===platform || latest.stage==='assessed'))){
        accepted++;
        return false;
      }
      return true;
    });
    // A single check may finish the interrupted row outside the original
    // worker. Keep the original scope when resuming, including after a gate.
    const paused=prior && ['running','paused','interrupted','blocked'].includes(prior.status);
    const finishedSeparately=i=>{
      if(!paused || !prior.items.includes(i))return false;
      const r=records.find(x=>x.item===i);
      return r && !r.batch && Date.parse(r.started_at)>=Date.parse(latest.started_at) &&
        mayAdvance(r) && fresh(r.finished_at);
    };
    const continued=paused && prior.items.filter((i,n)=>rows.includes(i) && !finishedSeparately(i) &&
      (n>=prior.position || (n===prior.position-1 && !mayAdvance(latest))));
    const pending=paused && continued.length ? continued : rows.filter(i=>{
      const r=records.find(x=>x.item===i);
      return !finishedSeparately(i) && !(r?.batch && mayAdvance(r) && fresh(r.observed_at || r.finished_at));
    });
    const resume=!!(paused && continued.length && !stopped);
    const deferred=resume && !probe?deferRepeatedRow(records,latest,pending):undefined;
    result[platform]={pending:stopped?[]:pending,eligible:eligible.length,skipped:sheet.items.length-pending.length,
      deferred,
      checked,accepted,carried,unresolved:rows.length,retry_after,probe,needs_account_check:!!limit?.account,
      full_order:resume?prior.full_order:undefined,
      blocked:stopped,resume:resume?prior.batch_id:undefined,review_design:resume?prior.review_design:undefined,
      browser:resume?latest.browser:undefined,
      completed:resume?prior.items.filter(i=>!pending.includes(i)):[],
      last:prior && {batch_id:prior.batch_id,total:prior.total,position:prior.position,
        status:stopped?'blocked':prior.status,message:latest.message,stage:latest.stage,
        stop_context:latest.stop_context}};
  }
  return result;
}
function same(meta,p){return meta.project===p.project && meta.id===p.id && meta.revision===p.revision && meta.run_id===p.run_id;}
function previousStep(events){
  const event=events.findLast(e=>['progress','handoff'].includes(e?.kind) &&
    !['recheck','cancelled','timeout'].includes(e.stage));
  if(!event || !safe(event.stage,68) || !safe(event.message,520))return;
  return {kind:event.kind,stage:event.stage,message:event.message,at:safe(event.at,40)};
}
function records({cleanPath,reject,launchDesktop=launch}) {
  let active;
  const folderName='.m1/desktop-selection';
  const snapshot=job=>({...job.data,events:job.data.events.slice(),batch:job.data.batch && {...job.data.batch}});
  function progress(project){
    if(active?.data.project===project) return snapshot(active);
  }
  async function save(folder,data){
    const base=await cleanPath(folder,folderName,true);
    await fs.mkdir(base,{recursive:true});
    const file=await cleanPath(folder,folderName+'/'+data.run_id+'.json',true);
    const tmp=file+'.'+randomUUID()+'.tmp';
    await fs.writeFile(tmp,JSON.stringify(data),{encoding:'utf8',flag:'wx',mode:0o600});
    await fs.rename(tmp,file);
  }
  function persist(job){
    const data=snapshot(job);
    job.pending=job.pending.then(()=>save(job.folder,data)).catch(()=>{job.writeError=true;});
    return job.pending;
  }
  async function receipts(folder,project){
    const base=await cleanPath(folder,folderName,true);
    const names=await fs.readdir(base).catch(err=>{if(err.code==='ENOENT')return [];throw err;});
    const loaded=[],limits={};
    for (const name of names.filter(n=>/^[a-f0-9]{32}\.json$/.test(n))){
      const file=await cleanPath(folder,folderName+'/'+name);
      let data;
      try{
        if((await fs.stat(file)).size>650000)continue;
        data=JSON.parse(await fs.readFile(file,'utf8'));
      }catch{continue;}
      if(!data || data.run_id+'.json'!==name || data.project!==project ||
          !['JD','Taobao'].includes(data.platform))continue;
      loaded.push(data);
    }
    loaded.sort((a,b)=>Date.parse(a.started_at)-Date.parse(b.started_at));
    for(const data of loaded){
      // Keep only a reason/time for other versions, never their selections.
      if(data.observation || blocked.has(data.stage) || blocked.has(data.batch?.return_stage)){
        const reported=Array.isArray(data.events)?data.events.findLast(e=>blocked.has(e?.stage)):null;
        const at=Date.parse(reported?.at || data.finished_at || data.started_at);
        if(Number.isFinite(at) && at<=Date.now()+30000){
          const limit=limits[data.platform]??={until:0,account:false};
          limit.until=Math.max(limit.until,restrictionUntil(at,reported?.message || data.message,
            data.batch?.retry_after_seconds || data.retry_after_seconds));
          limit.account||=!!data.observation || (data.batch?.return_stage || data.stage)==='account_abnormal';
        }
      }else{
        const limit=limits[data.platform];
        if(limit && (!limit.account || !data.batch) && Date.parse(data.started_at)>=limit.until &&
            Date.parse(data.started_at)<=Date.now()+30000 && observedInRun(data) && data.stage==='assessed' &&
            cleanResult(data,data.platform).status==='candidate')delete limits[data.platform];
      }
    }
    return {receipts:loaded,limits};
  }
  async function guardPlatform(folder,project,sites,{single=false}={}){
    const {limits}=await receipts(folder,project);
    for(const p of sites){
      const limit=limits[p];
      if(!limit)continue;
      const site=p==='JD'?'京东':'淘宝';
      if(limit.until>Date.now())reject(409,site+'仍在等待期。请至少等到 '+new Date(limit.until).toLocaleString('zh-CN')+' 后再试。');
      if(!single)reject(409,site+(limit.account?'需要本人核实账号后先试查一件。':'请先从本机桌面选型试查一件。'));
    }
  }
  async function overview(folder,project,saved,sheet) {
    const {receipts:recorded,limits}=await receipts(folder,project);
    const list=[];
    const archive={};
    for(const data of recorded){
      const index=data.item;
      // A new search policy may change the projected sheet without changing
      // the physical project. Show only a read-only, same-part history. Never
      // put these entries in the active queue or pass them to review/open.
      if(data.revision===sheet.revision && token(data.id) && data.id!==sheet.id &&
         Number.isSafeInteger(index) && index>=0 && sheet.items[index] &&
         data.part && data.part===saved.purchase?.items?.[index]?.part &&
         data.status==='candidate' && data.stage==='assessed' && !data.observation &&
         observedInRun(data) && Array.isArray(data.reviewed)){
        const old=cleanResult(data,data.platform);
        if(old.status==='candidate' && old.reviewed?.length){
          const store=archive[index]??={};
          store[data.platform]={at:old.observed_at,variants:old.reviewed.map(x=>x.variant)};
        }
      }
      if(data.revision!==sheet.revision ||
          data.id!==sheet.id || !Number.isSafeInteger(index) || !sheet.items[index] ||
          !['JD','Taobao'].includes(data.platform) || data.binding!==bindKey(saved,sheet,index) ||
          data.run_id===active?.data.run_id || !Array.isArray(data.events)) continue;
      // Only a locally pinned, canonical product link can be opened.
      const {run_id,platform,revision,id,started_at,finished_at}=data;
      const entry={project,revision,id,item:index,run_id,started_at,finished_at,platform,batch:readBatch(data,saved,sheet),
        browser:browsers.includes(data.browser)?data.browser:undefined,
        events:data.events.slice(-50).map(e=>({stage:safe(e?.stage,68),message:safe(e?.message,520),
          previous_step:e?.kind==='operator'?previousStep([e.previous_step]):undefined,
          at:e?.at,kind:['operator','progress','handoff','result'].includes(e?.kind)?e.kind:'progress'})),
        observation:safe(data.observation,240),...cleanResult(data,platform)};
      if(entry.observation){
          delete entry.reviewed;
        const reported=data.events.findLast(e=>e?.kind==='operator' && e.stage==='account_abnormal');
        entry.observation_step=previousStep([reported?.previous_step]) ||
          previousStep(data.events.slice(0,reported?data.events.indexOf(reported):data.events.length));
      }
      if(!data.finished_at) Object.assign(entry,{status:'stopped',stage:'interrupted',message:'上次本机选型中断，未自动重复检索。'});
      if(entry.observation && entry.status==='candidate'){
        // Keep the original worker response on disk, but revoke its recommendation
        // and any clickable target, even if feedback arrived after the final result.
        Object.assign(entry,{status:'stopped',stage:'account_abnormal',decision:undefined,url:undefined,
          message:'本人报告账号异常，本次选型已暂停使用，请先在商城核实。'});
      }
      entry.stop_context=stopContext(entry,data);
      entry.can_review=canReview(entry);
      list.push(entry);
    }
    list.sort((a,b)=>Date.parse(b.started_at)-Date.parse(a.started_at));
    const out={};
    for(const entry of list){
      const current=out[entry.item]??={};
      current.latest??=entry;
      if(!current.candidate && !current.observation && !blocked.has(current.latest.stage) &&
          entry.status==='candidate') current.candidate=entry;
      if(!current.observation && entry.observation){
        current.observation=entry.observation;
        current.observation_step=entry.observation_step;
      }
    }
    for(const current of Object.values(out)){
      const summary=candidateReference(current);
      if(summary)current.reference_summary=summary;
    }
    return {history:out,batches:plans(saved,sheet,list,limits),archive};
  }
  const history=async (...args)=>(await overview(...args)).history;
  function note(job,kind,stage,text) {
    const d=job.data;
    const previous_step=kind==='operator' && stage==='account_abnormal'?previousStep(d.events):undefined;
    d.events.push({kind,stage,message:text,at:new Date().toISOString(),previous_step});
    // Long visual comparisons can use more than 96 events. A single retry
    // needs the launch and every handoff to survive, not just the tail.
    if (d.events.length>(d.batch?96:192)) {
      if(!d.batch)d.events_truncated=true;
      const index=d.events.findIndex(e=>e.kind==='progress');
      d.events.splice(Math.max(index,0),1);
    }
  }
  function update(job,e){
    if(active!==job || job.stop || job.data.finished_at) return;
    const d=job.data, stage=/^[a-z_0-9]{1,68}$/.test(e.stage)?e.stage:'review';
    const msg=message(e.message);
    // The workbench may briefly own focus while the operator clicks Resume.
    // Re-observing the same obstacle never proves the storefront is ready.
    if(d.recheck && !blocked.has(stage) && (stage!==e.stage || !safe(e.message,520) || stage===d.recheck.stage ||
        ['recheck','loading','unknown_page','focus_changed'].includes(stage)))return;
    delete d.recheck;
    Object.assign(d,{status:e.type==='handoff'?'waiting':'running',stage,message:msg});
    // A detail URL and option belong to their own listing only. Do not show
    // the previous selection beside a new search, card or in-flight switch.
    if(['refine','search','compare_next','opening'].includes(stage)){
      delete d.title;delete d.url;delete d.variant;delete d.count;
    }
    if(stage==='switch'){delete d.url;delete d.variant;}
    for (const [k,v] of Object.entries(details(e,d.platform)))if(v!==undefined)d[k]=v;
    if (d.events.at(-1)?.message!==msg || d.events.at(-1)?.stage!==stage) {
      note(job,e.type,stage,msg);persist(job);
    }
    if(blocked.has(stage)){
      d.retry_after_seconds=waitSeconds(e.retry_after_seconds);
      stop(job,'account_abnormal',undefined,stage,msg);
    }
  }
  function stop(job,command,observation,stage,text){
    const abnormal=command==='account_abnormal';
    job.stop={status:abnormal?'stopped':'cancelled',stage:stage||(abnormal?'account_abnormal':'cancelled'),
      message:text||(abnormal?'已记录账号异常，停止本次访问。请本人检查商城状态。':'本次选型已停止，没有重复提交。')};
    if(observation) job.data.observation=observation;
    delete job.data.recheck;
    Object.assign(job.data,job.stop,{status:'stopping'});
    note(job,observation?'operator':'progress',job.stop.stage,observation||job.stop.message);
    job.worker?.control(command);
    persist(job);
  }
  async function start({folder,project,revision,id,item,platform,browser='dedicated',saved,sheet,release,check,batch,review,priorSelected=[],onEnd}) {
    if(active)reject(409,'已有桌面选型任务，请等待结束。');
    if(!browsers.includes(browser))reject(400,'请选择选型窗口。');
    const firstMessage=attachedBrowser(browser)?'请在 25 秒内切到已打开'+(platform==='JD'?'京东':'淘宝')+'首页的 '+browserName(browser)+'，保持该页在前台。':'正在打开采购专用窗口…';
    const items=batch?.items || [item], startAt=batch?.position-1 || 0;
    const selected=[...priorSelected],owners=new Set();
    function newJob(index){
      const item=items[index],part=saved.purchase.items[item].part || '';
      const data={project,revision,id,item,platform,browser,part,
        run_id:randomUUID().replaceAll('-',''),binding:bindKey(saved,sheet,item),started_at:new Date().toISOString(),
        status:'running',stage:'start',message:index===startAt?firstMessage:'正在同一窗口准备下一件物料…',events:[]};
      if(batch)data.batch={...batch,position:index+1,status:'running'};
      owners.add(data.run_id);
      const job={folder,pending:Promise.resolve(),data,owners};
      note(job,'progress','start',data.message);
      return job;
    }
    async function begin(job,prior){
      const {part,item}=job.data;
      await persist(job);
      if(job.writeError)throw new Error('无法保存本次进度。');
      if(!await check(!!prior,item))reject(409,'采购单已变化，未继续访问商城。');
      if(job.stop)return;
      const args={folder,revision,id,part,item,platform,browser,batch:!!batch,event:e=>update(job,e)};
      job.worker=prior?prior.next(args):launchDesktop(args);
      if(job.stop)job.worker.control('cancel');
    }
    const first=active=newJob(startAt);
    try{
      await begin(first);
    }catch(err){
      active=null;
      if(err.status)throw err;
      reject(503,'无法保存进度或启动桌面选型，请检查本机工作环境。');
    }
    const response={status:'started',desktop:snapshot(first)};
    void (async()=>{
      let job=first,worker=job.worker,complete=false;
      try {
        for(let index=startAt;index<items.length;index++){
          let out;
          const timeout=setTimeout(()=>{if(!job.stop)stop(job,'cancel',undefined,'timeout','本轮等待已超时，保留已查进度。');},30*60*1000).unref();
          try{
            if(index!==startAt){
              await begin(job,worker);
              if(job.worker)worker=job.worker;
            }
            const result=await job.worker?.done;
            if(result){
              out=cleanResult(result,platform);
              job.data.usage=out.usage;
              if(job.stop && blocked.has(out.stage)){
                const wait=Math.max(job.data.retry_after_seconds||0,out.retry_after_seconds||0);
                if(!blocked.has(job.stop.stage) || out.stage==='account_abnormal')Object.assign(job.stop,out);
                if(wait)job.stop.retry_after_seconds=wait;
              }
            }
            // A late platform warning outlives this engineering revision and
            // cancellation. Only discard the obsolete product observation.
            if(!blocked.has(out?.stage) && (batch || out?.status==='candidate' || out?.reviewed?.length) &&
                !job.stop && !await check(true,items[index]))
              out={status:'stopped',stage:'stale',message:'工程已改变，未采用旧结果。'};
          }catch(error){
            out=error.status===409?{status:'stopped',stage:'stale',message:'工程已改变，已停止整单选型。'}:null;
          }finally{clearTimeout(timeout);}
          const result=job.stop || out || {status:'failed',stage:'worker_failed',message:'选型进程中断，请查看最后一步。'};
          const d=job.data;
          delete d.url;delete d.variant;delete d.title;delete d.recheck;
          Object.assign(d,result,{query:result.query || d.query,finished_at:new Date().toISOString()});
          if(canReview(d))selected.push(d.item);
          if(batch) {
            const probeIncomplete=batch.probe && index===startAt && !(d.status==='candidate' &&
              d.stage==='assessed' && observedInRun(d) && fresh(d.observed_at));
            d.batch.status=blocked.has(d.stage)||d.observation?'blocked':d.stage==='stale'?'stale':
              d.status==='cancelled'?'cancelled':!mayAdvance(d)?'interrupted':
              probeIncomplete?'paused':index===items.length-1?'complete':d.batch.pausing?'paused':'running';
            if(probeIncomplete && d.batch.status==='paused')
              d.message+=' 试查尚未确认商品，已暂停后续物料。';
          }
          note(job,'result',d.stage,d.message);
          await persist(job);
          await job.pending;
          if(!batch || job.writeError || job.stop || d.batch.status!=='running'){
            complete=d.batch?.status==='complete' && !job.writeError && !job.stop && !d.batch.pausing;
            break;
          }
          job=active=newJob(index+1);
        }
      }finally{
        try{
          const reviewing=complete && batch.review_design && selected.length>0 && !job.stop;
          // A completed comparison also owns its last detail/list tab, even
          // when no SKU has supplied enough data for a design revision.
          let returnHome=false;
          if(complete && !job.stop && !job.writeError){
            try{ returnHome=!!await check(true,job.data.item) && !job.stop; }
            catch{ /* Never navigate on an unreadable or superseded project. */ }
          }
          const receipt=await worker?.finish?.(returnHome);
          if(returnHome && (!job.stop || blocked.has(receipt?.stage))){
            const d=job.data;
            d.batch.home_ready=receipt?.ready===true;
            if(blocked.has(receipt?.stage)){
              d.batch.status='blocked';
              d.batch.return_stage=receipt.stage;
              d.batch.retry_after_seconds=receipt.retry_after_seconds;
              note(job,'result',receipt.stage,receipt.message);
            }else {
              note(job,'result',d.batch.home_ready?'home_ready':'return_unconfirmed',
                d.batch.home_ready?'已回到原商城首页。':'未确认已返回原商城入口，已保留现有页面，不自动继续检索。');
            }
            await persist(job);
          }
          if(reviewing && !job.stop && !job.writeError && await check(true,job.data.item) && !job.stop){
            active=null;
            await review(selected,attachedBrowser(browser) && returnHome && receipt?.ready===true);
          }
        }finally{if(active===job)active=null;release();onEnd?.(job.data);}
      }
    })().catch(()=>{ /* A worker or design error may never start another search. */ });
    return response;
  }
  async function control(folder,p) {
    const {run_id,command,observation}=p;
    if (!token(run_id) || !token(p.id) || !Number.isSafeInteger(p.revision) ||
        Object.keys(p).some(k=>!['project','revision','action','id','run_id','command','observation'].includes(k)) ||
        !['resume','pause','cancel','account_abnormal'].includes(command) ||
        (observation!==undefined && (command!=='account_abnormal' || !safe(observation,240) ||
            /\d{5,}|密码|验证码|cookie|token|邮箱|手机号|账号\s*是/i.test(observation))))
      reject(400,'请仅描述页面提示，不要填写账号、验证码或密码。');
    const job=active;
    const text=command==='account_abnormal'?(observation||'我看到平台提示账号异常。'):undefined;
    // A stop can cross the row boundary between two UI polls. Bind it to
    // this live batch, never to a later run, another project or a new handoff.
    if(job?.data.batch && job.folder===folder && job.owners.has(run_id) &&
        same(job.data,{...p,run_id:job.data.run_id}) && command!=='resume' &&
        (!same(job.data,p) || job.data.finished_at || !job.worker)){
      if(command==='pause' && !job.stop && job.data.batch.position<job.data.batch.total){
        job.data.batch.pausing=true;
        if(job.data.batch.status==='running' && job.data.finished_at)job.data.batch.status='paused';
        note(job,'operator','pause','已请求完成本件后暂停，不会启动下一件。');
        await persist(job);
      }else if(command==='account_abnormal' || command==='cancel'){
        if(job.data.finished_at){
          job.stop={status:'stopped'};
          job.worker?.control(command);
          if(text)job.data.observation=text;
          job.data.batch.status=text?'blocked':'cancelled';
          note(job,'operator',text?'account_abnormal':'cancelled',text||'本次整单选型已停止。');
          await persist(job);
        }else stop(job,command,text);
      }else reject(409,'已是最后一件，无需暂停后续物料。');
      return {status:'accepted',desktop:snapshot(job)};
    }
    if(text && job?.folder===folder && same(job.data,p)){
      // A user's report may cross the worker's last frame or cancellation.
      if(job.data.finished_at){
        await job.pending;
        if(active!==job)return control(folder,p);
      }else if(job.stop){
        job.data.observation=text;
        note(job,'operator','account_abnormal',text);
        await persist(job);
        return {status:'accepted',desktop:snapshot(job)};
      }
    }
    if(!job || job.folder!==folder || !same(job.data,p) || job.stop || !job.worker || job.data.finished_at) {
      if(command!=='account_abnormal') reject(409,'原选型已经结束，请刷新清单。');
      if(job) reject(409,'当前还有选型正在结束，请稍后再记录。');
      const file=await cleanPath(folder,folderName+'/'+run_id+'.json',true);
      const record=await fs.readFile(file,'utf8').catch(()=>null);
      if(!record || record.length>650000)reject(409,'找不到对应的选型记录。');
      const data=JSON.parse(record);
      if(!same(data,p)||!Array.isArray(data.events))reject(409,'选型记录不匹配。');
      data.observation=text;
      note({data},'operator','account_abnormal',text);
      await save(folder,data);
      return {status:'recorded'};
    }
    if(command==='pause'){
      const b=job.data.batch;
      if(!b || b.pausing || b.position>=b.total)reject(409,'当前没有后续物料需要暂停。');
      b.pausing=true;
      note(job,'operator','pause','已请求完成本件后暂停，不会启动下一件。');
      persist(job);
    }else if(command==='resume'){
      const d=job.data;
      if(d.status!=='waiting'||d.recheck||blocked.has(d.stage))reject(409,'请等待原页面提示本人处理。');
      d.recheck={stage:d.stage,message:d.message};
      d.stage='recheck';
      d.message='正在复查，请切回原商城窗口并保持在前台。确认页面恢复后会继续选型。';
      note(job,'operator',d.stage,d.message);
      persist(job);
      job.worker.control('resume');
    }else stop(job,command,text);
    await job.pending;
    return {status:'accepted',desktop:snapshot(job)};
  }
  return {start,control,history,overview,guardPlatform,progress,busy:()=>!!active,close(){if(active&&!active.stop)stop(active,'cancel');}};
}
module.exports={options,offlineOptions,launch,records,cleanResult,bindKey,batchBinding,designPlan,candidateReference,maxReviewed,
  attachedBrowser,browserName,browsers,adopted};
