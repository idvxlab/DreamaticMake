/* Offline QA of the generated STEP preview. Never connect to a live browser. */
'use strict';
const fs=require('node:fs');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const assert=require('node:assert/strict');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));

async function run(folder) {
  const output=path.resolve(folder);
  const row=JSON.parse(fs.readFileSync(path.join(output,'results.json'),'utf8')).find(row=>row.project==='foam-1222');
  const root=path.dirname(path.resolve(output,row.package));
  const file=pathToFileURL(path.join(root,'preview.html')).href;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const result=[];
    for(const width of [1280,390]) {
      const page=await browser.newPage({viewport:{width,height:width>500?920:820}});
      const faults=[];
      page.on('pageerror',e=>faults.push(e.message));
      await page.route('**/*',route=>route.request().url()===file?route.continue():route.abort());
      await page.goto(file);
      await page.locator('#fitOpen').click();
      for(const item of row.routes){
        await page.getByLabel('试装步骤').selectOption(String(item.step-1));
        const action=await page.locator('#fitGuide p[aria-live]').textContent();
        assert.equal(action,item.action);
        const pose=percent=>page.evaluate(([pid,percent])=>{
          const slider=document.querySelector('[aria-label="本步行程"]');
          if(percent!==null) {
            slider.value=String(percent);
            slider.dispatchEvent(new Event('input'));
          }
          return fitting.shift(renderParts.find(p=>p.id===pid));
        },[item.part,percent]);
        const entry=await pose(0);
        assert.deepEqual(entry,item.entry);
        await page.getByRole('button',{name:'查看转折点'}).click();
        const via=await pose(null);
        assert.deepEqual(via,item.via);
        const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
        assert.ok(overflow<=0);
        if(item.part==='horn'){
          await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
          await page.screenshot({path:path.join(output,'horn-'+width+'.png')});
        }
        const end=await pose(100);
        assert.deepEqual(end,[0,0,0]);
        result.push({width,part:item.part,entry,via,end,overflow,action});
      }
      assert.deepEqual(faults,[]);
      await page.close();
    }
    fs.writeFileSync(path.join(output,'preview-check.json'),JSON.stringify(result,null,2));
    console.log(result);
  } finally { await browser.close(); }
}
run(process.argv[2]).catch(err=>{console.error(err);process.exitCode=1;});
