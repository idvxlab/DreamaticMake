// Read-only public web checks, using a dedicated, persistent local Chrome profile.
const fs = require('node:fs/promises');
const path = require('node:path');
const { createHash } = require('node:crypto');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const { chromium } = require(require.resolve('playwright', {
  paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')],
}));

const root = process.env.ZHIZAO_WEB_STATE || path.join(process.env.LOCALAPPDATA, 'ZhizaoHarness', 'preflight', 'web');
const profile = path.join(root, 'chrome-profile');
const pdfName = 'SCH_ESP32-S3-BOX-3-MB_V1.1_20230808.pdf';
const pdfURL = 'https://raw.githubusercontent.com/espressif/esp-box/master/hardware/SCH_ESP32-S3-BOX-3_V1.0/' + pdfName;
const searchURL = 'https://cn.bing.com/search?q=' + encodeURIComponent('"ESP32-S3-DevKitC-1" site:docs.espressif.com');
const sites = [
  ['search', searchURL],
  ['vendor', 'https://docs.espressif.com/projects/esp-dev-kits/zh_CN/latest/esp32s3/esp32-s3-devkitc-1/index.html'],
  ['supplier', 'https://www.szlcsc.com/'],
];
const options = {
  channel: 'chrome', headless: true, acceptDownloads: false, locale: 'zh-CN',
  args: ['--disable-sync'],
};
function cookieKey(cookie) {
  return JSON.stringify([cookie.domain, cookie.path, cookie.name, cookie.partitionKey]);
}
function isProjectSite(cookie) {
  return ['bing.com', 'espressif.com', 'szlcsc.com'].some(
    domain => cookie.domain === domain || cookie.domain.endsWith('.' + domain),
  );
}
async function inspectPage(context, [id, url]) {
  const page = await context.newPage();
  try {
    const response = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
    const record = { id, url, status: response?.status(), title: await page.title() };
    if (id === 'search') {
      const titles = await page.locator('li.b_algo h2 a').allTextContents();
      record.resultCount = titles.length;
      record.matchingTitles = titles.filter(title => /ESP32-S3-DevKitC-1/i.test(title)).slice(0, 4);
    }
    if (id === 'vendor') {
      record.schematicLinks = await page.locator('a[href]').evaluateAll(links =>
        links.map(a => a.href).filter(h => /espressif\.com\/.*schematic.*\.pdf$/i.test(h)).slice(0, 5));
    }
    return record;
  } catch (error) {
    return { id, url, error: String(error.message).split('\n')[0] };
  } finally {
    await page.close();
  }
}
async function main() {
  await fs.mkdir(root, { recursive: true });
  const report = { started: new Date().toISOString(), profile, stateDirectory: await fs.realpath(root) };
  const beforeClose = new Map();
  const context = await chromium.launchPersistentContext(profile, options);
  try {
    report.pages = await Promise.all(sites.map(site => inspectPage(context, site)));
    try {
      // The document is public. A separate HTTP client needs no session cookies.
      const python = process.env.ZHIZAO_PYTHON || path.resolve(path.dirname(process.execPath), '../../python/python.exe');
      const script = "import sys,urllib.request as u; r=u.urlopen(u.Request(sys.argv[1],headers={'User-Agent':'ZhizaoHarness-Preflight/1.0'}),timeout=15); sys.stdout.buffer.write(r.read(8000000))";
      const { stdout: body } = await execFile(python, ['-I', '-B', '-c', script, pdfURL],
        { encoding: 'buffer', maxBuffer: 8100000, timeout: 20000, windowsHide: true });
      const isPDF = body.subarray(0, 5).toString() === '%PDF-' && body.subarray(-1024).includes(Buffer.from('%%EOF'));
      report.pdf = { url: pdfURL, bytes: body.length, isPDF };
      if (isPDF) {
        report.pdf.file = path.join(root, pdfName);
        report.pdf.sha256 = createHash('sha256').update(body).digest('hex');
        await fs.writeFile(report.pdf.file, body);
      }
    } catch (error) { report.pdf = { url: pdfURL, error: String(error.message).split('\n')[0] }; }
    for (const c of (await context.cookies()).filter(isProjectSite)) beforeClose.set(cookieKey(c), c.value);
    report.siteCookiesBeforeClose = beforeClose.size;
  } finally { await context.close(); }
  const reopened = await chromium.launchPersistentContext(profile, options);
  try {
    const saved = (await reopened.cookies()).filter(isProjectSite);
    report.sameCookiesAfterRestart = saved.filter(c => beforeClose.has(cookieKey(c)) && beforeClose.get(cookieKey(c)) === c.value).length;
    report.retainedDomains = [...new Set(saved.map(c => c.domain))];
  } finally { await reopened.close(); }
  await fs.writeFile(path.join(root, 'web-check.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
}
main().catch(error => { console.error(String(error.message).split('\n')[0]); process.exitCode = 1; });
