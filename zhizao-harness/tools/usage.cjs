// Read-only quota probe. Prints only rate-window utilization and reset times.
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const executable = process.platform === 'win32' ? 'codex.exe' : 'codex';
// Keep the per-run threshold in sync with zhizao.codex_backend.quota_floor.
const raw = process.env.ZHIZAO_QUOTA_MIN ?? '';
const floor = /^[0-9]{1,3}$/.test(raw) && Number(raw) >= 10 && Number(raw) <= 100 ? Number(raw) : 30;
const proc = spawn(executable, ['app-server', '--stdio'], { windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] });
let ended = false;
function finish(data, code) {
  if (ended) return;
  ended = true;
  clearTimeout(timer);
  console.log(JSON.stringify(data));
  process.exitCode = code;
  proc.stdin.end();
  proc.kill();
}
const timer = setTimeout(() => finish({ error: 'quota read timeout' }, 2), 15000);
proc.on('error', error => finish({ error: error.code || 'launch failed' }, 2));
proc.on('exit', () => { if (!ended) finish({ error: 'server exited before replying' }, 2); });
proc.stdin.on('error', () => {});
const send = message => proc.stdin.write(JSON.stringify(message) + '\n');
createInterface({ input: proc.stdout }).on('line', line => {
  let m;
  try { m = JSON.parse(line); } catch { return; }
  if (m.error) return finish({ error: 'account RPC error', code: m.error.code }, 2);
  if (m.id === 1) {
    send({ method: 'initialized', params: {} });
    send({ id: 2, method: 'account/rateLimits/read', params: {} });
  } else if (m.id === 2) {
    const limit = m.result?.rateLimitsByLimitId?.codex ?? m.result?.rateLimits;
    const windows = [limit?.primary, limit?.secondary].filter(w => Number.isFinite(w?.usedPercent))
      .map(w => ({ remaining: 100 - w.usedPercent, minutes: w.windowDurationMins, resets: w.resetsAt }));
    if (!windows.length) return finish({ error: 'no Codex quota window' }, 2);
    const remaining = Math.min(...windows.map(w => w.remaining));
    // Code 30 denotes a quota stop, independently of the requested percentage.
    finish({ remaining, windows, floor }, remaining <= floor ? 30 : 0);
  }
});
send({ id: 1, method: 'initialize', params: { clientInfo: { name: 'zhizao_monitor', version: '1' }, capabilities: {} } });
