// JSONL fixture for the real market session. Only synthetic pages exist in
// this temporary profile. All unrecognised requests are denied, not forwarded.
'use strict';
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const assert=require('node:assert/strict');
const {chromium}=require(require.resolve('playwright',{
  paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const root=fs.mkdtempSync(path.join(os.tmpdir(),'zhizao-study-isolated-'));
const profile=path.join(root,'chrome-profile');
fs.mkdirSync(profile);
fs.writeFileSync(path.join(root,'procurement-platforms.json'),JSON.stringify({profile}));
process.env.ZHIZAO_WEB_STATE=root;
const {runSession}=require('../../tools/market-check.cjs');

const home='https://www.taobao.com/';
const main='https://item.taobao.com/item.htm?id=7123';
const other='https://item.taobao.com/item.htm?id=7124';
const cdn='https://img.alicdn.com/fixture/';
const form='<style>form{position:absolute;left:125px;top:113px;display:flex}'+
  'input,button{box-sizing:border-box;width:410px;height:38px;font:18px sans-serif}'+
  'button{width:90px;background:#fa5a16;color:white;border:0}</style>'+
  '<form id="J_TSearchForm" method="get" action="https://s.taobao.com/search">'+
  '<input type="text" id="q" name="q" autocomplete="off"><button class="btn-search" type="submit">搜索</button></form>';
const linkless=process.argv.includes('--linkless');
const cards='<style>body{display:flex;gap:28px;padding:40px}a,article{display:block;color:#17324a;width:260px;cursor:pointer}h2{font-size:18px}</style>'+
  (linkless?
  '<article class="product-card" data-item-id="7123" role="link"><img width="260" height="180" src="'+cdn+'coupler.svg"><h2>金属联轴器 3mm 标准款 加长款</h2></article>'+
  '<article class="product-card" data-item-id="7124" role="link"><img width="260" height="180" src="'+cdn+'tape.svg"><h2>文具胶带 3mm 宽</h2></article>'+
  '<script>for(const card of document.querySelectorAll("article"))card.addEventListener("click",e=>{if(e.isTrusted && e.target.matches("img"))location.assign("https://item.taobao.com/item.htm?id="+card.dataset.itemId)})</script>':
  '<a href="'+main+'"><img width="260" height="180" src="'+cdn+'coupler.svg"><h2>金属联轴器 3mm 标准款 加长款</h2></a>'+
  '<a href="'+other+'"><img width="260" height="180" src="'+cdn+'tape.svg"><h2>文具胶带 3mm 宽</h2></a>');
const product='<style>body{font:18px sans-serif}#skuOptions{display:flex;gap:22px}.skuItem{border:2px solid #aaa;padding:14px;cursor:pointer}'+
  '.selected{border-color:#ec5800;background:#fff0dd}li{padding:6px}#description{margin-top:690px}</style>'+
  '<h1>金属联轴器 3mm</h1><div id="skuOptions"><span class="skuItem selected" aria-selected="true">标准款</span>'+
  '<span class="skuItem" aria-selected="false">加长款</span></div>'+
  '<h2>商品参数</h2><ul id="J_AttrUL"><li id="size">标准款 内径 3 mm</li><li>材质 铝合金</li></ul>'+
  '<div id="description"><img id="drawing" width="680" height="1160" src="'+cdn+'standard.svg"></div>'+
  '<script>const opts=[...document.querySelectorAll(".skuItem")];'+
  'for(const option of opts)option.addEventListener("click",event=>{if(!event.isTrusted)return;'+
  'for(const x of opts){x.classList.toggle("selected",x===option);x.setAttribute("aria-selected",String(x===option));}'+
  'document.querySelector("#size").textContent=option.innerText+" 内径 3 mm";'+
  'document.querySelector("#drawing").src="'+cdn+'"+(option===opts[1]?"extended":"standard")+".svg";});</script>';
const text=(x,y,s,size=28)=>'<text x="'+x+'" y="'+y+'" fill="#112e43" font-size="'+size+'" font-family="Microsoft YaHei, sans-serif">'+s+'</text>';
const svg=(width,height,body)=>'<svg xmlns="http://www.w3.org/2000/svg" width="'+width+'" height="'+height+'">'+
  '<rect width="100%" height="100%" fill="#f2f7fa"/>'+body+'</svg>';
function drawing(extended) {
  const name=extended?'加长款':'标准款',length=extended?25:16,diameter=extended?12:10;
  return svg(680,1160,text(45,60,name+' 金属联轴器尺寸图',33)+text(45,111,'单位 mm · 模拟图纸',23)+
    '<g stroke="#193753" stroke-width="3" fill="#c7dae5"><rect x="95" y="195" width="475" height="200" rx="7"/>'+
    '<path d="M95 270H570M95 320H570" stroke-dasharray="12 8"/><rect x="222" y="195" width="24" height="75"/>'+
    '<path d="M95 410V470 M570 410V470 M95 445H570 M109 438L95 445L109 452 M556 438L570 445L556 452" fill="none"/></g>'+
    text(193,505,name+' 总长 '+length+' mm',34)+
    text(45,704,name+' 端面尺寸图',32)+
    '<g fill="#c7dae5" stroke="#193753" stroke-width="3"><circle cx="175" cy="910" r="120"/>'+
    '<circle cx="175" cy="910" r="30" fill="white"/><path d="M175 790H340 M175 1030H340 M175 880H340 M175 940H340"/></g>'+
    text(354,807,'外径 '+diameter+' mm',32)+text(354,923,'内径 3 mm',32)+text(45,1116,name+' · 所有尺寸单位 mm',24));
}
const images=new Map([
  [cdn+'A.svg',svg(270,95,text(12,58,'标准款 16 mm'))],
  [cdn+'B.svg',svg(270,95,text(12,58,'加长款 25 mm'))],
  [cdn+'coupler.svg',svg(260,180,'<rect x="35" y="30" width="165" height="75" rx="24" fill="#507584"/>'+
    '<ellipse cx="199" cy="68" rx="24" ry="37" fill="#aac1cd"/><ellipse cx="199" cy="68" rx="9" ry="14" fill="#183142"/>'+
    text(28,153,'联轴器 3 mm',25))],
  [cdn+'tape.svg',svg(260,180,'<circle cx="130" cy="67" r="45" fill="none" stroke="#dc8824" stroke-width="24"/>'+
    text(25,153,'胶带 3 mm 宽',25))],
  [cdn+'standard.svg',drawing(false)],[cdn+'extended.svg',drawing(true)],
]);
// The names A and B carry no dimension. A selection test must actually
// observe the public option crops to see which choice is 25 mm long.
const groupPanel='<div role="radiogroup" aria-label="型号">'+
  '<span role="option" aria-selected="true"><img src="'+cdn+'A.svg">甲款</span>'+
  '<span role="option" aria-selected="false"><img src="'+cdn+'B.svg">乙款</span></div>'+
  '<div role="radiogroup" aria-label="包装">'+
  '<span role="option" aria-selected="true">裸装</span><span role="option" aria-selected="false">含螺丝</span></div>';
const grouped='<style>body{font:24px sans-serif} span{display:inline-block;padding:12px;border:2px solid gray;cursor:pointer;margin:8px}'+
  'img{display:block}[aria-selected=true]{border-color:orange}</style><h1>金属联轴器 3mm</h1>'+
  '<div id="skuOptions"><span id="more">展开规格</span></div>'+
  '<ul id="J_AttrUL"><li id="size">材质 铝合金</li></ul><button>立即购买</button>'+
  '<script>document.querySelector("#more").addEventListener("click",e=>{if(!e.isTrusted)return;'+
  'e.target.outerHTML='+JSON.stringify(groupPanel)+';for(const option of document.querySelectorAll("[role=option]"))'+
  'option.addEventListener("click",event=>{if(!event.isTrusted)return;'+
  'for(const peer of option.parentElement.children)peer.setAttribute("aria-selected",String(peer===option));'+
  'const selected=[...document.querySelectorAll("[aria-selected=true]")].map(v=>v.innerText.trim()).join(" ");'+
  'document.querySelector("#size").textContent=selected+" 内径 3 mm";});});</script>';
let detailLoads=0;
async function intercept(route) {
  const req=route.request(),url=req.url(),parsed=new URL(url);
  if (req.method()!=='GET') return route.abort();
  if (req.resourceType()==='image' && images.has(url))
    return route.fulfill({contentType:'image/svg+xml; charset=utf-8',body:images.get(url)});
  if (!req.isNavigationRequest()) return route.abort();
  if (linkless && url===main && ++detailLoads>1) return route.abort();
  const body=url===home?form:
    parsed.origin==='https://s.taobao.com' && parsed.pathname==='/search' && parsed.searchParams.has('q')?cards:
    url===main?(process.argv.includes('--groups')?grouped:product):url===other?'<h1>文具胶带 3mm 宽</h1><ul id="J_AttrUL"><li>用途 文具</li></ul>':null;
  if (!body) return route.abort();
  return route.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><meta charset="utf-8">'+body});
}

const launch=chromium.launchPersistentContext.bind(chromium);
let ctx;
chromium.launchPersistentContext=async (dir,options)=>{
  assert.equal(dir,fs.realpathSync(profile));
  assert.equal(options.acceptDownloads,false);
  ctx=await launch(dir,{...options,headless:true,serviceWorkers:'block',offline:true,
    proxy:{server:'http://127.0.0.1:1'},viewport:{width:1280,height:720},
    args:['--disable-sync','--disable-background-networking','--disable-component-update','--disable-extensions']});
  await ctx.route('**/*',intercept);
  return ctx;
};
async function mainSession() {
  try {
    await runSession(process.stdin,event=>process.stdout.write(JSON.stringify(event)+'\n'),8000);
  } finally {
    await ctx?.close().catch(()=>{});
    assert.equal(path.dirname(fs.realpathSync(root)),fs.realpathSync(os.tmpdir()));
    fs.rmSync(root,{recursive:true,force:true,maxRetries:4,retryDelay:125});
  }
}
mainSession().catch(error=>{console.error('Isolated fixture stopped:',error.name);process.exitCode=1;});
