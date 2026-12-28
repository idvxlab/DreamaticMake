'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {study}=require('../tools/market-study.cjs');
const {watcher}=require('../tools/market-wait.cjs');

const url='https://item.taobao.com/item.htm?id=960';
let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});

async function run(t,mode) {
  const page=await browser.newPage({serviceWorkers:'block',viewport:{width:960,height:660}});
  t.after(()=>page.close());
  await page.route('**/*',r=>r.abort());
  await page.setContent('<h1>转轴</h1><div class="skuPanel"><span class="skuItem selected" data-vid="31">短款</span>'+
    '<span class="skuItem" data-vid="32">长款</span></div><ul id="attributes"><li>短款 长度 12 mm</li></ul>');
  await page.evaluate(mode=>{
    window.hits=[];
    if(mode==='static')document.querySelector('#attributes li').textContent='材质 铝合金';
    document.addEventListener('click',e=>{
      if(!e.isTrusted)return;
      const option=e.target.closest('.skuItem');
      window.hits.push(option?.innerText);
      if(!option)return;
      for(const el of option.parentElement.children)el.classList.toggle('selected',el===option);
      if(mode==='delayed')setTimeout(()=>{document.querySelector('#attributes li').textContent='长款 长度 28 mm';},2350);
      if(mode==='verify')setTimeout(()=>{document.body.insertAdjacentHTML('afterbegin','<div id="verify">安全验证</div>');},2150);
    });
  },mode);
  const events=[];
  const start=Date.now();
  const read=()=>study(page,{url,platform:'Taobao',visualSKU:true},[{title:'转轴',url}],{
    detailWait:watcher({platform:'Taobao',product:true,visualWait:true,waitMs:7000,observeMs:500,
      notify:()=>{},decide:()=>assert.fail('未出现公开加载信号，不应截图')}),
    guard:async()=>{if(await page.locator('#verify').count())throw Object.assign(Error('verify'),{cua:'verification_required'});},
    decide:async e=>{events.push(e);return {event:'study',index:e.stage==='variant'?1:-1};},
  });
  if(mode==='verify'){
    await assert.rejects(read(),err=>err.cua==='verification_required');
    assert.deepEqual(events.map(e=>e.stage),['variant']);
  }else{
    await read();
    assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
    const detail=events[1];
    assert.equal(detail.selected,'长款');
    if(mode==='delayed')assert.deepEqual(detail.parameters,['长款 长度 28 mm']);
    if(mode==='static'){
      assert.ok(Date.now()-start<8000);
      assert.deepEqual(detail.parameters,['材质 铝合金']);
    }
  }
  assert.deepEqual(await page.evaluate(()=>window.hits),['长款']);
}

test('高亮先变、参数表无加载提示，等同一款的新尺寸再提交',async t=>run(t,'delayed'));
test('无提示刷新期间进入验证页，原样交还且不提交旧款数据',async t=>run(t,'verify'));
test('各款共享说明表时有界返回，不把原文改成所选款',async t=>run(t,'static'));
