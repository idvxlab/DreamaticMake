'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const html=fs.readFileSync(path.resolve(__dirname,'../tools/m1-workbench.html'),'utf8');
const script=html.match(/<script nonce="[^"]+">([\s\S]+?)<\/script>/)[1];
function section(start,end) {
  const a=script.indexOf(start),b=script.indexOf(end,a);
  assert.ok(a!==-1 && b>a);
  return script.slice(a,b);
}
test('空载核验到期只移除选款提示，原始观察和两端脉宽仍可编辑',async t=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
  t.after(()=>browser.close());
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:375,height:760}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const origin='http://127.0.0.1:18023';
  const book={project:'fixture',revision:2,tests:[{id:'unloaded',criterion:'仅演示界面，无实物',parts:['axis','board']}]};
  const styles=html.match(/<style[^>]*>([\s\S]+?)<\/style>/)[1];
  await page.route('**/*',route=>{
    const url=route.request().url();
    if(url===origin+'/?project=fixture')return route.fulfill({contentType:'text/html; charset=utf-8',
      body:'<!doctype html><style>'+styles+'</style><main id="ledger"></main>'});
    if(url===origin+'/workshop.json')return route.fulfill({json:book});
    return route.abort();
  });
  await page.clock.install({time:new Date('2026-01-01T09:00:00Z')});
  await page.goto(origin+'/?project=fixture');
  await page.addScriptTag({content:section("'use strict';",'async function api(')+
    section('function weighingParts(','function driveReview(')+section('function trialSnapshot(','function trialPurchaseCheck(')+
    'function fileURL(){return "/workshop.json";}'});
  await page.evaluate(()=>{
    selected=2;
    const id='a'.repeat(32),version='b'.repeat(64),expires_at=new Date(Date.now()+60000).toISOString();
    state={project:'fixture',revision:2,history:[{revision:2,sha256:'c'.repeat(64)}],
      trial:{available:true,revision:2,base:1},servo_channels:[{pin:15,part:'axis',controller:'board',
        limits_us:[1200,1800],axis:[0,0,1],moving:['horn'],range_deg:[-30,30]}],
      purchase:{revision:2,id,items:[{part:'axis',visual_review:{status:'candidate',retained:true,version,expires_at,
        observed_at:new Date().toISOString(),variant:'演示款 <b>只读</b>',review:{status:'blocked'}}}]},
      purchase_check:{project:'fixture',revision:2,version,sheet:id,scope:'release',candidate:'',summary:'1 项',expires_at,
        servo_rechecks:[{line:1,part:'axis',pin:15,version,text:'模拟核对，可能摆动不足。'}]}};
    trialLedger(document.getElementById('ledger'),2);
  });
  await page.locator('summary').click();
  const notice=page.locator('.servo-advice'), selection=page.locator('.servo-map select');
  await notice.waitFor({timeout:6000});
  assert.match(await notice.innerText(),/可能摆动不足/);
  assert.equal(await notice.locator('b').count(),0);
  assert.equal(await selection.inputValue(),'');
  assert.equal(await page.locator('.pulse-pair input').count(),0);
  await selection.selectOption('15');
  const a=page.locator('[name="first_us"]'),b=page.locator('[name="second_us"]');
  assert.equal(await a.inputValue(),'');
  assert.equal(await b.inputValue(),'');
  await a.fill('1720');await b.fill('1260');
  await page.locator('textarea').fill('测试占位，不提交');
  assert.ok(await page.locator('.servo-map').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  await page.clock.fastForward(61000);
  assert.equal(await notice.count(),0);
  assert.equal(await a.inputValue(),'1720');assert.equal(await b.inputValue(),'1260');
  assert.equal(await page.locator('textarea').inputValue(),'测试占位，不提交');
  await selection.selectOption('');
  assert.equal(await page.locator('.pulse-pair input').count(),0);
  assert.deepEqual(errors,[]);
});
