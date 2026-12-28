// Local M1 browser client. All project writes go through the DSH engineering entry.
'use strict';
const http = require('node:http');
const fs = require('node:fs/promises');
const path = require('node:path');
const { createHash, randomUUID } = require('node:crypto');
const { spawn } = require('node:child_process');
const { isDeepStrictEqual } = require('node:util');
const { marketTarget, purchaseTarget, openMarket } = require('./market-open.cjs');
const visualReview = require('./visual-workbench.cjs');
const desktopReview = require('./desktop-workbench.cjs');

const repo = path.resolve(__dirname, '..');
const actions = new Set(['library', 'bind', 'measure', 'detach', 'ask', 'trial_record', 'calibrate', 'fit_preview', 'status', 'verify', 'pause', 'resume', 'cancel',
  'market_assist', 'purchase_open', 'purchase_visual', 'purchase_visual_batch', 'purchase_visual_online', 'purchase_resume', 'purchase_study', 'purchase_switch', 'purchase_pause', 'purchase_cancel',
  'purchase_desktop','purchase_desktop_control','purchase_desktop_open','purchase_desktop_batch','purchase_desktop_review','purchase_desktop_online']);
const reserved = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])$/i;
const slugOK = name => typeof name === 'string' && /^[a-z0-9][a-z0-9_-]{0,47}$/.test(name) && !reserved.test(name);
const sha = data => createHash('sha256').update(data).digest('hex');
function reject(status, message) { throw Object.assign(new Error(message), { status }); }

// The same published assembly can reorder its bill. Compare requirements,
// not row positions. Unchanged misses stay visible for another channel;
// publishing a design alone is not a reason to resubmit the same search.
function desktopChanges(before,oldSheet,platform,after,sheet,pending){
  function fingerprint(record,view,i){
    const raw=record.purchase.items[i], row=view.items[i];
    return sha(JSON.stringify([raw.part,raw.name,raw.quantity,raw.detail,raw.specs,row.next_query??row.query,
      row.criteria,row.reservation_mm,row.panel_cutout_mm,row.panel_barrel_mm,row.drive_target,row.mounting_note,
      row.seat_note,row.processing_note,row.filament_notes,row.detail]));
  }
  // An earlier batch or a single-item check can have covered the same bill.
  // Include every previously eligible row, not only the last worker's queue.
  const searched=new Set(desktopReview.options(before,oldSheet).flatMap((sites,i)=>
    sites.includes(platform)?[fingerprint(before,oldSheet,i)]:[]));
  return pending.filter(i=>sheet.items[i].desktop_design ||
    !searched.has(fingerprint(after,sheet,i)));
}

// Refuse junctions, symlinks, alternate data streams and paths outside the project.
async function cleanPath(base, name, missingOK = false) {
  let current = base;
  const segments = name.split('/');
  for (const segment of segments) {
    if (!/^[a-zA-Z0-9_\u4e00-\u9fff.-]+$/.test(segment) || /\.$/.test(segment) ||
        reserved.test(segment.split('.')[0])) reject(403, '无效的工程路径。');
    current = path.join(current, segment);
    const stat = await fs.lstat(current).catch(err => {
      if (missingOK && err.code === 'ENOENT') return null;
      throw err;
    });
    if (stat && (stat.isSymbolicLink() || (stat.isFile() && stat.nlink !== 1))) reject(403, '不允许链接路径。');
  }
  return current;
}

// Use a separate process for each command, so pause/cancel never queue behind ask.
function dsh(argv) {
  return new Promise((resolve, fail) => {
    const child = spawn(process.execPath, [path.join(__dirname, 'dsh-run.cjs'), '--', ...argv],
      { cwd: repo, shell: false, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', err = '';
    child.stdout.setEncoding('utf8').on('data', text => { out += text; });
    child.stderr.setEncoding('utf8').on('data', text => { err = (err + text).slice(-3000); });
    child.once('error', fail);
    child.once('close', code => {
      try {
        const value = JSON.parse(out);
        if (value && typeof value.status === 'string') return resolve(value);
      } catch {}
      console.error('M1 / DSH', code, err);
      fail(new Error('DSH 未返回工程状态。请检查本机运行环境并刷新项目。'));
    });
  });
}

async function readState(folder, required = false) {
  const file = await cleanPath(folder, '.m1/state.json', !required);
  try { return JSON.parse(await fs.readFile(file, 'utf8')); }
  catch (err) { if (err.code === 'ENOENT' && !required) return null; throw err; }
}

// The CLI and the desktop share the same on-disk procurement job. A dead
// worker must let clients return to the engine status view and resume.
function activeProcurement(job) {
  if (job?.status!=='running' || !Number.isSafeInteger(job.pid) || job.pid<1) return false;
  try { process.kill(job.pid,0); return true; }
  catch (error) { return error.code==='EPERM'; }
}

function preview(res, data) {
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  res.setHeader('Content-Security-Policy', "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'");
  res.end(data);
}

async function candidatePreview(folder, search, verified, res) {
  const id = search.get('id');
  if (!verified || !/^[0-9a-f]{32}$/.test(id) || verified.id !== id ||
      search.get('r') !== String(verified.revision) || search.has('download') || search.has('name'))
    reject(404, '未找到可预览的草稿。');
  const {revision, work} = await readState(folder, true);
  if (revision !== verified.revision || work?.revision !== revision || (work?.ready || work?.reference)?.id !== id ||
      !['waiting','blocked','paused'].includes(work.status))
    reject(409, '草稿已变更，请刷新项目。');
  const pins = await cleanPath(folder, '.m1/bindings.json', true);
  const bindings = await fs.readFile(pins,'utf8').catch(err => {
    if (err.code === 'ENOENT') return '{}';
    throw err;
  });
  if (!isDeepStrictEqual(JSON.parse(bindings), work.built_pins || {}))
    reject(409, '工作接口已变更，草稿需要重新检查。');
  const file = await cleanPath(folder, '.m1/staging/' + id + '/preview.html');
  const data = await fs.readFile(file);
  if (sha(data) !== verified.digest) reject(409, '草稿预览与检查记录不一致，请刷新项目。');
  preview(res, data);
}

async function artifact(folder, search, res) {
  const rev = Number(search.get('r'));
  const name = search.get('name') || '';
  // Trial archives require a fresh engine review even for an authenticated release.
  if (name.toLowerCase()==='trial.zip') reject(404, '请从当前版本的试制包入口下载。');
  const state = await readState(folder, true);
  const release = state.history.find(h => h.revision === rev);
  if (!release || !Number.isSafeInteger(rev) || rev < 1 || !release.path.startsWith('deliveries/'))
    reject(404, '未找到该交付版本。');
  const dir = await cleanPath(folder, release.path);
  const raw = await fs.readFile(await cleanPath(dir, 'manifest.json'));
  if (sha(raw) !== release.sha256) reject(409, '发布清单与版本记录不一致，请复核该版本。');
  const manifest = JSON.parse(raw);
  if (manifest.revision !== rev || (name !== 'manifest.json' && !Object.hasOwn(manifest.hashes, name)))
    reject(404, '文件不属于该交付版本。');
  const data = name === 'manifest.json' ? raw : await fs.readFile(await cleanPath(dir, name));
  if (name !== 'manifest.json' && sha(data) !== manifest.hashes[name])
    reject(409, '文件与已发布记录不一致，已停止读取。');
  if (name === 'preview.html' && !search.has('download')) return preview(res, data);
  if (/^appearance\/[a-zA-Z0-9_-]+\.png$/.test(name) && !search.has('download')) {
    res.setHeader('Content-Type', 'image/png');
    res.setHeader('X-Content-Type-Options','nosniff');
    return res.end(data);
  }
  res.setHeader('Content-Type', 'application/octet-stream');
  res.setHeader('Content-Disposition', "attachment; filename*=UTF-8''" + encodeURIComponent(path.basename(name)));
  res.end(data);
}

async function purchaseCheck(folder,search,res,status,busy) {
  const slug=search.get('p'), r=search.get('r'), rev=Number(r), id=search.get('id'), v=search.get('v');
  if ([...search].length!==4 || !slugOK(slug) || !/^(0|[1-9][0-9]*)$/.test(r) ||
      !Number.isSafeInteger(rev) || !/^[a-f0-9]{32}$/.test(id) || !/^[a-f0-9]{64}$/.test(v))
    reject(400,'请从当前清单打开采购核对单。');
  const changed=()=>reject(409,'清单、试制版本或选型依据已变化，请刷新后重试。');
  const before=await readState(folder,true);
  if (busy() || before.revision!==rev || before.work?.status==='running' || activeProcurement(before.purchase_job))
    changed();
  const verify=result=>{
    const data=result.purchase_check;
    if (result.project!==slug || result.revision!==rev || result.purchase?.id!==id ||
        result.purchase.revision!==rev || result.busy || result.work?.status==='running' ||
        result.procurement?.status==='running' || ['running','error','changed'].includes(result.status) ||
        data?.version!==v || data.project!==slug || data.revision!==rev || data.sheet!==id ||
        !['release','order','candidate'].includes(data.scope) ||
        !Array.isArray(data.rows) || !data.rows.length || data.rows.length!==result.purchase.items?.length ||
        (data.expires_at!=='' && !(Date.parse(data.expires_at)>Date.now()))) changed();
    if (data.scope==='candidate') {
      const draft=result.work?.candidate;
      if (!/^[a-f0-9]{32}$/.test(data.candidate) || before.work?.ready?.id!==data.candidate ||
          draft?.id!==data.candidate || draft.revision!==rev+1 || draft.previous!==false ||
          !draft.trial?.available) changed();
    } else if (data.candidate!=='' || (data.scope==='release' &&
        (!rev || !result.trial?.available || result.trial.revision!==rev || !before.active || before.active!==result.active))) changed();
    return data;
  };
  const data=verify(await status());
  const html=require('./purchase-sheet.cjs').render({...data,generated_at:new Date().toISOString()});
  // Visual receipts can change independently of the state file and purchase ID.
  const current=verify(await status());
  if (JSON.stringify(current)!==JSON.stringify(data) ||
      JSON.stringify(await readState(folder,true))!==JSON.stringify(before) || busy() ||
      (data.expires_at && !(Date.parse(data.expires_at)>Date.now()))) changed();
  const revision=String(rev+Number(data.scope==='candidate')).padStart(3,'0');
  res.setHeader('Content-Type','text/html; charset=utf-8');
  res.setHeader('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
  res.setHeader('Content-Disposition','attachment; filename="'+slug+'-r'+revision+'-'+data.scope+'-purchase-'+v.slice(0,12)+'.html"');
  res.end(html);
}

async function trialArchive(folder,search,res,status) {
  const slug=search.get('p'), id=search.get('id'), r=search.get('r'), rev=Number(r);
  if (![...search.keys()].every(k=>['p','r','id'].includes(k) && search.getAll(k).length===1) ||
      !slugOK(slug) || !/^(?:0|[1-9][0-9]*)$/.test(r) || !Number.isSafeInteger(rev) ||
      (id!==null ? !/^[a-f0-9]{32}$/.test(id) : rev===0))
    reject(400,'请从本版工作台重新打开试制包。');
  const before=await readState(folder,true);
  if (before.revision!==rev || before.work?.status==='running' || activeProcurement(before.purchase_job))
    reject(409,'当前版本或运行状态已变化，请刷新后重试。');
  // The engine checks the complete staged footprint, interfaces, facts, latest
  // design and sourcing context. A cached preview digest authorizes no download.
  const verified=await status();
  if (verified.project!==slug || verified.revision!==rev || verified.busy ||
      ['running','error','changed'].includes(verified.status))
    reject(409,'未能复核当前版本，暂不能下载。');
  let trial,dir,sourceDigest;
  if (id!==null) {
    const candidate=verified.work?.candidate, work=before.work;
    if (!['waiting','blocked','paused'].includes(work?.status) || work.revision!==rev || work.ready?.id!==id ||
        candidate?.id!==id || candidate.previous!==false || !/^[a-f0-9]{64}$/.test(work.ready.digest))
      reject(409,'仅能下载当前已检查的试制候选。');
    trial=candidate.trial;
    dir=await cleanPath(folder,'.m1/staging/'+id);
  } else {
    const release=before.history?.[rev-1];
    if (release?.revision!==rev || release.path!==before.active || release.path!==verified.active ||
        !new RegExp('^deliveries/r'+String(rev).padStart(3,'0')+'-m1-[a-f0-9]{32}$').test(release.path))
      reject(409,'请从当前已发布版本下载。');
    dir=await cleanPath(folder,release.path);
    const raw=await fs.readFile(await cleanPath(dir,'manifest.json'));
    if (sha(raw)!==release.sha256) reject(409,'发布记录已变更，请重新核对。');
    const manifest=JSON.parse(raw);
    if (manifest.revision!==rev || !Object.hasOwn(manifest.hashes,'trial.zip'))
      reject(404,'该版本没有试制包。');
    sourceDigest=manifest.hashes['trial.zip'];
    trial=verified.trial;
  }
  if (trial?.available!==true || trial.filename!=='trial.zip' || trial.revision!==rev+Number(id!==null) ||
      trial.base!==trial.revision-1 || !/^[a-f0-9]{64}$/.test(trial.sha256) ||
      !Number.isSafeInteger(trial.size) || trial.size<22 || trial.size>256*1024*1024 ||
      (id===null && trial.sha256!==sourceDigest))
    reject(409,'数字工作或记录尚未齐备，暂不提供试制包。');
  const archive=await cleanPath(dir,'trial.zip');
  if ((await fs.stat(archive)).size!==trial.size) reject(409,'试制包大小与检查记录不一致。');
  const bytes=await fs.readFile(archive);
  if (bytes.length!==trial.size || sha(bytes)!==trial.sha256 || bytes.readUInt32LE(0)!==0x04034b50)
    reject(409,'试制包与检查记录不一致。');
  if (id!==null) {
    const pins=await cleanPath(folder,'.m1/bindings.json',true);
    const bindings=await fs.readFile(pins,'utf8').catch(err=>{
      if (err.code==='ENOENT') return '{}';
      throw err;
    });
    if (!isDeepStrictEqual(JSON.parse(bindings),before.work.built_pins||{}))
      reject(409,'工作接口已变更，需重新检查。');
  }
  if (!isDeepStrictEqual(before,await readState(folder,true)))
    reject(409,'下载期间项目发生变化，请刷新后重试。');
  const kind=id!==null?'candidate-'+id.slice(0,8):'release';
  const name=slug+'-r'+String(trial.revision).padStart(3,'0')+'-'+kind+'-trial.zip';
  res.setHeader('Content-Type','application/zip');
  res.setHeader('Content-Disposition','attachment; filename="'+name+'"');
  res.setHeader('Content-Length',String(bytes.length));
  res.end(bytes);
}

async function createWorkbench({ root = repo, invoke = dsh, project = 'trial', launchMarket = openMarket,
                                 projectsDir = '.runs/m1', launchVisual=visualReview.launch, launchDesktop=desktopReview.launch,
                                 planDesktop=desktopReview.designPlan } = {}) {
  // A separate workbench can point at a test project tree without relabelling
  // a signed release or mixing it into the main library. This is startup-only.
  const segments=typeof projectsDir==='string'?projectsDir.split('/'):[];
  if (segments.length<2 || segments.length>5 || segments[0]!=='.runs' || !segments.slice(1).every(slugOK))
    throw new Error('项目目录需位于 .runs 下，且每层为有效项目代号。');
  await cleanPath(root,projectsDir,true);
  const relativeProject=slug=>projectsDir+'/'+slug;
  if (!slugOK(project)) throw new Error('项目名应为 1–48 位小写英文、数字、横线或下划线，以字母或数字开头。');
  const token = randomUUID();
  const running = new Map();
  let visualJob;
  const desktop=desktopReview.records({cleanPath,reject,launchDesktop});
  const designReviews=new Map();
  function currentReview(project,view){
    const value=designReviews.get(project);
    if(value && ((value.revision===view?.revision && value.id===view?.purchase?.id) ||
        (value.result_revision===view?.revision && value.result_revision>value.revision)))return value;
  }
  // Keep the original purchase request alive while an independent design
  // request is in flight. Each request releases only its own reservation.
  const drafting = new Set();
  const occupied = project => running.has(project) || drafting.has(project);
  async function requireIdle(project, folder) {
    const state = await readState(folder);
    if (occupied(project) || activeProcurement(state?.purchase_job) || activeProcurement(state?.work))
      reject(409,'项目已有执行中的任务。');
  }
  // Only the engine validates a complete staged build. Never trust a digest from the URL.
  const candidates = new Map();

  async function openDedicated(target) {
    try { await launchMarket(target); }
    catch { reject(503, '无法打开专用浏览器，请检查所选浏览器与采购专用配置。'); }
    return {status:'opened'};
  }

  async function api(payload, response) {
    const { action, project, message, revision, id } = payload;
    if (action === 'projects') {
      const dir = await cleanPath(root, projectsDir, true);
      const entries = await fs.readdir(dir, { withFileTypes: true }).catch(err => {
        if (err.code === 'ENOENT') return [];
        throw err;
      });
      return { projects: entries.filter(e => e.isDirectory() && slugOK(e.name)).map(e => e.name).sort() };
    }
    if (!slugOK(project) || !actions.has(action)) reject(400, '项目名或操作无效。');
    const relative = relativeProject(project);
    const folder = await cleanPath(root, relative, true);
    await cleanPath(folder, '.m1/state.json', true);
    await cleanPath(folder, 'deliveries', true);
    if (action==='purchase_desktop_control') return desktop.control(folder,payload);
    if (['purchase_desktop','purchase_desktop_open','purchase_desktop_batch','purchase_desktop_review'].includes(action)) {
      // Legacy requests never asked to access an existing personal browser.
      const {item,platform,browser='dedicated',run_id,batch_id,review_design,items:subset}=payload, open=action==='purchase_desktop_open';
      const batch=action==='purchase_desktop_batch',manual=action==='purchase_desktop_review';
      const allowed=['project','action','revision','id',...(manual||open?[]:['browser']),...(manual?[]:batch?['platform','batch_id','review_design','items']:
          ['item','platform',...(open?['run_id','review_index']:[])])];
      if (Object.keys(payload).some(k=>!allowed.includes(k)) || !desktopReview.browsers.includes(browser) ||
            open && (typeof run_id!=='string' || !/^[a-f0-9]{32}$/.test(run_id) ||
              payload.review_index!==undefined && (!Number.isSafeInteger(payload.review_index) ||
                payload.review_index<0 || payload.review_index>=desktopReview.maxReviewed)) ||
          batch && (batch_id!==undefined && (typeof batch_id!=='string' || !/^[a-f0-9]{32}$/.test(batch_id)) ||
            subset!==undefined && (batch_id!==undefined || !Array.isArray(subset) || !subset.length || subset.length>64 ||
              subset.some((n,i)=>!Number.isSafeInteger(n) || n<0 || i>0 && n<=subset[i-1])) ||
            review_design!==undefined && typeof review_design!=='boolean') ||
          !Number.isSafeInteger(revision) || revision<0 || typeof id!=='string' || !/^[a-f0-9]{32}$/.test(id) ||
          !manual && ((!batch && (!Number.isSafeInteger(item) || item<0)) || !['JD','Taobao'].includes(platform)))
        reject(400,'请从本版采购单选择一项物料和平台。');
      const view=await invoke(['--project',relative,'m1','status']);
      const saved=await readState(folder,true),sheet=view?.purchase;
      if(view?.project!==project || view.revision!==revision || sheet?.id!==id ||
          ['error','changed'].includes(view.status) || saved.revision!==revision || sheet?.revision!==revision ||
          !manual && !batch && !desktopReview.options(saved,sheet)[item]?.includes(platform))
        reject(409,'当前清单、零件或渠道已变化，请重新选择。');
      if(!batch && !manual)await desktop.guardPlatform(folder,project,[platform],{single:!open});
      if(visualJob || desktop.busy() || occupied(project) || view.busy || view.status==='running' ||
          view.work?.status==='running' || view.procurement?.status==='running' ||
          saved.work?.status==='running' || saved.purchase_job?.status==='running' || response.destroyed)
        reject(409,'工作台或采购窗口正忙，请先结束当前任务。');
      if(open){
          const history=(await desktop.history(folder,project,saved,sheet))[item];
          const review=payload.review_index!==undefined;
          const row=review?history?.latest:history?.candidate;
          const url=review?row?.reviewed?.[payload.review_index]?.url:row?.url;
          if(row?.run_id!==run_id || row.platform!==platform || !url || review && history?.observation ||
              desktop.busy() || occupied(project))
          reject(409,'找不到对应的商品记录，请刷新采购清单。');
          return openDedicated(url);
      }
      // Each pass pins its own authoritative sheet. A completed pass cannot
      // release the project's reservation after its successor has started.
      const origin={origin_revision:revision,origin_id:id},attempted=new Set();
      let owner;
      async function runPass({revision,id,saved,sheet,subset,batch_id,review_design,round=1,affected}){
        const lease=owner=Symbol('desktop');
        const release=()=>{if(lease===owner)running.delete(project);};
        let plan,priorSelected;
        const check=async (final,index=item)=>{
          if(final){
            const fresh=await invoke(['--project',relative,'m1','status']);
            if(fresh.project!==project || fresh.revision!==revision || fresh.purchase?.id!==id ||
                ['error','changed','running'].includes(fresh.status) || fresh.busy || fresh.work?.status==='running' ||
                fresh.procurement?.status==='running' || (batch || manual ?
                  desktopReview.batchBinding(saved,fresh.purchase)!==desktopReview.batchBinding(saved,sheet) ||
                  !isDeepStrictEqual(desktopReview.options(saved,fresh.purchase),desktopReview.options(saved,sheet)) :
                  desktopReview.bindKey(saved,fresh.purchase,index)!==desktopReview.bindKey(saved,sheet,index)))return false;
          }
          const now=await readState(folder,true);
          return now._generation===saved._generation && now.revision===revision && now.active===saved.active &&
            isDeepStrictEqual(now.purchase,saved.purchase) && (!response.destroyed || final || round>1);
        };
        const review=async (selected,homeReady)=>{
          const order=plan;
          const report={revision,id,...origin,round,status:'checking',message:'正在核对本版候选、设计状态和需要复查的零件。'};
          designReviews.set(project,report);
          running.set(project,'desktop_design');
          try{
            const plan=await planDesktop({folder,revision,id,batch_id:order?.batch_id});
            if(plan?.status!=='ready' || !/^[a-f0-9]{64}$/.test(plan.plan_id) ||
                !Array.isArray(plan.items) || !plan.items.length ||
                !plan.items.every(i=>Number.isSafeInteger(i) && i>=0 && i<sheet.items.length) ||
                selected && !plan.items.every(i=>selected.includes(i))){
              Object.assign(report,{status:'hold',message:plan?.status==='hold' && typeof plan.message==='string'?
                plan.message.slice(0,500):'本次没有可用于调整设计的新候选，保留现有设计。'});
              return;
            }
            if(plan.batch_id!==undefined){
              const history=await desktop.history(folder,project,saved,sheet);
              if(!order || plan.batch_id!==order.batch_id || !Array.isArray(plan.batch_runs) ||
                  plan.batch_runs.length!==plan.items.length || !plan.items.every(i=>plan.batch_runs.some(r=>
                    r?.item===i && r.platform===platform && r.run_id===history[i]?.latest?.run_id &&
                    history[i]?.latest?.can_review)))
                return Object.assign(report,{status:'hold',message:'本批次的选型记录已变化，未调整设计。'});
            }
            if(attempted.has(plan.plan_id))return Object.assign(report,{status:'hold',message:'这一组选型依据已经复核，未重复改版。'});
            if(!await check(true))return Object.assign(report,{status:'stale',message:'项目或清单已变化，没有启动设计复核。'});
            attempted.add(plan.plan_id);
            const trialItems=Array.isArray(plan.option_items)?
              [...new Set(plan.option_items.filter(i=>plan.items.includes(i)))]:[];
            const trialNote=trialItems.length?' 其中 '+trialItems.length+' 项只按页面所选规格试排，未确认实物或可购性。':'';
            Object.assign(report,{status:'running',items:plan.items,message:'正在按选型复核设计、调整布局并重新检查。'+trialNote});
            const requestId='desktop-'+plan.plan_id+(plan.batch_id?'-'+plan.batch_id:'');
            const result=await invoke(['--project',relative,'--revision',String(revision),'--request-id',requestId,
              'm1','ask','--','按本版桌面选型结果复核设计并调整布局，保留用户硬性要求和已确认的设计，重新检查后交付。只用已取得的资料，不重复检索。']);
            const published=result.project===project && result.revision===revision+1 &&
              (result.status==='published' || result.receipt?.status==='published');
            Object.assign(report,{status:published?'published':result.status==='error'?'error':'hold',
              result_revision:published?result.revision:revision,
              message:published?'设计已复核，已发布第 '+result.revision+' 版。请返回工作台查看更新和待验证项。'+trialNote:
                '本次未发布新版。'+(typeof result.message==='string'?result.message.slice(0,500):'请返回工作台查看复核进度。')});
            if(!published)return;
            // The model's answer is not permission to open a URL, start a new
            // browser or inherit the previous revision's item numbers.
            const next=await invoke(['--project',relative,'m1','status']);
            const record=await readState(folder,true),newSheet=next?.purchase;
            if(next?.project!==project || next.revision!==result.revision || record.revision!==next.revision ||
                newSheet?.revision!==next.revision || !/^[a-f0-9]{32}$/.test(newSheet.id) || newSheet.id===id ||
                ['error','changed','running'].includes(next.status) || next.busy || next.work?.status==='running' ||
                next.procurement?.status==='running' || record.work?.status==='running' || record.purchase_job?.status==='running'){
              report.message+=' 新采购单尚未确认，未继续访问商城。';
              return;
            }
            report.result_id=newSheet.id;
            if(!batch || !order?.full_order || !desktopReview.attachedBrowser(browser))return;
            const {batches}=await desktop.overview(folder,project,record,newSheet);
            const remaining=batches[platform];
            if(!remaining || remaining.resume || remaining.blocked || remaining.probe){
              report.message+=' 本平台暂不适合自动续查，请核对新版采购单。';
              return;
            }
            const changes=desktopChanges(saved,sheet,platform,record,newSheet,remaining.pending);
            if(!changes.length){
              report.message+=remaining.unresolved?' 本轮没有新的待查项，仍有物料需比选。':' 新版没有仍需选型的物料。';
              return;
            }
            if(!homeReady || visualJob || desktop.busy() || lease!==owner){
              report.message+=' 新版有 '+changes.length+' 项可查，尚未确认原商城首页，未自动启动。';
              return;
            }
            if(round>=2){
              report.message+=' 本次已复核两轮，请查看新版清单后再继续。';
              return;
            }
            report.message='已发布第 '+next.revision+' 版，沿用已复核的选型，正在补查 '+changes.length+' 项。';
            await runPass({revision:next.revision,id:newSheet.id,saved:record,sheet:newSheet,
              round:round+1,review_design:true,affected:changes});
          }catch{
            if(report.status==='published')report.message='已发布第 '+report.result_revision+' 版，自动续查未启动。请在新版清单查看待查物料。';
            else Object.assign(report,{status:'error',message:'设计复核未返回可确认的结果。请返回工作台查看工程状态和已保存的选型记录。'});
          }
        };
        running.set(project,action);
        try {
          if(manual){
            void review().finally(release);
            return {status:'started',desktop_review:designReviews.get(project)};
          }
          if(batch){
            const {batches,history}=await desktop.overview(folder,project,saved,sheet);
            const current=batches[platform];
            if(current?.blocked)reject(409,current.retry_after?'该平台仍在等待期，请稍后再查或选择另一个允许的平台。':
              '平台提示账号异常。请先本人核实，再按单件选型确认恢复。');
            if(!current?.pending.length || current.resume!==batch_id)
              reject(409,'本轮没有待查物料或续查记录已变化，请刷新清单。');
            if(desktopReview.attachedBrowser(current.browser) && payload.browser===undefined)
              reject(409,'上一轮使用了已打开的浏览器，请明确选择续查窗口。');
            const scope=subset||affected;
            if(scope && scope.some(i=>!current.pending.includes(i)))
              reject(409,'选中范围内有物料不属于本版待查清单，请刷新后重选。');
            const items=scope || [...current.completed,...current.pending];
            priorSelected=current.completed.filter(i=>{
              const row=history[i]?.latest;
              return row?.can_review && row.platform===platform && (!row.batch || row.batch.batch_id===batch_id);
            });
            plan={items,total:items.length,position:current.completed.length+1,binding:desktopReview.batchBinding(saved,sheet),
              full_order:!subset && (current.full_order??true),probe:current.probe,round,...origin,
              batch_id:batch_id || randomUUID().replaceAll('-',''),review_design:review_design??current.review_design??true};
          }
          if(visualJob || desktop.busy())reject(409,'已有其他任务在使用采购窗口。');
          if(round===1)designReviews.delete(project);
          function onEnd(row){
            const previous=designReviews.get(project);
            if(round>1 && previous?.result_id===id && previous?.status==='published'){
              const complete=row.batch?.status==='complete';
              previous.message='已发布第 '+revision+' 版。'+(complete?
                '新版待查项已逐件查看，请核对各行是否获得推荐。':'新版补查未完成。'+row.message);
            }
          }
          return await desktop.start({folder,project,revision,id,item,platform,browser,saved,sheet,release,check,batch:plan,review,priorSelected,onEnd});
        }catch(error){release();throw error;}
      }
      return runPass({revision,id,saved,sheet,subset,batch_id,review_design});
    }
    if(desktop.busy() && ['purchase_switch','market_assist','purchase_open','purchase_visual','purchase_visual_batch',
        'purchase_visual_online','purchase_desktop_online','purchase_study','purchase_resume'].includes(action))
      reject(409,'桌面选型正在使用采购窗口，请稍后操作。');
    if (action === 'purchase_pause' || action === 'purchase_cancel') {
      const run = payload.run_id;
      if (Object.keys(payload).some(k=>!['action','project','revision','run_id'].includes(k)) ||
          !Number.isSafeInteger(revision) || revision<0 ||
          (run!==undefined && (typeof run!=='string' || !/^[0-9a-f]{32}$/.test(run))))
        reject(400,'需要有效的采购任务和项目版本。');
      return invoke(['--project',relative,'--revision',String(revision),'m1',action,...(run?['--',run]:[])]);
    }
    if (action==='resume' && (await readState(folder))?.work?.fit_preview)
      reject(409,'实测试排不能直接继续。请发送新的设计需求，或取消本次试排。');
    if ((action==='resume' || action==='pause') && payload.run_id!==undefined) {
      const start=action==='resume', run=payload.run_id;
      if (Object.keys(payload).some(k=>!['action','project','revision','run_id'].includes(k) && !(start && k==='id')) ||
          !Number.isSafeInteger(revision) || revision<0 || typeof run!=='string' || !/^[0-9a-f]{32}$/.test(run) ||
          (start && (typeof id!=='string' || !/^[0-9a-f-]{36}$/.test(id))))
        reject(400,'请从当前版本选择独立试排任务。');
      const prior=await readState(folder);
      const work=prior?.work, job=prior?.purchase_job;
      if (prior?.revision!==revision || (start ?
          job?.status!=='running' || job.run_id!==run || work?.status==='running' || drafting.has(project) ||
          (running.has(project) && !running.get(project).startsWith('purchase_')) :
          !work?.parallel_draft || work.status!=='running' || work.run_id!==run))
        reject(409,'任务状态已变化，请刷新后确认当前进度。');
      if (start) drafting.add(project);
      try {
        // Python checks the pinned run again under the project lock. Never
        // fall back to an unrestricted resume or pause after a stale click.
        const result=await invoke(['--project',relative,'--revision',String(revision),
          ...(start?['--request-id',id]:[]),'m1',action,'--',run]);
        if (['busy','stale_order','stale_run'].includes(result.status)) reject(409,result.message);
        const draft=result.work?.candidate;
        if (draft) candidates.set(project,{id:draft.id,revision:result.revision,digest:draft.preview_sha256});
        return {...result,busy:running.has(project) || result.work?.status==='running' || result.procurement?.status==='running'};
      } finally { if (start) drafting.delete(project); }
    }
    if (action==='purchase_visual_online' || action==='purchase_desktop_online') {
      const native=action==='purchase_desktop_online',site=native?payload.platform:'JD';
      const forSite=rows=>rows.flatMap((sites,i)=>sites.includes(site)?[i]:[]);
      if (Object.keys(payload).some(k=>!['action','project','id','revision'].includes(k) && !(native && k==='platform')) ||
          !['Taobao','JD'].includes(site) ||
          !Number.isSafeInteger(revision) || revision<1 || typeof id!=='string' || !/^[a-f0-9]{32}$/.test(id))
        reject(400,'请从已发布的离线采购单选择允许的平台。');
      const view=await invoke(['--project',relative,'m1','status']);
      const saved=await readState(folder,true);
      const rows=native?forSite(desktopReview.offlineOptions(saved,view)):visualReview.onlineRows(saved,view);
      if (!rows.length || view.project!==project || view.revision!==revision || view.purchase.id!==id)
        reject(409,'离线清单或允许的采购渠道已变化，请刷新后重新确认。');
      if (visualJob || desktop.busy() || occupied(project) || activeProcurement(saved.purchase_job) || response.destroyed)
        reject(409,'当前无法准备选型，请检查采购页和运行中的任务。');
      running.set(project,action);
      try {
        // This operation only prepares a working copy. The same page owns
        // the cancellable batch request after checking its new scope.
        const result=await invoke(['--project',relative,'--revision',String(revision),
          '--request-id',randomUUID(),'m1',action,'--',native?id+':'+site:id]);
        if (result.status!=='prepared' || result.replayed || result.project!==project ||
            result.revision!==revision || !/^[a-f0-9]{32}$/.test(result.purchase?.id||'') ||
            result.purchase.id===id)
          reject(409,'未确认新的采购工作单，未启动检索。请刷新项目查看当前清单。');
        const next=await readState(folder,true), origin=next.purchase?.offline_origin;
        const targets=native?forSite(desktopReview.options(next,result.purchase)):visualReview.batchRows(next,result.purchase);
        if (next.active!==saved.active || origin?.sheet!==id || origin?.platform!==site || native && origin?.mode!=='desktop' ||
            origin?.revision!==revision || origin?.batch!==saved.purchase.batch ||
            !origin?.live_batch || origin.live_batch!==next.purchase.batch ||
            !isDeepStrictEqual(next.purchase.platforms,[site]) ||
            !isDeepStrictEqual(rows,targets) || rows.some(i=>{
              const a=view.purchase.items[i],b=result.purchase.items[i];
              return a.name!==b.name || a.quantity!==b.quantity || a.part!==b.part ||
                (a.next_query??a.query)!==(b.next_query??b.query);
            }))
          reject(409,'工作单范围发生变化，已停止，未发起搜索。请在项目中重新核对。');
        return {revision,id:result.purchase.id};
      } finally { running.delete(project); }
    }
    if (action === 'purchase_resume' || action === 'purchase_study' || action === 'purchase_switch') {
      const switching=action==='purchase_switch', study=switching || action==='purchase_study', {item,platform}=payload;
      if (Object.keys(payload).some(k=>!['action','project','id','revision'].includes(k) && !(study && ['item','platform'].includes(k))) ||
          (switching ? !['Taobao','JD'].includes(platform) :
            platform!==undefined && (!['Taobao','JD'].includes(platform) || revision<1 || item!==undefined)) ||
          (item!==undefined && (!Number.isSafeInteger(item) || item<0 || item>99)) ||
          !Number.isSafeInteger(revision) || revision<0 || typeof id!=='string' || !/^[0-9a-f]{32}$/.test(id))
        reject(400,'请从当前项目的采购清单选择有效物料。');
      const sites=platform?[platform]:(await readState(folder))?.purchase?.platforms;
      await desktop.guardPlatform(folder,project,Array.isArray(sites)?sites:['JD','Taobao']);
      await requireIdle(project,folder);
      running.set(project,action);
      try {
        const result = await invoke(['--project',relative,'--revision',String(revision),
          '--request-id',randomUUID(),'m1',action,'--',id+(item===undefined?'':'@'+item)+(platform?':'+platform:'')]);
        if (['stale_order','busy'].includes(result.status)) reject(409,result.message);
        if (result.work?.candidate) candidates.set(project,{id:result.work.candidate.id,
          revision:result.revision,digest:result.work.candidate.preview_sha256});
        return {...result,busy:drafting.has(project) || result.work?.status==='running'};
      } finally { running.delete(project); }
    }
    if (action==='purchase_visual' || action==='purchase_visual_batch') {
      const batch=action==='purchase_visual_batch';
      const {item,retain=batch}=payload;
      const keys=['project','action','revision','id',...(batch?['continuousMinutes']:['item','retain'])];
      const continuous=batch && Object.hasOwn(payload,'continuousMinutes');
      if (Object.keys(payload).some(k=>!keys.includes(k)) ||
          (continuous && (!Number.isSafeInteger(payload.continuousMinutes) || payload.continuousMinutes<=20 ||
                          payload.continuousMinutes>120)) ||
          typeof retain!=='boolean' ||
          !Number.isSafeInteger(revision) || revision<0 || typeof id!=='string' || !/^[0-9a-f]{32}$/.test(id) ||
          (!batch && (!Number.isSafeInteger(item) || item<0))) reject(400,'请从当前采购清单启动选型。');
      const state=await invoke(['--project',relative,'m1','status']);
      const saved=await readState(folder,true);
      const indices=batch?visualReview.batchRows(saved,state.purchase):null;
      if (continuous && payload.continuousMinutes!==visualReview.continuousMinutes(indices.length))
        reject(409,'待查行数或连续选型时长已变化，请重新核对本批物料。');
      if (state.project!==project || state.revision!==revision || state.purchase?.id!==id ||
          (batch?!indices.length:!visualReview.available(saved,state.purchase).includes(item)) || ['error','changed'].includes(state.status))
        reject(409,'已选物料、京东渠道或清单版本已变化，请刷新采购单。');
      await desktop.guardPlatform(folder,project,['JD']);
      if (visualJob || desktop.busy() || occupied(project) || state.busy || state.status==='running' ||
          state.work?.status==='running' || state.procurement?.status==='running' ||
          activeProcurement(saved.work) || activeProcurement(saved.purchase_job))
        reject(409,'已有任务在运行，请稍后再试。');
      if (response.destroyed) reject(409,'采购页已关闭。');
      const cancel=new AbortController(),abort=()=>cancel.abort();
      const job=visualJob={project,step:'正在打开专用窗口…',trace:[]};
      response.once('close',abort);
      running.set(project,action);
      try {
        const out=await launchVisual({folder,revision,id,...(batch?{indices}:{part:saved.purchase.items[item].part,index:item}),
          ...(continuous?{continuous:true}:{}),retain,signal:cancel.signal,
          ...(batch?{checkpoint(index,version) {
            if (!cancel.signal.aborted && visualJob===job && indices.includes(index) &&
                typeof version==='string' && /^[a-f0-9]{64}$/.test(version))
              job.checkpoint={revision,id,index,version};
          }}:{}),
          record(entry) {
            if (cancel.signal.aborted || visualJob!==job || typeof entry!=='string' || entry.length>160 ||
                job.trace.at(-1)===entry) return;
            job.trace.push(entry);
            if (job.trace.length>16) job.trace.shift();
          },
          update:step=>{job.step=step;}});
        const latest=await readState(folder,true);
        if (latest._generation!==saved._generation || latest.revision!==revision)
          return visualReview.show({status:'stale_scope'});
        if (batch) {
          const fresh=await invoke(['--project',relative,'m1','status']);
          if (cancel.signal.aborted || fresh.project!==project || fresh.revision!==revision ||
              fresh.purchase?.id!==id || ['error','changed'].includes(fresh.status) ||
              (await readState(folder,true))._generation!==saved._generation)
            return visualReview.show({status:'stale_scope'});
          return visualReview.summarizeBatch(out,fresh.purchase,indices);
        }
        const view=visualReview.show(out);
        if (view.excerpt && saved.purchase.items[item].specified)
          return visualReview.show({status:'incomplete'});
        if (retain && view.status==='candidate' && out.retained===true) {
          // The response is only a pointer to the independently re-read local
          // receipt. Never accept merchant text or a verdict from the client.
          const fresh=await invoke(['--project',relative,'m1','status']);
          if (cancel.signal.aborted || fresh.project!==project || fresh.revision!==revision ||
              fresh.purchase?.id!==id || ['error','changed'].includes(fresh.status) ||
              (await readState(folder,true))._generation!==saved._generation)
            return visualReview.show({status:'stale_scope'});
          return visualReview.retainedResult(out,view,fresh.purchase.items?.[item]);
        }
        return view;
      } catch {
        reject(503,'试查中断。请检查本机模型和专用浏览器。');
      } finally {
        response.removeListener('close',abort);
        visualJob=null;
        running.delete(project);
      }
    }
    if (action === 'purchase_open') {
      const {item,platform,candidate} = payload;
      if (Object.keys(payload).some(k => !['project','action','revision','id','item','platform','candidate'].includes(k)) ||
          !Number.isSafeInteger(revision) || revision < 0 || typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id) ||
          !Number.isSafeInteger(item) || item < 0 || !Number.isSafeInteger(candidate) || candidate < -1 ||
          !['JD','Taobao'].includes(platform)) reject(400, '请选择采购清单中的物料和平台。');
      await desktop.guardPlatform(folder,project,[platform]);
      // Accept indices only. Resolve the item and its allowed destinations from a fresh engine view.
      const state = await invoke(['--project',relative,'m1','status']);
      const list = state?.purchase;
      if (state?.project !== project || state.revision !== revision || list?.id !== id ||
          list.revision !== revision || !Array.isArray(list.items) || ['changed','error'].includes(state.status))
        reject(409, '采购清单或项目版本已变化，请返回工作台重新打开。');
      if (occupied(project) || state.busy || state.status === 'running' || state.work?.status === 'running' || state.procurement?.status==='running')
        reject(409, '项目正在运行，请等本轮结束后刷新采购清单。');
      const target = purchaseTarget(list.items[item],platform,candidate);
      if (!target) reject(409, '清单中没有可用的此项入口，请核对物料、平台和候选商品。');
      return openDedicated(target);
    }
    if (action === 'market_assist') {
      if (Object.keys(payload).some(k => !['project','action','revision','id'].includes(k)) ||
          !Number.isSafeInteger(revision) || revision < 0 || typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id))
        reject(400, '需要当前项目的检索记录编号。');
      const state = await readState(folder);
      if (!state) reject(404, '未找到当前项目的检索记录。');
      if (revision !== state.revision || state.work?.status === 'running' || occupied(project) || activeProcurement(state.purchase_job))
        reject(409, '请等本轮结束，刷新后再打开专用浏览器。');
      // The request supplies no destination. Use the actual blocked call saved by the host.
      const expected = [...(state.work?.tool_history || []), ...(state.last_run?.tools || [])]
        .find(t => t.id === id && t.project === project && t.revision === revision);
      if (!expected) reject(404, '请从当前项目的检索记录打开。');
      const file = await cleanPath(folder, '.m1/operations/'+id+'.json');
      const {trace,result} = JSON.parse(await fs.readFile(file, 'utf8'));
      const target = isDeepStrictEqual(trace, expected) && marketTarget(trace);
      const key = trace?.name === 'market_search' ? 'query' : 'url';
      if (!target || !trace.observed_at || result?.status !== trace.status || result.reason !== trace.reason ||
          result.tool !== trace.name || result.request?.platform !== trace.platform || result.request[key] !== trace[key])
        reject(409, '该记录没有可手动处理的登录或验证请求。');
      await desktop.guardPlatform(folder,project,[trace.platform],{single:true});
      if(occupied(project) || desktop.busy() || visualJob)reject(409,'工作台正在运行，请等待原任务结束。');
      return openDedicated(target);
    }
    const write = action === 'ask' || action === 'resume' || action === 'trial_record' || action === 'calibrate' || action === 'fit_preview';
    const argv = ['--project', relative];
    if (action === 'library') return invoke([...argv, 'interface', 'list']);
    if (action==='measure') {
      await requireIdle(project,folder);
      const {record}=payload;
      if (!Number.isSafeInteger(revision) || revision<1 || !record || typeof record!=='object' ||
        Array.isArray(record) || JSON.stringify(record).length>3000 ||
        Object.keys(payload).some(k=>!['action','project','record','revision'].includes(k)))
        reject(400,'请按实际交付版登记测量数据。');
      return invoke([...argv,'--revision',String(revision),'interface','measure','--',JSON.stringify(record)]);
    }
    if (action === 'bind' || action === 'detach') {
      await requireIdle(project,folder);
      const {part, asset, previous} = payload;
      if (!Number.isSafeInteger(revision) || revision < 0 || typeof part!=='string' ||
          !/^[a-zA-Z][a-zA-Z0-9_]{0,47}$/.test(part) || typeof previous!=='string' ||
          !/^(?:[0-9a-f]{32})?$/.test(previous) || (action==='bind' &&
          (typeof asset!=='string' || !/^[0-9a-f]{64}$/.test(asset)))) reject(400,'需指定有效的零件 ID、接口版本和模型。');
      const data = action==='bind' ? {part,asset_id:asset,previous} : {part,previous};
      return invoke([...argv,'--revision',String(revision),'interface',action,'--',JSON.stringify(data)]);
    }
    if (write) {
      await requireIdle(project,folder);
      if (!Number.isSafeInteger(revision) || revision < 0 || typeof id !== 'string' || !/^[0-9a-f-]{36}$/.test(id))
        reject(400, '缺少版本号或操作编号。请刷新工程。');
      argv.push('--revision', String(revision), '--request-id', id);
    }
    if (action==='pause' || action==='cancel') {
      const state=await readState(folder);
      if (drafting.has(project) || state?.work?.parallel_draft && activeProcurement(state.work) ||
          activeProcurement(state?.purchase_job) || running.get(project)?.startsWith('purchase_'))
        reject(409,'请分别使用暂停试排或采购控制按钮。');
    }
    argv.push('m1', action);
    if (action==='fit_preview') {
      const {release,part,binding}=payload;
      if (revision<1 || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(id) ||
          typeof release!=='string' || !/^[0-9a-f]{64}$/.test(release) ||
          typeof part!=='string' || !/^[a-zA-Z][a-zA-Z0-9_]{0,47}$/.test(part) ||
          typeof binding!=='string' || !/^[0-9a-f]{32}$/.test(binding) ||
          Object.keys(payload).some(k=>!['project','action','revision','id','release','part','binding'].includes(k)))
        reject(400,'请刷新工作台并选择当前交付版的分段实测记录。');
      argv.push('--',JSON.stringify({release,part,binding}));
    }
    if (action==='calibrate') {
      if (revision<1 || typeof payload.fact_id!=='string' || !/^[a-f0-9]{32}$/.test(payload.fact_id) ||
          Object.keys(payload).some(k=>!['project','action','revision','id','fact_id'].includes(k)))
        reject(400,'请选择同版空载标定记录。');
      argv.push('--',payload.fact_id);
    }
    if (action==='trial_record') {
      if (!payload.record || typeof payload.record!=='object' || Array.isArray(payload.record) ||
          Object.keys(payload).some(k=>!['project','action','revision','id','record'].includes(k)) ||
          JSON.stringify(payload.record).length>6000) reject(400,'请选择试验并填写实际记录。');
      argv.push('--',JSON.stringify(payload.record));
    }
    if (action === 'ask') {
      if (typeof message !== 'string' || !message.trim() || message.length > 6000 || message.includes('\0'))
        reject(400, '请输入 1 至 6000 字的需求。');
      argv.push('--', message);
    }
    if (write) running.set(project,action);
    try {
      if (action === 'ask' && payload.visual != null) {
        if (typeof payload.visual !== 'object' || Array.isArray(payload.visual)) reject(400, '外观输入无效。');
        const dir = await cleanPath(folder, '.m1/inputs', true);
        await fs.mkdir(dir,{recursive:true});
        const file = await cleanPath(folder, '.m1/inputs/'+id+'.json', true);
        const packet=JSON.stringify(payload.visual);
        try { await fs.writeFile(file,packet,{flag:'wx'}); }
        catch(err) {
          if (err.code!=='EEXIST') throw err;
          if (await fs.readFile(file,'utf8')!==packet) reject(409,'同一次操作不能更换参考或锁定。');
        }
      }
      let result = await invoke(argv);
      if (result.purchase_check) {
        const {rows,...info}=result.purchase_check;
        result={...result,purchase_check:info};
      }
      if (result.purchase) {
        const state=await readState(folder),rows=visualReview.available(state,result.purchase);
        const online=result.project===project?visualReview.onlineRows(state,result):[];
        const offline=result.project===project?desktopReview.offlineOptions(state,result):[];
        const single=state && result.project===project && result.status!=='changed'?
          desktopReview.options(state,result.purchase):[];
        const activeDesktop=desktop.progress(project);
        const {history:records,batches,archive}=single.some(r=>r.length)?
          await desktop.overview(folder,project,state,result.purchase):{history:{}};
        result={...result,visual_review_rows:rows.length?rows:undefined,
          desktop_protocol:2,desktop_rows:single.some(r=>r.length)?single:undefined,
          desktop_online_rows:offline.some(sites=>sites.length)?offline.flatMap((sites,i)=>sites.length?[i]:[]):undefined,
          desktop_online_sites:offline.some(sites=>sites.length)?offline:undefined,desktop:activeDesktop,
          desktop_batches:batches,
          desktop_archive:archive && Object.keys(archive).length?archive:undefined,
          desktop_history:Object.keys(records).length?records:undefined,
          online_visual_controls:online.length?true:undefined,visual_online_rows:online.length?online:undefined,
          prefer_visual_batch:visualReview.prefersVisual(state,result.purchase)||undefined,
          visual_step:activeDesktop?.message || (visualJob?.project===project?visualJob.step:undefined),
          visual_trace:visualJob?.project===project && visualJob.trace.length?visualJob.trace:undefined,
          visual_batch_rows:rows.length?visualReview.batchRows(state,result.purchase):undefined};
      }
      const draft = result.work?.candidate;
      if (draft) candidates.set(project, {id:draft.id, revision:result.revision, digest:draft.preview_sha256});
      else candidates.delete(project);
      return { ...result,desktop_review:currentReview(project,result),
        busy: !write && (occupied(project) || result.work?.status==='running' || result.procurement?.status==='running') };
    }
    finally { if (write) running.delete(project); }
  }

  const server = http.createServer(async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('Cross-Origin-Resource-Policy', 'same-origin');
    const json = value => {
      res.setHeader('Content-Type', 'application/json; charset=utf-8');
      res.end(JSON.stringify(value));
    };
    try {
      const host = '127.0.0.1:' + server.address().port;
      if (req.headers.host !== host) reject(403, '只允许本机访问。');
      const url = new URL(req.url, 'http://' + host);
      if (url.origin !== 'http://' + host) reject(403, '请求来源无效。');
      if (req.method === 'GET' && (url.pathname === '/' || url.pathname === '/purchase')) {
        const template = url.pathname === '/' ? 'm1-workbench.html' : 'm1-purchase.html';
        const page = (await fs.readFile(path.join(__dirname,template),'utf8'))
          .replaceAll('__M1_TOKEN__',token).replace('__M1_PROJECT__',project)
          .replace('M2 · 05–06 试用',projectsDir==='.runs/m1'?'M2 · 05–06 试用':'独立项目 · '+segments.at(-1));
        res.setHeader('Content-Type', 'text/html; charset=utf-8');
        res.setHeader('X-M1-Token', token);
        res.setHeader('Content-Security-Policy', "default-src 'none'; script-src 'nonce-" + token + "'; style-src 'unsafe-inline'; connect-src 'self'; frame-src 'self'; img-src 'self' data: blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
        return res.end(page);
      }
      if (req.method==='GET' && url.pathname==='/purchase-check') {
        const slug=url.searchParams.get('p');
        if (!slugOK(slug)) reject(400,'项目名无效。');
        if ((req.headers.origin && req.headers.origin!==url.origin) ||
            (req.headers['sec-fetch-site'] && !['same-origin','none'].includes(req.headers['sec-fetch-site'])))
          reject(403,'请在本机工作台打开采购核对单。');
        const relative=relativeProject(slug);
        return await purchaseCheck(await cleanPath(root,relative),url.searchParams,res,
          ()=>invoke(['--project',relative,'m1','status']),()=>occupied(slug));
      }
      if (req.method==='GET' && url.pathname==='/trial') {
        const slug=url.searchParams.get('p');
        if (!slugOK(slug)) reject(400,'项目名无效。');
        if ((req.headers.origin && req.headers.origin!==url.origin) ||
            (req.headers['sec-fetch-site'] && !['same-origin','none'].includes(req.headers['sec-fetch-site'])))
          reject(403,'请在本机工作台打开试制包。');
        return await trialArchive(await cleanPath(root,relativeProject(slug)),url.searchParams,res,
          ()=>api({action:'status',project:slug}));
      }
      if (req.method === 'GET' && url.pathname === '/artifact') {
        const slug = url.searchParams.get('p');
        if (!slugOK(slug)) reject(400, '项目名无效。');
        return await artifact(await cleanPath(root, relativeProject(slug)), url.searchParams, res);
      }
      if (req.method === 'GET' && url.pathname === '/candidate') {
        const slug = url.searchParams.get('p');
        if (!slugOK(slug)) reject(400, '项目名无效。');
        const folder = await cleanPath(root, relativeProject(slug));
        return await candidatePreview(folder, url.searchParams, candidates.get(slug), res);
      }
      if (req.method === 'POST' && url.pathname === '/reference') {
        if (req.headers.origin !== url.origin || req.headers['x-m1-token'] !== token)
          reject(403,'请在本机工作台上传参考图。');
        const slug=url.searchParams.get('project');
        if (!slugOK(slug)) reject(400,'请选择项目。');
        await requireIdle(slug,await cleanPath(root,relativeProject(slug),true));
        const chunks=[];
        let size=0;
        for await(const chunk of req) {
          if ((size+=chunk.length)>6*1024*1024) reject(413,'每张参考图限 6 MiB。');
          chunks.push(chunk);
        }
        const raw=Buffer.concat(chunks);
        const ext=raw.subarray(0,8).toString('hex')==='89504e470d0a1a0a'?'png':
          raw.subarray(0,3).toString('hex')==='ffd8ff'?'jpg':null;
        if (!ext) reject(400,'仅接受 PNG 或 JPEG 图片。');
        const dir=await cleanPath(root,relativeProject(slug)+'/.m1/references',true);
        await fs.mkdir(dir,{recursive:true});
        const file=sha(raw)+'.'+ext, dest=await cleanPath(dir,file,true);
        try { await fs.writeFile(dest,raw,{flag:'wx'}); }
        catch(err) {
          if (err.code!=='EEXIST') throw err;
          if (sha(await fs.readFile(dest))!==sha(raw)) reject(409,'已存参考图摘要不符。');
        }
        return json({file});
      }
      if (req.method === 'POST' && url.pathname === '/step') {
        if (req.headers.origin !== url.origin || req.headers['x-m1-token'] !== token ||
            req.headers['content-type'] !== 'application/octet-stream') reject(403, '请从本机工作台选择文件。');
        const slug=url.searchParams.get('p'), name=url.searchParams.get('name');
        if (!slugOK(slug) || !name || name.length>160 || /[\\/:\x00-\x1f]/.test(name) ||
            !/\.st(e)?p$/i.test(name)) reject(400,'需要本地 STEP 或 STP 文件。');
        await requireIdle(slug,await cleanPath(root,relativeProject(slug),true));
        const chunks=[];
        let length=0;
        for await (const chunk of req) {
          if ((length+=chunk.length)>32*1024*1024) reject(413,'STEP 文件不能超过 32 MiB。');
          chunks.push(chunk);
        }
        const buf=Buffer.concat(chunks);
        if (!buf.subarray(0,100).toString('ascii').trimStart().startsWith('ISO-10303-21;'))
          reject(400,'文件缺少 STEP 头。');
        const project=relativeProject(slug);
        const dir=await cleanPath(root,project+'/.m1/inbox',true);
        await fs.mkdir(dir,{recursive:true});
        const filename=await cleanPath(root,project+'/.m1/inbox/'+randomUUID()+'.step',true);
        await fs.writeFile(filename,buf,{flag:'wx'});
        try {
          return json(await invoke(['--project',project,'interface','import','--',
            JSON.stringify({path:filename,shared:url.searchParams.get('shared')==='1',name:name.replace(/\.st(e)?p$/i,'')})]));
        } finally { await fs.unlink(filename); }
      }
      if (req.method !== 'POST' || url.pathname !== '/api') reject(404, '找不到此入口。');
      if (req.headers.origin !== url.origin || req.headers['x-m1-token'] !== token ||
          req.headers['content-type'] !== 'application/json') reject(403, '请在本机工作台重新发起操作。');
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        if ((size += chunk.length) > 32768) reject(413, '请求过长。');
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks).toString());
      if (!body || typeof body !== 'object') reject(400, '请求格式错误。');
      if (body.action === 'progress' && slugOK(body.project)) {
        const dir = await cleanPath(root, relativeProject(body.project), true);
        const state = await readState(dir);
        const busy=occupied(body.project) || activeProcurement(state?.purchase_job) || activeProcurement(state?.work);
        const job=state?.purchase_job;
        const procurement = (running.get(body.project)?.startsWith('purchase_') || activeProcurement(job)) && job?.status==='running' && job.progress
          ? {...job.progress,step:job.step || job.progress.step} : undefined;
        // Between a purchase job saving its final status and the command returning,
        // keep the last live instruction. A design step belongs to a different job.
        const draft=state?.work?.parallel_draft && state.work.status==='running' &&
          (drafting.has(body.project) || activeProcurement(state.work)) ? state.work : null;
        const work = draft || (procurement ? job : running.get(body.project)?.startsWith('purchase_') ? null : state?.work);
        const metrics = work?.metrics || {};
        const layout=work?.layout;
        const coordination=layout && {strategy:layout.strategy,reason:layout.reason,slots:layout.slots?.length,
          issues:work.integration?.gaps?.length,attempt:work.attempt};
        const selection=desktop.progress(body.project);
        const visual_step=selection?.message || (visualJob?.project===body.project?visualJob.step:undefined);
        const visual_checkpoint=visualJob?.project===body.project?visualJob.checkpoint:undefined;
        const visual_trace=visualJob?.project===body.project && visualJob.trace.length?visualJob.trace:undefined;
        const review=running.get(body.project)==='desktop_design'?designReviews.get(body.project):currentReview(body.project,state);
        return json({busy, procurement,coordination,desktop:selection,desktop_review:review,
          visual_step,visual_checkpoint,visual_trace,step:visual_step || procurement?.step || work?.step || '', plan:state?.work?.plan || [],
          draft:draft ? {run_id:draft.run_id,step:draft.step} : undefined,
          metrics:{tool_calls:metrics.tool_calls, cua_calls:metrics.cua_calls, builds:metrics.builds, specialist_calls:metrics.specialist_calls}});
      }
      const result=await api(body,res);
      // HTML is read from disk on every request. A previously launched
      // server may still lack the routes that pin a command to its job ID.
      json({...result,...(result?.study_channels?.length?{online_study_controls:true}:{}),
            ...(result?.switch_channels?.length?{market_switch_controls:true}:{}),
            ...(result?.work?{parallel_controls:true}:{})});
    } catch (err) {
      res.statusCode = err.status || (err.code === 'ENOENT' ? 404 : err instanceof SyntaxError ? 400 : 500);
      if (!err.status) console.error('M1 workbench', err.message);
      json({ status: 'error', message: err.status ? err.message : '读取工程失败，请刷新查看当前版本。' });
    }
  });
  server.once('close',()=>desktop.close());
  return server;
}

async function start() {
  const args = process.argv.slice(2);
  const opt = (key, fallback) => args.includes(key) ? args[args.indexOf(key) + 1] : fallback;
  const port = Number(opt('--port', 0));
  const project = opt('--project', 'trial');
  const open = args.includes('--open');
  const server = await createWorkbench({ project,projectsDir:opt('--projects-dir','.runs/m1') });
  let url;
  try {
    await new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, '127.0.0.1', resolve);
    });
    url = 'http://127.0.0.1:' + server.address().port + '/?project=' + project;
  } catch (err) {
    if (!open || err.code !== 'EADDRINUSE') throw err;
    // A second double-click should open the existing workbench.
    url = 'http://127.0.0.1:' + port + '/';
    const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(3000) });
    if (!response.ok || !response.headers.has('x-m1-token')) throw err;
    await response.body.cancel();
  }
  console.log(url);
  if (open) {
    const browser = spawn('rundll32.exe', ['url.dll,FileProtocolHandler', url], {
      windowsHide: true, stdio: 'ignore'
    });
    browser.on('error', () => console.error('请在浏览器中打开上面的地址。'));
  }
}

if (require.main === module) {
  start().catch(err => { console.error(err.message); process.exitCode = 1; });
}
module.exports = { createWorkbench };
