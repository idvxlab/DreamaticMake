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
    if f["stage"] in ("variant","sku"):
        from zhizao import m2_study_vision
        if "--late-visual" in sys.argv:
            need=dict(name="连接块",query="蓝色连接块 含插头",detail="按色卡只选蓝色，包装必须含插头。",
                      quantity="1",specs=[dict(basis="user",value=x) for x in ("蓝色","含插头")])
        else:
            need=dict(name="连接块",query="连接块",detail="只考虑宽型，窄型不符合要求",quantity="1",specs=[dict(basis="user",value="宽型")])
        state,metrics=m2_study_vision.decide(need,f)
    else:
        state,metrics=m2_cua.observe(f["stage"],f["png"],f["width"],f["height"])
    print(json.dumps(dict(state=state,metrics=metrics)),flush=True)
`;

// Switch the two colours without changing either label or the requested part.
// The required colour exists only in the safe option crop, never in the text.
async function lateGroup(page,study,url,classify,swapped) {
    const desired=swapped?'甲款':'乙款';
    const chip=(id,name,blue)=>'<span class="skuItem" data-vid="'+id+'">'+
      '<b style="display:inline-block;width:88px;height:58px;background-color:'+(blue?'#084bdb':'#ed2020')+'"></b> '+name+'</span>';
    await page.setContent('<meta charset="utf-8"><style>body{font:22px sans-serif}span{padding:8px;display:inline-block;margin:8px} .selected{outline:solid teal 2px}</style>'+
      '<h1>连接块</h1><div class="skuPanel"><div data-group="型号" role="radiogroup">'+chip(71,'甲款',swapped)+
      chip(72,'乙款',!swapped)+'</div></div>'+
      '<main><ul id="attributes"><li>旧参数 888 mm</li></ul></main>'+
      '<button>加入购物车</button><button>立即购买</button>'+
      '<script>window.hits=[];document.addEventListener("click",e=>{'+
      'const option=e.target.closest("[data-vid]")||e.target;window.hits.push([option.innerText.trim(),e.isTrusted]);if(!e.isTrusted||!option.dataset.vid)return;'+
      'for (const v of option.parentElement.children)v.classList.toggle("selected",v===option);'+
      'if (option.dataset.vid==="81")document.querySelector("#attributes li").textContent="已选组合 长度 12 mm";});</script>');
    const timeline=[];
    let detail;
    await study(page,{platform:'Taobao',url,visualSKU:true},[{url,title:'连接块'}],{
      gateMs:5000,async guard(){assert(!page.isClosed())},
      async handoff(){throw Error('unexpected handoff')},
      async decide(e){
        if (e.stage==='detail') {
          assert(!detail);detail=e;timeline.push(e.stage);
          return {event:'study',index:-1};
        }
        assert.equal(e.stage,'variant');assert.equal(e.images.length,2);
        const proposal=classify(e);
        if(e.group==='型号'){
          await page.waitForTimeout(500);
          await page.locator('.skuPanel').evaluate(el=>el.insertAdjacentHTML('beforeend',
            '<div data-group="包装" role="radiogroup"><span role="option" data-vid="81">含插头</span><span role="option" class="selected" data-vid="82">散装</span></div>'));
          timeline.push('new group mounted');
        }else assert.deepEqual(e.previous,[{name:'型号',selected:desired}]);
        const result=await proposal;
        assert(result.index>=0,'model declined '+e.group);
        timeline.push(e.group+':'+result.index);
        return {event:'study',index:result.index};
      }
    });
    const hits=await page.evaluate(()=>window.hits);
    console.log(JSON.stringify({timeline,hits,open:!page.isClosed(),selected:detail?.selected,parameters:detail?.parameters}));
    assert.deepEqual(hits,[[desired,true],['含插头',true]]);
    assert.equal(detail.selected,'型号='+desired+' | 包装=含插头');
    assert.deepEqual(detail.parameters,['已选组合 长度 12 mm']);
    assert.deepEqual(detail.sku.actions,['clicked','clicked']);
}

async function main(){
  assert.ok(process.argv.includes('--vision'),'This opt-in test requires --vision (live visual selection and status decisions)');
  const output=process.argv.includes('--save')?path.join(root,'.runs/coordination-1221'):null;
  if (output) fs.mkdirSync(output,{recursive:true});
  const started=Date.now();
  const browser=await chromium.launch({channel:'chrome',headless:true,
    proxy:{server:'http://127.0.0.1:1'},args:['--disable-sync','--disable-background-networking','--disable-extensions']});
  const late=process.argv.includes('--late-visual');
  const worker=spawn(python,['-B','-X','utf8','-u','-c',backend,...(late?['--late-visual']:[])],{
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

    const {study}=require('../../tools/market-study.cjs');
    const url='https://item.taobao.com/item.htm?id=71';
    const classify=async frame=>{
      worker.stdin.write(JSON.stringify(frame)+'\n');
      const line=await lines.next();assert(!line.done);
      const result=JSON.parse(line.value);
      results.push({stage:frame.stage,metrics:result.metrics});
      return result.state;
    };
    if (late) {
      for (const swapped of [false,true]) await lateGroup(page,study,url,classify,swapped);
      assert.equal(network,0);
      return;
    }
    const delayed=process.argv.includes('--late-highlight');
    for (const scenario of ['loading','failed']) {
      const text=scenario==='loading'?'正在加载':delayed?'页面加载失败':'规格加载失败';
      await page.setContent('<meta charset="utf-8"><style>body{font:23px sans-serif}span{padding:4px;display:inline-block} .selected{outline:solid teal 2px}</style>'+
        '<h1>连接块</h1><div class="skuPanel"><span class="skuItem selected" data-vid="71">窄型</span>'+
        '<span class="skuItem" data-vid="72">宽型</span></div>'+
        '<main><ul id="attributes"><li>旧参数 888 mm</li></ul></main>'+
        '<script>window.clicks=0;document.addEventListener("click",e=>{'+
        'window.clicks++;if(!e.isTrusted||e.target.dataset.vid!=="72")return;'+
        (delayed?'':'document.querySelectorAll(".skuItem").forEach(n=>n.classList.toggle("selected"));')+
        'const el=document.createElement("span");el.className="loading";el.textContent='+JSON.stringify(text)+';'+
        (delayed?'document.body':'document.querySelector(".skuPanel")')+'.appendChild(el);});</script>');
      let detail,handed=0;
      const timeline=[],start=Date.now();
      const recover=async()=>page.evaluate(delayed=>{
        if(delayed) document.querySelectorAll(".skuItem").forEach(n=>n.classList.toggle("selected"));
        document.querySelector('.loading').remove();
        document.querySelector('#attributes li').textContent='宽型长度 12 mm';
      },delayed);
      const wait=watcher({product:true,platform:'Taobao',visualWait:true,notify:e=>timeline.push(e.stage),
        async decide(frame){
          assert.equal(frame.stage,'detail_wait');
          if(output)fs.writeFileSync(path.join(output,(delayed?'late-highlight-':'post-click-')+scenario+'.png'),Buffer.from(frame.png,'base64'));
          const state=await classify(frame);
          timeline.push('detail_wait:'+state);
          assert.equal(state,scenario);
          if(state==='loading')await recover();
          return {event:'observation',state};
        }});
      await study(page,{platform:'Taobao',url,visualSKU:true},[{url,title:'连接块'}],{
        detailWait:wait,gateMs:5500,async guard(){assert(!page.isClosed())},
        async handoff(p,reason){
          assert.equal(reason,'page_interrupted');handed++;timeline.push('handoff');await recover();
        },
        async decide(e){
          if (e.stage==='detail') {
            assert(!detail);detail=e;timeline.push(e.stage);
            return {event:'study',index:-1};
          }
          const result=await classify(e);
          timeline.push(e.stage+':'+(result.state??result.index));
          if(e.stage==='variant')return {event:'study',index:result.index};
          assert.equal(e.stage,'sku');assert.equal(result.state,scenario);
          return {event:'study',index:result.state==='failed'?1:0};
        }
      });
      assert.deepEqual(detail.parameters,['宽型长度 12 mm']);assert.equal(detail.selected,'宽型');
      assert.equal(handed,scenario==='loading'?0:1);
      if(delayed) assert.ok(timeline.includes('detail_wait:'+scenario));
      const clicks=await page.evaluate(()=>window.clicks);assert.equal(clicks,1);
      console.log(JSON.stringify({scenario,timeline,handed,clicks,elapsed:(Date.now()-start)/1000,open:!page.isClosed(),parameters:detail.parameters}));
    }
    assert.equal(network,0);
  }finally{
    worker.stdin.end();const [code]=await finished;
    await browser.close();
    console.log(JSON.stringify({network,elapsed:(Date.now()-started)/1000,results}));
    assert.equal(code,0);
  }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
