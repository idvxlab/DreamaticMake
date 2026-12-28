'use strict';
importScripts('surface.js','session.js');
let current=null;
const HOME='https://www.jd.com/';
const token=value=>typeof value==='string' && /^[\w-]{43}$/.test(value);
const position=(batch,index)=>Number.isInteger(batch?.count) && batch.count>=2 &&
  batch.count<=64 && batch.position===index;
const DEFAULT_MINUTES=20;
// A new budget requires both the grant visible at the click and the local
// host's identical, count-bound offer. Older hosts provide neither field.
function authorizedMinutes(launch,batch) {
  if (!Object.hasOwn(launch,'minutes') && !Object.hasOwn(batch??{},'minutes')) return;
  if (!position(batch,1) || !Object.hasOwn(batch,'minutes') ||
      batch.minutes!==Math.min(120,DEFAULT_MINUTES+4*(batch.count-1)) ||
      launch.minutes!==String(batch.minutes)) throw Error();
  return batch.minutes;
}
const text={
  starting:['准备','正在连接本机任务'],running:['观察','只读观察中，点击停止'],
  thinking:['判断','正在对照工程要求，点击停止'],
  focus:['暂停','已停止捕获。回到原标签页并点击扩展继续'],
  outside_scope:['待办','请自行完成登录或验证，回到原京东页面后点击继续'],
  site_challenge:['验证','请自行完成验证，回到原京东页面后点击继续'],
  sign_in_requested:['登录','请自行登录，回到原京东页面后点击继续'],
  unexpected_query:['暂停','搜索词已变，请回到本次检索结果再点击继续'],
  not_ready:['等待','仍未看到稳定的公开区域。请检查原页面，点击继续'],
  loading:['加载','正在等待页面加载完成，点击停止'],
  layout:['识别','正在等待可安全读取的商品或规格区域，点击停止'],
  unknown:['等待','尚未识别到公开内容，正在等待页面显示，点击停止'],
  loading_timeout:['待加载','页面仍在加载，已暂停。加载完成后点击扩展继续'],
  checking_click:['核对','已点击，正在核对页面变化，请勿重复提交'],
  action_pending:['待核对','已点击，尚未确认结果。请稍候核对页面或选中款式及参数，点击扩展继续，请勿重复提交'],
  unsupported_layout:['待识别','未识别到可读取的商品或选款区域。请回到原页面，显示对应内容后点击扩展继续'],
  site_page_error:['异常','当前页面异常或商品不可用。请检查网站，回到正常的京东页面后点击扩展继续'],
  item_unavailable:['换商品','此商品已下架或不存在。请在原标签页返回刚才的搜索结果，点击扩展继续选其他商品，无需重新搜索'],
  detail_wait:['等详情','商品正文还没显示，正在等待页面恢复。点击停止'],
  detail_not_loaded:['待返回','商品详情一直没显示。请在原标签页返回刚才的搜索结果，点击扩展继续选其他商品，无需重新搜索'],
  returning_blank:['换商品','商品详情一直没显示，正在返回原搜索结果。点击停止'],
  returning_list:['换商品','此商品已下架或不存在，正在返回原搜索结果。点击停止'],
  site_throttled:['限频','网站提示访问过于频繁，已停止操作。待平台允许访问后再点击扩展继续'],
  paused:['暂停','已停止捕获，确认原页恢复后点击继续'],
  candidate:['候选','已记录所选款式的商家原文，仍需工程复核'],
  retained:['已存','已保留商家原文，适配性仍待复核'],
  excerpt_saved:['已摘录','已保存本件商家参数，继续核查本项物料。点击停止'],
  empty_final:['查完','本批查询结束，末项本次未搜到结果，不代表缺货'],
  stopped:['停止','本次选型已停止，未关闭页面'],
  waiting_user:['待办','请检查原页面和工作台中的原因'],
  stale_scope:['变更','工程已更新，请从最新采购单重新启动'],
  interrupted:['中断','未能安全继续。页面已保留，请从工作台重新启动'],
  start:['启动','请从智造的专用任务启动页点击扩展']
};
function badge(tabId,status) {
  const [label,title]=text[status]||text.paused;
  const color=status==='candidate'?'#057458':['thinking','running','starting'].includes(status)?'#175C9E':'#914B14';
  Promise.all([chrome.action.setBadgeBackgroundColor({tabId,color}),
    chrome.action.setBadgeText({tabId,text:label}),chrome.action.setTitle({tabId,title:'智造 · '+title})]).catch(()=>{});
}
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function message(op,values={}) {
  return chrome.runtime.sendMessage({target:'frame',op,...values});
}
async function closeFrame() {
  try {await message('stop');} catch {}
  try {await chrome.offscreen.closeDocument();} catch {}
}
function serialFrame(run,operation) {
  run.frame=run.frame.catch(()=>{}).then(operation);
  return run.frame;
}
async function startFrame(run,{width,height}) {
  await serialFrame(run,async()=>{
    await closeFrame();
    if (run.cancelled || !run.session.isLive()) throw Error();
    await chrome.offscreen.createDocument({url:'frame.html',reasons:['USER_MEDIA'],
      justification:'仅捕获用户指定的任务标签页，在本机遮挡非商品区域并按任务结束时间停流。'});
    if (run.cancelled || !run.session.isLive()) throw Error();
    const streamId=await chrome.tabCapture.getMediaStreamId({targetTabId:run.tab});
    if (run.cancelled || !run.session.isLive()) throw Error();
    const ready=await message('start',{streamId,width,height});
    if (!ready?.ok || run.cancelled || !run.session.isLive()) throw Error();
  });
}
function tools(run) {
  let lastCheck=0,lastWindowCheck=Date.now();
  async function post(op,data,key=run.key) {
    // The local fetch loop alone does not keep an MV3 worker alive. During
    // a pending decision or user handoff, recheck the original window. No
    // page inspection, capture or separate background timer while paused.
    if ((op==='poll' || op==='check') && Date.now()-lastWindowCheck>=12000) {
      const win=await chrome.windows.get(run.win);
      if (run.cancelled || !win || win.id!==undefined && win.id!==run.win) throw Error();
      if (!win.focused) run.session?.hold('focus');
      lastWindowCheck=Date.now();
    }
    if (op==='recover') run.recovering=true;
    const headers={'Content-Type':'application/json'};
    if (op!=='pair') headers.Authorization='Bearer '+key;
    const r=await fetch(run.origin+'/'+op,{method:'POST',headers,body:JSON.stringify(data),redirect:'error',
      cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer',signal:AbortSignal.timeout(12000)});
    if (!r.ok) throw Error();
    const result=await r.json();
    if (op==='step' && ['item_unavailable','detail_not_loaded'].includes(data.result)) {
      run.unavailableHold=null;
      run.recovering=false;
    }
    return result;
  }
  async function check() {
    if (run.cancelled || (await post('check',{})).status!=='active') throw Error();
    lastCheck=Date.now();
  }
  async function invoke(func,args,doc) {
    const target={tabId:run.tab,...(doc?{documentIds:[doc]}:{frameIds:[0]})};
    const rows=await chrome.scripting.executeScript({target,func,args,world:'ISOLATED'});
    if (rows.length!==1 || rows[0].frameId!==0 || !rows[0].documentId ||
        doc && doc!==rows[0].documentId) throw Error();
    return {doc:rows[0].documentId,view:rows[0].result};
  }
  return {
    sleep,now:Date.now,post,invoke,check,
    async keepAlive() {
      if (Date.now()-lastCheck>=3500) await check();
    },
    async tab(){
      const t=await chrome.tabs.get(run.tab);
      const win=await chrome.windows.get(run.win);
      return {active:t.id===run.tab && t.windowId===run.win && win.focused && t.active && !t.discarded,
        loading:t.status==='loading' || !!t.pendingUrl,url:t.url};
    },
    async inspect(doc,url) {
      try {return await invoke(globalThis.zhizaoSurface,url===undefined?[{}]:[{},url],doc);} catch {return null;}
    },
    async snap({width,height,regions,inputBox}) {
      return message('snap',{width,height,regions,...(inputBox?{inputBox}:{})});
    },
    async act(doc,request) {
      // Never resend an uncertain click. A lost navigation acknowledgement
      // is an interruption, including when the tab itself is gone.
      const response=await invoke(globalThis.zhizaoSurface,[request],doc);
      return response.view;
    },
    async back(doc,url,target,returnQuery,reason) {
      if (returnQuery!==undefined) {
        // Guard and navigate in a single invocation of the original surface,
        // never through history or a URL supplied by a page or the model.
        if (typeof returnQuery!=='string' || run.cancelled || !['item_unavailable','detail_not_loaded'].includes(reason) ||
            target!=='https://search.jd.com/Search?keyword='+encodeURIComponent(returnQuery))
          return 'denied';
        const reply=await invoke(globalThis.zhizaoSurface,[{},url,returnQuery,reason],doc);
        return reply.view?.result==='applied'?'applied':reply.view?.gate || 'denied';
      }
      const r=await invoke((from,to)=>{
        if (!document.hasFocus() || document.hidden || location.href!==from ||
            !/^https:\/\/(?:www\.jd\.com\/|search\.jd\.com\/Search\?keyword=[^&#]+)$/.test(to) ||
            document.querySelector('dialog[open],[aria-modal=true],input[type=password]')) return 'denied';
        location.assign(to);
        return 'applied';
      },[url,target],doc);
      return r.view;
    },
    badge:s=>badge(run.tab,s),
    entered(){run.advancing=false;},
    waiting(reason) {
      if (reason!=='ready') badge(run.tab,reason);
      void post('waiting',{reason}).catch(()=>{});
    },
    pause(reason) {
      // A handoff has already consumed the previous decision. It cannot
      // be resumed or replayed after the user, tab or site interrupts it.
      if (run.advancing) return void finish(run,'interrupted');
      badge(run.tab,reason);
      serialFrame(run,closeFrame);
      if (['item_unavailable','detail_not_loaded'].includes(reason) || run.recovering || run.unavailableHold) {
        run.unavailableHold=post('hold',{reason}).then(r=>r.status==='noted',()=>false);
      } else void post('hold',{reason}).catch(()=>{});
    }
  };
}
async function finish(run,terminal) {
  if (run.cancelled) return;
  run.cancelled=true;
  run.session?.stop();
  badge(run.tab,terminal);
  await serialFrame(run,closeFrame);
  if (run.key) await run.io.post('stop',{}).catch(()=>{});
  run.key=null;
  if (current===run) current=null;
}
async function rows(run,pair,{nonce,queries}) {
  const count=position(pair.batch,1)?pair.batch.count:1;
  const used=new Set([nonce,pair.key]);
  for (let index=1;index<=count && !run.cancelled;index++) {
    const session=run.session;
    const result=await session.run();
    if (run.cancelled) return;
    const grant=session.takeNext();
    if (!grant) return finish(run,result.retained===true?'retained':text[result.status]?result.status:'interrupted');
    run.advancing=true;
    if (index>=count || used.has(grant.nonce) || !await grant.verify() || run.cancelled) throw Error();
    used.add(grant.nonce);
    // One attempt only, authorized by the previous row. No pagination URL,
    // page-supplied command or model output is accepted as a destination.
    const began=Date.now();
    const response=await run.io.post('next',{nonce:grant.nonce});
    if (response?.status!=='next' || !token(response.key) || used.has(response.key)) throw Error();
    if (run.cancelled) {
      // Stop can race a successful rotation. Revoke the freshly issued key
      // without installing it or touching the user's tab.
      await run.io.post('stop',{},response.key).catch(()=>{});
      return;
    }
    run.key=response.key;
    used.add(response.key);
    if (!position(response.batch,index+1) || response.batch.count!==count || response.query!==queries[index] ||
        Object.hasOwn(response.batch,'minutes')!==(run.minutes!==undefined) || response.batch.minutes!==run.minutes)
      throw Error();
    const fresh=globalThis.zhizaoSession(run.io,response.query,{began,deadline:run.deadline,more:index+1<count,batchEnd:index+1===count,
      departure:{from:grant.doc,url:grant.url}});
    await run.io.check();
    if (!await grant.verify() || run.cancelled || session.isHeld() || !fresh.isLive()) throw Error();
    // The isolated navigation guard targets this exact old document.
    // The fresh session cannot emit a frame until a different home document
    // (including its search box) is visible and stable in the same tab.
    if (await run.io.back(grant.doc,grant.url,HOME)!=='applied' || run.cancelled || session.isHeld() || !fresh.isLive())
      throw Error();
    session.stop();
    run.session=fresh;
    badge(run.tab,'loading');
  }
}
async function begin(t) {
  if (current || t.incognito || !t.active || !/^http:\/\/127\.0\.0\.1:\d{4,5}\/start$/.test(t.url||''))
    return badge(t.id,'start');
  const run=current={tab:t.id,win:t.windowId,origin:new URL(t.url).origin,frame:Promise.resolve(),began:Date.now()};
  run.io=tools(run);
  badge(t.id,'starting');
  try {
    const launch=(await run.io.invoke(url=>{
      if (location.href!==url || !document.hasFocus() || document.hidden) return;
      const nonce=document.querySelector('meta[name=zhizao-pair]')?.content;
      const list=document.querySelector('#zhizao-batch');
      if (!list) return {nonce,width:innerWidth,height:innerHeight};
      if (list.tagName!=='OL' || list.children.length<2 || list.children.length>64) return;
      // Bind to the ordered, visibly rendered terms at the user's click.
      // Never accept a replacement query from a later route or a JD page.
      const queries=[];
      for (const row of list.children) {
        if (row.tagName!=='LI' || row.childElementCount || !row.getClientRects().length ||
            !row.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) ||
            !row.innerText || row.innerText.length>96) return;
        queries.push(row.innerText);
      }
      const minutes=list.getAttribute('data-minutes');
      return {nonce,queries,width:innerWidth,height:innerHeight,...(minutes===null?{}:{minutes})};
    },[t.url])).view;
    const began=Date.now();
    if (!token(launch?.nonce) || run.cancelled || began-run.began>=DEFAULT_MINUTES*60000) throw Error();
    const pair=await run.io.post('pair',{nonce:launch.nonce});
    if (!token(pair.key)) throw Error();
    if (run.cancelled) {
      await run.io.post('stop',{},pair.key).catch(()=>{});
      return;
    }
    run.key=pair.key;
    if (Date.now()-run.began>=DEFAULT_MINUTES*60000) throw Error();
    if (position(pair.batch,1) && (launch.queries?.length!==pair.batch.count || launch.queries[0]!==pair.query))
      throw Error();
    run.minutes=authorizedMinutes(launch,pair.batch);
    run.deadline=run.minutes===undefined?run.began+DEFAULT_MINUTES*60000:began+run.minutes*60000;
    run.session=globalThis.zhizaoSession(run.io,pair.query,{began,deadline:run.deadline,more:position(pair.batch,1),
      batchEnd:pair.empty_final===true && !pair.batch && !launch.queries});
    if (run.cancelled || !((await run.io.tab()).active)) throw Error();
    await startFrame(run,launch);
    const tab=await run.io.tab();
    if (!tab.active || tab.url!==t.url || run.cancelled || run.session.isHeld() || !run.session.isLive()) throw Error();
    await chrome.tabs.update(run.tab,{url:HOME});
    // Do not treat the original launch document as an out-of-scope result
    // while the navigation request has not yet committed.
    for (let i=0;i<40 && (await run.io.tab()).url===t.url && !run.cancelled;i++) await sleep(250);
    if (!run.session.isHeld()) badge(run.tab,'running');
    await rows(run,pair,launch);
  } catch {await finish(run,'interrupted');}
}
async function clicked(t) {
  const run=current;
  if (!run) return begin(t);
  if (run.tab!==t.id || run.win!==t.windowId) return badge(t.id,'start');
  if (run.advancing || !run.session?.isHeld()) return finish(run,'stopped');
  if (run.resuming || run.cancelled) return;
  run.resuming=true;
  try {
    if (!run.session.isLive()) throw Error();
    await run.io.check();
    const tab=await run.io.tab();
    if (!tab.active) return badge(t.id,'focus');
    if (tab.loading) return badge(t.id,'loading_timeout');
    if (!/^https:\/\/(?:www|search|item)\.jd\.com\//i.test(tab.url))
      return badge(t.id,'outside_scope');
    let ready=await run.io.inspect();
    if (ready?.view?.loading) {
      // The first inspection of a specification table starts its stability timer.
      await sleep(400);
      if (run.cancelled) return;
      ready=await run.io.inspect(ready.doc);
    }
    if (ready?.view?.gate==='item_unavailable' && !run.unavailableHold)
      return badge(t.id,'site_page_error');
    if (!ready?.view?.version || ready.view.gate)
      return badge(t.id,ready?.view?.gate || (ready?.view?.loading?'loading_timeout':
        ready?.view?.waiting==='layout'?'unsupported_layout':'not_ready'));
    const blocked=run.session.resumeGate(tab.url);
    if (blocked) return badge(t.id,blocked);
    if (run.unavailableHold && !await run.unavailableHold) throw Error();
    await startFrame(run,ready.view);
    if (!(await run.io.tab()).active) {
      await serialFrame(run,closeFrame);
      return badge(t.id,'focus');
    }
    if (!run.session.isLive()) throw Error();
    // The failed click cannot be acknowledged until the workbench has
    // recorded both the loss of this product and the user's explicit return.
    if (run.unavailableHold) {
      if ((await run.io.post('hold',{reason:'resumed'})).status!=='noted' || run.cancelled)
        throw Error();
      // A challenge or focus change while checking the restored list also
      // requires ordered hold/resume messages until the click is settled.
      run.session.resume();
      return badge(t.id,'running');
    }
    run.session.resume();
    void run.io.post('hold',{reason:'resumed'}).catch(()=>{});
    badge(t.id,'running');
  } catch {await finish(run,'interrupted');}
  finally {run.resuming=false;}
}
chrome.action.onClicked.addListener(clicked);
chrome.tabs.onRemoved.addListener(id=>{if (current?.tab===id) void finish(current,'stopped');});
chrome.tabs.onDetached.addListener(id=>{if (current?.tab===id) void finish(current,'stopped');});
chrome.tabs.onActivated.addListener(({tabId,windowId})=>{
  if (current?.win===windowId && current.tab!==tabId) current.session?.hold('focus');
});
chrome.windows.onFocusChanged.addListener(id=>{
  if (current && id!==current.win) current.session?.hold('focus');
});
