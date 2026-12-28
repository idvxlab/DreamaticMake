// No browser process or network. All browser launches, installed applications,
// pages and responses below are local test doubles.
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),io=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const {EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const childProcess=require('node:child_process');
const {chromium}=require(require.resolve('playwright',{paths:[__dirname,path.resolve(path.dirname(process.execPath),'..')]}));
const root=fs.mkdtempSync(path.join(os.tmpdir(),'zhizao-browser-fixture-'));
const chrome=path.join(root,'chrome-profile'),edge=path.join(root,'edge-profile');
const settings=path.join(root,'market-browsers.json'),policy=path.join(root,'procurement-platforms.json');
const save=(file,obj)=>fs.writeFileSync(file,JSON.stringify(obj));
const previous=process.env.ZHIZAO_WEB_STATE;
process.env.ZHIZAO_WEB_STATE=root;
const {resolveBrowser}=require('../tools/market-browser.cjs');
const {openMarket,marketTarget}=require('../tools/market-open.cjs');
const {runSession,domesticBrowser,probe}=require('../tools/market-check.cjs');
const program=process.env.ProgramFiles,program86=process.env['ProgramFiles(x86)'];
const chromeExe=path.join(program,'Google','Chrome','Application','chrome.exe');
const edgeExe=path.join(program86,'Microsoft','Edge','Application','msedge.exe');
const core=path.join(program86,'Microsoft','EdgeCore'),version='157.0.4341.42';
const coreExe=path.join(core,version,'msedge.exe');
fs.mkdirSync(chrome);
fs.mkdirSync(edge);
test.after(()=>{
  if (previous===undefined) delete process.env.ZHIZAO_WEB_STATE;
  else process.env.ZHIZAO_WEB_STATE=previous;
  assert.equal(path.dirname(fs.realpathSync(root)),fs.realpathSync(os.tmpdir()));
  fs.rmSync(root,{recursive:true,force:true});
});
test.beforeEach(t=>{
  save(policy,{profile:chrome});
  fs.rmSync(settings,{force:true});
  // Mock all installation checks. The only real filesystem is the temporary
  // harness web directory, never a personal browser or profile directory.
  const stat=io.lstat,real=io.realpath;
  const local=p=>p===root || p.startsWith(root+path.sep);
  const files=t.files=new Map([[chromeExe,chromeExe],[coreExe,coreExe],[core,core]]);
  const redirects=t.redirects=new Map();
  const fileLinks=t.fileLinks=new Set();
  t.mock.method(io,'lstat',async p=>{
    if (fileLinks.has(p)) return {isFile:()=>false,isSymbolicLink:()=>true};
    if (local(p)) return stat(p);
    assert.doesNotMatch(p,/CheeseEdge|User Data/i);
    if (!files.has(p)) throw Object.assign(new Error(),{code:'ENOENT'});
    return {isFile:()=>p!==core,isDirectory:()=>p===core};
  });
  t.mock.method(io,'realpath',async p=>redirects.get(p) ?? (local(p)?real(p):files.get(p)));
  t.mock.method(io,'readdir',async p=>{
    assert.equal(p,core);
    return ['99.2.1.7',version,'custom','..'].map(name=>({name,isDirectory:()=>true}));
  });
});

test('MSIX 将本地根目录映射到真实目录后，从已配置的实际路径读取选择',async t=>{
  const logical=path.join(root,'mapped-local-app-data');
  fs.mkdirSync(logical);
  t.redirects.set(logical,root);
  assert.deepEqual(await resolveBrowser(logical,'JD'),{profile:chrome,executable:chromeExe,browser:'chrome'});
  save(settings,{JD:'edge'});
  assert.deepEqual(await resolveBrowser(logical,'JD'),{profile:edge,executable:coreExe,browser:'edge'});
  // A redirected profile itself must never be accepted in place of a web-root mapping.
  t.redirects.set(edge,chrome);
  await assert.rejects(resolveBrowser(logical,'JD'),{status:'project_profile_not_configured'});
});

test('缺少采购策略、根目录或专用目录时不启动应用，也不创建目录',async t=>{
  const launch=t.mock.method(chromium,'launchPersistentContext',async()=>{throw new Error('unexpected launch');});
  const spawn=t.mock.method(childProcess,'spawn',()=>{throw new Error('unexpected launch');});
  const missing=path.join(root,'missing');
  await assert.rejects(resolveBrowser(missing,'JD'),{status:'project_profile_not_configured'});
  assert.equal(fs.existsSync(missing),false);
  fs.unlinkSync(policy);
  assert.equal((await domesticBrowser(true)).status,'project_profile_not_configured');
  await assert.rejects(openMarket('https://item.jd.com/123.html'),{status:'project_profile_not_configured'});
  save(policy,{profile:chrome});
  fs.rmdirSync(chrome);
  try {
    assert.equal((await domesticBrowser(true)).status,'project_profile_not_configured');
    assert.equal(fs.existsSync(chrome),false);
  } finally { fs.mkdirSync(chrome); }
  assert.equal(launch.mock.callCount(),0);
  assert.equal(spawn.mock.callCount(),0);
});

test('策略或可选设置存在却损坏时拒绝启动，允许 UTF-8 文件头',async()=>{
  for (const file of [policy,settings]) {
    const value=JSON.stringify(file===policy?{profile:chrome}:{JD:'edge'});
    for (const malformed of ['', '{', 'not json', '[]', 'null', value+' '.repeat(65537)]) {
      fs.writeFileSync(file,malformed);
      await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
    }
    fs.writeFileSync(file,'\uFEFF'+value);
  }
  assert.equal((await resolveBrowser(root,'JD')).browser,'edge');
  for (const profile of [undefined,4,'chrome-profile',edge]) {
    save(policy,{profile});
    await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
  }
});

test('不跟随根目录联接，也不读取符号链接指向的策略或浏览器设置',async t=>{
  const base=path.join(root,'base'),alias=path.join(root,'linked-web');
  fs.mkdirSync(base);
  fs.mkdirSync(path.join(base,'chrome-profile'));
  save(path.join(base,'procurement-platforms.json'),{profile:path.join(base,'chrome-profile')});
  fs.symlinkSync(base,alias,'junction');
  try {
    await assert.rejects(resolveBrowser(alias,'JD'),{status:'project_profile_not_configured'});
  } finally { fs.unlinkSync(alias); }
  const read=t.mock.method(io,'readFile');
  for (const file of [policy,settings]) {
    const target=path.join(root,'linked-'+path.basename(file));
    save(target,file===policy?{profile:chrome}:{JD:'edge'});
    fs.rmSync(file,{force:true});
    try {
      try { fs.symlinkSync(target,file,'file'); }
      catch (error) {
        // Windows can disallow file symlinks without Developer Mode. Simulate
        // lstat in that case so even an accidental read is observable.
        if (error.code!=='EPERM' && error.code!=='EACCES') throw error;
        fs.copyFileSync(target,file);
        t.fileLinks.add(file);
      }
      read.mock.resetCalls();
      await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
      assert.ok(!read.mock.calls.some(call=>call.arguments[0]===file));
    } finally {
      t.fileLinks.delete(file);
      fs.unlinkSync(file);
      if (file===policy) save(policy,{profile:chrome});
    }
  }
});

test('默认 Chrome 缺失时不擅自选择可用的 Edge',async t=>{
  t.files.delete(chromeExe);
  await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_unavailable'});
  save(settings,{Taobao:'edge'});
  assert.equal((await resolveBrowser(root,'Taobao')).browser,'edge');
  await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_unavailable'});
});

test('未设置时共用 Chrome，独立配置可让单一平台使用 Edge 或 EdgeCore',async t=>{
  for (const site of ['Taobao','JD'])
    assert.deepEqual(await resolveBrowser(root,site),{profile:chrome,executable:chromeExe,browser:'chrome'});
  save(settings,{JD:'edge'});
  assert.deepEqual(await resolveBrowser(root,'JD'),{profile:edge,executable:coreExe,browser:'edge'});
  assert.equal((await resolveBrowser(root,'Taobao')).profile,chrome);
  t.files.set(edgeExe,edgeExe);
  save(settings,{Taobao:'edge',JD:'chrome'});
  assert.deepEqual(await resolveBrowser(root,'Taobao'),{profile:edge,executable:edgeExe,browser:'edge'});
});

test('拒绝应用路径、额外平台、非法策略及指向外部的可执行文件',async t=>{
  for (const obj of [null,[],{JD:'msedge.exe'},{JD:'edge',path:coreExe},{JD:'edge',profile:edge},
    {JD:'CheeseEdge'},{Amazon:'edge'},{JD:{browser:'edge'}},{JD:''}]) {
    save(settings,obj);
    await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
  }
  save(settings,{JD:'edge'});
  await assert.rejects(resolveBrowser(root,'Other'));
  t.files.set(coreExe,path.join(root,'other.exe'));
  await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_unavailable'});
  save(policy,{profile:path.dirname(root)});
  await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
});

test('所选专用目录缺失或替换成目录联接时停止，不新建、不回退',async()=>{
  save(settings,{JD:'edge'});
  fs.rmdirSync(edge);
  try {
    await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
    assert.equal(fs.existsSync(edge),false);
    fs.symlinkSync(chrome,edge,'junction');
    await assert.rejects(resolveBrowser(root,'JD'),{status:'project_profile_not_configured'});
  } finally {
    if (fs.lstatSync(edge,{throwIfNoEntry:false})?.isSymbolicLink()) fs.unlinkSync(edge);
    fs.mkdirSync(edge);
  }
});

test('手动窗口与京东登录入口遵守相同配置，链接不能选择应用',async t=>{
  save(settings,{JD:'edge'});
  const spawn=t.mock.method(childProcess,'spawn',()=>{
    const child=Object.assign(new EventEmitter(),{unref(){}});
    queueMicrotask(()=>child.emit('spawn'));
    return child;
  });
  const launch=t.mock.method(chromium,'launchPersistentContext',async()=>({}));
  await domesticBrowser(true);
  const [directory,options]=launch.mock.calls[0].arguments;
  assert.equal(directory,edge);
  assert.equal(options.executablePath,coreExe);
  assert.equal(options.channel,undefined);
  const jd=marketTarget({platform:'JD',status:'blocked',name:'market_search',reason:'sign_in_requested',query:'电机 6V'});
  await openMarket(jd);
  await openMarket('https://detail.tmall.com/item.htm?id=78');
  assert.equal(spawn.mock.callCount(),2);
  for (const [i,dir,exe] of [[0,edge,coreExe],[1,chrome,chromeExe]]) {
    const [program,args,options]=spawn.mock.calls[i].arguments;
    assert.equal(program,exe);
    assert.equal(args[0],'--user-data-dir='+dir);
    assert.equal(options.shell,false);
  }
  for (const bad of [jd+'&browser=chrome','https://item.jd.com.evil.com/123.html','file:///local'])
    await assert.rejects(openMarket(bad));
  t.files.delete(coreExe);
  await assert.rejects(openMarket(jd),{status:'project_profile_unavailable'});
  assert.equal((await domesticBrowser(true)).status,'project_profile_unavailable');
  assert.equal(spawn.mock.callCount(),2);
  assert.equal(launch.mock.callCount(),1);
});

test('自主观察从指定平台首页开始，拒绝外部链接和附带检索词，不开启远程调试',async t=>{
  save(settings,{JD:'edge'});
  const {openMarketHome}=require('../tools/market-open.cjs');
  const spawn=t.mock.method(childProcess,'spawn',()=>{
    const child=Object.assign(new EventEmitter(),{unref(){}});
    queueMicrotask(()=>child.emit('spawn'));
    return child;
  });
  for (const bad of ['https://www.jd.com/', 'JD?q=舵机', 'Amazon', 'constructor', ['JD']])
    await assert.rejects(openMarketHome(bad));
  await openMarketHome('JD');
  await openMarketHome('Taobao');
  assert.equal(spawn.mock.callCount(),2);
  for (const [i,dir,exe,home] of [[0,edge,coreExe,'https://www.jd.com/'],[1,chrome,chromeExe,'https://www.taobao.com/']]) {
    const [program,args,options]=spawn.mock.calls[i].arguments;
    assert.equal(program,exe);
    assert.deepEqual(args,['--user-data-dir='+dir,'--disable-sync','--new-window',home]);
    assert.equal(options.shell,false);
  }
});

test('视觉启动只打开本机一次性页面，使用京东的专用目录且不附带调试参数',async t=>{
  save(settings,{JD:'edge'});
  const {openVisualStart}=require('../tools/market-open.cjs');
  const spawn=t.mock.method(childProcess,'spawn',()=>{
    const child=Object.assign(new EventEmitter(),{unref(){}});
    queueMicrotask(()=>child.emit('spawn'));
    return child;
  });
  for (const bad of [null,80,65536,1045.1,'62000',[],{},'https://www.jd.com/']) await assert.rejects(openVisualStart(bad));
  await openVisualStart(63210);
  assert.equal(spawn.mock.callCount(),1);
  const [program,args,options]=spawn.mock.calls[0].arguments;
  assert.equal(program,coreExe);
  assert.deepEqual(args,['--user-data-dir='+edge,'--disable-sync','--new-window','http://127.0.0.1:63210/start']);
  assert.equal(options.shell,false);
});

function mockContexts(t,{gate=false}={}) {
  const opened=[],closed=[],visits=[];
  t.mock.method(chromium,'launchPersistentContext',async(dir,options)=>{
    opened.push([dir,options.executablePath]);
    const context=new EventEmitter();
    context.close=async()=>{closed.push(dir);};
    context.newPage=async()=>{
      let address='',gone=false;
      const frame={page:()=>page,childFrames:()=>[]};
      const page={url:()=>address,mainFrame:()=>frame,bringToFront:async()=>{},isClosed:()=>gone,
        close:async()=>{gone=true;},title:async()=>'轴套',
        async goto(url) {
          address=url;
          visits.push([dir,new URL(url).hostname]);
          const response={frame:()=>frame,request:()=>({isNavigationRequest:()=>true}),
            url:()=>url,status:()=>200,ok:()=>true};
          context.emit('response',response);
          return response;
        },
        async evaluate(fn) {return fn.name==='pageGate' && gate && address.includes('.jd.com/')?'site_challenge':null;},
        async waitForTimeout() {
          if (gate && address.includes('.jd.com/')) gone=true;
          else await new Promise(resolve=>setTimeout(resolve,50));
        },
        locator:()=>({first:()=>({waitFor:async()=>{}}),innerText:async()=>'轴套',allTextContents:async()=>['轴套'],
          evaluateAll:async()=>[{text:'轴套',href:address.includes('.jd.com/')?
            'https://item.jd.com/123.html':'https://item.taobao.com/item.htm?id=45'}]}),
      };
      return page;
    };
    return context;
  });
  return {opened,closed,visits};
}

async function batch(platforms,afterFirst) {
  const input=new PassThrough(),results=[];
  const send=platform=>input.write(JSON.stringify({platform,discovery:true,query:'轴套'})+'\n');
  const run=runSession(input,e=>{
    if (e.event!=='result') return;
    results.push(e.result.status);
    if (results.length===1) afterFirst?.();
    if (results.length===platforms.length) input.end();
    else send(platforms[results.length]);
  },2000,{cua:false,taobaoCua:false});
  send(platforms[0]);
  await run;
  return results;
}
test('同一专用目录仅启动并关闭一次，当前平台不会在任务中切换',async t=>{
  const {opened,closed}=mockContexts(t);
  assert.deepEqual(await batch(['JD','Taobao','JD'],()=>save(settings,{JD:'edge'})),
    ['results_observed','results_observed','results_observed']);
  assert.deepEqual(opened,[[chrome,chromeExe]]);
  assert.deepEqual(closed,[chrome]);
});

test('京东遇到验证时不会转投 Chrome，淘宝仍按本地配置使用 Chrome',async t=>{
  save(settings,{JD:'edge'});
  const {opened,closed,visits}=mockContexts(t,{gate:true});
  assert.deepEqual(await batch(['JD','Taobao','JD'],()=>save(settings,{JD:'chrome'})),
    ['site_challenge','results_observed','site_challenge']);
  assert.deepEqual(opened,[[edge,coreExe],[chrome,chromeExe]]);
  assert.deepEqual(closed.sort(),[chrome,edge].sort());
  assert.deepEqual(visits,[[edge,'search.jd.com'],[chrome,'s.taobao.com']]);
});

test('Edge 不可用时不改用 Chrome，另一平台独立运行',async t=>{
  save(settings,{JD:'edge'});
  t.files.delete(coreExe);
  const {opened,visits}=mockContexts(t);
  assert.deepEqual(await batch(['JD','Taobao','JD']),['project_profile_unavailable','results_observed','project_profile_unavailable']);
  assert.deepEqual(opened,[[chrome,chromeExe]]);
  assert.deepEqual(visits,[[chrome,'s.taobao.com']]);
});

test('旧版多行物料核对也按平台选用专用目录并释放',async t=>{
  save(settings,{Taobao:'edge'});
  const {opened,closed,visits}=mockContexts(t);
  const results=await probe([
    {query:'轴套',direct:{platform:'JD',url:'https://item.jd.com/123.html'},listing_terms:['轴套']},
    {query:'轴套',direct:{platform:'Taobao',url:'https://item.taobao.com/item.htm?id=45'},listing_terms:['轴套']},
  ]);
  assert.deepEqual(results.map(r=>r.status),['product_page_opened_no_model_reference','product_page_opened_no_model_reference']);
  assert.deepEqual(opened,[[chrome,chromeExe],[edge,coreExe]]);
  assert.deepEqual(visits,[[chrome,'item.jd.com'],[edge,'item.taobao.com']]);
  assert.deepEqual(closed.sort(),[chrome,edge].sort());
});
