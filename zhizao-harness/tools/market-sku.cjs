'use strict';
// The model sees only isolated public controls, numbered independently of DOM
// identifiers. It can request an index, never a selector, script or arbitrary click.
const changed=()=>Object.assign(new Error('SKU target changed'),{cua:'cua_target_changed'});
const {seek,passiveCrop}=require('./market-sku-observe.cjs');
const diagnostics=require('./market-sku-diagnostics.cjs');
const candidates='[id^="choose-attr-"],[class*="sku" i],[id*="sku" i],[role=radiogroup],'+
  '[class*="propGroup" i],[class*="propItem" i],[class*="saleProp" i],[data-property-id],'+
  '[class*="variant" i],[class*="specification" i],[class*="specGroup" i],[class*="specOption" i],'+
  '[class*="specList" i],[class*="skuProp" i],[class*="propertyGroup" i]';
const exclude='a,button,input,select,textarea,iframe,form,video,canvas,object,header,footer,aside,nav,label[for],'+
  '[role=dialog],[role=link],[role=button],[contenteditable],[disabled],[aria-disabled=true],[href],[data-action],'+
  '[onclick],[onpointerdown],[onpointerup],[onmousedown],[onmouseup],[formaction],[data-url],[data-href],'+
  '[class*="account" i],[class*="address" i],[class*="comment" i],[class*="userInfo" i],[class*="recommend" i],'+
  '[class*="avatar" i],[class*="review" i],[class*="customer" i],[class*="coupon" i],[class*="login" i],'+
  ':is([class*="deliver" i],[class*="freight" i],[class*="shipTo" i],[class*="shipping" i],[class*="logistic" i],'+
  '[class*="service" i],[class*="member" i],[class*="invoice" i],[class*="postage" i],[class*="location" i],'+
  '[class*="district" i],[class*="region" i],[class*="insurance" i],[class*="guarantee" i],[class*="benefit" i],'+
  '[id*="invoice" i],[id*="delivery" i],[id*="address" i],[id*="shipping" i],[id*="service" i],[id*="freight" i])';

// Mainland marketplaces often place the shipping destination, membership
// terms and tax controls INSIDE the apparent SKU root. These must never
// become crops, option labels, an expansion target or a model decision.
const nonProduct=/配送|收货|发货|送至|运至|收件|地址|所在地|所在地区|街道|小区|物流|快递|邮费|运费|包邮|到货|送达|会员|服务|退货|退换|退款|权益|保价|价保|补贴|保障|无理由|保险|发票|开票|含票|带票|普票|专票|无票|不出票|含税|不含税|免税|增值税|税点|税率|不开发票|invoice|delivery|shipping|freight|membership|refund|shipping_address|[\u3400-\u9fff]{1,10}(?:省|市|区|县|州|乡|镇|村)(?:$|[\s,，.·>＞→/-])|(?:[\u3400-\u9fff]{1,10}[\s·→＞>]+){2}[\u3400-\u9fff]{1,10}$/i;
const physical=/^(?:颜色分类|颜色|规格|适用型号|型号|版本|套餐类型|套餐|分类|款式|尺码|尺寸|容量|类型|接口|电压|包装|包装方式|选择颜色|选择版本|选择规格|选择型号|材料|材质|长度|宽度|高度|直径|内径|外径|功率|扭矩|转速|电流|参数|配置|封装|配件|数量规格|轴径|安装方式|接头|排针|焊接方式|板型|型号分类|产品类型|规格型号|产品规格|颜色选择|适用机型|选择套装|套装|品类|选择分类|款式选择|size|color|model|package|version)$/i;

// Runs in the page. No arbitrary page text or document screenshot is passed
// to the model. The same predicate is rerun on the same handle before input.
function inspect(el,{candidates,exclude,nonProductPattern,physicalPattern,classify=false}) {
  const reject=reason=>classify?{reject:reason,native:el.matches('[data-vid],[data-value-id],[role=radio],[role=option],[aria-checked],[aria-selected]')}:null;
  const privateArea=new RegExp(nonProductPattern,'i');
  const denied=/账户|账号|个人中心|收货|配送至|欢迎回来|收件人|手机号|手机号码|登录|密码|验证码|订单|cookie|token|password|https?:\/\/|\S+@\S+|1\d{2}(?:\*{4}|\d{4})\d{4}|切换.{0,6}模式|定制|订制|咨询|联系|旺旺|加入|购物车|加购|收藏|购买|付款|支付|下单|领券|客服|订阅|关注|立即|结算|售罄|缺货|无货|领红包|预售|抢购|促销|拍下|到手价|buy\b|cart|checkout|payment|disabled|soldout|unavailable|buyNow|customize/i;
  if (!el.isConnected || !el.matches('div,span,li,label,dd,p,strong,b,i,em') ||
      !el.getClientRects().length || !el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) return reject('hidden');
  if (el.closest(exclude) || el.querySelector(exclude)) return reject('excluded');
  if (el.childElementCount>10 || el.querySelectorAll('*').length>20) return reject('complex');
  const root=el.parentElement?.closest(candidates);
  if (!root) return reject('outside');
  const info=[el.title,el.id,el.className,el.getAttribute('aria-label')];
  for (let n=el.parentElement;n && n!==root.parentElement;n=n.parentElement) info.push(n.id,n.className);
  const text=v=>(v||'').trim().replace(/\s+/g,' ');
  const img=el.querySelector('img');
  const raw=text(el.innerText || el.title || el.getAttribute('aria-label') || img?.alt);
  if (raw.length>75 || denied.test(raw+' '+info.join(' ')) || denied.test(el.textContent) ||
      [raw,el.textContent,img?.alt,...info].some(s=>s && privateArea.test(text(s)))) return reject('nonProduct');
  for (let n=el.parentElement;n && n!==document.body;n=n.parentElement) {
    if ([n.getAttribute('aria-label'),n.getAttribute('data-group'),n.getAttribute('title')].some(s=>s && privateArea.test(text(s)))) return reject('nonProduct');
    if (!n.parentElement?.closest(candidates)) break;
  }
  // Hidden text, SVGs and alternate images must not appear while isolating
  // a control. Refrain from taking a crop of a mixed or private panel.
  if ([...el.querySelectorAll('*')].some(child=>!child.matches('div,span,p,em,i,b,strong,img,svg,g,path') ||
      denied.test([child.id,child.className,child.title,child.getAttribute('aria-label')].join(' ')) ||
      privateArea.test(text(child.textContent)) || privateArea.test(text(child.getAttribute('aria-label'))))) return reject('container');
  const rect=el.getBoundingClientRect();
  if (rect.width<9 || rect.height<9 || rect.width>960 || rect.height>360) return reject('geometry');
  const hint=(el.className+' '+el.getAttribute('role')).trim();
  let kind='option',strong=false;
  if (/^(?:点击)?(?:展开(?:全部|更多)?(?:规格|款式|选项)?|查看(?:全部|更多)(?:规格|款式|选项)|更多规格|展开全部\(?\d+\)?)(?:\s*[∨↓])?$/.test(raw)) kind='expand';
  else if (/^(?:.*(?:加载中|加载失败|加载出错|网络错误|正在加载|暂时无法查看|商品已下架|已失效|稍后重试|请求失败).*)$/.test(raw)
           || el.matches('[aria-busy=true],[role=progressbar]') || /skeleton|loading|spinner/i.test(hint)) kind='signal';
  else if (/^(?:当前已选|已选择|已选|唯一在售款式|唯一款式|默认款式)\s*[:：]\s*\S/.test(raw)) kind='summary';
  else {
    if (/颜色分类|选择规格|选择款式|全部规格|展开|收起|查看更多|确认选择|重试|刷新|重新加载|加载更多|更多选项|到货通知|预订|预定|预付|订购|立减|凑单|领取|优惠券|同款推荐|找相似|切换|跳转|预约|分享|扫一扫|扫码/.test(raw)) return reject('ambiguous');
    if (/(?:skuItem|skuValue|valueItem|propValue|option)(?:Title|Label|Name|Text|Icon|Pic|List|Group|Wrap|Container)/i.test(hint)) return reject('container');
    const native=el.matches('[data-vid],[data-value-id],[data-prop-value],[role=radio],[role=option],[aria-checked],[aria-selected],[data-selected]');
    const named=/(?:^|[\s_-])(?:skuItem|skuValue|valueItem|propValue|contentItem|valueWrapper|skuItemValue|optionItem|specItem|specOption|propItem|variantItem|skuOption)(?:$|[\s_-])/i.test(hint)
      || el.matches('.item') && el.closest('[id^="choose-attr-"]');
    const pointer=getComputedStyle(el).cursor==='pointer' && getComputedStyle(el.parentElement).cursor!=='pointer';
    strong=native || named;
    if (!(strong || pointer) || (!raw && !img)) return reject('noControl');
    if (el.querySelector('[data-vid],[data-value-id],[data-prop-value],[role=radio],[role=option],[aria-selected],[aria-checked]')) return reject('nested');
    if (!native && el.parentElement.closest('[data-vid],[data-value-id],[data-prop-value],[role=option],[role=radio]')) return reject('nested');
    if (el.querySelector('img') && el.querySelectorAll('img').length>1) return reject('image');
  }
  const source=img?.currentSrc || '';
  if (img) {
    if (!img.complete || img.naturalWidth<16 || img.naturalHeight<16 || !source || denied.test(img.alt)) return reject('image');
    const u=new URL(source);
    if (u.protocol!=='https:' || u.port || u.username || u.password ||
        !/(^|\.)(alicdn\.com|taobaocdn\.com|tbcdn\.cn|360buyimg\.com|jdimg\.com)$/.test(u.hostname) ||
        /avatar|headpic|profile|qrcode|captcha|\/user\//i.test(u.pathname)) return reject('image');
  }
  // Resolve only a heading on this option's own branch. A title wrapper
  // may also contain a count, a help link or the current selection. Never
  // use its concatenated text, a sibling choice or a different group's title.
  const physical=new RegExp(physicalPattern,'i');
  const normalize=s=>text(s).replace(/\s*[:：]$/,'');
  const groupSelector='[role=radiogroup],[data-property-id],[data-group],[id^="choose-attr-"]';
  const optionSelector='[data-vid],[data-value-id],[data-prop-value],[role=radio],[role=option],[aria-selected],[aria-checked],'+
    '[class*="valueItem" i],[class*="propValue" i],[class*="skuValue" i],.item';
  const headerSelector='dt,legend,[class*="propName" i],[class*="skuName" i],[class*="itemTitle" i],'+
    '[class*="skuTitle" i],[class*="groupName" i],[class*="label" i],.dt';
  const visible=v=>v.getClientRects().length && v.checkVisibility({checkOpacity:true,checkVisibilityCSS:true});
  let name='',branch=el;
  for (let n=el.parentElement;n && n!==document.body && n!==document.documentElement;branch=n,n=n.parentElement) {
    const explicit=n.matches(groupSelector);
    const metadata=explicit?normalize(n.getAttribute('aria-label') || n.getAttribute('data-group')):'';
    if (metadata && (denied.test(metadata) || privateArea.test(metadata))) return reject('unsafeMetadata');
    const before=[];
    for (const child of n.children) {
      if (child===branch) break;
      if (!child.matches(optionSelector) && !child.querySelector(optionSelector+','+groupSelector)) before.push(child);
    }
    const headers=before.filter(child=>child.matches(headerSelector));
    if (headers.length>1) return reject('groupConflict');
    const header=headers[0] || (before[0]===n.firstElementChild?before[0]:null);
    if (header) {
      if (privateArea.test(text(header.textContent))) return reject(headers.length?'serviceTitle':'serviceBefore');
      // A separate display-mode/help control beside the physical title is
      // outside the option. Never send or click it. Keep mixed, unlabelled,
      // service and transaction headings excluded, even with a valid label.
      const mixed=denied.test(header.textContent);
      if (mixed && (!headers.length || !strong || header.closest(exclude))) return reject(headers.length?'actionTitle':'actionBefore');
      const labels=new Set();
      const walker=document.createTreeWalker(header,NodeFilter.SHOW_TEXT);
      let node,walked=0;
      while ((node=walker.nextNode()) && ++walked<=32) {
        const v=node.parentElement,label=normalize(node.data);
        if (mixed && label && !physical.test(label)) {
          if (v===header || !visible(v) || v.childElementCount ||
              !/^(?:切换(?:大图|小图|列表|图片|文字|图文)模式|联系客服|咨询客服)$/.test(label))
            return reject('actionTitle');
          continue;
        }
        if (!label || !physical.test(label) || !visible(v) || v.closest(exclude) ||
            v.closest('[hidden],[aria-hidden=true],[inert]')) continue;
        labels.add(label);
      }
      if (walked>32 || labels.size>1) return reject('groupConflict');
      if (labels.size===1) {
        name=[...labels][0];
        if (physical.test(metadata) && metadata!==name) return reject('groupConflict');
      } else if (headers.length) return reject(visible(header)?'groupNoTitle':'groupHidden');
    }
    if (!name && metadata) {
      if (!physical.test(metadata)) return reject('groupMetadata');
      name=metadata;
    }
    if (name) break;
    if (!n.parentElement?.closest(candidates)) break;
  }
  // A pointer anywhere in a large SKU wrapper is not a product control.
  // Outside of an explicitly named physical group require independent SKU
  // semantics. An unlabelled radio group may represent a service.
  if (kind==='option' && !name && (!strong || !el.closest(
    '[id^="choose-attr-"],[id*="skuOption" i],[class*="skuPanel" i],[class*="skuItem" i],'+
    '[class*="skuValue" i],[class*="skuOption" i],[class*="propValue" i],[class*="variantItem" i]'))) return reject('noScope');
  const label=kind==='signal' && !raw?'加载占位':raw;
  const selected=el.matches('[aria-checked=true],[aria-selected=true],[data-selected=true]') ||
    /(?:^|[\s_-]|is|skuItem|valueItem|skuValue|propValue)(?:selected|active|checked)(?:$|[\s_-])/i.test(el.className);
  const x=rect.x+rect.width/2,y=rect.y+rect.height/2;
  const point=el.contains(document.elementFromPoint(x,y))?{x,y}:null;
  const path=[];
  for (let n=el;n!==document.documentElement;n=n.parentElement)
    path.unshift(':nth-child('+([...n.parentElement.children].indexOf(n)+1)+')');
  const left=Math.max(0,Math.floor(rect.left)),top=Math.max(0,Math.floor(rect.top));
  // A busy parent can retain its old (still highlighted) children. Keep
  // this as one local bit, never crop an entire panel or its neighbours.
  const busyHost=el.closest('[aria-busy=true],[role=progressbar]');
  const busy=!!busyHost?.closest(candidates);
  return {kind,name:name || '规格',label,selected,point,source,busy,
    value:el.getAttribute('data-vid')||el.getAttribute('data-value-id')||el.getAttribute('data-prop-value')||'',
    selector:'html>'+path.join('>'),clip:{x:left,y:top,width:Math.min(innerWidth,Math.ceil(rect.right))-left,
      height:Math.min(innerHeight,Math.ceil(rect.bottom))-top}};
}

const arg={candidates,exclude,nonProductPattern:nonProduct.source,physicalPattern:physical.source};
const signature=v=>[v.kind,v.name,v.label,v.value,v.source,v.selected,v.busy];
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);

async function snapshot(page,phase='') {
  const classify=Boolean(phase && diagnostics.enabled());
  const nodes=await page.$$(':is('+candidates+') :is(div,span,li,label,dd,p,strong,b,i,em)');
  const items=[], groups=new Map();
  const close=()=>Promise.all(nodes.map(el=>el.dispose().catch(()=>{})));
  try {
    const rows=await Promise.all(nodes.slice(0,220).map(async el=>{
      const info=await el.evaluate(inspect,classify?{...arg,classify}:arg).catch(()=>null);
      return info && {...info,el};
    }));
    // Nested labels are not independent choices. Keep the innermost
    // candidate and deduplicate repeated responsive renderings by group.
    const valid=rows.filter(v=>v && !v.reject);
    for (const v of valid) {
      if (valid.some(child=>child.selector.startsWith(v.selector+'>'))) continue;
      if (v.kind==='option') {
        if (!groups.has(v.name)) groups.set(v.name,[]);
        const values=groups.get(v.name);
        v.display=v.label || '图片款 '+(values.length+1)+'（无文字标注）';
        values.push(v);
      }
      items.push(v);
    }
    if (classify) await diagnostics.scan(page,phase,arg,nodes,rows,items,groups).catch(()=>{});
    return {items,groups,close,key:items.map(signature),busy:items.some(v=>v.busy)};
  } catch(error) { await close();throw error; }
}

async function crop(page,v,index,ctx) {
  await ctx.guard();
  await v.el.scrollIntoViewIfNeeded({timeout:1500}).catch(()=>{});
  const before=await v.el.evaluate(inspect,arg).catch(()=>null);
  if (!before || !same(signature(before),signature(v)) || !before.point) return null;
  const selector=before.selector;
  // Only allow the inspected element and its public inline descendants.
  // Mask all surrounding content, background images and pseudo-elements.
  const style='html,body{background:white!important}body,body *{visibility:hidden!important;background-image:none!important;content:normal!important}'+
    selector+','+selector+' :is(span,div,strong,em,b,i,p,img){visibility:visible!important}'+
    selector+' :is(svg,svg *){visibility:hidden!important}'+
    '*::before,*::after{visibility:hidden!important}';
  const png=await page.screenshot({type:'png',scale:'css',clip:before.clip,style,caret:'hide',timeout:2500}).catch(()=>null);
  const after=await v.el.evaluate(inspect,arg).catch(()=>null);
  if (!png || png.length>235*1024 || !same(before,after)) return null;
  return {index,width:png.readUInt32BE(16),height:png.readUInt32BE(20),png:png.toString('base64')};
}

// A later group can mount while the model reviews the first one. Accept
// only appended groups, never a change within a group the model saw.
function appendedGroups(snap,now) {
  if (now.groups.size<=snap.groups.size || now.groups.size>4 || now.items.length>64 ||
      !same(snap.key,now.key.slice(0,snap.key.length))) return false;
  if (!now.items.slice(snap.items.length).every(v=>v.kind==='option' && !snap.groups.has(v.name))) return false;
  return [...now.groups.values()].every(group=>group.length<=16 &&
    new Set(group.map(v=>v.display)).size===group.length);
}

async function applyChoice(page,ctx,snap,v) {
  const kept=v.kind==='option' && v.selected;
  await ctx.guard();
  if (!kept) await v.el.scrollIntoViewIfNeeded({timeout:1500});
  // Capture only before changing a real variant. The same handle, group and
  // click coordinates are still revalidated below after this asynchronous read.
  if (!kept && v.kind==='option') await ctx.beforeVariantChange?.();
  let baseline=snap;
  for (let pass=0;;pass++) {
    await ctx.guard();
    const now=await snapshot(page);
    try {
      if (now.busy) throw changed();
      if (!same(now.key,baseline.key)) {
        if (pass>=2 || v.kind!=='option' || !appendedGroups(baseline,now)) throw changed();
        // Observe the extended panel again before any input. Keep the model
        // decision bound to its original handle, never a new option index.
        baseline=now;
        await page.waitForTimeout(300);
        continue;
      }
      await ctx.guard();
      if (kept) return;
      const info=await v.el.evaluate(inspect,arg).catch(()=>null);
      if (!info?.point || !same(signature(v),signature(info)) || info.kind==='option' && info.selected) throw changed();
      await page.mouse.click(info.point.x,info.point.y);
      await page.waitForTimeout(480);
      await ctx.guard();
      return;
    } finally { await now.close(); }
  }
}

async function observe(page,ctx,product,exchange,snap,attempt) {
  const hints=snap.items.filter(v=>v.kind!=='option').slice(0,4), images=[];
  for (const [i,v] of hints.entries()) {
    const im=await crop(page,v,i,ctx);
    if (im) images.push(im);
  }
  const index=await exchange(ctx,{stage:'sku',...product,indicators:hints.map(v=>v.label),images,attempt},3);
  return {index,expand:hints.filter(v=>v.kind==='expand')};
}

function describe(snap,requested,status) {
  const groups=[];
  for (const [name,members] of snap.groups) {
    const options=members.map(v=>v.display).slice(0,16);
    const active=members.filter(v=>v.selected);
    const selected=active.length===1 && active[0].label && options.includes(active[0].label)?active[0].label:'';
    groups.push({name,options,selected});
  }
  const summaries=snap.items.filter(v=>v.kind==='summary');
  // One visible SKU without an affirmative marker can still be a placeholder.
  // A standalone "selected" caption is a readback, not proof of sole availability.
  if (!groups.length && summaries.length===1 && !snap.items.some(v=>['signal','expand'].includes(v.kind))) {
    const label=summaries[0].label.replace(/^.*?[:：]\s*/,'');
    if (label && !/选择|待选|未选|请选|请选择|暂无/.test(label))
      groups.push({name:'规格',options:[label],selected:label});
  }
  const complete=groups.length>0 && groups.length<=4 && groups.every(g=>g.selected &&
    new Set(g.options).size===g.options.length && (!requested.has(g.name) || requested.get(g.name)===g.selected));
  let selected='';
  if (complete && !status) {
    selected=groups.length===1?groups[0].selected:groups.map(g=>g.name+'='+g.selected).join(' | ');
    if (selected.length>230) selected='';
  }
  const options=groups.length===1?groups[0].options:selected?[selected]:[];
  const single=!snap.groups.size && /^唯一/.test(summaries[0]?.label || '');
  return {options,selected,sku:{groups:groups.slice(0,4),status:status || (selected?(single?'single':'confirmed'):
    groups.length?'unconfirmed':'unavailable')}};
}

function matchesRequested(snap,requested,expected) {
  return [...requested].every(([name,label])=>{
    const active=snap.groups.get(name)?.filter(v=>v.selected);
    return active?.length===1 && active[0].display===label &&
      same(expected.get(name),[active[0].value,active[0].source]);
  });
}

// A visible old highlight can outlive the first readback without a spinner.
// Extend the wait only for the very same options we actually clicked.
function stillOffered(snap,requested,expected) {
  return [...requested].every(([name,label])=>{
    const options=snap.groups.get(name)?.filter(v=>v.display===label);
    return options?.length===1 && same(expected.get(name),[options[0].value,options[0].source]);
  });
}

// A click may first unmount the panel, then change the highlight and finally
// replace the dependent groups. No mouse input is allowed in this interval.
async function settleReadback(page,ctx,requested,expected,inspectSignal) {
  let last=null,stable=0;
  const observed=new Set();
  // A silent stale highlight gets the same window as an explicit spinner.
  // If the correct option just appeared, finish its three-frame readback.
  const frames=48,confirmations=3;
  for (let n=0;;n++) {
    if (n) await page.waitForTimeout(300);
    await ctx.guard();
    const snap=await snapshot(page);
    try {
      const signal=snap.items.some(v=>v.kind==='signal');
      const visible=snap.groups.size || !requested.size && snap.items.some(v=>v.kind==='summary');
      const pending=signal || snap.busy || !visible;
      if (!pending && matchesRequested(snap,requested,expected)) {
        stable=same(last,snap.key)?stable+1:1;
        if (stable>=confirmations) return '';
      } else {
        stable=0;
        // A different ID or image for the same chosen label is never proof
        // of selection, even if a reactive view kept the highlight in place.
        const replaced=[...requested].some(([name,label])=>snap.groups.get(name)?.some(
          v=>v.selected && v.display===label && !same(expected.get(name),[v.value,v.source])));
        if (!pending && replaced && same(last,snap.key)) return 'unconfirmed';
        const hint=signal && JSON.stringify(snap.items.filter(v=>v.kind==='signal').map(v=>v.label));
        if (signal && !observed.has(hint) && observed.size<3 && n>=4) {
          observed.add(hint);
          const index=await inspectSignal(snap);
          // Only a still-current, scoped signal can end a pending selection.
          // Never turn an expand or retry suggestion into another click.
          if (index===1) {
            const fresh=await snapshot(page);
            try { if (same(fresh.key,snap.key)) return 'failed'; }
            finally { await fresh.close(); }
          }
        }
      }
      last=snap.key;
      if (n+1>=frames && (!stable || n+1>=frames+confirmations-1)) {
        if (pending) return 'loading';
        return ctx.detailWait && stillOffered(snap,requested,expected)?'awaiting':'unconfirmed';
      }
    } finally { await snap.close(); }
  }
}

// Bounded observe, act, and re-observe. A resumed review keeps the original
// decisions and event counters, never asking for a second click on a group.
async function reviewVariants(page,ctx,product,exchange,prior) {
  let {attempts=0,observations=0,expanded=false,lastPassive='',passiveLoading=false,
    requested=new Map(),expected=new Map(),actions=new Map(),declined=false}=prior || {};
  let settled=false,status=declined?'unconfirmed':'',waited=0,firstScan=!prior,rechecked=false;
  if (!prior) {
    const source=page.url(),session=ctx;
    ctx={...ctx,async guard(){
      await session.guard();
      if (session.canonical ? session.canonical(page.url(),session.platform)!==product.url :
          page.url()!==source) throw changed();
    }};
  }
  const waitForSelection=()=>settleReadback(page,ctx,requested,expected,async snap=>{
    if (observations>=3) return -1;
    attempts++;
    return (await observe(page,ctx,product,exchange,snap,++observations)).index;
  });
  if (prior && requested.size && !declined) status=await waitForSelection();
  while (true) {
    await ctx.guard();
    const snap=await snapshot(page,firstScan?'start':settled || waited>=1600?'look':'');
    firstScan=false;
    try {
      const signal=snap.items.some(v=>v.kind==='signal');
      const expand=snap.items.some(v=>v.kind==='expand');
      const summary=snap.items.some(v=>v.kind==='summary');
      if (!status && snap.busy && !signal) {
        if (waited<14000) {await page.waitForTimeout(350);waited+=350;continue;}
        status='loading';
      }
      if (!settled && (!snap.groups.size && !summary || signal)) {
        const delay=signal?400:320;
        if (waited<1600) {await page.waitForTimeout(delay);waited+=delay;continue;}
      }
      settled=true;
      if (!status && (signal || expand && !expanded || !snap.groups.size && !summary)) {
        if (attempts<3 || expand && !expanded && observations<3) {
          attempts++;
          let response={index:0,expand:[]};
          if (snap.items.some(v=>v.kind!=='option')) {
            response=await observe(page,ctx,product,exchange,snap,++observations);
          } else {
            // An opaque or unmounted option list is not a failed selection.
            // Seek only the product's own public section, rechecking for a
            // newly mounted choice before considering a passive status image.
            const found=await seek(page,ctx,arg);
            if (!found) diagnostics.record('observed',{anchor:false,passiveFrame:false});
            if (found) {
              const current=await snapshot(page);
              try { if (!same(snap.key,current.key)) continue; }
              finally { await current.close(); }
              const panel=await passiveCrop(page,ctx,arg);
              diagnostics.record('observed',{anchor:true,passiveFrame:!!panel});
              if (panel && panel.image.png!==lastPassive) {
                lastPassive=panel.image.png;
                const index=await exchange(ctx,{stage:'sku',...product,attempt:++observations,
                  indicators:[panel.label],images:[panel.image]},3);
                // This crop has no actionable targets. A purported expand
                // instruction can never be applied to a heading or silhouette.
                response.index=index===1?1:0;
                passiveLoading=index===0;
              }
            } else if (attempts<3) {
              await ctx.guard();
              await page.evaluate(()=>{
                if (scrollY<innerHeight*1.5 && document.documentElement.scrollHeight>innerHeight+scrollY)
                  window.scrollBy({top:innerHeight*.65,behavior:'instant'});
              });
              await ctx.guard();
            }
          }
          const fresh=await snapshot(page);
          try { if (!same(fresh.key,snap.key)) continue; }
          finally { await fresh.close(); }
          if (response.index===2 && !expanded && response.expand.length===1 && !signal) {
            await applyChoice(page,ctx,snap,response.expand[0]); expanded=true;continue;
          }
          if (response.index===1) status='failed';
          else if (response.index===0 || signal || !snap.groups.size && !summary && attempts===1) {
            // Recheck the actual page during the wait, including when the
            // model declined to judge a blank panel.
            for (let n=0;n<(signal || passiveLoading?16:12);n++) {
              await page.waitForTimeout(360);
              await ctx.guard();
              const fresh=await snapshot(page);
              try { if (!same(fresh.key,snap.key)) break; }
              finally { await fresh.close(); }
            }
            continue;
          } else if (!snap.groups.size || expand) status='unavailable';
        } else status=signal || passiveLoading?'loading':'unavailable';
      }
      if (!status && (snap.groups.size>4 || snap.items.length>64)) status='unconfirmed';
      if (!status && !matchesRequested(snap,requested,expected)) status='unconfirmed';
      const group=[...snap.groups].find(([name])=>!requested.has(name));
      if (status || !group) {
        const awaitingReadback=status==='awaiting' && !declined &&
          [...actions.values()].includes('clicked') && stillOffered(snap,requested,expected);
        // The highlight might have changed between the last timed sample and
        // this fresh snapshot. Still require consecutive matching frames.
        if (awaitingReadback && !rechecked && matchesRequested(snap,requested,expected)) {
          rechecked=true;
          status=await waitForSelection();
          continue;
        }
        const out=describe(snap,requested,status==='awaiting'?'unconfirmed':status);
        if (out.selected && out.sku.groups.every(g=>actions.has(g.name)))
          out.sku.actions=out.sku.groups.map(g=>actions.get(g.name));
        diagnostics.record('result',{status:out.sku.status});
        const key=snap.key,source=page.url();
        const matches=async()=>{
          await ctx.guard();
          const now=await snapshot(page);
          try {
            return same(key,now.key) && (ctx.sameDocumentUrl?
              ctx.sameDocumentUrl(source,page.url()):page.url()===source);
          }
          finally { await now.close(); }
        };
        return {...out,awaitingReadback,matches,async assertSame(){if (!await matches()) throw changed();},
          discardDetails:!!requested.size && !out.selected || ['loading','failed'].includes(out.sku.status),
          reobserve:()=>reviewVariants(page,ctx,product,exchange,{attempts,observations,expanded,lastPassive,
            passiveLoading,requested,expected,actions,declined})};
      }
      const [name,members]=group;
      const options=members.map(v=>v.display);
      if (members.length>16 || new Set(options).size!==options.length) {
        status='unconfirmed';continue;
      }
      const images=[];
      for (const [i,v] of members.entries()) {
        const frame=await crop(page,v,i,ctx);
        if (frame) images.push(frame);
      }
      const index=await exchange(ctx,{stage:'variant',...product,group:name,options,images,
        previous:[...requested].map(([name,selected])=>({name,selected}))},options.length);
      if (index<0 || !members[index].label && !images.some(im=>im.index===index)) {
        declined=true;status='unconfirmed';continue;
      }
      const chosen=members[index];
      actions.set(name,chosen.selected?'kept':'clicked');
      requested.set(name,chosen.display);
      expected.set(name,[chosen.value,chosen.source]);
      await applyChoice(page,ctx,snap,chosen);
      if (!chosen.selected) status=await waitForSelection();
    } finally { await snap.close(); }
  }
}

module.exports={reviewVariants,nonProduct};
