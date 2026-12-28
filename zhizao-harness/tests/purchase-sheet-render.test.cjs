'use strict';

// Synthetic rows only. No project files, browser profile, or remote site.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {render} = require('../tools/purchase-sheet.cjs');
const resolve = name => require.resolve(name, {
  paths: [__dirname, path.resolve(path.dirname(process.execPath), '..')],
});

function row(line, status = 'check') {
  const item = {
    line, part: 'motor-' + line, name: '直流减速电机 ' + line, quantity: '2 件', status,
    action: {
      conflict: '安装孔距与本版不一致，暂缓购买并重新选型。',
      revise: '先为接线端预留空间，改版后复核。',
      check: '核实所选款式的输出轴直径。',
      unsearched: '按本版要求检索商品。',
      verified: '下单前确认包装内件数与所选款式。',
    }[status],
    criteria: ['供电 12 V', '输出轴直径 4 mm', '安装孔距 20 mm'],
    issues: status === 'conflict' ? ['页面显示孔距 18 mm，工程要求 20 mm。'] : [],
    effects: status === 'revise' ? ['底板开孔和线束走向需要复核。'] : [],
  };
  if (status !== 'unsearched') item.offer = {
    site: 'JD', variant: '12 V / 30 转款', link: 'https://item.jd.com/' + (100000000000 + line) + '.html',
    observed_at: '2026-12-22T01:03:05Z', expires_at: '2026-12-23T01:03:05+00:00',
    heading: '小型金属齿轮减速电机 多种转速可选', section: '慢速款参数', quotes: ['额定电压 12 V', '空载转速 30 r/min'],
    source: '厂家图纸仅标注了外形尺寸，未注明输出轴直径。', version: 'f'.repeat(64),
  };
  return item;
}

function fixture(rows = [row(3)]) {
  return {
    title: '桌面分拣转台', project: 'rotary-test', revision: 8, scope: 'candidate',
    candidate: 'b'.repeat(32), sheet: 'c'.repeat(32), version: 'a'.repeat(64),
    generated_at: '2026-12-22T01:13:14.515Z', expires_at: '2026-12-23T01:03:05+00:00',
    summary: '先复核安装尺寸，再确认款式和数量。', rows,
  };
}

test('离线单保留清单行号、款式与来源，区分基准、草稿和正式版', () => {
  const data = fixture([row(17, 'verified'), row(8, 'revise'), row(4, 'conflict'), row(6), row(11, 'unsearched')]);
  data.rows[0].selected = '正式档 12 V';
  const original = structuredClone(data);
  const html = render(data);
  assert.deepEqual(data, original);
  assert.deepEqual([...html.matchAll(/第 (\d+) 行/g)].map(m => +m[1]), [4, 6, 8, 11, 17]);
  for (const value of ['r009 未发布草稿', '工程 rotary-test', '生成于 2026-12-22 09:13:14',
    '有效至 2026-12-23 09:03:05', '北京时间', '先处理 2 项', '不证明实物', '库存', '规格已核对', '复核设计',
    '有冲突', '待核对', '待检索', '正式档 12 V', data.sheet, data.candidate, data.version, data.summary,
    data.rows[1].effects[0], data.rows[2].issues[0], data.rows[2].criteria[2], data.rows[0].part,
    data.rows[0].quantity, ...data.rows[0].offer.quotes, data.rows[0].offer.source, data.rows[0].offer.version,
    data.rows[0].offer.heading, data.rows[0].offer.section, data.rows[0].offer.variant]) assert.ok(html.includes(value), value);
  const released = render({...data, candidate: '', scope: 'release'});
  assert.match(released, /r008 正式版/);
  assert.doesNotMatch(released, /未发布草稿|候选编号/);
  const order = render({...fixture([]), scope: 'order', candidate: '', expires_at: ''});
  assert.match(order, /尚未对应试制版 · 基准 r008/);
  assert.match(order, /有效期未提供/);
  assert.doesNotMatch(order, /正式版|Invalid Date|undefined/);
});

test('只有原样的京东商品直链可点击，链接文字也是纸面地址', () => {
  const head = 'https://item.jd.com/', product = head + 'product/', token = 'Aa_-' + '0'.repeat(18);
  const accepted = [head + '1.html', head + '9'.repeat(20) + '.html', product + token + '.html'];
  const rejected = [
    'javascript:alert(1)', '//item.jd.com/1.html', 'http://item.jd.com/1.html',
    'https://item.jd.com:443/1.html', 'https://account@item.jd.com/1.html',
    'https://item.jd.com.example/1.html', 'https://ITEM.JD.COM/1.html', head + '.html',
    head + '9'.repeat(21) + '.html', head + '１.html', head + '1.ht\u200bml',
    head + 'x/../1.html', head + '1.html?x=2', head + '1.html#', head + '1.html\n',
    ' ' + head + '1.html', head + '%31.html', head + '1.html" onclick="alert(1)',
    product + token.slice(1) + '.html', product + token + 'x.html', product + token.replace('_', '.') + '.html',
  ];
  for (const link of [...accepted, ...rejected]) {
    const item = row(1);
    item.offer.link = link;
    const html = render(fixture([item]));
    if (accepted.includes(link)) {
      assert.ok(html.includes(`<a href="${link}" target="_blank" rel="noreferrer noopener">${link}</a>`));
    } else {
      assert.doesNotMatch(html, /<a\b/);
      assert.ok(!html.includes(link), JSON.stringify(link));
    }
  }
  const wrongSite = row(1);
  wrongSite.offer.site = 'other';
  assert.doesNotMatch(render(fixture([wrongSite])), /<a\b/);
});

test('证据及工程名称只作为文本，方向覆盖、隐藏字符和资源标签不进入文档', () => {
  const bad = `</title><img src="https://bad.invalid" onerror='alert(1)'>&<script>x</script>\u202e\u2066\u200b\u0000\u00ad\ufeff`;
  const item = row(1);
  Object.assign(item, {name: bad, action: bad, selected: bad, part: bad, quantity: bad, issues: [bad],
    criteria: [bad], effects: [bad], status: '__proto__'});
  Object.assign(item.offer, {heading: bad, quotes: [bad], source: bad, variant: bad, version: bad, link: bad});
  const html = render({...fixture([item]), title: bad, summary: bad, project: bad, sheet: bad, candidate: bad, version: bad});
  assert.doesNotMatch(html, /<(?:script|link|img|iframe|object|form|a)\b|@import|url\s*\(/i);
  assert.doesNotMatch(html, /[\p{Default_Ignorable_Code_Point}\u0000]/u);
  assert.match(html, /&lt;img src=&quot;https:\/\/bad.invalid&quot; onerror=&#39;alert\(1\)&#39;&gt;&amp;/);
  assert.match(html, /default-src 'none'/);
  assert.match(html, /待核对/);
});

async function localPage(t) {
  const {chromium} = require(resolve('playwright'));
  const browser = await chromium.launch({channel: 'chrome', headless: true, proxy: {server: 'http://127.0.0.1:1'}});
  t.after(() => browser.close());
  const page = await browser.newPage({offline: true, serviceWorkers: 'block'});
  const requests = [];
  await page.route('**/*', route => { requests.push(route.request().url()); return route.abort(); });
  t.after(() => assert.deepEqual(requests, []));
  return page;
}

test('320 像素屏幕到桌面均完整显示长型号、长链接和版本号，无网络加载', async t => {
  const page = await localPage(t);
  const item = row(1);
  item.offer.link = 'https://item.jd.com/product/' + 'a'.repeat(22) + '.html';
  item.offer.quotes.push('ABC'.repeat(120));
  item.name += 'XYZ'.repeat(90);
  await page.setContent(render({...fixture([item]), project: 'long-'.repeat(16)}));
  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({width, height: 800});
    const overflow = await page.evaluate(() => [...document.querySelectorAll('body, main, table, article, h2, dt, dd, li')]
      .filter(el => el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().right > innerWidth + 1)
      .map(el => el.tagName + ':' + el.scrollWidth + '/' + el.clientWidth));
    assert.deepEqual(overflow, [], String(width));
    assert.equal(await page.getByRole('link').innerText(), item.offer.link);
  }
});

test('18 行 A4 跨页重复工程和版次，所有行及原始商品链接各打印一次', async t => {
  const page = await localPage(t);
  const states = ['conflict', 'revise', 'check', 'verified', 'unsearched'];
  const data = fixture(Array.from({length: 18}, (_, i) => row(i + 1, states[i % states.length])));
  await page.setContent(render(data));
  const bytes = await page.pdf({format: 'A4', preferCSSPageSize: true, printBackground: false});
  const pdfjs = await import(pathToFileURL(resolve('pdfjs-dist/legacy/build/pdf.mjs')).href);
  const task = pdfjs.getDocument({data: new Uint8Array(bytes), useSystemFonts: true});
  t.after(() => task.destroy());
  const pdf = await task.promise;
  assert.ok(pdf.numPages > 1);
  const printed = [];
  for (let number = 1; number <= pdf.numPages; number++) {
    const content = await (await pdf.getPage(number)).getTextContent();
    const pageText = content.items.map(x => x.str).join('').replace(/\s+/g, '');
    assert.match(pageText, /rotary-test/);
    assert.match(pageText, /r009未发布草稿/);
    for (const match of pageText.matchAll(/第(\d+)行/g)) {
      const line = +match[1], item = data.rows[line - 1];
      printed.push(line);
      assert.ok(pageText.includes(item.part));
      if (item.offer) assert.ok(pageText.includes(item.offer.link), String(line));
    }
  }
  assert.deepEqual(printed, data.rows.map(item => item.line));
});
