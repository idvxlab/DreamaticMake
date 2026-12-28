'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const {batchRows,summarizeBatch}=require('../tools/visual-workbench.cjs');

const hour=3600000;
function history(age=hour,extra={}) {
  const observed=Date.now()-age;
  return {status:'history',version:'a'.repeat(64),observed_at:new Date(observed).toISOString(),
    expires_at:new Date(observed+24*hour).toISOString(),product:'测试电机',variant:'短轴',heading:'短轴参数',
    quotes:['额定电压：12 V'],conflicts:[],retry_allowed:true,...extra};
}
function board(cells) {
  const items=cells.map((entry,i)=>({name:'零件'+i,part:'p'+i,query:'零件'+i,channels:[{platform:'JD'}],...entry}));
  const sheet={revision:0,items},state={revision:0,purchase:{revision:0,platforms:['JD'],items}};
  return {items,sheet,run:()=>batchRows(state,sheet)};
}
const old=(age,extra)=>({visual_history:history(age,extra)});

test('连续选型时长按本批行数计算，无结果的行不能挤掉未查物料',()=>{
  const {continuousMinutes}=require('../tools/visual-workbench.cjs');
  assert.deepEqual([0,1,2,19,64,65,3.2,'5'].map(continuousMinutes),[0,0,24,92,120,0,0,0]);
  const now=Date.now();
  const empty=hours=>({visual_empty:{observed_at:new Date(now-hour*hours).toISOString(),
    expires_at:new Date(now+hour*(24-hours)).toISOString()}});
  const b=board([...Array.from({length:7},(_,i)=>empty(i+1)),...Array.from({length:12},()=>({}))]);
  assert.deepEqual(b.run(),[7,8,9,10,11,12,13,14,15,16,17,18,6,5,4,3,2,1,0]);
  assert.deepEqual(board([empty(3),empty(25),old(2*hour,{conflicts:['轴径']}),{},old(hour)]).run(),[1,3,2,0]);
  assert.deepEqual(board([empty(-1),empty(2),{}]).run(),[0,2,1]);
});

test('京东批量选型先查未见及超期行，再查允许更换的冲突项，避免过早循环更新历史记录',()=>{
  const b=board([old(hour),old(3*hour,{conflicts:['工作电压']}),old(5*hour),
    old(2*hour,{conflicts:['轴径'],retry_allowed:false}),{},old(25*hour),
    {...old(hour),study:{review:{status:'verified'}}},old(2*hour,{retry_allowed:false})]);
  b.items[5].visual_refresh_due=b.items[5].visual_history.observed_at;
  assert.deepEqual(b.run(),[4,5,1]);
  b.items[4].visual_history=history(90*60000);
  delete b.items[5].visual_refresh_due;
  b.items[5].visual_history=history(6*hour);
  assert.deepEqual(b.run(),[1]);
  b.items[1].visual_history.conflicts=[];
  assert.deepEqual(b.run(),[5,2,1,7,4,0]);
});

test('存在可换的当前冲突时，延后历史更新；明确指定的不符款不会被自动换款',()=>{
  const v={status:'candidate',retained:true,version:'e'.repeat(64),review:{status:'mismatch'},
    observed_at:new Date(Date.now()-3000).toISOString(),expires_at:new Date(Date.now()+120000).toISOString(),
    link:'https://item.jd.com/42.html'};
  const b=board([old(hour),{visual_review:v},old(3*hour,{retry_allowed:false,conflicts:['电压']})]);
  assert.deepEqual(b.run(),[1]);
  v.retry_allowed=false;
  assert.deepEqual(b.run(),[0]);
});

test('本轮同版回执到期转为历史，只报告已归档的数量，不展示原文也不计入当前候选',()=>{
  const b=board([old(hour),old(hour,{version:'b'.repeat(64)}),old(25*hour),old(hour,{conflicts:['轴径']})]);
  const out=summarizeBatch({status:'batch',reason:'complete',total:4,attempted:4,
    versions:Object.fromEntries([0,1,2,3].map(i=>[i,'a'.repeat(64)]))},b.sheet,[0,1,2,3]);
  assert.equal(out.archived,2);
  assert.equal(out.saved,0);
  assert.equal(out.conflicts,undefined);
  assert.match(out.message,/保存的 2 项已转为历史.*未计入当前候选/);
  assert.doesNotMatch(JSON.stringify(out),/12 V|测.*电机|短轴|轴径|aaaa/);
  const prior=summarizeBatch({status:'batch',reason:'interrupted',attempted:1,total:4,versions:{}},b.sheet,[0,1,2,3]);
  assert.equal(prior.archived,undefined);
  assert.equal(prior.saved,0);
});

test('损坏的历史记录不能压住正常待查行或冒充已留档',()=>{
  const bad=[{status:'candidate'},{link:'https://item.jd.com/12.html'},{price:99},{quotes:[]},
    {retry_allowed:'yes'},{observed_at:new Date().toISOString()},{expires_at:new Date(Date.now()+25*hour).toISOString()}];
  const b=board(bad.map(extra=>old(hour,extra)).concat(old(hour)));
  assert.deepEqual(b.run(),bad.map((_,i)=>i));
  const run=b.run(),out=summarizeBatch({status:'batch',reason:'complete',total:run.length,attempted:run.length,
    versions:Object.fromEntries(run.map(i=>[i,'a'.repeat(64)]))},b.sheet,run);
  assert.equal(out.saved,0);
  assert.equal(out.archived,undefined);
});
