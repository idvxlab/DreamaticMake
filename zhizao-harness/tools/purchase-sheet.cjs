'use strict';

// This file can leave the workbench. Keep every value in a text node, except
// for the exact (unmodified) product URL accepted below.
function text(value) {
  return String(value ?? '')
    .replace(/[\p{Default_Ignorable_Code_Point}\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/gu, ' ')
    .trim().replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}

function productLink(offer) {
  const href = offer.link;
  if (offer.site !== 'JD' || typeof href !== 'string' ||
      !/^https:\/\/item\.jd\.com\/(?:[0-9]{1,20}|product\/[A-Za-z0-9_-]{22})\.html$/.test(href)) {
    return '<span class="notice">缺少可核对的京东商品链接</span>';
  }
  return `<a href="${href}" target="_blank" rel="noreferrer noopener">${href}</a>`;
}

// Display one fixed time zone, independent of the computer printing the file.
function date(value) {
  if (typeof value !== 'string' || !/(?:Z|[+-]\d\d:\d\d)$/.test(value)) return '未提供';
  const at = new Date(Date.parse(value) + 8 * 3600_000);
  return Number.isFinite(at.getTime()) ? at.toISOString().slice(0, 19).replace('T', ' ') : '未提供';
}

const states = {
  conflict: ['有冲突', 'stop'], revise: ['复核设计', 'stop'], check: ['待核对', 'review'],
  unsearched: ['待检索', 'quiet'], verified: ['规格已核对', 'done'],
};
const stateOf = row => typeof row.status === 'string' && Object.hasOwn(states, row.status) ? row.status : 'check';
const revision = n => 'r' + String(n).padStart(3, '0');

function scopeLabel(data) {
  const base = Number(data.revision);
  if (!Number.isSafeInteger(base) || base < 0) return '版次待确认';
  if (data.scope === 'candidate') return revision(base + 1) + ' 未发布草稿';
  if (data.scope === 'release') return revision(base) + ' 正式版';
  return '尚未对应试制版 · 基准 ' + revision(base);
}

function field(label, content, className = '') {
  return content ? `<div class="field ${className}"><dt>${label}</dt><dd>${content}</dd></div>` : '';
}

function list(label, values, className) {
  if (!Array.isArray(values)) return '';
  const items = values.map(text).filter(Boolean).map(s => `<li>${s}</li>`).join('');
  return items ? field(label, `<ul>${items}</ul>`, className) : '';
}

function observation(offer) {
  if (!offer) return '';
  const variant = text(offer.variant) || '未确认具体款式';
  return `<dl class="evidence">
    ${field('候选款式', `<strong>${variant}</strong>`)}
    ${field('商品标题', text(offer.heading))}
    ${field('参数分组', text(offer.section))}
    ${list('页面原文', offer.quotes)}
    ${field('厂家核查', text(offer.source))}
    ${field('京东商品', productLink(offer), 'address')}
    ${field('核对时间', `<span>${date(offer.observed_at)}</span> <span>有效至 ${date(offer.expires_at)}</span>`, 'small times')}
    ${field('记录版本', text(offer.version), 'small code')}
  </dl>`;
}

function entry(row) {
  const [label, tone] = states[stateOf(row)];
  const part = text(row.part), quantity = text(row.quantity);
  return `<tr><td><article class="${tone}">
    <div class="rowhead">
      <span class="num">第 ${text(row.line)} 行</span>
      <h2>${text(row.name) || '未命名零件'}</h2>
      ${quantity ? `<span class="qty">数量 ${quantity}</span>` : ''}
      <strong class="state">${label}</strong>
    </div>
    <p class="action">${text(row.action) || '请先回到工作台核对这项记录。'}</p>
    <dl>
      ${list('问题', row.issues, 'issues')}
      ${list('影响', row.effects)}
      ${list('工程要求', row.criteria, 'criteria')}
      ${field('正式选型', text(row.selected))}
      ${field('零件编号', part, 'small code')}
    </dl>
    ${observation(row.offer)}
  </article></td></tr>`;
}

function priority(rows) {
  const counts = Object.fromEntries(Object.keys(states).map(k => [k, 0]));
  for (const row of rows) counts[stateOf(row)]++;
  const blocked = counts.conflict + counts.revise;
  if (!rows.length) return '暂无采购项，请核对清单版本。';
  if (blocked) return `先处理 ${blocked} 项冲突或设计问题，相关零件暂缓购买。`;
  if (counts.check || counts.unsearched) return `先补齐 ${counts.check + counts.unsearched} 项待核对或待检索的记录。`;
  return '下单前逐项核对当前款式、包装数量和接口。';
}

const css = `
:root{color-scheme:light;--ink:#18383c;--muted:#50676b;--teal:#086d61;--line:#d4e1df}
*{box-sizing:border-box}
body,h1,h2,p,dl,dd,ul{margin:0}
body{background:#eef4f3;color:var(--ink);font:15px/1.6 "Microsoft YaHei UI","PingFang SC",system-ui,sans-serif;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:960px;margin:28px auto 48px;background:white;border:1px solid var(--line);padding:26px 36px}
table{width:100%;border-spacing:0;table-layout:fixed}
td,th{text-align:left;padding:0;font-weight:400}
.mast,.rowhead,.dates{display:flex;align-items:baseline;gap:6px 16px;flex-wrap:wrap}
.mast{border-bottom:2px solid var(--teal);padding-bottom:12px;font-size:14px;color:var(--muted)}
.mast strong{color:var(--teal);font-size:17px;letter-spacing:.08em}
.scope{margin-left:auto;color:var(--ink);font-weight:600}
h1{font-size:26px;line-height:1.35;margin:19px 0 8px}
.dates,.small,footer{font-size:13px;color:var(--muted)}
.intro{border-left:4px solid var(--teal);background:#edf7f4;margin:17px 0 10px;padding:13px 18px}
.intro strong{display:block;font-size:17px;margin-bottom:3px}
.intro p{font-size:14px}
.legend{font-size:13px;color:var(--muted);margin-bottom:14px}
article{border-top:1px solid var(--line);padding:20px 0 22px;--tone:#445d64;--wash:#eff3f4}
.stop{--tone:#97391e;--wash:#fff0eb}
.review{--tone:#855005;--wash:#fff4d9}
.done{--tone:#076253;--wash:#e8f6f1}
h2{font-size:18px;line-height:1.45;flex:1 1 10em}
.num,.qty{font-size:14px;color:var(--muted)}
.state{padding:2px 9px;border-radius:4px;background:var(--wash);color:var(--tone);font-size:14px}
.action{font-weight:600;color:var(--tone);margin:8px 0}
.field{display:grid;grid-template-columns:5em minmax(0,1fr);gap:0 9px;margin-top:4px}
dt{color:var(--muted)}
ul{padding-left:1.25em}
li:only-child{list-style:none;margin-left:-1.25em}
.criteria ul{display:flex;flex-wrap:wrap;gap:4px 15px;list-style:none;padding:0}
.criteria li:only-child{margin:0}
.issues dd,.notice{color:#903817}
.evidence{background:#f5f8f8;padding:9px 16px 12px;margin-top:12px;font-size:14px;border-radius:6px}
.code dd,a{font: .95em/1.6 Consolas,"Courier New",monospace}
.times span{display:inline-block;margin-right:8px}
a{color:#00665e;text-underline-offset:3px}
a:focus-visible{outline:2px solid currentColor;outline-offset:3px}
footer{border-top:1px solid var(--line);padding-top:12px}
@media screen and (max-width:700px){
  main{padding:18px 16px;margin:0;border:0}
  .mast,.dates{display:block}
  .mast span,.dates span{display:block;margin-top:3px}
  h1{font-size:22px}
  .intro{padding:10px 12px}
  .rowhead{gap:8px 12px}
  h2{flex-basis:100%;order:1}
  .state{margin-left:auto}
  .evidence{padding:8px 10px 11px}
  .field{grid-template-columns:4.4em minmax(0,1fr);column-gap:6px}
  .address{display:block}
  .code,a{font-size:12px}
}
@page{size:A4;margin:12mm 14mm 16mm;
  @bottom-center{content:"第 " counter(page) " 页 / 共 " counter(pages) " 页";font:9pt "Microsoft YaHei UI",sans-serif;color:#50676b}}
@media print{
  body{font-size:10pt;line-height:1.45;background:white;color:#12292d}
  main{margin:0;max-width:none;border:0;padding:0}
  thead{display:table-header-group;break-inside:avoid}
  tr,article,footer{break-inside:avoid}
  tr:last-child{break-before:avoid}
  .mast{font-size:9pt;border-bottom:1.2pt solid;padding-bottom:2mm}
  .mast strong,.intro strong,h2{font-size:11pt}
  h1{font-size:15pt;margin:3mm 0 1mm}
  .dates,.legend,.num,.qty,.state,.small,footer{font-size:8.5pt}
  .intro{margin:2mm 0;padding:1mm 3mm;border-left:2pt solid}
  .intro p,.evidence{font-size:9pt}
  .legend{margin-bottom:2mm}
  article{padding:3mm 0}
  .state{border:1px solid;padding:0 2mm}
  .action,.field{margin:1mm 0 0}
  .evidence{margin:2mm 0 0;padding:0 0 0 3mm;border-left:1pt solid #afbfbe;border-radius:0}
  footer{padding-top:2mm}
  a{color:inherit}
}`;

function render(data) {
  const rows = [...data.rows].sort((a, b) => a.line - b.line);
  const project = text(data.project), title = text(data.title) || project, scope = scopeLabel(data);
  const expires = date(data.expires_at);
  const meta = field('清单编号', text(data.sheet), 'code') +
    field('候选编号', text(data.candidate), 'code') + field('核对版本', text(data.version), 'code');
  // A repeating table header also works in print engines without @page margin boxes.
  return `<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'">
<meta http-equiv="x-dns-prefetch-control" content="off">
<meta name="referrer" content="no-referrer">
<title>采购核对单 · ${title} · ${scope}</title>
<style>${css}</style></head>
<body><main>
<table role="presentation"><thead><tr><th>
  <div class="mast"><strong>采购核对单</strong><span>工程 ${project}</span><span class="scope">${scope}</span></div>
</th></tr></thead><tbody>
<tr><td><header>
  <h1>${title}</h1>
  <div class="dates"><span>生成于 ${date(data.generated_at)}</span><span>${expires === '未提供' ? '有效期未提供' : '本单最早复查时间 ' + expires}</span><span>北京时间</span></div>
  <div class="intro"><strong>${priority(rows)}</strong><p>${text(data.summary)}</p></div>
  <p class="legend">共 ${rows.length} 项，沿用原清单行号。仅记录生成时的核对结果，不证明实物符合要求或库存充足。过期或改版后请重新核对。</p>
</header></td></tr>
${rows.map(entry).join('\n')}
<tr><td><footer><dl>${meta}</dl></footer></td></tr>
</tbody></table>
</main></body></html>`;
}

module.exports = {render};
