/* Offline only. Run against a ZIP preview extracted into the audit directory. */
'use strict';
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));

async function run(root){
  const file=pathToFileURL(path.join(root,'preview.html')).href;
  const steps=JSON.parse(fs.readFileSync(path.join(root,'workshop.json'),'utf8')).walkthrough.steps;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const checks=[];
  try {
    for (const width of [390,1280]){
      const page=await browser.newPage({viewport:{width,height:width>500?920:820}});
      const faults=[];
      page.on('pageerror',e=>faults.push(e.message));
      await page.route('**/*',request=>request.request().url()===file?request.continue():request.abort());
      await page.goto(file);
      await page.locator('#fitOpen').click();
      const pick=page.getByLabel('试装步骤');
      const play=page.getByRole('button',{name:'连续演示',exact:true});
      await pick.selectOption('1');
      await play.click();
      await page.getByRole('button',{name:'暂停演示',exact:true}).waitFor({timeout:2500});
      for (const no of [3,4]){
        await page.waitForFunction(value=>document.querySelector('select[aria-label="试装步骤"]').value===value,String(no-1),{timeout:18000});
        await play.waitFor({timeout:3000});
        assert.equal(await play.getAttribute('aria-pressed'),'false');
        assert.equal(await page.locator('#fitGuide p[aria-live]').textContent(),steps[no-1].action);
        const expected=process.argv[3]==='stock'
          ? /先核对成品.*头径 3\.5～3\.6 mm.*头高不超过 1\.6 mm.*清单第 17 项/
          : /先验收加工件.*3\.5～3\.6 mm.*清单第 17 项/;
        assert.match(steps[no-1].action,expected);
        assert.equal(await page.locator('#fitGuide details[open]').count(),1);
        const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
        assert.ok(overflow<=0);
        checks.push({width,step:no,overflow,paused:true});
        if(no===3){
          await page.getByLabel('本步行程').fill('47');
          await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
          await page.screenshot({path:path.join(root,'hold-'+width+'.png'),fullPage:true});
          await play.click();
        }
      }
      await page.getByRole('button',{name:'下一步',exact:true}).click();
      assert.equal(await pick.inputValue(),'4');
      assert.deepEqual(faults,[]);
      await page.close();
    }
    fs.writeFileSync(path.join(root,'preview-check.json'),JSON.stringify(checks,null,2));
    console.log(checks);
  } finally {await browser.close();}
}
run(path.resolve(process.argv[2])).catch(error=>{console.error(error);process.exitCode=1;});
