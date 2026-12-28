// Two real CAD projects, project-ordered follow-ups, and one isolated worker loss.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const {performance} = require('node:perf_hooks');

const root = path.resolve(__dirname,'..');
const base = path.join(root,'.runs','pool-check-' + Date.now());
const aSpec = {kind:'handheld_fan',params:{grip_length:96,grip_width:30}};
const bSpec = {kind:'linear_axis',params:{travel:37}};

async function tour(label, jobs, fault=false) {
  const directory = path.join(base,label);
  await fs.mkdir(directory,{recursive:true});
  const projects = {a:path.join(directory,'fan'),b:path.join(directory,'axis')};
  const calls = [
    ['a','make',['run','--spec',JSON.stringify(aSpec)]],
    ['b','make',['run','--spec',JSON.stringify(bSpec)]],
    ['a','done',['done','step-01','--note','握把已打印']],
    ['b','done',['done','step-01','--note','滑台打印件已清理']],
    ['a','next',['next']],['b','next',['next']],['a','verify',['verify']],['b','verify',['verify']],
  ];
  const entries = fault ? [calls[0],calls[1],calls[3],calls[5],calls[7],['a','status',['status']]] : calls;
  const requests = entries.map(([key,action,args]) => {
    // Exercise equivalent names accepted by argparse, plus ordinary CLI flags.
    const option = action==='done' ? ['--project='+projects[key]] : ['--project',projects[key]];
    return {id:key+'-'+action,argv:[...option,...args]};
  });
  const started = performance.now();
  const proc = spawn(process.execPath,[path.join(__dirname,'dsh-run.cjs'),'--serve', ...(jobs>1?['--jobs',String(jobs)]:[])],
    {cwd:root,windowsHide:true,stdio:['pipe','pipe','pipe'],env:{...process.env,ZHIZAO_DSH_WORKER_TRACE:'1'}});
  const packets=[], log=[], active=new Set(), pids=new Set();
  let maxRunning=0, victim, faults=0, callbackError;
  const send = r => proc.stdin.write(JSON.stringify(r)+'\n');
  const closed = new Promise((resolve,reject) => {
    proc.once('error',reject);
    proc.once('close',code=>resolve(code));
  });
  const timer = setTimeout(()=>{ callbackError=Error('Timed out waiting for DSH to drain');proc.kill(); },90000);
  createInterface({input:proc.stdout}).on('line',line=>{
    try { packets.push(JSON.parse(line)); } catch(err) { callbackError=err; }
  });
  createInterface({input:proc.stderr}).on('line',line=>{
    if (!line.startsWith('{')) return;
    try {
      const event=JSON.parse(line);
      log.push({t:Math.round(performance.now()-started),...event});
      if (event.event==='dsh.worker.started') {
        pids.add(event.pid);active.add(event.workerCallId);maxRunning=Math.max(maxRunning,active.size);
        if (fault && !victim) {
          // Only the first private test request is in flight when its PID arrives.
          victim=event.pid;
          send(requests[1]);
        } else if (fault && !faults && event.pid!==victim) {
          // This PID was reported by the process we just created, for this run.
          process.kill(victim);
          faults++;
          for (const r of requests.slice(2)) send(r);
          proc.stdin.end();
        }
      }
      if (event.event==='dsh.worker.finished') active.delete(event.workerCallId);
    } catch(err) { callbackError=err;proc.stdin.end(); }
  });
  if (fault) send(requests[0]);
  else {
    for (const r of requests) send(r);
    proc.stdin.end();
  }
  let exit;
  try { exit=await closed; } finally { clearTimeout(timer); }
  if (callbackError) throw callbackError;
  assert.equal(exit,0);
  assert.equal(packets.length,requests.length);
  assert.equal(new Set(packets.map(r=>r.id)).size,requests.length);
  assert.equal(new Set(packets.map(r=>r.callId)).size,requests.length);
  assert.equal(log.filter(e=>e.event==='dsh.worker.started').length,requests.length,'an operation was replayed');
  assert.equal(log.filter(e=>e.event==='dsh.worker.finished').length,requests.length);
  assert.equal(active.size,0);
  assert.equal(maxRunning,jobs);
  const byId=Object.fromEntries(packets.map(r=>[r.id,r]));
  for (const k of ['a','b']) {
    assert.deepEqual(packets.filter(r=>r.id.startsWith(k+'-')).map(r=>r.id),
                     requests.filter(r=>r.id.startsWith(k+'-')).map(r=>r.id));
  }
  const states={};
  for (const r of requests) {
    const reply=byId[r.id];
    if (fault && r.id==='a-make') { assert.notEqual(reply.exitCode,0);assert.ok(reply.error);continue; }
    assert.equal(reply.exitCode,0,JSON.stringify(reply));
    states[r.id]=JSON.parse(reply.stdout);
  }
  if (fault) { assert.equal(faults,1);assert.equal(states['a-status'].revision,0); }
  for (const k of fault?['b']:['a','b']) {
    assert.equal(states[k+'-make'].revision,1); assert.equal(states[k+'-make'].metrics.calls,0);
    assert.equal(states[k+'-done'].completed['step-01'].revision,1);
    assert.equal(states[k+'-next'].step.id,'step-02');
    assert.equal(states[k+'-verify'].status,'verified');
  }
  // All Python processes belonging to this DSH exited after stdin EOF.
  for (const pid of pids) assert.throws(()=>process.kill(pid,0),err=>err.code==='ESRCH');
  const summary={label,jobs,wallMs:Math.round(performance.now()-started),requests:requests.length,
    maxRunning,modelCalls:0,pythonProcesses:pids.size,responseOrder:packets.map(r=>r.id),workerFailures:faults,
    revisions:{fan:states['a-make']?.revision??states['a-status']?.revision,axis:states['b-make'].revision}};
  await fs.writeFile(path.join(directory,'trace.json'),JSON.stringify({summary,log},null,2));
  console.log(JSON.stringify(summary));
  return summary;
}

(async()=>{
  const samples=[];
  for (const [i,jobs] of [1,2,2,1].entries()) samples.push(await tour('sample-'+(i+1),jobs));
  const recovery=await tour('worker-loss',2,true);
  const mean=jobs=>Math.round(samples.filter(r=>r.jobs===jobs).reduce((s,r)=>s+r.wallMs,0)/2);
  const report={directory:base, serialMeanMs:mean(1),parallelMeanMs:mean(2),samples,recovery};
  await fs.writeFile(path.join(base,'comparison.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify({directory:base,serialMeanMs:report.serialMeanMs,parallelMeanMs:report.parallelMeanMs}));
})().catch(err=>{ console.error(err);process.exitCode=1; });
