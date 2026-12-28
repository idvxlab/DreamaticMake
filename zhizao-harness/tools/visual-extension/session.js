'use strict';
// One task, one user-granted tab. No account data, arbitrary input,
// cross-tab fallback, captured pixels or access keys are persisted.
globalThis.zhizaoSession = function session(io, query, options={}) {
  const HOME='https://www.jd.com/';
  const delay=io.sleep;
  const page=url=>typeof url==='string' &&
    (/^https:\/\/www\.jd\.com\/(?:[?#].*)?$/i.test(url)?'home':
     /^https:\/\/search\.jd\.com\/Search\?[^#]+(?:#.*)?$/i.test(url)?'list':
     /^https:\/\/item\.jd\.com\/(?:\d{1,20}|product\/[\w-]{22})\.html(?:[?#].*)?$/i.test(url)?'item':null);
  const fixed=typeof query==='string' && /^[\p{L}\p{N}_ .+#/()×°±"':-]{1,96}$/u.test(query)
    && /[\p{L}\p{N}]/u.test(query) &&
    !/https?:|\/\/|\d{11}|[a-z0-9]{28}|api[ _-]?key|secret|password|bearer|token|cookie|密码|账号|身份证|手机号|收货地址/i.test(query);
  if (!fixed) throw new Error('Invalid search');
  const began=options.began??io.now();
  // Handoffs can start another row, never refresh the batch grant. A hold,
  // a long inference or a focus change counts against both deadlines.
  const deadline=Math.min(began+1200000,options.deadline??Infinity);
  let serial=0, epoch=0, held='', ended=false, list='', continuation=null;
  const unavailable=new Set();
  // A listing can grant one further comparison on this row. Neither a
  // page nor the planner may provide the URL, witness or continuation.
  let gridOrigin=null,priorGrid='';
  const observedAgain=Symbol('same-row-observation');
  let expected=options.departure?{kind:'home',...options.departure}:null, variantLock=null;
  const alive=()=>!ended && io.now()<deadline;
  const hold=reason=>{
    if (!held && !ended) {
      gridOrigin=null;
      epoch++;
      held=reason;
      io.pause(reason);
    }
  };
  async function post(packet) {
    // The decision can outlive Chrome's response timeout. Never resubmit
    // an observation or retry an input with an unknown result.
    let response=await io.post('step',packet);
    while (response.status==='pending' && alive()) {
      await delay(350);
      if (!alive()) throw new Error('Review ended');
      response=await io.post('poll',{});
    }
    if (!alive()) throw new Error('Review ended');
    if (response.serial!==serial+Number(!('result' in packet))) throw new Error('Out of sequence');
    serial=response.serial;
    return response;
  }
  const matches=(a,b)=>a && b && !b.loading && !b.waiting && a.version && a.version===b.version &&
    a.width===b.width && a.height===b.height && a.empty===b.empty &&
    JSON.stringify([a.regions,a.inputBox,a.choice,a.table])===JSON.stringify([b.regions,b.inputBox,b.choice,b.table]);
  const itemUrl=url=>page(url)==='item'?url.split(/[?#]/)[0]:'';
  function resumeGate(url) {
    if (expected?.kind!=='unavailable') return '';
    if (page(url)!=='list') return expected.reason;
    const words=new URL(url).searchParams.getAll('keyword');
    return words.length===1 && words[0]===query?'':'unexpected_query';
  }
  const shellView=v=>v?.waiting==='detail_wait' && typeof v.shell==='string' && v.shell.length>0 &&
    v.shell.length<=64 && Object.keys(v).length===2;
  function watchDetail(tab,first,mark,verify,prior) {
    const product=expected;
    if (!verify || !list || product?.kind!=='product' || product.sawDetail ||
        first.doc===product.from || itemUrl(tab.url)!==product.url ||
        mark!==epoch || held || !alive() || !shellView(first.view)) return {waiting:'unknown'};
    const now=io.now();
    const same=prior && prior.mark===mark && prior.doc===first.doc && prior.url===tab.url &&
      prior.shell===first.view.shell && now>=prior.last && now-prior.last<=2500;
    const details=product.blank={mark,doc:first.doc,url:tab.url,shell:first.view.shell,
      last:now,since:same?prior.since:now,reads:same?prior.reads+1:1};
    if (now-details.since<60000 || details.reads<25) return {waiting:'detail_wait'};
    return failedDetail(tab,first,mark,verify,'detail_not_loaded');
  }
  async function failedDetail(tab,first,mark,verify,reason) {
    const product=expected;
    // Only a pending, dispatched product click may end with this receipt.
    // Do not release the target on a generic error, a variant change or a
    // URL that has committed before the old search document has gone.
    if (!verify || !list || product?.kind!=='product' || first.doc===product.from ||
        itemUrl(tab.url)!==product.url) return hold('site_page_error');
    await delay(400);
    if (held || mark!==epoch || !alive()) return;
    const next=await io.tab();
    if (!next.active) return hold('focus');
    if (next.loading || next.url!==tab.url) return {waiting:'loading'};
    const confirm=await io.inspect(first.doc,tab.url);
    const after=await io.tab();
    if (held || mark!==epoch || !alive()) return;
    if (!after.active) return hold('focus');
    const gate=confirm?.view?.gate;
    if (gate && gate!=='item_unavailable') return hold(gate);
    const sameReason=reason==='detail_not_loaded'?shellView(confirm?.view) &&
      confirm.view.shell===first.view.shell:gate==='item_unavailable';
    if (confirm?.doc!==first.doc || !sameReason || after.loading ||
        after.url!==tab.url) return {waiting:'unknown'};
    unavailable.add(new URL(product.url).pathname);
    expected={kind:'unavailable',from:first.doc,reason};
    if (mark!==product.mark) return hold(reason);
    // The host binds the one-shot grant to this outstanding list click.
    // Never manufacture a user pause or a user resume for this path.
    const grant=await io.post('recover',{serial,version:product.version,reason});
    if (!grant || grant.serial!==serial || grant.version!==product.version ||
        Object.keys(grant).sort().join(',')!=='serial,status,version' ||
        !['manual','return_once'].includes(grant.status)) throw Error('Invalid recovery grant');
    if (held || mark!==epoch || !alive()) return;
    if (grant.status==='manual') return hold(reason);
    const current=await io.tab();
    if (held || mark!==epoch || !alive()) return;
    if (!current.active) return hold('focus');
    if (current.loading || current.url!==tab.url) {
      if (!page(current.url)) return hold('outside_scope');
      const other=(await io.inspect(undefined,current.url))?.view?.gate;
      return hold(other && other!=='item_unavailable'?other:reason);
    }
    io.badge(reason==='detail_not_loaded'?'returning_blank':'returning_list');
    let result;
    try {
      result=await io.back(first.doc,tab.url,list,query,reason);
    } catch {
      // Dispatch may already have happened. Never retry it.
      result='interrupted';
    }
    if (held || mark!==epoch || !alive()) return;
    if (result!=='applied') return hold(['site_challenge','site_throttled','sign_in_requested','site_page_error',
      'private','page_interrupted','outside_scope'].includes(result)?result:reason);
    expected.departing=tab.url;
    expected.original=product.from;
    return {waiting:'loading'};
  }
  // SKU numbers stay in the trusted tab host. Never infer them from a
  // model response, a label, an address after the click or an option index.
  function variantTarget(view,effect) {
    const c=view.choice;
    if (!c) return {...effect}; // Older surface: require same URL and full table.
    if (c.link!==effect.url || !c.prefix?.trim() || !Array.isArray(c.options) ||
        c.options.length<2 || c.options.length>16 || new Set(c.options).size!==c.options.length ||
        !c.options.includes(c.selected) || !c.options.includes(effect.selected) || c.selected===effect.selected)
      return null;
    const target={...effect,prefix:c.prefix,options:c.options};
    if (!c.skuIds) return target;
    if (!Array.isArray(c.skuIds) || c.skuIds.length!==c.options.length ||
        !c.skuIds.every(id=>typeof id==='string' && /^\d{1,20}$/.test(id)) ||
        new Set(c.skuIds).size!==c.skuIds.length) return null;
    const linkFor=v=>'https://item.jd.com/'+c.skuIds[c.options.indexOf(v)]+'.html';
    if (linkFor(c.selected)!==c.link) return null;
    return {...target,url:linkFor(effect.selected),skuIds:c.skuIds};
  }
  function selectedAt(target,url,view) {
    if (!target || itemUrl(url)!==target.url) return false;
    const t=view.table,c=view.choice;
    if (!target.prefix) return t?.link===target.url && t.selected===target.selected;
    if (c?.link!==target.url || c.selected!==target.selected || c.prefix!==target.prefix ||
        !Array.isArray(c.options) || c.options.length!==target.options.length ||
        !target.options.every(v=>c.options.includes(v))) return false;
    if (target.skuIds && (!Array.isArray(c.skuIds) ||
        !target.options.every((v,i)=>target.skuIds[i]===c.skuIds[c.options.indexOf(v)]))) return false;
    return !t || t.link===target.url && t.selected===target.selected &&
      t.title===c.prefix+c.selected && JSON.stringify(t.options)===JSON.stringify(c.options);
  }
  function reached(doc,url,view) {
    const {kind,from}=expected;
    if (kind==='unavailable') return doc!==from && doc!==expected.original && !resumeGate(url) &&
      !view.inputBox && !view.table && !view.choice && !!view.regions?.length;
    if (kind==='home') return doc!==from && url===HOME && !!view.inputBox && !view.table;
    if (kind==='back') {
      // A back action uses location.assign in this tab, never history.
      // observe() checks the unique original keyword on every list.
      return doc!==from && !view.table && (expected.to===HOME
        ? url===HOME && !!view.inputBox
        : page(url)==='list' && !view.inputBox && !!view.regions?.length);
    }
    // A tab can already name its destination while the injected document
    // still belongs to the old page. Both cross-origin hops need a new doc.
    if (kind==='submit') return doc!==from && page(url)==='list'; // query checked by observe()
    if (itemUrl(url)!==expected.url) return false;
    if (kind==='product') return doc!==from;
    return selectedAt(expected,url,view);
  }
  async function observe(verify=false) {
    const mark=epoch;
    // Every non-shell observation (including a missing frame or a loading
    // transition) breaks the run. Time alone cannot establish a blank page.
    const prior=expected?.blank;
    if (prior) delete expected.blank;
    const tab=await io.tab();
    if (!tab.active) return hold('focus');
    if (gridOrigin && (tab.loading || gridOrigin.url!==tab.url || gridOrigin.mark!==mark)) gridOrigin=null;
    if (expected?.kind==='home' && ![expected.url,HOME].includes(tab.url)) return hold('outside_scope');
    if (tab.loading) {
      // A login or explicit error can be visible long before the last
      // subresource completes. Only act on the gate, never on old pixels.
      const probe=page(tab.url) && await io.inspect();
      const gate=probe?.view?.gate;
      if (gate==='item_unavailable') return {waiting:'loading'};
      // Chrome may hide the departing document before committing the new
      // one. Only wait on that exact old document during our own navigation.
      // Never capture it, replay the click, or ignore an actual focus loss.
      if (gate==='page_interrupted' && probe.view.hidden===true &&
          expected?.from && probe.doc===expected.from) return {waiting:'loading'};
      if (gate) return hold(gate);
      return {waiting:'loading'};
    }
    if (!page(tab.url)) return hold('outside_scope');
    // The old list can still be visible before the next row's home
    // navigation commits. It is never a result for the new query.
    if (page(tab.url)==='list' && expected?.kind!=='home') {
      const words=new URL(tab.url).searchParams.getAll('keyword');
      if (words.length!==1 || words[0]!==query) return hold('unexpected_query');
    }
    const returning=expected?.kind==='back' || expected?.kind==='unavailable';
    const pinned=returning || expected?.kind==='product' || expected?.kind==='variant' || !!variantLock;
    const first=await io.inspect(undefined,pinned?tab.url:undefined);
    if (gridOrigin && first?.doc!==gridOrigin.doc) gridOrigin=null;
    if (!first || !first.doc || !first.view) return;
    const a=first.view;
    if (gridOrigin && a.table) {
      const current=JSON.stringify(a.table);
      if (a.table.single!=='grid' || gridOrigin.grid && gridOrigin.grid!==current) gridOrigin=null;
      else gridOrigin.grid=current;
    }
    if (pinned && a.gate==='outside_scope') {
      // The tab may already name the original query while the active
      // document still renders another list. A real gate takes priority.
      const gate=(await io.inspect(first.doc))?.view?.gate;
      if (expected?.departing && first.doc===expected.from && gate==='item_unavailable')
        return {waiting:'loading'};
      if (gate) return hold(gate==='item_unavailable'?'site_page_error':gate);
      return {waiting:'unknown'};
    }
    if (expected?.departing===tab.url && first.doc===expected.from &&
        (a.gate==='item_unavailable' || shellView(a)))
      return {waiting:'loading'};
    if (a.gate==='item_unavailable') return failedDetail(tab,first,mark,verify,'item_unavailable');
    if (a.gate) return hold(a.gate);
    const blocked=resumeGate(tab.url);
    if (blocked) return hold(!verify && blocked===expected.reason?'outside_scope':blocked);
    if (expected?.kind==='home' && first.doc!==expected.from && tab.url!==HOME)
      return hold('outside_scope');
    if (a.loading) return {waiting:'loading'};
    if (a.waiting==='detail_wait') return watchDetail(tab,first,mark,verify,prior);
    if (expected?.kind==='product' && first.doc!==expected.from && itemUrl(tab.url)===expected.url &&
        (a.version || a.regions?.length || a.table || a.choice || a.waiting==='layout')) expected.sawDetail=true;
    if (a.waiting || !a.version || (!a.regions?.length && !a.inputBox))
      return {waiting:a.waiting==='layout'?'layout':'unknown'};
    if (mark!==epoch || held || !alive()) return;
    if (expected && !reached(first.doc,tab.url,a)) return {waiting:'unknown'};
    if (!expected && variantLock && !selectedAt(variantLock,tab.url,a)) return hold('outside_scope');
    if (!verify && (returning || expected?.kind==='variant' && expected.prefix)) {
      // A hold can invalidate the action receipt while navigation is
      // already in flight. On resume require a stable destination again.
      const last=expected.stable;
      expected.stable={doc:first.doc,view:a,url:tab.url,mark};
      if (last?.mark!==mark || last.doc!==first.doc || last.url!==tab.url || !matches(last.view,a))
        return {waiting:'unknown'};
    }
    if (verify) {
      const next=await io.tab();
      if (!next.active) return hold('focus');
      if (next.loading || next.url!==tab.url) return {waiting:'loading'};
      if (mark!==epoch || held || !alive()) return;
      return {doc:first.doc,view:a,url:tab.url,mark};
    }
    const shot=await io.snap(a);
    if (!shot?.ok || !Number.isInteger(shot.width) || !Number.isInteger(shot.height) ||
        shot.width<=0 || shot.height<=0 || shot.width>1600 || shot.height>900 ||
        typeof shot.png!=='string' || !shot.png || shot.png.length>1200000) return hold('frame');
    const check=await io.inspect(first.doc,pinned?tab.url:undefined);
    const next=await io.tab();
    if (check?.view?.gate) return hold(check.view.gate==='item_unavailable'?'site_page_error':check.view.gate);
    if (!next.active) return hold('focus');
    if (next.loading || check?.view?.loading) return {waiting:'loading'};
    if (mark!==epoch || held || !alive() || next.url!==tab.url ||
        first.doc!==check?.doc || !matches(a,check.view)) return;
    if (page(tab.url)==='list') {
      // Back only to the query already entered by this task, never to
      // browser history, a login redirect or a tracking link.
      list='https://search.jd.com/Search?keyword='+encodeURIComponent(query);
    }
    const {width,height,png}=shot;
    const packet={serial,public:true,width,height,png};
    if (a.table) packet.table=a.table;
    if (expected?.kind==='home') io.entered();
    if (expected?.kind==='variant' && expected.prefix) variantLock=expected;
    expected=null;
    return {doc:first.doc,view:a,url:tab.url,mark,packet};
  }
  async function apply(command,seen) {
    const base={serial,version:command.version};
    const stale={...base,result:'stale'}, denied={...base,result:'denied'};
    if (held || !alive() || epoch!==seen.mark) return stale;
    const {action,x,y}=command;
    if (!['click','input_query','scroll_up','scroll_down','back','wait','read_section'].includes(action))
      return denied;
    if (action==='input_query' && command.query!==query) return denied;
    if (action==='wait') {
      await delay(900);
      return held || !alive() || epoch!==seen.mark ? stale : {...base,result:'applied'};
    }
    if (io.check) await io.check();
    if (held || !alive() || epoch!==seen.mark) return stale;
    const before=await io.inspect(seen.doc);
    const tab=await io.tab();
    if (before?.view?.gate) hold(before.view.gate==='item_unavailable'?'site_page_error':before.view.gate);
    if (!tab.active) hold('focus');
    if (held || !alive() || epoch!==seen.mark || tab.loading || tab.url!==seen.url ||
        seen.doc!==before?.doc || !matches(seen.view,before.view)) return stale;
    if (action==='back') {
      const type=page(tab.url);
      const target=type==='item'?list:type==='list'?HOME:null;
      if (!target) return denied;
      gridOrigin=null;
      const result=await io.back(seen.doc,seen.url,target);
      if (result==='applied') {
        // The isolated script confirmed dispatch only. Keep the destination
        // requirement even if the user changed focus during dispatch.
        variantLock=null;
        expected={kind:'back',from:seen.doc,to:target};
        if (held || !alive() || epoch!==seen.mark) return stale;
        io.badge('checking_click');
        expected.stable=await waitForScreen(true);
        return expected.stable?{...base,result:'applied'}:stale;
      }
      if (held || !alive() || epoch!==seen.mark) return stale;
      return {...base,result:['denied','stale'].includes(result)?result:'interrupted'};
    }
    const request={version:seen.view.version,action,x:0,y:0};
    if (action==='click' || action==='input_query') {
      const {width,height}=seen.packet;
      if (![x,y].every(Number.isInteger) || x<0 || y<0 || x>=width || y>=height) return denied;
      request.x=Math.floor((x+.5)*seen.view.width/width);
      request.y=Math.floor((y+.5)*seen.view.height/height);
      request.query=query;
      if (action==='click' && page(seen.url)==='list' && unavailable.size)
        request.unavailable=[...unavailable];
      if (action==='click' && page(seen.url)==='list' && priorGrid) request.priorGrid=priorGrid;
    }
    if (action==='read_section') request.heading=command.heading;
    const ack=await io.act(seen.doc,request);
    if (action==='click' && ack?.result==='applied') {
      gridOrigin=null;
      const effect=ack.effect;
      const kind=effect?.kind;
      if (!(kind==='submit' && page(seen.url)==='home' ||
            kind==='product' && page(seen.url)==='list' && itemUrl(effect.url) && itemUrl(effect.url)===effect.url ||
            kind==='variant' && itemUrl(seen.url) && itemUrl(seen.url)===effect.url &&
              typeof effect.selected==='string' && effect.selected.length>0 && effect.selected.length<=130))
        return {...base,result:'interrupted'};
      const target=kind==='variant'?variantTarget(seen.view,effect):effect;
      if (!target) return {...base,result:'interrupted'};
      expected={...target,from:seen.doc,mark:seen.mark,version:command.version};
      if (!held && alive()) io.badge('checking_click');
      // The action is already dispatched. Focus changes and user gates can
      // suspend this check, never replay the click or capture the prior page.
      const verified=await waitForScreen(true);
      if (!verified || held || !alive() || epoch!==verified.mark) return stale;
      expected.stable=verified;
      if (!priorGrid && list && expected.kind==='product' && effect.otherProducts===true &&
          seen.mark===verified.mark && verified.doc!==seen.doc && verified.url===effect.url &&
          /^https:\/\/item\.jd\.com\/\d{1,20}\.html$/.test(verified.url) &&
          (!verified.view.table || verified.view.table.single==='grid')) {
        gridOrigin={doc:verified.doc,url:verified.url,mark:verified.mark,grid:JSON.stringify(verified.view.table)};
      }
      return {...base,result:expected.kind==='unavailable'?expected.reason:'applied'};
    }
    if (held || !alive() || epoch!==seen.mark) return stale;
    if (!ack || !['stale','denied','applied','unchanged'].includes(ack.result))
      return {...base,result:'interrupted'};
    if (action==='read_section' && ack.result==='applied')
      return ack.table?{...base,result:'applied',table:ack.table}:stale;
    return {...base,result:ack.result};
  }
  const token=value=>typeof value==='string' && /^[\w-]{43}$/.test(value);
  const current=(seen,tab,kind)=>alive() && !held && seen.mark===epoch && tab.active && !tab.loading &&
    tab.url===seen.url && page(tab.url)===kind;
  function recheck(seen,kind,expectedVersion) {
    // confirm_section consumes its one-use surface grant. A fresh item view
    // starts a new 350 ms stability interval and a new version. An empty
    // list never consumes that grant: it must keep the ORIGINAL version.
    let version=kind==='list'?seen.view.version:undefined;
    return async()=>{
      if (!current(seen,await io.tab(),kind)) return false;
      let probe=await io.inspect(seen.doc,seen.url);
      if (!version && probe?.doc===seen.doc && probe.view?.loading && !probe.view.gate) {
        await delay(400);
        if (!current(seen,await io.tab(),kind)) return false;
        probe=await io.inspect(seen.doc,seen.url);
      }
      const view=probe?.view;
      if (probe?.doc!==seen.doc || !view?.version || view.gate ||
          !matches({...seen.view,version:version??expectedVersion??view.version},view) ||
          !current(seen,await io.tab(),kind)) return false;
      version=view.version;
      return true;
    };
  }
  async function confirmEmpty(reply,seen) {
    const denied={status:'interrupted'};
    const terminal=reply.status==='empty_final_check';
    if (terminal ? (options.more || options.batchEnd!==true || reply.terminal!==true ||
          Object.keys(reply).sort().join(',')!=='nonce,serial,status,terminal') : (!options.more || 'terminal' in reply))
      return denied;
    if (!token(reply.nonce) || page(seen.url)!=='list' || seen.view.empty!==true ||
        seen.view.table || seen.view.inputBox || seen.view.regions?.length!==1) return denied;
    const words=new URL(seen.url).searchParams.getAll('keyword');
    if (words.length!==1 || words[0]!==query) return denied;
    // Require a second stable, focused reading of the original result.
    // This is a local observation, not a candidate or a page-supplied URL.
    const verify=recheck(seen,'list');
    await delay(400);
    if (!await verify()) return denied;
    const ack=await io.post('empty',{serial,nonce:reply.nonce,...(terminal?{terminal:true}:{})});
    if (terminal) {
      if (ack?.status!=='empty_final' || ack.serial!==serial ||
          Object.keys(ack).sort().join(',')!=='serial,status') return denied;
      return {status:'empty_final',serial};
    }
    if (ack?.status!=='empty' || ack.serial!==serial || !token(ack.next) || ack.next===reply.nonce ||
        'retained' in ack || 'table' in ack) return denied;
    continuation={nonce:ack.next,doc:seen.doc,url:seen.url,verify};
    return {status:'empty',serial};
  }
  async function confirm(reply,command,seen,receipt) {
    const stale={status:'stale_scope'};
    const same=tab=>current(seen,tab,'item');
    if (command.action!=='read_section' || receipt.result!=='applied' || !seen.view.table ||
        reply.version!==command.version || !/^[a-f0-9]{64}$/.test(reply.frame_sha256) ||
        !token(reply.nonce) ||
        JSON.stringify(receipt.table)!==JSON.stringify(seen.view.table) ||
        !same(await io.tab())) return stale;
    // invoke() targets the same documentId. The isolated surface checks
    // node identities, rendering, focus, selected SKU and all section rows.
    const t=seen.view.table;
    const more=!!gridOrigin && !priorGrid && gridOrigin.mark===seen.mark && gridOrigin.doc===seen.doc &&
      gridOrigin.url===seen.url && t.single==='grid' && t.link===seen.url &&
      typeof t.item_number==='string' && /^\d{1,20}$/.test(t.item_number) &&
      t.link==='https://item.jd.com/'+t.item_number+'.html' && gridOrigin.grid===JSON.stringify(t);
    const final=await io.act(seen.doc,{version:seen.view.version,action:'confirm_section',
      x:0,y:0,heading:command.heading,...more&&{verifyGrid:true}});
    if (final?.result!=='applied' || JSON.stringify(final.table)!==JSON.stringify(seen.view.table) ||
        !same(await io.tab())) return stale;
    const offered=more && typeof final.recheckVersion==='string' && !!final.recheckVersion &&
      final.recheckVersion!==seen.view.version;
    const ack=await io.post('confirm',{serial,nonce:reply.nonce,version:command.version,
      frame_sha256:reply.frame_sha256,table:final.table,...offered&&{more_products:true}});
    if (ack?.status==='excerpt_saved') {
      if (!offered || ack.serial!==serial || !token(ack.nonce) || ack.nonce===reply.nonce ||
          Object.keys(ack).sort().join(',')!=='nonce,serial,status') return {status:'interrupted'};
      const verify=recheck(seen,'item',final.recheckVersion);
      gridOrigin=null;
      priorGrid=new URL(seen.url).pathname;
      if (!await verify()) return stale;
      // A lost or malformed response ends this attempt. Never resend a
      // continuation or advance the batch. The next model still sees the
      // current item and alone decides whether to go back.
      const resumed=await io.post('continue',{serial,nonce:ack.nonce});
      if (resumed?.status!=='observed' || resumed.serial!==serial ||
          Object.keys(resumed).sort().join(',')!=='serial,status') return {status:'interrupted'};
      if (!await verify()) return stale;
      io.badge('excerpt_saved');
      return observedAgain;
    }
    if (ack?.status!=='candidate' || ack.serial!==serial || typeof ack.retained!=='boolean')
      return {status:'interrupted'};
    if (options.more && ack.retained) {
      if (!token(ack.next) || ack.next===reply.nonce)
        return {status:'interrupted'};
      // Do not trust a 'next' property from a model, a page or any other
      // terminal response. Only this local confirmation creates a handoff.
      continuation={nonce:ack.next,doc:seen.doc,url:seen.url,verify:recheck(seen,'item')};
      return {status:'candidate',serial,retained:true};
    }
    return ack;
  }
  async function waitForScreen(verify=false) {
    let idleSince=io.now(), phaseSince=idleSince, phase='', announced='', prior;
    function reset() {
      prior=undefined;
      phase=announced='';
      idleSince=phaseSince=io.now();
    }
    while (alive()) {
      if (held) {
        await delay(1000);
        await io.keepAlive();
        reset();
        continue;
      }
      const seen=await observe(verify);
      if (seen && !seen.waiting && (!verify || prior && prior.mark===seen.mark &&
          prior.doc===seen.doc && prior.url===seen.url && matches(prior.view,seen.view))) {
        if (announced) io.waiting?.('ready');
        return seen;
      }
      prior=seen && !seen.waiting?seen:undefined;
      if (!alive() || held) continue;
      if (io.check) await io.keepAlive();
      if (!alive() || held) continue;
      const kind=seen?.waiting || 'unknown', now=io.now();
      if (kind!==phase) {phase=kind;phaseSince=now;}
      // A skeleton turning into a temporarily empty area starts a new
      // grace period. Bound total time even when control states oscillate.
      if (now-idleSince>=120000 || now-phaseSince>=(kind==='loading' || kind==='detail_wait'?90000:30000)) {
        hold(verify && expected?.kind==='unavailable'?expected.reason:
          expected?'action_pending':kind==='loading'?'loading_timeout':kind==='layout'?'unsupported_layout':'not_ready');
        continue;
      }
      if (now-phaseSince>=4000 && kind!==announced) {
        announced=kind;
        io.waiting?.(expected && kind!=='detail_wait'?'loading':kind);
      }
      await delay(400);
    }
  }
  async function run() {
    while (alive()) {
      const seen=await waitForScreen();
      if (!seen || !alive()) break;
      if (held || seen.mark!==epoch) continue;
      io.badge('thinking');
      let reply=await post(seen.packet);
      if (reply.status==='empty_check' || reply.status==='empty_final_check') return confirmEmpty(reply,seen);
      if (reply.status==='empty_final') return {status:'interrupted'};
      if (reply.status==='proposal') {
        const command=reply.command;
        const receipt=await apply(command,seen);
        if (!alive()) return {status:'interrupted'};
        reply=await post(receipt);
        if (reply.status==='confirm') {
          const result=await confirm(reply,command,seen,receipt);
          if (result!==observedAgain) return result;
          await delay(500);
          continue;
        }
      }
      if (!['observed','observe_again'].includes(reply.status)) return reply;
      if (!held) io.badge('running');
      await delay(500);
    }
    return {status:'interrupted'};
  }
  return {run, hold, resumeGate, isLive:alive, isHeld:()=>!!held, takeNext(){const grant=continuation;continuation=null;return grant;},
    resume(){
      if (!alive()) return;
      // The operator can use Back to restore the actual original search
      // document from the browser's cache. Double-read it in this new epoch.
      if (held && expected?.kind==='unavailable') {
        delete expected.original;
        delete expected.departing;
      }
      epoch++;
      held='';
    },
    stop(){epoch++;ended=true;continuation=null;}};
};
