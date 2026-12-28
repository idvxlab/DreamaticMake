// Manual sign-in check. No credentials, page content or account identifiers
// leave this dedicated browser. Only report the current sign-in stage.
'use strict';
const {domesticBrowser, pageGate, showGate}=require('./market-check.cjs');
const home='https://www.jd.com/';
const login='https://passport.jd.com/new/login.aspx?ReturnUrl='+encodeURIComponent(home);

function publicHeader() {
  const shown=n=>!!n?.getClientRects().length;
  const links=Array.from(document.querySelectorAll('a,button')).filter(shown);
  const logout=links.some(a=>/^(退出登录|退出登录状态|安全退出|注销登录)$/.test(a.innerText?.trim()));
  const profile=Array.from(document.querySelectorAll('#shortcut .nickname,#ttbar-login .nickname,#ttbar-login .link-user,#ttbar-login .user-name,.user-info .user-name')).some(shown);
  const signIn=links.some(a=>/^(你好[，, ]*)?(请登录|登录|登录京东|立即登录|登录\/注册)$/.test(a.innerText?.trim()));
  const normal=document.body.innerText.length>200;
  return {logout,profile,signIn,normal};
}

async function checkLogin(context,notify,waitMs=Infinity) {
  const page=await context.newPage();
  let last='',asked=false;
  const until=Date.now()+waitMs;
  try {
    await page.goto(home,{waitUntil:'domcontentloaded',timeout:18000});
    let ready=Date.now();
    while (!page.isClosed() && Date.now()<until) {
      const url=new URL(page.url());
      if (url.protocol!=='https:' || !/(^|\.)jd\.com$/.test(url.hostname) || url.username || url.password || url.port)
        return 'unexpected_destination';
      const isHome=url.origin==='https://www.jd.com' && url.pathname==='/';
      const reason=pageGate(url.href,'','') || await page.evaluate(pageGate).catch(()=>undefined);
      if (reason) {
        if (reason!==last) {
          await showGate(page);
          notify(reason);
          last=reason;
        }
        if (reason==='sign_in_requested') asked=true;
        ready=Date.now();
      } else if (isHome && reason!==undefined && Date.now()-ready>1800) {
        const header=await page.evaluate(publicHeader).catch(()=>null);
        if (!header || page.url()!==url.href) { await page.waitForTimeout(300); continue; }
        if (header.normal && (header.logout || (header.profile && !header.signIn))) return 'signed_in';
        if (!asked && header.signIn) {
          asked=true;
          await page.goto(login,{waitUntil:'domcontentloaded',timeout:18000});
          continue;
        }
        if (Date.now()-ready>6500 && last!=='login_unconfirmed') {
          last='login_unconfirmed';
          await showGate(page);
          notify(last);
        }
      }
      await page.waitForTimeout(550);
    }
    return page.isClosed()?'closed':last || 'login_unconfirmed';
  } catch (e) {
    return page.isClosed()?'closed':e.name==='TimeoutError'?'timeout':'unavailable';
  } finally {
    await page.close().catch(()=>{});
  }
}

async function main() {
  const {context,status}=await domesticBrowser(true);
  if (!context) return console.log(JSON.stringify({status}));
  try {
    const result=await checkLogin(context,reason=>console.log(JSON.stringify({event:'gate',reason})));
    console.log(JSON.stringify({status:result}));
  } finally { await context.close().catch(()=>{}); }
}

if (require.main===module) main().catch(()=>{console.log('{"status":"unavailable"}');process.exitCode=1;});
module.exports={checkLogin};
