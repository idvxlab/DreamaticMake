// Additional, opt-in evidence for engineering selection. The only input
// accepted from the study model is an index into a verified option list.
'use strict';

const {nonProduct,reviewVariants}=require('./market-sku.cjs');
const {inspectStatus}=require('./market-wait.cjs');
const {publicSections}=require('./market-sections.cjs');

const changed=()=>Object.assign(new Error('Study target changed'),{cua:'cua_target_changed'});
const privateText=/账户|账号|个人中心|收货|配送至|联系卖家|欢迎回来|收件人|手机号|手机号码|登录|密码|验证码|订单|cookie|token=|password=|https?:\/\/|\S+@\S+\.\S+|1\d{2}(?:\*{4}|\d{4})\d{4}/i;
const clean=(s,max)=>typeof s==='string' && !privateText.test(s) && s.length<=max && !!s.trim();
const optionSelector=[
  '[id^="choose-attr-"] .item','[class*="skuItem" i]',
  ':is([class*="sku" i],[id*="sku" i]) :is([class*="valueItem" i],[class*="skuValue" i],'+
    '[class*="propValue" i],[role=option],[role=radio],[data-vid],[data-value-id])',
].join(',');
const detailSelector=[
  '#description','#J_DivItemDesc','#J_ItemDesc','#detail-content','#J-detail-content','.detail-content',
  '[class*="descContent" i]','[class*="descriptionContent" i]','[class*="detailDesc" i]','#J_Desc',
  '[class*="descV8" i]','[class*="descContainer" i]','[class*="description--" i]',
  '[class*="productDetail" i]','[class*="itemDesc" i]','[class*="detailContent" i]','#detail .ssd-module',
].join(',');
const paramSelector=[
  '#J_AttrUL','#attributes','#parameter2','.p-parameter','.Ptable','#detail .parameter2',
  '#product-params','[class*="parameter" i]','[class*="attributes" i]','[class*="params" i]',
  '[class*="paramList" i]','[class*="attrList" i]','[class*="propsList" i]','[class*="BasicContent" i]',
].join(',');
const paramRows='tr,li,dd,[class*="paramItem" i],[class*="attrItem" i],[class*="propertyItem" i],[class*="propsItem" i]';
// “preview” commonly names a public model or dimension preview. Match
// review sections explicitly instead of excluding every preview as well.
const reviews='[class^="review" i],[class*=" review" i],[class*="-review" i],[class*="_review" i],'+
  '[class*="productReview" i],[class*="userReview" i],[class*="customerReview" i],[class*="itemReview" i]';
const detailExcluded='form,header,footer,nav,aside,[contenteditable],[role=dialog],[class*="recommend" i],'+
  '[class*="comment" i],[class*="account" i],[class*="related" i],[class*="userInfo" i],'+reviews;
const detailRegions={roots:detailSelector+','+paramSelector,excluded:detailExcluded};
const loadingLabel=/^(?:(?:正在)?(?:加载中?|读取中|请稍候|请稍等|loading)|正在加载(?:商品|搜索结果|商品详情|数据)|努力加载中|拼命加载中|加载失败|页面加载失败|网络错误|网络连接失败|刷新重试|重新加载|请重试|系统繁忙|网络开小差了|服务器错误|稍后再试|出错了)[.…。!！ ]*$/i;

const stale=Symbol('discard unsent detail');
const refreshing=Symbol('discard refreshing detail');

// An SPA may add a known details anchor or update its tracking tag while
// scrolling. Keep every other byte of the query, including SKU IDs. This
// never substitutes for the document, product, selection and evidence checks.
function sameDocumentUrl(source,current) {
  if (source===current) return true;
  const strip=raw=>{
    const u=new URL(raw);
    if (u.protocol!=='https:' || u.username || u.password || u.port ||
        !['item.taobao.com','detail.tmall.com','item.jd.com'].includes(u.hostname)) return null;
    if (u.hash && !/^#(?:detail|description|attributes|J_AttrUL|J_ItemDesc|J_DivItemDesc|J_Desc|detail-content|product-params)$/.test(u.hash))
      return null;
    const tags=u.searchParams.getAll('spm');
    if (tags.length>1 || tags.some(tag=>!/^[a-z0-9_.-]{1,128}$/i.test(tag))) return null;
    return u.origin+u.pathname+'?'+u.search.slice(1).split('&').filter(pair=>!pair.startsWith('spm=')).join('&');
  };
  const original=strip(source);
  return original!==null && original===strip(current);
}

// This handle stays in the renderer. A reload of the very same URL invalidates
// it. Never send a document marker, image URL or selector to the reviewer.
function publicDocument() {
  const root=document.documentElement;
  const images=new Map();
  const headings='#productTitle,.sku-name,[class*="skuName" i],[class*="mainTitle" i],[class*="productTitle" i]';
  function title(selector) {
    return [...document.querySelectorAll(selector)].filter(el=>el.getClientRects().length)
      .map(el=>(el.innerText || el.title || el.getAttribute('aria-label') || '').trim().replace(/\s+/g,' ').slice(0,180))
      .find(label=>label && !/我的账户|我的账号|收货地址|收件人|欢迎回来|登录名|个人中心|\S+@\S+|1\d{2}\*{4}\d{4}/.test(label));
  }
  return {images,valid:expected=>root.isConnected && root===document.documentElement &&
    (title(headings) || title('h1'))===expected};
}

async function exchange(ctx,payload,limit=0,stillCurrent) {
  await ctx.guard();
  if (stillCurrent && !await stillCurrent()) return stale;
  const reply=await ctx.decide({event:'study',platform:ctx.platform,...payload});
  if (reply?.event!=='study' || Object.keys(reply).length!==2 || !Number.isInteger(reply.index) ||
      reply.index < -1 || reply.index>=limit) throw changed();
  await ctx.guard();
  return reply.index;
}

// Only a loaded, visible public listing or description image from the
// platform's image hosts. No network fetches, whole-page screenshots or
// serialized source URLs. Recheck identity and bounds after the capture.
function imageBox(img,{card,offset,section,excluded}) {
  const b=img.getBoundingClientRect();
  const src=img.currentSrc;
  if (!img.isConnected || !img.complete || img.naturalWidth<60 || img.naturalHeight<50 ||
      b.width<60 || b.height<50 || !src || getComputedStyle(img).visibility!=='visible' ||
      img.closest('header,footer,nav,aside,form,[role=dialog],button,[class*="avatar" i],[class*="account" i],[class*="userInfo" i],[class*="recommend" i],[class*="comment" i]') ||
      !card && (!img.closest(section) ||
        img.closest('a,[role=link],[class*="customer" i],[class*="shopInfo" i],'+excluded)))
    return null;
  const u=new URL(src);
  if (u.protocol!=='https:' || u.username || u.password || u.port ||
      !/(^|\.)(alicdn\.com|taobaocdn\.com|tbcdn\.cn|360buyimg\.com|jdimg\.com)$/.test(u.hostname) ||
      /avatar|headpic|profile|qrcode|captcha|\/user\//i.test(u.pathname)) return null;
  const width=Math.min(Math.floor(b.width),card?336:1200,innerWidth);
  const height=Math.min(Math.floor(b.height-offset),card?320:820,innerHeight);
  const left=Math.max(0,Math.ceil(b.left+(b.width-width)/2));
  const top=Math.max(0,Math.ceil(b.top+(card?(b.height-height)/2:offset)));
  const w=Math.min(width,Math.floor(b.right)-left,innerWidth-left);
  const h=Math.min(height,Math.floor(b.bottom)-top,innerHeight-top);
  if (w<58 || h<48 || document.elementFromPoint(left+w/2,top+h/2)!==img) return null;
  const path=[];
  for (let n=img;n!==document.documentElement;n=n.parentElement)
    path.unshift(':nth-child('+([...n.parentElement.children].indexOf(n)+1)+')');
  return {clip:{x:left,y:top,width:w,height:h},selector:'html>'+path.join('>'),src};
}

async function imageCrop(page,img,ctx,index,card,offset=0) {
  await ctx.guard();
  const arg={card,offset,section:detailSelector,excluded:detailExcluded};
  const box=await img.evaluate(imageBox,arg).catch(()=>null);
  if (!box) return null;
  const style='html,body{background:white!important} body,body *,*::before,*::after{visibility:hidden!important} '+
    box.selector+'{visibility:visible!important}';
  const png=await page.screenshot({type:'png',scale:'css',clip:box.clip,style,caret:'hide',timeout:3000}).catch(()=>null);
  if (!png || png.length>1024*1024) return null;
  const after=await img.evaluate(imageBox,arg).catch(()=>null);
  if (JSON.stringify(after)!==JSON.stringify(box)) return null;
  if (!card && !await ctx.document.evaluate(({images},{el,src})=>{
    if (!el.isConnected || el.currentSrc!==src || images.has(el) && images.get(el)!==src) return false;
    images.set(el,src);
    return true;
  },{el:img,src:box.src}).catch(()=>false)) throw refreshing;
  return {index,width:png.readUInt32BE(16),height:png.readUInt32BE(20),png:png.toString('base64')};
}

async function screen(page,candidates,ctx) {
  const cards=candidates.slice(0,8).map(({url,title})=>({url,title}));
  if (cards.some(c=>!clean(c.title,180))) throw changed();
  const images=[];
  const links=await page.$$('a[href*="item.taobao.com/"] img,a[href*="detail.tmall.com/"] img,a[href*="item.jd.com/"] img');
  const retained=new Set();
  try {
    for (const img of links.slice(0,60)) {
      const href=await img.evaluate(n=>n.closest('a')?.href);
      const id=ctx.canonical(href,ctx.platform), index=cards.findIndex(c=>c.url===id);
      if (index<0 || images.some(f=>f.index===index)) continue;
      const frame=await imageCrop(page,img,ctx,index,true);
      if (frame && await img.evaluate(n=>n.closest('a')?.href)===href) {
        images.push(frame);
        // Keep this exact rendered item in this process only. Do not put a
        // DOM handle or a tracking URL in the model request or project log.
        if (ctx.remember) { ctx.remember(id,img); retained.add(img); }
      }
      if (images.length===cards.length) break;
    }
  } finally { await Promise.all(links.filter(el=>!retained.has(el)).map(el=>el.dispose().catch(()=>{}))); }
  await exchange(ctx,{stage:'screen',cards,images});
}

// A visible numeric item ID can identify a card, never a destination.
// Require native link semantics on the card/image path, a public main image
// and an unambiguous title. Bare data-id nodes or scripts are not targets.
function cardIdentity(img,platform) {
  const fields=platform==='JD'?['data-sku','data-skuid','data-sku-id']:
    ['data-item-id','data-itemid','data-auction-id','data-nid'];
  const selector=fields.map(k=>'['+k+']').join(',');
  const container=img.closest(selector),link=img.closest('[role=link],a:not([href])');
  if (!container || !link || !container.contains(link) || !container.isConnected ||
      !container.matches('article,li,div,a') || container.querySelector(selector) ||
      img.closest('[href],button,input,select,form,iframe,nav,header,footer,aside,[role=button],[role=dialog],'+
        '[contenteditable],[onclick],[onmousedown],[onmouseup],[onpointerdown],[data-action],[data-href],[data-url]') ||
      container.querySelector('[href],button,input,iframe,form,[role=button],[onclick],[data-action]')) return null;
  const ids=fields.map(f=>container.getAttribute(f)).filter(id=>id!==null);
  if (ids.length!==1 || !/^\d{1,20}$/.test(ids[0]) ||
      document.querySelectorAll(fields.map(k=>'['+k+'="'+ids[0]+'"]').join(',')).length!==1) return null;
  const titleNode=container.querySelector('h2,h3,[class*="title" i],[class*="p-name" i]');
  if (!titleNode?.getClientRects().length || getComputedStyle(titleNode).visibility!=='visible') return null;
  const title=titleNode.innerText.trim().replace(/\s+/g,' ');
  if (/购物车|立即|付款|下单|支付|结算|领券|收藏|关注|加购|checkout|add.?cart|buy.?now|payment/i.test(
    [title,img.alt,link.getAttribute('aria-label'),container.className,link.className,img.className].join(' '))) return null;
  const large=[...container.querySelectorAll('img')].filter(n=>{
    const b=n.getBoundingClientRect();
    return b.width>=80 && b.height>=65 && getComputedStyle(n).visibility==='visible';
  });
  if (large.length!==1 || large[0]!==img) return null;
  return {card:ids[0],title};
}

async function chooseUnlinked(page,ctx) {
  const selector=ctx.platform==='JD'?'[data-sku],[data-skuid],[data-sku-id]':
    '[data-item-id],[data-itemid],[data-auction-id],[data-nid]';
  const nodes=await page.$$(':is('+selector+') img');
  const cards=[],images=[],refs=[];
  try {
    for (const img of nodes.slice(0,50)) {
      const value=await img.evaluate(cardIdentity,ctx.platform).catch(()=>null);
      if (!value || !clean(value.title,180) || cards.some(c=>c.card===value.card)) continue;
      const image=await imageCrop(page,img,ctx,cards.length,true);
      if (!image) continue;
      const geometry=await img.evaluate(imageBox,{card:true,offset:0}).catch(()=>null);
      if (!geometry) continue;
      cards.push(value);
      images.push(image);
      refs.push({img,geometry});
      if (cards.length===8) break;
    }
    // No eligible DOM yet. Only an explicit screening decision ends discovery.
    if (!cards.length) return undefined;
    const index=await exchange(ctx,{stage:'screen',cards,images},cards.length);
    if (index<0) return null;
    const {img,geometry}=refs[index], card=cards[index];
    const check=async()=>{
      await ctx.guard();
      const now=await img.evaluate(cardIdentity,ctx.platform).catch(()=>null);
      const box=await img.evaluate(imageBox,{card:true,offset:0}).catch(()=>null);
      if (now?.card!==card.card || now.title!==card.title || JSON.stringify(box)!==JSON.stringify(geometry))
        throw changed();
    };
    await check();
    // Reuse the exact verified public crop. A model action can address only
    // this one image, not a card container, its neighbouring items or any URL.
    const {width,height,png}=images[index];
    const reply=await ctx.decide({event:'vision',stage:'product',platform:ctx.platform,width,height,png});
    if (reply?.action==='stop') throw Object.assign(changed(),{cua:'cua_stopped'});
    if (reply?.event!=='action' || reply.action!=='click' || Object.keys(reply).length!==4 ||
        !Number.isInteger(reply.x) || !Number.isInteger(reply.y) ||
        reply.x<0 || reply.x>=width || reply.y<0 || reply.y>=height) throw changed();
    await check();
    const p={x:geometry.clip.x+reply.x,y:geometry.clip.y+reply.y};
    if (!await img.evaluate((n,point)=>document.elementFromPoint(point.x,point.y)===n,p)) throw changed();
    ctx.beforeClick();
    await page.mouse.click(p.x,p.y).catch(()=>{throw changed();});
    return card;
  } finally { await Promise.all(nodes.map(el=>el.dispose().catch(()=>{}))); }
}

// Re-run the same checks after model inference and scrolling, against the
// original element handle. Never click a form control or a link.
function optionInfo(el,nonProductPattern) {
  if (!el.isConnected || !el.getClientRects().length || !el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) ||
      !el.matches('div,span,li,label') ||
      !el.parentElement?.closest('[id^="choose-attr-"],[id*="sku" i],[class*="sku" i]') ||
      /(?:skuItem|skuValue|valueItem|propValue)(?:Title|Label|Name|Text|Icon|Pic|List|Group|Wrap|Container)|skuItemValue/i.test(el.className) ||
      el.closest('a,button,form,iframe,label[for],header,footer,aside,[role=button],[role=link],[role=dialog],[disabled],[aria-disabled=true],[contenteditable],'+
        '[href],[formaction],[data-href],[data-url],[data-action],[onclick],[onmousedown],[onmouseup],[onpointerdown],[onpointerup],[class*="recommend" i]') ||
      el.querySelector('a,button,input,select,textarea,iframe,video,form,[role=button],[role=link],[href],[formaction],[contenteditable],[data-vid],'+
        '[data-value-id],[role=option],[role=radio],[onclick],[data-action],[data-href],[data-url],[onmousedown],[onmouseup],[onpointerdown],[onpointerup]') ||
      [...el.querySelectorAll('[class]')].some(n=>/(?:^|\s)(?:skuItem|valueItem|skuValue|propValue)(?:$|[\s_-])/i.test(n.className)) ||
      /disabled|soldout|unavailable|addcart|buyNow|checkout|customerService|customize/i.test(el.className)) return null;
  const label=(el.innerText || el.title || el.getAttribute('aria-label') || '').trim().replace(/\s+/g,' ');
  if (new RegExp(nonProductPattern,'i').test(label)) return null;
  if (!label || /颜色分类|切换.{0,6}模式|选择规格|选择款式|全部规格|展开|收起|定制|订制|咨询|联系|旺旺|加入|购物车|加购|收藏|购买|付款|支付|下单|领券|客服|订阅|关注|立即|结算|售罄|缺货|无货|buy\b|cart\b|checkout|payment/i.test(
    [label,el.title,el.getAttribute('aria-label'),el.id,el.className].join(' '))) return null;
  const selected=el.matches('[aria-checked=true],[aria-selected=true],[data-selected=true]') ||
    /(?:^|[\s_-]|is|skuItem)(?:selected|active|checked)(?:$|[\s_-])/i.test(el.className);
  const b=el.getBoundingClientRect(), x=b.x+b.width/2, y=b.y+b.height/2;
  const point=el.contains(document.elementFromPoint(x,y)) && b.width>=10 && b.height>=10 ? {x,y} : null;
  return {label,selected,point,value:el.getAttribute('data-vid') || el.getAttribute('data-value-id') || ''};
}

async function variants(page,ctx,product) {
  const nodes=await page.$$(optionSelector);
  const items=[];
  try {
    for (const el of nodes.slice(0,48)) {
      const info=await el.evaluate(optionInfo,nonProduct.source).catch(()=>null);
      if (info && clean(info.label,75)) items.push({el,...info});
    }
    const choices=items.filter(x=>items.filter(y=>y.label===x.label).length===1).slice(0,16);
    if (!choices.length) return;
    const options=choices.map(x=>x.label);
    const index=await exchange(ctx,{stage:'variant',...product,options},choices.length);
    if (index<0 || choices[index].selected) return;
    const {el,label}=choices[index];
    await el.scrollIntoViewIfNeeded({timeout:2000});
    await ctx.guard();
    for (const item of choices) {
      const now=await item.el.evaluate(optionInfo,nonProduct.source).catch(()=>null);
      if (!now || now.label!==item.label || now.selected!==item.selected) throw changed();
    }
    await ctx.guard();
    const current=await el.evaluate(optionInfo,nonProduct.source);
    if (!current?.point || current.label!==label || current.selected) throw changed();
    await page.mouse.click(current.point.x,current.point.y);
    await page.waitForTimeout(450);
    await ctx.guard();
  } finally { await Promise.all(nodes.map(el=>el.dispose().catch(()=>{}))); }
}

async function currentOptions(page) {
  const nodes=await page.$$(optionSelector);
  const seen=[];
  try {
    for (const node of nodes.slice(0,48)) {
      const item=await node.evaluate(optionInfo,nonProduct.source).catch(()=>null);
      if (item && clean(item.label,75)) seen.push(item);
    }
  } finally { await Promise.all(nodes.map(el=>el.dispose().catch(()=>{}))); }
  const options=[...new Set(seen.map(it=>it.label))].slice(0,16);
  const active=seen.filter(it=>it.selected);
  const selected=active.length===1 && options.includes(active[0].label)?active[0].label:'';
  // Compare even multi-group selections that cannot be represented as one
  // selected label. Internal option IDs never enter a study event.
  return {options,selected,active:active.map(it=>[it.label,it.value])};
}

async function parameters(page,variants=[]) {
  const rows=await page.evaluate(({paramSelector,detailSelector,paramRows,excluded,loading,variants})=>{
    const pending=new RegExp(loading,'i');
    const interested=[...document.querySelectorAll(paramSelector+','+detailSelector)].slice(0,60);
    const scoped=new Set();
    if (variants.length) {
      const heading='h1,h2,h3,h4,h5,h6,p,strong,b,[role=heading]';
      for (const root of interested) {
        const lists=[...root.querySelectorAll('ul,ol')].filter(list=>list.previousElementSibling?.matches(heading));
        for (const list of lists) {
          const name=list.previousElementSibling.innerText?.trim();
          if (lists.length>1 || variants.includes(name) || /^\d/.test(name)) scoped.add(list);
        }
      }
    }
    const out=[];
    for (const root of interested) {
      const nodes=root.querySelectorAll(paramRows);
      for (const n of [...nodes].slice(0,80)) {
        // A rejected or partial variant table must not re-enter the model
        // flattened, with its scope (and visibility checks) stripped away.
        if (scoped.size && (scoped.has(n.closest('ul,ol')) ||
            [...n.querySelectorAll('ul,ol')].some(list=>scoped.has(list)))) continue;
        if (!n.getClientRects().length || getComputedStyle(n).visibility!=='visible' ||
            n.closest(excluded) || pending.test(n.innerText?.trim() || '') ||
            n.querySelector('a,input,button,textarea,iframe,'+excluded)) continue;
        const dt=n.matches('dd') && n.previousElementSibling?.matches('dt') ? n.previousElementSibling.innerText+' ' : '';
        const text=(dt+n.innerText).trim().replace(/\s+/g,' ');
        if (text.length>=2 && text.length<=180 && !out.includes(text)) out.push(text);
        if (out.length>=64) return out;
      }
    }
    return out;
  },{paramSelector,detailSelector,paramRows,excluded:detailExcluded,loading:loadingLabel.source,variants});
  return rows.filter(text=>clean(text,180) && !loadingLabel.test(text)).slice(0,24);
}

async function detailsPending(page) {
  const signals=await page.evaluate(inspectStatus,{detailRegions});
  return signals.busy || signals.fault;
}

// A title and a selected SKU often mount before the tab's description.
// Only inspect public detail regions. No body text or page-wide network idle
// heuristic (ads and analytics can keep loading indefinitely).
async function sectionState(page,scrolled=true,steps=3) {
  return page.evaluate(({details,attrs,paramRows,loading,scrolled,steps,excluded})=>{
    const roots=selector=>[...document.querySelectorAll(selector)].slice(0,60)
      .filter(n=>!n.closest(excluded) && n.getClientRects().length && getComputedStyle(n).visibility==='visible');
    const sections=roots(details),parameters=roots(attrs);
    if (sections.length && !scrolled) sections[0].scrollIntoView({block:'center',behavior:'instant'});
    const step=!sections.length && steps<3 && document.documentElement.scrollHeight>innerHeight+scrollY+1;
    if (step) window.scrollBy({top:innerHeight*.8,behavior:'instant'});
    const signal='[aria-busy=true],[role=progressbar],progress,[class*="skeleton" i],[class*="loading" i]';
    const pending=new RegExp(loading,'i');
    const regions=[...sections,...parameters];
    // A completed row can coexist with an unfinished row. A whole-block
    // regexp misses that state, and a recommendation spinner is unrelated.
    const busy=regions.some(n=>n.matches(signal) || pending.test(n.innerText?.trim() || '') ||
      [...n.querySelectorAll(signal+',li,dd,tr,p,span,div,small')].slice(0,240).some(s=>
        !s.closest(excluded) && s.getClientRects().length && s.checkVisibility({checkVisibilityCSS:true,checkOpacity:true}) &&
        (s.matches(signal) || s.childElementCount===0 && pending.test(s.innerText?.trim() || ''))));
    const rows=regions.some(n=>[...n.querySelectorAll(paramRows)].slice(0,80).some(row=>
      row.getClientRects().length && !row.closest(excluded) && row.innerText?.trim().length>=2 && !pending.test(row.innerText.trim())));
    const images=sections.some(n=>n.querySelector('img'));
    const emptySection=sections.length && !images && sections.every(n=>!n.innerText?.trim());
    const emptyParams=parameters.length && parameters.every(n=>!n.innerText?.trim());
    return {section:!!sections.length,step,busy,quiet:!!(emptySection||emptyParams),ready:!step && !busy && !emptySection &&
      (rows || images && !parameters.length)};
  },{details:detailSelector,attrs:paramSelector,paramRows,loading:loadingLabel.source,scrolled,steps,excluded:detailExcluded});
}

async function awaitDetails(page,ctx,pause) {
  let scrolled=false,steps=0;
  for (;;) {
    await ctx.guard();
    const state=await sectionState(page,scrolled,steps);
    scrolled ||= state.section;
    if (state.step) steps++;
    // An old row may still be present during a silent variant refresh.
    // A visual "ready" prediction cannot replace the actual row readback.
    const pending=state.busy || state.ready && await detailsPending(page);
    if (state.ready && !pending) return;
    if (!await pause(pending,'',pending?'spec':state.quiet?'blank':'')) {
      if (pending) throw Object.assign(new Error('Specification not available'),{cua:'page_interrupted'});
      return;
    }
  }
}

// Keep the scan suspended at the last accepted crop. Resuming it neither
// restarts at the first image nor repeats any product or option click.
async function* detailFrames(page,ctx,pause,batch) {
  const seen=new Set();
  await awaitDetails(page,ctx,pause);
  batch.sections=await batch.readSections();
  batch.rows=await parameters(page,batch.variants);
  const nodes=page.locator(':is('+detailSelector+') img');
  let attempts=0;
  for (let i=0;i<20 && attempts<24 && i<await nodes.count();i++) {
    await ctx.guard();
    const img=await nodes.nth(i).elementHandle({timeout:700}).catch(()=>null);
    if (!img) continue;
    try {
      let size;
      do {
        size=await img.evaluate((el,scroll)=>{
          if (!el.isConnected) return {detached:true};
          if (!el.getClientRects().length || el.closest('a,form,aside,nav,button,header,footer,[role=link],[role=dialog],'+
              '[class*="account" i],[class*="recommend" i],[class*="comment" i],[class*="related" i]')) return null;
          if (scroll) el.scrollIntoView({block:'center',behavior:'instant'});
          if (!el.complete || !el.currentSrc || el.naturalWidth<60 && el.matches('[data-src],[data-lazyload],[data-original]'))
            return {pending:true,inFlight:!!(el.currentSrc && !el.complete)};
          const b=el.getBoundingClientRect();
          if (b.width<140 || b.height<80) return null;
          return {height:b.height,step:Math.max(100,Math.min(760,innerHeight-110))};
        },!size).catch(()=>null);
      } while (size?.pending && await pause(true,'',size.inFlight?'image':'blank'));
      // Some frameworks replace the placeholder node rather than assigning
      // its src. Reacquire this position within the same shared allowance.
      if (size?.detached) {
        if (await pause(true)) {
          while (i>=await nodes.count() && await pause(true)) { /* waiting for the replacement */ }
          i--;
        }
        continue;
      }
      if (!size || size.pending) continue;
      for (let offset=0;offset<size.height-45 && attempts<24 && offset<8*size.step;offset+=size.step) {
        attempts++;
        await ctx.guard();
        if (size.height>size.step) await img.evaluate((el,offset)=>{
          el.scrollIntoView({block:'start',behavior:'instant'});
          window.scrollBy({top:el.getBoundingClientRect().top+offset-80,behavior:'instant'});
        },offset);
        const shot=await imageCrop(page,img,ctx,seen.size%4,false,offset);
        if (await detailsPending(page)) throw refreshing;
        if (!shot || seen.has(shot.png)) continue;
        seen.add(shot.png);
        yield shot;
      }
    } finally { await img.dispose().catch(()=>{}); }
  }
}

async function detailBatch(frames) {
  const images=[];
  while (images.length<4) {
    const {value,done}=await frames.next();
    if (done) break;
    images.push(value);
  }
  return images;
}

async function study(page,row,candidates,session) {
  const ctx={...session,platform:row.platform};
  await ctx.guard();
  if (!row.url) return screen(page,candidates,ctx);
  const hit=candidates[0];
  if (hit.url!==row.url || !clean(hit.title,180)) throw changed();
  const product={url:row.url,title:hit.title};
  const marker=await page.evaluateHandle(publicDocument);
  ctx.document=marker;
  ctx.sameDocumentUrl=sameDocumentUrl;
  const guard=ctx.guard;
  ctx.guard=async()=>{
    await guard();
    if (!await marker.evaluate((doc,title)=>doc.valid(title),product.title).catch(()=>false)) throw changed();
  };
  try {
    await ctx.guard();
    return await studyProduct(page,row,hit,product,ctx);
  } finally { await marker.dispose().catch(()=>{}); }
}

async function studyProduct(page,row,hit,product,ctx) {
  // Some pages switch the highlight immediately, but silently leave the old
  // table in place. Keep only the same filtered public rows we can show the
  // reviewer. Never wait on a kept option or a non-product expansion.
  let priorTable;
  if (row.visualSKU && ctx.detailWait) ctx.beforeVariantChange=async()=>{
    const rows=await parameters(page);
    priorTable=rows.length?{rows:JSON.stringify(rows),until:performance.now()+4000}:null;
  };
  let verified;
  if (row.visualSKU) verified=await reviewVariants(page,ctx,product,exchange);
  else await variants(page,ctx,product);
  // Share the allowance across the initial scan, all images, SKU rechecks
  // and an optional supplement. No fixed sleep on a ready detail page.
  let waited=0,watching=false,handedUntil,replacementSource;
  for (let pass=0;;pass++) {
    await ctx.guard();
    const replacing=replacementSource!==undefined;
    const source=replacementSource??page.url(),before=verified || await currentOptions(page);
    const checkSource=async()=>{
      await ctx.guard();
      if (!sameDocumentUrl(source,page.url())) throw changed();
    };
    const sameVariant=async()=>{
      await checkSource();
      if (verified) return verified.assertSame();
      if (JSON.stringify(await currentOptions(page))!==JSON.stringify(before)) throw changed();
    };
    const {options,selected}=before;
    if (replacing) await sameVariant();
    const pause=async (loading,skuState='',pending='')=>{
      let waiting=false;
      // Models can spend much longer choosing a variant than the page takes
      // to load. Start this timer at the first unfinished specification, not
      // the first product click. Never reset the number of observations.
      if (ctx.detailWait && !submitted) {
        if (!watching) {
          ctx.detailWait.reset();
          watching=true;
        }
        const guard=async()=>{
          await checkSource();
          if (verified) {
            if (!await verified.matches()) throw stale;
          } else await sameVariant();
          return true;
        };
        await guard();
        // A SKU spinner can be outside the public specification table.
        const scope=skuState?undefined:detailRegions;
        const signals=await page.evaluate(inspectStatus,{detailRegions:scope});
        if (pending || skuState || signals.busy || signals.fault || signals.overlay) {
          waiting=true;
          if (handedUntil===undefined) {
            // A stable scoped failure was already seen by the SKU observer.
            // A busy panel may have no general-purpose status crop at all.
            const action=skuState==='failed'?'handoff':await ctx.detailWait.check(page,guard,signals,[],scope);
            if (action==='recheck') {
              await guard();
              return true;
            }
            if (action==='handoff') {
              await guard();
              // A genuinely empty optional region has no evidence of a fault.
              // Give it the full observation window but don't ask the operator
              // to repair an absent specification or submit an invented one.
              if (pending==='blank' && !skuState && !signals.busy && !signals.fault && !signals.overlay) return false;
              await ctx.handoff(page,'page_interrupted');
              handedUntil=Date.now()+ctx.gateMs;
            }
          }
          if (handedUntil!==undefined && Date.now()>=handedUntil)
            throw Object.assign(new Error('Specification not available'),{cua:'page_interrupted'});
        }
      }
      if (!waiting && waited>=(loading?6000:4000)) return false;
      await page.waitForTimeout(waiting && handedUntil!==undefined?650:200);
      waited+=200;
      if (verified) {
        if (!await verified.matches()) throw stale;
      } else await sameVariant();
      return true;
    };
    // A heading is meaningful only within its original group. Never flatten
    // the other variants into the same request, even when rows are identical.
    const grouped=verified?.sku.status==='confirmed' && verified.sku.groups.length===1 &&
      verified.sku.actions?.length===1 && options.length>1;
    const batch={rows:[],sections:[],variants:grouped?options:[],readSections:()=>grouped?
      page.evaluate(publicSections,{...detailRegions,count:options.length}):[]};
    await ctx.document.evaluate(doc=>doc.images.clear()).catch(()=>{throw changed();});
    const frames=detailFrames(page,ctx,pause,batch);
    let submitted=false,supplemented=false;
    try {
      // A click can outlive its first readback. Do not submit an empty
      // detail (which would close the tab) while the selection is pending.
      // A changed snapshot takes the existing stale/reobserve branch below.
      if (ctx.detailWait && (verified?.awaitingReadback || ['loading','failed'].includes(verified?.sku.status))) {
        while (await pause(true,verified.sku.status)) { /* observe only */ }
        throw Object.assign(new Error('Variant unavailable'),{cua:'page_interrupted'});
      }
      // Share the ordinary quiet-page allowance with SKU settling. A common
      // table may never change. Its text must still pass exact-variant review.
      if (priorTable && verified?.selected && !verified.discardDetails) {
        while (performance.now()<priorTable.until && !await detailsPending(page) &&
               JSON.stringify(await parameters(page))===priorTable.rows) {
          if (!await pause(false)) break;
        }
        priorTable=null;
      }
      const images=verified?.discardDetails?[]:await detailBatch(frames);
      const attrs=batch.rows;
      // Nothing has been sent yet. If a dependent group mounted during
      // scrolling, discard the entire batch and resume the same decisions.
      // Only an explicit host reset can retire an already reviewed detail.
      const stillCurrent=async()=>{
        if (!sameDocumentUrl(source,page.url())) throw changed();
        if (verified) {
          if (!await verified.matches()) return false;
        } else await sameVariant();
        if (!verified?.discardDetails) {
          if ((await sectionState(page)).busy || await detailsPending(page) ||
              JSON.stringify(await batch.readSections())!==JSON.stringify(batch.sections) ||
              JSON.stringify(await parameters(page,batch.variants))!==JSON.stringify(attrs)) throw refreshing;
          const sameImages=await ctx.document.evaluate(({images},{section,excluded})=>
            [...images].every(([img,src])=>img.isConnected && img.complete && img.currentSrc===src &&
              img.getClientRects().length && img.closest(section) && !img.closest(excluded)),
            {section:detailSelector,excluded:detailExcluded}).catch(()=>false);
          if (!sameImages) throw refreshing;
        }
        await checkSource();
        return true;
      };
      const evidence=batch.sections.length?{parameters:[],sections:batch.sections}:{parameters:attrs};
      const next=await exchange(ctx,{stage:'detail',...product,options,selected,...evidence,images,
        ...(verified?{sku:verified.sku}:{})},images.length===4?1:0,stillCurrent);
      if (next===stale) throw stale;
      submitted=true;
      // A model response can arrive long after capture. Never merge a
      // supplement with evidence that changed during the first review.
      if (!await stillCurrent()) throw changed();
      if (next===0) {
        const more=await detailBatch(frames);
        if (more.length) {
          const added=await exchange(ctx,{stage:'supplement',...product,options,selected,parameters:[],images:more},0,stillCurrent);
          if (added===stale) throw changed();
          supplemented=true;
        }
        if (!await stillCurrent()) throw changed();
      }
      hit.options=options;
      return;
    } catch (err) {
      if (err===refreshing) {
        if (replacing || supplemented || !submitted && pass>=2) throw changed();
        await sameVariant();
        if (submitted) {
          // Discard every field and crop from the original review. A reset
          // is valid only for the same confirmed SKU, never a new selection.
          if (!selected || !['confirmed','single'].includes(verified?.sku.status) ||
              typeof ctx.refreshDetail!=='function' || await ctx.refreshDetail(product.url)!==true) throw changed();
          await sameVariant();
          replacementSource=source;
        }
        continue;
      }
      if (err!==stale) throw err;
      if (replacing || submitted || pass>=2) throw changed();
      // A readback that changed during the last wait may be a different
      // SKU URL. Never promote that URL to the baseline of the next pass.
      await checkSource();
      verified=await verified.reobserve();
    } finally { await frames.return(); }
  }
}

module.exports={study,chooseUnlinked};
