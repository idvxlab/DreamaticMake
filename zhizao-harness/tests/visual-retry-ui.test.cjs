'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const {batchRows,summarizeBatch,describe}=require('../tools/visual-workbench.cjs');

function fixture(count) {
  const items=Array.from({length:count},(_,i)=>({name:'零件'+i,query:'检索词'+i,part:'part'+i,channels:[{platform:'JD'}]}));
  const state={revision:3,purchase:{revision:3,platforms:['JD'],items:items.map(({name,part})=>({name,part}))}};
  return {state,sheet:{revision:3,items},items};
}
function visual(status='mismatch', extra={}) {
  return {status:'candidate',retained:true,link:'https://item.jd.com/123.html',version:'b'.repeat(64),
    review:{status},observed_at:new Date(Date.now()-10000).toISOString(),
    expires_at:new Date(Date.now()+60000).toISOString(),...extra};
}

test('优先查未查看和过期行，再按原顺序重查可更换的冲突款式',()=>{
  const {state,sheet,items}=fixture(10);
  items[0].visual_review=visual();
  items[1].visual_review=visual('mismatch',{retry_allowed:false});
  items[2].visual_review=visual('blocked');
  items[3].visual_refresh_due=new Date(Date.now()-20000).toISOString();
  items[4].visual_refresh_due=new Date(Date.now()-50000).toISOString();
  items[5].visual_review=visual('mismatch',{retry_allowed:true});
  items[6].visual_review=visual();
  items[6].study={review:{status:'verified'}};
  items[7].visual_review=visual();
  items[7].channels=[{platform:'Taobao'}];
  items[8].visual_review=visual('mismatch',{retry_allowed:'true'});
  assert.deepEqual(batchRows(state,sheet),[9,4,3,0,5]);
  assert.equal(items[0].visual_review.review.status,'mismatch');
  assert.deepEqual(batchRows(state,{...sheet,revision:4}),[]);
});

test('冲突行不能挤掉未完成的首轮检索，重查仍遵守批量上限',()=>{
  const {state,sheet,items}=fixture(70);
  items.slice(0,67).forEach(row=>{row.visual_review=visual();});
  const order=batchRows(state,sheet);
  assert.deepEqual(order,[67,68,69,...Array.from({length:61},(_,i)=>i)]);
});

test('按回读版本统计，款式不符合要求时单列，不计为可供复核的候选',()=>{
  const {sheet,items}=fixture(4);
  items[0].visual_review=visual();
  items[1].visual_review=visual('blocked');
  items[2].visual_review=visual('mismatch',{expires_at:new Date(Date.now()-1).toISOString()});
  items[3].visual_review=visual('mismatch',{version:'c'.repeat(64)});
  const versions=Object.fromEntries(items.map((_,i)=>[i,'b'.repeat(64)]));
  const report=summarizeBatch({status:'batch',reason:'complete',total:4,attempted:4,versions},sheet,[0,1,2,3]);
  assert.equal(report.saved,1);
  assert.equal(report.conflicts,1);
  assert.match(report.message,/新增 1 项待核候选.*1 项规格不符.*未计入候选.*过期/);
  assert.doesNotMatch(JSON.stringify(report),/item\.jd|bbbbbbb/);
  const unchanged=summarizeBatch({status:'batch',reason:'complete',total:1,attempted:1,versions:{},empty:[0]},sheet,[0]);
  assert.equal(unchanged.saved,0);
  assert.equal(unchanged.conflicts,undefined);
  assert.match(unchanged.message,/第 1 行本次没有搜索结果/);
});

test('换商品与重遇冲突分别展示进度，丢弃任何附加的网页文本',()=>{
  const step=result=>describe({turn:{action:'read_section',step:4,result,heading:'网页原文'}});
  assert.match(step('reconsider_product'),/第 4 步.*硬性要求.*返回列表/);
  assert.match(step('repeat_conflict'),/已排除.*其他选择/);
  assert.doesNotMatch(step('repeat_conflict'),/网页原文/);
});

test('下架回原列表与页面异常分别提示，失败回执不显示成功',()=>{
  const auto=describe({waiting:'item_unavailable_return',url:'https://invalid.example/'});
  assert.match(auto,/下架.*原标签页.*自动返回.*搜索结果/);
  assert.doesNotMatch(auto,/点击扩展|invalid|已保存|验证成功/);
  const hold=describe({hold:'item_unavailable',detail:'页面原文'});
  assert.match(hold,/下架.*原标签页.*搜索结果.*点击扩展/);
  assert.doesNotMatch(hold,/页面原文|页面异常|已保存/);
  assert.doesNotMatch(describe({hold:'site_page_error'}),/下架|其他商品/);
  assert.match(describe({hold:'site_throttled'}),/访问频繁/);
  assert.match(describe({turn:{action:'click',step:3,result:'item_unavailable'}}),/跳过下架商品/);
  assert.match(describe({turn:{action:'click',step:4,result:'repeat_unavailable'}}),/避开.*下架/);
});

test('等待空白详情、自动返回与人工恢复分开解释，不推断库存',()=>{
  const auto=describe({waiting:'detail_not_loaded_return'});
  const waiting=describe({waiting:'detail_wait'});
  const held=describe({hold:'detail_not_loaded'});
  const returned=describe({turn:{action:'click',step:5,result:'detail_not_loaded'}});
  const repeat=describe({turn:{action:'click',step:6,result:'repeat_unloaded'}});
  assert.match(waiting,/空白.*等正文/);
  assert.match(auto,/空白.*返回.*候选/);
  assert.match(held,/暂停.*原标签页.*点击扩展/);
  assert.match(returned,/已返回原列表/);
  assert.match(repeat,/跳过.*空白/);
  assert.doesNotMatch([auto,waiting,held,returned,repeat].join(' '),/下架|缺货|验证成功|无结果/);
});
