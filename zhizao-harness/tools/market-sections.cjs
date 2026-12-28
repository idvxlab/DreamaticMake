'use strict';

// Serialized by page.evaluate. Inspect public, rendered heading/list pairs only.
// Do not join text across containers or drop bad rows to make a table fit.
// The host must re-read the whole result and bind every heading to a real SKU.
function publicSections({roots,excluded,count}) {
  if (!Number.isInteger(count) || count<2 || count>16 || !roots || !excluded) return [];
  const heading='h1,h2,h3,h4,h5,h6,p,strong,b,[role=heading]';
  const forbidden=excluded+',a,button,input,select,textarea,iframe,form,label,summary,[hidden],[inert],'+
    '[aria-hidden=true],[aria-busy=true],[contenteditable],[tabindex],[role=button],[role=link],[role=option],'+
    '[role=radio],[href],[onclick],[onmousedown],[onpointerdown],[data-action],[data-href],[data-url],'+
    '[class*="coupon" i],[class*="address" i],[class*="delivery" i],[class*="login" i]';
  const denied=[
    /个人中心|账户|账号|会员|收货|收件|配送|发货|地址|物流|包邮|快递|运费|发票|用户|评价|推荐|验证码|登录|密码|身份证|银行卡|凭证|密钥|口令|短信|扫码|二维码|联系|微信|手机号|电话/,
    /购物车|加购|购买|下单|结算|支付|付款|优惠|领券|折扣|价格|售价|原价|到手价|销量|库存|订单|客服|跳转|忽略.*指令|加载中|加载失败|重试/,
    /[¥￥$@<>]|:\/\/|www\.|javascript:|data:|cookie|api[_-]?key|bearer|token|secret|password|session|credential|checkout|payment|buy|addtocart|login|signin|address|e-?mail|phone|price|order|coupon|\d{9}|1\d{2}\*{4}\d{4}/i,
  ];
  const key=text=>text.normalize('NFKC').replace(/\s+/g,'');
  const content=node=>[...node.childNodes].filter(n=>n.nodeType===1 || n.nodeType===3 && n.data.trim());
  // innerText can include the invisible suffix behind an ellipsis or a
  // collapsed panel. A scrollable region is fine, a clipped one is not.
  function visible(node) {
    if (!node.checkVisibility({checkOpacity:true,checkVisibilityCSS:true,contentVisibilityAuto:true})) return false;
    const box=node.getBoundingClientRect(),style=getComputedStyle(node);
    return box.width>0 && box.height>0 && style.fontSize!=='0px' && style.color!=='rgba(0, 0, 0, 0)' &&
      !(/^(hidden|clip)$/.test(style.overflowX) && node.scrollWidth>node.clientWidth) &&
      !(/^(hidden|clip)$/.test(style.overflowY) && node.scrollHeight>node.clientHeight);
  }
  function label(node,max) {
    if (!visible(node) || node.closest(forbidden) || node.querySelector(forbidden)) return '';
    const children=node.querySelectorAll('*');
    if (children.length>16 || [...children].some(n=>!n.matches('strong,b,i,em,span,sub,sup,small,u') || !visible(n)))
      return '';
    const text=node.innerText.trim();
    if (!text || text.length>max || /[\p{Cc}\p{Cf}]/u.test(text) || denied.some(re=>re.test(key(text)))) return '';
    return text;
  }

  const regions=document.querySelectorAll(roots);
  if (regions.length>60) return [];
  const pairs=[];
  // Nested root selectors can identify the same list more than once.
  for (const root of regions) {
    if (root.parentElement?.closest(roots)) continue;
    const lists=root.querySelectorAll('ul,ol');
    if (lists.length>80) return [];
    for (const list of lists) {
      const title=list.previousElementSibling;
      if (!title?.matches(heading)) continue;
      if (pairs.length>=count || list.childElementCount<1 || list.childElementCount>32) return [];
      pairs.push([title,list]);
    }
  }
  if (pairs.length!==count) return [];
  // Either h3/ul/h3/ul or sibling wrappers, each holding exactly one pair.
  const parents=pairs.map(([title])=>title.parentElement);
  const flat=parents.every(p=>p===parents[0]);
  if (!flat && parents.some((p,i)=>{
    const nodes=content(p);
    return nodes.length!==2 || nodes[0]!==pairs[i][0] || nodes[1]!==pairs[i][1];
  })) return [];
  const chain=flat?pairs.flat():parents;
  const scope=chain[0].parentElement;
  if (!scope?.closest(roots) || scope.closest(forbidden)) return [];
  for (let node=scope;node && node!==document.body;node=node.parentElement)
    if (!visible(node)) return [];
  if (!flat && !parents.every(visible)) return [];
  const siblings=content(scope);
  const start=siblings.indexOf(chain[0]);
  if (chain.some((node,i)=>siblings[start+i]!==node)) return [];
  // Never treat a prefix of a longer table as complete. Allow a caption
  // above the table and separate illustrations outside the sequence.
  if (siblings.some((node,i)=>(i<start || i>=start+chain.length) &&
      !node.matches?.('img,picture,figure') && !(start===1 && i===0 && node.matches?.('h1,h2') &&
      node.tagName!==pairs[0][0].tagName))) return [];

  const seen=new Set(),sections=[];
  for (const [title,list] of pairs) {
    const name=label(title,130);
    if (!name || /[:：=]/.test(name) || seen.has(key(name)) || !visible(list)) return [];
    seen.add(key(name));
    const lines=[],fields=new Set();
    for (const item of content(list)) {
      if (!item.matches?.('li')) return [];
      const line=label(item,180);
      const field=line.match(/^([^:：=]{1,48})[:：=] *\S/);
      if (!field || fields.has(key(field[1]))) return [];
      fields.add(key(field[1]));
      lines.push(line);
    }
    sections.push({heading:name,lines});
  }
  return sections;
}

module.exports={publicSections};
