import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { createInterface } from 'node:readline';

// Correlate every request. A failed worker rejects its callers without replaying mutations.
export function persistentWorker(root, python) {
  let active;
  const diagnostic = process.env.ZHIZAO_DSH_WORKER_TRACE === '1';
  function open() {
    const child = spawn(python, ['-B', '-u', join(root, 'runtime', 'dsh', 'worker.py')], {
      cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'],
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    });
    const pending = new Map();
    const done = new Promise(resolve => child.once('close', resolve));
    const worker = { child, pending, done };
    const fail = (error) => {
      if (active === worker) active = undefined;
      for (const p of pending.values()) p.reject(error);
      pending.clear();
    };
    child.on('error', fail);
    child.stdin.on('error', fail);
    child.on('close', (code, sig) => fail(new Error('Engineering worker exited: ' + (sig || code) + '; inspect the project before retrying')));
    createInterface({ input: child.stdout }).on('line', line => {
      try {
        const { id, stdout, exitCode } = JSON.parse(line);
        const waiting = pending.get(id);
        if (!waiting) throw new Error('Unexpected engineering worker response');
        pending.delete(id);
        waiting.resolve({ stdout, exitCode });
      } catch (error) {
        fail(error);
        child.kill();
      }
    });
    active = worker;
    return worker;
  }
  return {
    run(argv, signal, traceId = '') {
      signal.throwIfAborted();
      const { child, pending } = active || open();
      const id = randomUUID();
      const detail = {pid:child.pid,workerCallId:id};
      if (diagnostic) console.error(JSON.stringify({event:'dsh.worker.started',...detail}));
      const abort = () => child.kill();
      signal.addEventListener('abort', abort, { once: true });
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        child.stdin.write(JSON.stringify({ id, argv, traceId }) + '\n');
      }).finally(() => {
        signal.removeEventListener('abort', abort);
        if (diagnostic) console.error(JSON.stringify({event:'dsh.worker.finished',...detail}));
      });
    },
    async close() {
      if (active) {
        const { child, done } = active;
        child.stdin.end();
        await done;
      }
    },
  };
}

export function workerPool(root, python, jobs) {
  if (!Number.isInteger(jobs) || jobs<1 || jobs>8) throw new Error('Expected 1–8 DSH engineering workers');
  const all = Array.from({length:jobs}, () => persistentWorker(root,python));
  const idle = [...all];
  const waiting = [];
  return {
    async run(argv, signal, traceId) {
      signal.throwIfAborted();
      const worker = idle.pop() || await new Promise(resolve => waiting.push(resolve));
      try {
        return await worker.run(argv,signal,traceId);
      } finally {
        if (waiting.length) waiting.shift()(worker);
        else idle.push(worker);
      }
    },
    close() { return Promise.all(all.map(w => w.close())); },
  };
}
