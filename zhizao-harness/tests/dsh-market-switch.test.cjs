'use strict';
const assert=require('node:assert/strict');
const {spawnSync}=require('node:child_process');
const path=require('node:path');
const {test}=require('node:test');

// Exercise the real profile, including typedCall and its control validator.
// The disposable process stubs only the desktop registry and worker transport.
const host=`
import {registerHooks} from 'node:module';
const mock={
  '@deepseek-ai/dsh-tools':'export const defineTool=x=>x',
  './worker-client.mjs':'export const workerPool=()=>({close(){},run(argv){return {exitCode:0,stdout:JSON.stringify(argv)}}})',
};
registerHooks({resolve(specifier,context,next){
  if(context.parentURL?.endsWith('/engineering.mjs') && Object.hasOwn(mock,specifier))
    return {shortCircuit:true,url:'data:text/javascript,'+encodeURIComponent(mock[specifier])};
  return next(specifier,context);
}});
const {apply}=await import('./runtime/dsh/profile/engineering.mjs');
const tools=new Map();
let start;
apply({
  on(){},appReady:{onReady(callback){start=callback}},appExit(code){process.exitCode=code},
  tools:{
    register(tool){tools.set(tool.name,tool)},
    async execute({calls,signal}){
      const [call]=calls;
      if(call.name!=='m1_control')throw Error('unexpected dispatch through '+call.name);
      const tool=tools.get(call.name);
      const args=JSON.parse(call.arguments);
      const value=await tool.execute(args,{signal});
      return {results:[{callId:call.id,result:{content:tool.output.render(args,value)}}]};
    }
  }
});
await start();
`;

test('DSH keeps marketplace changes distinct from ordinary comparison and offline activation',()=>{
  const id='2'.repeat(32);
  const command=(operation,query,{revision='0',request='switch-1'}={})=>[
    '--project','trial',...(revision?['--revision',revision]:[]),...(request?['--request-id',request]:[]),
    'm1',operation,'--',id+query
  ];
  const change=(suffix,opts)=>command('purchase_switch',suffix,opts);
  const accepted=[change(':JD'),change('@0:Taobao'),change('@12:JD',{revision:'4'}),
    command('purchase_study','@1'),command('purchase_study',':Taobao',{revision:'1'}),
    command('purchase_visual_online','',{revision:'2'}),command('purchase_desktop_online',':Taobao',{revision:'2'}),
    command('purchase_desktop_online',':JD',{revision:'2'})];
  const refused=[change(''),change('@0'),change(':Amazon'),change('@0:jd'),change('@00:JD'),
    change('@100:JD'),change(':JD',{request:''}),change(':JD',{revision:''}),
    command('purchase_study','@0:JD',{revision:'1'}),command('purchase_study',':JD'),
    command('purchase_resume',':JD'),command('purchase_visual_online',''),
    command('purchase_visual_online','@0',{revision:'2'}),command('purchase_visual_online',':JD',{revision:'2'}),
    command('purchase_visual_online','',{revision:'1',request:''}),command('purchase_desktop_online','',{revision:'1'}),
    command('purchase_desktop_online',':JD'),command('purchase_desktop_online',':Taobao',{revision:'1',request:''}),
    command('purchase_desktop_online','@0:JD',{revision:'1'})];
  const rows=[...accepted,...refused].map((argv,i)=>({argv,id:String(i)}));
  const cwd=path.join(__dirname,'..');
  const run=spawnSync(process.execPath,['--input-type=module','-e',host],{cwd,windowsHide:true,
    env:{...process.env,ZHIZAO_REPO:cwd,ZHIZAO_DSH_STREAM:'1',ZHIZAO_DSH_JOBS:'1',ZHIZAO_PYTHON:''},
    input:rows.map(r=>JSON.stringify(r)+'\n').join(''),encoding:'utf8',timeout:15000});
  assert.equal(run.status,0,run.stderr || run.error?.message);
  const replies=run.stdout.trim().split(/\r?\n/).map(line=>JSON.parse(line));
  assert.equal(replies.length,rows.length);
  replies.forEach((r,i)=>{
    assert.equal(r.id,String(i));
    if (i<accepted.length){
      assert.equal(r.exitCode,0,r.error);
      assert.deepEqual(JSON.parse(r.stdout),accepted[i]);
    } else {
      assert.equal(r.exitCode,1,JSON.stringify(rows[i]));
      assert.match(r.error,/Explicit marketplace change|Current purchase sheet/);
      assert.equal(r.stdout,undefined);
    }
  });
});
