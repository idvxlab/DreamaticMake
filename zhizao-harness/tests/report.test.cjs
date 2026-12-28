// Offline regression for the buyer's report. Only temporary local files are opened.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL, fileURLToPath } = require('node:url');
const { chromium } = require(require.resolve('playwright', {
  paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')],
}));

const repo = path.resolve(__dirname, '..');
const runPython = `
import json, sys
from pathlib import Path
from zhizao.report import render
from zhizao.sourcing import source_bom
folder = Path(sys.argv[1])
spec = json.loads((folder/'input.json').read_text(encoding='utf-8'))
render(folder, spec, source_bom(spec['bom'], folder))
`;

test('采购数量、筛选、嵌套配方和上游源文件入口', async t => {
  const temp = await fs.realpath(os.tmpdir());
  const dir = await fs.mkdtemp(path.join(temp, 'zhizao-report-'));
  t.after(async () => {
    const actual = await fs.realpath(dir);
    assert.equal(path.dirname(actual), temp);
    assert(path.basename(actual).startsWith('zhizao-report-'));
    await fs.rm(actual, { recursive: true });
  });
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 420, height: 800 } });
  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  const fanSpec = { kind: 'recipe', revision: 1, steps: [], checks: [], artifacts: {}, params: {
    name: '手持风扇', parts: [{ name: '护罩', size: [50, 50, 15] }], materials: [{ qty: 2 }],
  }, bom: [
    {id:'fan', name:'风扇组件', model:'Adafruit #6099', qty:3, owned_qty:1,
      offer_url:'https://item.jd.com/100000000001.html', variant:'5V'},
    {id:'switch', name:'线载开关', model:'Adafruit #1620', qty:1},
    {id:'case', name:'手柄', qty:1, action:'print'},
  ] };
  async function openReport(spec) {
    await fs.writeFile(path.join(dir, 'input.json'), JSON.stringify(spec));
    const preflight = process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'ZhizaoHarness', 'preflight', 'cad-env', 'Scripts', 'python.exe');
    const python = process.env.ZHIZAO_PYTHON || (preflight && require('node:fs').existsSync(preflight) ? preflight : 'python');
    execFileSync(python, ['-B', '-c', runPython, dir], {
      cwd: repo, env: {...process.env, ZHIZAO_SOURCING_CACHE: path.join(dir, 'cache')},
    });
    await page.goto(pathToFileURL(path.join(dir, 'index.html')).href);
  }
  await openReport(fanSpec);
  const rows = page.locator('#purchase tbody tr:visible');
  assert.equal(await rows.count(), 2);
  await page.getByRole('searchbox').fill('6099');
  assert.equal(await rows.count(), 1);
  assert.match(await rows.innerText(), /2 件/);
  assert.match(await rows.innerText(), /共需 3，已有 1/);
  assert.match(await rows.innerText(), /Adafruit 原厂/);
  assert.equal(await rows.getByRole('link', {name:'厂家规格'}).getAttribute('href'), 'https://www.adafruit.com/product/6099');
  assert.equal(await rows.getByRole('link', {name:'京东搜索'}).count(),0);
  assert.equal(await rows.locator('.product a').getAttribute('href'), 'https://www.adafruit.com/product/6099');
  await rows.getByText(/商品核对记录/).click();
  assert.match(await rows.innerText(), /SKU 待核对/);
  assert.equal(await rows.getByRole('link', {name:'京东指定商品'}).getAttribute('href'), fanSpec.bom[0].offer_url);
  await page.getByRole('combobox').selectOption('confirmed');
  assert.equal(await rows.count(), 0);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.getByText('本版参数', {exact:true}).click();
  await page.getByText('零件（1）', {exact:true}).click();
  await page.getByText('护罩', {exact:true}).click();
  assert(await page.getByText('尺寸 · 50 × 50 × 15 mm').isVisible());
  await page.getByText('材料（1）', {exact:true}).click();
  const material = page.locator('details').filter({has: page.getByText('材料（1）', {exact:true})}).last();
  assert.match(await material.textContent(), /数量 · 2/);
  assert.doesNotMatch(await material.textContent(), /数量 · 2 mm/);

  const art = {
    manual: 'upstream/Manuals/manual.pdf', reference_guide: 'reference.html', storyboard:'drive-sequence.html',
    drive_viewer:'drive-assembly.html', assembly: 'upstream/machine.step',
    source_bom: 'upstream-bom.csv', inventory:'source-inventory.json', wiring:'upstream/wiring.png', firmware:'upstream/firmware.cfg',
  };
  for (const relative of [...Object.values(art), 'upstream/STLs/frame/bracket.stl']) {
    const file = path.join(dir, relative);
    await fs.mkdir(path.dirname(file), { recursive:true });
    await fs.writeFile(file, 'test fixture');
  }
  const checks = [{name:'采购与打印', status:'pending', basis:'官方物料表未指定线束总量，按走线长度备料。'}];
  await openReport({ ...fanSpec, kind:'reference_printer', params:{}, bom:[], artifacts:art, checks });
  for (const [key, label] of Object.entries({
    manual:'官方装配手册 PDF', reference_guide:'按章节阅读图解', storyboard:'播放驱动装配图解',
    drive_viewer:'查看 A 驱动轴承组 3D 装配', assembly:'完整整机 STEP',
    source_bom:'上游物料表与选配项', inventory:'源文件清单与版本', wiring:'官方接线图', firmware:'固件配置',
  })) {
    const link = page.getByRole('link', { name:label, exact:true });
    assert.equal(await link.getAttribute('href'), art[key]);
    await fs.access(fileURLToPath(await link.evaluate(el => el.href)));
  }
  await page.getByText(/上游可打印 STL/).click();
  assert(await page.getByRole('link', {name:'frame/bracket.stl'}).isVisible());
  assert.match(await page.locator('#purchase-review').innerText(), /官方物料表未指定线束总量/);
  assert.equal(await page.getByRole('link', {name:'采购与打印待确认事项'}).getAttribute('href'), '#purchase-review');
  assert.deepEqual(errors, []);
});
