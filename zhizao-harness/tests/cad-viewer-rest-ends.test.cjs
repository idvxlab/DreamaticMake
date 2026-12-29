'use strict';
// Run the local viewer with no network, external profiles or embedded project code.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const source=name=>fs.readFileSync(path.resolve(__dirname,'../zhizao',name),'utf8');

function scene(verified) {
  const joint={kind:'rotate',parts:['arm'],range:[-30,30],axis:[0,0,1],origin:[0,0,0],law:'sine',phase:.25,
    time_law:'rest_ends',cycles:3};
  const data={kind:'m1',parts:[{id:'arm',name:'臂',stage:1,color:'#277894',moving:false,approach:[0,0,0],
    vertices:[[0,0,0],[2,0,0],[1,1,1]],faces:[[0,1,2]]}],steps:[{title:'装配',instruction:'参考姿态'}],
    kinematics:{period_s:3,joints:[joint]},travel:0};
  if(verified)data.trigger={motion_ms:3000,home_ms:300,cycles:3,button_pin:1,time_law:'rest_ends'};
  return source('cad-viewer.html').replace('/*M1_ASSEMBLY*/',()=>source('cad-assembly.js'))
    .replace('/*CAD_DATA*/',()=>JSON.stringify(data));
}

for(const verified of [false,true])test('三次往返仅整段首末缓起停 · '+(verified?'绑定单次指令':'运动预览'),async t=>{
  const executablePath=chromium.executablePath();
  const browser=await chromium.launch({headless:true,...(fs.existsSync(executablePath)?{executablePath}:{channel:'chrome'}),
    proxy:{server:'http://127.0.0.1:1'},args:verified?['--disable-webgl']:[]});
  t.after(()=>browser.close());
  const p=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:430,height:790}});
  const errors=[];
  p.on('pageerror',e=>errors.push(e.message));
  await p.setContent(scene(verified));
  const seen=await p.evaluate(()=>{
    let matrix;
    const actual=pose;
    pose=(j,t)=>{const result=actual(j,t);matrix=result[0];return result};
    function sample(ms){
      draw(t0+ms);
      return {angle:Math.atan2(matrix[1],matrix[0])*180/Math.PI,playing:cycle,text:$('position').textContent};
    }
    $('cycle').click();
    const frames=[0,125,250,1000,1125,2125,2875,3000,3300,4125].map(sample);
    const j=motion.joints[0];
    const asSlide={...j,kind:'slide',axis:[1,0,0]};
    const displacement=actual(asSlide,1/24)[1][0];
    const legacy=actual({...asSlide,time_law:undefined},1/24)[1][0];
    const replayTitle=$('cycle').textContent;
    $('cycle').click();
    return {frames,displacement,legacy,replayTitle,replay:sample(0),note:$('trigger-note').textContent};
  });
  const near=(a,b,tolerance=1e-8)=>assert.ok(Math.abs(a-b)<tolerance,a+' / '+b);
  const first=30*Math.sin(2*Math.PI*11/128),mid=30*Math.sin(Math.PI/4);
  const expected=[0,first,30,0,mid,mid,-first,0,0,0];
  seen.frames.forEach((frame,i)=>near(frame.angle,expected[i]));
  near(seen.displacement,first);
  near(seen.legacy,mid);
  assert.equal(seen.frames[7].playing,verified);
  assert.equal(seen.frames[8].playing,false);
  assert.equal(seen.frames[9].playing,false);
  if(verified)assert.match(seen.note,/整段首尾平滑起停/);
  assert.equal(seen.replayTitle,verified?'再按一次':'重新播放运动');
  near(seen.replay.angle,0);
  assert.equal(seen.replay.playing,true);
  assert.deepEqual(errors,[]);
});
