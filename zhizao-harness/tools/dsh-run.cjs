// Run the engineering CLI through the installed desktop DSH runtime and its native tool executor.
const fs = require('node:fs/promises');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');

async function main() {
  const root = path.resolve(__dirname, '..');
  const args = process.argv.slice(2);
  const stream = args[0] === '--serve';
  let jobs = 1;
  if (stream && args.length > 1) {
    if (args.length !== 3 || args[1] !== '--jobs' || !/^[1-8]$/.test(args[2])) {
      throw new Error('Usage: node tools/dsh-run.cjs --serve [--jobs 1..8]');
    }
    jobs = Number(args[2]);
  }
  const local = process.env.LOCALAPPDATA;
  if (!local) throw new Error('This launcher requires the Windows DeepSeek Harness desktop runtime.');
  const home = path.join(local, 'ZhizaoHarness', 'engine', 'dsh-home');
  const profile = path.join(home, 'profiles', 'zhizao');
  const source = path.join(root, 'runtime', 'dsh', 'profile');
  const install = process.env.ZHIZAO_DSH_DESKTOP || path.join(local, 'Programs', 'DeepSeek Harness');
  const electron = path.join(install, 'DeepSeek Harness.exe');
  const launcher = path.join(install, 'resources', 'app.asar', 'dsh', 'node_modules',
    '@deepseek-ai', 'dsh-desktop-host', 'lib', 'cli.js');
  const python = process.env.ZHIZAO_PYTHON || path.join(local, 'ZhizaoHarness', 'preflight', 'cad-env', 'Scripts', 'python.exe');
  await Promise.all([fs.access(electron), fs.access(python)]);
  await fs.mkdir(profile, { recursive: true });
  // Only overwrite the files managed by this isolated profile. Atomic swaps avoid partial reads.
  for (const filename of ['package.json', 'cordis.yml', 'cordis.patch.yml', 'worker-client.mjs', 'project-stream.mjs', 'engineering.mjs']) {
    const target = path.join(profile, filename);
    const data = await fs.readFile(path.join(source, filename));
    const old = await fs.readFile(target).catch(e => {
      if (e.code !== 'ENOENT') throw e;
    });
    // The desktop host owns this root and may hold it open. Only our patch is managed.
    if (filename === 'cordis.yml') {
      if (!old) await fs.writeFile(target, data, { flag: 'wx' }).catch(e => {
        if (e.code !== 'EEXIST') throw e;
      });
      continue;
    }
    if (old?.equals(data)) continue;
    const tmp = target + '.' + randomUUID() + '.tmp';
    await fs.writeFile(tmp, data);
    try {
      await fs.rename(tmp, target);
    } catch (e) {
      if (!(await fs.readFile(target).catch(() => null))?.equals(data)) throw e;
    } finally {
      await fs.rm(tmp, { force: true });
    }
  }
  const child = spawn(electron, ['--expose-internals', launcher, '--profile', 'zhizao'], {
    cwd: root, windowsHide: true, stdio: ['pipe', 'inherit', 'inherit'],
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '1', DSH_HOME: home, ZHIZAO_REPO: root,
      ZHIZAO_PYTHON: python, ZHIZAO_DSH_STREAM: stream ? '1' : '0', ZHIZAO_DSH_JOBS: String(jobs) },
  });
  const argv = process.argv.slice(process.argv[2] === '--' ? 3 : 2);
  const done = new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code, signal) => resolve(signal ? 1 : (code ?? 1)));
  });
  child.stdin.on('error', err => { if (err.code !== 'EPIPE') console.error(err.message); });
  if (stream) process.stdin.pipe(child.stdin);
  else child.stdin.end(JSON.stringify({ argv }) + '\n');
  process.exitCode = await done;
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
