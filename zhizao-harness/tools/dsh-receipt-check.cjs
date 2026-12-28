// Real DSH restarts. The first client discards its run/offer replies after server execution.
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname,'..');
const base = path.join(root,'.runs','receipt-check-'+Date.now());
const plate = path.join(base,'plate'), fan = path.join(base,'fan');
const key = 'builder-retry-1';
const move = ['--project',plate,'--request-id',key,'--revision','1','run','把当前板厚再增加 1 毫米，其他尺寸照旧。'];
// Synthetic offer identity, offline only. No marketplace network access.
const offer = ['--project',fan,'--revision','1','offer','fan_kit','https://item.jd.com/123456789.html',
               '--variant','模拟选项待核对','--request-id',key];
const spec = (project,params) => ['--project',project,'run','--spec',JSON.stringify(params)];

function host(list, discard=[]) {
  const output = spawnSync(process.execPath,[path.join(__dirname,'dsh-run.cjs'),'--serve','--jobs','2'],{
    cwd:root,windowsHide:true,encoding:'utf8',timeout:150000,maxBuffer:16*1024*1024,
    input:list.map(([id,argv])=>JSON.stringify({id,argv})).join('\n')+'\n',
  });
  if (output.error) throw output.error;
  assert.equal(output.status,0,output.stderr);
  const result={};
  for (const line of output.stdout.trim().split('\n')) {
    const packet=JSON.parse(line);
    if (discard.includes(packet.id)) {
      assert.equal(packet.exitCode,0,packet.error||packet.stdout);
      continue;
    }
    result[packet.id]={exitCode:packet.exitCode,data:JSON.parse(packet.stdout)};
  }
  return result;
}

function read(project, rel) { return JSON.parse(fs.readFileSync(path.join(project,rel),'utf8')); }
const receiptFile=path.join('.zhizao','requests',createHash('sha256').update(key).digest('hex')+'.json');
const first=host([
  ['plate-init',spec(plate,{kind:'plate',params:{thickness:3,width:84}})],
  ['fan-init',spec(fan,{kind:'handheld_fan'})],
  ['discard-relative',move],['discard-offer',offer],
],['discard-relative','discard-offer']);
assert.equal(first['plate-init'].data.revision,1);
assert.equal(first['fan-init'].data.revision,1);
const snapshot={plate:read(plate,receiptFile).outcome.result,fan:read(fan,receiptFile).outcome.result};
assert.equal(snapshot.plate.params.thickness,4);
assert.equal(snapshot.fan.revision,2);
const second=host([
  ['plate-new',spec(plate,{kind:'plate',params:{thickness:6}})],
  ['fan-new',spec(fan,{owned:[{item:'bolts',qty:2}]})],
  ['relative-replay',move],['offer-replay',offer],
  ['relative-conflict',[...move.slice(0,-1),'把当前板厚再增加 2 毫米，其他尺寸照旧。']],
  ['offer-conflict',offer.map(x=>x==='模拟选项待核对'?'其他规格':x)],
  ['plate-verify',['--project',plate,'verify']],['fan-verify',['--project',fan,'verify']],
]);
assert.deepEqual(second['relative-replay'].data,snapshot.plate);
assert.deepEqual(second['offer-replay'].data,snapshot.fan);
for (const id of ['relative-conflict','offer-conflict']) {
  assert.equal(second[id].exitCode,2);
  assert.equal(second[id].data.status,'request_conflict');
}
for (const [id,p] of [['plate',plate],['fan',fan]]) {
  assert.equal(second[id+'-verify'].data.revision,3);
  assert.equal(second[id+'-verify'].data.status,'verified');
  assert.equal(fs.readdirSync(path.join(p,'deliveries')).length,3);
  assert.equal(fs.readFileSync(path.join(p,'.zhizao/events.jsonl'),'utf8').trim().split('\n').length,3);
}
const summary={base,restartedDSH:true,discardedResponses:2,sameOriginalResults:2,conflicts:2,
  firstThickness:3,relativeReceiptThickness:snapshot.plate.params.thickness,activeThickness:second['plate-new'].data.params.thickness,
  firstOfferObservation:snapshot.fan.offer_checks[0].status,activeRevisions:[3,3],eventsPerProject:3,
  replayModelCalls:0};
// Force an actual OS exit, with no CLI output or normal Python teardown, at
// the boundary where a complete result is durable but state is not published.
const crashed=path.join(base,'crashed');
const python=process.env.ZHIZAO_PYTHON || path.join(process.env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
const inject=String.raw`
import os, sys
from pathlib import Path
from unittest.mock import patch
from zhizao import project
p=Path(sys.argv[1])
original=project.write_json
def interrupt(path,data):
    original(path,data)
    if path.name=="request-journal.json" and data.get("phase")=="prepared":
        os._exit(77)
with patch.object(project,"write_json",interrupt):
    project.run(p,spec={"kind":"plate","params":{"width":81}},request_id="committed-payload")
`;
const dead=spawnSync(python,['-c',inject,crashed],{cwd:root,windowsHide:true,encoding:'utf8',timeout:30000});
assert.equal(dead.status,77,dead.stderr);
assert.equal(dead.stdout,'');
assert.ok(!fs.existsSync(path.join(crashed,'.zhizao/state.json')));
const restored=host([['after-hard-exit',['--project',crashed,'--request-id','committed-payload','run','--spec',
  JSON.stringify({kind:'plate',params:{width:81}})]], ['verify-crash',['--project',crashed,'verify']]]);
assert.equal(restored['after-hard-exit'].data.revision,1);
assert.equal(restored['verify-crash'].data.status,'verified');
assert.equal(fs.readdirSync(path.join(crashed,'deliveries')).length,1);
summary.recoveredAfterHardExit=true;
fs.writeFileSync(path.join(base,'comparison.json'),JSON.stringify(summary,null,2));
console.log(JSON.stringify(summary));
