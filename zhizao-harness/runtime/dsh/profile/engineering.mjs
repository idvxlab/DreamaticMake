import { spawn } from 'node:child_process';
import { performance } from 'node:perf_hooks';
import { createInterface } from 'node:readline';
import { randomUUID } from 'node:crypto';
import { join, relative } from 'node:path';
import { readFileSync } from 'node:fs';
import { realpath } from 'node:fs/promises';
import { defineTool } from '@deepseek-ai/dsh-tools';
import { workerPool } from './worker-client.mjs';
import { serveProjects } from './project-stream.mjs';

export const name = 'zhizao-engineering';
export const inject = ['tools', 'skills', 'appReady', 'appExit'];

const repoSkillNames = new Set(['reuse-machine-release', 'revise-fabrication', 'source-components', 'validate-assembly']);

async function readSkills(ctx, argv, signal) {
  if (argv.length > 2 || (argv.length === 2 && !repoSkillNames.has(argv[1]))) {
    throw new Error('Use skills or skills <name> with a name returned by the catalog.');
  }
  const cwd = await realpath(process.env.ZHIZAO_REPO);
  const options = {cwd, signal};
  const entries = (await ctx.skills.list(options)).filter(skill => repoSkillNames.has(skill.name)
    && skill.source === 'custom' && skill.invocation.modelInvocable && skill.path
    && relative(join(cwd, 'skills', skill.name, 'SKILL.md'), skill.path) === '');
  let result;
  if (argv.length === 1) {
    result = {skills: entries.map(({name, description}) => ({name, description}))};
  } else {
    const entry = entries.find(skill => skill.name === argv[1]);
    const loaded = entry && await ctx.skills.get(entry.name, options);
    if (!loaded || !loaded.path || relative(entry.path, loaded.path) !== '') {
      throw new Error('The requested repository skill is unavailable.');
    }
    result = {name: loaded.name, description: loaded.description, content: loaded.content};
  }
  return {exitCode: 0, stdout: JSON.stringify(result)};
}

function runEngineering(argv, signal, traceId) {
  return new Promise((resolve, reject) => {
    const root = process.env.ZHIZAO_REPO;
    const child = spawn(process.env.ZHIZAO_PYTHON, [join(root, 'tools', 'zhizao.py'), ...argv], {
      cwd: root, windowsHide: true, shell: false, stdio: ['ignore', 'pipe', 'inherit'], signal,
      env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8', ZHIZAO_STAGE_CALL_ID: traceId || '' },
    });
    let stdout = '';
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => { stdout += chunk; });
    child.once('error', reject);
    child.once('close', (code, signalName) => {
      if (signalName) return reject(new Error('Engineering process ended by ' + signalName));
      resolve({ exitCode: code ?? 1, stdout });
    });
  });
}


// M1 uses explicit design, read-only inspection and lifecycle tools. Keep the
// transport independent from the model and preserve literal message boundaries.
const m1Actions = {
  m1_design: ['ask'],
  m1_inspect: ['status', 'verify'],
  m1_control: ['pause', 'resume', 'cancel', 'recheck', 'calibrate', 'purchase_resume', 'purchase_study', 'purchase_visual_online', 'purchase_desktop_online', 'purchase_switch', 'purchase_pause', 'purchase_cancel'],
  m1_observation: ['observe','trial_record'],
};

// Same registry and validation boundary as the planner. Discovery loads no CAD or web modules.
const resources = JSON.parse(readFileSync(join(process.env.ZHIZAO_REPO,'resources','tools.json'),'utf8'));

function registerResources(ctx, worker) {
  for (const [key,spec] of Object.entries(resources)) {
    const name='resource_'+key;
    ctx.tools.register(defineTool({
      name, description:spec.purpose+' · '+spec.permission+' · '+JSON.stringify(spec.input),
      parameters:{project:{type:'string',required:true},revision:{type:'integer'},
                  argumentsJson:{type:'string',required:true}},
      output:{schema:{type:'object',additionalProperties:false,properties:{
        exitCode:{type:'integer',required:true},stdout:{type:'string',required:true},
      }},render:(_args,v)=>[{type:'text',text:JSON.stringify(v)}]},
      execute:({project,revision,argumentsJson},exec)=>{
        const argv=['--project',project];
        if(revision!==undefined) argv.push('--revision',String(revision));
        argv.push('resource',key,'--',argumentsJson);
        return worker?worker.run(argv,exec.signal,''):runEngineering(argv,exec.signal,'');
      },
    }));
  }
}

function typedCall(argv) {
  const attrs = {};
  let i = 0;
  const keys = {'--project':'project', '--revision':'revision', '--request-id':'requestId', '--max-builds':'max_builds'};
  while (i < argv.length && Object.hasOwn(keys,argv[i])) {
    const key = keys[argv[i++]];
    const value = argv[i++];
    const numeric = key==='revision' || key==='max_builds';
    if (numeric && (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)))) return;
    attrs[key] = numeric ? Number(value) : value;
  }
  if (!attrs.project) return;
  if (argv[i]==='resource' && !attrs.requestId && attrs.max_builds===undefined) {
    i++;
    const key=argv[i++] ?? 'discover';
    if (!Object.hasOwn(resources,key)) return;
    if (argv[i]==='--') i++;
    const argumentsJson=argv[i] ?? '{}';
    if (i+1<argv.length) return;
    return {name:'resource_'+key,args:{...attrs,argumentsJson}};
  }
  if (argv[i++]!=='m1') return;
  const action = argv[i++];
  if (attrs.max_builds!==undefined && !['ask','resume'].includes(action)) return;
  const tool = Object.keys(m1Actions).find(k=>m1Actions[k].includes(action));
  if (!tool) return;
  if (argv[i]==='--') i++;
  if (['ask','observe','trial_record','calibrate','resume','pause','cancel','purchase_resume','purchase_study','purchase_visual_online','purchase_desktop_online','purchase_switch','purchase_pause','purchase_cancel'].includes(action) && i<argv.length) attrs.text=argv[i++];
  if (i!==argv.length) return;
  return {name:tool, args:{...attrs,action}};
}

function registerMechanicalTools(ctx, worker) {
  const descriptions = {
    m1_design:'Design, revise, or discuss a mechanical project from a user message. Review generated geometry before publication.',
    m1_inspect:'Inspect current state and measured checks, or verify a release manifest without modifying the design.',
    m1_control:'Pause, cancel, or resume a design. Use purchase_resume for incomplete searches or purchase_study to compare goods without changing the design. With explicit user choice of JD visual review, purchase_visual_online prepares a JD working copy of the released offline bill. For a local desktop session purchase_desktop_online prepares the explicitly chosen JD or Taobao working copy. Neither activation performs a search. Only an explicit user request can start purchase_switch on another marketplace. Never switch automatically after a site challenge.',
    m1_observation:'Record the operator’s exact observation against the specified delivered revision.',
  };
  for (const [name,actions] of Object.entries(m1Actions)) {
    ctx.tools.register(defineTool({
      name, description:descriptions[name],
      parameters: {
        project:{type:'string',required:true}, action:{type:'string',required:true},
        revision:{type:'integer'},requestId:{type:'string'},
        ...(actions.some(a=>a==='ask'||a==='resume')?{max_builds:{type:'integer',description:'Optional developer build limit (1–100), only for ask or resume.'}}:{}),
        ...(['m1_design','m1_observation'].includes(name)?{text:{type:'string',required:true}}:{}),
        ...(name==='m1_control'?{text:{type:'string',description:'Use the current sheet ID for purchase_resume or purchase_study. For a single study append @ and a zero-based index. For explicit offline purchase_study only, append :Taobao or :JD from study_channels to the full sheet ID. For purchase_visual_online use the bare original offline sheet ID only, with no suffix or index, after the user chooses JD visual review. For purchase_desktop_online append :Taobao or :JD from study_channels to the original released offline sheet ID. For purchase_switch on an online bill, use the current ID, optional @index, then :Taobao or :JD from switch_channels. Supply the revision and a unique requestId. Use the run ID for purchase_pause and purchase_cancel. For calibrate pass a current recorded servo fact ID only.'}}:{}),
      },
      output:{schema:{type:'object',additionalProperties:false,properties:{
        exitCode:{type:'integer',required:true},stdout:{type:'string',required:true},
      }}, render:(_args,v)=>[{type:'text',text:JSON.stringify(v)}]},
      execute:({project,action,text,revision,requestId,max_builds},exec)=>{
        if (!actions.includes(action)) throw new Error('Unsupported operation for '+name);
        if (action==='calibrate' && (!/^[a-f0-9]{32}$/.test(text || '') || !Number.isSafeInteger(revision) ||
              revision<1 || !requestId)) throw new Error('Current unloaded calibration record, revision and requestId required.');
        if (action==='purchase_resume' && !/^[a-f0-9]{32}$/.test(text || '')) throw new Error('Current purchase sheet ID required.');
        if (action==='purchase_desktop_online') {
          if (typeof text!=='string' || !/^[a-f0-9]{32}:(?:JD|Taobao)$/.test(text) ||
              !requestId || !Number.isSafeInteger(revision) || revision<1)
            throw new Error('Current purchase sheet ID, marketplace, released revision and requestId required for desktop activation.');
        } else if (action==='purchase_visual_online') {
          if (typeof text!=='string' || !/^[a-f0-9]{32}$/.test(text) ||
              !requestId || !Number.isSafeInteger(revision) || revision<1)
            throw new Error('Current purchase sheet ID, released revision and requestId required for JD visual activation.');
        } else if (action==='purchase_switch') {
          if (typeof text!=='string' || !/^[a-f0-9]{32}(?:@(?:0|[1-9][0-9]?))?:(?:Taobao|JD)$/.test(text) ||
              !requestId || !Number.isSafeInteger(revision) || revision<0)
            throw new Error('Explicit marketplace change requires the current sheet, site, revision and requestId.');
        } else if (action==='purchase_study') {
          if (typeof text!=='string' || !/^[a-f0-9]{32}(?:@(?:0|[1-9][0-9]?)|:(?:Taobao|JD))?$/.test(text) ||
              (text.includes(':') && (!requestId || !revision)) ||
              !Number.isSafeInteger(revision) || revision<0)
            throw new Error('Current purchase sheet ID and optional item index required.');
        } else if (name==='m1_control' && text!==undefined && (action==='recheck' || typeof text!=='string' || !/^[a-f0-9]{32}$/.test(text)))
          throw new Error('Unexpected control text.');
        const argv=['--project',project];
        if (revision!==undefined) argv.push('--revision',String(revision));
        if (requestId!==undefined) argv.push('--request-id',requestId);
        if (max_builds!==undefined) {
          if (!['ask','resume'].includes(action)) throw new Error('max_builds only applies to ask or resume.');
          argv.push('--max-builds',String(max_builds));
        }
        argv.push('m1',action);
        if (text!==undefined) argv.push('--',text);
        return worker ? worker.run(argv,exec.signal,'') : runEngineering(argv,exec.signal,'');
      },
    }));
  }
}

export function apply(ctx) {
  const stream = process.env.ZHIZAO_DSH_STREAM === '1';
  const jobs = Number(process.env.ZHIZAO_DSH_JOBS || 1);
  const worker = stream ? workerPool(process.env.ZHIZAO_REPO, process.env.ZHIZAO_PYTHON, jobs) : null;
  ctx.tools.register(defineTool({
    name: 'engineering_project',
    description: 'Run the versioned engineering CLI with literal arguments. ["skills"] lists workflow descriptions. ["skills", name] reads one workflow.',
    parameters: { argv: { type: 'array', items: { type: 'string' }, required: true }, traceId: { type: 'string' } },
    output: {
      schema: { type: 'object', additionalProperties: false, properties: {
        exitCode: { type: 'integer', required: true },
        stdout: { type: 'string', required: true },
      } },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
    },
    execute: ({ argv, traceId }, exec) => {
      if (argv[0] === 'skills') return readSkills(ctx, argv, exec.signal);
      const trace = process.env.ZHIZAO_DSH_STAGES === '1' && /^[0-9a-f-]{36}$/i.test(traceId || '') ? traceId : '';
      return worker ? worker.run(argv, exec.signal, trace) : runEngineering(argv, exec.signal, trace);
    },
  }));
  registerMechanicalTools(ctx,worker);
  registerResources(ctx,worker);
  const controller = new AbortController();
  ctx.on('dispose', () => { controller.abort(); worker?.close(); });
  async function dispatch(argv) {
    const callId = randomUUID();
    const selected = typedCall(argv);
    const tool = selected?.name || 'engineering_project';
    const start = performance.now();
    const trace = (event, status = {}) => console.error(JSON.stringify({
      event, profile: 'zhizao', tool, callId, elapsedMs: Math.round(performance.now() - start), ...status,
    }));
    trace('dsh.tool.started');
    // Monitoring does not require another model call or reading another user's state.
    const heartbeat = setInterval(() => trace('dsh.tool.running'), 30000);
    heartbeat.unref();
    try {
      const batch = await ctx.tools.execute({
        calls: [{ id: callId, type: 'tool-call', name: tool, arguments: JSON.stringify(selected?.args || {
          argv, ...(process.env.ZHIZAO_DSH_STAGES === '1' ? { traceId: callId } : {}),
        }) }],
        signal: controller.signal,
      });
      const item = batch.results[0];
      if (item?.callId !== callId) throw new Error('DSH returned no matching tool call');
      if (item.result.isError) throw new Error(item.result.error.message);
      const { stdout, exitCode } = JSON.parse(item.result.content[0].text);
      trace('dsh.tool.completed', { exitCode });
      return { stdout, exitCode, callId, elapsedMs: Math.round(performance.now() - start) };
    } catch (error) {
      trace('dsh.tool.failed', { exitCode: 1 });
      error.callId = callId;
      error.elapsedMs = Math.round(performance.now()-start);
      throw error;
    } finally {
      clearInterval(heartbeat);
    }
  }
  ctx.appReady.onReady(async () => {
    let exitCode = stream ? 0 : 1;
    try {
      const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
      if (stream) {
        const emit = packet => new Promise((resolve,reject) => {
          process.stdout.write(JSON.stringify(packet)+'\n',err => err ? reject(err) : resolve());
        });
        await serveProjects(input,process.env.ZHIZAO_REPO,jobs,dispatch,emit);
      } else {
        for await (const line of input) {
          const result = await dispatch(JSON.parse(line).argv);
          exitCode = result.exitCode;
          process.stdout.write(result.stdout);
          break;
        }
      }
    } catch (error) {
      console.error('DSH engineering tool: ' + error.message);
      exitCode = 1;
    } finally {
      await worker?.close();
      ctx.appExit(exitCode);
    }
  });
}
