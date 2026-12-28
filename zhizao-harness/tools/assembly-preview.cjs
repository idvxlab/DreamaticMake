// Export the real CAD viewer for people who cannot open an interactive HTML attachment.
const fs = require('node:fs/promises');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { chromium } = require(require.resolve('playwright', {paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));

const encode = [
  'import base64, io, json, sys',
  'from PIL import Image',
  'frames=json.load(sys.stdin)',
  'images=[Image.open(io.BytesIO(base64.b64decode(f["png"]))).convert("RGB") for f in frames]',
  'images[0].save(sys.argv[1],format="GIF",save_all=True,append_images=images[1:],duration=[f["ms"] for f in frames],loop=0,disposal=2)',
  'with Image.open(sys.argv[1]) as gif:',
  '    assert gif.n_frames > 1',
  '    print(gif.n_frames)',
].join('\n');

async function main() {
  if (!process.argv[2]) throw new Error('请提供要导出装配演示的项目目录。');
  const project = path.resolve(process.argv[2]);
  const read = async name => JSON.parse(await fs.readFile(name,'utf8'));
  const state = await read(path.join(project,'.zhizao','state.json'));
  const delivery = await fs.realpath(path.resolve(project,state.delivery));
  const deliveries = await fs.realpath(path.join(project,'deliveries'));
  if (path.dirname(delivery) !== deliveries) throw new Error('修订目录超出本工程。');
  const manifestFile = await fs.readFile(path.join(delivery,'manifest.json'));
  const sha = bytes => createHash('sha256').update(bytes).digest('hex');
  if (state.manifest_sha256 && sha(manifestFile) !== state.manifest_sha256) throw new Error('清单与当前修订摘要不一致，请先 verify。');
  const manifest = JSON.parse(manifestFile);
  const viewer = manifest.kind === 'reference_printer' ? manifest.artifacts.drive_viewer : manifest.artifacts.viewer;
  if (!viewer || !manifest.hashes?.[viewer]) throw new Error('此交付没有可录制的三维页面。可从交付首页查看原有图解。');
  const file = await fs.realpath(path.resolve(delivery,viewer));
  const relative = path.relative(delivery,file);
  if (relative.startsWith('..') || path.isAbsolute(relative) || sha(await fs.readFile(file)) !== manifest.hashes[viewer]) {
    throw new Error('动画页面与该版清单不一致，请先 verify。');
  }
  const browser = await chromium.launch({channel:'chrome',headless:true});
  const frames = [];
  try {
    const page = await browser.newPage({viewport:{width:680,height:460}});
    await page.goto(pathToFileURL(file).href);
    await page.addStyleTag({content:'main{padding:8px 16px}main>h1,main>small,#instruction,button,input{display:none}#view{height:305px}section{padding:5px 0}h2{font-size:20px}#motion label{margin-right:6px}'});
    const capture = async ms => frames.push({png:(await page.screenshot()).toString('base64'),ms});
    const steps = await page.evaluate(() => data.steps.length);
    for (let i=1; i<=steps; i++) {
      await page.evaluate(n => setStage(n),i);
      await capture(220);
      await page.waitForFunction(() => !scheduled);
      await capture(950);
    }
    const slider = page.locator('#slider');
    if (await page.locator('#motion').isVisible()) {
      const [lo,hi] = await slider.evaluate(el => [Number(el.min),Number(el.max)]);
      for (let i=1; i<=16; i++) {
        const value = lo+(hi-lo)*(1-Math.abs(8-i)/8);
        await slider.evaluate((el,v) => {el.value=String(v);el.dispatchEvent(new Event('input'));},value);
        await page.waitForFunction(() => !scheduled);
        await capture(i%8 ? 120 : 500);
      }
    }
  } finally { await browser.close(); }
  const output = path.join(project,'.zhizao','inspection',`r${state.revision}-assembly.gif`);
  await fs.mkdir(path.dirname(output),{recursive:true});
  const python = process.env.ZHIZAO_PYTHON || path.join(process.env.LOCALAPPDATA,'ZhizaoHarness/preflight/cad-env/Scripts/python.exe');
  const worker = spawnSync(python,['-c',encode,output],{input:JSON.stringify(frames),encoding:'utf8',windowsHide:true});
  if (worker.error || worker.status !== 0) throw worker.error || new Error(worker.stderr);
  console.log(JSON.stringify({output,frames:Number(worker.stdout),bytes:(await fs.stat(output)).size}));
}
main().catch(error => {console.error(error.message);process.exitCode=1;});
