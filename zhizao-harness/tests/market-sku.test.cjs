'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {study}=require('../tools/market-study.cjs');
const url='https://item.taobao.com/item.htm?id=71';
let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});

async function run(t,markup,model,platform='Taobao',canonical,session={}) {
  const page=await browser.newPage({serviceWorkers:'block',viewport:{width:940,height:650}});
  await page.route('**/*',route=>route.request().url()==='https://img.alicdn.com/blue.svg' ?
    route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="99" height="60"><rect width="99" height="60" fill="blue"/></svg>'}):route.abort());
  t.after(()=>page.close());
  await page.setContent('<style>span,li{display:inline-block;padding:5px;margin:5px} .selected{outline:solid orange 2px}</style>'+
    '<header>收货地址 13812345678</header><h1>联轴器</h1>'+markup+
    '<ul id="J_AttrUL"><li>材料 合金</li></ul><script>window.hits=[];document.addEventListener("click",e=>{'+
    'if(!e.isTrusted)return;const o=e.target.closest("[data-vid],.skuItem,.chip,[role=option]");'+
    'window.hits.push((o||e.target).innerText);if(!o || o.dataset.ignore)return;'+
    'for(const p of o.parentElement.children)p.classList.toggle("selected",o===p);});</script>');
  const events=[];
  const cases=[{title:'联轴器',url}];
  await study(page,{platform,url,study:true,visualSKU:true},cases,{guard:async()=>{},canonical,...session,
    decide:async event=>{
      events.push(event);
      assert.doesNotMatch(JSON.stringify(event),/13812345678|收货地址|blue\.svg|加入购物车|联系客服/);
      return {event:'study',index:await model(event,page)};
    }});
  return {events,hits:await page.evaluate(()=>window.hits),detail:events.find(e=>e.stage==='detail')};
}
const options='<span data-vid="71">短款</span><span data-vid="72">长款</span>';
const panel=body=>'<div class="skuPanel">'+body+'</div>';
const choose=e=>e.stage==='variant'?1:-1;

test('选款诊断仅在显式开启后写入计数和枚举，不写页面内容',async t=>{
  const fs=require('node:fs'), diag=require('../tools/market-sku-diagnostics.cjs');
  const prior=process.env.ZHIZAO_SKU_DIAGNOSTICS;
  t.after(()=>{ if (prior===undefined) delete process.env.ZHIZAO_SKU_DIAGNOSTICS;
    else process.env.ZHIZAO_SKU_DIAGNOSTICS=prior; });
  const saved=fs.appendFileSync,reads=[];
  t.mock.method(fs,'appendFileSync',(file,line,...rest)=>{
    if (file===path.resolve(__dirname,'../.runs/diagnostics/sku.jsonl')) reads.push(JSON.parse(line));
    else return saved(file,line,...rest);
  });
  delete process.env.ZHIZAO_SKU_DIAGNOSTICS;
  diag.record('start',{roots:10});
  assert.equal(reads.length,0);
  process.env.ZHIZAO_SKU_DIAGNOSTICS='1';
  const {detail}=await run(t,panel('<span>规格</span>'+options+'<span data-vid="99">会员服务</span>'),choose);
  assert.equal(detail.selected,'长款');
  const first=reads[0];
  assert.equal(first.phase,'start');
  assert.equal(first.roots,1);
  assert.equal(first.visibleRoots,1);
  assert.equal(first.titles,1);
  assert.equal(first.native,3);
  assert.equal(first.options,2);
  assert.equal(first.filtered.nonProduct,1);
  assert.equal(reads.at(-1).status,'confirmed');
  const injected={url:'SECRET',name:'SECRET',titles:'SECRET',filtered:{excluded:1,SECRET:11},status:'SECRET'};
  assert.equal(diag.serialize('SECRET',injected),null);
  assert.doesNotMatch(JSON.stringify(reads)+diag.serialize('look',injected)+diag.serialize('result',injected),
    /SECRET|规格|短款|长款|会员|skuPanel|taobao|\.png|data-vid|13812345678/);
});

test('配送区域、会员退货、税票均在裁图和判断前排除，只复核在售实体套餐',async t=>{
  const panelHtml='<div class="skuSummary">'+
    '<div class="deliveryBox"><span data-vid="01">示例地区</span></div>'+
    '<div class="skuItem"><span class="valueItem">测试甲市 乙 丙区 丁镇</span>'+
    '<span class="valueItem">88VIP会员退货包运费</span></div>'+
    '<div class="skuItem"><span class="skuItemTitle">颜色分类</span><div>'+
    '<span class="valueItem selected">不含票</span><span class="valueItem">普票</span><span class="valueItem">专票</span></div></div>'+
    '<div class="skuItem"><span class="skuItemTitle">套餐类型</span><div>'+
    '<span class="valueItem selected">基础套装A5</span></div></div>'+
    '<div role="radiogroup" aria-label="发票"><span role="option">电子版</span></div>'+
    '<span style="cursor:pointer">用户偏好信息</span></div>';
  const {events,detail,hits}=await run(t,panelHtml,e=>e.stage==='variant'?0:-1);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.deepEqual(events[0].options,['基础套装A5']);
  assert.equal(events[0].images.length,1);
  assert.equal(events[0].group,'套餐类型');
  assert.deepEqual(detail.sku.groups,[{name:'套餐类型',options:['基础套装A5'],selected:'基础套装A5'}]);
  assert.deepEqual(detail.sku.actions,['kept']);
  assert.equal(detail.selected,'基础套装A5');
  assert.doesNotMatch(JSON.stringify(events),/会员|运费|测试甲|电子版|偏好|示例|含票|普票|专票/);
  assert.deepEqual(hits,[]);
});

test('独立的显示模式和帮助按钮不遮掉本组物理规格，模型看不到也点不到这些按钮',async t=>{
  const markup=panel('<section class="skuItem--test"><div class="skuItemTitle--test">'+
    '<span>颜色分类</span><span>切换大图模式</span><button>联系客服</button></div>'+
    '<div><div data-vid="1"><span role="option">短款</span></div>'+
    '<div data-vid="2"><span role="option">长款</span></div></div></section>');
  const {events,detail,hits}=await run(t,markup,choose);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(events[0].group,'颜色分类');
  assert.deepEqual(events[0].options,['短款','长款']);
  assert.doesNotMatch(JSON.stringify(events),/切换大图模式|客服/);
  assert.equal(detail.selected,'长款');
  assert.deepEqual(hits,['长款']);
});

test('模式切换不能为混合交易、服务、隐藏实物标题或合并文字授权',async t=>{
  const group=caption=>'<div class="skuItem--test"><div class="skuItemTitle--test">'+
    caption+'</div><div>'+options+'</div></div>';
  const markup=panel(group('<span>型号</span><button>立即购买</button>')+
    group('<span>规格</span><span>切换小图模式</span><b>含税服务</b>')+
    group('<span hidden>版本</span><b>联系客服</b>')+
    group('规格 切换大图模式')+group('<span>规格</span><span>切换大图模式</span><b>定制</b>'));
  const {hits,events,detail}=await run(t,markup,choose);
  // The passive observer may see a physical group heading, but none of
  // these options may be offered for a click or reported as selected.
  assert.ok(events.every(e=>e.stage==='sku' || e.stage==='detail'));
  assert.doesNotMatch(JSON.stringify(events),/立即购买|含税服务|切换大图模式|短款|长款/);
  assert.deepEqual(hits,[]);
  assert.deepEqual(detail.options,[]);
  assert.equal(detail.selected,'');
});

test('仅按本组嵌套的纯标题识别三种实物套餐，排除混合服务、发票、隐藏和歧义标题',async t=>{
  const group=(caption,body)=>'<div class="skuItem--test"><div class="skuItemTitle--test">'+caption+
    '</div><div class="valueList">'+body+'</div></div>';
  const option=(i,name)=>'<div class="valueItem--test" data-vid="'+i+'"><span>'+name+'</span></div>';
  const markup=panel(
    group('<span>颜色分类</span><em>发票</em>',option(11,'电子版'))+
    group('<div><span>套餐类型</span></div><span>会员服务</span>',option(12,'标准版'))+
    group('<span style="display:none">型号</span>其他选项',option(13,'混淆甲'))+
    group('<span>电压</span><span>型号</span>',option(14,'混淆乙'))+
    group('<span><b>套餐类型：</b></span><span>共3款</span><a href="/help">查看说明</a>',
      option(71,'基础套装')+option(72,'加长套装')+option(73,'组合套装'))
  );
  const {events,detail,hits}=await run(t,markup,choose);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(events[0].group,'套餐类型');
  assert.deepEqual(events[0].options,['基础套装','加长套装','组合套装']);
  assert.equal(events[0].images.length,3);
  assert.deepEqual(hits,['加长套装']);
  assert.equal(detail.selected,'加长套装');
  assert.doesNotMatch(JSON.stringify(events),/标准版|电子版|混淆|会员|发票|共3款|查看说明/);
});

test('看图选择多组规格，实际点选后只提交确认过的完整组合',async t=>{
  const markup=panel('<div data-group="型号" role="radiogroup">'+options+'</div>'+
    '<div data-group="包装" role="radiogroup"><span role="option">散装</span><span role="option">含插头</span></div>'+
    '<button class="skuItem">加入购物车</button><span class="skuItem">联系客服</span>');
  const {hits,events,detail}=await run(t,markup,e=>{
    if (e.stage==='variant') {
      assert.deepEqual(e.images.map(i=>i.index),[0,1]);
      assert.equal(Buffer.from(e.images[0].png,'base64').subarray(1,4).toString(),'PNG');
    }
    return choose(e);
  });
  assert.deepEqual(events.map(e=>e.stage),['variant','variant','detail']);
  assert.deepEqual(hits,['长款','含插头']);
  assert.deepEqual(detail.sku.actions,['clicked','clicked']);
  assert.deepEqual(events[1].previous,[{name:'型号',selected:'长款'}]);
  assert.equal(detail.selected,'型号=长款 | 包装=含插头');
  assert.deepEqual(detail.options,[detail.selected]);
  assert.equal(detail.sku.status,'confirmed');
});

test('第一次检查加载中，视觉回复期间选项出现，重新观察并只点一次',async t=>{
  const {events,detail,hits}=await run(t,panel('<span class="loading">加载中</span>'),async(e,p)=>{
    if (e.stage==='sku') {
      assert.equal(e.images.length,1);
      await p.locator('.skuPanel').evaluate((el,html)=>el.innerHTML=html,options);
      return 0;
    }
    return choose(e);
  });
  assert.deepEqual(events.map(e=>e.stage),['sku','variant','detail']);
  assert.deepEqual(hits,['长款']);
  assert.equal(detail.selected,'长款');
});

test('陌生规格布局仅观察公开标题和加载轮廓，视觉请求展开不会点击未知区域',async t=>{
  const markup='<section id="opaque"><h3>商品规格</h3>'+
    '<div class="skeleton" style="background:red;width:200px;height:40px">HIDDEN_BACKGROUND</div>'+
    '<div style="background:red;width:230px;height:42px">PRIVATE_NEIGHBOUR</div></section>';
  const {events,hits,detail}=await run(t,markup,async(e,p)=>{
    if (e.stage!=='sku') return choose(e);
    assert.deepEqual(e.indicators,['商品规格 / 加载占位']);
    assert.equal(e.images.length,1);
    assert.doesNotMatch(JSON.stringify(e),/HIDDEN_BACKGROUND|PRIVATE_NEIGHBOUR/);
    const masked=await p.evaluate(async png=>{
      const img=new Image();img.src='data:image/png;base64,'+png;await img.decode();
      const canvas=document.createElement('canvas');canvas.width=img.width;canvas.height=img.height;
      const g=canvas.getContext('2d');g.drawImage(img,0,0);
      const pixels=g.getImageData(0,0,img.width,img.height).data;
      let red=0,outline=0;
      for(let i=0;i<pixels.length;i+=4) {
        if (pixels[i]>225 && pixels[i+1]<50 && pixels[i+2]<50) red++;
        if (pixels[i]===214 && pixels[i+1]===226 && pixels[i+2]===237) outline++;
      }
      return {red,outline};
    },e.images[0].png);
    assert.equal(masked.red,0);
    assert.ok(masked.outline>1000);
    await p.locator('#opaque').evaluate((el,html)=>el.innerHTML=html,panel(options));
    return 2;
  });
  assert.deepEqual(events.map(e=>e.stage),['sku','variant','detail']);
  assert.deepEqual(hits,['长款']);
  assert.equal(detail.selected,'长款');
});

test('规格区在视窗外时先定位标题，触发迟加载后再选款',async t=>{
  const markup='<div style="height:1800px"></div><section id="below"><h3>套餐类型</h3><div>...</div></section>'+
    '<script>const target=document.querySelector("#below");'+
    'const io=new IntersectionObserver(v=>{if(v[0].isIntersecting){io.disconnect();target.innerHTML='+
    JSON.stringify(panel(options))+';}});io.observe(target);</script>';
  const {detail,hits}=await run(t,markup,choose);
  assert.equal(detail.selected,'长款');
  assert.deepEqual(hits,['长款']);
});

test('会员和开票区域不能作为规格视觉兜底，迟于十秒的真实选项仍可恢复',async t=>{
  const markup='<section><h3>颜色分类</h3><div class="skeleton">会员退货</div><b>开票</b></section>'+
    '<script>setTimeout(()=>document.body.insertAdjacentHTML("beforeend",'+JSON.stringify(panel(options))+'),11100)</script>';
  const {events,hits,detail}=await run(t,markup,choose);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(detail.selected,'长款');
  assert.deepEqual(hits,['长款']);
});

test('延迟挂载的折叠区会重新观察，空白不产生模型请求或错误序号',async t=>{
  const markup=panel('')+'<script>setTimeout(()=>{const span=document.createElement("span");'+
    'span.innerText="展开规格";document.querySelector(".skuPanel").append(span);'+
    'span.addEventListener("click",()=>span.outerHTML='+JSON.stringify(options)+');},2450)</script>';
  const {events,detail}=await run(t,markup,e=>e.stage==='sku'?2:choose(e));
  assert.equal(events[0].attempt,1);
  assert.equal(events[0].images.length,1);
  assert.equal(detail.selected,'长款');
});

test('第二组切换后第一组同名变号时整组保持未确认',async t=>{
  const markup=panel('<div data-group="型号" role="radiogroup">'+options+'</div>'+
    '<div data-group="包装" role="radiogroup"><span role="option">散装</span><span id="kit" role="option">含插头</span></div>')+
    '<script>document.querySelector("#kit").addEventListener("click",()=>'+
    'document.querySelector("[data-vid=\'72\']").dataset.vid="777")</script>';
  const {detail}=await run(t,markup,choose);
  assert.equal(detail.selected,'');
  assert.equal(detail.sku.status,'unconfirmed');
});

test('明确的加载异常保留失败状态，不能推断单款或点击重试弹层',async t=>{
  const {detail,hits}=await run(t,panel('<span>规格加载失败</span><button>重新加载</button>'),e=>e.stage==='sku'?1:-1);
  assert.equal(detail.sku.status,'failed');
  assert.equal(detail.selected,'');
  assert.deepEqual(hits,[]);
});

test('单组图片选项根据裁片选择，并确认页面高亮',async t=>{
  const {detail,events}=await run(t,panel('<div role="option"><img src="https://img.alicdn.com/blue.svg" alt="蓝板"></div>'),
    e=>e.stage==='variant'?0:-1);
  assert.deepEqual(events[0].options,['蓝板']);
  assert.equal(events[0].images.length,1);
  assert.equal(detail.selected,'蓝板');
});

test('明确标明唯一在售款式时无需点击即可回读，普通商品标题不能代替确认',async t=>{
  const {detail,hits}=await run(t,panel('<span>唯一在售款式：预焊长款</span>'),choose);
  assert.equal(detail.selected,'预焊长款');
  assert.equal(detail.sku.status,'single');
  assert.deepEqual(hits,[]);
});

test('有独立且安全的展开入口才能展开，并在新面板重新观察',async t=>{
  const body=panel('<span id="more">展开规格</span><button>加入购物车</button>')+
    '<script>document.getElementById("more").addEventListener("click",e=>{if(e.isTrusted)e.target.outerHTML='+JSON.stringify(options)+';});</script>';
  const {events,detail}=await run(t,body,e=>e.stage==='sku'?2:choose(e));
  assert.deepEqual(events.map(e=>e.stage),['sku','variant','detail']);
  assert.equal(detail.selected,'长款');
});

test('在京东分组中同样拒绝自定义链接和登录弹层',async t=>{
  const body='<div id="choose-attr-1"><div class="dt">型号</div><div class="dd">'+
    '<span class="item selected">直连</span><a href="/order"><span class="item">混淆</span></a>'+
    '<div role="dialog"><span class="item">仅登录</span></div></div></div>';
  const {events,detail,hits}=await run(t,body,e=>e.stage==='variant'?0:-1,'JD');
  assert.deepEqual(events[0].options,['直连']);
  assert.equal(detail.selected,'直连');
  assert.deepEqual(hits,[]);
});

test('页面没有回读点击结果时，禁止沿用上一个选中款或拟选款',async t=>{
  const {detail,hits}=await run(t,panel('<span class="selected" data-vid="1">短款</span>'+
    '<span data-ignore="x" data-vid="2">长款</span>'),choose);
  assert.deepEqual(hits,['长款']);
  assert.equal(detail.selected,'');
  assert.equal(detail.sku.status,'unconfirmed');
  assert.deepEqual(detail.parameters,[]);
  assert.deepEqual(detail.images,[]);
});

const packaging='<div data-group="包装" role="radiogroup"><span role="option">散装</span>'+
  '<span role="option">含插头</span></div>';
const modelGroup=body=>'<div data-group="型号" role="radiogroup">'+body+'</div>';

test('选项立即高亮但规格面板仍忙，等下组挂载，不裁取整面板',async t=>{
  const markup=panel(modelGroup(options))+
    '<script>document.querySelector("[data-vid=\\\"72\\\"]").addEventListener("click",()=>{'+
    'const root=document.querySelector(".skuPanel");root.setAttribute("aria-busy","true");'+
    'setTimeout(()=>{root.removeAttribute("aria-busy");root.insertAdjacentHTML("beforeend",'+
    JSON.stringify(packaging)+');},1800);});</script>';
  const {events,detail,hits}=await run(t,markup,choose);
  assert.deepEqual(events.map(e=>e.stage),['variant','variant','detail']);
  assert.deepEqual(hits,['长款','含插头']);
  assert.equal(detail.selected,'型号=长款 | 包装=含插头');
});

for (const failed of [false,true]) test('选款后原页等待并复核同款，只点击一次 '+(failed?'失败交还':'慢于首次回读'),
  {timeout:34000},async t=>{
  const {watcher}=require('../tools/market-wait.cjs');
  const state=failed?'规格加载失败':'正在加载';
  const markup=panel(modelGroup(options))+
    '<script>document.querySelectorAll("[data-vid]")[1].addEventListener("click",()=>{'+
    'const s=document.createElement("span");s.className="loading";s.innerText='+JSON.stringify(state)+';'+
    'document.querySelector(".skuPanel").appendChild(s);});</script>';
  let active,handed=0,seen=0;
  const recover=async page=>{
    assert.equal(page.isClosed(),false);
    await page.locator('.loading').evaluate(el=>el.remove());
  };
  const {events,hits,detail}=await run(t,markup,async(e,page)=>{
    active=page;
    return e.stage==='sku'?(failed?1:0):choose(e);
  },'Taobao',undefined,{
    detailWait:watcher({platform:'Taobao',product:true,visualWait:true,observeMs:120,waitMs:4200,
      notify:()=>{},async decide(e){
        seen++;assert.equal(e.stage,'detail_wait');await recover(active);
        return {event:'observation',state:'loading'};
      }}),
    gateMs:2800,async handoff(page,reason){
      assert.equal(reason,'page_interrupted');handed++;await recover(page);
    }
  });
  assert.equal(handed,failed?1:0);
  assert.equal(seen,failed?0:1);
  assert.deepEqual(hits,['长款']);
  assert.equal(events.filter(e=>e.stage==='detail').length,1);
  assert.equal(detail.selected,'长款');
  assert.equal(detail.sku.status,'confirmed');
  assert.ok(detail.parameters.length>0);
});

for (const visible of [true,false]) test('长时间停在旧高亮时等原页切换，不提交旧款参数 '+(visible?'页面提示加载':'无提示'),
  {timeout:36000},async t=>{
  const {watcher}=require('../tools/market-wait.cjs');
  const markup=panel('<span class="selected" data-vid="71">短款</span>'+
    '<span data-ignore="1" data-vid="72">长款</span>')+(visible?'<p id="notice">正在加载</p>':'');
  let handoffs=0,seen=0,active;
  const finish=async page=>{
    assert.equal(page.isClosed(),false);
    await page.evaluate(()=>{
      document.querySelector('#notice')?.remove();
      for(const el of document.querySelectorAll('[data-vid]'))el.classList.toggle('selected',el.dataset.vid==='72');
      document.querySelector('#J_AttrUL li').textContent='长度 24 mm';
    });
  };
  const {events,hits,detail}=await run(t,markup,(e,page)=>{active=page;return choose(e);},'Taobao',undefined,{
    detailWait:watcher({platform:'Taobao',product:true,visualWait:true,observeMs:80,waitMs:1200,notify:()=>{},
      async decide(e){
        seen++;assert.equal(e.stage,'detail_wait');await finish(active);
        return {event:'observation',state:'loading'};
      }}),
    gateMs:2500,async handoff(page,reason){
      assert.equal(reason,'page_interrupted');handoffs++;await finish(page);
    }
  });
  assert.equal(seen,visible?1:0);
  assert.equal(handoffs,visible?0:1);
  assert.deepEqual(hits,['长款']);
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.equal(detail.selected,'长款');
  assert.equal(detail.sku.status,'confirmed');
  assert.match(JSON.stringify(detail.parameters),/24 mm/);
  assert.doesNotMatch(JSON.stringify(detail.parameters),/合金/);
});

test('点击后加载提示变为失败时复看新提示，保留失败状态且不自动重击',async t=>{
  const markup=panel(modelGroup(options))+
    '<script>document.querySelectorAll("[data-vid]")[1].addEventListener("click",()=>{'+
    'document.querySelector(".skuPanel").insertAdjacentHTML("beforeend",\'<span class="loading">加载中</span>\');'+
    '});</script>';
  const {events,hits,detail}=await run(t,markup,async(e,p)=>{
    if (e.stage!=='sku') return choose(e);
    if (e.attempt===1) {
      await p.locator('.loading').evaluate(el=>el.innerText='规格加载失败');
      return 0;
    }
    assert.deepEqual(e.indicators,['规格加载失败']);
    return 1;
  });
  assert.deepEqual(events.map(e=>e.stage),['variant','sku','sku','detail']);
  assert.deepEqual(hits,['长款']);
  assert.equal(detail.sku.status,'failed');
  assert.equal(detail.selected,'');
  assert.deepEqual(detail.parameters,[]);
});

for (const busy of [false,true]) test('点击后第 4 秒才高亮并挂载下一组，'+(busy?'有加载提示':'旧选项仍可见')+'时不重击',
  {timeout:18000},async t=>{
  const markup=panel(modelGroup('<span data-vid="71" class="selected">短款</span>'+
    '<span data-vid="72" data-ignore="yes" id="slow">长款</span>'))+
    '<script>const slow=document.getElementById("slow");slow.addEventListener("click",()=>{'+
    'const root=document.querySelector(".skuPanel");'+
    (busy?'root.insertAdjacentHTML("beforeend",\'<span class="loading">加载中</span>\');':'')+
    'setTimeout(()=>{root.querySelector(".loading")?.remove();'+
    'root.querySelector(".selected").classList.remove("selected");slow.classList.add("selected");'+
    'setTimeout(()=>root.insertAdjacentHTML("beforeend",'+JSON.stringify(packaging)+'),220);},4050);});</script>';
  const {events,hits,detail}=await run(t,markup,e=>e.stage==='sku'?0:choose(e));
  assert.deepEqual(events.map(e=>e.stage),busy?['variant','sku','variant','detail']:['variant','variant','detail']);
  assert.deepEqual(events.find(e=>e.group==='包装').previous,[{name:'型号',selected:'长款'}]);
  assert.deepEqual(hits,['长款','含插头']);
  assert.equal(detail.selected,'型号=长款 | 包装=含插头');
  assert.deepEqual(detail.sku.actions,['clicked','clicked']);
});

// Inject a render immediately after the parameter read, at the boundary
// where an old image/parameter batch must be discarded before transmission.
function onFirstParameterRead(t,page,change) {
  const evaluate=page.evaluate.bind(page);
  let done=false;
  t.mock.method(page,'evaluate',async(fn,arg)=>{
    const result=await evaluate(fn,arg);
    if (!done && arg?.paramSelector) {
      done=true;
      await change();
    }
    return result;
  });
}

test('采集参数时才出现新分组，丢弃旧参数，保留原选择且仅提交一次详情',async t=>{
  const {events,hits,detail}=await run(t,panel(modelGroup(options)),(e,p)=>{
    if (e.group==='型号') onFirstParameterRead(t,p,()=>p.locator('.skuPanel').evaluate((root,html)=>{
      root.insertAdjacentHTML('beforeend',html);
      document.querySelector('#J_AttrUL li').innerText='长度 12mm';
    },packaging));
    return choose(e);
  });
  assert.deepEqual(events.map(e=>e.stage),['variant','variant','detail']);
  assert.deepEqual(hits,['长款','含插头']);
  assert.deepEqual(detail.parameters,['长度 12mm']);
  assert.equal(detail.selected,'型号=长款 | 包装=含插头');
});

test('采集期间同名变号不继承原选择或旧参数',async t=>{
  const {events,hits,detail}=await run(t,panel(modelGroup(options)),(e,p)=>{
    if (e.stage==='variant') onFirstParameterRead(t,p,()=>p.locator('.selected').evaluate(el=>el.dataset.vid='777'));
    return choose(e);
  });
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.deepEqual(hits,['长款']);
  assert.equal(detail.selected,'');
  assert.equal(detail.sku.status,'unconfirmed');
  assert.deepEqual(detail.parameters,[]);
  assert.deepEqual(detail.images,[]);
});

test('详情已经发出后变款，不能二次提交或沿用首批证据',async t=>{
  const stages=[];
  await assert.rejects(run(t,panel(modelGroup(options)),async(e,p)=>{
    stages.push(e.stage);
    if (e.stage==='detail') await p.locator('.selected').evaluate(el=>el.dataset.vid='777');
    return choose(e);
  }),error=>error.cua==='cua_target_changed');
  assert.deepEqual(stages,['variant','detail']);
});

test('等待回读时跳到另一商品，即使选项同名同号也立即停止',async t=>{
  const stages=[];
  const markup=panel(modelGroup(options))+
    '<script>document.querySelectorAll("[data-vid]")[1].addEventListener("click",()=>{'+
    'setTimeout(()=>location.hash="different-item",180);});</script>';
  await assert.rejects(run(t,markup,e=>{stages.push(e.stage);return choose(e);},'Taobao',
    source=>source.endsWith('#different-item')?'https://item.taobao.com/item.htm?id=72':url),
  error=>error.cua==='cua_target_changed');
  assert.deepEqual(stages,['variant']);
});

test('视觉审阅过程中同名选项身份变更或被替换成交易入口，禁止点击',async t=>{
  for (const mode of ['identity','label','overlay']) {
    await assert.rejects(run(t,panel(options),async(e,page)=>{
      if (e.stage==='variant') await page.locator('[data-vid="72"]').evaluate((node,mode)=>{
        if (mode==='identity') node.dataset.vid='892';
        if (mode==='label') node.innerText='立即购买';
        if (mode==='overlay') node.insertAdjacentHTML('afterend','<button style="position:fixed;inset:0">加入购物车</button>');
      },mode);
      return choose(e);
    }),error=>error.cua==='cua_target_changed');
  }
});
