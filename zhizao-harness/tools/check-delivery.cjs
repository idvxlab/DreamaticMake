// Follow the same local links and assembly controls a builder receives.
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { chromium } = require(require.resolve('playwright', { paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')] }));

async function inspect(projectDir) {
  const project = path.resolve(projectDir);
  const state = JSON.parse(await fs.readFile(path.join(project, '.zhizao/state.json'), 'utf8'));
  const folder = path.join(project, state.delivery);
  const manifest = JSON.parse(await fs.readFile(path.join(folder, 'manifest.json'), 'utf8'));
  const report = { project: path.basename(project), revision: state.revision, steps: [], errors: [] };
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1000, height: 760 } });
    page.setDefaultTimeout(10000);
    page.on('pageerror', e => report.errors.push(e.message));
    await page.goto(pathToFileURL(path.join(folder, 'index.html')).href);
    const links = await page.locator('a[href]').evaluateAll(els => els.map(el => el.getAttribute('href')));
    for (const link of links.filter(x => !/^(https?:|#)/i.test(x))) {
      const dst = path.resolve(folder, decodeURIComponent(link.split('#')[0]));
      await fs.access(dst);
    }
    let expectedSteps = manifest.steps;
    if (manifest.artifacts.reference_guide) {
      await page.getByRole('link', { name: '按章节阅读图解' }).click();
      report.chapterLinks = await page.locator('ol a[href*="#page="]').count();
      if (report.chapterLinks !== manifest.steps.length) throw new Error('章节与制作阶段不一致');
      await page.goBack();
      await page.getByRole('link', { name: '播放驱动装配图解' }).click();
      const options = await page.locator('#select option').count();
      report.manualPages = [];
      for (let i = 0; i < options; i++) {
        await page.locator('#select').selectOption(String(i));
        await page.locator('#diagram').evaluate(img => img.decode());
        report.manualPages.push(await page.locator('#source').getAttribute('href'));
      }
      await page.goBack();
      await page.getByRole('link', { name: '查看 A 驱动轴承组 3D 装配' }).click();
      expectedSteps = await page.evaluate(() => data.steps);
    } else {
      await page.getByRole('link', { name: '查看装配动画' }).click();
    }
    const canvas = page.locator('canvas');
    for (const [i, step] of expectedSteps.entries()) {
      if (i) await page.getByRole('button', { name: '下一步' }).click();
      const title = await page.locator('#heading').innerText();
      if (title !== step.title) throw new Error('动画与步骤不一致：' + title);
      report.steps.push(title);
    }
    // The browser compositor can read both WebGL and 2D canvases, including
    // WebGL buffers discarded after presentation. Compare with an empty canvas
    // of the same dimensions, CSS and background to catch blank output.
    await page.waitForFunction(() => typeof scheduled === 'undefined' || !scheduled);
    const painted = await canvas.screenshot();
    const original = await canvas.elementHandle();
    await original.evaluate(el => el.replaceWith(el.cloneNode(false)));
    const blank = await canvas.screenshot();
    await canvas.evaluate((el, previous) => el.replaceWith(previous), original);
    await original.dispose();
    report.canvasPainted = !painted.equals(blank);
    if (!report.canvasPainted) throw new Error('装配画布为空');
    const slider = page.locator('#slider');
    if (await slider.isVisible()) {
      const digest = async () => createHash('sha256').update(await canvas.screenshot()).digest('hex');
      await page.waitForFunction(() => typeof scheduled !== 'undefined' && !scheduled);
      const start = await digest();
      await slider.focus();
      const target = await slider.evaluate(el => Number(el.max) === 0 ? Number(el.min) : Number(el.max));
      await slider.press(target === Number(await slider.getAttribute('max')) ? 'End' : 'Home');
      await page.waitForFunction(expected => {
        const el = document.querySelector('#slider');
        return +el.value === expected && parseFloat(document.querySelector('#position').textContent) === expected;
      }, target);
      report.travelReadout = await page.locator('#position').innerText();
      report.modelImageChanged = start !== await digest();
      if (!report.modelImageChanged) throw new Error('行程改变但画面无变化');
    }
    const folderOut = path.join(project, '.zhizao', 'inspection');
    await fs.mkdir(folderOut, { recursive: true });
    await page.screenshot({ path: path.join(folderOut, 'assembly.png') });
    await fs.writeFile(path.join(folderOut, 'user-tour.json'), JSON.stringify(report, null, 2));
    if (report.errors.length) throw new Error(report.errors.join('\n'));
    console.log(JSON.stringify(report));
  } finally { await browser.close(); }
}
inspect(process.argv[2]).catch(error => { console.error(error.message); process.exitCode = 1; });
