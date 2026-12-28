// Local workbench only. No model tool, remote navigation endpoint or credential access.
'use strict';
const path = require('node:path');
const childProcess = require('node:child_process');
const {resolveBrowser} = require('./market-browser.cjs');

function searchTarget(platform, query) {
  if (!['JD','Taobao'].includes(platform) || typeof query !== 'string' ||
      !/^[\p{L}\p{N}_ .+#/()×°±"':-]{1,96}$/u.test(query) || !/[\p{L}\p{N}]/u.test(query) ||
      /https?:|\/\/|\d{11}|[a-z0-9]{28}|api[ _-]?key|secret|password|bearer|token|cookie|密码|账号|身份证|手机号|收货地址/i.test(query))
    return null;
  return (platform === 'JD' ? 'https://search.jd.com/Search?keyword=' : 'https://s.taobao.com/search?q=') +
    encodeURIComponent(query);
}

function productTarget(platform, url) {
  if (!['JD','Taobao'].includes(platform) || typeof url !== 'string') return null;
  const allowed = platform === 'JD'
    ? /^https:\/\/item\.jd\.com\/(?:\d{1,20}|product\/[A-Za-z0-9_-]{22})\.html$/
    : /^https:\/\/(?:item\.taobao\.com|detail\.tmall\.com)\/item\.htm\?id=\d{1,20}$/;
  return allowed.test(url) ? url : null;
}

function marketTarget(trace) {
  const { platform, name, status, reason, query, url } = trace;
  if (status !== 'blocked' || !['site_challenge','sign_in_requested'].includes(reason)) return null;
  if (name === 'market_search') return searchTarget(platform,query);
  return name === 'market_read' ? productTarget(platform,url) : null;
}

function purchaseTarget(item, platform, candidate) {
  if (!Array.isArray(item?.channels)) return null;
  const matches = item.channels.filter(c => c?.platform === platform);
  if (matches.length !== 1) return null;
  if (candidate === -1) return searchTarget(platform,item.next_query ?? item.query);
  const choice = matches[0];
  if (choice.status !== 'candidates' || !Array.isArray(choice.candidates)) return null;
  return productTarget(platform,choice.candidates[candidate]?.url);
}

async function openMarket(target) {
  const url=new URL(target);
  const platform=['JD','Taobao'].find(site=>productTarget(site,target) ||
    searchTarget(site,url.searchParams.get(site==='JD'?'keyword':'q'))===target);
  if (!platform) throw new Error('Unsupported marketplace destination');
  return launchDedicated(platform,target);
}

async function openMarketHome(platform) {
  if (platform!=='JD' && platform!=='Taobao') throw new Error('Unsupported marketplace');
  return launchDedicated(platform,platform==='JD'?'https://www.jd.com/':'https://www.taobao.com/');
}

// Only a local VisualTask can request this single launch page. No URL,
// browser selection, credential or control port is supplied by the model.
async function openVisualStart(port) {
  if (!Number.isInteger(port) || port<1024 || port>65535) throw new Error('Invalid visual review port');
  return launchDedicated('JD','http://127.0.0.1:'+port+'/start');
}

async function launchDedicated(platform,target) {
  const root = process.env.ZHIZAO_WEB_STATE ||
    path.join(process.env.LOCALAPPDATA, 'ZhizaoHarness', 'preflight', 'web');
  const {profile,executable}=await resolveBrowser(root,platform);
  // A user-initiated window follows the same policy as the read-only session.
  await new Promise((resolve,reject)=>{
    const child=childProcess.spawn(executable,['--user-data-dir='+profile,'--disable-sync','--new-window',target],
      {shell:false,stdio:'ignore',detached:true});
    child.once('error',reject);
    child.once('spawn',()=>{child.unref();resolve();});
  });
}

module.exports = { marketTarget, productTarget, purchaseTarget, openMarket, openMarketHome, openVisualStart };
