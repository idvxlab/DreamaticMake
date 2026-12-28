'use strict';
// Execute the isolated surface with a strict in-memory DOM. The mock rail
// raises if any browser-side logic attempts to read its labels or counters.
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const path=require('node:path');
const fs=require('node:fs');
const source=fs.readFileSync(path.join(__dirname,'../tools/visual-extension/surface.js'),'utf8');
const item='https://item.jd.com/345.html',query='微型电机 12V';
const list='https://search.jd.com/Search?keyword='+encodeURIComponent(query);
function fixture(extra={}) {
  const f={clock:0,jumps:[],...extra},style={position:'static',visibility:'visible',opacity:'1',
    backgroundColor:'rgba(0, 0, 0, 0)',backgroundImage:'none',boxShadow:'none',animationName:'none',content:'none'};
  let id=0;
  function element(tagName,props={}) {
    return {nodeType:1,tagName,childNodes:[],css:{},isConnected:true,innerText:'',getClientRects:()=>[{}],
      getBoundingClientRect:()=>({left:0,right:960,top:0,bottom:600,width:960,height:600}),
      checkVisibility:()=>true,closest:()=>null,querySelector:()=>null,querySelectorAll:()=>[],
      matches(){return !!this.blocked;},
      contains(n){return n===this || this.childNodes.some(c=>c===n || c.contains?.(n));},...props};
  }
  f.element=element;
  const app=f.app=element('DIV');
  const rail=f.rail=element('ASIDE',{css:{position:'fixed'},
    getBoundingClientRect:()=>({left:960-(f.width??45),top:120,bottom:480,width:f.width??45,right:960,height:360})});
  const guarded=()=>{throw Error('The toolbar must not be read');};
  Object.defineProperty(rail,'innerText',{get:guarded});
  Object.defineProperty(rail,'textContent',{get:guarded});
  const body=f.body=element('BODY',{childNodes:f.noRail?[app]:[app,rail]});
  if(!f.noRail && !f.width) Object.defineProperty(body,'innerText',{get:guarded});
  const document=f.document={
    visibilityState:'visible',hasFocus:()=>!f.blur,title:'京东',body,documentElement:element('HTML'),
    readyState:'complete',elementFromPoint:()=>body,
    querySelectorAll(selector) {
      if(selector.startsWith('[role=toolbar]'))return f.noRail?[]:[rail];
      if(selector.startsWith('[aria-busy=true]'))return f.busy?[element('DIV')]:[];
      if(selector.startsWith('dialog[open]'))return f.dialog?[element('DIV',{innerText:f.dialog,id:'',className:''})]:[];
      if(selector.startsWith('[role=alert]'))return f.alertWrap?[body]:f.alert?[element('DIV',{innerText:f.alert})]:[];
      return [];
    }
  };
  const location=f.location=new URL(item);
  location.assign=url=>f.jumps.push(url);
  const context=vm.createContext({document,URL,location,innerWidth:960,innerHeight:600,devicePixelRatio:1,
    scrollX:0,scrollY:0,performance:{now:()=>f.clock},crypto:{randomUUID:()=>String(++id)},
    getComputedStyle:n=>({...style,...n.css})});
  context.window=context.top=context.self=context;
  context.visualViewport={scale:1};
  vm.runInContext(source,context);
  f.observe=()=>context.zhizaoSurface({},item);
  f.back=(why='detail_not_loaded')=>context.zhizaoSurface({},item,query,why);
  f.repeat=ms=>{
    for(f.clock=0;f.clock<ms;f.clock+=400)assert.equal(f.observe().waiting,'detail_wait');
  };
  return f;
}

test('完全空白或只有窄工具条时本地计时，未传文字、编号、图像或数量，满一分钟后仅一次同词返回',()=>{
  for(const noRail of [false,true]) {
    const f=fixture({noRail});
    if (!noRail) f.body.css.backgroundColor='rgb(245, 247, 250)';
    const first=f.observe();
    assert.deepEqual(Object.keys(first).sort(),['shell','waiting']);
    assert.equal(first.waiting,'detail_wait');
    f.repeat(60400);
    assert.equal(first.shell,f.observe().shell);
    assert.equal(f.back().result,'applied');
    assert.equal(f.back().result,'denied');
    assert.deepEqual(f.jumps,[list]);
  }
});

test('加载、推荐、参数、图像、链接、遮盖、页外内容和异常均不能当成空白',()=>{
  for (const reason of ['busy','incomplete','challenge','sign-in','rate','error','dialog','text','image','button',
                        'skeleton','unsupported','offscreen','invisible','overlay','cssImage','shadow','mask','font',
                        'railContent','railOverflow','wide','unknown','blur','alertWrap','clip','filter','maskImage','color']) {
    const f=fixture(reason==='wide'?{width:300}:{});
    const {app,document,rail,element}=f;
    if (reason==='busy') f.busy=true;
    if (reason==='incomplete') document.readyState='interactive';
    if (reason==='challenge') document.title='请完成验证';
    if (reason==='sign-in') f.dialog='请先登录';
    if (reason==='rate') f.alert='访问过于频繁';
    if (reason==='error') f.alert='当前页面异常';
    if (reason==='dialog') f.dialog='其他对话框';
    if (reason==='text') app.innerText='商品推荐';
    if (reason==='image') app.childNodes.push(element('IMG'));
    if (reason==='button') app.childNodes.push(element('A'));
    if (reason==='skeleton') app.css.animationName='shimmer';
    if (reason==='unsupported') app.childNodes.push(element('TABLE'));
    if (reason==='offscreen') app.childNodes.push({nodeType:3,nodeValue:'商品参数'});
    if (reason==='invisible') app.hidden=true;
    if (reason==='overlay') app.css.position='fixed';
    if (reason==='cssImage') app.css.backgroundImage='url(placeholder)';
    if (reason==='color') app.css.backgroundColor='rgb(180, 200, 200)';
    if (reason==='shadow') app.shadowRoot={};
    if (reason==='mask') app.blocked=true;
    if (reason==='font') document.fonts={status:'loading'};
    if (reason==='railContent') rail.querySelector=()=>element('IFRAME');
    if (reason==='railOverflow') rail.querySelectorAll=()=>[element('DIV')];
    if (reason==='alertWrap') f.alertWrap=true;
    if (reason==='clip') app.css.clipPath='inset(100%)';
    if (reason==='filter') app.css.filter='opacity(0)';
    if (reason==='maskImage') app.css.maskImage='url(mask)';
    if (reason==='unknown') app.childNodes.push(element('CUSTOM-PANEL'));
    if (reason==='blur') f.blur=true;
    const view=f.observe();
    assert.notEqual(view.waiting,'detail_wait',reason);
    assert.equal(view.shell,undefined,reason);
    assert.equal(f.jumps.length,0);
  }
});

test('自动返回与下架回执互斥，最后一刻恢复商品、出现风控或改变文档均取消导航',()=>{
  for(const issue of ['early','wrong-grant','gap','single','redrawn','url','body','blur','error','challenge',
                      'busy','rate','login','loaded','image']) {
    const f=fixture();
    f.repeat(issue==='early'?59600:issue==='single'?400:60400);
    if(issue==='gap' || issue==='single')f.clock+=60000;
    if(issue==='redrawn') f.body.childNodes[0]=f.element('DIV');
    if(issue==='url') f.location.href='https://item.jd.com/678.html';
    if(issue==='body') f.body.childNodes.push(f.element('DIV'));
    if(issue==='blur') f.blur=true;
    if(issue==='error') f.alert='商品详情加载失败';
    if(issue==='challenge') f.document.title='安全验证';
    if(issue==='busy') f.busy=true;
    if(issue==='rate') f.alert='操作过于频繁';
    if(issue==='login') f.dialog='请先登录';
    if(issue==='loaded') f.app.innerText='电机转换板';
    if(issue==='image') f.app.childNodes.push(f.element('IMG'));
    const result=f.back(issue==='wrong-grant'?'item_unavailable':'detail_not_loaded');
    assert.notEqual(result.result,'applied',issue);
    assert.deepEqual(f.jumps,[],issue);
  }
});
