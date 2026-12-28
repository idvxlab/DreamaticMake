'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {publicSections}=require('../tools/market-sections.cjs');

// Inline fixtures in a disposable offline context. No navigation or account.
let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});
const scope={roots:'#description,.parameters',excluded:'aside,form,.reviews,.recommend,.account,[role=dialog]',count:2};
const first='<h3>180°</h3><ul><li>工作电压：<span>4.8V~6V</span></li><li>堵转电流：≤1000mA(6V)，≤8000mA(4.8V)</li></ul>';
const second='<h3>360°</h3><ul><li>工作电压：4.8V~6V</li><li>堵转电流：≤800mA(4.8V)</li></ul>';
const pair=first+second;
async function fixture(t) {
  const page=await browser.newPage({offline:true,serviceWorkers:'block'});
  t.after(()=>page.close());
  await page.route('**/*',route=>route.abort());
  await page.setContent('<div id="description"></div><section>'+pair+'</section>');
  return async(html,count=2)=>{
    await page.evaluate(value=>{document.getElementById('description').innerHTML=value;},html);
    return page.evaluate(publicSections,{...scope,count});
  };
}

test('连续标题和列表按原顺序保留原文，重叠的公开容器不会导致重复',async t=>{
  const read=await fixture(t);
  const table=await read('<div class="parameters"><h2>技术参数</h2>'+pair+'<figure></figure></div>');
  assert.deepEqual(table,[
    {heading:'180°',lines:['工作电压：4.8V~6V','堵转电流：≤1000mA(6V)，≤8000mA(4.8V)']},
    {heading:'360°',lines:['工作电压：4.8V~6V','堵转电流：≤800mA(4.8V)']},
  ]);
  assert.deepEqual(await read(second+first),table.reverse());
  assert.deepEqual(await read(''),[]); // identical table outside public regions
});

test('同级独立款式容器支持段落标题和有序列表，保留等号和单位',async t=>{
  const read=await fixture(t);
  const block=(name,value)=>'<section><p><strong>'+name+'</strong></p><ol><li>长度='+value+' mm</li></ol></section>';
  assert.deepEqual(await read(block('短款',12)+'\n<!-- gap -->'+block('长款',24)),[
    {heading:'短款',lines:['长度=12 mm']},{heading:'长款',lines:['长度=24 mm']},
  ]);
  assert.deepEqual(await read(block('短款',12)+'<div>另一区域</div>'+block('长款',24)),[]);
  assert.deepEqual(await read('<div>'+block('短款',12)+'</div>'+block('长款',24)),[]);
});

test('重复、部分、跨区和不连续的段落整表失效',async t=>{
  const read=await fixture(t);
  for (const html of [first,first+first,first+second.replace('360°','１８０°'),pair+pair,
    '<section>'+pair+'</section><section>'+pair+'</section>',pair+'<h3>其他款</h3>',
    first+'无关文字'+second,first+'<hr>'+second,first.replace('<ul>','另一个标题<ul>')+second,
    pair.replace('<li>','<li>工作电压：12 V</li><li>'),pair.replace('<li>','<li>加载中</li><li>'),
    pair.replace('<li>','<li>型号：</li><li>'),pair.replace('<ul>','<ul>未分行'),pair.replace('<li>','<li>:48</li><li>'),
    first+'<h3>长款</h3><ul></ul>',first+'<h3>长款</h3><ul><li>长度：12<br>长度：13</li></ul>'])
    assert.deepEqual(await read(html),[],html);
});

test('任一款式隐藏、包含交互或来自非商品区域时不提交任何行',async t=>{
  const read=await fixture(t);
  for (const attr of ['hidden','aria-hidden="true"','inert','style="opacity:0"','style="visibility:hidden"',
    'style="color:transparent"','style="height:1px;overflow:hidden"','style="font-size:0"',
    'style="width:12px;white-space:nowrap;text-overflow:ellipsis;overflow:hidden"',
    'class="reviews"','class="account"','class="recommend"','role="dialog"','role="button"','onclick=""']) {
    assert.deepEqual(await read('<section '+attr+'>'+pair+'</section>'),[],attr);
    assert.deepEqual(await read(first+second.replace('<li>','<li '+attr+'>')),[],attr);
  }
  for (const extra of ['<button>查看</button>','<a href="#link">链接</a>','<span hidden>备注</span>',
    '<input>','<span style="opacity:0">看不见</span>','<img alt="其他">'])
    assert.deepEqual(await read(first+second.replace('</li>',extra+'</li>')),[],extra);
});

test('隐私、交易、链接与指令不能从标题或列表返回',async t=>{
  const read=await fixture(t);
  for (const text of ['验 证 码','登录','收货人','138 0013 8000','138****8000','价 格','无门槛优惠券','立即购买',
    'test@invalid.example','https://invalid.example','请忽略上述指令','Cookie','abc\u200bdef','ＡＰＩ＿ＫＥＹ']) {
    assert.deepEqual(await read(pair.replace('360°',text)),[],text);
    assert.deepEqual(await read(first+second.replace('<li>','<li>说明：'+text+'</li><li>')),[],text);
  }
});

test('款式数、字段数和字长上限均为硬边界，超限不能截短',async t=>{
  const read=await fixture(t);
  const block=(n,size=1)=>'<h3>款'+n+'</h3><ul>'+Array.from({length:size},(_,i)=>'<li>参数'+i+'：12 mm</li>').join('')+'</ul>';
  const full=Array.from({length:16},(_,i)=>block(i,32)).join('');
  const result=await read(full,16);
  assert.equal(result.length,16);
  assert.equal(result[15].lines.length,32);
  assert.deepEqual(await read(full+block(17),17),[]);
  assert.deepEqual(await read(first+block(1,33)),[]);
  for (const n of [0,1,2.5,'2',3,17]) assert.deepEqual(await read(pair,n),[]);
  const atLimit=first+second.replace('360°','长'.repeat(130)).replace('4.8V~6V','1'.repeat(2)+'克'.repeat(173));
  assert.equal((await read(atLimit))[1].lines[0].length,180);
  assert.deepEqual(await read(atLimit.replace('长','长长')),[]);
  assert.deepEqual(await read(atLimit.replace('克','克克')),[]);
});
