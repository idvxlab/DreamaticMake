// Opt-in live model check. Browser content is local, outbound browser traffic
// is denied, and no user profile, application state or real marketplace is used.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const {inspectStatus,watcher}=require('../../tools/market-wait.cjs');
const root=path.resolve(__dirname,'../..');
const python=process.env.ZHIZAO_PYTHON ||
  path.join(process.env.LOCALAPPDATA || '', 'ZhizaoHarness/preflight/cad-env/Scripts/python.exe');
const backend=String.raw`
import json,sys
from zhizao import codex_backend,m2_cua
assert codex_backend.quota_floor()>=40
assert codex_backend.configured_model()=="gpt-6.3-astra"
assert codex_backend.REASONING_EFFORT=="high"
for raw in sys.stdin:
    f=json.loads(raw)
    state,metrics=m2_cua.observe(f["stage"],f["png"],f["width"],f["height"])
    print(json.dumps(dict(state=state,metrics=metrics)),flush=True)
`;

async function main(){
  assert.ok(process.argv.includes('--vision'),'This opt-in test requires --vision (three live vision calls)');
  const output=process.argv.includes('--save')?path.join(root,'.runs/cua-loading-1221'):null;
  if (output) fs.mkdirSync(output,{recursive:true});
  const started=Date.now();
  const browser=await chromium.launch({channel:'chrome',headless:true,
    proxy:{server:'http://127.0.0.1:1'},args:['--disable-sync','--disable-background-networking','--disable-extensions']});
  const worker=spawn(python,['-B','-X','utf8','-u','-c',backend],{
    cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit'],env:{...process.env,
      ZHIZAO_CODEX_MODEL:'gpt-6.3-astra',ZHIZAO_QUOTA_MIN:String(Math.max(40,Math.min(100,Number(process.env.ZHIZAO_QUOTA_MIN)||0)))}
  });
  const finished=once(worker,'close');
  const lines=createInterface({input:worker.stdout,crlfDelay:Infinity})[Symbol.asyncIterator]();
  const results=[];
  let network=0;
  try {
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1280,height:720}});
    await ctx.route('**/*',route=>{network++;return route.abort();});
    const page=await ctx.newPage();
    for (const [product,html,expected,branch] of [
      [false,'<p>正在加载...</p><div class="skeleton"></div><div class="skeleton"></div>','loading','recheck'],
      [true,'<style>@keyframes r{to{transform:rotate(360deg)}}</style>'+
        '<div style="margin:auto;width:44px;height:44px;border-radius:50%;border:6px solid #ced7e0;'+
        'border-right-color:#1649a1;animation:r 1s linear infinite"></div>','loading','recheck'],
      [true,'<p>页面加载失败</p><button>重新加载</button>','failed','handoff']
    ]) {
      await page.setContent('<!doctype html><meta charset="utf-8"><style>'+
        'body{text-align:center;font:20px sans-serif}main{margin:180px auto}button{font:inherit}'+
        '.skeleton{background:#ddd;width:430px;height:28px;margin:12px auto}</style>'+
        '<header>测试账号信息</header><form><input value="fixture-only"></form><main>'+html+'</main>');
      const progress=[];
      let reply;
      const waiting=watcher({platform:'Taobao',product,visualWait:true,notify:e=>progress.push(e.stage),
        async decide(frame) {
          assert.equal(frame.event,'observe');
          assert.equal(frame.stage,product?'detail_wait':'list_wait');
          assert.equal(reply,undefined);
          if (output) fs.writeFileSync(path.join(output,'observe-'+frame.stage+'-'+expected+'.png'),Buffer.from(frame.png,'base64'));
          worker.stdin.write(JSON.stringify(frame)+'\n');
          const line=await lines.next();
          assert.ok(!line.done,'Vision backend ended before returning a state');
          reply=JSON.parse(line.value);
          return {event:'observation',state:reply.state};
        }});
      await page.waitForTimeout(3700);
      const signals=await page.evaluate(inspectStatus);
      const action=await waiting.check(page,async()=>!page.isClosed() && page.url()==='about:blank',signals);
      assert.ok(reply,'No production observation was issued');
      const result={stage:product?'detail_wait':'list_wait',expected,observed:reply.state,action,progress,...reply.metrics};
      results.push(result);
      console.log(JSON.stringify(result));
      assert.equal(result.model,'gpt-6.3-astra');
      assert.equal(result.effort,'high');
      assert.equal(result.backend,'app-server');
      assert.equal(result.observed,expected);
      assert.equal(result.action,branch);
      assert.equal(page.isClosed(),false);
    }
    assert.equal(network,0);
  } finally {
    worker.stdin.end();
    await browser.close();
    const [code]=await finished;
    console.log(JSON.stringify({calls:results.length,browserRequests:network,elapsed_s:(Date.now()-started)/1000,
      model_s:results.reduce((s,x)=>s+x.seconds,0),usage:results.reduce((sum,x)=>{
        for(const [name,count] of Object.entries(x.usage||{})) sum[name]=(sum[name]||0)+count;
        return sum;
      },{})}));
    assert.equal(code,0);
  }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
