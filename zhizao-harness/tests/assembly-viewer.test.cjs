'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const source=name=>fs.readFileSync(path.resolve(__dirname,'../zhizao',name),'utf8');

function fixture(){
  const parts=['base','cover','pin'].map((id,i)=>({
    id,name:'件 '+id,color:'#276b92',stage:1,moving:false,approach:[0,0,0],
    vertices:[[0,0,i],[1,0,i],[0,1,i]],faces:[[0,1,2]]
  }));
  const step={action:'断电试配',notes:['读取手册'],focus:[],installed:[],moving:[]};
  const walkthrough={revision:7,scope:'试装',steps:[
    {...step,kind:'reference',bench:'cover',title:'机外定位',part:'cover'},
    {...step,kind:'place',bench:'cover',title:'装定位销',part:'pin',installed:['cover'],moving:['pin'],offset_mm:[0,0,-6]},
    {...step,kind:'tool',bench:'cover',title:'撤出套筒',part:'pin',installed:['cover','pin'],
     tool:{radius:1,inner_radius:.6,axis:[0,0,-1],at:[0,0,1],length:4,withdrawal_mm:5}},
    {...step,kind:'checkpoint',title:'检查',installed:['base'],hold:true,view_from:[0,10,0],
     schedule:[['first.py','下载','断开'],['first.py','核对信号','仅控制板'],['second.py','下载','断开']]},
    {...step,kind:'place',title:'组合移入',part:'cover',installed:['base'],moving:['cover','pin'],offset_mm:[6,0,2]},
    {...step,kind:'place',title:'零长首段',part:'pin',moving:['pin'],entry_mm:[0,0,4],offset_mm:[0,0,4]},
    {...step,kind:'place',title:'零长末段',part:'pin',moving:['pin'],entry_mm:[0,0,4],offset_mm:[0,0,0]},
    {...step,kind:'place',title:'组合折线移入',part:'cover',installed:['base'],moving:['cover','pin'],
     entry_mm:[0,0,8],offset_mm:[6,0,0]},
  ]};
  return {kind:'m1',parts,steps:[{title:'总装',instruction:'拖动旋转'}],travel:0,walkthrough,
    kinematics:{period_s:1,joints:[{parts:['pin'],kind:'slide',range:[0,1],axis:[0,1,0],law:'linear'}]}};
}

test('触点演示在首次播放、结束和回到总装时保持通用触发说明',async t=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({offline:true,serviceWorkers:'block'});
  const demo=fixture();
  demo.trigger={motion_ms:1000,home_ms:300,cycles:1,button_pin:7,input_kind:'magnetic_contact'};
  await page.setContent(source('cad-viewer.html')
    .replace('/*M1_ASSEMBLY*/',()=>source('cad-assembly.js'))
    .replace('/*CAD_DATA*/',()=>JSON.stringify(demo)));
  const labels=await page.evaluate(()=>{
    const button=$('cycle'),out=[button.textContent,$('trigger-note').textContent];
    button.click();draw(t0+1300);out.push(button.textContent);
    $('slider').value=0;$('slider').oninput();out.push(button.textContent);
    $('fitOpen').click();out.push(button.textContent);
    return out;
  });
  assert.match(labels[1],/^触发一次往返 1 次/);
  assert.deepEqual([labels[0],...labels.slice(2)],['模拟触发一次','再次触发','模拟触发一次','模拟触发一次']);
});

for(const phase of [.25,-.25]) test('单次动作按关节相位到两端、回中、保持、停发且不自动重播 '+phase,async t=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:phase<0?['--disable-webgl']:[]});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:390,height:790}});
  const errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  await page.route('**/*',r=>r.abort());
  const demo=fixture();
  demo.kinematics.joints=[{parts:['pin'],kind:'rotate',axis:[0,0,1],origin:[0,0,0],
    law:'sine',phase,cycles:1,range:[-30,30]}];
  demo.trigger={motion_ms:1000,home_ms:300,cycles:1,button_pin:7};
  await page.setContent(source('cad-viewer.html')
    .replace('/*M1_ASSEMBLY*/',()=>source('cad-assembly.js'))
    .replace('/*CAD_DATA*/',()=>JSON.stringify(demo)));
  const seen=await page.evaluate(()=>{
    // Record the actual transform sent to rendering. Advance time without
    // depending on the frame rate or assuming the motion slider is correct.
    const calculate=pose;
    let matrix;
    pose=(j,t)=>{const result=calculate(j,t);matrix=result[0];return result};
    const sample=offset=>{
      draw(t0+offset);
      const angle=Math.round(Math.atan2(matrix[1],matrix[0])*180/Math.PI);
      return {angle,cycle,time:Number($('slider').value),label:$('cycle').textContent,note:$('position').textContent};
    };
    const start=$('cycle').textContent;
    $('cycle').click();
    const frames=[0,250,500,750,1000,1299,1300,5000].map(sample);
    $('cycle').click();
    const first=sample(250);
    $('cycle').click();
    const stop=sample(3200);
    $('cycle').click();
    const resumed=sample(750);
    $('slider').value=1100;$('slider').oninput();
    const scrubbed=sample(3500);
    $('fitOpen').click();
    const reset=[operating,cycle,elapsedMs,$('cycle').textContent];
    return {start,frames,first,stop,resumed,scrubbed,reset};
  });
  const side=Math.sign(phase)*30;
  assert.equal(seen.start,'模拟按一次');
  assert.deepEqual(seen.frames.map(r=>Math.abs(r.angle)<1?0:r.angle),[0,side,0,-side,0,0,0,0]);
  assert.deepEqual(seen.frames.map(r=>r.cycle),[true,true,true,true,true,true,false,false]);
  assert.deepEqual(seen.frames.map(r=>r.time),[0,250,500,750,1000,1299,1300,1300]);
  assert.match(seen.frames[4].note,/保持起点指令/);
  assert.match(seen.frames[7].note,/已停发/);
  assert.equal(seen.frames[7].label,'再按一次');
  assert.equal(seen.first.angle,side);
  assert.equal(seen.stop.time,250);
  assert.equal(seen.stop.label,'继续');
  assert.equal(seen.resumed.angle,-side);
  assert.equal(seen.scrubbed.time,1100);
  assert.equal(seen.scrubbed.cycle,false);
  assert.deepEqual(seen.reset,[false,false,0,'模拟按一次']);
  await page.getByRole('button',{name:'返回总装'}).click();
  assert.equal(await page.locator('#cycle').textContent(),'模拟按一次');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);
});

for(const fallback of [false,true])test('独立三维预览按工序显示组合件和空心工具，返回总装保留显隐 · '+(fallback?'Canvas':'默认'),async t=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:fallback?['--disable-webgl']:[]});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:390,height:790}});
  page.setDefaultTimeout(4500);
  const errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  await page.route('**/*',r=>r.abort());
  await page.setContent(source('cad-viewer.html')
    .replace('/*M1_ASSEMBLY*/',()=>source('cad-assembly.js'))
    .replace('/*CAD_DATA*/',()=>JSON.stringify(fixture())));
  if(fallback)assert.equal(await page.evaluate(()=>!!gl),false);
  await page.locator('button[title="pin"]').click();
  await page.locator('#fitOpen').click();
  const pick=page.getByLabel('试装步骤');
  const sample=async(n,value)=>{
    await pick.selectOption(String(n));
    return page.evaluate(value=>{
      const control=document.querySelector('[aria-label="本步行程"]');
      if(!control.hidden){control.value=value;control.dispatchEvent(new Event('input'))}
      return renderParts.filter(p=>!p.hidden && fitting.shift(p)).map(p=>[p.id||'tool',...fitting.shift(p).map(x=>x||0)]);
    },value);
  };
  assert.deepEqual(await sample(0,0),[['cover',0,0,0]]);
  assert.deepEqual(await sample(1,50),[['cover',0,0,0],['pin',0,0,-3]]);
  assert.deepEqual((await sample(2,0)).at(-1),['tool',0,0,-5]);
  assert.deepEqual((await sample(2,50)).at(-1),['tool',0,0,0]);
  assert.deepEqual((await sample(2,100)).at(-1),['tool',0,0,-5]);
  assert.ok(await page.evaluate(()=>fitting.tools[0].vertices.every(([x,y])=>Math.hypot(x,y)>.59)));
  await page.getByRole('button',{name:'连续演示'}).click();
  await page.evaluate(()=>fitting.tick(performance.now()+3300));
  assert.equal(await pick.inputValue(),'3');
  assert.equal(await page.locator('#fitGuide details').getAttribute('open'),'');
  assert.equal(await page.locator('#fitGuide tbody tr').count(),3);
  assert.equal(await page.locator('#fitGuide tbody td[rowspan="2"]').textContent(),'first.py');
  assert.equal(await page.evaluate(()=>-Math.cos(yaw)>.5),true);
  assert.equal(await page.getByRole('button',{name:'连续演示'}).getAttribute('aria-pressed'),'false');
  assert.deepEqual(await sample(4,50),[['base',0,0,0],['cover',3,0,1],['pin',3,0,1]]);
  const turn=page.getByRole('button',{name:'查看转折点'});
  assert.equal(await turn.isVisible(),false);
  const group=xyz=>[['base',0,0,0],['cover',...xyz],['pin',...xyz]];
  // Leg lengths are 10 and 6, so the exact turn occurs at 62.5%, not halfway.
  assert.deepEqual(await sample(7,0),group([0,0,8]));
  assert.deepEqual(await page.evaluate(()=>[bounds,high]),[[0,0,0],[7,1,10]]);
  const view=await page.evaluate(()=>{
    const dx=[Math.cos(yaw),Math.sin(pitch)*Math.sin(yaw)],dz=[0,Math.cos(pitch)];
    const first=dx.map((x,i)=>(6*x-8*dz[i])/10);
    return [Math.hypot(...first),Math.hypot(...dx),Math.abs(first[0]*dx[1]-first[1]*dx[0])];
  });
  assert.ok(view.every(v=>v>.45),'两段在画面中都可见且转向清楚');
  const frame=()=>page.locator('canvas').screenshot();
  const initialFrame=await frame();
  await turn.click();
  const scrub=page.getByLabel('本步行程');
  assert.equal(await scrub.inputValue(),'62.5');
  const snapshot=()=>page.evaluate(()=>data.parts.map(p=>[p.id,...fitting.shift(p)]));
  assert.deepEqual(await snapshot(),group([6,0,0]));
  const pivotFrame=await frame();
  assert.notDeepEqual(initialFrame,pivotFrame);
  assert.deepEqual(await sample(7,75),group([4,0,0]));
  assert.deepEqual(await sample(7,100),group([0,0,0]));
  assert.notDeepEqual(pivotFrame,await frame());
  // Drag the same slider backwards across the turn and make sure playback pauses there.
  const box=await scrub.boundingBox(),y=box.y+box.height/2;
  await page.mouse.move(box.x+box.width-8,y);
  await page.mouse.down();
  await page.mouse.move(box.x+box.width*.25,y,{steps:5});
  await page.mouse.up();
  const fraction=Number(await scrub.inputValue())/100;
  assert.ok(fraction>.2&&fraction<.3);
  await page.evaluate(()=>fitting.tick(performance.now()+5000));
  const [fixed,cover,pin]=await snapshot();
  assert.deepEqual(fixed,['base',0,0,0]);
  assert.deepEqual(cover.slice(1),pin.slice(1));
  assert.ok(Math.abs(cover[1]-6*fraction/.625)<1e-6&&Math.abs(cover[3]-8*(1-fraction/.625))<1e-6);
  await turn.click();
  await page.getByRole('button',{name:'连续演示'}).click();
  await page.evaluate(()=>fitting.tick(performance.now()+1100));
  assert.equal(await pick.inputValue(),'7');
  assert.deepEqual(await snapshot(),group([0,0,0]));
  assert.deepEqual(await page.evaluate(()=>{
    [...document.querySelectorAll('button')].find(b=>b.textContent==='重放本步').click();
    return fitting.shift(data.parts[1]);
  }),[0,0,8]);
  for(const id of [5,6]){
    assert.deepEqual(await sample(id,50),[['pin',0,0,2]]);
    assert.equal(await turn.isVisible(),false);
    assert.deepEqual(await sample(id,100),[['pin',0,0,0]]);
  }
  assert.equal(await page.locator('#motion').isVisible(),false);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.getByRole('button',{name:'返回总装'}).click();
  assert.equal(await page.locator('button[title="pin"]').getAttribute('aria-pressed'),'false');
  assert.equal(await page.locator('#motion').isVisible(),true);
  assert.deepEqual(errors,[]);
});
