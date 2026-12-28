'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {study}=require('../tools/market-study.cjs');
const {watcher}=require('../tools/market-wait.cjs');

const url='https://item.taobao.com/item.htm?id=71';
const image='https://img.alicdn.com/local-dimension.svg';
const real='<li>长度 12 mm</li>';
const old='<li>长度 888 mm</li>';
const ring='<div style="width:24px;height:24px;border-radius:50%;border:4px solid gray;'+
  'border-left-color:transparent;animation:turn .8s infinite linear"></div>';
let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});

// Inline documents only. Intercept every request and never use a saved profile.
async function read(t,html,{prepare,observe,handoff}={}) {
  const page=await browser.newPage({serviceWorkers:'block',viewport:{width:940,height:650}});
  t.after(()=>page.close());
  await page.route('**/*',async route=>{
    const src=route.request().url();
    if (![image,image+'?new'].includes(src)) return route.abort();
    const fill=src===image?'#933':'#399';
    return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="340" height="136">'+
      '<rect width="340" height="136" fill="'+fill+'"/></svg>'});
  });
  await page.setContent('<style>@keyframes turn{to{transform:rotate(360deg)}}</style>'+
    '<h1>联轴器</h1><div class="skuPanel"><span class="skuItem selected" data-vid="71">短款</span>'+
    '<span class="skuItem" data-vid="72">长款</span></div><main>'+html+'</main>'+
    '<script>window.clicks=0;document.addEventListener("click",()=>window.clicks++);</script>');
  if (prepare) await prepare(page);
  const events=[],observations=[];
  await study(page,{url,platform:'Taobao',visualSKU:true},[{title:'联轴器',url}],{
    detailWait:watcher({product:true,visualWait:true,platform:'Taobao',waitMs:2500,observeMs:0,notify:()=>{},
      async decide(e){
        observations.push(e.stage);
        assert.deepEqual(Object.keys(e).sort(),['event','height','platform','png','stage','width']);
        assert.equal(e.stage,'detail_wait');
        assert.ok(observe,'无关状态不应触发视觉判断');
        return {event:'observation',state:await observe(page)};
      }}),
    handoff:handoff || (()=>assert.fail('参数未出错，无需交接')),
    gateMs:1800,
    async guard(){assert.equal(page.isClosed(),false);},
    async decide(e){
      events.push(e);
      return {event:'study',index:e.stage==='variant'?0:-1};
    },
  });
  assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
  assert.deepEqual(observations,observe?['detail_wait']:[]);
  assert.equal(await page.evaluate(()=>window.clicks),0);
  const detail=events[1];
  assert.equal(detail.selected,'短款');
  assert.equal(detail.sku.status,'confirmed');
  assert.deepEqual(detail.parameters,['长度 12 mm']);
  return detail;
}

const recover=page=>page.locator('#attributes').evaluate((el,html)=>{el.innerHTML=html;},real);
for (const [name,signal] of [['旋转圆环',ring],['原生进度条','<progress></progress>'],['文字','<li>正在加载数据</li>']])
  test('参数预览仍显示旧尺寸时，视觉判断等待'+name,async t=>{
    await read(t,'<section class="preview"><ul id="attributes">'+old+signal+'</ul></section>',{
      async observe(page){
        await recover(page);
        return 'loading';
      },
    });
  });

test('网络连接失败与旧尺寸同时出现时，在原页交接并重新读取',async t=>{
  let count=0;
  await read(t,'<ul id="attributes">'+old+'<li>网络连接失败</li></ul>',{
    observe:async()=>'failed',
    async handoff(page,reason){
      count++;
      assert.equal(reason,'page_interrupted');
      assert.equal(page.isClosed(),false);
      await recover(page);
    },
  });
  assert.equal(count,1);
});

test('详情外的等待和评论、推荐、账户中的失败均不延迟真正的预览内容',async t=>{
  const irrelevant=['recommend','account','comment','customerReviews','review--side','foo reviewBlock','related']
    .map(name=>'<div class="'+name+'">'+ring+'<progress></progress>'+old+'<li>网络连接失败</li></div>').join('');
  const detail=await read(t,'<section class="preview"><ul id="attributes">'+real+irrelevant+
    '</ul><div id="description"><img width="340" height="136" src="'+image+'"></div></section>'+
    '<section>'+ring+'<progress></progress><p>网络连接失败</p></section>',{
    prepare:async page=>{t.mock.method(page,'waitForTimeout',()=>assert.fail('现有参数无需附加等待'));},
  });
  assert.equal(detail.images.length,1);
});

test('采图中开始刷新，丢弃已拍的旧图和旧参数，同款重采且仅提交一次',async t=>{
  const captures=[];
  const detail=await read(t,'<div class="preview"><div id="description"><img width="340" height="136" src="'+image+
    '"></div><ul id="attributes">'+old+'</ul></div>',{
    async prepare(page) {
      const capture=page.screenshot.bind(page);
      t.mock.method(page,'screenshot',async opts=>{
        const data=await capture(opts);
        if (opts.clip.width>=338 && opts.clip.width<=340 && opts.clip.height>=134 && opts.clip.height<=136) {
          captures.push(data.toString('base64'));
          if (captures.length===1) await page.locator('#attributes').evaluate(el=>el.insertAdjacentHTML('beforeend','<progress></progress>'));
        }
        return data;
      });
    },
    async observe(page) {
      await page.locator('img').evaluate(async(img,src)=>{img.src=src;await img.decode();},image+'?new');
      await recover(page);
      return 'loading';
    },
  });
  assert.equal(captures.length,2);
  assert.notEqual(captures[0],captures[1]);
  assert.deepEqual(detail.images.map(i=>i.png),[captures[1]]);
});
