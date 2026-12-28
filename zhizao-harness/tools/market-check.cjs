// Read-only marketplace probe. Only public product fields and bounded crops of
// the relevant controls, product thumbnails and detail images may leave Chrome.
const fs = require('node:fs/promises');
const {inspectStatus,watcher,terminalGate}=require('./market-wait.cjs');
const {resolveBrowser}=require('./market-browser.cjs');
const path = require('node:path');
const { chromium } = require(require.resolve('playwright', {
  paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')],
}));

const root = process.env.ZHIZAO_WEB_STATE ||
  path.join(process.env.LOCALAPPDATA || path.join(require('node:os').homedir(), '.cache'), 'ZhizaoHarness', 'preflight', 'web');
const options = { channel: 'chrome', headless: true, args: ['--disable-sync'] };

function canonicalProduct(raw, platform) {
  let u;
  try { u = new URL(raw); } catch { return null; }
  if (u.protocol !== 'https:' || u.username || u.password || u.port) return null;
  if (platform!=='Amazon' && ([...u.searchParams.keys()].some(key=>
      /^(?:action|do|method|checkout|trade|addcart|addtocart|buy|buynow|pay|order|submit|redirect|redirecturl|returnurl|targeturl)$/i.test(key.replace(/[_-]/g,''))) ||
      /(?:addtocart|checkout|buynow|order|payment)/i.test(u.hash))) return null;
  if (platform === 'JD' && u.hostname==='item.jd.com' && /^\/(?:\d{1,20}|product\/[A-Za-z0-9_-]{22})\.html$/.test(u.pathname))
    return u.origin + u.pathname;
  if (platform === 'Taobao' && /^(item\.taobao\.com|detail\.tmall\.com)$/.test(u.hostname) &&
      /^\/item\.html?\/?$/i.test(u.pathname) && u.searchParams.getAll('id').length===1 &&
      /^\d{1,20}$/.test(u.searchParams.get('id') || ''))
    return u.origin + '/item.htm?id=' + u.searchParams.get('id');
  const asin = u.pathname.match(/\/dp\/([A-Z0-9]{10})(?:\/|$)/);
  if (platform === 'Amazon' && u.hostname === 'www.amazon.com' && asin) return u.origin + '/dp/' + asin[1];
  return null;
}

function searchUrl(platform, query) {
  const q = encodeURIComponent(query);
  return { Taobao: 'https://s.taobao.com/search?q=' + q, JD: 'https://search.jd.com/Search?keyword=' + q,
    Amazon: 'https://www.amazon.com/s?k=' + q }[platform];
}
function pageGate(url, title, text) {
  // When called by page.evaluate, keep the text inside the page. A login modal
  // may appear on the search URL without changing the top-level title.
  const host=new URL(url===undefined?location.href:url).hostname;
  const jd=/(^|\.)jd\.com$/.test(host);
  const compact=value=>value.replace(/[\s\u200b-\u200d\ufeff]+/g,'');
  // JD also uses a native overlay instead of a passport iframe. Require two
  // adjacent login methods, not the promotional heading or a header link.
  const jdMethods=value=>/手机扫码安全登录.{0,120}(?:密码登录|短信登录)|(?:密码登录|短信登录).{0,120}手机扫码安全登录/.test(compact(value));
  let dialog='',login=false,inline=true,challenge=false;
  if (url===undefined) {
    url=location.href;
    title=document.title;
    text=document.body?.innerText || '';
    for (const frame of document.querySelectorAll('iframe[src]')) {
      if (!frame.offsetWidth || !frame.offsetHeight || getComputedStyle(frame).visibility!=='visible') continue;
      if (/^https:\/\/(?:cfe\.m|verify|sec)\.jd\.com\/|\/(?:captcha|punish)\b/i.test(frame.src)) challenge=true;
      if (/^https:\/\/(?:passport\.jd|login(?:\.m)?\.taobao|login\.tmall)\.com\//i.test(frame.src)) login=true;
    }
    // A blocking modal may follow a long product list. Never send its text
    // out of the page, or use reviews further down the page to infer a gate.
    const layers=new Set(document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog],[role=alert],[aria-modal=true]'));
    if (document.elementFromPoint) {
      // A fixed panel may have no dialog role and follow thousands of cards.
      for (let el=document.elementFromPoint(innerWidth/2,innerHeight/2);el && el!==document.body;el=el.parentElement)
        if (getComputedStyle(el).position==='fixed') layers.add(el);
    }
    // Avoid reclassifying the text of a fading or hidden panel as inline
    // login. Body.innerText can still contain its labels at opacity zero.
    inline=layers.size===0;
    for (const el of layers) {
      if (!el.getClientRects().length || getComputedStyle(el).visibility!=='visible' ||
          el.checkVisibility?.({checkOpacity:true,checkVisibilityCSS:true})===false) continue;
      const label=(el.innerText||'').slice(0,550);
      dialog+='\n'+label;
      if (jd && jdMethods(label)) login=true;
    }
    const prompt=dialog+'\n'+text.slice(0,1500);
    login ||= /请(?:先)?登录后(?:再)?(?:搜索|查看|继续)|登录后即可(?:搜索|查看)/.test(prompt) ||
      (jd ? /^[ \t]*(?:请(?:先)?)?(?:手机)?扫码登录[ \t]*$/m.test(prompt) : /扫码登录/.test(prompt));
  }
  if (inline && host==='www.jd.com' && jdMethods(text.slice(0,1500))) login=true;
  const surface=title+' '+dialog+' '+text.slice(0,550);
  if (/(^|\.)(jd|taobao|tmall)\.com$/.test(host)) {
    const notice=compact(surface);
    if (/[账帐][号户](?:当前|状态|登录|访问|安全|使用|操作|存在|出现|检测到|有|已|被|可能|暂时|发生|遭到|暂|：|:){0,5}(?:异常|风险|隐患|受限|限制|冻结|锁定|封禁|被盗|违规|禁止登录|无法登录|暂停(?:使用|登录))|(?:限制|禁止|暂停)(?:该|此|您的?)?[账帐][号户](?:登录|访问|使用)|(?:异常|风险)账[号户]|account(?:suspended|restricted|locked|abnormal|atrisk)/i.test(notice))
      return 'account_abnormal';
    if (/(?:访问|请求|操作|流量|环境)(?:已|存在|有|受到|被|暂时|安全){0,3}(?:受限|限制|风险|拒绝)|禁止访问|您暂无权限|限制访问|访问被拒绝|accessdenied/i.test(notice))
      return 'restricted';
  }
  if (challenge || host==='cfe.m.jd.com' ||
      /captcha|punish|verify\.jd\.com|sec\.jd\.com/i.test(url.split('?')[0]) ||
      /滑动验证|请完成安全验证|请完成验证|拖动.{0,8}滑块.{0,8}验证|验证失败.{0,12}重试|点击.{0,6}验证|验证后继续|are you a robot|verify you are human|enter the characters you see/i.test(surface)) return 'site_challenge';
  // JD can put this exact message on a login shell or behind a long list.
  // Only classify the public notice. It says nothing about account health.
  const throttled=/(?:访问|操作|请求)(?:过于|太过|太)频繁|too many requests/i.test(surface);
  if (jd &&
      /当前(?:页面|界面)异常[，,。.!！]?请(?:尝试)?刷新(?:页面)?(?:或|或者)切换(?:账户|账号)(?:试试|重试)?/.test(
        (title+' '+dialog+' '+text).replace(/[\s\u200b-\u200d\ufeff]+/g,'')))
    return throttled?'site_throttled':'site_page_error';
  if (login || /passport(?:\.m)?\.jd\.com|login(?:\.m)?\.(?:taobao|tmall)\.com|\/ap\/signin/.test(url.split('?')[0]) ||
      (jd ? /^(?:京东(?:商城)?[-_·—]?(?:用户|会员|账号|欢迎)?登录|欢迎登录(?:京东(?:商城)?)?)$/.test(compact(title))
          : /欢迎登录|登录淘宝|淘宝网.*登录/.test(title))) return 'sign_in_requested';
  if (throttled) return 'site_throttled';
  if (/(^|\.)(jd|taobao|tmall)\.com$/.test(host) &&
      /(?:当前|访问|请求|页面|界面|环境|系统|网络|账号|账户|操作|流量).{0,15}(?:异常|受限|风险)|访问被拒绝|您暂无权限|稍后再试.{0,18}风险/.test(
        (title+' '+text.slice(0,1800)).replace(/\s+/g,''))) return 'page_interrupted';
  return null;
}
// Only a fixed reason leaves the renderer. JD sometimes embeds the blocking
// page in a separate, visible JD frame. Never fetch a frame URL, read form
// fields or forward an image of the page to distinguish this from login.
const blockedContexts=new WeakMap();
async function documentGate(page) {
  // Remember even a transient notice seen while checking a visual crop.
  // The guard may be polled again after the notice has disappeared.
  const scope=page.context?.() || page;
  const platform=/(^|\.)jd\.com$/.test(new URL(page.url()).hostname)?'JD':'Taobao';
  if (!blockedContexts.has(scope)) blockedContexts.set(scope,new Map());
  const stops=blockedContexts.get(scope);
  if (stops.has(platform)) return stops.get(platform);
  const reason=await renderedGate(page);
  if (terminalGate(reason) && !stops.has(platform)) stops.set(platform,reason);
  return stops.get(platform) || reason;
}
async function renderedGate(page) {
  const url=page.url(),jd=/(^|\.)jd\.com$/.test(new URL(url).hostname);
  const route=pageGate(url,'','');
  const taobao=/(^|\.)(taobao|tmall)\.com$/.test(new URL(url).hostname);
  if (route && !jd && !taobao) return route;
  const reason=await page.evaluate(pageGate);
  if (!(jd || taobao) || terminalGate(reason)) return reason;
  let notice;
  for (const frame of page.mainFrame?.()?.childFrames?.() || []) {
    const source=frame.url();
    if (!(jd ? /^https:\/\/(?:[\w-]+\.)*jd\.com\//i : /^https:\/\/(?:[\w-]+\.)*(?:taobao|tmall)\.com\//i).test(source)) continue;
    let element;
    try {
      element=await frame.frameElement();
      const visible=await element.evaluate(el=>{
        if (!el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) return false;
        const r=el.getBoundingClientRect();
        const left=Math.max(r.left,0),top=Math.max(r.top,0);
        const right=Math.min(r.right,innerWidth),bottom=Math.min(r.bottom,innerHeight);
        return right-left>=100 && bottom-top>=40 && document.elementFromPoint((left+right)/2,(top+bottom)/2)===el;
      });
      if (visible) {
        const embedded=await frame.evaluate(pageGate);
        if (frame.url()!==source) continue;
        if (terminalGate(embedded)) return embedded;
        if (embedded==='site_page_error' || embedded==='site_challenge') notice=embedded;
      }
    } catch { /* An unmounted frame cannot confirm a site notice. */ }
    finally { await element?.dispose().catch(()=>{}); }
  }
  if (reason==='site_challenge' || reason==='site_throttled' || reason==='site_page_error') return reason;
  return notice || reason || route;
}
function responseGate(reason,throttled) {
  if (terminalGate(reason) || reason==='site_challenge' || reason==='sign_in_requested') return reason;
  return throttled?'site_throttled':reason;
}
function matches(text, term) {
  const thread=/^m\s*(\d+(?:\.\d+)?)$/i.exec(term.trim());
  if (thread) {
    return new RegExp('(?<![a-z0-9])m\\s*'+thread[1].replace('.','\\.')+'(?![0-9]|\\.[0-9])','i').test(text.normalize('NFKC'));
  }
  const voltage=/^(\d+(?:[.]\d+)?)\s*v$/i.exec(term.trim());
  if (voltage) {
    const value=voltage[1].replace('.','\\.');
    return new RegExp('(?<![0-9.])'+value+'\\s*v','i').test(text.normalize('NFKC'));
  }
  const folded = v => v.normalize('NFKC').toLowerCase().replace(/×/g,'x').replace(/[^a-z0-9\u4e00-\u9fff]/g, '');
  return Boolean(folded(term)) && folded(text).includes(folded(term));
}

const listings = {
  JD: 'a[href*="item.jd.com/"],[data-sku],[data-skuid],[data-sku-id]',
  Taobao: 'a[href*="item.taobao.com/"],a[href*="detail.tmall.com/"]',
  Amazon: 'a[href*="/dp/"],[data-asin]:not([data-asin=""])',
};
const origins = {JD:'search.jd.com',Taobao:'s.taobao.com',Amazon:'www.amazon.com'};

// Runs inside the browser. Return only product links and labels, never entire cards or page text.
function listingLabels(nodes, allowLegacyJdSku) {
  const found = [];
  for (const node of nodes.slice(0, 180)) {
    if (!node.getClientRects().length) continue;
    const sku = node.getAttribute('data-sku') || node.getAttribute('data-skuid') || node.getAttribute('data-sku-id');
    const anchor = node.matches('a') ? node : node.querySelector('a[href*="item.jd.com/"],a[href*="/dp/"]');
    const href = anchor?.href || (allowLegacyJdSku && /^\d+$/.test(sku || '') ? 'https://item.jd.com/'+sku+'.html':'');
    const label = node.querySelector('h2,[class*="title" i],[class*="p-name" i]')?.innerText ||
      node.getAttribute('title') || node.querySelector('img')?.alt || anchor?.innerText ||
      (!node.childElementCount && node.innerText) || '';
    const text = label.trim().split('\n')[0].replace(/\s+/g,' ').slice(0,180);
    if (href && text && !/^(?:加载中|请稍候|正在加载(?:中|商品|搜索结果|商品详情)?|loading)[.。… ]*$/i.test(text) &&
        !/我的账户|我的账号|收货地址|收件人|欢迎回来|登录名|个人中心|\S+@\S+\.\S+|1\d{2}\*{4}\d{4}/.test(text))
      found.push({href,text});
  }
  return found;
}
function publicListings(platform,query,links) {
  const candidates=[], seen=new Set();
  for (const link of links) {
    const url=canonicalProduct(link.href,platform);
    if (!url || seen.has(url) || !link.text) continue;
    seen.add(url);
    candidates.push({url,title:link.text,status:'search_result',selectedSkuVerified:false});
    if (candidates.length===10) break;
  }
  return {platform,query,candidates,status:candidates.length?'results_observed':'no_extractable_listing'};
}
async function inspect(context, platform, row, {searchOnly=false, withEvidence=false}={}) {
  const page = await context.newPage();
  const base = { platform, query: row.query, candidates: [] };
  const search = searchUrl(platform, row.query);
  try {
    const response = await page.goto(search, {waitUntil: 'domcontentloaded', timeout: 13000});
    const origin = new URL(page.url()).hostname;
    async function gateEvidence() {
      const title = await page.title();
      const body = await page.locator('body').innerText({timeout:2200}).catch(()=>'');
      if (withEvidence) {
        // Whitelisted public signals only. The query string and account content stay in the browser.
        base.evidence = {observedAt:new Date().toISOString(), http:response?.status(),
          finalHost:new URL(page.url()).hostname,
          publicMarkers:['安全验证','滑动验证','验证失败','请完成验证','暂无搜索结果','没有找到','欢迎登录'].filter(s=>(title+' '+body).includes(s))};
      }
      return responseGate(pageGate(page.url(),title,body),response?.status?.()===429);
    }
    const gated = await gateEvidence();
    if (gated) return {...base, status: gated};
    if (!response?.ok()) return {...base, status: 'site_http_error', http: response?.status()};
    if (origin!==origins[platform]) return {...base, status:'unexpected_destination'};
    const selectors = listings[platform];
    await page.locator(selectors).first().waitFor({timeout: 3000}).catch(()=>{});
    const lateGate = await gateEvidence();
    if (lateGate) return {...base,status:lateGate};
    const finalHost = new URL(page.url()).hostname;
    if (finalHost!==origins[platform]) return {...base,status:'unexpected_destination'};
    const links = await page.locator(selectors).evaluateAll(listingLabels,platform==='JD');
    if (withEvidence) Object.assign(base.evidence,{listingNodes:links.length,
      linksToCanonicalProduct:links.filter(l=>canonicalProduct(l.href,platform)).length});
    if (row.discovery) return {...base,...publicListings(platform,row.query,links)};
    const seen = new Set();
    for (const link of links) {
      const url = canonicalProduct(link.href, platform);
      if (!url || seen.has(url) || !link.text) continue;
      seen.add(url);
      const terms=row.listing_terms?.length?row.listing_terms:[row.model || row.query];
      if (!terms.every(t=>matches(link.text,t))) continue;
      const multipleVariants=(row.other_variants || []).some(t=>matches(link.text,t));
      base.candidates.push({url, title: link.text, status:multipleVariants?'variant_selection_needed':'search_result',
        modelMention:true, selectedSkuVerified:false});
    }
    base.candidates.sort((a,b)=>Number(b.modelMention)-Number(a.modelMention));
    base.candidates = base.candidates.slice(0,3);
    const candidate = base.candidates.find(c => c.status==='search_result');
    if (candidate && !searchOnly) {
      try {
        const r = await page.goto(candidate.url, {waitUntil:'domcontentloaded',timeout:10000});
        const title = await page.title();
        const gate=responseGate(platform==='JD' || platform==='Taobao'?await documentGate(page):pageGate(page.url(),title,''),r?.status?.()===429);
        if (gate) return {...base,status:gate,candidates:[]};
        if (r?.ok() && canonicalProduct(page.url(), platform) === candidate.url &&
            (row.listing_terms || [row.model || row.query]).every(t=>matches(title,t)) &&
            !(row.other_variants || []).some(t=>matches(title,t))) {
          candidate.title = title.slice(0,180);
          candidate.status='product_page_model_observed';
          candidate.selectedSkuVerified=false;
        }
      } catch { /* The independently observed search result remains usable. */ }
    }
    return {...base,status:base.candidates.length?'results_observed':seen.size?'no_model_match':'no_extractable_listing'};
  } catch (err) {
    return {...base,status:err.name==='TimeoutError'?'timeout':'network_unavailable'};
  } finally { await page.close(); }
}

const productTitles = '#productTitle,.sku-name,[class*="skuName" i],[class*="mainTitle" i],[class*="productTitle" i]';
const productHeadings = 'h1,'+productTitles;
const productOptions = '[id^="choose-attr-"] .item,[class*="skuItem" i],[id^="variation_"] li';

async function observeProduct(page,platform,query,url,title) {
  const result={platform,query,candidates:[]};
  const labels=nodes=>nodes.filter(n=>n.getClientRects().length)
    .map(n=>(n.innerText || n.title || n.getAttribute('aria-label') || '').trim().replace(/\s+/g,' ').slice(0,180))
    .filter(v=>v && !/我的账户|我的账号|收货地址|收件人|欢迎回来|登录名|个人中心|\S+@\S+\.\S+|1\d{2}\*{4}\d{4}/.test(v)).slice(0,16);
  const names=await page.locator(productTitles).evaluateAll(labels);
  const name=names[0] || (await page.locator('h1').evaluateAll(labels))[0];
  if (!name || /^(京东|淘宝网|亚马逊|商品详情|Amazon\.com|加载中|请稍候|正在加载(?:商品|详情|商品详情)?|loading)[.… ]*$/i.test(name) ||
      /商品不存在|商品已下架|商品已失效|页面不存在|找不到该商品/i.test(title+' '+name))
    return {...result,status:'product_page_unconfirmed'};
  const options=[...new Set(await page.locator(productOptions).evaluateAll(labels))];
  const candidate={url,title:name,options,status:'product_page_observed',selectedSkuVerified:false};
  return {...result,status:'results_observed',candidates:[candidate]};
}

async function checkDirect(context, row, {withEvidence=false}={}) {
  const offer=row.direct;
  const result={platform:offer.platform,query:row.query,requestedUrl:offer.url,variant:offer.variant,
    selectedSkuVerified:false};
  const canonical=canonicalProduct(offer.url,offer.platform);
  if (!canonical) return {...result,status:'unsupported_product_url'};
  const page=await context.newPage();
  try {
    const response=await page.goto(offer.url,{waitUntil:'domcontentloaded',timeout:14000});
    await page.locator(productHeadings).first().waitFor({timeout:2500}).catch(()=>{});
    const title=await page.title();
    const body=await page.locator('body').innerText({timeout:2000}).catch(()=>'');
    if (withEvidence) {
      result.evidence={observedAt:new Date().toISOString(),http:response?.status(),finalHost:new URL(page.url()).hostname,
        finalProduct:canonicalProduct(page.url(),offer.platform),
        publicMarkers:['安全验证','滑动验证','验证码','欢迎登录','商品详情'].filter(s=>(title+' '+body).includes(s))};
    }
    const gate=responseGate(pageGate(page.url(),title,body),response?.status?.()===429);
    if (gate) return {...result,status:gate};
    if (!response?.ok() || canonicalProduct(page.url(),offer.platform)!==canonical)
      return {...result,status:'product_page_unconfirmed'};
    if (row.discovery) return await observeProduct(page,offer.platform,row.query,canonical,title);
    const heading=await page.locator(productHeadings).allTextContents();
    const label=[title,...heading].join(' ').slice(0,600);
    result.modelMention=row.listing_terms.every(t=>matches(label,t));
    result.title=title.slice(0,160);
    if (!row.modelSpecified) return {...result,status:'product_page_opened_no_model_reference'};
    if (!result.modelMention) return {...result,status:'model_unconfirmed'};
    const selection=await page.locator('[aria-checked="true"],[role="option"][aria-selected="true"],#choose-attr-1 .selected,#choose-attr-2 .selected,#variation_color_name .selection,#variation_style_name .selection,[class*="skuItem"][class*="selected" i]').evaluateAll(nodes=>
      nodes.filter(n=>n.getClientRects().length).map(n=>[n.textContent,n.getAttribute('title'),n.getAttribute('aria-label')].filter(Boolean).join(' ')).slice(0,20));
    if (withEvidence) Object.assign(result.evidence,{matchedTerms:row.listing_terms.filter(t=>matches(label,t)),
      visibleSelectionCount:selection.length,requestedOptionLabelObserved:!!offer.variant && selection.some(s=>matches(s,offer.variant))});
    if ((row.other_variants||[]).some(t=>matches(offer.variant,t) || selection.some(label=>matches(label,t))))
      return {...result,status:'selected_option_conflicts_with_model'};
    const variantObserved=!!offer.variant && selection.some(s=>matches(s,offer.variant));
    const mixedTitle=(row.other_variants||[]).some(t=>matches(label,t));
    const isSinglePublicSku=(offer.platform==='JD' || offer.platform==='Amazon') && !mixedTitle;
    if (!offer.variant && !isSinglePublicSku || offer.variant && !variantObserved)
      return {...result,status:'model_observed_variant_unconfirmed'};
    if (mixedTitle && !(row.mixed_selection_groups?.length &&
        row.mixed_selection_groups.every(group=>group.some(term=>selection.some(s=>matches(s,term))))))
      return {...result,status:'model_observed_variant_unconfirmed'};
    const activeIds=await page.locator('#ASIN,input[name="ASIN"],input[name="skuId"],input[name="sku_id"],[aria-checked="true"][data-sku],[aria-checked="true"][data-skuid],[aria-selected="true"][data-sku-id]').evaluateAll(nodes=>
      nodes.map(n=>n.value||n.getAttribute('data-sku')||n.getAttribute('data-skuid')||n.getAttribute('data-sku-id')));
    // A server can echo a query-string skuId while showing its default selection.
    if (!offer.sku || !activeIds.includes(offer.sku))
      return {...result,status:variantObserved?'option_label_observed_sku_unconfirmed':'model_observed_sku_unconfirmed'};
    return {...result,status:'sku_and_model_observed',selectedSkuVerified:true};
  } catch(err) {return {...result,status:err.name==='TimeoutError'?'timeout':'network_unavailable'};}
  finally {await page.close();}
}

async function profileBusy(real) {
  if (process.platform!=='win32') return false;
  // Chromium permits shared reads of its empty singleton lock. Check only
  // whether it allows a second writer. Never write the lock or touch login data.
  try {
    const handle=await fs.open(path.join(real,'lockfile'),'r+');
    await handle.close();
    return false;
  } catch (e) { return e.code==='EBUSY'; }
}

async function launchDomestic({profile:real,executable},visible,onBusy) {
  if (await profileBusy(real) && !(onBusy && await onBusy(real)))
    return {status:'project_profile_in_use'};
  // Let the browser arbitrate the profile lock. Never inspect login files or attach
  // to another running browser, including another procurement session.
  try {
    const context=await chromium.launchPersistentContext(real,{executablePath:executable,args:options.args,headless:!visible,
      acceptDownloads:false,locale:'zh-CN',timeout:8000});
    return {context};
  } catch (e) {
    return {status:/ProcessSingleton|profile.*in use|existing browser session|用户数据目录已被使用|exitCode=21\b/i.test(e.message)?
      'project_profile_in_use':'project_profile_unavailable'};
  }
}

// Resolve once per platform, including failures. A restriction, closed window
// or later edit to local settings cannot redirect this session to a new profile.
function domesticPool(visible) {
  const sites=new Map(),profiles=new Map(),closing=new Map();
  async function open(platform,onBusy) {
    let config;
    try { config=await resolveBrowser(root,platform); }
    catch (error) { return {status:error.status || 'project_profile_not_configured'}; }
    if (!profiles.has(config.profile)) profiles.set(config.profile,launchDomestic(config,visible,onBusy));
    return profiles.get(config.profile);
  }
  return {
    get(platform,onBusy) {
      if (!sites.has(platform)) sites.set(platform,open(platform,onBusy));
      return sites.get(platform);
    },
    async close() {
      await Promise.allSettled([...sites.values()].map(async pending=>{
        const {context}=await pending;
        if (!context) return;
        if (!closing.has(context)) closing.set(context,context.close().catch(()=>{}));
        await closing.get(context);
      }));
    },
  };
}

// The separate manual sign-in helper is JD-only. Its caller owns the context.
async function domesticBrowser(visible,onBusy,platform='JD') {
  return domesticPool(visible).get(platform,onBusy);
}

// Discovery is a single platform operation. Keep the legacy multi-platform BOM input separate.
async function probe(rows) {
  if (!Array.isArray(rows) || !rows.length || rows.length>3 || rows.some(r => typeof r?.query!=='string' || !r.query.trim() || r.query.length>220))
    throw Error('Expected 1–3 bounded procurement queries.');
  if (rows.some(r=>'discovery' in r || 'platform' in r || 'url' in r)) {
    const [{platform,query,discovery,url}]=rows;
    if (rows.length!==1 || discovery!==true || !Object.hasOwn(origins,platform) || typeof platform!=='string' ||
        /[\x00-\x1f\x7f]/.test(query) || Object.keys(rows[0]).some(k=>!['discovery','platform','query','url'].includes(k)))
      throw Error('Expected one read-only marketplace discovery query.');
    if (url!==undefined) {
      const clean=typeof url==='string' && url.length<=2000 && canonicalProduct(url,platform);
      if (!clean) return [{platform,query,status:'unsupported_product_url',candidates:[]}];
      rows=[{platform,query,discovery,direct:{platform,url:clean}}];
    }
  }
  const accepts=(row,p)=>row.discovery?row.platform===p:!row.direct || row.direct.platform===p;
  async function domestic() {
    const targets=['Taobao','JD'];
    const work=rows.flatMap(row=>targets.filter(p=>accepts(row,p)).map(platform=>({row,platform})));
    if (!work.length) return [];
    const pool=domesticPool(false);
    try {
      const result=[],stopped=new Map();
      for (const row of rows) {
        const batch=await Promise.all(targets.filter(p=>accepts(row,p)).map(async platform=>{
          const {context:ctx,status}=await pool.get(platform);
          if (!ctx || stopped.has(platform)) return {platform,query:row.query,status:status || stopped.get(platform),
            requestedUrl:row.direct?.url,variant:row.direct?.variant,candidates:[]};
          const output=row.direct?await checkDirect(ctx,row):await inspect(ctx,platform,row);
          if (terminalGate(output.status) || ['site_challenge','sign_in_requested','site_throttled','site_page_error','page_interrupted'].includes(output.status))
            stopped.set(platform,output.status);
          return output;
        }));
        result.push(...batch);
      }
      return result;
    } finally { await pool.close(); }
  }
  async function international() {
    let browser;
    const work=rows.filter(row=>accepts(row,'Amazon'));
    if (!work.length) return [];
    try {
      browser=await chromium.launch({...options,timeout:8000});
      const ctx=await browser.newContext({acceptDownloads:false,locale:'en-US'});
      const out=[];
      for(const row of work) out.push(row.direct?await checkDirect(ctx,row):await inspect(ctx,'Amazon',row));
      return out;
    } catch {return work.map(r=>({platform:'Amazon',query:r.query,status:'browser_unavailable',candidates:[],
      requestedUrl:r.direct?.url,variant:r.direct?.variant}));}
    finally { if(browser) await browser.close(); }
  }
  const groups=await Promise.all([domestic(),international()]);
  return groups.flat().map(result=>rows[0].discovery?
    {platform:result.platform,query:result.query,status:result.status,candidates:result.candidates||[]}:result);
}
// A session accepts only bounded public searches and canonical item URLs.
// A separate, solicited vision reply can only point at an approved control.
function sessionTarget(row) {
  if (row?.discovery!==true || !['JD','Taobao'].includes(row.platform) ||
      Object.keys(row).some(k=>!['platform','query','discovery','url','study','visualSKU','visualWait','refreshDetail'].includes(k)) ||
      ('refreshDetail' in row && (row.refreshDetail!==true || !row.visualSKU || !row.visualWait)) ||
      ('study' in row && row.study!==true) ||
      ('visualSKU' in row && (row.visualSKU!==true || !row.study || !row.url)) ||
      ('visualWait' in row && row.visualWait!==true) ||
      typeof row.query!=='string' || !/^[\p{L}\p{N}_ .+#/()×°±"':-]{1,96}$/u.test(row.query) ||
      !/[\p{L}\p{N}]/u.test(row.query) ||
      /https?:|\/\/|\d{11}|[a-z0-9]{28}|api[ _-]?key|secret|password|bearer|token|cookie|密码|账号|身份证|手机号|收货地址/i.test(row.query))
    return null;
  if (row.url===undefined) return searchUrl(row.platform,row.query);
  return typeof row.url==='string' && row.url.length<=100 && canonicalProduct(row.url,row.platform)===row.url &&
    (row.platform!=='Taobao' || /\?id=\d{1,20}$/.test(row.url)) ? row.url : null;
}

function originalTarget(u,row,target) {
  if (row.url) return canonicalProduct(u.href,row.platform)===target;
  const wanted=new URL(target);
  const pathOK=row.platform==='JD' && !row.url ? u.pathname.toLowerCase()==='/search' : u.pathname===wanted.pathname;
  if (u.origin!==wanted.origin || !pathOK || u.username || u.password) return false;
  for (const [key,value] of wanted.searchParams) {
    if (u.searchParams.getAll(key).length!==1 || u.searchParams.get(key)!==value) return false;
  }
  return !!row.url || !u.searchParams.has('wq') || u.searchParams.getAll('wq').every(value=>value===row.query);
}

// Raise the original browser tab once at each hand-off. Do not recreate a
// verification URL, inspect a login form, or keep stealing focus while waiting.
async function showGate(page) {
  await page.bringToFront().catch(()=>{});
}

function cardItemId(u,platform) {
  return platform==='JD'?/^\/(\d{1,20})\.html$/.exec(u.pathname)?.[1]:u.searchParams.get('id');
}

// A pending request can justify waiting, never reading a page. Keep only
// bounded, transient timing hints, without URLs, headers or request objects.
function watchCardStart(origin,existing,platform,allowed,expected) {
  const hints=[];
  const started=request=>{
    if (hints.length>=32 || !request.isNavigationRequest() || request.method()!=='GET') return;
    const url=expected?expected(new URL(request.url())):canonicalProduct(request.url(),platform);
    if (!url) {
      // A login redirect may itself be the slow document. This hint is
      // strictly for waiting. The eventual item still needs its own proof.
      let u;
      try { u=new URL(request.url()); } catch { return; }
      if (u.protocol!=='https:' || u.username || u.password || u.port || !allowed.test(u.hostname) ||
          !pageGate(u.href,'','')) return;
    }
    let page;
    try {
      const frame=request.frame();
      page=frame.page();
      if (frame!==page.mainFrame() || page!==origin && existing.has(page)) return;
    } catch {
      // The first request for a popup may precede its Playwright Page.
    }
    const hint={id:!url?null:expected?'target':cardItemId(new URL(url),platform),page};
    hints.push(hint);
    const finish=()=>{hint.finished=Date.now();};
    request.response().then(finish,finish);
  };
  const context=origin.context();
  context.on('request',started);
  return {
    find(id) {
      const product=hints.find(h=>h.id===id),gate=hints.find(h=>h.id===null);
      return product && !product.finished?product:gate || product;
    },
    stop:()=>context.off('request',started),
  };
}

// Resolve only the actual main-document navigation resulting from a single
// approved image click. Never derive a product address from a numeric ID.
async function unlinkedLanding(origin,row,card,ctx) {
  const {platform,query}=row;
  const allowed=platform==='JD'?/(^|\.)jd\.com$/:/(^|\.)(taobao|tmall)\.com$/;
  const since=Date.now(), commitMs=row.visualWait?(ctx.commitWaitMs??15000):6500;
  let deadline=since+commitMs, gated, gatePage, watching, proofSeen, interrupted, originRead, slow=false, progress=false;
  const wait=watcher({...ctx,platform,product:true,visualWait:row.visualWait});
  const error=reason=>Object.assign(new Error('Unconfirmed product landing'),{cua:reason});
  for (;;) {
    if (!gatePage && row.visualWait) {
      const hint=ctx.starts.find(card.card);
      if (hint?.page?.isClosed() || origin.isClosed() && !hint?.page) throw error('cua_target_changed');
      if (hint) {
        const now=Date.now();
        if (!progress && now-since>=Math.min(2000,commitMs/2)) {
          ctx.notify({event:'progress',platform,stage:'waiting_product'});
          progress=true;
        }
        if (hint.finished) {
          // Let Chrome attach a popup and publish the committed URL even if
          // the response arrived on the last polling tick. Never extend on
          // repeated navigation or trust a hint as a document credential.
          deadline=Math.max(since+commitMs,hint.finished+1500);
        } else if (!slow) {
          deadline=since+commitMs+ctx.waitMs;
          if (now>=deadline) {
            slow=true;
            deadline=now+ctx.gateMs;
            await showGate(hint.page || origin);
            ctx.notify({event:'gate',platform,reason:'page_interrupted'});
          }
        }
      }
    }
    if (Date.now()>=deadline) break;
    if (gatePage?.isClosed()) throw error(gated || 'cua_target_changed');
    if (watching?.url()==='about:blank') throw error(gated || 'cua_target_changed');
    for (const p of origin.context().pages()) {
      if (gatePage && p!==gatePage || p!==origin && ctx.existing.has(p) || p.isClosed() || p.url()==='about:blank') continue;
      const u=new URL(p.url());
      if (u.protocol!=='https:' || u.username || u.password || u.port || !allowed.test(u.hostname)) {
        if (watching===p) throw error('cua_target_changed');
        continue;
      }
      const proof=ctx.observed(p);
      // A card click may open a modal over the unchanged search page.
      // This page may stop the session, but never counts as a new landing.
      if (!proof && p!==origin) continue;
      let reason;
      if (!proof) {
        // The browser can defer evaluate until the next document commits.
        // One outstanding read at most. Keep the navigation timer independent.
        const hint=ctx.starts?.find(card.card);
        if (hint?.page===p && !hint.finished) continue;
        if (!originRead) {
          const read=originRead={url:u.href};
          documentGate(p).then(value=>{read.reason=value;},()=>{}).finally(()=>{read.done=true;});
          continue;
        }
        if (!originRead.done) continue;
        if (originRead.url===u.href) reason=originRead.reason;
        originRead=undefined;
      } else {
        reason=responseGate(await documentGate(p).catch(()=>undefined),proof.throttled);
      }
      if (reason===undefined || p.url()!==u.href) continue;
      if (reason) {
        if (!gated) deadline=Date.now()+ctx.gateMs;
        watching=proofSeen=undefined;
        if (gated!==reason || gatePage!==p) {
          await showGate(p);
          ctx.notify({event:'gate',platform,reason});
        }
        gated=reason;
        gatePage=p;
        continue;
      }
      if (gatePage===p && !watching && gated) {
        deadline=Date.now()+commitMs;
        if (!proof) {
          interrupted=gated;
          gatePage=undefined;
        }
        gated=undefined;
      }
      if (!proof) continue;
      const url=canonicalProduct(u.href,platform);
      if (watching===p && !gated && (proof!==proofSeen || url!==proofSeen.landing)) throw error('cua_target_changed');
      if (!url || proof.landing!==url || cardItemId(u,platform)!==card.card) continue;
      if (row.visualWait && (watching!==p || proofSeen!==proof)) {
        watching=p;
        proofSeen=proof;
        wait.reset();
        deadline=Infinity;
        gated=undefined;
        gatePage=p;
      }
      if (Date.now()<proof.readyAt) continue;
      const observed=await observeProduct(p,platform,query,url,await p.title());
      if (row.visualWait) {
        const signals=await p.evaluate(inspectStatus).catch(()=>null);
        if (!signals) continue;
        if (!observed.candidates.length || signals.overlay || signals.fault || signals.missing) {
          const guard=async()=>!p.isClosed() && p.url()===u.href && ctx.observed(p)===proof &&
            !await documentGate(p).catch(()=>true);
          const result=gated?'poll':await wait.check(p,guard,signals);
          if (result==='handoff' && !gated && await guard()) {
            gated='page_interrupted';
            deadline=Date.now()+ctx.gateMs;
            await showGate(p);
            ctx.notify({event:'gate',platform,reason:gated});
          }
          continue;
        }
      }
      if (!observed.candidates.length || p.url()!==u.href || ctx.observed(p)!==proof) continue;
      const marker=await p.evaluateHandle(()=>document.documentElement);
      if (p.url()!==u.href || ctx.observed(p)!==proof || await documentGate(p).catch(()=>true)) {
        await marker.dispose().catch(()=>{});
        continue;
      }
      // Keep the verified document alive for the next market_read. An
      // identical URL after a reload does not reuse this response.
      return {page:p,source:u.href,url,title:card.title,marker};
    }
    await new Promise(resolve=>setTimeout(resolve,180));
  }
  if (gated || interrupted || slow) throw error(gated || interrupted || 'page_interrupted');
  return null;
}

async function interactiveRead(context,row,target,emit,gateMs,cua,{listingWaitMs,observeMs,commitWaitMs}) {
  const {platform,query}=row;
  const allowed=platform==='JD' ? /(^|\.)jd\.com$/ : /(^|\.)(taobao|tmall)\.com$/;
  const interactive=platform==='JD' || Boolean(cua);
  const fail=status=>({platform,query,status:blockedContexts.get(context)?.get(platform) || status,candidates:[]});
  let page, gated, afterGate=0, keep=false;
  const announced=new Set();
  const notify=event=>{
    if (event.event==='gate' && terminalGate(event.reason)) {
      keep=true;
      gated=event.reason;
      emit(event);
      throw Object.assign(new Error('Platform stopped'),{cua:gated});
    }
    // The initial request and the subsequent DOM watcher share one stage.
    if (event.event==='progress') {
      if (announced.has(event.stage)) return;
      announced.add(event.stage);
    }
    emit(event);
  };
  const handoff=async(p,reason)=>{
    gated=reason==='cua_handoff'?'cua_target_changed':reason;
    await showGate(p);
    notify({event:'gate',platform,reason});
  };
  const firstDocument=async(p,url,normalMs)=>{
    if (!row.visualWait) return p.goto(url,{waitUntil:'domcontentloaded',timeout:normalMs});
    // Wait for the single navigation already in flight. A slow first response
    // has no trusted document to photograph, reload, or interact with yet.
    const ms=commitWaitMs??normalMs;
    const navigation=p.goto(url,{waitUntil:'commit',timeout:Number.isFinite(gateMs)?ms+gateMs:0});
    const progress=setTimeout(()=>notify({event:'progress',platform,
      stage:row.url?'waiting_product':'waiting_home'}),Math.min(2000,ms/2));
    let alarm;
    try {
      const slow=await Promise.race([navigation.then(()=>false),
        new Promise(resolve=>{alarm=setTimeout(()=>resolve(true),ms);})]);
      if (slow && !p.isClosed()) {
        await handoff(p,'page_interrupted');
        await navigation;
        gated=undefined;
      }
    } finally {
      clearTimeout(progress);
      clearTimeout(alarm);
    }
  };
  const states=new WeakMap();
  const issued=new WeakSet();
  const markRequest=request=>{
    if (request.isNavigationRequest() && request.method()==='GET') issued.add(request);
  };
  const pending=[];
  let sequence=0;
  // The search button can open the results in a new tab. Check its actual
  // navigation response, including the original keyword, before using it.
  const observe=(response,order)=>{
    try {
      const f=response.frame(), p=f.page();
      if (f===p.mainFrame() && (states.get(p)?.order || 0)<order)
        states.set(p,{order,throttled:response.status()===429,ok:response.ok() && originalTarget(new URL(response.url()),row,target),
          landing:issued.has(response.request()) && response.ok()?canonicalProduct(response.url(),platform):null,
          readyAt:Date.now()+600});
      return true;
    } catch { return false; }
  };
  const watch=response=>{
    if (!response.request().isNavigationRequest()) return;
    // Chrome can emit the response before a new tab has a main frame.
    if (!observe(response,++sequence) && pending.length<32) pending.push([response,sequence]);
  };
  const resolvePending=()=>{
    for (let i=pending.length-1;i>=0;i--)
      if (observe(...pending[i])) pending.splice(i,1);
  };
  context.on('response',watch);
  try {
    const prior=cua && row.url && cua.sources.get(row.url);
    if (prior?.marker) {
      page=prior.page;
      cua.sources.delete(row.url);
      const same=await prior.marker.evaluate(el=>el===document.documentElement && el.isConnected).catch(()=>false);
      await prior.marker.dispose().catch(()=>{});
      if (!same || page.isClosed() || page.url()!==prior.source || states.has(page) ||
          canonicalProduct(page.url(),platform)!==target) return fail('cua_target_changed');
      states.set(page,{ok:true,order:0,readyAt:0});
    } else if (cua && (!row.url || prior)) {
      if (prior && (prior.page.isClosed() || prior.page.url()!==prior.source)) return fail('cua_target_changed');
      const origin=prior?.page || await context.newPage();
      page=origin;
      page=await require('./market-cua.cjs').navigate(origin,row,{
        product:prior,
        gateMs,canonical:canonicalProduct,decide:cua.decide,notify,
        waitMs:listingWaitMs,observeMs,commitWaitMs,
        watchDestination:row.visualWait?(p,before)=>watchCardStart(p,before,platform,allowed,
          url=>originalTarget(url,row,target)):null,
        expected:url=>originalTarget(new URL(url),row,target),
        beginManual() {
          const start=sequence;
          return p=>{
            resolvePending();
            const navigation=states.get(p);
            return navigation?.order>start && navigation.ok;
          };
        },
        retry:attempt=>notify({event:'retry',platform,attempt}),
        async gate(p) {
          const u=new URL(p.url());
          if (u.protocol!=='https:' || u.username || u.password || u.port || !allowed.test(u.hostname))
            throw Object.assign(new Error('Unexpected destination'),{cua:'unexpected_destination'});
          resolvePending();
          return responseGate(await documentGate(p),states.get(p)?.throttled);
        },
        handoff,firstDocument,
      });
      gated=undefined;
      resolvePending();
      pending.length=0;
      if (page!==origin && !prior) await origin.close().catch(()=>{});
    } else {
      // This also handles an explicitly supplied item without a live result card.
      page=await context.newPage();
      await firstDocument(page,target,13000);
    }
    const loaded=Date.now();
    const assisted=Boolean(cua && row.visualWait);
    const watchTarget=Boolean(cua && row.study && !row.url) || assisted;
    const wait=watcher({platform,notify,product:Boolean(row.url),visualWait:assisted,waitMs:listingWaitMs,
      decide:cua?.decide,observeMs});
    let deadline=loaded+(interactive?7500:4500);
    let waitingSince, emptySince, emptyProof;
    const steadyNegative=async (key,source,proof)=>{
      if (emptyProof!==proof || emptySince===undefined) {
        emptyProof=proof;
        emptySince=Date.now();
      }
      if (!wait.stableNegative(emptySince)) return false;
      const current=await page.evaluate(inspectStatus).catch(()=>null);
      if (!current?.[key] || current.busy || current.overlay || current.fault ||
          await documentGate(page).catch(()=>true) || page.url()!==source || states.get(page)!==proof) {
        emptySince=undefined;
        return false;
      }
      return true;
    };
    // The document response only establishes the query. Cards often mount
    // later. Keep polling the same document. Visual observations are passive.
    const waitForTarget=async signals=>{
      const proof=states.get(page),source=page.url();
      const guard=async()=>!page.isClosed() && page.url()===source && proof?.ok && states.get(page)===proof &&
        originalTarget(new URL(source),row,target) && !await documentGate(page).catch(()=>true);
      const decision=gated?'poll':await wait.check(page,guard,signals);
      if (decision==='recheck') return;
      if (decision==='handoff' && !gated && await guard()) {
        gated=row.url || signals.overlay || signals.fault?'page_interrupted':'listing_timeout';
        deadline=Date.now()+gateMs;
        await showGate(page);
        notify({event:'gate',platform,reason:gated});
      }
      await page.waitForTimeout(gated?750:250);
    };
    while (Date.now()<deadline && !page.isClosed()) {
      let signals={};
      const proof=states.get(page);
      const {ok,readyAt}=proof || {ok:false,readyAt:0};
      const u=new URL(page.url());
      if (u.protocol!=='https:' || u.username || u.password || u.port || !allowed.test(u.hostname))
        return fail(gated || 'unexpected_destination');
      const expected=originalTarget(u,row,target);
      // Never inspect a login form. Wait for a return to this exact item or
      // query in the same tab. No reloads, clicks, QR reads or automatic retries.
      let reason=responseGate(expected || interactive?await documentGate(page).catch(()=>undefined):
        pageGate(u.href,'',''),proof?.throttled);
      if (reason===undefined || page.url()!==u.href) {
        await page.waitForTimeout(100);
        continue;
      }
      // A site can respond HTTP 200 at the original URL yet render an error instead
      // of results. Preserve even an unrecognized page for human inspection.
      if (interactive && !reason && !gated &&
          ((!ok || !expected) && Date.now()-loaded>=1500 || !watchTarget && Date.now()-loaded>=6500))
        reason='page_interrupted';
      if (watchTarget) {
        if (reason || !expected || !ok) waitingSince=emptySince=undefined;
        else if (waitingSince===undefined) {
          waitingSince=Date.now();
          wait.reset();
          deadline=Infinity;
          gated=undefined;
        }
      }
      if (reason) {
        if (!gated) deadline=Date.now()+gateMs;
        if (reason!==gated) {
          await showGate(page);
          notify({event:'gate',platform,reason});
        }
        gated=reason;
        afterGate=Date.now()+600;
      } else if (!expected || !ok) {
        if (!gated && !interactive) return fail(expected?'site_http_error':'unexpected_destination');
      } else if (Date.now()>=Math.max(readyAt,afterGate)) {
        if (assisted) {
          signals=await page.evaluate(inspectStatus).catch(()=>null);
          if (!signals || page.url()!==u.href) {
            await page.waitForTimeout(120);
            continue;
          }
          if (row.url && signals.missing && !signals.overlay && !signals.fault && !signals.busy) {
            if (await steadyNegative('missing',u.href,proof))
              return fail('product_page_unconfirmed');
            await waitForTarget(signals);
            continue;
          }
          if (signals.overlay || signals.fault || row.url && signals.missing) {
            emptySince=undefined;
            await waitForTarget(signals);
            continue;
          }
        }
        if (!assisted && !row.url && await page.evaluate(()=>
          /暂无搜索结果|没有找到(?:相关|符合|与.{0,80}相关的)商品|未找到相关宝贝/.test(document.body?.innerText || '')))
          return fail('no_results');
        const result=row.url ?
          await observeProduct(page,platform,query,target,await page.title()) :
          publicListings(platform,query,await page.locator(listings[platform]).evaluateAll(listingLabels,!row.study && platform==='JD'));
        if (assisted && !row.url && signals.empty && !signals.busy && !result.candidates.length) {
          if (await steadyNegative('empty',u.href,proof))
            return fail('no_results');
        } else emptySince=undefined;
        // Give the results layout time to mount its real links first.
        const resolveCard=row.study && !row.url && !result.candidates.length && Date.now()>=readyAt+1100;
        if ((result.candidates.length || resolveCard) && ok && page.url()===u.href && !(await documentGate(page).catch(()=>true)) &&
            page.url()===u.href && Date.now()<deadline) {
          const pictured=new Map();
          if (row.study) {
            // Model calls can outlive a navigation. Recheck the same public
            // target before sending evidence and before any option click.
            const guard=async()=>{
              let last, until;
              while (!page.isClosed()) {
                const current=new URL(page.url());
                if (current.protocol!=='https:' || current.username || current.password || current.port ||
                    !allowed.test(current.hostname)) throw Object.assign(new Error(),{cua:'unexpected_destination'});
                const gate=responseGate(await documentGate(page),states.get(page)?.throttled);
                if (!gate) {
                  if (page.url()===current.href && originalTarget(current,row,target) && states.get(page)?.ok) return;
                  break;
                }
                until??=Date.now()+gateMs;
                if (Date.now()>=until) throw Object.assign(new Error(),{cua:gate});
                if (last!==gate) {
                  await showGate(page);
                  notify({event:'gate',platform,reason:gate});
                  last=gate;
                }
                await page.waitForTimeout(450).catch(()=>{throw Object.assign(new Error(),{cua:last});});
              }
              throw Object.assign(new Error(),{cua:last || 'cua_target_changed'});
            };
            if (resolveCard) {
              let existing,start,starts,card,landed;
              try {
                card=await require('./market-study.cjs').chooseUnlinked(page,{
                  platform,guard,decide:cua.decide,
                  beforeClick(){
                    existing=new Set(context.pages());
                    start=sequence;
                    context.on('request',markRequest);
                    if (row.visualWait) starts=watchCardStart(page,existing,platform,allowed);
                  },
                });
                if (card) landed=await unlinkedLanding(page,row,card,{
                  existing,starts,commitWaitMs,gateMs,notify,decide:cua.decide,waitMs:listingWaitMs,observeMs,
                  observed(p) {
                    resolvePending();
                    const proof=states.get(p);
                    return proof?.order>start?proof:null;
                  },
                });
              } finally {
                starts?.stop();
              }
              if (card===undefined) {
                await waitForTarget(signals);
                continue;
              }
              if (!landed) return fail('no_extractable_listing');
              keep=true;
              cua.sources.set(landed.url,landed);
              return {platform,query,status:'results_observed',candidates:[
                {url:landed.url,title:landed.title,status:'search_result',selectedSkuVerified:false}]};
            }
            let rechecked=false;
            const refreshDetail=row.refreshDetail?async url=>{
              if (rechecked || url!==row.url) return false;
              rechecked=true;
              await guard();
              const reply=await cua.decide({event:'refresh_detail',platform,url});
              await guard();
              return reply?.event==='refresh_detail' && reply.allow===true && Object.keys(reply).length===2;
            }:undefined;
            await require('./market-study.cjs').study(page,row,result.candidates,{
              refreshDetail,
              decide:cua.decide,canonical:canonicalProduct,guard,
              // Keep a single observation budget for product landing and lazy specifications.
              detailWait:assisted && row.url?wait:null,handoff,gateMs,
              remember:(url,image)=>pictured.set(url,image)});
            if (!prior?.marker && prior?.page===page) {
              // A same-tab link consumed the live search. Return via normal
              // browser history so a second comparison uses its real card.
              await page.goBack({waitUntil:'domcontentloaded',timeout:8000}).catch(()=>{});
              // Returning to the list can itself trigger a site restriction.
              // Preserve that tab and never start a second search behind it.
              let lastGate,until;
              while (!page.isClosed()) {
                const here=new URL(page.url());
                if (here.protocol!=='https:' || here.username || here.password || here.port ||
                    !allowed.test(here.hostname)) break;
                resolvePending();
                const reason=responseGate(await documentGate(page).catch(()=>undefined),
                                          states.get(page)?.throttled);
                if (here.href!==page.url()) continue;
                if (!reason) break;
                until??=Date.now()+gateMs;
                if (reason!==lastGate) await handoff(page,reason);
                lastGate=reason;
                if (Date.now()>=until) return fail(reason);
                await page.waitForTimeout(450).catch(()=>{});
              }
              if (lastGate && (page.isClosed() || page.url()!==prior.source)) return fail(lastGate);
              keep=page.url()===prior.source;
            }
          }
          if (cua && !row.url) {
            keep=true;
            for (const hit of result.candidates) {
              const old=cua.sources.get(hit.url);
              await old?.image?.dispose().catch(()=>{});
              cua.sources.set(hit.url,{page,source:u.href,url:hit.url,title:hit.title,image:pictured.get(hit.url)});
            }
          }
          return result;
        }
      }
      if (watchTarget && waitingSince!==undefined) await waitForTarget(signals);
      else await page.waitForTimeout(Math.min(gated?600:200,Math.max(0,deadline-Date.now())));
    }
    return fail(gated || (page.isClosed()?'browser_unavailable':row.url?'product_page_unconfirmed':'no_extractable_listing'));
  } catch (e) {
    return fail(e.cua || gated || (!page || page.isClosed()?'browser_unavailable':e.name==='TimeoutError'?'timeout':'network_unavailable'));
  } finally {
    context.off('request',markRequest);
    context.off('response',watch);
    if (!keep) await page?.close().catch(()=>{});
  }
}

async function runSession(input,emit,gateMs,{cua=true,taobaoCua=true,listingWaitMs=15000,observeMs=3600,commitWaitMs}={}) {
  const lines=require('node:readline').createInterface({input,crlfDelay:Infinity});
  const reader=lines[Symbol.asyncIterator]();
  const visual={sources:new Map(),async decide(event) {
    emit(event);
    const {value,done}=await reader.next();
    if (!done && value.length<=240) {
      try {return JSON.parse(value);} catch {}
    }
    return {action:'stop'};
  }};
  const stopped=new Map();
  const pool=domesticPool(true);
  const close=()=>pool.close();
  input.once('end',close);
  try {
    for await (const line of reader) {
      let row;
      try { if (line.length<=1024) row=JSON.parse(line); } catch {}
      const target=sessionTarget(row);
      if (!target || (row.study || row.visualWait) && !(row.platform==='JD'?cua:taobaoCua)) {
        emit({event:'result',result:{platform:'',query:'',status:'invalid_request',candidates:[]}});
        continue;
      }
      const {platform,query}=row;
      const visualMode=platform==='JD' ? cua : taobaoCua;
      if (stopped.has(platform)) {
        emit({event:'result',result:{platform,query,status:stopped.get(platform),candidates:[]}});
        continue;
      }
      const browser=await pool.get(platform,async real=>{
        emit({event:'gate',platform,reason:'project_profile_in_use'});
        const until=Date.now()+Math.min(60000,gateMs??60000);
        while (!input.readableEnded && Date.now()<until) {
          await new Promise(resolve=>setTimeout(resolve,500));
          if (!input.readableEnded && !await profileBusy(real)) return true;
        }
        return false;
      });
      const status=browser.status || blockedContexts.get(browser.context)?.get(platform);
      let result=status ? {platform,query,status,candidates:[]} :
        await interactiveRead(browser.context,row,target,event=>{
          emit(event);
          if (input.readableEnded) close();
        },(platform==='JD' || visualMode) && gateMs===undefined ? Infinity : Math.min(120000,gateMs??120000),
          visualMode ? visual : null,{listingWaitMs,observeMs,commitWaitMs});
      const terminal=blockedContexts.get(browser.context)?.get(platform);
      if (terminal) result={platform,query,status:terminal,candidates:[]};
      if (terminalGate(result.status) || ['sign_in_requested','site_challenge','site_throttled','site_page_error','page_interrupted','listing_timeout','browser_unavailable'].includes(result.status) ||
          result.status.startsWith('cua_'))
        stopped.set(platform,result.status);
      emit({event:'result',result});
    }
  } finally {
    input.off('end',close);
    lines.close();
    await close();
  }
}

async function main() {
  if (process.argv[2]==='--session')
    return runSession(process.stdin,event=>process.stdout.write(JSON.stringify(event)+'\n'),undefined,
      {cua:process.argv.includes('--cua') || !process.argv.includes('--direct'),
       taobaoCua:!process.argv.includes('--taobao-direct')});
  const chunks=[]; for await (const x of process.stdin) chunks.push(x);
  process.stdout.write(JSON.stringify(await probe(JSON.parse(Buffer.concat(chunks).toString('utf8')))));
}
if (require.main===module) main().catch(e=>{process.stderr.write('market probe failed: '+e.name+'\n');process.exitCode=1;});
module.exports={checkDirect,inspect,probe,runSession,domesticBrowser,pageGate,showGate};
