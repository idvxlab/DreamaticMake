'use strict';

// An observation can change the wait policy. It cannot choose a destination,
// interact with a page, or turn a merchant's statement into a verified result.
const {randomBytes}=require('node:crypto');
const states=['loading','ready','empty','failed','obscured','unknown'];
// Unlike a login or a challenge, these end the platform session. A later
// repaint must not start an observation, model request or search behind it.
const terminalGate=reason=>reason==='account_abnormal' || reason==='restricted';

// Runs in Chrome. Mark only visible, allowlisted status text and public layout
// shapes. Reject an entire frame if the document changes during capture.
function inspectStatus(options) {
  const {tag,controls=[],detailRegions:specs}=options || {};
  // Once a public specs panel exists, don't let a neighbouring banner's
  // spinner or failed recommendation overrule it or enter its status image.
  // The landing and SKU observers still operate independently of this scope.
  const detailRegions=specs?.roots || specs;
  const ignored=specs?.excluded || 'form,header,footer,nav,aside,[contenteditable],[role=dialog],[class*="recommend" i],'+
    '[class*="comment" i],[class*="account" i],[class*="related" i],[class*="userInfo" i]';
  const scoped=detailRegions && [...document.querySelectorAll(detailRegions)].slice(0,60)
    .some(el=>!el.closest(ignored) && el.getClientRects().length);
  const relevant=el=>!detailRegions || !el.closest(ignored) && (!scoped || el.closest(detailRegions));
  const visible=el=>{
    if (!el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) return false;
    const b=el.getBoundingClientRect();
    if (b.width<3 || b.height<3 || b.right<0 || b.bottom<0 || b.left>=innerWidth || b.top>=innerHeight) return false;
    const top=document.elementFromPoint((Math.max(0,b.left)+Math.min(innerWidth,b.right))/2,
      (Math.max(0,b.top)+Math.min(innerHeight,b.bottom))/2);
    return top && (top===el || el.contains(top));
  };
  const found={busy:false,empty:false,missing:false,fault:false,overlay:false};
  const selected=[];
  const add=(el,kind)=>{
    if (tag && kind==='label' && el.hasAttribute(tag)) {
      // A spinner may put its short public loading label on the root itself.
      el.setAttribute(tag,kind);
      return;
    }
    if (tag && selected.length<52 && !el.hasAttribute(tag)) {
      el.setAttribute(tag,kind);
      selected.push(el);
    }
  };
  const blockers='[role=dialog],[aria-modal=true],dialog[open],[class*="popup" i],[class*="overlay" i],'+
    '[class*="modal" i],[class*="mask" i],[class*="poplayer" i]';
  const center=document.elementFromPoint(innerWidth/2,innerHeight/2);
  // A small promotion may cover only the search box, well away from the
  // viewport centre. Retain just the obstruction's redacted footprint.
  for (const control of controls) {
    if (!control?.isConnected) continue;
    const b=control.getBoundingClientRect();
    const hit=document.elementFromPoint(b.x+b.width/2,b.y+b.height/2);
    if (!hit || control.contains(hit) || hit.contains(control) || controls.some(el=>el.contains(hit))) continue;
    const cover=hit.closest('dialog,[role=dialog],div,section,aside') || hit;
    if (cover.contains(control) || cover.closest('form,[contenteditable]')) continue;
    found.overlay=true;
    add(cover,'overlay');
  }
  const layers=new Set([...document.querySelectorAll(blockers)].slice(0,40));
  for (let node=center;node && node!==document.body;node=node.parentElement)
    if (getComputedStyle(node).position==='fixed') layers.add(node);
  for (const el of layers) {
    const b=el.getBoundingClientRect();
    if (!visible(el) || b.width<100 || b.height<60 || !el.contains(center) && !el.matches('[aria-modal=true],dialog[open]')) continue;
    if (!el.matches('dialog,[role=dialog],[aria-modal=true]') && !['absolute','fixed'].includes(getComputedStyle(el).position)) continue;
    found.overlay=true;
    add(el,'overlay');
  }
  for (const el of [...document.querySelectorAll('[role=progressbar],[aria-busy=true],progress,'+
    '[class*="skeleton" i],[class*="spinner" i],[class*="loading" i]')].slice(0,70)) {
    if (!relevant(el) || !visible(el) || /(?:loaded|loading[-_]?(?:hide|end|finish|done)|lazyloading)/i.test(el.className)) continue;
    const b=el.getBoundingClientRect();
    if (b.bottom<42 && !el.matches('progress,[role=progressbar],[aria-busy=true]')) continue;
    found.busy=true;
    add(el,'shape');
  }
  // A CSS spinner may have no text, ARIA role or recognizable class.
  // Preserve its rotating border only. Never reveal text, graphics, controls
  // or decorative animations elsewhere on the page to the visual observer.
  const bars=new Map();
  for (const anim of document.getAnimations().slice(0,60)) {
    const el=anim.effect?.target;
    if (anim.playState!=='running' || anim.effect?.pseudoElement || !el?.matches('div,span,i,b') ||
        el.childNodes.length || el.closest('form,header,footer,nav,aside,a,button,[contenteditable],[role=button]') ||
        !relevant(el) || !visible(el)) continue;
    const w=el.offsetWidth,h=el.offsetHeight;
    if (detailRegions && w>=72 && h>=6 && h<=52 && w>=h*3) {
      const region=el.closest(detailRegions);
      // Some storefronts draw their placeholders with anonymous, empty
      // pulsing bars. Require an actual cluster in a public specs region.
      if (region && anim.effect.getTiming().iterations>1 &&
          anim.effect.getKeyframes().some(f=>'opacity' in f||'backgroundPositionX' in f||'backgroundPosition' in f)) {
        if (!bars.has(region)) bars.set(region,new Set());
        bars.get(region).add(el);
      }
    }
    if (Math.min(w,h)<14 || Math.max(w,h)>106 || Math.abs(w-h)>3) continue;
    const style=getComputedStyle(el);
    if (parseFloat(style.borderTopLeftRadius)<Math.min(10,w/3) ||
        !['Top','Left','Right','Bottom'].some(side=>parseFloat(style['border'+side+'Width'])>=1)) continue;
    const frames=anim.effect.getKeyframes();
    if (!frames.some(frame=>/rotate/i.test(frame.transform || '') || frame.rotate)) continue;
    found.busy=true;
    add(el,'ring');
  }
  for (const cluster of bars.values()) {
    if (cluster.size<2) continue;
    found.skeleton=found.busy=true;
    for (const el of cluster) add(el,'shape');
  }
  const walker=document.createTreeWalker(document.body || document.documentElement,NodeFilter.SHOW_TEXT);
  let n,limit=1000;
  while ((n=walker.nextNode()) && limit-->0) {
    const t=n.data.trim().replace(/\s+/g,' ');
    if (!t || t.length>110) continue;
    const key=/^(?:暂无搜索结果|没有找到(?:相关|符合|与.{0,80}相关的)商品|未找到相关宝贝|未找到相关商品|没有搜到相关宝贝|暂无相关商品)[！!。.]?$/.test(t)?'empty':
      /^(?:商品不存在|商品已下架|商品已失效|页面不存在|找不到该商品|该商品已下架)[！!。.]?$/.test(t)?'missing':
      /^(?:加载中|正在加载(?:中|商品|搜索结果|商品详情|数据)?|努力加载中|读取中|请稍候|请稍等|拼命加载中|loading)[.。…！! ]*$/i.test(t)?'busy':
      /^(?:加载失败|页面加载失败|网络错误|网络连接失败|请重试|重新加载|刷新重试|系统繁忙|网络开小差了|服务器错误|稍后再试|出错了)[！!。.]?$/.test(t)?'fault':null;
    const el=n.parentElement;
    if (!key || !el || !relevant(el) || !el.matches('div,p,span,li,section,main,h1,h2,h3,h4,strong,button,b,small,em,dd') ||
        el.closest('form,header,footer,nav,aside,[contenteditable],a,[class*="recommend" i]') || !visible(el)) continue;
    found[key]=true;
    // Only literal status words are allowed. A query, even when surrounded
    // by an otherwise public no-result message, is never included in pixels.
    if (el.childNodes.length===1 && !/与.+相关的/.test(t)) add(el,'label');
  }
  if (!tag) return found;
  if (!selected.length) return null;
  // Status words can sit at the edge of a viewport-wide row. Cropping around
  // the row centre can give the observer a completely blank frame.
  const label=selected.find(el=>el.getAttribute(tag)==='label');
  const anchor=selected.find(el=>el.getAttribute(tag)==='overlay') || label || selected[0];
  let box=anchor.getBoundingClientRect();
  if (anchor===label) {
    const range=document.createRange();
    range.selectNodeContents(label);
    const ink=range.getBoundingClientRect();
    if (ink.width>0 && ink.height>0) box=ink;
  }
  const centerX=box.left+box.width/2,centerY=box.top+box.height/2;
  const width=Math.min(innerWidth,768), height=Math.min(innerHeight,440);
  const x=Math.max(0,Math.min(innerWidth-width,Math.round(centerX-width/2)));
  const y=Math.max(0,Math.min(innerHeight-height,Math.round(centerY-height/2)));
  return {found,count:selected.length,clip:{x,y,width,height}};
}

async function snap(page,guard,controls,detailRegions) {
  const tag='data-zz-status-'+randomBytes(16).toString('hex');
  const scope='html body ['+tag+']';
  // Hide all private surfaces, images, generated text, canvases, controls,
  // interactive descendants and application-specific backgrounds. Retain
  // only the actual status labels, loading outlines and modal position.
  const style='html,body{background:white!important}body,body *{visibility:hidden!important;'+
    'background-image:none!important;-webkit-mask-image:none!important;color:transparent!important;'+
    '-webkit-text-fill-color:transparent!important;text-shadow:none!important;box-shadow:none!important}'+
    'body *::before,body *::after,body *::marker{visibility:hidden!important;content:none!important}'+
    scope+':is(div,span,p,li,dd,main,section,h1,h2,h3,h4,b,button,small,strong,em,progress,dialog){visibility:visible!important}'+
    'html body ['+tag+'="label"]{color:#122026!important;-webkit-text-fill-color:#122026!important;background:white!important}'+
    'html body ['+tag+'="shape"]{background-color:#dce3e8!important;outline:1px solid #80929d!important}'+
    'html body ['+tag+'="ring"]{visibility:visible!important;background:none!important;border-image:none!important;'+
      'outline:none!important;mask:none!important;filter:none!important;clip-path:none!important}'+
    'html body ['+tag+'="overlay"]{background-color:#dae2ed!important;outline:3px solid #455674!important;outline-offset:-4px!important}';
  try {
    if (!await guard()) return null;
    const view=await page.evaluate(inspectStatus,{tag,controls,detailRegions});
    if (!view || !await guard()) return null;
    const marker=await page.evaluateHandle(tag=>Array.from(document.querySelectorAll('['+tag+']'),
      el=>({el,text:el.getAttribute(tag)==='label'?el.textContent:null})),tag);
    try {
      const png=await page.screenshot({clip:view.clip,style,type:'png',scale:'css',caret:'hide',timeout:2500});
      if (png.length>1024*1024 || !await guard()) return null;
      const stable=await marker.evaluate((items,{tag,count})=>items.length===count &&
        items.every(({el,text})=>el.isConnected && el.hasAttribute(tag) &&
          (text===null || (el.childNodes.length===1 && el.textContent===text))),{tag,count:view.count});
      if (!stable || JSON.stringify(view.found)!==JSON.stringify(await page.evaluate(inspectStatus,{controls,detailRegions}))) return null;
      return {width:view.clip.width,height:view.clip.height,png:png.toString('base64')};
    } finally {await marker.dispose().catch(()=>{});}
  } catch {return null;}
  finally {
    await page.evaluate(tag=>document.querySelectorAll('['+tag+']').forEach(el=>el.removeAttribute(tag)),tag).catch(()=>{});
  }
}

function watcher({platform,home=false,product,notify,decide,visualWait,waitMs=15000,observeMs=3600}) {
  const stage=home?'home_wait':product?'detail_wait':'list_wait';
  const name=home?'waiting_home':product?'waiting_product':'waiting_listings';
  let announced=false,attempts=0,since=Date.now(),next=observeMs,limit=waitMs;
  let negativeAt=0,loading=false;
  const reset=()=>{
    since=Date.now();next=observeMs;limit=waitMs;
    negativeAt=0;loading=false;
  };
  // An empty placeholder can outlive the first render. Require continuous
  // evidence plus a checked frame, or the bounded wait when no crop is safe.
  // A loading observation can defer the result, never create one.
  const stableNegative=first=>Date.now()-first>=Math.min(3000,waitMs) &&
    (negativeAt>=first && !loading || Date.now()-since>=limit);
  const check=async(page,guard,signals,controls=[],detailRegions)=>{
    const elapsed=Date.now()-since;
    if (!announced && elapsed>=Math.min(2000,observeMs)) {
      announced=true;
      notify({event:'progress',platform,stage:name});
    }
    if (visualWait && attempts<2 && elapsed>=next && elapsed<limit &&
        (signals.busy || signals.overlay || signals.empty || signals.missing || signals.fault)) {
      if (!await guard()) return 'recheck';
      const start=Date.now();
      const shot=await snap(page,guard,controls,detailRegions);
      next=elapsed+Math.max(1000,observeMs);
      if (shot && await guard()) {
        attempts++;
        const result=await decide({event:'observe',platform,stage,...shot});
        // A slow model cannot consume the underlying page wait budget.
        since+=Date.now()-start;
        if (!await guard()) return 'recheck';
        const current=await page.evaluate(inspectStatus,{controls,detailRegions}).catch(()=>null);
        if (JSON.stringify(signals)!==JSON.stringify(current)) return 'recheck';
        const state=result?.event==='observation' && Object.keys(result).length===2 && states.includes(result.state)?
          result.state:'unknown';
        if ((signals.empty || signals.missing) && state==='empty') negativeAt=Date.now();
        if (state==='loading') {
          loading=true;
          limit=Math.max(limit,elapsed+waitMs);
        } else if (state==='empty') loading=false;
        if (state==='obscured' && signals.overlay || state==='failed' && signals.fault) return 'handoff';
        // A classifier may never declare success or no results.
        return 'recheck';
      }
    }
    return elapsed>=limit?'handoff':'poll';
  };
  return {check,reset,stableNegative};
}

module.exports={inspectStatus,watcher,terminalGate};
