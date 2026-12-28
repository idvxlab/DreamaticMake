'use strict';

// Injected in the extension's isolated world. Keep the function self-contained.
// The host can send a fixed query and coordinates, never selectors or a URL.
// A proposal is good for one use on one unchanged rendering of this document.
globalThis.zhizaoSurface = function(request,expectedUrl,returnQuery,returnReason) {
  'use strict';
  if (returnReason===undefined) returnReason='item_unavailable';
  request ||= {};
  const state=globalThis.__zhizaoJdSurface ||= {};
  const previousRemoval=state.removal;
  delete state.removal;
  const previousShell=state.detailShell;
  delete state.detailShell;
  // Only a checked, model-requested scroll can create this local binding.
  // A gate, changed layout or failed read consumes it before any retry.
  const previousSection=state.singleSection;
  delete state.singleSection;
  const acting=Object.keys(request).length>0;
  const stale={result:'stale'},denied={result:'denied'},applied={result:'applied'};
  // A successful read grants just one more read-only comparison. A new
  // observation, a different document or any other action revokes it.
  const confirming=request.action==='confirm_section';
  const previous=confirming?state.finalRead:state.view;
  delete state.finalRead;
  if (acting && (!previous || request.version!==previous.version)) return stale;
  delete state.view;
  const interrupt=gate=>acting?stale:{gate};
  const loading=()=>acting?stale:{loading:true};
  const width=innerWidth,height=innerHeight;
  const compact=s=>s.normalize('NFKC').replace(/[\s\u200b-\u200d\ufeff]+/g,'');
  const trim=s=>s.trim().replace(/\s+/g,' ');
  const product=href=>{
    try {
      const u=new URL(href);
      if (u.origin==='https://item.jd.com' && !u.username && !u.password &&
          /^\/(?:\d{1,20}|product\/[A-Za-z0-9_-]{22})\.html$/.test(u.pathname))
        return u.origin+u.pathname;
    } catch {}
    return '';
  };
  const locationUrl=new URL(location.href);
  if (self!==top || locationUrl.username || locationUrl.password || location.protocol!=='https:' || location.port ||
      expectedUrl!==undefined && location.href!==expectedUrl)
    return interrupt('outside_scope');
  if (/^(?:verify|cfe\.m|sec)\.jd\.com$/.test(location.hostname)) return interrupt('site_challenge');
  if (/^passport(?:\.m)?\.jd\.com$/.test(location.hostname)) return interrupt('sign_in_requested');
  const home=location.origin==='https://www.jd.com' && location.pathname==='/';
  const list=location.origin==='https://search.jd.com' && /^\/Search\/?$/i.test(location.pathname);
  const detail=product(location.href);
  if (!home && !list && !detail) return interrupt('outside_scope');
  if (!acting && document.visibilityState==='hidden')
    return {gate:'page_interrupted',hidden:true};
  if (document.visibilityState!=='visible' || !document.hasFocus() || window.visualViewport?.scale!==1)
    return interrupt('page_interrupted');
  if (!document.body) return loading();
  const painted=node=>node?.isConnected && node.checkVisibility({checkOpacity:true,checkVisibilityCSS:true,
    contentVisibilityAuto:true}) && node.getClientRects().length>0;
  const intersects=b=>b.width>0 && b.height>0 && b.left<width && b.top<height && b.right>0 && b.bottom>0;
  const visible=node=>painted(node) && intersects(node.getBoundingClientRect());
  const all=(sel,where=document)=>[...where.querySelectorAll(sel)];
  // Identify a dock by DOM structure and geometry only. Never look at the
  // personal controls, account label or counters inside the right-hand rail.
  const railSelector='[role=toolbar],[class*="toolbar" i],[id*="toolbar" i],'+
    '[class*="right-bar" i],[class*="rightbar" i],[class*="side-bar" i],[class*="sidebar" i]';
  const rail=detail && all(railSelector).find(n=>{
    if (!visible(n) || getComputedStyle(n).position!=='fixed') return false;
    const b=n.getBoundingClientRect();
    return b.width>=16 && b.width<=Math.min(120,width*.17) && Math.abs(width-b.right)<=16 &&
      b.height>=12 && b.left>0;
  });
  // A status or modal wrapping the dock would also include it in innerText.
  const touchesRail=n=>rail && (rail.contains(n) || n.contains(rail));
  function leadingText() {
    if (!rail) return document.body.innerText.slice(0,2000);
    let text='';
    function visit(n) {
      if (n===rail || text.length>=2000) return;
      if (n.nodeType===3) {text+=' '+n.nodeValue.slice(0,2000);return;}
      if (n.nodeType!==1) return;
      if (n.contains(rail)) {
        for(const child of n.childNodes) visit(child);
      } else if (painted(n)) text+=' '+(n.innerText||'').slice(0,2000);
    }
    visit(document.body);
    return text.slice(0,2000);
  }
  // Only fixed gate codes leave this branch. Never look inside a frame.
  const panels=all('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true],'+
    '[class*="login-modal" i],[id*="loginDialog" i],[class*="login-wrap" i],'+
    '[class*="captcha" i],[id*="captcha" i],iframe,input[type=password]');
  const layers=panels.filter(visible);
  // A native login panel can follow thousands of products and have neither
  // a role nor a dedicated iframe. A fixed layer over the center is not a
  // safe product surface even when it misses all the whitelisted controls.
  for (let el=document.elementFromPoint(width/2,height/2);el && el!==document.body;el=el.parentElement)
    if (getComputedStyle(el).position==='fixed' && visible(el) && !layers.includes(el)) layers.push(el);
  const noticesOnPage=all('[role=alert],[role=status],.error-message,.error-msg,.loading-error,[class*="errorMsg" i]');
  const alerts=noticesOnPage.filter(n=>visible(n) &&
    !n.closest('aside,nav,footer,[class*="recommend" i],[class*="comment" i]')).slice(0,10);
  if (layers.some(touchesRail) || alerts.some(touchesRail)) return interrupt('private');
  const startText=leadingText();
  const notices=compact(document.title+' '+startText+' '+
    [...layers,...alerts].map(n=>n.innerText.slice(0,400)).join(' '));
  if (/安全验证|滑动验证|请完成验证|验证码验证|拖动.{0,12}滑块|验证失败|verifyyouarehuman/i.test(notices) ||
      layers.some(n=>/captcha|punish|verify\.jd\.com|sec\.jd\.com|cfe\.m\.jd\.com/i.test(n.src||n.id+' '+n.className)))
    return interrupt('site_challenge');
  if (/(?:访问|操作|请求|点击|搜索)(?:次数)?(?:过于|太过|太|过)?频繁|(?:请求|访问)(?:次数过多|频率过高|已超限)|toomanyrequests/i.test(notices))
    return interrupt('site_throttled');
  if (/(?:当前|访问|请求|页面|界面|环境|系统|网络|账号|账户).{0,9}(?:异常|受限|风险)|访问被拒绝|页面不存在/.test(notices) ||
      /(?:页面|商品详情|商品信息|商品参数|搜索结果|规格|参数)加载失败|页面出错|网络连接失败|页面无法(?:显示|访问)|404notfound|403forbidden/i.test(notices) ||
      /^(?:加载失败|请求失败|网络错误|网络不给力|系统繁忙|加载出错)(?:[，。！,!:：]|请|$)/.test(compact(startText)) ||
      alerts.some(n=>/^(?:加载失败|系统繁忙|请求失败|网络错误|加载出错|服务暂不可用)(?:[，。！,!:：]|请|$)/.test(compact(n.innerText))))
    return interrupt('site_page_error');
  if (/扫码登录|扫码安全登录|请先登录|登录后(?:即可|继续|查看)|欢迎登录|密码登录|短信登录/.test(notices) ||
      layers.some(n=>n.matches('input[type=password]') || /passport\.jd\.com|login/i.test(n.src||n.id+' '+n.className)))
    return interrupt('sign_in_requested');
  if (layers.length) return interrupt('private');
  // Old data may remain visibly painted while an adjacent skeleton loads.
  // Withhold both the pixels and the table until a new stable observation.
  const busy='[aria-busy=true],[role=progressbar],.loading,[class*="skeleton" i],'+
    '[class*="skuLoading" i],[class*="paramLoading" i],[class*="detailLoading" i]';
  const isLoading=s=>/^(?:加载中|正在加载|正在加载(?:商品|参数|商品详情|搜索结果)|(?:规格|参数|商品|款式|商品详情|搜索结果)加载中|请稍候|loading)[.。… ]*$/i.test(s.trim());
  const pending=isLoading(startText) ||
    all(busy).some(n=>visible(n) && !n.closest('aside,nav,footer,header,[class*="recommend" i]')) ||
    all('[role=status],.loading-text,[class*="loadingText" i]').some(n=>visible(n) && !touchesRail(n) &&
      isLoading(n.innerText));
  if (pending || document.readyState!=='complete') return loading();

  const excluded='aside,footer,nav,[role=dialog],[inert],[hidden],[aria-hidden=true],[aria-busy=true],'+
    '[contenteditable],[class*="comment" i],[class*="account" i],[class*="userInfo" i],'+
    '[class*="address" i],[class*="review" i],[class*="recommend" i],[class*="login" i],'+
    '[class*="avatar" i],[class*="coupon" i],[class*="shipping" i],[class*="delivery" i],'+
    '[class*="member" i],[class*="cart" i],[class*="checkout" i],[id*="address" i],[id*="cart" i]'+
    (detail?','+railSelector:'');
  const interactive='a,form,button,input,textarea,select,iframe,[role=button],[role=link],[href],[data-action],'+
    '[onclick],[onpointerdown],[onmousedown],[formaction],[data-url],[data-href]';
  const returnToList=()=>{
    if (acting || expectedUrl!==location.href || typeof returnQuery!=='string' ||
        !/^[\p{L}\p{N}_ .+#/()×°±"':-]{1,96}$/u.test(returnQuery) ||
        /https?:|\/\/|密码|账号|身份证|手机号|收货地址/i.test(returnQuery)) return denied;
    location.assign('https://search.jd.com/Search?keyword='+encodeURIComponent(returnQuery));
    return applied;
  };
  // Never infer inventory from a missing parameter table, a recommendation,
  // a generic error or a loading placeholder. Only expose a fixed local code.
  if (/商品已下架|商品不存在/.test(notices)) {
    const removed=/^(?:(?:很)?抱歉[,，!！]?)?(?:该|此|本)?商品(?:已下架|不存在)[。!！]?$/;
    const clear=n=>{
      if (!visible(n) || touchesRail(n) || n.closest(excluded+','+interactive+',header') ||
          n.querySelector(excluded+','+interactive) || !removed.test(compact(n.innerText))) return false;
      const b=n.getBoundingClientRect();
      return n.contains(document.elementFromPoint((b.left+b.right)/2,(b.top+b.bottom)/2));
    };
    const messages='h1,h2,main>p,main>div,body>p,body>div,[role=alert],[role=status],.error-message,.error-msg';
    const controls='.sku-name,#productTitle,[id^=choose-attr-],[class*="skuItem" i],#description,#detail-content';
    const notice=detail && all(messages).find(clear);
    if (notice && !all(controls).some(n=>visible(n) && !n.closest(excluded))) {
      const same=previousRemoval?.node===notice && previousRemoval.url===location.href &&
        previousRemoval.text===compact(notice.innerText);
      if (returnQuery!==undefined) {
        // The same isolated document must still show the twice-confirmed
        // notice at dispatch. Consume the local proof even on a failed try.
        if (returnReason!=='item_unavailable' || !same || previousRemoval.reads<2) return denied;
        return returnToList();
      }
      if (!acting && expectedUrl===location.href)
        state.removal={node:notice,url:location.href,text:compact(notice.innerText),reads:same?previousRemoval.reads+1:1};
      return interrupt('item_unavailable');
    }
    return interrupt('site_page_error');
  }
  // Do not infer an empty product from an unrecognized layout. Accept only
  // an empty document made of neutral wrappers, optionally with a narrow
  // fixed toolbar. Offscreen content, shadow hosts and obscured content all
  // disqualify the shell. No text, product identifier or pixels leave here.
  function shellNodes() {
    if (!detail || acting || expectedUrl!==location.href || !document.body.childNodes ||
        document.fonts?.status==='loading' || width<400 || height<300 || scrollX || scrollY ||
        startText.trim() || panels.length || noticesOnPage.length || all(busy).length) return;
    const nodes=[];
    const neutral=n=>{
      const css=getComputedStyle(n);
      return !n.shadowRoot && !n.hidden && !n.inert && !n.matches(interactive+', [aria-hidden=true],'+
        '[role=img],[role=dialog],[role=progressbar],[aria-live],[data-sku],[data-skuid],'+
        '[class*="recommend" i],[class*="sku" i],[class*="loading" i],[class*="mask" i],'+
        '[class*="overlay" i],[class*="product" i],[class*="param" i],[id*="detail" i],'+
        '[id*="description" i],[class*="placeholder" i],[class*="spinner" i]') &&
        ['static','relative'].includes(css.position) && css.visibility==='visible' && css.opacity==='1' &&
        css.backgroundImage==='none' && css.boxShadow==='none' && css.animationName==='none' &&
        (!css.filter || css.filter==='none') && (!css.clipPath || css.clipPath==='none') &&
        (!css.maskImage || css.maskImage==='none') && (!css.borderImageSource || css.borderImageSource==='none') &&
        ['rgba(0, 0, 0, 0)','transparent','rgb(255, 255, 255)','rgb(245, 245, 245)',
          'rgb(245, 247, 250)'].includes(css.backgroundColor) &&
        ['::before','::after'].every(p=>['none','normal'].includes(getComputedStyle(n,p).content));
    };
    function clear(n) {
      if (n.nodeType===8) return true;
      if (n.nodeType===3) return !n.nodeValue.trim();
      if (n.nodeType!==1 || nodes.length>=128) return false;
      if (['SCRIPT','LINK','STYLE','META','NOSCRIPT','TEMPLATE'].includes(n.tagName)) return true;
      nodes.push(n);
      if (n===rail) {
        const b=rail.getBoundingClientRect();
        return !rail.shadowRoot && !rail.querySelector('form,input,iframe,dialog,video,canvas,object,embed,'+
          '[data-sku],[class*="recommend" i],[class*="captcha" i],[class*="loading" i],[class*="login" i]') &&
          all('*',rail).every(el=>{
            if (!visible(el)) return true;
            const r=el.getBoundingClientRect();
            return r.left>=b.left-8 && r.right<=width+8;
          });
      }
      if (!['BODY','DIV','MAIN','SPAN'].includes(n.tagName) || !neutral(n)) return false;
      for(const child of n.childNodes) if (!clear(child)) return false;
      return true;
    }
    if (neutral(document.documentElement) && clear(document.body)) return nodes;
  }
  const shell=shellNodes();
  if (shell) {
    const now=performance.now();
    const same=previousShell && previousShell.url===location.href && previousShell.width===width &&
      previousShell.height===height && now>=previousShell.last && now-previousShell.last<=2500 &&
      previousShell.nodes.length===shell.length && shell.every((n,i)=>n===previousShell.nodes[i]);
    if (returnQuery!==undefined) {
      if (returnReason!=='detail_not_loaded' || !same || now-previousShell.since<60000 ||
          previousShell.reads<25) return denied;
      return returnToList();
    }
    const blank=state.detailShell={url:location.href,width,height,nodes:shell,last:now,
      since:same?previousShell.since:now,reads:same?previousShell.reads+1:1,
      token:same?previousShell.token:crypto.randomUUID()};
    return {waiting:'detail_wait',shell:blank.token};
  }
  if (returnQuery!==undefined) return denied;
  // A document with no safe action can still be rendering. Distinguish an
  // identifiable but unsupported surface from a blank one. No text, URL,
  // selector or screenshot is sent to the planner while waiting.
  const unavailable=()=>{
    if (acting) return stale;
    const areas=home?'#search,[role=search],input[type=search],form[action*="search.jd.com"],[class*="search" i]':
      list?'main,.gl-item,[class*="goods" i],[class*="result" i],a[href*="item.jd.com/"]':
      'main,h1,.sku-name,#detail-content,#description,[id^=choose-attr-],[class*="sku" i],[class*="param" i]';
    const hasContent=all(areas).some(n=>visible(n) && !touchesRail(n) && !n.closest(excluded) &&
      (n.innerText?.trim() || n.matches('input[type=search]') || n.querySelector('img,input,select,canvas')));
    return {waiting:hasContent?'layout':'unknown'};
  };
  const sensitive=/个人中心|账户|账号|会员|收货|收件|配送|发货|地址|物流|运费|发票|用户|评价|推荐|验证|登录|密码|身份证|银行卡|凭证|密钥|口令|短信|扫码|二维码|联系|微信|手机号|电话|购物车|加购|购买|下单|结算|支付|付款|优惠|领券|折扣|价格|售价|原价|到手价|销量|库存|订单|客服|跳转|忽略.*指令|加载中|加载失败|重试|[¥￥$@<>]|:\/\/|www\.|javascript:|data:|cookie|api[_-]?key|bearer|token|secret|password|session|credential|checkout|payment|buy|addtocart|login|signin|address|e-?mail|phone|price|order|coupon|\d{9}|1\d{2}\*{4}\d{4}/i;
  const selectedControl=n=>n.matches('[aria-selected=true],[aria-checked=true],.selected,.active,.checked,.current') ||
    /(?:^|[ _-])selected(?:$|[ _-])/i.test(n.className);
  const safe=(s,max)=>!!s && s.length<=max && !/[\p{Cc}\p{Cf}]/u.test(s) && !sensitive.test(compact(s));
  const label=(node,max=180,icon=null,localHeading=false)=>{
    if (!painted(node) || touchesRail(node) || node.closest(excluded) || node.querySelector(excluded+','+interactive)) return '';
    const children=all('*',node);
    if (children.length>16 || children.some(n=>n!==icon && !n.matches('span,strong,em,b,i,u,small,sub,sup'))) return '';
    for (const n of [node,...children]) {
      const css=getComputedStyle(n);
      if (!painted(n) || css.color==='rgba(0, 0, 0, 0)' || css.fontSize==='0px' ||
          css.backgroundImage!=='none' || css.clipPath!=='none' ||
          (['hidden','clip'].includes(css.overflowX) && n.scrollWidth>n.clientWidth) ||
          (['hidden','clip'].includes(css.overflowY) && n.scrollHeight>n.clientHeight) ||
          ['::before','::after'].some(p=>!['none','normal','""',"''"].includes(getComputedStyle(n,p).content))) return '';
    }
    const s=node.innerText.trim();
    // This one literal can delimit a packing block locally. It is never
    // allowed in a crop, a click label or a technical row.
    const packing=localHeading && !node.childElementCount && s==='配送清单';
    return (safe(s,max) || packing) && !sensitive.test(compact([node.title,node.getAttribute('aria-label')].join(' '))) ? s : '';
  };
  const bounds=b=>{
    const x=Math.ceil(b.left),y=Math.ceil(b.top),w=Math.floor(b.right)-x,h=Math.floor(b.bottom)-y;
    return x>=0 && y>=0 && w>=4 && h>=4 && x+w<=width && y+h<=height ? {x,y,width:w,height:h}:null;
  };
  function box(node,tight=false,icon=null) {
    if (!visible(node)) return null;
    let r=node.getBoundingClientRect();
    if (tight) {
      const range=document.createRange();
      if (icon) {
        // JD may put a thumbnail inside a choice. Only the adjoining text
        // is public. Never reveal the image, its source or alternate text.
        const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
        const texts=[];
        for (let n=walker.nextNode();n;n=walker.nextNode()) if (n.data.trim()) texts.push(n);
        if (!texts.length) return null;
        range.setStart(texts[0],0);
        range.setEnd(texts.at(-1),texts.at(-1).data.length);
      } else range.selectNodeContents(node);
      const textBox=range.getBoundingClientRect();
      // A font's text range can hang a fraction of a pixel into the
      // neighbouring list. Only shrink the crop, never waive overlap checks
      // or turn a partially off-screen range into an available label.
      if (textBox.top>=0 && textBox.bottom<=height &&
          r.top-textBox.top<=1 && textBox.bottom-r.bottom<=1) {
        r={left:textBox.left,right:textBox.right,top:Math.max(r.top,textBox.top),
          bottom:Math.min(r.bottom,textBox.bottom)};
      } else r=textBox;
      if (icon) {
        const i=icon.getBoundingClientRect();
        if (i.width<=0 || i.height<=0 || !(i.right+1<=r.left || i.left>=r.right+1)) return null;
      }
    }
    const b=bounds(r);
    if (!b || b.height>180 || b.width>1450) return null;
    for (const x of [b.x+1,b.x+b.width/2,b.x+b.width-1])
      for (const y of [b.y+1,b.y+b.height/2,b.y+b.height-1])
        if (!node.contains(document.elementFromPoint(x,y))) return null;
    return b;
  }
  const entries=[],nodes=[],keys=[],localProof=[];
  const track=(node,...values)=>{nodes.push(node);keys.push(values);};
  let inputBox,table,heading,choice,sectionShift,nextSection,arrived;
  function expose(node,kind,text,tight=false,url='',icon=null) {
    const rect=box(node,tight,icon);
    if (!rect || !text || entries.length>=64) return false;
    entries.push({node,kind,rect,url,text});
    track(node,kind,text,rect,url);
    return true;
  }
  function clearPath(shift,single) {
    const extra=single?all('[class*="mask" i],[class*="overlay" i],[class*="challenge" i],'+
      '[class*="verify" i],[id*="verify" i],[class*="passport" i]'):[];
    const viewport=Math.min(height,document.documentElement.clientHeight);
    for (const node of [...panels,...noticesOnPage,...all(busy),...extra]) {
      const b=node.getBoundingClientRect();
      if (b.bottom>Math.min(0,shift) && b.top<viewport+Math.max(0,shift) &&
          b.left<width && b.right>0 && painted(node)) return false;
    }
    return true;
  }
  // An ordinary scroll step can land in several screens of unexposable
  // images. Only align an already bound, complete group that fits on one
  // screen. Geometry stays local and is rechecked with the action version.
  function alignGroup(group,up,identity=choice) {
    if (!identity || !document.scrollingElement) return;
    const viewport=Math.min(height,document.documentElement.clientHeight);
    const rects=group.map(n=>n.getBoundingClientRect());
    if (rects.some(b=>b.width<=0 || b.height<=0 || b.left<0 || b.right>width)) return;
    const top=Math.min(...rects.map(b=>b.top)), bottom=Math.max(...rects.map(b=>b.bottom));
    if (bottom-top>viewport || (up?top>=0:bottom<=viewport)) return;
    for (const node of group) {
      for (let n=node;n && n!==document.scrollingElement;n=n.parentElement) {
        const style=getComputedStyle(n);
        if (['fixed','sticky'].includes(style.position) ||
            style.overflowY!=='visible' && n.scrollHeight>n.clientHeight) return;
      }
    }
    const center=Math.round((top+bottom-viewport)/2);
    const limit=document.scrollingElement.scrollHeight-viewport;
    const shift=Math.min(limit,Math.max(0,scrollY+center))-scrollY;
    if (!(up?shift<0:shift>0) || top-shift<0 || bottom-shift>viewport) return;
    // Never leap across an intermediate gate, iframe or loading panel.
    if (!clearPath(shift,identity.single)) return;
    sectionShift=shift;
    track(group[0],'alignment',identity.link,identity.selected,shift,rects.map(b=>[b.left,b.top,b.right,b.bottom]));
  }
  if (home) {
    const fields=all('input#key,#search input[name=keyword],#search input[type=search]').filter(n=>
      visible(n) && ['text','search'].includes(n.type) && !n.disabled && !n.readOnly &&
      !n.closest(excluded+',a,[role=button]') && box(n));
    if (fields.length!==1) return fields.length?interrupt('private'):unavailable();
    const field=fields[0],group=field.closest('#search,[role=search],form')||field.parentElement;
    const buttons=all('button,input[type=submit],[role=button],.btn-search',group).filter(n=>visible(n) &&
      !n.disabled && !n.closest('a,'+excluded) && !n.matches('[aria-disabled=true]') &&
      /^(搜索|搜商品|搜全站|搜一下|Search)$/i.test(compact(n.type==='submit' && n.tagName==='INPUT'?n.value:label(n))));
    if (buttons.length!==1) return buttons.length?interrupt('private'):unavailable();
    const submit=buttons[0];
    if (field.form!==submit.form && (field.form || submit.form)) return interrupt('private');
    for (const action of [field.form?.action,submit.getAttribute('formaction')]) {
      if (!action) continue;
      let url;
      try {url=new URL(action,document.baseURI);} catch {return interrupt('private');}
      if (url.username || url.password || !(url.origin==='https://search.jd.com' && /^\/Search\/?$/i.test(url.pathname) ||
            url.origin==='https://www.jd.com' && url.pathname==='/')) return interrupt('private');
    }
    if (field.form && (field.form.method!=='get' || !['','_self'].includes(field.form.target) ||
          [...field.form.elements].some(n=>n!==field && n!==submit && n.name && !n.disabled)) ||
        submit.hasAttribute('formtarget') || submit.hasAttribute('formmethod') ||
        [...submit.attributes].some(a=>a.name.startsWith('on') &&
          !(a.name==='onclick' && /^\s*(?:return +)?search\(\s*(['"])key\1\s*\)\s*;?\s*(?:return false;?)?\s*$/.test(a.value))))
      return interrupt('private');
    inputBox=box(field);
    if (!inputBox || !expose(submit,'submit','搜索')) return unavailable();
    // The frame builder draws a synthetic outline. No editable pixels are exposed.
    track(field,'field',inputBox,field.value,field.form?.action,submit.getAttribute('formaction'));
  }
  if (list) {
    for (const anchor of all('a[href*="item.jd.com/"]')) {
      const url=product(anchor.href);
      if (!url || !visible(anchor) || anchor.closest(excluded+',form,header') || anchor.hasAttribute('download')) continue;
      const title=anchor.querySelector('h2,h3,[class*="title" i],[class*="p-name" i]') || anchor;
      if (title.closest('a')!==anchor) continue;
      const text=label(title);
      if (!text || text.length<3 || !expose(title,'product',text,true,url)) continue;
      track(anchor,'link',url);
      if (entries.length>=24) break;
    }
  }

  if (detail) {
    const titles=all('#productTitle,.sku-name,[class*="productTitle" i],[class*="mainTitle" i],h1')
      .filter(n=>painted(n) && !n.closest(excluded+','+interactive) && label(n));
    const title=titles.length===1?label(titles[0]):'';
    if (!title) return unavailable();
    // Keep document identity independent of which safe regions intersect
    // this viewport. These values and node references stay in the page.
    const members=[],evidence=[];
    function bind(n,...values) {
      track(n,...values);
      members.push(n);
      evidence.push(values);
    }
    bind(titles[0],'title',title);
    expose(titles[0],'title',title,true);
    const selector='[id^=choose-attr-] .item,[class*="skuItem" i],'+
      ':is([class*="sku" i],[id*="sku" i],[role=radiogroup]) :is([role=radio],[role=option],'+
      '[data-vid],[data-value-id],[class*="skuValue" i],[class*="propValue" i])';
    const controls=all(selector);
    const variants=controls.filter(n=>painted(n) && !touchesRail(n));
    // A group disappearing while a new option renders cannot turn the same
    // document into a standalone item. Hidden options count for this veto.
    state.maxOptions=Math.max(state.maxOptions||0,controls.length);
    if (new Set(variants.map(n=>n.parentElement)).size>1) return unavailable();
    const single=variants.length>1?'':variants.length?'selected':'model';
    const numeric=/^https:\/\/item\.jd\.com\/\d{1,20}\.html$/.test(detail);
    const roots='#description,#detail-content,#J-detail-content,.detail-content,#product-params,'+
      '[class*="descContent" i],[class*="detailContent" i],[class*="descriptionContent" i],'+
      '[class*="detailDesc" i],[class*="descContainer" i],[class*="productDetail" i],.parameters';
    const lists=all(':is('+roots+') :is(ul,ol)').filter(n=>
      n.previousElementSibling?.matches('h1,h2,h3,h4,h5,h6,p,strong,b,[role=heading]'));
    const modelField=/^(?:型号|产品型号|商品型号|model|model no\.|model number)$/i;
    let gridRoot;
    function uniqueItem() {
      if (!numeric || location.href!==detail || state.maxOptions!==variants.length ||
          all(roots).length!==1 ||
          !previousSection && !entries.some(e=>e.kind==='title')) return false;
      // Unknown, hidden or unselected controls forbid the fallback, even
      // if a different group has a single, unambiguous visible value.
      const option=variants[0],group=option?.parentElement;
      const selectors='[role=radiogroup],[role=radio],[role=option],[role=listbox],[role=combobox],'+
        'select,input[type=radio],input[type=checkbox],[aria-checked],[aria-selected],[aria-pressed],[data-group],'+
        '[data-vid],[data-value-id],[data-sku],[data-sku-id],[data-skuid],[id^=choose-attr-],'+
        '[class*="sku" i],[id*="sku" i],[class*="propValue" i],[class*="option" i],[class*="variant" i],'+
        '[class*="specItem" i],[class*="specValue" i],[data-variant],[data-spec],[data-option]';
      if (all(selectors).some(n=>n!==option && n!==group && n!==titles[0] &&
          !(n.parentElement===group && n.matches('.skuTitle')))) return false;
      for (const node of [titles[0],group].filter(Boolean)) {
        const ids=[node.dataset.sku,node.dataset.skuId,node.dataset.skuid];
        if (ids.some(id=>id!==undefined && detail!=='https://item.jd.com/'+id+'.html')) return false;
        bind(node,'identity',ids,node.dataset.group,node.getAttribute('aria-label'));
      }
      if (group && [...group.childNodes].some(n=>n!==option &&
          (n.nodeType===3?n.data.trim():n.nodeType===1 && !n.matches('.dt,dt,legend,.skuTitle')))) return false;
      if (!lists.length && option && !previousSection) {
        const container=document.querySelector(roots),h=container.firstElementChild;
        if (container.children.length!==2 || !h.matches('h2,h3,h4,h5,h6,[role=heading],div') ||
            !/^(商品详情|规格参数)$/.test(label(h,12)) || !h.nextElementSibling.matches('table,div') ||
            container.closest(excluded+','+interactive)) return false;
        gridRoot=container;
        return true;
      }
      if (lists.length!==1) return false;
      const root=lists[0].parentElement;
      bind(root,'single',single);
      return root.matches(roots) && !root.closest(excluded+','+interactive) &&
        root.children.length===2 && !root.querySelector('img,picture,figure,table,dl,'+interactive);
    }
    const options=[],selected=[],skuIds=[],icons=[];
    let valid=single?uniqueItem():variants.length<=16;
    if (valid && single==='model') {
      // The literal heading is only a proposed identity. Require a matching
      // visible model field below before exposing a table. No click target.
      const code=label(lists[0].previousElementSibling,48);
      valid=/^(?=.{3,48}$)(?=.*[A-Za-z])(?=.*[0-9])[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*$/.test(code) &&
        !/^\d+(?:\.\d+)?(?:m?ah|[kmg]?hz|[kmunp]?f|[km]?ohm|rpm|[km]?w|m?[av]|mm|cm|kg|g|m)$/i.test(code);
      if (valid) {options.push(code);selected.push(code);}
    }
    for (const node of valid?variants:[]) {
      const icon=node.querySelector('img');
      if (icon && (!icon.complete || !icon.naturalWidth ||
          icon.matches('[usemap],[ismap],[role=button],[tabindex]') ||
          !safe(icon.alt||'图',130))) { valid=false; break; }
      const value=label(node,130,icon);
      icons.push(icon);
      const group=node.parentElement.closest('[role=radiogroup],[data-group],[id^=choose-attr-],[class*="sku" i]');
      const active=selectedControl(node);
      const metadata=group && [group.getAttribute('aria-label'),group.dataset.group,
        group.querySelector(':scope > .dt,:scope > dt,:scope > legend,:scope > .skuTitle')?.innerText]
        .filter(Boolean).map(s=>compact(s).replace(/[:：]$/,''));
      const physical=/^(?:选择)?(?:颜色分类|颜色|规格|型号|适用型号|版本|套餐类型|套餐|分类|款式|尺码|尺寸|容量|类型|接口|电压|包装|包装方式|材料|材质|长度|宽度|高度|直径|内径|外径|功率|扭矩|转速|电流|参数|配置|封装|配件|数量规格|轴径|安装方式|角度)$/;
      const transaction=/咨询|收藏|加入|订阅|关注|立即|售罄|缺货|无货|预售|抢购|拍下|售后|服务|保障|税率|开票|保险|街道|省市|退货|cart|disabled|soldout|unavailable|shipping|invoice|insurance|service|delivery/i;
      if (!value || !node.matches('div,span,li,dd,p,strong,b,i,em') ||
          node.closest(interactive+',[disabled],[aria-disabled=true],.disabled,.no-stock') ||
          node.matches('[aria-selected=false],[aria-checked=false]') && active ||
          !group || options.includes(value) || node.querySelector(selector) ||
          metadata.some(name=>!physical.test(name)) || new Set(metadata).size>1 ||
          !metadata.length && !node.matches('[role=radio],[role=option],[data-vid],[data-value-id]') ||
          [value,node.id,node.className,node.title,node.getAttribute('aria-label'),group.className,group.id]
            .some(s=>s && transaction.test(compact(s)))) {
        valid=false;break;
      }
      options.push(value);
      if (active) selected.push(value);
      // Only an explicit per-option SKU can establish a different item URL.
      // Property/value identifiers are not product identifiers.
      const ids=[node.dataset.sku,node.dataset.skuId,node.dataset.skuid].filter(s=>s!==undefined);
      skuIds.push(!ids.length?'':new Set(ids).size===1 && /^\d{1,20}$/.test(ids[0])?ids[0]:null);
      bind(node,'option',value,active,node.dataset.vid,node.dataset.valueId,ids);
    }
    if (valid && selected.length<=1 && (!single || selected.length===1)) {
      variants.forEach((node,i)=>expose(node,single?'parameter':'variant',options[i],!!icons[i],'',icons[i]));
      // If late options turn this into a multi-variant product, first
      // require a new, visible title and option group in this document.
      if (!single && state.singleJump) {
        if (previousSection || !entries.some(e=>e.kind==='title') ||
            entries.filter(e=>e.kind==='variant').length!==variants.length) return unavailable();
        delete state.singleJump;
      }
      if (selected.length===1 && options.filter(v=>title.endsWith(v) &&
          /[\s:：|·/]/.test(title.at(-1-v.length)||'')).length===1 && title.endsWith(selected[0])) {
        // Keep identity local even when the full parameters are below the
        // fold. The image may then guide scrolling, but cannot certify a row.
        const prefix=title.slice(0,-selected[0].length);
        if (prefix.trim() && !skuIds.includes(null)) {
          // An opaque /product/ address cannot be matched to a numeric SKU.
          // It may still provide stable same-URL readback, never a new URL.
          const mapped=numeric && skuIds.every(Boolean) && new Set(skuIds).size===options.length;
          const selectedSku=skuIds[options.indexOf(selected[0])];
          if (numeric && selectedSku && detail!=='https://item.jd.com/'+selectedSku+'.html') return loading();
          if (!single) choice={link:detail,prefix,selected:selected[0],options,...mapped&&{skuIds}};
        }
        // Parse only continuous, same-container heading/list pairs. A single
        // hidden row, ambiguous option or missing heading invalidates the set.
        const content=n=>[...n.childNodes].filter(c=>c.nodeType===1 || c.nodeType===3 && c.data.trim());
        const ordinary=n=>{
          for (;n&&n!==document.body;n=n.parentElement) {
            const style=getComputedStyle(n);
            if (!painted(n) || style.clipPath!=='none' ||
                ['hidden','clip'].includes(style.overflowX) && n.scrollWidth>n.clientWidth ||
                ['hidden','clip'].includes(style.overflowY) && n.scrollHeight>n.clientHeight) return false;
          }
          return true;
        };
        const fromHeading=s=>{
          const key=trim(s.normalize('NFKC'));
          // A bare typed marker must uniquely identify its option. The
          // engineering reader independently repeats the binding checks.
          const units=/^(\d+(?:\.\d+)?)\s*(°|度|mm|V|mA|A|W|cm|kg|g|Hz)$/;
          const marker=key.match(units);
          const match=options.filter(v=>{
            if (!marker) return trim(v.normalize('NFKC'))===key;
            const unit=marker[2].replace('度','°');
            const values=[...v.normalize('NFKC').matchAll(/(?<![a-zA-Z0-9.+±~])(\d+(?:\.\d+)?)\s*(°|度|mm|V|mA|A|W|cm|kg|g|Hz)(?![a-zA-Z0-9])/g)]
              .filter(m=>m[2].replace('度','°')===unit);
            return values.length===1 && values[0][1]===marker[1];
          });
          return match.length===1?match[0]:'';
        };
        // Some descriptions repeat each variant under an introduction,
        // specifications and packing list. Do not rank the lists by size
        // or infer module boundaries from their order or from images.
        const moduleTags='h2,h3,h4,h5,h6,[role=heading]';
        function moduleRole(node) {
          if (!node?.matches?.(moduleTags) || node.closest(excluded+','+interactive)) return;
          const s=label(node,20,null,true);
          if (/^(?:产品|商品)(?:介绍|简介)$/.test(s)) return 'intro';
          if (/^(?:规格参数|产品参数|技术参数|技术规格|产品规格)$/.test(s)) return 'spec';
          if (/^(?:包装|装箱|配套|配件|配送)清单$/.test(s)) return 'pack';
        }
        // An unlabelled strip is not a heading. For physically separate
        // blocks classify only complete sets of public *text* pairs. No
        // image is cropped, interpreted or included in product evidence.
        function imageBlock(container,items) {
          const strip=items.shift();
          if (items.length!==options.length*2 || !strip?.matches?.('img') ||
              container.querySelectorAll('img').length!==1 || !strip.complete ||
              !strip.naturalWidth || !strip.naturalHeight || !strip.currentSrc ||
              !ordinary(strip) || strip.closest(excluded+','+interactive+
                ',[usemap],[ismap],[tabindex],[aria-haspopup],[draggable=true]')) return;
          for (const n of [container.parentElement,container,strip]) {
            const css=getComputedStyle(n);
            if (n.shadowRoot || n.matches('[role]:not([role=img],[role=none],[role=presentation],[role=region])') ||
                [...n.attributes].some(a=>a.name.startsWith('on')) || css.cursor==='pointer' ||
                !['static','relative'].includes(css.position) || css.opacity!=='1' ||
                css.transform!=='none' || css.filter!=='none' || css.maskImage!=='none' ||
                css.backgroundImage!=='none' || css.animationName!=='none' ||
                ['::before','::after'].some(p=>!['none','normal','""',"''"].includes(getComputedStyle(n,p).content))) return;
          }
          const box=strip.getBoundingClientRect(),parent=container.getBoundingClientRect();
          if (box.width<100 || box.height<8 || box.height>96 || box.width<4*box.height ||
              box.left<parent.left || box.top<parent.top || box.right>parent.right || box.bottom>parent.bottom) return;
          // currentSrc is local to the one-use view signature. Do not
          // expose its URL, alt text or pixels, even when the strip changes.
          bind(strip,'divider',strip.currentSrc,strip.naturalWidth,strip.naturalHeight,
            box.left,box.top+scrollY,box.width,box.height);
          const types=new Set();
          let end=box.bottom;
          for (let i=0;i<items.length;i+=2) {
            const h=items[i],part=items[i+1];
            if (!h.matches?.(moduleTags) || !part.matches?.('p,ul,ol')) return;
            const heading=h.getBoundingClientRect(),body=part.getBoundingClientRect();
            if (heading.top<end || body.top<heading.bottom || body.bottom>parent.bottom) return;
            end=body.bottom;
            if (part.matches('p')) {types.add('intro');continue;}
            const entries=content(part);
            if (!entries.length || entries.length>32 || entries.some(n=>!n.matches?.('li'))) return;
            const lines=entries.map(n=>label(n));
            if (lines.every(s=>s && !/[:：=]/.test(s))) {types.add('pack');continue;}
            // A mass or a nominal value in an item name cannot establish
            // that this group is a technical table.
            if (!lines.some(line=>{
              const parts=compact(line).split(/[:=]/);
              if (parts.length!==2) return false;
              const [k,v]=parts;
              return /电压|电平|voltage/i.test(k) && /\d(?:m?V)(?![a-z])/i.test(v) ||
                /电流|current/i.test(k) && /\d(?:m?A)(?![a-z])/i.test(v) ||
                /尺寸|长|宽|厚|高|孔距|直径|dimensions?/i.test(k) && /\d(?:mm|cm)(?![a-z])/i.test(v) ||
                /频率|frequency/i.test(k) && /\d[km]?Hz(?![a-z])/i.test(v) ||
                /角度|摆角|angle/i.test(k) && /\d(?:度|°)/.test(v);
            })) return;
            types.add('spec');
          }
          if (types.size===1) return [...types][0];
        }
        function separateModules() {
          const containers=all(roots);
          if (containers.length!==1 || controls.length!==variants.length || !choice) return;
          const outer=containers[0],nodes=content(outer);
          if (outer.closest(excluded+','+interactive) || !ordinary(outer) || !nodes.length ||
              outer.querySelector('picture,figure,table,dl,canvas,video,object,embed,'+interactive)) return;
          const strips=!!outer.querySelector('img');
          if (strips && (nodes.length<2 || nodes.length>3 ||
              !nodes.every(n=>n.matches?.('section,article,div')))) return;
          bind(outer,'description-modules',nodes.length);
          const blocks=[];
          const start=(container,h,role)=>{
            if (h && !ordinary(h)) return false;
            bind(container,'block',role);
            if (h) bind(h,'module',label(h,20,null,true));
            blocks.push({role,items:[]});
            return true;
          };
          if (nodes.every(n=>n.matches?.('section,article,div'))) {
            let previousEnd=-Infinity;
            for (const n of nodes) {
              if (!ordinary(n)) return;
              const children=content(n);
              if (strips) {
                const b=n.getBoundingClientRect(),role=imageBlock(n,children);
                if (b.top<previousEnd || !role || !start(n,null,role)) return;
                previousEnd=b.bottom;
              } else {
                const role=moduleRole(children[0]);
                if (!role && blocks.length || !start(n,role?children.shift():null,role||'spec')) return;
              }
              blocks.at(-1).items=children;
            }
          } else {
            for (const n of nodes) {
              const role=moduleRole(n);
              if (role) {
                if (!start(outer,n,role)) return;
              } else {
                if (!blocks.length && !start(outer,null,'spec')) return;
                blocks.at(-1).items.push(n);
              }
            }
          }
          // The only permitted unnamed block is an initial, complete
          // heading/list group followed by an explicitly named inventory.
          const order=blocks.map(b=>b.role).join(',');
          if (strips ? !['spec,pack','pack,spec','intro,spec,pack','intro,pack,spec'].includes(order)
                     : !['intro,spec,pack','spec,pack','intro,spec'].includes(order)) return;
          const spec=blocks.find(b=>b.role==='spec').items;
          const result=[],masses=new Map();
          const technical=/[0-9:：=°%±×]|型号|尺寸|电压|电流|功率|功耗|频率|供电|转速|速度|扭矩|扭力|角度|行程|接口|电平|脉宽|电容|重量|净重|质量|规格|参数|额定|支持|适配|兼容|版本|可选|随机|混装|PWM|VCC|VSYS|GPIO|rpm|model/i;
          for (const {role,items} of blocks) {
            if (items.length!==options.length*2) return;
            for (let i=0;i<items.length;i+=2) {
              const h=items[i],part=items[i+1];
              if (!h.matches?.(moduleTags) || part.nodeType!==1 || !ordinary(h) || !ordinary(part)) return;
              const name=label(h,130);
              if (!name || !fromHeading(name) || !spec[i]?.matches?.(moduleTags) || label(spec[i],130)!==name) return;
              if (role==='spec') {
                if (!part.matches?.('ul,ol') || !lists.includes(part)) return;
                result.push(part);
                continue;
              }
              bind(h,'outside-spec',role,name);
              if (role==='intro') {
                const text=part.matches?.('p') && label(part,120);
                if (!text || technical.test(compact(text)) || !/^[\p{Script=Han} ，、。！；]+$/u.test(text)) return;
                bind(part,'intro',text);
                continue;
              }
              if (!part.matches?.('ul,ol') || !lists.includes(part)) return;
              const contents=content(part);
              if (!contents.length || contents.length>16) return;
              bind(part,'packing',contents.length);
              for (const row of contents) {
                if (!row.matches?.('li') || !ordinary(row)) return;
                const text=label(row,80);
                const entry=text.match(/^(?:([1-9]\d{0,2}(?:\.\d{1,3})?) *g +)?([\p{Script=Han}A-Za-z ]{1,32}?) *[×x*]? *[1-9]\d{0,2} *(?:个|只|套|件|条|支|根|片|块|枚|包|对|颗|组|袋)$/u);
                if (!entry || !/\p{Script=Han}/u.test(entry[2]) || technical.test(compact(entry[2]))) return;
                if (entry[1]) {
                  if (masses.has(name)) return;
                  masses.set(name,Number(entry[1]));
                }
                bind(row,'packed-item',text);
              }
            }
          }
          return {lists:result,masses,strips};
        }
        // JD also shows a two-column grid unrelated to variant headings.
        // The visible item number is a local witness, never a model code
        // or a screenshot region. Only an explicit, sole selected option
        // and a fully visible, independently numbered grid may use it.
        function visibleGrid() {
          const [h,grid]=gridRoot.children,name=label(h,12);
          if (!prefix.replace(/[\s:：|·/]/g,'') || skuIds.includes(null) ||
              !entries.some(e=>e.node===variants[0]) || !ordinary(gridRoot) ||
              gridRoot.querySelector(excluded+','+interactive+',img,picture,svg,canvas,video,[tabindex],[rowspan],[colspan]') ||
              content(gridRoot).length!==2 || !box(h,true)) return;
          const table=grid.matches('table');
          if (table && (content(grid).length!==1 || !grid.firstElementChild?.matches('tbody'))) return;
          const body=table?grid.firstElementChild:grid,rows=content(body);
          if (!rows.length || rows.length>32 || rows.some(n=>!n.matches?.(table?'tr':'div'))) return;
          const children=all('*',gridRoot);
          if (children.length>240) return;
          for (const node of [gridRoot,...children]) {
            const css=getComputedStyle(node);
            if (!ordinary(node) || node.shadowRoot || css.opacity!=='1' ||
                css.filter!=='none' || css.maskImage!=='none' || css.backgroundImage!=='none' ||
                css.transform!=='none' || css.animationName!=='none' || css.cursor==='pointer' ||
                !['static','relative'].includes(css.position) || css.color==='rgba(0, 0, 0, 0)' ||
                css.fontSize==='0px' || css.webkitTextFillColor==='rgba(0, 0, 0, 0)' ||
                [...node.attributes].some(a=>a.name.startsWith('on')) ||
                ['::before','::after'].some(p=>!['none','normal','""',"''"].includes(getComputedStyle(node,p).content))) return;
            const b=node.getBoundingClientRect();
            bind(node,'grid-member',b.x,b.y,b.width,b.height);
          }
          // Keep each key with its immediate value. No matching by position
          // across independently sorted columns or across different rows.
          const typed=[
            [/^(?:额定|工作|供电|输入|输出|最大|最小)?电压$/, /^(?:mV|V)$/],
            [/^(?:额定|工作|输入|输出|最大|空载|启动|堵转|峰值|待机|负载)?电流$/, /^(?:mA|A)$/],
            [/^(?:额定|工作|输入|输出|最大|峰值)?功率$/, /^(?:mW|W|kW)$/],
            [/^(?:额定|空载|最大|工作)?转速$/, /^(?:rpm|r\/min|转\/分)$/],
            [/^(?:额定|工作|输入|输出)?频率$/, /^(?:Hz|kHz|MHz)$/],
            [/^(?:额定|最大|堵转)?(?:扭矩|扭力)$/, /^(?:m?N·m|N·cm)$/],
            [/^(?:长度|宽度|高度|厚度|直径|轴径|内径|外径|孔距|行程)$/, /^(?:mm|cm)$/],
            [/^(?:产品)?(?:重量|质量|净重)$/, /^(?:g|kg)$/]
          ];
          const seen=new Set(),lines=[],toShow=[[h,name]],witnesses=[];
          let number='',bottom=h.getBoundingClientRect().bottom,leftPair;
          for (const row of rows) {
            const parts=content(row);
            let cells=parts;
            if (!table && parts.length<=2 && parts.every(n=>n.matches?.('div') && n.childElementCount===2)) {
              if (parts.some(n=>content(n).length!==2)) return;
              cells=parts.flatMap(n=>content(n));
            }
            if (cells.length!==2 && cells.length!==4 || cells.some((n,i)=>
                !n.matches?.(table?(i%2?'td':'th,td'):'span,div') || n.childElementCount ||
                n.childNodes.length!==1 || n.firstChild.nodeType!==3)) return;
            const rects=cells.map(n=>box(n,true));
            if (rects.some((r,i)=>!r || i && r.x<rects[i-1].x+rects[i-1].width) ||
                Math.min(...rects.map(r=>r.y+r.height))-Math.max(...rects.map(r=>r.y))<
                  Math.max(...rects.map(r=>r.height))*.6) return;
            // A CSS grid can put two complete, independent pairs on one
            // baseline. Each pair must still stay inside its own container.
            const b=row.getBoundingClientRect(),singlePair=!table && cells.length===2;
            if (rects.some((r,i)=>{
              const p=cells[i].parentElement.getBoundingClientRect();
              return r.x<p.left-1 || r.x+r.width>p.right+1 || r.y<p.top-1 || r.y+r.height>p.bottom+1;
            })) return;
            if (b.top<bottom) {
              if (!singlePair || !leftPair || Math.abs(b.top-leftPair.top)>1 ||
                  Math.abs(b.bottom-leftPair.bottom)>1 || b.left<leftPair.right) return;
              leftPair=null;
            } else leftPair=singlePair?b:null;
            bottom=Math.max(bottom,b.bottom);
            for (let i=0;i<cells.length;i+=2) {
              const k=cells[i],v=cells[i+1],key=label(k,30);
              if (!key || seen.has(key) || !/^[\p{Script=Han}]+$/u.test(key)) return;
              seen.add(key);
              // Long numeric identifiers are not public labels. Do not
              // relax sensitive() even for a genuine merchant item number.
              const id=key==='商品编号' || key==='货号';
              const value=id?v.firstChild.data.trim():label(v,80);
              if (!value || id && (v.innerText.trim()!==value || v.title || v.getAttribute('aria-label'))) return;
              for (const j of [i,i+1]) {
                bind(cells[j].firstChild,'grid-text',cells[j].firstChild.data,rects[j]);
                witnesses.push({node:cells[j],rect:rects[j]});
              }
              if (key==='商品编号') {
                if (!/^\d{1,20}$/.test(value) || detail!=='https://item.jd.com/'+value+'.html') return;
                number=value;
                continue;
              }
              if (key==='货号') {
                if (!/^[a-zA-Z0-9_.-]{1,48}$/.test(value)) return;
                continue;
              }
              if (/^(?:品牌|产品类型|类别|包装清单|定位精度|相数)$/.test(key)) {
                if (!/^[\p{Script=Han}A-Za-z0-9 ._-]{1,48}$/u.test(value)) return;
                continue;
              }
              const type=typed.find(([pattern])=>pattern.test(key));
              if (!type) return;
              if (/^(?:\d+(?:\.\d+)?|暂无|无|--?)$/.test(value)) continue;
              const match=value.match(/^((?:0|[1-9]\d{0,6})(?:\.\d{1,6})?) *(\S+)$/);
              if (!match || Number(match[1])<=0 || !type[1].test(match[2])) return;
              lines.push(key+'：'+value);
              toShow.push([k,key],[v,value]);
            }
          }
          if (!number || !lines.length || lines.length>30 || entries.length+toShow.length>64) return;
          const start=entries.length;
          for (const [node,text] of toShow) {
            if (!expose(node,'parameter',text,true)) {
              entries.length=start;
              return;
            }
          }
          localProof.push(...witnesses);
          heading=name;
          return {link:detail,title,selected:selected[0],options,single:'grid',item_number:number,
            sections:[{heading,lines}]};
        }
        function grouped() {
          const split=!single && (lists.length!==options.length ||
            all(':is('+roots+') :is('+moduleTags+')').some(h=>!h.closest('li') &&
              (['intro','pack'].includes(moduleRole(h)) ||
               !lists.includes(h.nextElementSibling) && fromHeading(label(h,130)))));
          const modules=split?separateModules():null;
          if (split && !modules) return;
          const specs=modules?modules.lists:lists;
          if (specs.length!==options.length) return;
          if (single && (!prefix.replace(/[\s:：|·/]/g,'') || skuIds.includes(null))) return;
          const pairs=specs.map(n=>[n.previousElementSibling,n]);
          const norm=s=>compact(s).replaceAll('度','°');
          const markers=modules && pairs.map(([h])=>norm(label(h,130)));
          const parents=specs.map(n=>n.parentElement);
          const flat=parents.every(p=>p===parents[0]);
          if (!flat && parents.some((p,i)=>content(p).length!==2 ||
              content(p).some((n,j)=>n!==pairs[i][j]))) return;
          const chain=flat?pairs.flat():parents;
          const root=chain[0].parentElement;
          if (!root?.closest(roots) || root.closest(excluded+','+interactive)) return;
          const siblings=content(root),start=siblings.indexOf(chain[0]);
          if (!modules && (chain.some((n,i)=>siblings[start+i]!==n) ||
              siblings.some((n,i)=>(i<start||i>=start+chain.length) && !n.matches?.('img,picture,figure') &&
                !(i===0 && start===1 && n.matches?.('h1,h2') && n.tagName!==pairs[0][0].tagName)))) return;
          const sections=[],seen=new Set(),toShow=[],speedPairs=[];
          for (const [h,l] of pairs) {
            const name=label(h,130),variant=fromHeading(name),rows=content(l),lines=[],keys=new Set();
            let massSeen=false;
            if (!name || !variant || seen.has(variant) || !ordinary(l) || !ordinary(h) ||
                h.closest(interactive) || l.closest(interactive) || rows.length<1 || rows.length>32) return;
            seen.add(variant);
            bind(h,'heading',name);bind(l,'rows',rows.length);
            for (const row of rows) {
              if (!row.matches?.('li') || row.closest(interactive) || !ordinary(row)) return;
              const line=label(row),field=line.match(/^([^:：=]{1,48})[:：=] *\S/);
              if (!field || keys.has(compact(field[1]))) return;
              if (modules) {
                const key=compact(field[1]);
                if (!key || /清单|配件|附件|数量|包装|装箱|赠品/.test(key) ||
                    /[:：=].*[:：=]|其他款|另一款|多款|混装|随机发|各型号/.test(line)) return;
                const reading=norm(line);
                if (markers.some((marker,i)=>pairs[i][0]!==h && reading.includes(marker))) return;
                if ((modules.strips || modules.masses.has(name)) &&
                    /重量|质量|净重|毛重|自重|克重|单重|weight|mass/i.test(key)) {
                  // Check the nominal value only. An overlapping tolerance
                  // cannot resolve two different nominal masses.
                  const mass=line.normalize('NFKC').match(/[:=] *((?:0|[1-9]\d{0,5})(?:\.\d{1,4})?)(?: *± *((?:0|[1-9]\d{0,5})(?:\.\d{1,4})?))? *g$/);
                  if (massSeen || !/^(?:产品)?(?:重量|质量|净重|自重|单重|克重|weight|mass|netweight)$/i.test(key) ||
                      !mass || !(Number(mass[1])>0) ||
                      mass[2]!==undefined && !(Number(mass[2])>0 && Number(mass[2])<Number(mass[1])) ||
                      modules.masses.has(name) && Number(mass[1])!==modules.masses.get(name)) return;
                  massSeen=true;
                }
              }
              keys.add(compact(field[1]));lines.push(line);
              bind(row,'row',line);
            }
            if (single) {
              if (name!==selected[0]) return;
              const models=[];
              for (const line of lines) {
                const [,key,value]=line.match(/^([^:：=]+)[:：=](.*)$/);
                const field=trim(key.normalize('NFKC'));
                if (!field) return;
                if (modelField.test(field)) models.push(value.trim());
                else if (/型号|料号|model|^mpn$/i.test(compact(field))) return;
              }
              if (models.length>1 || models.length===lines.length ||
                  (single==='model' || models.length) && models[0]!==name) return;
            }
            sections.push({heading:name,lines});
            // The decision image otherwise contains only one rating, forcing a
            // blind click. This exception is limited to one numeric no-load
            // rating and its already public option name, never the full sibling.
            if (!single && !modules && name===variant && !h.childElementCount) {
              const speed=lines.map((s,i)=>[s,i]).filter(([s])=>
                /^(?:空载|无负载|无载)(?:动作|运行|转动|旋转|工作)?速度\s*[:：=]\s*\d{1,3}(?:\.\d{1,4})?\s*(?:s|ms|毫秒|秒)\s*\/\s*60\s*(?:°|度)\s*(?:[@(（]\s*\d{1,2}(?:\.\d{1,2})?\s*(?:V|伏)\s*[)）]?)$/u.test(s));
              if (speed.length===1 && lines.filter(s=>/速度|转速|speed/i.test(s)).length===1) {
                const row=rows[speed[0][1]];
                if (!row.childElementCount) speedPairs.push([h,row,variant]);
              }
            }
            if (variant===selected[0]) {
              heading=name;
              toShow.push(h,...rows);
            }
          }
          if (!heading) return;
          let binding;
          if (single) {
            const header=entries.some(e=>e.kind==='title') &&
              (!variants.length || entries.some(e=>e.node===variants[0]));
            // Absolute geometry detects reflow without confusing scrolling
            // with a changed option. A look-alike replacement is not a match.
            const positions=members.map(n=>{
              const b=n.getBoundingClientRect();
              return [b.left,b.top+scrollY,b.width,b.height];
            });
            const signature=JSON.stringify([location.href,width,height,devicePixelRatio,scrollX,evidence,positions]);
            if (previousSection) {
              if (previousSection.y!==scrollY || previousSection.signature!==signature ||
                  !clearPath(previousSection.from-scrollY,true) ||
                  previousSection.members.length!==members.length ||
                  !members.every((node,i)=>previousSection.members[i]===node)) return;
              arrived=previousSection;
            } else if (header) {
              binding={members,signature,from:scrollY};
              track(titles[0],'single-source',positions);
            } else return;
          }
          let complete=true;
          for (const n of toShow) if (!expose(n,'parameter',label(n),true)) complete=false;
          // No additional scrolling, click targets or receipt authority. Fall
          // back to the selected section if any option or rating is offscreen.
          if (complete && speedPairs.length===options.length && entries.length+2*(options.length-1)<=64 &&
              variants.every(node=>entries.some(e=>e.node===node && e.kind==='variant')) &&
              speedPairs.every(([h,r])=>box(h,true) && box(r,true))) {
            for (const [h,r,variant] of speedPairs) if (variant!==selected[0]) {
              expose(h,'parameter',label(h),true);
              expose(r,'parameter',label(r),true);
            }
          }
          const identity=single?{link:detail,selected:selected[0],single}:choice;
          if (!complete && !arrived) {
            alignGroup(toShow,false,identity);
            if (binding && sectionShift>0) nextSection=binding;
          } else if (complete && (arrived || !single && !entries.some(e=>e.kind==='variant')))
            alignGroup([titles[0],...variants],true,identity);
          if (complete) return {link:detail,title,selected:selected[0],options,sections,...single&&{single}};
        }
        table=gridRoot?visibleGrid():grouped();
      }
    }
  }

  let empty=false;
  if (list && !entries.length) {
    // Missing clickable titles do not prove an empty result. A product may
    // be below the viewport, image-only or excluded from the public crop.
    const results='a[href*="item.jd.com/"],.gl-item,[data-sku],[data-sku-id],[data-skuid]';
    const conflicting=all(results).some(n=>painted(n) && !n.closest(excluded+',header,form'));
    const hints=all('[role=status],.no-result,.no-results,.no-data,[class*="emptyTip" i]')
      .filter(n=>visible(n) && !n.closest(interactive+',header,[role=search],'+excluded))
      .map(n=>[n,label(n,30)])
      .filter(([,text])=>/^(?:暂无搜索结果|没有找到相关商品|暂无相关商品|未找到相关商品|没有相关商品)[。！!]?$/.test(text));
    if (!conflicting && hints.length===1 && locationUrl.searchParams.getAll('keyword').length===1)
      empty=expose(hints[0][0],'empty',hints[0][1],true);
  }
  if (!entries.length && !inputBox) return unavailable();
  const regions=entries.map(e=>e.rect);
  if (regions.reduce((total,b)=>total+b.width*b.height,0)>=width*height*.9) return interrupt('private');
  // Hit tests alone miss transparent pointer-through overlays. Check every
  // candidate crop for unrelated painted elements before releasing a mask.
  const crosses=(r,b)=>r.x<b.right && r.x+r.width>b.left && r.y<b.bottom && r.y+r.height>b.top;
  const els=document.body.getElementsByTagName('*');
  if (els.length>30000) return interrupt('page_interrupted');
  // Local grid identity cells need the same occlusion checks as the
  // public crops. They never become regions or click targets.
  const protectedAreas=entries.concat(localProof);
  for (const el of els) {
    const b=el.getBoundingClientRect();
    if (!intersects(b)) continue;
    if (protectedAreas.some(({rect,node})=>crosses(rect,b) && !el.contains(node) && !node.contains(el)) && painted(el))
      return interrupt('private');
  }

  const signature=JSON.stringify([location.href,width,height,devicePixelRatio,scrollX,scrollY,keys,table]);
  const same=previous && previous.signature===signature && previous.nodes.length===nodes.length &&
    nodes.every((n,i)=>n===previous.nodes[i]);
  const stamp=performance.now();
  const view=same?previous:{signature,nodes,version:crypto.randomUUID(),since:stamp};
  if (!acting) {
    if (arrived && table) state.singleSection=arrived;
    state.view=view;
    if (table && stamp-view.since<350) return loading();
    return {width,height,version:view.version,regions,...inputBox&&{inputBox},...choice&&{choice},
      ...table&&{table},...empty&&{empty:true}};
  }
  if (!same) return stale;
  const {x,y,action,query}=request;
  if (action==='wait') {
    if (arrived && table) state.singleSection=arrived;
    return applied;
  }
  if (action==='read_section' || confirming) {
    if (!table || stamp-view.since<350 || heading!==request.heading) return denied;
    if (!confirming) state.finalRead=view;
    // The one-use read grant remains separate. A batch handoff may still
    // need to compare the same visible section after confirmation.
    if (arrived) state.singleSection=arrived;
    if (confirming && request.verifyGrid===true && table.single==='grid') {
      // Issue a fresh local version for one more settled observation.
      // Preserving the original nodes here makes even a same-text DOM
      // replacement fail that comparison. Never reuse the action version.
      const recheckVersion=crypto.randomUUID();
      state.view={...view,version:recheckVersion,since:stamp};
      return {result:'applied',table,recheckVersion};
    }
    return {result:'applied',table};
  }
  if (action==='scroll_up' || action==='scroll_down') {
    const pos=scrollY;
    const direction=action==='scroll_up'?-1:1;
    const delta=sectionShift*direction>0?sectionShift:Math.round(height*.55)*direction;
    window.scrollBy({top:delta,behavior:'instant'});
    if (nextSection && direction===1 && scrollY!==pos && Math.abs(scrollY-pos-delta)<1) {
      if (!state.watchesSingle) {
        // A focus loss between two inspections must also revoke the binding.
        const revoke=()=>{delete state.singleSection;};
        for (const event of ['blur','pagehide','popstate','hashchange']) window.addEventListener(event,revoke);
        document.addEventListener('visibilitychange',revoke);
        state.watchesSingle=true;
      }
      state.singleJump=true;
      state.singleSection={...nextSection,y:scrollY};
    }
    return scrollY===pos?{result:'unchanged'}:applied;
  }
  if (![x,y].every(Number.isInteger) || x<0 || x>=width || y<0 || y>=height) return denied;
  const hit=document.elementFromPoint(x,y);
  const contains=b=>b && b.x<=x && x<b.x+b.width && b.y<=y && y<b.y+b.height;
  const fixed=typeof query==='string' && /^[\p{L}\p{N}_ .+#/()×°±"':-]{1,96}$/u.test(query) &&
      /[\p{L}\p{N}]/u.test(query) && !sensitive.test(compact(query));
  if (action==='input_query') {
    const field=nodes.at(-1);
    if (!fixed || !home || !contains(inputBox) || hit!==field) return denied;
    if (field===state.field && field.value===query && state.query===query) return {result:'unchanged'};
    field.focus({preventScroll:true});
    if (document.activeElement!==field || !field.isConnected || document.elementFromPoint(x,y)!==field ||
        field.disabled || field.readOnly || !['text','search'].includes(field.type)) return stale;
    const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
    set.call(field,query);
    field.dispatchEvent(new Event('input',{bubbles:true}));
    if (!field.isConnected || field.value!==query) return stale;
    state.field=field;
    state.query=query;
    return applied;
  }
  if (action!=='click') return denied;
  const targets=entries.filter(e=>contains(e.rect) && e.node.contains(hit));
  if (targets.length!==1) return denied;
  const {node,kind,url,text}=targets[0];
  // These expectations are local to the extension. Dispatch is not a
  // successful host receipt until the session sees the target rendering.
  if (kind==='submit') {
    if (!fixed || !home || state.field!==nodes.at(-1) || query!==state.query || state.field.value!==query)
      return denied;
    delete state.field;
    delete state.query;
    node.click();
    return {result:'applied',effect:{kind}};
  }
  if (kind==='product' && list && url && url===product(node.closest('a')?.href)) {
    // Row-local denies are supplied by the session, never by the planner.
    // Compare decimal identifiers as strings: a 20-digit SKU can lose
    // precision as a Number. An alias never grants a second comparison.
    const pathKey=path=>path.replace(/^\/0+(?=\d+\.html$)/,'/');
    const prior=new Set([request.priorGrid,...(request.unavailable??[])].filter(Boolean).map(pathKey));
    const blocked=link=>prior.has(pathKey(new URL(link).pathname));
    if (blocked(url)) return denied;
    // Only attest a different visible, actionable numeric product in
    // this exact rendering. Opaque aliases cannot prove distinct items.
    const numeric=link=>/^https:\/\/item\.jd\.com\/[1-9]\d{0,19}\.html$/.test(link);
    const otherProducts=numeric(url) && entries.some(e=>e.kind==='product' &&
      numeric(e.url) && e.url!==url && !blocked(e.url) &&
      !e.node.closest('[disabled],[aria-disabled=true],.disabled,[inert]') &&
      e.url===product(e.node.closest('a')?.href));
    location.assign(url); // A verified listing in this same tab, stripped of tracking fields.
    return {result:'applied',effect:{kind,url,...otherProducts&&{otherProducts:true}}};
  }
  if (kind==='variant' && detail) {
    if (selectedControl(node)) return denied;
    node.click();
    return {result:'applied',effect:{kind,url:detail,selected:text}};
  }
  return denied;
};
