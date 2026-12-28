'use strict';
// Minimal synthetic DOM for list and unavailable-item paths through the isolated
// surface. Do not start a browser or use any installed profile or network.
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../tools/visual-extension/surface.js'),'utf8');
const list='https://search.jd.com/Search?keyword='+encodeURIComponent('试验配件');
function fixture(opts={}){
  const area={left:20,top:30,right:205,bottom:55,width:185,height:25};
  const node=(text,extra={})=>({
    innerText:text,title:'',isConnected:true,parentElement:null,
    checkVisibility(){return !this.hidden;},getClientRects:()=>[area],getBoundingClientRect:()=>area,
    contains(n){return n===this;},querySelector:()=>null,querySelectorAll:()=>[],getAttribute:()=>'',
    closest(sel){return this.ancestor && sel.split(',').includes(this.ancestor)?this:null;},
    ...extra
  });
  const notice=node(opts.text??'暂无搜索结果',{hidden:opts.hidden,ancestor:opts.ancestor});
  if(opts.anchor) {
    notice.href=opts.anchor;
    notice.ancestor='a';
    notice.hasAttribute=()=>false;
  }
  const overlay=node('cover'),card=node('',{getBoundingClientRect:()=>({...area,top:1200,bottom:1225})});
  const nodes=[notice,...opts.cover?[overlay]:[],...opts.card?[card]:[]];
  const body={innerText:opts.body??notice.innerText,getElementsByTagName:()=>nodes};
  let target,version=0;
  const document={
    visibilityState:'visible',hasFocus:()=>!opts.blur,title:'京东搜索',body,readyState:opts.loading?'loading':'complete',
    elementFromPoint:(x,y)=>x>area.right||y>area.bottom?body:opts.occluded?overlay:notice,
    createRange:()=>({selectNodeContents(n){target=n;},getBoundingClientRect:()=>target.getBoundingClientRect()}),
    querySelectorAll(selector){
      if(selector.startsWith('h1,h2,main>p'))return opts.marked?[notice]:[];
      if(selector.startsWith('.sku-name,#productTitle'))return opts.sku?[notice]:[];
      if(selector==='a[href*="item.jd.com/"]' && opts.anchor)return [notice];
      if(selector.startsWith('[role=status],.no-result'))return opts.unmarked?[]:
        opts.duplicate?[notice,node('未找到相关商品')]:[notice];
      if(selector.includes('.gl-item,[data-sku]'))return opts.card?[card]:[];
      if(selector.includes('[role=progressbar]') && opts.skeleton)return [node('加载中')];
      return [];
    }
  };
  const context=vm.createContext({URL,document,location:new URL(opts.url||list),innerWidth:960,innerHeight:600,
    devicePixelRatio:1,scrollX:0,scrollY:0,crypto:{randomUUID:()=>String(++version)},performance:{now:()=>version*450},
    getComputedStyle:()=>({fontSize:'16px',backgroundImage:'none',clipPath:'none',content:'none'})});
  context.top=context.self=context.window=context;
  context.location.assign=url=>opts.onNavigate(url);
  context.visualViewport={scale:1};
  vm.runInContext(source,context);
  return {notice,read:context.zhizaoSurface,document,location:context.location};
}

test('详情页只接受可见且独立的下架提示，错页、其他异常和认证不作下架处理',()=>{
  const url='https://item.jd.com/345.html';
  const options={url,text:'商品已下架',marked:true};
  for (const text of ['商品已下架','该商品已下架。','很抱歉，该商品不存在！','此商品不存在']) {
    const view=fixture({...options,text}).read({});
    assert.deepEqual({...view},{gate:'item_unavailable'});
  }
  for (const [change,gate] of [
    [{text:'下架提醒：如果商品已下架，请联系客服'},'site_page_error'],
    [{url:list},'site_page_error'],[{marked:false},'site_page_error'],[{hidden:true},'site_page_error'],
    [{occluded:true},'site_page_error'],
    [{ancestor:'aside'},'site_page_error'],[{ancestor:'a'},'site_page_error'],[{sku:true},'site_page_error'],
    [{body:'商品已下架 当前界面异常'},'site_page_error'],
    [{body:'商品已下架 拖动滑块'},'site_challenge'],
    [{body:'商品已下架 访问过于频繁'},'site_throttled'],
    [{body:'商品已下架 请先登录'},'sign_in_requested'],
    [{blur:true},'page_interrupted']
  ]) assert.deepEqual({...fixture({...options,...change}).read({})},{gate},JSON.stringify(change));
  for (const change of [{skeleton:true},{loading:true}])
    assert.deepEqual({...fixture({...options,...change}).read({})},{loading:true});
});

test('下架商品在列表换位后仍不可点击，正常的新商品仍可进入',()=>{
  for(const id of [345,678]){
    const jumps=[];
    const anchor='https://item.jd.com/'+id+'.html';
    const {read}=fixture({anchor:anchor+'?tracking=ignored',text:'微型舵机组件',onNavigate:url=>jumps.push(url)});
    const view=read({});
    assert.equal(view.regions.length,1);
    const action=read({action:'click',version:view.version,x:35,y:42,unavailable:['/345.html']});
    assert.equal(action.result,id===345?'denied':'applied');
    assert.deepEqual(jumps,id===345?[]:[anchor]);
  }
});

test('隔离文档在自动退回前再次核对原节点、下架、焦点和访问限制，仅允许固定同词地址且一次性消费',()=>{
  const url='https://item.jd.com/345.html',query='试验配件';
  for(const reason of ['one-read','different-notice','loading','challenge','login','focus','site','changed-url',
                       'invalid-query','bad-target','valid']) {
    const jumps=[];
    const opts={url,text:'商品已下架',marked:true,onNavigate:u=>jumps.push(u)};
    const {read,notice,document,location}=fixture(opts);
    assert.equal(read({},url).gate,'item_unavailable');
    if (reason!=='one-read') assert.equal(read({},url).gate,'item_unavailable');
    if (reason==='different-notice') notice.innerText=document.body.innerText='此商品不存在';
    if (reason==='loading') document.readyState='loading';
    if (reason==='challenge') document.title='请完成验证';
    if (reason==='login') document.title='请先登录';
    if (reason==='focus') opts.blur=true;
    if (reason==='site') document.title='访问过于频繁';
    if (reason==='changed-url') location.href='https://item.jd.com/567.html';
    const result=read({},reason==='bad-target'?undefined:url,reason==='invalid-query'?'https://example.invalid/':query);
    if (reason==='valid') {
      assert.equal(result.result,'applied');
      assert.equal(read({},url,query).result,'denied');
      assert.deepEqual(jumps,[list]);
    } else {
      assert.notEqual(result.result,'applied',reason);
      assert.deepEqual(jumps,[],reason);
    }
  }
});

test('实际 surface 只标记受支持的独立原生提示，原文变化会使旧版本失效',()=>{
  const {read,notice}=fixture();
  for(const text of ['暂无搜索结果','没有找到相关商品！','暂无相关商品','未找到相关商品。','没有相关商品']){
    notice.innerText=text;
    const a=read({},list),b=read({},list);
    assert.equal(a.empty,true);
    assert.equal(b.version,a.version);
    assert.equal(a.regions.length,1);
    assert.ok(!a.table && !a.inputBox);
    assert.ok(!JSON.stringify(a).includes(text));
    assert.equal(read({version:a.version,action:'click',x:35,y:42}).result,'denied');
  }
  const original=read({},list);
  notice.innerText='没有找到相关商品';
  assert.notEqual(read({},list).version,original.version);
  assert.equal(read({},list+'&keyword=another').gate,'outside_scope');
});

test('空白、加载、泛文案、隐藏遮盖、商品卡片和身份验证均不能给出空结果标记',()=>{
  for(const opts of [
    {text:''},{text:'暂无商品，稍后再试'},{text:'未找到相关商品 点击购买'},{text:'加载中'},
    {loading:true},{skeleton:true},{unmarked:true},{hidden:true},{blur:true},{cover:true},
    {occluded:true},{card:true},{duplicate:true},{ancestor:'aside'},{ancestor:'a'},{ancestor:'[aria-hidden=true]'},
    {url:list+'&keyword=another'},{url:'https://search.jd.com/Search?page=2'},
    {body:'请先登录'},{body:'请完成验证'},{body:'系统异常'},{body:'搜索结果加载失败'},{body:'请求过于频繁'}
  ]) {
    const {read}=fixture(opts);
    assert.notEqual(read({}).empty,true,JSON.stringify(opts));
  }
});
