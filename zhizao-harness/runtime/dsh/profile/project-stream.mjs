import { realpathSync } from 'node:fs';
import path from 'node:path';

// argparse resolves the last project option before the command. Resolve the
// nearest existing ancestor too, including junctions containing new projects.
export function projectKey(root, argv) {
  if (!Array.isArray(argv) || !argv.every(arg => typeof arg === 'string')) {
    throw new Error('argv must be an array of strings');
  }
  let project = '.runs/project';
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith('--') || argv[i] === '--') break;
    const [option] = argv[i].split('=', 1);
    const inline = argv[i].includes('=');
    if (option.length > 2 && '--project'.startsWith(option)) {
      project = inline ? argv[i].slice(option.length + 1) : argv[++i] ?? project;
    } else if (option.length > 2 && ['--revision','--request-id','--max-builds'].some(o=>o.startsWith(option)) && !inline) {
      i++;
    }
  }
  let current = path.resolve(root, project);
  const suffix = [];
  while (true) {
    try {
      current = path.join(realpathSync.native(current), ...suffix);
      break;
    } catch (err) {
      const parent = path.dirname(current);
      if (parent === current || !['ENOENT','ENOTDIR'].includes(err.code)) {
        current = path.join(current, ...suffix);
        break;
      }
      suffix.unshift(path.basename(current));
      current = parent;
    }
  }
  return process.platform === 'win32' ? current.toLowerCase() : current;
}

// Each key is admitted in input order. A slow project leaves the other slots
// available to unrelated projects. Bound prefetched requests as well as work.
export async function serveProjects(lines, root, jobs, dispatch, emit) {
  const tails = new Map();
  const ids = new Set();
  const active = new Set();
  for await (const line of lines) {
    let request;
    try {
      request = JSON.parse(line);
      if (!request || typeof request.id !== 'string' || !request.id) throw new Error('Each request needs a string id');
      if (ids.has(request.id)) throw new Error('Duplicate unfinished request id');
      const key = projectKey(root,request.argv);
      const previous = tails.get(key) || Promise.resolve();
      ids.add(request.id);
      const task = previous.then(async () => {
        let result;
        try {
          result = await dispatch(request.argv);
        } catch (err) {
          result = {exitCode:1, error:err.message, callId:err.callId, elapsedMs:err.elapsedMs};
        }
        await emit({id:request.id,...result});
      }).finally(() => {
        ids.delete(request.id);
        active.delete(task);
        if (tails.get(key) === task) tails.delete(key);
      });
      tails.set(key,task);
      active.add(task);
      if (jobs === 1) await task;
      else if (active.size >= jobs*8) await Promise.race(active);
    } catch (err) {
      await emit({id:typeof request?.id === 'string' ? request.id : null, exitCode:1, error:err.message});
    }
  }
  await Promise.all(active);
}
