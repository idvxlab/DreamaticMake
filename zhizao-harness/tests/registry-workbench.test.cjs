const test = require('node:test');
const assert = require('node:assert/strict');
const { once } = require('node:events');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { createWorkbench } = require('../tools/m1-workbench.cjs');
const { chromium } = require(require.resolve('playwright', {
  paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')]
}));

test('本地工作台呈现 21 项离线回执、方法范围和实际采纳的候选零件', async t => {
  const evidence=JSON.parse((await fs.readFile(path.resolve(__dirname, '../evaluations/registry-after.json'),'utf8')).replace(/^\uFEFF/,''));
  const tools=Object.entries(evidence.summaries).flatMap(([name,items])=>items.map((summary,i)=>({
    name, summary, status:evidence.operations[name][i], origin:name==='market_search'?'batch':'agent',
    error:'EXCEPTION_SECRET', reason:'RAW_INTERNAL_STATUS', code:'PRIVATE_PROGRAM'
  })));
  assert.equal(new Set(tools.map(t=>t.name)).size,21);
  const team={status:'complete',tasks:[{},{}],metrics:{calls:2,cad_calls:1},results:{
    make:{role:'零件设计',output:{summary:'独立试件'},artifact:{part_id:'cap',reference:'team:demo',measurement:{size:[11,7,3]}}},
    review:{role:'装配复核',output:{summary:'仍需试装'}}
  }};
  const research={tools,team,evidence_scope:'draft',adopted_team_parts:{cap:{reference:'team:demo'}},methods:[
    {title:'装配规划',source:'agent',sources:{automatic:'需求命中「装配」'},status:'failed',
      observation:'定位有一项失败，装入路径待核对。',result:'有未通过项'}
  ]};
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'zhizao-registry-'));
  const server=await createWorkbench({root,invoke:async()=>({revision:0,status:'answer',research})});
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(async()=>{
    await new Promise(done=>server.close(done));
    assert.equal(path.dirname(root),os.tmpdir());
    await fs.rm(root,{recursive:true,force:true});
  });
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage(), errors=[];
  page.setDefaultTimeout(5000);
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort());
  await page.goto(origin);
  await page.getByText('已答复',{exact:true}).waitFor();
  await page.locator('[data-tab=resources]').click();
  const panel=page.locator('#results');
  const text=await panel.innerText();
  for(const t of tools){
    assert.ok(text.includes(t.summary.detail),t.name+' missing detail');
    assert.ok(text.includes(t.summary.boundary),t.name+' missing boundary');
  }
  for(const word of ['系统按清单检索','模型主动调用','已检查草稿','有未通过项','自动匹配且模型主动加载','尺寸待核对']){
    assert.ok(text.includes(word),word);
  }
  assert.doesNotMatch(text,/EXCEPTION_SECRET|PRIVATE_PROGRAM|RAW_INTERNAL_STATUS/);
  await page.locator('[data-tab=reviews]').click();
  const reviewed=await panel.innerText();
  for(const word of ['单件试算 1 次','已用于总装','11 × 7 × 3 mm','复核建议'])assert.ok(reviewed.includes(word),reviewed);
  assert.deepEqual(errors,[]);
});
