'use strict';
// Synthetic video only. No extension installation, user profile, site or desktop access.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const vm = require('node:vm');
const {spawnSync} = require('node:child_process');
const {chromium} = require(require.resolve('playwright', {paths:[__dirname, path.resolve(path.dirname(process.execPath), '..')]}));
const source = fs.readFileSync(path.join(__dirname, '../tools/visual-extension/frame.js'), 'utf8');
const sender = {id:'fixture', url:'chrome-extension://fixture/worker.js'};
const start = {target:'frame', op:'start', streamId:'local-video',width:320,height:180};
const stop = {target:'frame', op:'stop'};
const sample = {target:'frame', op:'snap', width:320, height:180,
  regions:[{x:20, y:20, width:120, height:60}], inputBox:{x:45, y:35, width:60, height:25}};

function rig({pending=false}={}) {
  const timers=new Map(), calls=[];
  let resolve, listener, hide, ends;
  const track={kind:'video',readyState:'live',stops:0, stop(){this.stops++;},
    addEventListener(key, fn){assert.equal(key,'ended'); ends=fn;}};
  const stream={getTracks:()=>[track]};
  const reader={count:0,read(){this.count++;return new Promise(()=>{});},cancel:async()=>{}};
  const context={
    chrome:{runtime:{id:sender.id,getURL:path=>'chrome-extension://fixture/'+path,
      onMessage:{addListener:fn=>{listener=fn;}}}},
    navigator:{mediaDevices:{getUserMedia:options=>{
      calls.push(JSON.parse(JSON.stringify(options)));
      return pending?new Promise(r=>{resolve=r;}):Promise.resolve(stream);
    }}},
    addEventListener:(key,fn)=>{assert.equal(key,'pagehide');hide=fn;},
    MediaStreamTrackProcessor:class {
      constructor(options) {assert.equal(options.maxBufferSize,1);this.readable={getReader:()=>reader};}
    },
    setTimeout(fn,ms){timers.set(fn,ms);return fn;},clearTimeout(fn){timers.delete(fn);}
  };
  vm.runInNewContext(source,context);
  const send=(packet,from=sender)=>new Promise(resolve=>{
    if (listener(packet,from,value=>resolve(JSON.parse(JSON.stringify(value))))!==true) resolve('ignored');
  });
  function expire(ms){
    const entry=[...timers].find(([fn,delay])=>delay===ms);
    assert.ok(entry,'no such pending watchdog');
    timers.delete(entry[0]); entry[0]();
  }
  return {send,calls,track,reader,expire,timers,hide,resolve:()=>resolve(stream),ended:()=>ends()};
}

test('只有本扩展的后台可启动指定标签页视频，不得请求音频或设备',async()=>{
  const c=rig();
  for(const who of [{id:'other'}, {...sender,tab:{}}, {...sender,url:sender.url+'?extra'},
    {...sender,url:'chrome-extension://fixture/frame.html'},{}])
    assert.equal(await c.send(start,who),'ignored');
  assert.equal(await c.send({...start,target:'worker'}),'ignored');
  for(const streamId of [undefined,'',42,' '.repeat(2),'x'.repeat(4097)])
    assert.deepEqual(await c.send({...start,streamId}),{ok:false});
  assert.equal(c.calls.length,0);
  assert.deepEqual(await c.send(start,{id:sender.id}),{ok:true});
  assert.deepEqual(await c.send(start),{ok:false});
  assert.deepEqual(c.calls,[{audio:false,video:{mandatory:{chromeMediaSource:'tab',chromeMediaSourceId:'local-video',maxWidth:320,maxHeight:180}}}]);
  assert.deepEqual(await c.send(stop),{ok:true});
  assert.deepEqual(await c.send(stop),{ok:true});
  assert.equal(c.track.stops,1);
  assert.deepEqual(await c.send(sample),{ok:false});
  assert.equal(c.timers.size,0);
});

test('启动时锁定授权视口比例并要求静止页也产生新帧，迟到的约束响应不能重启视频',async()=>{
  const c=rig();
  for (const invalid of [{width:undefined},{height:0},{width:1.3},{width:8193},{width:8192,height:8192}])
    assert.deepEqual(await c.send({...start,...invalid}),{ok:false});
  assert.equal(c.calls.length,0);
  let finish,requested;
  c.track.applyConstraints=spec=>new Promise(r=>{finish=r;requested=spec;});
  const pending=c.send({...start,width:1279,height:719});
  await new Promise(r=>setImmediate(r));
  assert.deepEqual(JSON.parse(JSON.stringify(requested)),{frameRate:{min:2}});
  assert.equal(c.calls[0].video.mandatory.maxWidth,1280);
  assert.equal(c.calls[0].video.mandatory.maxHeight,720);
  await c.send(stop);
  finish();
  assert.deepEqual(await pending,{ok:false});
  assert.equal(c.track.stops,1);
  assert.equal(c.timers.size,0);
  assert.deepEqual(await c.send(sample),{ok:false});
});

test('超时、页关闭、停流和迟到的视频都释放，等待中的截帧失效',async()=>{
  for(const cause of ['hide','ended','idle','timeout','stop']){
    const c=rig();
    assert.ok((await c.send(start)).ok);
    if(cause==='idle') c.expire(180000);
    else {
      const one=c.send(sample);
      assert.deepEqual(await c.send(sample),{ok:false});
      assert.equal(c.reader.count,1);
      if(cause==='timeout') c.expire(6000);
      else if(cause==='stop') await c.send(stop);
      else c[cause]();
      assert.deepEqual(await one,{ok:false});
    }
    assert.equal(c.track.stops,1);
    assert.equal(c.timers.size,0);
  }
  const c=rig({pending:true});
  const waiting=c.send(start);
  c.expire(10000);
  assert.deepEqual(await waiting,{ok:false});
  c.resolve();
  await new Promise(r=>setImmediate(r));
  assert.equal(c.track.stops,1);
});

test('尺寸、遮罩或输入框越界时不读取任何像素',async()=>{
  const c=rig();
  await c.send(start);
  const rect=sample.regions[0];
  for(const fields of [{width:0},{width:160.5},{width:'320'},{height:99999},{width:8192,height:8192},
    {regions:[],inputBox:undefined},{inputBox:false},{inputBox:null},{inputBox:{...rect,width:-2}},
    {regions:[null]},{regions:new Array(65).fill(rect)},
    {regions:[{x:0,y:0,width:320,height:180}]},{regions:[{...rect,x:NaN}]},{regions:[{...rect,width:Infinity}]},
    {regions:[{...rect,x:-0.1}]},{regions:[{...rect,height:161}]},{regions:[{...rect,width:300.01}]}])
    assert.deepEqual(await c.send({...sample,...fields}),{ok:false});
  assert.equal(c.reader.count,0);
  await c.send(stop);
});

test('连续旧时间戳、停流和切换遮罩不得返回缓存图像',async()=>{
  const c=rig();
  assert.deepEqual(await c.send(start),{ok:true});
  const timestamps=[11,11,10];
  let closed=0;
  c.reader.read=async()=>timestamps.length?
    {value:{timestamp:timestamps.shift(),close:()=>closed++}}:{done:true};
  assert.deepEqual(await c.send(sample),{ok:false});
  assert.equal(closed,3);
  assert.equal(c.track.stops,1);
});

let browser;
test.after(async()=>{await browser?.close();});
async function pageFixture(t,w=640,h=360) {
  browser ||= await chromium.launch({channel:'chrome',headless:true,proxy:{server:'http://127.0.0.1:1'}});
  const page=await browser.newPage({offline:true,serviceWorkers:'block'});
  t.after(()=>page.close());
  await page.route('**/*',route=>route.abort());
  await page.setContent('<!doctype html><title>Offline public frame fixture</title>');
  await page.evaluate(({w,h,sender})=>{
    let receiver;
    const runtime={id:sender.id,getURL:name=>'chrome-extension://fixture/'+name,
      onMessage:{addListener:fn=>{receiver=fn;}}};
    Object.defineProperty(window,'chrome',{value:{runtime},configurable:true});
    window.call=packet=>new Promise(resolve=>receiver(packet,sender,resolve));
    const canvas=document.createElement('canvas');
    canvas.width=w;
    canvas.height=h;
    const ctx=canvas.getContext('2d');
    window.paint=color=>{ctx.fillStyle=color;ctx.fillRect(0,0,w,h);};
    window.noise=()=>{
      const image=ctx.createImageData(w,h);
      let seed=1337;
      for(let i=0;i<image.data.length;i+=4){
        seed=(Math.imul(seed,1664525)+1013904223)>>>0;
        image.data[i]=seed>>>24;
        image.data[i+1]=(seed>>>16)&255;
        image.data[i+2]=(seed>>>8)&255;
        image.data[i+3]=255;
      }
      ctx.putImageData(image,0,0);
    };
    paint('red');
    const stream=canvas.captureStream(25);
    const track=stream.getVideoTracks()[0];
    window.live=()=>track.readyState;
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>stream},configurable:true});
    setInterval(()=>{ctx.fillStyle='black';ctx.fillRect(0,0,1,1);track.requestFrame();},45);
    window.colors=async ({png},points)=>{
      const img=new Image();
      img.src='data:image/png;base64,'+png;
      await img.decode();
      const out=document.createElement('canvas');
      out.width=img.width;out.height=img.height;
      const dst=out.getContext('2d',{willReadFrequently:true});
      dst.drawImage(img,0,0);
      return points.map(([x,y])=>[...dst.getImageData(x,y,1,1).data]);
    };
  },{w,h,sender});
  await page.addScriptTag({content:source});
  const send=packet=>page.evaluate(packet=>call(packet),packet);
  assert.deepEqual(await send(start),{ok:true});
  return {page,send};
}

const white=[255,255,255,255],blue=[37,99,235,255];
test('实际视频帧使用最新图像，按 CSS 缩放，公开区外及搜索内容始终为白底',async t=>{
  const {page,send}=await pageFixture(t);
  const points=[[0,0],[319,179],[19,22],[20,20],[141,21],[50,81],[52,45],[45,40],[32,28]];
  const first=await send(sample);
  assert.equal(first.ok,true);
  assert.deepEqual([first.width,first.height],[320,180]);
  const read=shot=>page.evaluate(({shot,points})=>colors(shot,points),{shot,points});
  const a=await read(first);
  assert.deepEqual(a.slice(0,8),[white,white,white,white,white,white,white,blue]);
  assert.ok(a[8][0]>240 && a[8][1]<10);
  await page.evaluate(()=>paint('lime'));
  const b=await read(await send(sample));
  assert.ok(b[8][1]>240 && b[8][0]<10);
  const c=await read(await send({...sample,regions:[]}));
  assert.deepEqual(c,[white,white,white,white,white,white,white,blue,white]);
  assert.deepEqual(await send({...sample,width:415}),{ok:false});
  assert.equal(await page.evaluate(()=>live()),'ended');
});

test('高熵真实视频缩放到可交给 Python 的单帧 PNG，原图从不出页',async t=>{
  const {page,send}=await pageFixture(t,1920,1080);
  await page.evaluate(()=>noise());
  const shot=await send({target:'frame',op:'snap',width:1920,height:1080,
    regions:[{x:100.5,y:50.25,width:1720,height:970}]});
  assert.deepEqual(Object.keys(shot).sort(),['height','ok','png','width']);
  assert.ok(shot.ok && shot.width<=1600 && shot.height<=900 && shot.width<1400);
  const bytes=Buffer.from(shot.png,'base64');
  assert.ok(bytes.length<=1024*1024);
  assert.deepEqual([bytes.readUInt32BE(16),bytes.readUInt32BE(20)],[shot.width,shot.height]);
  const preflight=path.join(process.env.LOCALAPPDATA||'','ZhizaoHarness/preflight/cad-env/Scripts/python.exe');
  if(fs.existsSync(preflight)){
    const check=spawnSync(preflight,['-B','-c',[
      'import json,sys','from zhizao.m2_cua import _public_png','s=json.load(sys.stdin)',
      'assert _public_png(s["png"],s["width"],s["height"])'].join('\n')],
      {cwd:path.resolve(__dirname,'..'),input:JSON.stringify(shot),encoding:'utf8',windowsHide:true});
    assert.equal(check.status,0,check.stderr);
  }
  assert.deepEqual(await send(stop),{ok:true});
  assert.equal(await page.evaluate(()=>live()),'ended');
});
