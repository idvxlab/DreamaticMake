'use strict';
const path=require('node:path');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {productTarget}=require('./market-open.cjs');
const repo=path.resolve(__dirname,'..');

// Authorize a row only against the engine's fresh projection *and* the
// persisted order. Draft-only components may not yet appear in the CAD model.
function available(state,sheet) {
  return eligible(state,sheet,false);
}

// First activation has no online receipts. Project only the rows that
// would be eligible on the JD working copy. This never authorizes a search.
function onlineRows(state,view) {
  if (state?.purchase?.offline!==true || state.work || !Number.isSafeInteger(state.revision) ||
      state.revision<1 || view?.revision!==state.revision || !Array.isArray(view.study_channels) ||
      !view.study_channels.includes('JD') || !/^[a-f0-9]{32}$/.test(view.purchase?.id||'') ||
      ['error','changed','running'].includes(view.status) || view.busy || view.procurement?.status==='running') return [];
  return eligible(state,view.purchase,true).slice(0,64);
}

function prefersVisual(state,sheet) {
  const record=state?.purchase,origin=record?.offline_origin;
  return origin?.mode==='visual' && origin.platform==='JD' && record.platforms?.length===1 &&
    origin.revision===state.revision && !!record.batch && origin.live_batch===record.batch &&
    origin.sheet!==sheet?.id && available(state,sheet).length>0;
}

function eligible(state,sheet,offline) {
  const record=state?.purchase;
  if (!record || !sheet || Boolean(record.offline)!==offline || record.revision!==state.revision ||
      sheet.revision!==record.revision || !Array.isArray(record.platforms) || !record.platforms.includes('JD') ||
      !Array.isArray(record.items) || !Array.isArray(sheet.items) ||
      record.items.length!==sheet.items.length) return [];
  return record.items.flatMap((item,index)=>{
    const row=sheet.items[index];
    const unnumbered=item.part==null || item.part==='';
    const named=typeof item.part==='string' && /^[A-Za-z][A-Za-z0-9_]{0,47}$/.test(item.part) &&
      record.items.filter(s=>s.part===item.part).length===1;
    return (unnumbered || named) && row?.name===item.name &&
      (!row.part || row.part===item.part) && (row.next_query??row.query) &&
      row.channels?.some(c=>c.platform==='JD') ? [index]:[];
  });
}

function currentCandidate(row,now=Date.now()) {
  const v=row?.visual_review;
  return v?.status==='candidate' && !gridMarker(v) && v.retained===true && /^[a-f0-9]{64}$/.test(v.version) &&
    ['blocked','mismatch'].includes(v.review?.status) && productTarget('JD',v.link) &&
    Date.parse(v.observed_at)<=now && now<Date.parse(v.expires_at);
}
// A selected option and the numeric JD item number identify a page only.
// No test here treats a merchant title as a manufacturer or model match.
function gridMarker(e) {
  return e?.single==='grid' || e?.item_number!==undefined || e?.excerpt===true;
}
function gridEvidence(e) {
  if (e?.single!=='grid' || typeof e.item_number!=='string' || !/^\d{1,20}$/.test(e.item_number) ||
      e.link!=='https://item.jd.com/'+e.item_number+'.html' || !['商品详情','规格参数'].includes(e.heading) ||
      !Array.isArray(e.quotes) || !e.quotes.length || e.quotes.length>30 ||
      ![e.product,e.variant,...e.quotes].every(s=>typeof s==='string' && s.trim() && s.length<=180 &&
        !/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069<>]|:\/\/|javascript:|data:/i.test(s))) return false;
  const prefix=e.product.slice(0,-e.variant.length);
  if (!e.product.endsWith(e.variant) || !/[\s:：|·/]$/.test(prefix) || !prefix.replace(/[\s:：|·/]/g,'')) return false;
  // The Python extractor validates physical quantities. Keep the same
  // prompt boundary here: no placeholders, identity or free-form prose.
  return e.quotes.every(s=>/^[\p{Script=Han}]+：\d+(?:\.\d+)? *[a-zA-Z转分·/]+$/u.test(s)) &&
    new Set(e.quotes.map(s=>s.split('：')[0])).size===e.quotes.length;
}
function currentExcerpt(row,now) {
  const e=row?.visual_excerpt;
  return e?.status==='excerpt' && e.review===undefined && typeof e.version==='string' &&
    /^[a-f0-9]{64}$/.test(e.version) && typeof e.observed_at==='string' && typeof e.expires_at==='string' &&
    Date.parse(e.observed_at)<=now && now<Date.parse(e.expires_at) && gridEvidence(e);
}
// History is a separate, local-only projection, never a current offer. A
// missing or expired receipt cannot suppress an ordinary first pass.
function historyOf(row,now) {
  const h=row?.visual_history;
  if (row?.visual_review || h?.status!=='history' || gridMarker(h) || typeof h.version!=='string' || !/^[a-f0-9]{64}$/.test(h.version) ||
      typeof h.retry_allowed!=='boolean' || !Array.isArray(h.conflicts) || h.conflicts.length>8 ||
      !h.conflicts.every(c=>typeof c==='string' && c.trim() && c.length<=240) || !Array.isArray(h.quotes) ||
      !h.quotes.length || h.quotes.length>32 || ![h.product,h.variant,h.heading,...h.quotes].every(s=>
        typeof s==='string' && s.trim() && s.length<=180 && !/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(s) &&
        !/价格|原价|单价|报价|售价|到手价|折扣|库存|购物车|付款|登录|扫码|javascript:|data:|www\.|:\/\/|[¥￥$@<>]|\b(?:order|price|checkout)\b/i.test(s.normalize('NFKC').replaceAll(' ',''))) ||
      h.link!==undefined || h.price!==undefined ||
      ![h.observed_at,h.expires_at].every(s=>typeof s==='string' &&
        /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(s))) return;
  const at=Date.parse(h.observed_at), until=Date.parse(h.expires_at);
  if (at+900000<=now && now<until && until<=at+86400000 &&
      (row.visual_refresh_due===undefined || Date.parse(row.visual_refresh_due)===at)) return h;
}
function emptyAt(row,now) {
  const entry=row?.visual_empty;
  if (typeof entry?.observed_at!=='string' || typeof entry.expires_at!=='string') return 0;
  const at=Date.parse(entry.observed_at),until=Date.parse(entry.expires_at);
  return at>0 && at<=now && now<until && until-at<=86400000 ? at:0;
}
function continuousMinutes(count) {
  return Number.isSafeInteger(count) && count>=2 && count<=64 ? Math.min(120,20+4*(count-1)):0;
}
function batchRows(state,sheet) {
  // A confirmed conflict is useful evidence, but it does not fill a bill line.
  // Finish the first pass before revisiting an incompatible option.
  const now=Date.now(), pending=[], conflicts=[], history=[];
  for (const i of available(state,sheet)) {
    const row=sheet.items[i], v=row.visual_review;
    if (row.study?.review?.status==='verified') continue;
    if (currentCandidate(row,now)) {
      if (v.review.status==='mismatch' && (v.retry_allowed===undefined || v.retry_allowed===true)) conflicts.push(i);
      continue;
    }
    // A newly observed grid still needs a genuine variant check. It must
    // not be deferred just because an older, unrelated offer was archived.
    const prior=currentExcerpt(row,now)?undefined:historyOf(row,now);
    if (!prior) pending.push(i);
    else if (!prior.conflicts.length) history.push(i);
    else if (prior.retry_allowed) conflicts.push(i);
  }
  const priority=i=>Date.parse(sheet.items[i].visual_refresh_due)||0;
  if (pending.length || conflicts.length) {
    const first=pending.sort((a,b)=>priority(a)-priority(b)).concat(conflicts);
    const when=i=>emptyAt(sheet.items[i],now);
    return first.filter(i=>!when(i)).concat(first.filter(when).sort((a,b)=>when(a)-when(b))).slice(0,64);
  }
  return history.sort((a,b)=>Date.parse(sheet.items[a].visual_history.observed_at)-
    Date.parse(sheet.items[b].visual_history.observed_at)).slice(0,64);
}
function summarizeBatch(out,sheet,indices) {
  if (out?.status!=='batch' || !Number.isSafeInteger(out.attempted) ||
      !Number.isSafeInteger(out.total) || out.total<0 || out.total>indices.length ||
      out.attempted<0 || out.attempted>out.total || !out.versions || typeof out.versions!=='object' ||
      Array.isArray(out.versions) || Object.keys(out.versions).length>out.attempted)
    return {status:'incomplete',message:'检索中断。请刷新清单核对已保存的候选，可继续查剩余物料。'};
  // A child event is only a pointer. The server's fresh projection must
  // contain this exact unexpired version against the approved line.
  const now=Date.now();
  const excerpts=new Set(indices.filter(i=>Object.hasOwn(out.versions,String(i)) &&
    currentExcerpt(sheet.items[i],now) && sheet.items[i].visual_excerpt.version===out.versions[i]));
  const confirmed=indices.filter(i=>!excerpts.has(i) && Object.hasOwn(out.versions,String(i)) &&
    currentCandidate(sheet.items[i],now) && sheet.items[i].visual_review.version===out.versions[i]);
  const archived=indices.filter(i=>!excerpts.has(i) && Object.hasOwn(out.versions,String(i)) &&
    typeof out.versions[i]==='string' && historyOf(sheet.items[i],now)?.version===out.versions[i]).length;
  const conflicts=confirmed.filter(i=>sheet.items[i].visual_review.review.status==='mismatch').length;
  const saved=confirmed.length-conflicts;
  const empty=Array.isArray(out.empty) && out.empty.length+Object.keys(out.versions).length<=out.attempted &&
    new Set(out.empty).size===out.empty.length && out.empty.every(i=>indices.includes(i) &&
      !Object.hasOwn(out.versions,String(i)) && (!currentCandidate(sheet.items[i],now) ||
        sheet.items[i].visual_review.review.status==='mismatch')) ?
      '第 '+out.empty.map(i=>i+1).join('、')+' 行本次没有搜索结果，仍待查。':'';
  const note=out.reason==='quota'?'模型额度不足，已停止。':
    out.reason==='attention'?'需要本人检查专用窗口。':
    out.reason==='scope'?'工程已经变化，请刷新清单。':
    out.reason!=='complete'?'本轮已中断，已确认的记录保留。':'';
  return {status:'batch',attempted:out.attempted,total:out.total,saved,excerpts:excerpts.size,...(conflicts?{conflicts}:{}),
    ...(archived?{archived}:{}),
    message:note+empty+'本轮新增 '+saved+' 项待核候选。'+
      (excerpts.size?'另有 '+excerpts.size+' 项仅摘录商家参数，仍待选型。':'')+
      (conflicts?'另有 '+conflicts+' 项规格不符，未计入候选。':'')+
      (archived?'本轮保存的 '+archived+' 项已转为历史记录，未计入当前候选。':'')+
      (confirmed.length+archived<out.total?'未完成或已过期的行可继续查询。':'')+'适配性以各行工程复核为准。'};
}
const progress={
  input_query:'填写本行搜索词', click:'查看商品或选择规格', wait:'等待页面稳定', back:'返回上一页',
  scroll_down:'向下查找参数', scroll_up:'向上复核款式',read_section:'复核所选款式的原文',
  read:'复核参数',handoff:'交给用户处理',stop:'结束观察'
};
const holds={
  focus:'已停下。请回到原标签页，点击扩展继续。',site_challenge:'请在原窗口完成验证后点击扩展继续。',
  sign_in_requested:'请在原窗口登录后点击扩展继续。',outside_scope:'已暂停。请完成登录或验证，回到原京东页面再点击扩展。',
  unexpected_query:'搜索词已变，请回到本次检索结果再点击扩展。',
  loading_timeout:'页面仍在加载，已保留窗口。显示完整后请在原标签页点击扩展继续。',
  action_pending:'已点击，尚未确认页面变化，窗口已保留。请勿重复提交，稍后在原标签页点击扩展继续核对。',
  unsupported_layout:'页面已显示，暂时无法确认商品或完整规格。请回到商品页并让规格区域可见，再点击扩展继续。',
  site_page_error:'京东提示页面异常。窗口已保留，请确认页面恢复后再点击扩展。',
  item_unavailable:'这件商品已下架。请在原标签页返回本次搜索结果，再点击扩展继续查看其他商品。',
  detail_not_loaded:'商品详情一直空白，已暂停。请在原标签页回到本次搜索结果，再点击扩展继续选款。',
  site_throttled:'京东提示访问频繁，已停止尝试。请等平台允许访问后再继续。',
  not_ready:'页面尚未稳定，已保留窗口。检查页面后可点击扩展继续。',
  frame:'已停止捕获，请确认原标签页正常显示，再点击扩展。',resumed:'正在重新观察当前页面。'
};
function describe(record) {
  if (record?.excerpt_continued===true) return '已保留商家参数，继续查看同一物料的其他商品。';
  const turn=record?.turn;
  if (record?.excerpt===true && !record.batch_saved) return '仅摘录商家参数，仍待选型。';
  if (record?.catalog==='local') return '已保留所选款式，正在核对本地厂家资料。';
  if (record?.catalog==='online') return '已保留所选款式，正在核对厂家技术目录。';
  if (record?.catalog==='retry') return '厂家资料暂未加载，正在重试本次查询。';
  if (typeof record?.waiting==='string') {
    const messages={loading:'页面仍在加载，正在等待稳定。',layout:'正在等待可安全读取的商品或完整规格区域。',
      item_unavailable_return:'这件商品已下架，正在原标签页自动返回本次搜索结果，再查看其他商品。',
      detail_wait:'商品详情暂时空白，正在等正文显示。请保留原标签页。',
      detail_not_loaded_return:'商品详情等待后仍为空白，正在返回本次搜索结果查看其他候选。',
      deciding:'已收到当前画面，模型正在判断下一步。请保留原标签页。',
      poll_gap:'已超过 20 秒没有收到扩展回应。请检查专用窗口是否仍开着，系统会等待恢复，无需重复搜索。',
      poll_restored:'扩展已恢复连接，正在核对本次操作。',
      unknown:'尚未识别到公开内容，正在等待页面显示。',ready:'页面已稳定，正在复核当前画面。'};
    return Object.hasOwn(messages,record.waiting)?messages[record.waiting]:'';
  }
  if (record?.mode==='extension') return '请在专用窗口点击「智造 · 只读选型」开始。';
  if (typeof record?.hold==='string') return Object.hasOwn(holds,record.hold)?holds[record.hold]:
      '已停止捕获。请检查专用窗口并点击扩展继续。';
  if (!Number.isSafeInteger(turn?.step) || !Object.hasOwn(progress,turn.action)) return '';
  const reason=turn.result==='different_identity'?'当前款式与指定品牌或型号无法对应，重新查看':
      turn.result==='item_unavailable'?'已返回原列表，跳过下架商品，继续查看其他候选':
      turn.result==='repeat_unavailable'?'已避开刚才下架的商品，正在寻找其他候选':
      turn.result==='detail_not_loaded'?'已返回原列表，继续查找能查看详情的商品':
      turn.result==='repeat_unloaded'?'已跳过刚才详情空白的商品，正在寻找其他候选':
      turn.result==='stale'?'页面已变化，重新观察':turn.result==='denied'?'无法确认目标，重新观察':
      turn.result==='reconsider_variant'?'当前款式与硬性要求冲突，正在查看其他款式':
      turn.result==='reconsider_product'?'当前款式不符合硬性要求，准备返回列表查看其他商品':
      turn.result==='repeat_conflict'?'又遇到已排除的款式，正在寻找其他选择':
      turn.result==='held_loading'?'等待页面加载':turn.result==='not_grounded'?'款式和参数尚未对应，重新查看画面':progress[turn.action];
  return '第 '+turn.step+' 步 · '+reason;
}
function show(out) {
  const e=out?.evidence;
  const excerpt=gridMarker(e);
  if (out?.status==='candidate' && productTarget('JD',e?.link) &&
      (excerpt?gridEvidence(e):!['商品详情','规格参数'].includes(e.heading)) &&
      [e.product,e.variant,e.heading].every(s=>typeof s==='string' && s.length>0 && s.length<=180) &&
      Array.isArray(e.quotes) && e.quotes.length>0 && e.quotes.length<=32 &&
      e.quotes.every(s=>typeof s==='string' && s.length>0 && s.length<=180))
    return {status:'candidate',product:e.product,variant:e.variant,heading:e.heading,quotes:e.quotes,
      ...(excerpt?{excerpt:true,single:'grid',item_number:e.item_number}:{})};
  const message=out?.status==='waiting_user'?'暂时无法核实款式。窗口已保留，本次没有更新清单。':
    out?.status==='stale_scope'?'工程或接口已变更。已丢弃旧结果，请重新打开采购单。':
    out?.reason==='QuotaUnavailable'?'本轮模型额度不足，窗口已保留。':
    out?.reason==='TimeoutError'?'等待超时，已保留窗口。请核对专用浏览器是否已启用扩展。':
    out?.status==='incomplete'?'没有取得可对应款式的参数，清单未变。':
    '本次试查结束，未取得可用原文。请检查专用浏览器、扩展与本机模型配置。';
  return {status:'incomplete',message};
}

function retainedResult(out,view,item) {
  const stale=()=>show({status:'stale_scope'});
  const row=view.excerpt?item?.visual_excerpt:item?.visual_review;
  if (!row || typeof out.version!=='string' || !/^[0-9a-f]{64}$/.test(out.version) ||
      row.version!==out.version || row.link!==out.evidence.link || row.product!==view.product ||
      row.variant!==view.variant || row.heading!==view.heading || JSON.stringify(row.quotes)!==JSON.stringify(view.quotes))
    return stale();
  if (view.excerpt) {
    if (!currentExcerpt(item,Date.now()) || row.item_number!==view.item_number) return stale();
    return {...view,retained:true,version:row.version,link:row.link,
      observed_at:row.observed_at,expires_at:row.expires_at};
  }
  return currentCandidate(item)?row:stale();
}

// No merchant text, raw frames, coordinates, local paths or model output
// enters this short-lived history. A click and a retained receipt are distinct.
function traceLine(event,row) {
  if (!event || !Number.isSafeInteger(row) || row<1 || row>100000) return '';
  const prefix='第 '+row+' 行 · ';
  if (event.batch_row===row) return prefix+'开始本行检索。';
  if (event.excerpt_continued===true) return prefix+'扩展 · 正在继续查看同一物料。';
  if (event.batch_saved===row || /^[0-9a-f]{64}$/.test(typeof event.visual_version==='string'?event.visual_version:'')) {
    return prefix+(event.excerpt===true?'已保存参数摘录，仍待选型。':'已保存候选原文，仍须核对适配性。');
  }
  const t=event.turn;
  if (t) {
    if (!Number.isSafeInteger(t.step) || t.step<1 || t.step>1000 ||
        typeof t.action!=='string' || !Object.hasOwn(progress,t.action)) return '';
    const results={applied:'已执行',stale:'页面已变化',unchanged:'页面未变化',denied:'已拦截',
      interrupted:'已中断',handoff:'已暂停',not_grounded:'原文未能对应',held_loading:'等待页面加载',
      item_unavailable:'扩展已跳过下架商品',detail_not_loaded:'扩展已跳过空白详情',
      repeat_unavailable:'已拦截重复点击',different_identity:'型号不符',reconsider_variant:'本款规格不符',
      reconsider_product:'更换候选',repeat_conflict:'已排除该款',stopped:'已结束'};
    const result=typeof t.result==='string' && Object.hasOwn(results,t.result)?results[t.result]:'未确认执行';
    const v=t.vision;
    const known=typeof v?.model==='string' && v.model.length<=48 &&
      /^gpt-[a-z0-9]+(?:[.-][a-z0-9]+){0,6}$/.test(v.model) &&
      ['none','minimal','low','medium','high','xhigh','max','ultra'].includes(v.effort);
    const who=known?'模型看图 '+v.model+' ('+v.effort+')':'决策来源未确认';
    const duration=Number.isFinite(t.seconds) && t.seconds>=0 && t.seconds<=3600 ? ' · '+t.seconds.toFixed(1)+' 秒':'';
    return prefix+'第 '+t.step+' 步 · '+who+' · '+progress[t.action]+' · '+result+duration;
  }
  if (typeof event.hold==='string' && Object.hasOwn(holds,event.hold)) return prefix+'扩展 · '+holds[event.hold];
  if (['loading','layout','item_unavailable_return','detail_wait','detail_not_loaded_return','poll_gap','poll_restored'].includes(event.waiting))
    return prefix+'扩展 · '+describe({waiting:event.waiting});
  if (['online','local','retry'].includes(event.catalog)) return prefix+'资料核对 · '+describe({catalog:event.catalog});
  return '';
}

// A row may have two independent saves. Keep the first pointer until a
// stronger receipt is delivered. The workbench rereads either one from disk.
function singleReview(retain) {
  let outcome,delivered,retained,version,excerpt;
  return {
    accept(event) {
      if (event.outcome) {
        outcome=event.outcome;
        delivered=retained=version=undefined;
      }
      if (event.extension==='delivered') delivered=event.frame_sha256;
      if (event.extension==='retained') retained=event.frame_sha256;
      if (typeof event.visual_version==='string' && /^[0-9a-f]{64}$/.test(event.visual_version)) {
        version=event.visual_version;
        if (retain && event.excerpt===true && show(outcome).excerpt && outcome.frame_sha256)
          excerpt={...outcome,retained:true,version};
      }
    },
    result() {
      if (outcome?.status==='stale_scope') return outcome;
      const complete=outcome?.status==='candidate' && delivered && delivered===outcome.frame_sha256;
      if (retain && complete && retained===delivered && version)
        return {...outcome,retained:true,version};
      if (excerpt) return excerpt;
      if (outcome?.status==='candidate' && !complete) return {status:'stale_scope'};
      return outcome;
    }
  };
}

// This child has its own short-lived loopback server. stdout is filtered
// immediately so neither an access key nor untrusted browser text is logged.
function launch({folder,revision,id,part,index,indices,signal,update,checkpoint,record,retain=false,continuous=false}) {
  return new Promise((resolve,reject)=>{
    signal.throwIfAborted();
    const minutes=continuousMinutes(indices?.length);
    if (typeof continuous!=='boolean' || (continuous && (!retain || !minutes || !Array.isArray(indices))))
      throw new Error('连续选型需要本次授权的多行清单');
    // Pairing is bounded separately. Only the local session can authorize
    // an action. Allow the child to finish projecting a confirmed receipt.
    const timeout=continuous?(20+minutes)*60000+10000:1210000;
    const python=process.env.ZHIZAO_PYTHON || path.join(process.env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
    const child=spawn(python,['-B','-X','utf8',path.join(__dirname,'visual-review.py'),'--extension',
      '--site','JD','--project',folder,'--revision',String(revision),'--sheet',id,
      ...(indices?['--batch',JSON.stringify(indices)]:part?['--part',part]:['--row-index',String(index)]),
      ...(retain?['--retain']:[]),...(continuous?['--continuous']:[])],
      {cwd:repo,windowsHide:true,shell:false,stdio:['ignore','pipe','ignore'],signal,timeout});
    const single=singleReview(retain);
    let batchResult,prefix='',row=indices?null:index+1;
    const lines=createInterface({input:child.stdout});
    lines.on('line',line=>{
      if (line.length>24000) return;
      try {
        const event=JSON.parse(line),status=describe(event);
        if (indices && event.batch_result) batchResult=event.batch_result;
        if (indices && event.batch_catalog===true) update('正在核对已保存候选的厂家资料。');
        if (indices && Number.isInteger(event.batch_empty) && indices.includes(event.batch_empty-1))
          update('第 '+event.batch_empty+' 行未搜到商品，'+(event.terminal===true?'正在核对本批记录。':'继续查看下一行。'));
        if (indices && Number.isInteger(event.position) && Number.isInteger(event.count) &&
            event.position>=1 && event.position<=event.count && event.count<=indices.length &&
            indices.includes((event.batch_row??event.batch_saved)-1)){
          row=event.batch_row??event.batch_saved;
          prefix='第 '+event.position+'/'+event.count+' 项 · 清单第 '+row+' 行 · ';
          update(prefix+(event.batch_saved?(event.excerpt===true?'仅摘录商家参数，仍待选型':'已保存候选原文'):'准备检索'));
          if (Number.isSafeInteger(event.batch_saved) && indices.includes(event.batch_saved-1) &&
              typeof event.version==='string' && /^[a-f0-9]{64}$/.test(event.version))
            checkpoint?.(event.batch_saved-1,event.version);
        }
        const entry=traceLine(event,row);
        if (entry) record?.(entry);
        if (status) update(prefix+status);
        if (!indices) single.accept(event);
      } catch {}
    });
    child.once('error',reject);
    child.once('close',code=>{
      // A late candidate may still be in the model's output queue after
      // cancellation, project edits, an expired session or a lost response.
      if (code!==0 || signal.aborted) return resolve(null);
      if (indices) return resolve(batchResult);
      resolve(single.result());
    });
  });
}
module.exports={available,onlineRows,prefersVisual,batchRows,summarizeBatch,show,retainedResult,launch,describe,continuousMinutes,singleReview,traceLine};
