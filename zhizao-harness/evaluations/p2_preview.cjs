'use strict';
// Read only the released local preview. No browser profile or external navigation.
const fs=require('node:fs/promises');
const path=require('node:path');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {chromium}=require('playwright');
const {createHash}=require('node:crypto');

async function run(project,out) {
  const root=path.resolve(project),dest=path.resolve(out);
  if(!path.relative(root,dest).startsWith('..'+path.sep))throw Error('请把测试证据放在工程外');
  const state=JSON.parse(await fs.readFile(path.join(root,'.m1','state.json'),'utf8'));
  const pageFile=path.join(root,state.active,'preview.html');
  const manifest=JSON.parse(await fs.readFile(path.join(root,state.active,'manifest.json'),'utf8'));
  const sha=data=>createHash('sha256').update(data).digest('hex');
  assert.equal(sha(await fs.readFile(pageFile)),manifest.hashes['preview.html']);
  await fs.mkdir(dest,{recursive:true});
  const browser=await chromium.launch({headless:true,channel:'chromium'});
  try{
    const page=await browser.newPage({viewport:{width:1180,height:850},offline:true});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(pathToFileURL(pageFile).href);
    await page.locator('#view').waitFor();
    await page.waitForTimeout(1300);
    const read=async id=>page.locator('#'+id).textContent();
    const shot=async name=>sha(await page.screenshot({path:path.join(dest,name+'.png'),fullPage:true}));
    const startImage=await shot('assembly');
    const canvas=page.locator('#view');
    const box=await canvas.boundingBox();
    const origin=[box.x+box.width*.48,box.y+box.height*.5];
    const still=sha(await canvas.screenshot());
    await page.mouse.move(...origin); await page.mouse.down();
    await page.mouse.move(origin[0]+145,origin[1]+43,{steps:8}); await page.mouse.up();
    await page.waitForTimeout(700);
    assert.notEqual(still,sha(await canvas.screenshot()));
    await page.locator('#fitOpen').click();
    const picker=page.locator('#fitGuide select'),total=await picker.locator('option').count();
    const go=page.getByRole('button',{name:'连续演示',exact:true});
    // Screenshots can take longer than the short handoff between two parts.
    // Observe the actual rendered selection on every frame, independently of I/O.
    await picker.evaluate(el=>{
      window.__observedSteps=[];
      const collect=()=>{
        const index=Number(el.value);
        if(el.isConnected && window.__observedSteps.at(-1)!==index)window.__observedSteps.push(index);
        if(el.isConnected)requestAnimationFrame(collect);
      };
      collect();
    });
    await go.click();
    let captured=false;
    for(let n=0;n<total*22;n++){
      const s=Number(await picker.inputValue());
      if(s===total-1 && await go.isVisible())break;
      if(s>=Math.max(1,Math.floor(total/2)-1)&&!captured){
        captured=true;await shot('during-assembly');
      }
      if(await go.isVisible())await go.click();
      await page.waitForTimeout(400);
    }
    const steps=await page.evaluate(()=>window.__observedSteps);
    assert.deepEqual(steps,Array.from({length:total},(_,i)=>i));
    await page.getByRole('button',{name:'返回总装',exact:true}).click();
    await page.locator('#cycle').click();
    const frames=[];
    for(let i=0;i<45;i++){
      await page.waitForTimeout(310);
      const label=await read('position');
      frames.push(label);
      if(i===4)await shot('motion');
      if(await read('cycle')==='再按一次')break;
    }
    assert.ok(new Set(frames).size>3);
    assert.equal(await read('cycle'),'再按一次');
    assert.deepEqual(errors,[]);
    const report={project:path.basename(project),revision:state.revision,sha256:manifest.hashes['preview.html'],
      firstScreenshot:startImage,dragChangedCanvas:true,steps,frames,errors};
    await fs.writeFile(path.join(dest,'preview.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify({steps:steps.length,frames:frames.length,last:frames.at(-1),errors}));
  }finally{await browser.close();}
}
run(...process.argv.slice(2)).catch(e=>{console.error(e);process.exitCode=1});
