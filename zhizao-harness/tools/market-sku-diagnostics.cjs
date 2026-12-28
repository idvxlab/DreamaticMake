'use strict';
// Explicitly enabled, content-free counts only. Never write the browser's
// objects, URLs, text, frame buffers, selector strings or exception messages.
const fs=require('node:fs'), path=require('node:path');
const enabled=()=>process.env.ZHIZAO_SKU_DIAGNOSTICS==='1';
const filters=['hidden','excluded','complex','outside','nonProduct','container','geometry',
  'ambiguous','nested','image','groupUnsafe','groupConflict','groupNoTitle','groupHidden','groupMetadata',
  'noControl','noScope','error','unsafeMetadata','serviceTitle','serviceBefore','actionTitle','actionBefore'];
const outcomes=['confirmed','single','unconfirmed','unavailable','failed','loading'];
const phases=['start','look','observed','result'];
const count=n=>Number.isSafeInteger(n)&&n>0?Math.min(n,9999):0;

function serialize(phase,signal) {
  if (!phases.includes(phase)) return null;
  const data={time:new Date().toISOString(),phase};
  if (phase==='result') {
    data.status=outcomes.includes(signal.status)?signal.status:'unknown';
  } else if (phase==='observed') {
    data.passiveFrame=signal.passiveFrame===true;
    data.anchor=signal.anchor===true;
  } else {
    for (const key of ['roots','visibleRoots','titles','native','named','busy','scanned','found','groups',
      'options','selected','expand','signals','summaries']) data[key]=count(signal[key]);
    data.filtered=Object.fromEntries(filters.filter(k=>count(signal.filtered?.[k])).map(k=>[k,count(signal.filtered[k])]));
    data.nativeFiltered=Object.fromEntries(filters.filter(k=>count(signal.nativeFiltered?.[k])).map(k=>[k,count(signal.nativeFiltered[k])]));
  }
  return JSON.stringify(data);
}

function record(phase,signal) {
  if (!enabled()) return;
  try {
    const line=serialize(phase,signal);
    if (!line) return;
    const root=path.resolve(__dirname,'../.runs'),dir=path.join(root,'diagnostics'),file=path.join(dir,'sku.jsonl');
    fs.mkdirSync(root,{recursive:true});
    if (fs.lstatSync(root).isSymbolicLink()) return;
    fs.mkdirSync(dir,{recursive:true});
    if (fs.lstatSync(dir).isSymbolicLink() || fs.existsSync(file) && fs.lstatSync(file).isSymbolicLink()) return;
    fs.appendFileSync(file,line+'\n',{mode:0o600});
  } catch { /* Logging never changes the procurement flow. */ }
}

async function scan(page,phase,arg,nodes,rows,items,groups) {
  if (!enabled()) return;
  const census=await page.evaluate(({candidates,physicalPattern,exclude})=>{
    const roots=Array.from(document.querySelectorAll(candidates));
    const visible=el=>el.getClientRects().length>0 && el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true});
    const physical=new RegExp(physicalPattern,'i');
    const titles=[...document.querySelectorAll('span,div,p,dt,legend,h2,h3,h4')].slice(0,3500).filter(el=>
      el.childNodes.length===1 && el.firstChild.nodeType===3 && physical.test(el.firstChild.data.trim().replace(/[:：]$/,'')) &&
      visible(el) && !el.closest(exclude)).length;
    const number=sel=>document.querySelectorAll(':is('+candidates+') :is('+sel+')').length;
    return {roots:roots.length,visibleRoots:roots.filter(visible).length,titles,
      native:number('[data-vid],[data-value-id],[role=radio],[role=option],[aria-checked],[aria-selected]'),
      named:number('[class*="skuItem" i],[class*="valueItem" i],[class*="propValue" i],[class*="skuValue" i]'),
      busy:number('[aria-busy=true],[role=progressbar],[class*="skeleton" i]')};
  },arg).catch(()=>({}));
  const filtered=Object.fromEntries(filters.map(key=>[key,rows.filter(r=>(r?.reject || (!r?'error':''))===key).length]));
  const nativeFiltered=Object.fromEntries(filters.map(key=>[key,rows.filter(r=>r?.native && r.reject===key).length]));
  const number=kind=>items.filter(v=>v.kind===kind).length;
  record(phase,{...census,filtered,nativeFiltered,found:nodes.length,scanned:rows.length,groups:groups.size,
    options:number('option'),selected:items.filter(v=>v.kind==='option' && v.selected).length,
    signals:number('signal'),summaries:number('summary'),expand:number('expand')});
}
module.exports={enabled,record,scan,serialize};
