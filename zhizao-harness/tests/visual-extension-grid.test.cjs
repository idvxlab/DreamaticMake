'use strict';
// Synthetic local product grids. Never open an existing browser profile.
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
require('../tools/visual-extension/surface.js');
const surface=globalThis.zhizaoSurface;
const number='8000012345678',url='https://item.jd.com/'+number+'.html';
const source=[
  ['品牌','测试样品','商品编号',' '+number+' '],['货号','876543210111','额定电流','1A'],
  ['额定功率','1 W','产品类型','1'],['扭矩','1','定位精度','1'],['额定转速','1','相数','1相'],
  ['类别','伺服电机'],['包装清单','暂无']
];
const top='<h1>桌面驱动器 默认</h1><div class="skuPanel" data-group="规格">'+
  '<span class="skuItem selected" data-sku="'+number+'">默认</span></div>';
const heading='<h2>商品详情</h2>';
const cells=(row,tags)=>row.map((x,i)=>'<'+tags[i%2]+'>'+x+'</'+tags[i%2]+'>').join('');
const matrix=(rows=source)=>'<table><tbody>'+rows.map(row=>'<tr>'+cells(row,['th','td'])+'</tr>').join('')+'</tbody></table>';
const pairs=(rows=source)=>'<div class="params">'+rows.map(row=>'<div class="row">'+
  row.map((v,i)=>i%2?'':'<div class="pair">'+cells([v,row[i+1]],['span','span'])+'</div>').join('')+'</div>').join('')+'</div>';
const html=(items=matrix(),h=heading)=>top+'<section id="description">'+h+items+'</section>'+
    '<aside>账号 13912345678</aside><button>查看全部参数 &gt;</button><button>加入购物车</button>';
const css='body{font:16px/26px sans-serif} h1,h2{font-size:20px;line-height:30px;margin:0}'+
  'section,table,.params{width:660px}table{border-spacing:0}th,td,span{padding:2px;text-align:left}'+
  'th,td,span{width:158px}.skuItem{display:inline-block;color:blue} .row,.pair{display:flex}'+
  '.pair{width:328px}.row span{display:block}aside{position:absolute;top:90px;left:820px}';
let browser;
test.before(async()=>{
  browser=await chromium.launch({headless:true,executablePath:chromium.executablePath(),proxy:{server:'http://127.0.0.1:1'}});
});
test.after(async()=>browser?.close());
async function pageFor(t,body=html(),addr=url) {
  const p=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1100,height:760}});
  t.after(()=>p.close());
  await p.route('**/*',r=>r.request().url()===addr && r.request().resourceType()==='document'
    ?r.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><style>'+css+'</style><body>'+body+
      '<script>window.clicks=0;document.addEventListener("click",()=>clicks++)</script></body>'}):r.abort());
  await p.goto(addr);
  return p;
}
const observe=p=>p.evaluate(surface,{});
const act=(p,v,action='read_section',heading='商品详情')=>p.evaluate(surface,{version:v.version,action,heading,x:0,y:0});
async function settled(p) {
  const first=await observe(p);
  if(!first.loading)return first;
  await p.waitForTimeout(390);
  return observe(p);
}
const reset=(p,body)=>p.locator('body').evaluate((n,h)=>n.innerHTML=h,body);
for(const [layout,markup,name] of [['表格',matrix(),'商品详情'],['键值对',pairs(),'规格参数']]){
  test(layout+'仅截取已选款、真实分区标题与有单位的技术原文',async t=>{
    const p=await pageFor(t,html(markup,'<h2>'+name+'</h2>'));
    assert.deepEqual(await observe(p),{loading:true});
    const v=await settled(p);
    const expected={link:url,title:'桌面驱动器 默认',selected:'默认',options:['默认'],single:'grid',
      item_number:number,sections:[{heading:name,lines:['额定电流：1A','额定功率：1 W']}]};
    assert.deepEqual(v.table,expected);
    assert.equal(v.regions.length,7);
    assert.doesNotMatch(JSON.stringify(v),/测试样品|876543|定位精度|类别|1相|货号|包装清单|139123|加入购物车/);
    const hidden=await p.locator('td,th,.pair span,aside,button').evaluateAll(ns=>ns.filter(n=>
      !['额定电流','1A','额定功率','1 W'].includes(n.innerText)).map(n=>{
        const b=n.getBoundingClientRect();return [b.left,b.top,b.right,b.bottom];}));
    for (const r of v.regions)
      assert.ok(hidden.every(([x,y,a,b])=>r.x>=a||r.y>=b||r.x+r.width<=x||r.y+r.height<=y));
    assert.equal((await act(p,v,'read_section','默认')).result,'denied');
    const again=await settled(p);
    for(const action of ['read_section','confirm_section'])
      assert.deepEqual(await act(p,again,action,name),{result:'applied',table:expected});
    assert.equal((await act(p,again,'confirm_section',name)).result,'stale');
    assert.equal(await p.evaluate(()=>clicks),0);
  });
}
test('并排的独立键值对需要各自容器，跨栏重排、第三项及跨容器借值拒绝',async t=>{
  const parts=source.slice(0,5).flatMap(row=>[row.slice(0,2),row.slice(2)]).concat(source.slice(5));
  const layout='<div style="display:grid;grid-template-columns:328px 328px">'+
    parts.map(pair=>'<div class="pair">'+cells(pair,['div','div'])+'</div>').join('')+'</div>';
  const p=await pageFor(t,html(layout));
  assert.deepEqual((await settled(p)).table?.sections[0].lines,['额定电流：1A','额定功率：1 W']);
  for (const bad of [layout.replace('328px 328px','200px 200px 200px'),
      layout.replace('>额定电流<',' style="order:1">额定电流<'),
      layout.replace('<div>1A</div></div><div class="pair">','</div><div class="pair"><div>1A</div>'),
      layout.replace('<div>1A</div>','<div style="position:relative;left:300px">1A</div>')]){
    await reset(p,html(bad));
    assert.equal((await settled(p)).table,undefined);
  }
});
test('分区滚动到可见后才能读取，右侧原款式不接收点击，查看全部参数未获授权',async t=>{
  const sticky='<style>h1,.skuPanel{position:fixed;top:8px;left:720px}.skuPanel{top:58px}'+
    '#description{margin-top:1060px}body{height:2000px}</style>';
  const p=await pageFor(t,sticky+html());
  for (let i=0;i<2;i++){
    const v=await observe(p);
    assert.equal(v.table,undefined);
    assert.equal((await act(p,v,'scroll_down')).result,'applied');
  }
  const v=await settled(p);
  assert.equal(v.table?.item_number,number);
  for (const selector of ['.skuItem','button']){
    const view=await settled(p),b=await p.locator(selector).first().boundingBox();
    const ack=await p.evaluate(surface,{version:view.version,action:'click',x:Math.floor(b.x+b.width/2),y:Math.floor(b.y+b.height/2)});
    assert.equal(ack.result,'denied');
  }
  assert.equal(await p.evaluate(()=>clicks),0);
});
test('不从非本商品、非唯一已选款、隐藏或错位单元、敏感信息、重复键或无单位占位采信',async t=>{
  const p=await pageFor(t),base=html();
  const invalid=[
    base.replace(' '+number+' ',' 8000012345679 '),base.replace(' '+number+' ',' '+number+'0 '),
    base.replace('商品编号','商品型号'),base.replace('货号','商品编号'),base.replace('商品编号','手机'),
    base.replace('额定功率','额定电流'),base.replace('>1A<','>1<').replace('>1 W<','>1<'),
    base.replace('>1A<','>1W<').replace('>1 W<','>1A<'),base.replace('>1A<','>1A 另款 2A<'),
    base.replace('货号','价格'),base.replace('货号','收货地址'),base.replace('测试样品','加入购物车'),
    base.replace('data-sku="'+number+'"','data-sku="123"'),base.replace('skuItem selected','skuItem'),
    base.replace('默认</h1>','其他</h1>'),base.replace('</span>','</span><span hidden class="skuItem">其他</span>'),
    base.replace('商品详情','相关推荐'),base.replace('<section','<section class="recommendList"'),
    base.replace('<section','<section hidden'),base.replace('<tr>','<tr hidden>'),base.replace('<th>','<th aria-hidden="true">'),
    base.replace('<td>','<td colspan="2">'),base.replace('<th>','<th rowspan="2">'),
    base.replace('<td>1A','<td style="position:relative;top:16px">1A'),
    base.replace('<td>1A','<td style="visibility:hidden">1A'),
    base.replace('<td>1A','<td style="color:transparent">1A'),
    base.replace('<td> '+number,'<td style="opacity:0"> '+number),
    base.replace('<td> '+number,'<td style="font-size:0"> '+number),
    base.replace('<td>1A</td>','<td><a href="/">1A</a></td>'),
    base.replace('<td>1A</td>','<td>1A<span hidden>3A</span></td>'),
    base.replace('<td>1A</td>','<td>1A</td><td>2A</td>'),
    base.replace('<td>1A</td>',''),base.replace('>1A<','>1A：2A<'),
    html(matrix()+matrix()),html(heading+matrix()),base.replace('</section>','</section><section id="product-params">'+heading+matrix()+'</section>'),
    html(pairs().replace('>1A<',' style="order:-1">1A<')),
    html(pairs().replace('>1A<',' style="position:relative;left:-170px">1A<')),
    html(pairs().replace('>1A<',' style="position:relative;top:20px">1A<')),
    html(pairs().replace('>货号<',' hidden>货号<')),
    html(pairs().replace('<div class="pair">','<div class="pair" onclick="void 0">'))
  ];
  for (const [i,body] of invalid.entries()){
    await reset(p,body);
    const v=await settled(p);
    assert.equal(v.table,undefined,'例 '+i);
    assert.doesNotMatch(JSON.stringify(v),/额定功率|测试样品|876543|800001234567/);
  }
  for(const u of [url+'?abc=1','https://item.jd.com/product/1111222233334444555566.html'])
    assert.equal((await settled(await pageFor(t,base,u))).table,undefined);
});
test('编号、货号、同文节点及款式变化均撤销已读授权，遮挡编号也不能确认',async t=>{
  const p=await pageFor(t);
  for(const mutate of [
    ()=>{const td=document.querySelectorAll('td')[1];td.replaceWith(td.cloneNode(true));},
    ()=>{const td=document.querySelectorAll('td')[3];td.replaceWith(td.cloneNode(true));},
    ()=>{const n=document.querySelectorAll('td')[3].firstChild;n.replaceWith(n.cloneNode());},
    ()=>{document.querySelectorAll('td')[2].innerText='987654321123';},
    ()=>{document.querySelectorAll('td')[3].innerText='2A';},
    ()=>{document.querySelector('.skuItem').classList.remove('selected');},
    ()=>{const b=document.querySelectorAll('td')[1].getBoundingClientRect();
      const el=document.createElement('div');el.style.cssText='position:absolute;pointer-events:none;background:white;'+
        'left:'+b.left+'px;top:'+b.top+'px;width:'+b.width+'px;height:'+b.height+'px';document.body.append(el);}
  ]){
    await p.goto(url);
    const v=await settled(p);
    assert.equal((await act(p,v)).result,'applied');
    await p.evaluate(mutate);
    assert.equal((await act(p,v,'confirm_section')).result,'stale');
  }
});
test('首次确认后的本机复核绑定原节点，确认 version 作废，相同文字克隆也不能继续',async t=>{
  const p=await pageFor(t);
  for (const replace of [false,true]){
    await p.goto(url);
    const v=await settled(p);
    assert.equal((await act(p,v)).result,'applied');
    const receipt=await p.evaluate(surface,{version:v.version,action:'confirm_section',
      heading:'商品详情',verifyGrid:true,x:0,y:0});
    assert.equal(receipt.result,'applied');
    assert.ok(receipt.recheckVersion && receipt.recheckVersion!==v.version);
    assert.equal((await act(p,v,'confirm_section')).result,'stale');
    if (replace) await p.evaluate(()=>{
      const n=document.querySelectorAll('td')[1];n.replaceWith(n.cloneNode(true));
    });
    assert.deepEqual(await observe(p),{loading:true});
    const again=await settled(p);
    assert.deepEqual(again.table,v.table);
    assert.equal(again.version===receipt.recheckVersion,!replace);
  }
});
test('商品列表见证只认另一件可见可点的不同数字商品，已摘录路径的别名不得再导航',async t=>{
  const listing='https://search.jd.com/Search?keyword=servo',alternate='https://item.jd.com/92223344.html';
  const anchor=(url,text,attr='')=>'<a '+attr+' href="'+url+'"><h3>'+text+'</h3></a>';
  const first=anchor(url+'?tracking=old','测试驱动甲');
  const p=await pageFor(t,first,listing);
  const visits=[];
  await p.route('https://item.jd.com/**',r=>{
    visits.push(r.request().url());
    return r.fulfill({status:204,body:''});
  });
  async function click(also,extra={},target=first) {
    await reset(p,target+also);
    const v=await observe(p);
    assert.doesNotMatch(JSON.stringify(v),/otherProducts|item\.jd|92223344|8000012345678/);
    const b=v.regions[0];
    return p.evaluate(surface,{version:v.version,action:'click',x:b.x+2,y:b.y+2,...extra});
  }
  const cases=[
    ['',{},false],[anchor(url+'?track=2','相同编号'),{},false],
    [anchor('https://item.jd.com/0'+number+'.html','同编号别名'),{},false],
    [anchor('https://item.jd.com/092223344.html','非规范编号'),{},false],
    [anchor('https://item.jd.com/0.html','零编号'),{},false],
    [anchor(alternate,'其余','hidden'),{},false],[anchor(alternate,'其他','aria-disabled="true"'),{},false],
    [anchor('https://item.jd.com/product/1111222233334444555566.html','别名'),{},false],
    [anchor(alternate,'其他'),{unavailable:['/92223344.html']},false],
    [anchor(alternate,'其他'),{priorGrid:'/92223344.html'},false],
    [anchor(alternate,'其他'),{priorGrid:'/00092223344.html'},false],
    [anchor(alternate,'其他'),{unavailable:['/00092223344.html']},false],
    [anchor(alternate+'?tracking=alt','测试驱动乙'),{},true]
  ];
  for(const [other,options,offer] of cases){
    const wait=p.waitForResponse(url);
    const ack=await click(other,options);
    await wait;
    assert.deepEqual(ack,{result:'applied',effect:{kind:'product',url,...offer&&{otherProducts:true}}});
  }
  assert.deepEqual(await click(anchor(alternate,'其他'),{priorGrid:'/'+number+'.html'}),{result:'denied'});
  const alias='https://item.jd.com/000'+number+'.html';
  assert.deepEqual(await click('',{priorGrid:'/'+number+'.html'},anchor(alias,'旧编号')),{result:'denied'});
  assert.deepEqual(await click('',{priorGrid:'/00'+number+'.html'}),{result:'denied'});
  const long='https://item.jd.com/99999999999999999998.html';
  const other='https://item.jd.com/99999999999999999999.html';
  const wait=p.waitForResponse(long);
  assert.deepEqual(await click(anchor(other,'不同末位'),{},anchor(long,'二十位编号')),
    {result:'applied',effect:{kind:'product',url:long,otherProducts:true}});
  await wait;
  assert.equal(visits.length,cases.length+1);
});
