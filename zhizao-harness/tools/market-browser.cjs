// Only local policy chooses the browser. A page, task or model may supply
// neither an executable nor a user-data directory.
'use strict';
const fs=require('node:fs/promises');
const path=require('node:path');

const platforms=['JD','Taobao'];
const invalid=()=>Object.assign(new Error('Invalid dedicated browser configuration'),{status:'project_profile_not_configured'});
const unavailable=()=>Object.assign(new Error('Configured browser unavailable'),{status:'project_profile_unavailable'});
const same=(a,b)=>path.relative(a,b)==='';

async function localJson(root,file,optional=false) {
  const name=path.join(root,file);
  const stat=await fs.lstat(name).catch(error=>{
    if (optional && error.code==='ENOENT') return null;
    throw invalid();
  });
  if (!stat) return {};
  if (!stat.isFile() || stat.size>65536) throw invalid();
  const data=JSON.parse((await fs.readFile(name,'utf8')).replace(/^\uFEFF/,''));
  if (!data || typeof data!=='object' || Array.isArray(data)) throw invalid();
  return data;
}

async function dedicated(root,browser) {
  const dir=path.join(root,browser+'-profile');
  if (!(await fs.lstat(dir)).isDirectory()) throw invalid();
  const real=await fs.realpath(dir);
  if (!same(real,dir)) throw invalid();
  return real;
}

async function installed(file) {
  if (!(await fs.lstat(file).catch(()=>null))?.isFile()) return null;
  const real=await fs.realpath(file);
  if (!same(real,file)) throw unavailable();
  return real;
}

async function executable(browser) {
  const dirs=[process.env.ProgramFiles,process.env['ProgramFiles(x86)']].filter(Boolean);
  if (browser==='chrome') {
    for (const dir of [...dirs,process.env.LOCALAPPDATA].filter(Boolean)) {
      const exe=await installed(path.join(dir,'Google','Chrome','Application','chrome.exe'));
      if (exe) return exe;
    }
  } else {
    // Accept only the system installations. Do not search PATH, user
    // installs, Chromium derivatives or similarly named application folders.
    const system=dirs.filter(dir=>/^[a-z]:\\Program Files(?: \(x86\))?$/i.test(dir));
    for (const dir of system) {
      const exe=await installed(path.join(dir,'Microsoft','Edge','Application','msedge.exe'));
      if (exe) return exe;
    }
    for (const dir of system) {
      const core=path.join(dir,'Microsoft','EdgeCore');
      if (!(await fs.lstat(core).catch(()=>null))?.isDirectory() || !same(await fs.realpath(core),core)) continue;
      const versions=(await fs.readdir(core,{withFileTypes:true}))
        .filter(entry=>entry.isDirectory() && /^\d+\.\d+\.\d+\.\d+$/.test(entry.name))
        .map(entry=>entry.name).sort((a,b)=>b.localeCompare(a,'en',{numeric:true}));
      for (const version of versions) {
        const exe=await installed(path.join(core,version,'msedge.exe'));
        if (exe) return exe;
      }
    }
  }
  throw unavailable();
}

async function resolveBrowser(root,platform) {
  if (!platforms.includes(platform) || !path.isAbsolute(root)) throw invalid();
  try {
    if (!(await fs.lstat(root)).isDirectory()) throw invalid();
    root=await fs.realpath(root);
    const policy=await localJson(root,'procurement-platforms.json');
    if (typeof policy.profile!=='string' || !path.isAbsolute(policy.profile) ||
        !same(path.join(root,'chrome-profile'),policy.profile)) throw invalid();
    const chrome=await dedicated(root,'chrome');
    const choices=await localJson(root,'market-browsers.json',true);
    if (Object.entries(choices).some(([k,v])=>!platforms.includes(k) || !['chrome','edge'].includes(v))) throw invalid();
    const browser=choices[platform] || 'chrome';
    const profile=browser==='chrome'?chrome:await dedicated(root,'edge');
    return {profile,executable:await executable(browser),browser};
  } catch (error) {
    if (error.status) throw error;
    throw invalid();
  }
}

module.exports={resolveBrowser};
