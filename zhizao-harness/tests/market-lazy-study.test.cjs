'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {study}=require('../tools/market-study.cjs');
const {watcher,inspectStatus}=require('../tools/market-wait.cjs');

const url='https://item.taobao.com/item.htm?id=71';
const picture='https://img.alicdn.com/fixture.svg';
const image='<img width="340" height="136" src="'+picture+'">';
const details='<ul id="attributes"><li>长度 12 mm</li></ul><div id="description">'+image+'</div>';
const svg='<svg xmlns="http://www.w3.org/2000/svg" width="340" height="136"><rect width="340" height="136" fill="teal"/></svg>';
let browser;
test.before(async()=>{browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});});
test.after(async()=>{await browser?.close();});

// An isolated document, intercepted images and fixed host decisions. Start
// each timer only when the already selected variant has been observed.
async function fixture(t,html,{start,delay=0,visualSKU=true,observe,handoff}={}) {
  const page=await browser.newPage({serviceWorkers:'block',viewport:{width:940,height:650}});
  t.after(()=>page.close());
  const requests=[],events=[],sleeps=[],passive=[];
  await page.route('**/*',async route=>{
    if (route.request().url()!==picture) return route.abort();
    requests.push(picture);
    if (delay) await new Promise(resolve=>setTimeout(resolve,delay));
    await route.fulfill({contentType:'image/svg+xml',body:svg});
  });
  await page.setContent('<h1>联轴器</h1><div class="skuPanel"><span class="skuItem selected" data-vid="71">短款</span>'+
    '<span class="skuItem" data-vid="72">长款</span></div><main>'+html+'</main>'+
    '<script>window.clicks=0;document.addEventListener("click",()=>window.clicks++);</script>');
  const sleep=page.waitForTimeout.bind(page);
  t.mock.method(page,'waitForTimeout',async ms=>{sleeps.push(ms);await sleep(ms);});
  async function run() {
    await study(page,{url,platform:'Taobao',visualSKU},[{title:'联轴器',url}],{
      detailWait:observe && watcher({product:true,visualWait:true,platform:'Taobao',
        waitMs:9000,observeMs:220,notify:e=>passive.push(e.stage),
        async decide(e){
          passive.push(e.stage);
          assert.equal(e.event,'observe');
          assert.deepEqual(Object.keys(e).sort(),['event','height','platform','png','stage','width']);
          return {event:'observation',state:await observe(page,e)};
        }}),
      handoff,gateMs:2200,
      async guard(){
        if (await page.locator('#verify').count()) throw Object.assign(new Error('gate'),{cua:'verification_required'});
      },
      async decide(e){
        events.push(e);
        if (e.stage==='variant' && start) await page.evaluate(start,{details,picture,image});
        return {event:'study',index:e.stage==='variant'?0:-1};
      },
    });
    assert.deepEqual(events.map(e=>e.stage),['variant','detail']);
    assert.equal(await page.evaluate(()=>window.clicks),0);
    return events[1];
  }
  return {run,events,requests,sleeps,page,passive};
}

function checkDetails(result) {
  assert.equal(result.selected,'短款');
  assert.equal(result.sku.status,'confirmed');
  assert.deepEqual(result.parameters,['长度 12 mm']);
  assert.deepEqual(result.images.map(i=>i.index),[0]);
  assert.equal(Buffer.from(result.images[0].png,'base64').subarray(1,4).toString(),'PNG');
  assert.doesNotMatch(JSON.stringify(result),/fixture\.svg/);
}

test('标题和已选款先出现且页面不可滚动，2.8 秒后挂载的参数和图片只提交一次',async t=>{
  const f=await fixture(t,'<div id="description"></div>',{start:({details})=>{
    setTimeout(()=>{document.querySelector('main').innerHTML=details;},2800);
  }});
  checkDetails(await f.run());
  assert.deepEqual(f.requests,[picture]);
});

test('滚动到详情才开始加载，图片 1.5 秒后返回，读取加载后的实际参数',async t=>{
  const f=await fixture(t,'<ul id="attributes"><li>原尺寸</li></ul><div style="height:1700px"></div>'+
    '<div id="description"><img data-src="'+picture+'" width="340" height="136"></div>',{
    delay:1500,start:()=>{
      window.addEventListener('scroll',()=>{
        const img=document.querySelector('#description img');
        img.addEventListener('load',()=>{document.querySelector('#attributes li').innerText='长度 12 mm';});
        img.src=img.dataset.src;
      },{once:true});
    },
  });
  checkDetails(await f.run());
  assert.deepEqual(f.requests,[picture]);
});

test('占位图被新节点替换，仍读取新图及实际参数',async t=>{
  const f=await fixture(t,'<ul id="attributes"><li>原尺寸</li></ul>'+
    '<div id="description"><img width="340" height="136" data-src="'+picture+'"></div>',{start:({image})=>{
      setTimeout(()=>{
        document.querySelector('#description img').remove();
        setTimeout(()=>{
          document.querySelector('#description').innerHTML=image;
          document.querySelector('#attributes li').innerText='长度 12 mm';
        },500);
      },420);
    }});
  checkDetails(await f.run());
  assert.deepEqual(f.requests,[picture]);
});

test('参数行先显示加载提示，回读后只提交实际参数',async t=>{
  const f=await fixture(t,'<ul id="attributes"><li>加载中…</li></ul>',{start:()=>{
    setTimeout(()=>{document.querySelector('#attributes li').innerText='长度 12 mm';},600);
  }});
  const result=await f.run();
  assert.deepEqual(result.parameters,['长度 12 mm']);
});

test('现成的图片和参数不附加等待，单独的参数表也直接读取',async t=>{
  for (const html of [details,'<ul id="attributes"><li>长度 12 mm</li></ul>']) {
    const f=await fixture(t,html);
    const result=await f.run();
    assert.deepEqual(result.parameters,['长度 12 mm']);
    assert.deepEqual(f.sleeps,[]);
    if (html===details) checkDetails(result);
  }
});

test('没有任何详情时有界退出，不虚构参数或图片',{timeout:10000},async t=>{
  const f=await fixture(t,'');
  const result=await f.run();
  assert.deepEqual([result.parameters,result.images],[[],[]]);
  assert.equal(f.sleeps.reduce((a,b)=>a+b,0),4000);
});

test('多个始终加载的占位图共用一个等待上限',{timeout:12000},async t=>{
  const f=await fixture(t,'<div id="description">'+('<img width="340" height="136" data-src="'+picture+'">').repeat(5)+'</div>');
  const result=await f.run();
  assert.deepEqual([result.parameters,result.images],[[],[]]);
  assert.equal(f.sleeps.reduce((a,b)=>a+b,0),6000);
  assert.deepEqual(f.requests,[]);
});

test('等待中出现验证页，立即交还原有的验证处理，不发出详情',async t=>{
  const f=await fixture(t,'<div id="description" aria-busy="true"></div>',{start:()=>{
    setTimeout(()=>document.body.insertAdjacentHTML('afterbegin','<div id="verify">安全验证</div>'),350);
  }});
  await assert.rejects(f.run(),err=>err.cua==='verification_required');
  assert.deepEqual(f.events.map(e=>e.stage),['variant']);
  assert.ok(f.sleeps.length<10);
});

test('详情等待中同名款式换号，丢弃旧证据且不重复点款',async t=>{
  const f=await fixture(t,'<div id="description"></div>',{start:({details})=>{
    setTimeout(()=>{
      document.querySelector('.selected').dataset.vid='911';
      document.querySelector('main').innerHTML=details;
    },350);
  }});
  const result=await f.run();
  assert.equal(result.selected,'');
  assert.equal(result.sku.status,'unconfirmed');
  assert.deepEqual([result.parameters,result.images],[[],[]]);
});

test('非视觉选款等待期间发生换款，中止且不提交参数',async t=>{
  const f=await fixture(t,'',{visualSKU:false,start:()=>{
    setTimeout(()=>document.querySelectorAll('.skuItem').forEach(n=>n.classList.toggle('selected')),350);
  }});
  await assert.rejects(f.run(),err=>err.cua==='cua_target_changed');
  assert.deepEqual(f.events.map(e=>e.stage),['variant']);
});

test('已选款后仍在加载参数，超过旧等待上限也在原页读完，不重复点击',async t=>{
  const f=await fixture(t,'<div id="description"><p>正在加载</p></div>',{
    observe:async()=>'loading',
    start:({details})=>setTimeout(()=>{document.querySelector('main').innerHTML=details;},7100),
  });
  checkDetails(await f.run());
  assert.deepEqual(f.passive,['waiting_product','detail_wait','detail_wait']);
  assert.equal(f.page.isClosed(),false);
});

test('同款已选，空白参数区超过 4 秒才出现时不提前提交，也不把空白页当成截图',async t=>{
  const f=await fixture(t,'<div id="attributes"></div>',{
    start:({details})=>setTimeout(()=>{document.querySelector('main').innerHTML=details;},5300),
    observe:()=>assert.fail('没有公开状态图形，不宜发起视觉判断'),
    handoff:()=>assert.fail('空白等待期间无需操作者重做检索'),
  });
  checkDetails(await f.run());
  assert.deepEqual(f.passive,['waiting_product']);
});

test('无文字的在途图片沿用同页等待预算，超过 6 秒后仍重新读取真实参数',async t=>{
  const f=await fixture(t,'<div id="description"></div>',{
    delay:7300,
    start:({image})=>{
      document.querySelector('main').innerHTML='<ul id="attributes"><li>旧 888 mm</li></ul><div id="description">'+image+'</div>';
      document.querySelector('img').addEventListener('load',()=>{document.querySelector('#attributes li').innerText='长度 12 mm'});
    },
    observe:()=>assert.fail('不能将图片内容发给页面状态判断'),
    handoff:()=>assert.fail('仍在正常等待'),
  });
  checkDetails(await f.run());
  assert.deepEqual(f.passive,['waiting_product']);
  assert.deepEqual(f.requests,[picture]);
});

const pulsing='<style>@keyframes fade{from{opacity:.55}to{opacity:1}}'+
  '.q9{display:block;width:210px;height:20px;margin:9px;animation:fade 1s infinite;background:#aaa}</style>'+
  '<div class="q9"></div><div class="q9" style="width:320px"></div>';
test('旧参数旁只有无文字脉冲占位条时，用脱敏视觉等待同款新参数',async t=>{
  const f=await fixture(t,'<section id="attributes"><li>旧 888 mm</li>'+pulsing+'</section>',{
    observe:async(page,e)=>{
      assert.equal(e.stage,'detail_wait');
      const visible=await page.evaluate(async png=>{
        const picture=new Image();
        picture.src='data:image/png;base64,'+png;
        await picture.decode();
        const canvas=document.createElement('canvas');
        canvas.width=picture.width;canvas.height=picture.height;
        const ctx=canvas.getContext('2d');
        ctx.drawImage(picture,0,0);
        const pixels=ctx.getImageData(0,0,canvas.width,canvas.height).data;
        let outlines=0,dark=0;
        for(let i=0;i<pixels.length;i+=4){
          if(pixels[i]<248)outlines++;
          if(pixels[i]<90)dark++;
        }
        return {outlines,dark};
      },e.png);
      assert.ok(visible.outlines>2000);
      assert.equal(visible.dark,0);
      await page.evaluate(html=>{document.querySelector('main').innerHTML=html;},details);
      return 'loading';
    },
    handoff:()=>assert.fail('同款参数已恢复'),
  });
  checkDetails(await f.run());
  assert.deepEqual(f.passive,['waiting_product','detail_wait']);
});

test('评论、账户、推荐中的相似动画不会延迟已有参数，也不截取它们',async t=>{
  const f=await fixture(t,'<div id="attributes"><li>长度 12 mm</li><div class="recommend">'+pulsing+
    '</div><div class="account">'+pulsing+'</div><div class="comment">'+pulsing+'</div></div>',{
    observe:()=>assert.fail('无关区域不能用于观察'),handoff:()=>assert.fail('不该触发人工'),
  });
  assert.deepEqual((await f.run()).parameters,['长度 12 mm']);
  assert.deepEqual(f.sleeps,[]);
  assert.deepEqual(f.passive,[]);
});

test('选款后参数明确失败，原页交还，恢复后继续同款且不提交错误提示',async t=>{
  let handed=0;
  const f=await fixture(t,'<ul id="attributes"><li>加载失败</li></ul>',{
    observe:async()=>'failed',handoff:async(page,reason)=>{
      assert.equal(reason,'page_interrupted');
      assert.equal(page.isClosed(),false);
      handed++;
      await page.evaluate(html=>{document.querySelector('main').innerHTML=html;},details);
    },
  });
  checkDetails(await f.run());
  assert.equal(handed,1);
  assert.deepEqual(f.passive,['waiting_product','detail_wait']);
});

for(const status of ['正在加载','加载失败']) test('参数已有正常行时仍处理后续状态行 '+status,async t=>{
  let handed=0;
  const f=await fixture(t,'<ul id="attributes"><li>长度 888 mm</li><li>'+status+'</li></ul>',{
    observe:async page=>{
      if(status==='加载失败') return 'failed';
      await page.evaluate(html=>{document.querySelector('main').innerHTML=html;},details);
      return 'loading';
    },
    handoff:async page=>{
      handed++;
      await page.evaluate(html=>{document.querySelector('main').innerHTML=html;},details);
    }
  });
  checkDetails(await f.run());
  assert.equal(handed,status==='加载失败'?1:0);
  assert.deepEqual(f.passive,['waiting_product','detail_wait']);
});

test('选款后等待视觉判断时换款，丢弃原款证据',async t=>{
  const f=await fixture(t,'<ul id="attributes"><li>加载中</li></ul>',{
    observe:async page=>{
      await page.evaluate(html=>{
        document.querySelector('.selected').dataset.vid='73';
        document.querySelector('main').innerHTML=html;
      },details);
      return 'loading';
    },
  });
  const result=await f.run();
  assert.equal(result.sku.status,'unconfirmed');
  assert.deepEqual([result.parameters,result.images],[[],[]]);
});

test('宽行边缘的实际状态文字在裁图内，旁边的私密图块和内容仍被隐藏',async t=>{
  const page=await browser.newPage({viewport:{width:1800,height:820}});
  t.after(()=>page.close());
  await page.setContent('<style>body{font:24px sans-serif}li::marker{content:"private";color:red}</style>'+
    '<ul id="attributes"><li>正在加载</li></ul><div style="width:80px;height:80px;background:red;color:red">私人内容</div>');
  let counts;
  const wait=watcher({platform:'Taobao',product:true,visualWait:true,notify:()=>{},observeMs:0,
    async decide(frame) {
      counts=await page.evaluate(async png=>{
        const img=new Image();
        img.src='data:image/png;base64,'+png;
        await img.decode();
        const c=document.createElement('canvas');
        c.width=img.width;c.height=img.height;
        const ctx=c.getContext('2d');ctx.drawImage(img,0,0);
        const d=ctx.getImageData(0,0,c.width,c.height).data;
        let ink=0,red=0;
        for(let i=0;i<d.length;i+=4){
          if(d[i]<100 && d[i+1]<100 && d[i+2]<100)ink++;
          if(d[i]>d[i+1]+80)red++;
        }
        return {ink,red};
      },frame.png);
      return {event:'observation',state:'loading'};
    }});
  assert.equal(await wait.check(page,async()=>true,await page.evaluate(inspectStatus)),'recheck');
  assert.ok(counts.ink>55);
  assert.equal(counts.red,0);
});
