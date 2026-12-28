// Visible shopping UI. The model sees only the public controls, and
// never supplies text, a URL, a selector, or a script to the browser.
'use strict';
const {randomBytes}=require('node:crypto');
const {watcher,inspectStatus}=require('./market-wait.cjs');

const sites={
  JD:{home:'https://www.jd.com/',results:'search.jd.com',links:'a[href*="item.jd.com/"]'},
  Taobao:{home:'https://www.taobao.com/',results:'s.taobao.com',
    links:'a[href*="item.taobao.com/"],a[href*="detail.tmall.com/"]'},
};
const changed=()=>Object.assign(new Error('Target changed'),{cua:'cua_target_changed'});
const moved=()=>Object.assign(changed(),{relocate:true});
const maxRetries=3;

// Share a retry budget across the controls for this *one* read. Never replay
// an input or click. Only a fresh, validated visual decision may act again.
async function locate(page,session,operation) {
  const source=page.url();
  for (let attempt=0;;attempt++) {
    if (page.isClosed() || page.url()!==source) throw changed();
    try { return await operation(attempt); }
    catch (err) {
      // A refresh of the same URL invalidates every DOM handle in Playwright.
      // Navigation to another address and failed input dispatches stay terminal.
      const detached=!err.cua && /execution context was destroyed|cannot find context with specified id|JSHandles can be evaluated only|element is not attached to the DOM|unable to adopt element handle/i.test(err.message);
      if ((!err.relocate && !detached) || page.isClosed() || page.url()!==source) throw err;
      await interrupted(page,session);
      if (page.url()!==source) throw changed();
      if (session.retries===maxRetries) throw Object.assign(changed(),{handoff:true});
      session.retry(++session.retries);
      await page.waitForTimeout(350 * 2**(session.retries-1));
      await interrupted(page,session);
    }
  }
}

// Runs in the browser. Whitelist the search bar, not all editable fields.
function searchControls(platform) {
  const taobao=platform==='Taobao';
  if (location.origin!==(taobao?'https://www.taobao.com':'https://www.jd.com') ||
      !(location.pathname==='/' || taobao && location.pathname==='/index.htm')) return null;
  // A sticky search bar can keep a hit box above the fold while its parent
  // is transparent. Prefer the real, painted controls over that duplicate.
  const visible=el=>el.getClientRects().length &&
    el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true,contentVisibilityAuto:true});
  const exposed=el=>{
    const b=el.getBoundingClientRect();
    return b.width>=12 && b.height>=10 && el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
  };
  const inputs=[...document.querySelectorAll(taobao
    ? 'input#q,input[name="q"],#search input[type=search],#J_Search input[type=search]'
    : 'input#key,#search input[name="keyword"],#search input[type=search]')];
  const fields=inputs.filter(el=>visible(el) && ['text','search'].includes(el.type) &&
    !el.disabled && !el.readOnly && !el.closest('a,iframe,[role=dialog]'));
  const field=fields.find(exposed) || fields[0];
  if (!field) return null;
  const box=field.closest('#search,#J_Search,form,[role=search],.search-wrap,.search-combobox') || field.parentElement;
  const buttons=[...box.querySelectorAll('button,input[type=submit],[role=button],.btn-search')];
  if (taobao) {
    for (const el of document.querySelectorAll('#search .btn-search,#J_Search .btn-search,#J_SearchForm button,.search-button .btn-search')) {
      if (!buttons.includes(el)) buttons.push(el);
    }
  }
  const candidates=buttons.filter(el=>visible(el) && !el.disabled && !el.closest('a,[role=dialog]') &&
    !(field.form && el.form && field.form!==el.form) &&
    [el.innerText,el.value,el.getAttribute('aria-label'),el.title].some(label=>
      /^(搜索|搜商品|搜全站|搜一下|搜淘宝|Search)$/i.test((label || '').replace(/\s/g,''))));
  const button=candidates.find(exposed) || candidates[0];
  if (!button) return null;
  const form=button.form || field.form;
  for (const action of [form?.getAttribute('action'),button.getAttribute('formaction')]) {
    if (!action) continue;
    const u=new URL(action,document.baseURI);
    const origins=taobao?['https://s.taobao.com','https://www.taobao.com']:['https://search.jd.com','https://www.jd.com'];
    if (!origins.includes(u.origin) || u.username || u.password) return null;
  }
  return {field,button};
}

async function controls(page,platform) {
  const group=await page.evaluateHandle(searchControls,platform);
  try {
    const entries=await group.getProperties();
    if (!entries.has('field') || !entries.has('button')) return null;
    return [entries.get('field').asElement(),entries.get('button').asElement()];
  } finally { await group.dispose(); }
}

// A crop must contain only the approved controls. Hide the rest even if
// a promotion or a menu overlaps the crop. Never capture a full desktop.
async function viewport(page,els,stage) {
  return page.evaluate(({els,stage})=>{
    const boxes=[];
    for (const el of els) {
      if (!el?.isConnected || !el.getClientRects().length ||
          !el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true,contentVisibilityAuto:true})) return null;
      const b=el.getBoundingClientRect();
      if (b.width<12 || b.height<10 || !el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))) return null;
      boxes.push({x:b.x,y:b.y,left:b.left,top:b.top,right:b.right,bottom:b.bottom});
    }
    const x=Math.max(0,Math.floor(Math.min(...boxes.map(b=>b.left)))-8);
    const y=Math.max(0,Math.floor(Math.min(...boxes.map(b=>b.top)))-8);
    const width=Math.min(innerWidth,Math.ceil(Math.max(...boxes.map(b=>b.right)))+8)-x;
    const height=Math.min(innerHeight,Math.ceil(Math.max(...boxes.map(b=>b.bottom)))+8)-y;
    if (width<35 || height<18 || width>1350 || height>(stage==='product'?390:170)) return null;
    return {clip:{x,y,width,height},boxes,box:boxes[stage==='submit'?1:0]};
  },{els,stage});
}

// A login overlay can appear while the model is thinking. Discard the old
// coordinates and wait in the same tab, even when the model said to stop.
async function interrupted(page,session,help=null,read=()=>session.gate(page)) {
  let reason=await read();
  if (!reason) return reason;
  const until=Date.now()+session.gateMs;
  let last;
  while (reason && Date.now()<until && !page.isClosed()) {
    if (help && (help.isClosed() || help.url()!=='about:blank' ||
        !await help.evaluate(()=>document.body.dataset.choice==='go'))) throw changed();
    if (reason!==last) {
      await session.handoff(page,reason);
      last=reason;
    }
    await page.waitForTimeout(450).catch(()=>{});
    if (page.isClosed()) break;
    const next=await read().catch(error=>{
      if (error.cua) throw error;
      // A navigation can destroy the old execution context before the next
      // document commits. Keep the previous restriction until proven clear.
      return last;
    });
    if (next!==undefined) reason=next;
  }
  if (reason || page.isClosed()) throw Object.assign(changed(),{cua:last || reason});
  return last;
}

// A position-based selector can reveal a newly inserted sibling while the
// original controls are hidden. Mark only the handles we just validated.
async function captureControls(page,els,stage,view) {
  const attr='data-zhizao-clip-'+randomBytes(16).toString('hex');
  const approved='html body ['+attr+']';
  const css='html,body{background:white!important} body,body *{visibility:hidden!important} '+
    approved+','+approved+' *{visibility:visible!important} '+
    'input::placeholder{color:transparent!important;-webkit-text-fill-color:transparent!important} '+
    // Many sites paint the search frame on its (redacted) parent. Keep the
    // shape of the actual input legible, without changing its hit box.
    'input:not([type=submit]){color:transparent!important;-webkit-text-fill-color:transparent!important;'+
    'background:#f1f7fc!important;outline:2px solid #1b6094!important;outline-offset:-2px!important;'+
    'text-shadow:none!important;box-shadow:none!important;caret-color:transparent!important}';
  try {
    await page.evaluate(({els,attr})=>{for (const el of els) el.setAttribute(attr,'');},{els,attr});
    const png=await page.screenshot({type:'png',scale:'css',clip:view.clip,style:css,caret:'hide',timeout:4000});
    const same=await page.evaluate(({els,attr})=>{
      const marked=document.querySelectorAll('['+attr+']');
      return marked.length===els.length && els.every(el=>el.isConnected && el.hasAttribute(attr));
    },{els,attr});
    if (!same || JSON.stringify(await viewport(page,els,stage))!==JSON.stringify(view)) throw moved();
    return png;
  } finally {
    await page.evaluate(({els,attr})=>{
      for (const el of [...els,...document.querySelectorAll('['+attr+']')]) el.removeAttribute(attr);
    },{els,attr}).catch(()=>{});
  }
}

async function verifySearchControls(page,platform,els,target) {
  const fresh=await controls(page,platform);
  if (!fresh) {
    // Never reinterpret a button whose purpose was changed in place.
    if (await target.evaluate(el=>el.isConnected)) throw changed();
    throw moved();
  }
  try {
    if (!await page.evaluate(({before,after})=>before.every((el,i)=>el===after[i]),
        {before:els,after:fresh})) throw moved();
  } finally { for (const el of fresh) await el.dispose().catch(()=>{}); }
}

async function verifyProductControl(target,session) {
  if (await target.evaluate(visibleProduct,{title:session.product.title,validate:true})) return;
  // A detached card can be relocated by its original product ID. A live
  // control repurposed for a transaction may never be treated as that card.
  if (!await target.evaluate(el=>el.isConnected)) throw moved();
  throw changed();
}

async function act(page,stage,els,query,session,renew=true) {
  const start=page.url(), target=els[stage==='submit'?1:0];
  await interrupted(page,session);
  if (page.url()!==start) throw changed();
  const view=await viewport(page,els,stage);
  if (!view) throw moved();
  const {clip,box}=view;
  const png=await captureControls(page,els,stage,view);
  if (await interrupted(page,session) || png.length>1024*1024 || page.url()!==start) throw changed();
  if (stage!=='product') await verifySearchControls(page,session.platform,els,target);
  else await verifyProductControl(target,session);
  const decision=await session.decide({event:'vision',platform:session.platform,stage,
    width:png.readUInt32BE(16),height:png.readUInt32BE(20),png:png.toString('base64')});
  const lost=await interrupted(page,session);
  if (decision?.action==='recapture') {
    if ((stage==='focus' || stage==='submit') && !lost && page.url()===start &&
        decision.event==='action' && decision.x===0 && decision.y===0 && Object.keys(decision).length===4)
      throw moved();
    throw changed();
  }
  if (decision?.action==='stop') {
    // The local controller alone may explicitly offer help. A malformed
    // response, a model stop on its own or a stale frame must stay terminal.
    if (!lost && page.url()===start && decision.event==='action' && decision.handoff===true &&
        decision.x===0 && decision.y===0 && Object.keys(decision).length===5) {
      if (stage==='focus') return manualRead(page,{platform:session.platform},session,false,{stage,els,query});
      throw Object.assign(changed(),{handoff:true,visualStage:stage});
    }
    throw Object.assign(new Error('Visual stop'),{cua:'cua_stopped'});
  }
  const {x,y}=decision || {};
  if (decision?.event!=='action' || decision.action!=='click' || !Number.isSafeInteger(x) ||
      !Number.isSafeInteger(y) || x<0 || y<0 || x>=clip.width || y>=clip.height ||
      page.url()!==start) throw changed();
  if (lost && renew) return act(page,stage,els,query,session,false);
  if (lost) throw changed();
  const point={x:clip.x+x,y:clip.y+y};
  // An invalid model decision is not evidence that the page moved.
  if (point.x<box.x || point.x>=box.right || point.y<box.y || point.y>=box.bottom) throw changed();
  if (stage!=='product') await verifySearchControls(page,session.platform,els,target);
  else await verifyProductControl(target,session);
  const valid=await page.evaluate(({target,point,field,query,stage})=>{
    const at=document.elementFromPoint(point.x,point.y);
    if (!target.isConnected) return 'moved';
    if (target.disabled || at?.closest('iframe,[role=dialog],input[type=password]')) return false;
    if (stage!=='product' && (stage==='focus'?field.value!==query.value:field.value!==query)) return false;
    if (!target.contains(at)) return 'moved';
    if (stage==='product') {
      const link=target.closest('a');
      return !!link && link.href===query && !link.hasAttribute('download') && at.closest('a')===link &&
        !at.closest('button,input,select,[role=button],[contenteditable]');
    }
    if (at.closest('a') || !['text','search'].includes(field.type) || field.readOnly || field.disabled) return false;
    return true;
  },{target,point,field:els[0],query,stage});
  if (valid==='moved') throw moved();
  if (!valid) throw changed();
  if (stage==='submit') {
    // Only a fresh main document can satisfy this search. A second popup
    // (or a pre-existing result with the same keyword) must not win a race.
    session.submission={existing:new Set(page.context().pages()),received:session.beginManual()};
  }
  if (stage==='submit' || stage==='product')
    session.starts=session.watchDestination?.(page,new Set(page.context().pages()));
  // An uncertain dispatch must never become a retry of an already sent click.
  await page.mouse.click(point.x,point.y).catch(()=>{throw changed();});
}

// Waiting for a public control to mount, settle or become visible does not
// consume click retries. Keep the initial search value in the renderer and
// abandon the read if the user edits it while the page is being observed.
async function stableSearch(page,stage,session,query) {
  const home=new URL(sites[session.platform].home);
  const permitted=()=>{
    const u=new URL(page.url());
    return u.origin===home.origin && !u.username && !u.password &&
      (u.pathname==='/' || session.platform==='Taobao' && u.pathname==='/index.htm');
  };
  const wait=session.homeWait;
  wait.reset();
  const start=Date.now();
  let baseline=query, prefill, edits, last, pair, gate, until=Infinity, scroll=false;
  try {
    while (!page.isClosed() && Date.now()<until) {
      const reason=await session.gate(page).catch(e=>{if (e.cua) throw e;return undefined;});
      if (reason) {
        if (reason!==gate) {
          await session.handoff(page,reason);
          until=Date.now()+session.gateMs;
        }
        gate=reason;
        last=null;
        await page.waitForTimeout(400);
        continue;
      }
      if (reason===undefined) {await page.waitForTimeout(150);continue;}
      if (gate && gate!=='home_blocked') {
        wait.reset();
        until=Infinity;
        gate=undefined;
      }
      const url=page.url();
      const approved=permitted();
      if (approved && query===undefined && !edits) {
        // The button may mount after a person has begun typing. Never
        // reinterpret their input as a site-supplied recommendation.
        edits=await page.evaluateHandle(platform=>{
          const selector=platform==='Taobao'?
            'input#q,input[name="q"],#search input[type=search],#J_Search input[type=search]':
            'input#key,#search input[name="keyword"],#search input[type=search]';
          const state={changed:false};
          const values=new WeakMap();
          state.edited=()=>{
            for (const el of document.querySelectorAll(selector)) {
              if (!['text','search'].includes(el.type) || el.closest('a,iframe,[role=dialog]') ||
                  !el.getClientRects().length || !el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) continue;
              if (values.has(el) && values.get(el)!==el.value) state.changed=true;
              values.set(el,el.value);
            }
            return state.changed;
          };
          const observe=e=>{
            if (e.isTrusted && ['text','search'].includes(e.target?.type) && e.target.matches(selector))
              state.changed=true;
          };
          document.addEventListener('input',observe,true);
          state.stop=()=>document.removeEventListener('input',observe,true);
          return state;
        },session.platform);
      }
      if (edits) {
        const dirty=await edits.evaluate(state=>state.edited()).catch(()=>null);
        if (dirty) throw changed();
        if (dirty===null) {
          // The user may have refreshed this tab to dismiss an interruption.
          // Never accept a new nonempty value as the previous recommendation.
          if (prefill && baseline===prefill) throw changed();
          await edits.dispose().catch(()=>{});
          edits=undefined;
          baseline={value:''};
          last=null;
          continue;
        }
      }
      const els=approved?await controls(page,session.platform).catch(()=>null):null;
      let keep=false;
      try {
        if (els && baseline===undefined) {
          prefill=await els[0].evaluateHandle(el=>({value:el.value}));
          baseline=await prefill.evaluate(data=>!data.value)?{value:''}:prefill;
        }
        if (els && !await els[0].evaluate((el,{stage,baseline})=>
            el.value===(stage==='focus'?baseline.value:baseline),{stage,baseline}).catch(()=>false)) throw changed();
        const signals=approved?await page.evaluate(inspectStatus,{controls:els || []}).catch(()=>null):{};
        if (!signals || page.url()!==url) {last=null;await page.waitForTimeout(150);continue;}
        const view=els && !signals.overlay && !signals.fault && await viewport(page,els,stage).catch(()=>null);
        if (view) {
          const stamp=JSON.stringify(view);
          // Same coordinates on two animation frames do not prove the nodes
          // are stable. A hydrating homepage can replace the entire form.
          if (last===stamp && Date.now()-start>=(query===undefined?650:150) &&
              await pair?.evaluate((before,after)=>before.every((el,i)=>el===after[i]),els).catch(()=>false) &&
              !await session.gate(page)) {
            keep=true;
            return els;
          }
          await pair?.dispose().catch(()=>{});
          pair=await page.evaluateHandle(nodes=>nodes,els).catch(()=>null);
          last=stamp;
        } else {
          last=null;
          if (els && !scroll && !signals.overlay && !signals.fault) {
            scroll=true;
            await els[0].evaluate(el=>{
              const b=el.getBoundingClientRect();
              if (b.top<0 || b.left<0 || b.bottom>innerHeight || b.right>innerWidth)
                el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
            }).catch(()=>{});
          }
        }
        if (!gate) {
          const guard=async()=>!page.isClosed() && permitted() && page.url()===url &&
            !await session.gate(page).catch(()=>true);
          const decision=await wait.check(page,guard,signals,els || []);
          if (decision==='recheck') continue;
          if (decision==='handoff' && !page.isClosed() && !await session.gate(page)) {
            gate='home_blocked';
            until=Date.now()+session.gateMs;
            await session.handoff(page,'page_interrupted');
          }
        }
      } finally {
        if (els && !keep) for (const el of els) await el.dispose().catch(()=>{});
      }
      await page.waitForTimeout(gate?350:180);
    }
    throw Object.assign(changed(),{cua:gate==='home_blocked'?'page_interrupted':gate || 'browser_unavailable'});
  } finally {
    await pair?.dispose().catch(()=>{});
    await edits?.evaluate(state=>state.stop()).catch(()=>{});
    await edits?.dispose().catch(()=>{});
    await prefill?.dispose().catch(()=>{});
  }
}

async function searchAct(page,stage,els,query,session) {
  return locate(page,session,async attempt=>{
    if (attempt || stage==='submit' && session.homeWait) {
      const fresh=session.homeWait?await stableSearch(page,stage,session,query):await controls(page,session.platform);
      if (!fresh) throw moved();
      const old=els.splice(0,els.length,...fresh);
      for (const el of old) await el.dispose().catch(()=>{});
      // Keep the original prefill handle inside the browser. Reacquiring a
      // control must not turn edits made by a person into a new prefill.
      if (!await els[0].evaluate((el,{stage,query})=>
          el.value===(stage==='focus'?query.value:query),{stage,query})) throw changed();
    }
    await act(page,stage,els,query,session);
  });
}

async function search(page,row,session) {
  const site=sites[row.platform];
  await session.firstDocument(page,site.home,16000);
  const opened=Date.now();
  let gate,until=Infinity,els;
  if (row.visualWait) {
    session.homeWait=watcher({home:true,visualWait:true,platform:row.platform,notify:session.notify,
      decide:session.decide,waitMs:session.waitMs,observeMs:session.observeMs});
    els=await stableSearch(page,'focus',session);
  }
  while (!els && !page.isClosed() && Date.now()<until) {
    const url=new URL(page.url());
    let reason=await session.gate(page);
    if (!reason && url.origin===new URL(site.home).origin) {
      els=await controls(page,row.platform).catch(()=>null);
      if (els && Date.now()-opened>650) break;
      if (els) for (const el of els) await el.dispose();
      els=null;
    }
    if (!reason && !gate && Date.now()-opened>5500) reason='page_interrupted';
    if (reason && reason!==gate) {
      if (!gate) until=Date.now()+session.gateMs;
      gate=reason;
      await session.handoff(page,reason);
    }
    await page.waitForTimeout(gate?500:200);
  }
  if (!els || page.isClosed()) throw Object.assign(changed(),{cua:gate || 'browser_unavailable'});
  try {
    // A site may prefill a recommended query. Keep it in the renderer only and
    // never overwrite a change made while the model was locating the control.
    const prefill=await els[0].evaluateHandle(el=>({value:el.value}));
    try {
      // Only an empty baseline can survive a full reload. A nonempty value
      // remains a page-local handle, never reconstructed from a different DOM.
      const initial=await prefill.evaluate(before=>!before.value)?{value:''}:prefill;
      await searchAct(page,'focus',els,initial,session);
      if (await interrupted(page,session) || !await els[0].evaluate((el,before)=>el===document.activeElement &&
          ['text','search'].includes(el.type) && (!el.value || el.value===before.value) &&
          !el.readOnly && !el.disabled,initial)) throw changed();
      if (await els[0].evaluate(el=>!!el.value)) await page.keyboard.press('Control+a');
      if (!await els[0].evaluate((el,before)=>el===document.activeElement &&
          ['text','search'].includes(el.type) && !el.readOnly && !el.disabled &&
          (!el.value || (el.value===before.value && el.selectionStart===0 && el.selectionEnd===el.value.length)),
          initial)) throw changed();
    } finally { await prefill.dispose().catch(()=>{}); }
    await page.keyboard.insertText(row.query);
    if (await els[0].inputValue()!==row.query) throw changed();
    await searchAct(page,'submit',els,row.query,session);
  } finally { for (const el of els) await el.dispose().catch(()=>{}); }
}

// Keep the exact screened link. A legible title can identify a product even
// when the thumbnail is only a dimension table, swatch or parts diagram.
function visibleProduct(el,{title,remembered,validate}) {
  const link=el.closest('a');
  if (!link || !link.isConnected || link.hasAttribute('download') ||
      link.closest('[role=dialog],button,iframe,[contenteditable]')) return null;
  const controls='a a,button,input,iframe,select,textarea,[role=button],[contenteditable],[data-action]';
  const normal=s=>s?.replace(/\s+/g,'').toLowerCase() || '';
  const wanted=normal(title);
  const good=n=>{
    if (n.closest('a')!==link || n.closest(controls) || n.querySelector(controls)) return false;
    const b=n.getBoundingClientRect(), css=getComputedStyle(n);
    if (b.width<20 || b.height<10 || b.width>1300 || b.height>370 ||
        css.visibility!=='visible' || css.opacity==='0') return false;
    if (n.matches('img')) {
      if (!n.complete || n.naturalWidth<35 || n.naturalHeight<30 || b.width<35 || b.height<30) return false;
    } else {
      const label=normal(n.innerText);
      if (label.length<2 || !wanted || !(wanted===label ||
          (label.length>=4 && wanted.includes(label))) ||
          /加购|购物车|支付|立即购买|下单|收藏|领券/.test(label)) return false;
    }
    const hit=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
    return n.contains(hit) && hit.closest('a')===link && !hit.closest(controls);
  };
  if (validate) return good(el);
  const heading=[...link.querySelectorAll('h1,h2,h3,[class*="title" i],[class*="p-name" i]')]
    .find(n=>!n.childElementCount && normal(n.innerText)===wanted && good(n));
  if (heading) return heading;
  if (remembered) return good(el)?el:null;
  // Include nonstandard inline tags if and only if the actual visible label
  // belongs to the title returned for this exact card.
  const images=[...link.querySelectorAll('img')].sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight);
  const labels=[...link.querySelectorAll('h1,h2,h3,[class*="title" i],[class*="p-name" i],span,em,b,strong,div,p')];
  return images.find(good) || labels.find(good) || (!link.childElementCount && good(link)?link:null);
}

async function product(page,row,session) {
  await interrupted(page,session);
  const reference=session.product;
  if (!reference || reference.url!==row.url || reference.page!==page || reference.source!==page.url()) throw changed();
  const attempt=async (element,remembered)=>{
    const href=await element.evaluate(n=>n.isConnected && n.closest('a')?.href).catch(()=>null);
    if (!href || session.canonical(href,row.platform)!==row.url) return false;
    if (!remembered) {
      // Keep the original scroll position when its card is still on screen.
      await element.evaluate(el=>{
        const b=el.getBoundingClientRect();
        if (b.top<0 || b.bottom>innerHeight || b.left<0 || b.right>innerWidth)
          el.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
      });
    }
    const handle=await element.evaluateHandle(visibleProduct,{title:reference.title,remembered}).catch(()=>null);
    if (!handle) return false;
    try {
      const target=handle.asElement();
      if (!target || !await viewport(page,[target],'product')) return false;
      await act(page,'product',[target],href,session);
      return true;
    } finally { await handle.dispose().catch(()=>{}); }
  };
  if (reference.image && await attempt(reference.image,true)) return;
  const links=await page.$$(sites[row.platform].links);
  try {
    for (const link of links) if (await attempt(link,false)) return;
    throw moved();
  } finally { await Promise.all(links.map(link=>link.dispose().catch(()=>{}))); }
}

// Only a trusted click on our local prompt may open the previously observed
// product directly. The browser checks a fresh main-frame response after each
// attempt, including a return from login. The prompt survives redirects.
async function confirmedProduct(page,help,row,session,until) {
  const saved=session.product;
  if (saved?.page!==page || saved.url!==row.url || session.canonical(saved.url,row.platform)!==row.url)
    throw changed();
  const navigated=session.beginManual();
  const detail=await page.context().newPage();
  let handedOver=false;
  try {
    // Confirmation authorizes one navigation. A delayed response is not a
    // wrong product. Keep the local skip/close controls live during the wait.
    let settled=false;
    const opening=session.firstDocument(detail,saved.url,12000).catch(()=>{}).finally(()=>{settled=true;});
    while (!settled && !detail.isClosed() && !page.isClosed() && !help.isClosed() &&
           help.url()==='about:blank' && Date.now()<until) {
      if (await help.evaluate(()=>document.body.dataset.choice==='skip')) throw changed();
      await Promise.race([opening,new Promise(resolve=>setTimeout(resolve,180))]);
    }
    if (!settled || page.isClosed()) throw changed();
    let lastGate, mismatch, stable;
    while (!detail.isClosed() && !help.isClosed() && help.url()==='about:blank' && Date.now()<until) {
      if (await help.evaluate(()=>document.body.dataset.choice==='skip')) throw changed();
      const url=detail.url();
      let reason;
      try { reason=await session.gate(detail); }
      catch(error) {
        if (error.cua==='unexpected_destination') break;
        await detail.waitForTimeout(150).catch(()=>{});
        continue;
      }
      if (reason) {
        if (reason!==lastGate) await session.handoff(detail,reason);
        lastGate=reason;
        mismatch=stable=undefined;
      } else if (detail.url()===url && navigated(detail) && session.expected(url)) {
        stable??=Date.now();
        if (Date.now()-stable>=600) {
          handedOver=true;
          return detail;
        }
        mismatch=undefined;
      } else {
        stable=undefined;
        mismatch??=Date.now();
        if (Date.now()-mismatch>=1600) break;
      }
      await detail.waitForTimeout(200).catch(()=>{});
    }
    if (lastGate) throw Object.assign(changed(),{cua:lastGate});
    if (help.isClosed() || help.url()!=='about:blank') throw changed();
    await help.evaluate(()=>{
      document.querySelector('#instruction').textContent=
        '未能确认打开的是这件商品，未读取其他页面。可以重新打开原商品，或选「稍后再查」保留进度。';
      document.querySelector('#go').disabled=false;
    });
    await help.bringToFront();
    return null;
  } finally {
    if (!handedOver) await detail.close().catch(()=>{});
  }
}

// Never infer consent from focus alone. Keep the original prefill and the
// trusted-click proof in the renderer, without a binding on the shopping page.
async function manualFocus(page,help,session,{els,query},source,until) {
  const [field,button]=els;
  const check=async()=>{
    if (page.isClosed() || page.url()!==source) throw changed();
    const fresh=await controls(page,session.platform);
    if (!fresh) throw changed();
    try {
      if (!await page.evaluate(({els,fresh,query})=>els.every((e,i)=>e===fresh[i] &&
          e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) &&
          els[0].value===query.value,{els,fresh,query}) || !await viewport(page,els,'focus')) throw changed();
    } finally { for (const el of fresh) await el.dispose().catch(()=>{}); }
  };
  await check();
  const proof=await field.evaluateHandle((el,{button,query})=>{
    let point;
    function record(e) {
      if (e.isTrusted && e.detail>0 && e.button===0 && (!e.pointerType || e.pointerType==='mouse') &&
          e.target===el && document.activeElement===el && el.value===query.value &&
          document.elementFromPoint(e.clientX,e.clientY)===el) point={x:e.clientX,y:e.clientY};
    }
    el.addEventListener('click',record,true);
    return {
      read(reset) {
        if (reset) point=null;
        if (!el.isConnected || !button.isConnected || el.value!==query.value) return 'changed';
        if (!point) return 'waiting';
        return document.activeElement===el && document.elementFromPoint(point.x,point.y)===el?'clicked':'changed';
      },
      dispose(){el.removeEventListener('click',record,true);},
    };
  },{button,query});
  try {
    if (help.isClosed() || help.url()!=='about:blank' ||
        !await help.evaluate(()=>document.body.dataset.choice==='go')) throw changed();
    await help.close();
    await page.bringToFront();
    while (!page.isClosed() && Date.now()<until) {
      const gated=await interrupted(page,session);
      if (page.url()!==source) throw changed();
      const state=await proof.evaluate((p,reset)=>p.read(reset),gated);
      if (state==='changed') throw changed();
      if (state==='clicked') {
        await check();
        if (await interrupted(page,session) || page.url()!==source ||
            await proof.evaluate(p=>p.read(false))!=='clicked') throw changed();
        return;
      }
      await page.waitForTimeout(150);
    }
    throw changed();
  } finally {
    await proof.evaluate(p=>p.dispose()).catch(()=>{});
    await proof.dispose().catch(()=>{});
  }
}

// Instructions live in a separate, local tab. The marketplace never receives
// a binding, an injected control, or the ability to tell us to resume.
async function manualRead(page,row,session,redirected=false,assist=null) {
  const source=page.url();
  const help=await page.context().newPage();
  const until=Date.now()+session.gateMs;
  let popup;
  const capture=p=>{popup=p;};
  try {
    await help.setContent(`<!doctype html><html lang="zh-CN"><meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';form-action 'none';base-uri 'none'">
      <title>智造 · 需要协助完成采购检索</title>
      <style>body{font:17px/1.75 system-ui,sans-serif;background:#f4f7fa;color:#192f39}
      main{max-width:600px;margin:10vh auto;background:white;padding:36px;border-radius:20px}
      h1{font-size:25px}strong{display:block;background:#edf6f5;padding:14px;overflow-wrap:anywhere}
      button{font:inherit;padding:9px 16px;border:none;border-radius:10px;cursor:pointer;margin-right:12px}
      #go{background:#006860;color:white}</style>
      <main><h1>需要你协助完成这一次检索</h1>
      <p id="reason"></p>
      <p id="instruction"></p><strong></strong>
      <p id="note">点击下方按钮后，请在这个专用窗口完成操作。结果在新标签页打开也可以。系统识别到匹配页面后会自动继续，只读取商品信息，不下单。关闭这个提示页或原购物标签可暂缓检索。</p>
      <button id="go"></button><button id="skip">稍后再查</button></main></html>`);
    await help.evaluate(({platform,query,title,redirected,stage,reviewOptions})=>{
      const site=platform==='JD'?'京东':'淘宝';
      if (!stage && !redirected) document.querySelector('#reason').textContent='购物页面发生变化，已重新定位 3 次。自动点击已停止。';
      if (title) {
        document.querySelector('h1').textContent='确认打开'+site+'商品';
        if (redirected) document.querySelector('#reason').textContent='商品页跳转后，未能确认原商品。已停止自动点击。';
        document.querySelector('#note').textContent=reviewOptions?
          '核对原商品后，系统会按工程要求选择可见款式，读取参数并复核。无需复制网址或再次搜索。不会加购或下单。':
          '系统会在专用窗口打开原商品，核对商品身份后自动继续。无需复制网址或再次搜索。只读商品信息，不下单。';
      }
      document.querySelector('#instruction').textContent=title?
        '请确认要继续查看这件商品。':'请在原页面搜索下方完整关键词，可先复制。';
      document.querySelector('strong').textContent=title || query;
      document.querySelector('#go').textContent=title?'打开这件商品并继续':'转到'+site+'手动操作';
      if (stage==='focus') {
        document.querySelector('h1').textContent='请帮忙点一下'+site+'搜索框';
        document.querySelector('#reason').textContent='未能确认搜索框，系统尚未输入或提交关键词。';
        document.querySelector('#instruction').textContent='返回原页面后，用鼠标点一下搜索框即可。无需打字，系统会自动输入关键词并继续搜索。';
        document.querySelector('strong').remove();
        document.querySelector('#note').textContent='如需登录或验证，请先按网站提示操作。关闭原购物标签可暂缓检索。';
        document.querySelector('#go').textContent='我来点搜索框';
      } else if (stage==='submit') {
        document.querySelector('#reason').textContent='未能确认搜索按钮，系统已输入关键词，尚未提交。';
        document.querySelector('#instruction').textContent='请在原页面核对下方关键词，点击搜索按钮即可。';
      } else if (stage==='product') {
        document.querySelector('#reason').textContent='未能确认商品卡片上的点击位置，系统尚未打开商品。';
      }
      document.addEventListener('click',event=>{
        if (event.isTrusted && event.target.matches('button:enabled')) {
          document.body.dataset.choice=event.target.id;
          document.querySelector('#go').disabled=true;
        }
      });
    },{platform:row.platform,query:row.url?'':row.query,title:session.product?.title,redirected,stage:assist?.stage,
      reviewOptions:Boolean(row.visualSKU)});
    await session.handoff(help,assist?.stage==='focus'?'cua_focus_help':assist?'cua_visual_help':
      redirected?'page_interrupted':'cua_handoff');
    while (!page.isClosed() && !help.isClosed() && help.url()==='about:blank' && Date.now()<until) {
      const choice=await help.evaluate(()=>document.body.dataset.choice).catch(()=>'skip');
      if (choice==='skip') throw changed();
      if (choice==='go') {
        if (assist || row.url) {
          const blocked=await interrupted(page,session,help);
          // A redirect prompt may outlive the original click. Never turn
          // consent given during a restriction into a second product request.
          if (blocked && row.url) throw Object.assign(changed(),{cua:blocked});
          if (page.url()!==source || help.isClosed() || help.url()!=='about:blank' ||
              !await help.evaluate(()=>document.body.dataset.choice==='go')) throw changed();
        }
        if (assist?.stage==='focus') return await manualFocus(page,help,session,assist,source,until);
        if (row.url) {
          await help.evaluate(()=>{delete document.body.dataset.choice;});
          const detail=await confirmedProduct(page,help,row,session,until);
          if (detail) {
            // A trusted local confirmation and a fresh response for the exact
            // item restore only option review. Never re-enable general clicks.
            if (!redirected && row.visualSKU)
              session.notify({event:'confirmed_product',platform:row.platform,url:row.url});
            return detail;
          }
          continue;
        }
        const context=page.context();
        const existing=new Set(context.pages());
        const navigated=session.beginManual();
        page.on('popup',capture);
        await help.close();
        await page.bringToFront();
        // A search may open a tab without an opener, or a second popup may
        // cover the first. Check only the source and newly opened tabs in
        // this dedicated context, with a fresh matching main-frame response.
        let lastGate;
        while (Date.now()<until) {
          if (page.isClosed()) throw Object.assign(changed(),{cua:lastGate || 'cua_target_changed'});
          for (const candidate of context.pages()) {
            if (candidate!==page && existing.has(candidate)) continue;
            if (!candidate.isClosed() && navigated(candidate) && session.expected(candidate.url()))
              return candidate;
          }
          const current=popup && !popup.isClosed()?popup:page;
          const url=current.url();
          if (url!=='about:blank') {
            const reason=await session.gate(current);
            // A different query or item cannot satisfy the request. Do not
            // wait indefinitely on a results page the user thinks is done.
            if (!reason && current.url()===url && url!==source && !session.expected(url) &&
                (new URL(url).hostname===sites[row.platform].results || session.canonical(url,row.platform)))
              throw changed();
            if (reason && reason!==lastGate) await session.handoff(current,reason);
            lastGate=reason;
          }
          await page.waitForTimeout(300);
        }
        if (lastGate) throw Object.assign(changed(),{cua:lastGate});
        break;
      }
      await page.waitForTimeout(200);
    }
    throw changed();
  } catch (error) {
    if (error.cua) throw error;
    throw changed();
  } finally {
    page.off('popup',capture);
    await help.close().catch(()=>{});
  }
}

// Chromium can suspend an evaluation on the source document until the first
// response commits. Skip that read for pending same-tab requests. If a request
// starts during the read, keep only one in flight and keep polling its timing.
function sourceGate(page,session) {
  let reading;
  return async()=>{
    const hint=session.starts?.find('target');
    if (hint && !hint.finished && (!hint.page || hint.page===page)) return null;
    reading??=session.gate(page).catch(()=>undefined).finally(()=>{reading=undefined;});
    let timer;
    try {
      return await Promise.race([reading,new Promise(resolve=>{timer=setTimeout(resolve,150);})]);
    } finally {clearTimeout(timer);}
  };
}

async function navigate(page,row,session) {
  session={...session,platform:row.platform,retries:0};
  const site=sites[row.platform];
  let popup;
  const capture=p=>{popup=p;};
  page.on('popup',capture);
  try {
    await page.bringToFront();
    const existing=new Set(page.context().pages());
    const source=page.url();
    try {
      if (row.url) await locate(page,session,()=>product(page,row,session));
      else await search(page,row,session);
    } catch (error) {
      if (!error.handoff || page.isClosed()) throw error;
      return await manualRead(page,row,session,false,error.visualStage?{stage:error.visualStage}:null);
    }
    // A successful click may spend several seconds awaiting the first
    // document response. Do not resubmit the query or click the card twice.
    const commitMs=row.visualWait?(session.commitWaitMs??13000):2500;
    const readSource=sourceGate(page,session);
    let since=Date.now(),until=since+commitMs,progress=false,slow=false,blocked;
    for (;;) {
      // A submitted click can trigger an in-place gate without any request.
      // Keep watching that one click, including popups that arrive after the
      // gate clears. Never classify this as a failed redirect or click again.
      const current=page.url();
      let unconfirmed=false;
      if (!page.isClosed() && (row.url?current===source:new URL(current).origin===new URL(site.home).origin)) {
        const reason=await interrupted(page,session,null,readSource);
        if (reason) {
          blocked=reason;
          since=Date.now();
          until=since+commitMs;
        } else unconfirmed=reason===undefined && page.url()===current;
      }
      // Only a fresh, matching main-document request can extend this wait.
      // Neither it nor a login redirect counts as proof of the destination.
      const hint=session.starts?.find('target'),now=Date.now();
      if (hint) {
        if (hint.page?.isClosed()) throw changed();
        if (!progress && now-since>=Math.min(2000,commitMs/2)) {
          session.notify({event:'progress',platform:row.platform,stage:row.url?'waiting_product':'waiting_listings'});
          progress=true;
        }
        if (hint.finished) until=Math.max(since+commitMs,hint.finished+1500);
        else if (!slow) {
          until=since+commitMs+session.waitMs;
          if (now>=until) {
            slow=true;
            until=now+session.gateMs;
            await session.handoff(hint.page || page,'page_interrupted');
          }
        }
      }
      // A navigation in progress can invalidate the source execution context.
      // Account for its pending response before failing a missing gate read.
      if (now>=until) {
        if (unconfirmed) throw Object.assign(changed(),{cua:blocked || 'cua_target_changed'});
        break;
      }
      if (row.url) {
        // Some shops open a second tab without an opener, or display an
        // unrelated pop-up alongside the item. Never adopt that other tab.
        const candidates=[page,...page.context().pages().filter(p=>!existing.has(p))];
        for (const p of candidates) {
          if (p.isClosed() || p.url()==='about:blank' || (p===page && p.url()===source)) continue;
          if (session.expected(p.url())) return p;
          if (await session.gate(p).catch(()=>null)) return p;
        }
        if (page.isClosed()) throw changed();
        await page.waitForTimeout(100);
        continue;
      }
      const {existing:before,received}=session.submission;
      const candidates=[page,...page.context().pages().filter(p=>!before.has(p))]
        .filter(p=>!p.isClosed() && p.url()!=='about:blank');
      const target=candidates.find(p=>session.expected(p.url()) && received(p));
      if (target) {
        if (!blocked && popup && popup!==target) await target.bringToFront().catch(()=>{});
        return target;
      }
      // A login or verification can open in its own tab. Ignore unrelated
      // promotions and keep waiting for the one already-submitted search.
      for (const p of candidates) {
        if (p===page && new URL(p.url()).origin===new URL(site.home).origin) continue;
        if (await session.gate(p).catch(()=>null)) return p;
      }
      if (page.isClosed()) throw changed();
      const u=new URL(page.url());
      if (u.hostname!==new URL(site.home).hostname && !session.expected(u.href)) break;
      await page.waitForTimeout(100);
    }
    if (blocked || slow) throw Object.assign(changed(),{cua:blocked || 'page_interrupted'});
    return row.url?await manualRead(page,row,session,true):page;
  } finally {
    session.starts?.stop();
    page.off('popup',capture);
  }
}

module.exports={navigate};
