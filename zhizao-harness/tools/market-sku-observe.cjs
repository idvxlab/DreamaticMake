'use strict';

// Read-only fallback when no independently selectable SKU is known. No
// control handle, coordinates, page text, product inference or action can be
// returned to the agent. An observation can only change the wait policy.
const {randomBytes}=require('node:crypto');

function anchor({candidates,exclude,nonProductPattern,physicalPattern,scroll}) {
  const physical=new RegExp(physicalPattern,'i'),privateArea=new RegExp(nonProductPattern,'i');
  const forbidden=exclude+',[class*="shopInfo" i],[class*="sidebar" i],[class*="relation" i],'+
    '[class*="suggest" i],[class*="footer" i],[class*="advert" i],[class*="trade" i],'+
    '[class*="promotion" i],[class*="price" i],[aria-modal=true],[class*="popup" i]';
  const plain='div,p,span,b,strong,li,dt,dd,h2,h3,h4,legend,small,em';
  const heading=/^(?:商品规格|选择商品规格|选择款式|规格选择|套餐类型|颜色分类|规格参数选择|尺码选择|型号选择)$/;
  const busy=/^(?:加载中|规格加载中|正在加载(?:商品|规格|款式)?|请稍候|loading)[.。… ]*$/i;
  const failed=/^(?:商品规格加载失败|规格加载失败|加载失败|网络错误|请稍后重试|该商品已下架|商品不存在)[!！。.]?$/;
  const shape='[aria-busy="true"],[role=progressbar],progress,[class*="skeleton" i],[class*="spinner" i],[class*="loading" i]';
  const visible=el=>el.isConnected && !el.closest(forbidden) && el.getClientRects().length &&
    el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && el.getBoundingClientRect().width>=7 &&
    el.getBoundingClientRect().height>=7;
  const safe=el=>{
    for(let p=el;p && p!==document.body;p=p.parentElement) {
      if ([p.getAttribute('aria-label'),p.getAttribute('data-group'),p.title].some(t=>t && privateArea.test(t))) return false;
    }
    return true;
  };
  const text=el=>el?.childNodes.length===1 && el.firstChild.nodeType===3?
    el.firstChild.data.trim().replace(/\s+/g,' ').replace(/\s*[:：]$/,''):'';
  const items=[];
  // Find a physical group by a literal heading even on a page that replaced
  // all of its CSS module names. A heading never conveys option semantics.
  const walker=document.createTreeWalker(document.body || document.documentElement,NodeFilter.SHOW_TEXT);
  let node,n=0;
  while ((node=walker.nextNode()) && ++n<=2200 && items.length<10) {
    if (!node.data.trim() || node.data.length>35) continue;
    const el=node.parentElement,label=text(el);
    if (!label || !el.matches(plain) || !physical.test(label) && !heading.test(label) ||
        !visible(el) || !safe(el)) continue;
    const zone=el.closest(candidates);
    if (!zone && !heading.test(label)) continue;
    const section=el.parentElement;
    if (!section || section.matches('html,body,main') || section.closest(forbidden) ||
        !zone && !section.querySelector(shape) && section.children.length<2) continue;
    // A heading above an invoice or service group must not authorize a crop.
    if (privateArea.test((section.textContent||'').slice(0,500))) continue;
    const status=[...section.querySelectorAll(plain)].slice(0,45).find(v=>visible(v) && safe(v) &&
      (busy.test(text(v)) || failed.test(text(v))));
    const loaders=[...section.querySelectorAll(shape)].slice(0,8).filter(v=>visible(v) && safe(v) && v.matches(plain+',progress'));
    items.push({el,label,status,loaders,priority:(status || loaders.length?4:0)+(zone?2:0)+(heading.test(label)?1:0)});
  }
  // An otherwise empty, dedicated SKU root may itself be a visible skeleton.
  if (!items.length) {
    for (const el of [...document.querySelectorAll(candidates)].slice(0,85)) {
      if (!visible(el) || !safe(el) || el.matches('body,html,main') || privateArea.test((el.textContent||'').slice(0,500))) continue;
      const skeleton=el.matches(shape)?el:el.querySelector(shape);
      if (!skeleton || !skeleton.matches(plain+',progress') || !visible(skeleton) || !safe(skeleton)) continue;
      items.push({el:skeleton,label:'',loaders:[skeleton],priority:1});break;
    }
  }
  const picked=items.sort((a,b)=>b.priority-a.priority)[0];
  if (!picked) return null;
  if (scroll) {
    const b=picked.el.getBoundingClientRect();
    if (b.top<0 || b.bottom>innerHeight) picked.el.scrollIntoView({block:'center',behavior:'instant'});
    return true;
  }
  const entries=[];
  const record=(el,role,label)=>{
    const b=el.getBoundingClientRect();
    if (b.x<0 || b.y<0 || b.right>innerWidth || b.bottom>innerHeight ||
        !el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))) return;
    entries.push({el,role,label,box:[b.x,b.y,b.width,b.height]});
  };
  if (picked.label) record(picked.el,'heading',picked.label);
  if (picked.status) record(picked.status,'status',text(picked.status));
  for (const el of picked.loaders) if (!entries.some(v=>v.el===el)) record(el,'shape','');
  return entries.length?entries:null;
}

// First bring the public heading into view. Some detail pages defer painting
// their actual options until this intersection occurs.
async function seek(page,ctx,arg) {
  await ctx.guard();
  const found=await page.evaluate(anchor,{...arg,scroll:true}).catch(()=>false);
  if (found) await page.waitForTimeout(220);
  await ctx.guard();
  return !!found;
}

async function passiveCrop(page,ctx,arg) {
  const tag='data-zz-sku-observe-'+randomBytes(16).toString('hex');
  const prefix='html body ['+tag+']';
  // Reveal only exact, single-text-node public headings and status words.
  // Geometric placeholders are opaque neutral blocks with text suppressed.
  const style='html,body{background:white!important}body,body *{visibility:hidden!important;'+
    'background-image:none!important;mask-image:none!important;box-shadow:none!important;'+
    'color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important}'+
    '*::before,*::after,*::marker{visibility:hidden!important;content:none!important}'+
    prefix+'{visibility:visible!important;background:white!important;border-color:transparent!important}'+
    prefix+':not(['+tag+'="shape"]){color:#132735!important;-webkit-text-fill-color:#132735!important}'+
    prefix+'['+tag+'="shape"]{background:#d6e2ed!important;outline:1px solid #798694!important}';
  await ctx.guard();
  const markers=await page.evaluateHandle(anchor,arg).catch(()=>null);
  if (!markers) return null;
  try {
    const view=await markers.evaluate((entries,tag)=>{
      if (!entries?.length) return null;
      const [x0,y0]=entries[0].box;
      const width=Math.min(650,innerWidth),height=Math.min(280,innerHeight);
      const x=Math.round(Math.min(innerWidth-width,Math.max(0,x0-32)));
      const y=Math.round(Math.min(innerHeight-height,Math.max(0,y0-75)));
      const shown=entries.filter(v=>v.box[0]<x+width && v.box[1]<y+height &&
        v.box[0]+v.box[2]>x && v.box[1]+v.box[3]>y);
      if (!shown.length) return null;
      for (const v of shown) v.el.setAttribute(tag,v.role);
      return {clip:{x,y,width,height},labels:shown.map(v=>v.label || '加载占位')};
    },tag);
    if (!view) return null;
    await ctx.guard();
    const png=await page.screenshot({type:'png',scale:'css',style,clip:view.clip,caret:'hide',timeout:2500}).catch(()=>null);
    if (!png || png.length>235*1024) return null;
    await ctx.guard();
    const stable=await markers.evaluate((entries,tag)=>entries.every(v=>{
      if (!v.el.isConnected || !v.el.hasAttribute(tag)) return false;
      const b=v.el.getBoundingClientRect();
      return [b.x,b.y,b.width,b.height].every((n,i)=>n===v.box[i]) &&
        (v.role==='shape' || v.el.childNodes.length===1 && v.el.textContent.trim().replace(/\s+/g,' ').replace(/\s*[:：]$/,'')===v.label);
    }),tag);
    if (!stable) return null;
    const label=[...new Set(view.labels)].join(' / ');
    if (label.length>75) return null;
    return {label,image:{index:0,width:view.clip.width,height:view.clip.height,png:png.toString('base64')}};
  } finally {
    await markers.evaluate((entries,tag)=>entries?.forEach(v=>v.el?.removeAttribute(tag)),tag).catch(()=>{});
    await markers.dispose().catch(()=>{});
  }
}
module.exports={seek,passiveCrop};
