'use strict';
// Shared exclusively by isolated browser tests. No remote marketplace access.
const path=require('node:path'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process'),{createInterface}=require('node:readline');
const home='https://www.jd.com/',term='微型电机 12V';
const list='https://search.jd.com/Search?keyword='+encodeURIComponent(term),item='https://item.jd.com/2312.html';
const docs={
  [home]:'<div id="search"><input id="key" style="left:80px;width:200px" value="隐私"><button style="left:310px">搜索</button></div>'+
    '<script>document.querySelector("button").onclick=()=>location.assign("https://search.jd.com/Search?keyword="+encodeURIComponent(document.querySelector("input").value))</script>',
  [list]:'<a href="'+item+'?tracking=1" target="_blank"><h3>微型电机 12V 和 24V</h3></a>',
  [item]:'<h1>直流电机 标准款 24V</h1><div class="skuPanel" data-group="规格"><span class="skuItem">标准款 12V</span>'+
    '<span class="skuItem selected" style="left:280px">标准款 24V</span></div>'+
    '<div id="description"><h4>12V</h4><ul><li>工作电压：12V</li><li>产品尺寸：20*30*40mm</li></ul>'+
    '<h4>24V</h4><ul><li>工作电压：24V</li><li>产品尺寸：25*30*40mm</li></ul></div>'+
    // Old 24V data remains stable without a loading marker. The control then
    // changes before the title and corresponding 12V section are ready.
    '<script>window.variantClicks=0;document.querySelector(".skuItem").addEventListener("click",e=>{'+
    'window.variantClicks++;setTimeout(()=>{document.querySelector(".selected").classList.remove("selected");'+
    'e.target.classList.add("selected");setTimeout(()=>document.querySelector("h1").textContent="直流电机 "+e.target.innerText,500);'+
    '},1400)})</script>'
};
const html=body=>'<!doctype html><meta charset="utf-8"><style>body{font:20px/1.5 sans-serif}h1{font-size:22px}'+
  'input,button,a,.skuItem{position:absolute;left:100px;top:90px;margin:0;height:40px;line-height:40px;font-size:20px}h3{margin:0}'+
  'button,.skuItem{width:130px}.selected{outline:2px solid red}#description{margin-top:120px}'+
  'aside{position:absolute;left:800px;top:490px;background:red;width:100px;height:68px}</style>'+
  body+'<aside>隐私</aside>';
const alternate='https://item.jd.com/2512.html';
// A sole selected option has a name distinct from the technical section.
// The item number witnesses the page identity, not a model or a quoted spec.
const gridRows=[
  ['品牌','试验样品','商品编号','2312'],['货号','876543210111','额定电流','1A'],
  ['额定功率','1 W','产品类型','1'],['扭矩','1','定位精度','1'],
  ['额定转速','1','相数','1相'],['类别','伺服电机'],['包装清单','暂无']
];
const gridPages={
  [home]:docs[home],[list]:'<a href="'+item+'"><h3>微型电机 12V</h3></a>',
  [item]:'<style>#description,table{width:660px}#description{font:16px/26px sans-serif}'+
    'h2{font-size:20px;line-height:30px;margin:0}table{border-spacing:0}th,td{width:158px;padding:2px;text-align:left}</style>'+
    '<h1>微型直流电机 默认</h1><div class="skuPanel" data-group="规格">'+
    '<span class="skuItem selected" data-sku="2312">默认</span></div>'+
    '<section id="description"><h2>商品详情</h2><table><tbody>'+
    gridRows.map(row=>'<tr>'+row.map((value,i)=>i%2?'<td>'+value+'</td>':'<th>'+value+'</th>').join('')+'</tr>').join('')+
    '</tbody></table></section><script>window.clicks=0;document.addEventListener("click",()=>window.clicks++)</script>'
};
const otherProducts={
  [home]:docs[home],
  [list]:'<a href="'+item+'"><h3>直流电机 多款可选</h3></a>'+
    '<a href="'+alternate+'" style="top:190px"><h3>微型电机 12V</h3></a>',
  [item]:docs[item].replaceAll('12V','36V'),
  [alternate]:docs[item].replaceAll('24V','6V').replace('标准款 6V</h1>','标准款 12V</h1>')
    .replace('skuItem selected','skuItem').replace('skuItem">标准款 12V','skuItem selected">标准款 12V')
};
// Keep both listings stable. Whichever route is opened first serves the
// independently numbered grid; the other serves the preselected 12V SKU.
// Both routes then keep their identities, including after a model back.
function gridComparison() {
  let opened;
  const details=url=>{
    opened??=url;
    return url===opened?gridPages[item].replaceAll('2312',new URL(url).pathname.slice(1,-5)):
      otherProducts[alternate];
  };
  return {
    [home]:docs[home],
    [list]:'<a href="'+item+'?tracking=1"><h3>微型电机 12V 直流电机</h3></a>'+
      '<a href="'+alternate+'?tracking=2" style="top:190px"><h3>直流微型电机 12V</h3></a>',
    get [item](){return details(item);},get [alternate](){return details(alternate);}
  };
}
// Switching an option on JD may load a different item number. Its title
// catches up after the highlight, and the new table starts below the fold.
const sibling='https://item.jd.com/6512.html';
const variantDetail=docs[item].split('<script>')[0]
  .replace('class="skuItem"','class="skuItem" data-sku="6512"')
  .replace('class="skuItem selected"','class="skuItem selected" data-sku="2312"');
const siblingPages={
  [home]:docs[home],[list]:docs[list],
  [item]:variantDetail.replace('20*30*40mm','18*35*40mm')+
    '<script>document.querySelector(".skuItem").addEventListener("click",()=>'+
    'setTimeout(()=>location.assign("'+sibling+'"),750))</script>',
  [sibling]:variantDetail+
    '<style>h1,.skuItem{position:fixed}#description{position:absolute;top:640px;margin:0}</style>'+
    '<script>setTimeout(()=>{const option=document.querySelector(".skuItem");'+
    'document.querySelector(".selected").classList.remove("selected");option.classList.add("selected");'+
    'setTimeout(()=>document.querySelector("h1").textContent="直流电机 "+option.innerText,950)},650)</script>'
};
async function host(t,retain,rejected,real,premature,cross,variantUrl,options={}) {
  const python=process.env.ZHIZAO_PYTHON||path.join(process.env.LOCALAPPDATA,'ZhizaoHarness','preflight','cad-env','Scripts','python.exe');
  const script=options.power?'visual_power_host.py':options.batch?'visual_batch_host.py':'visual_extension_host.py';
  const child=spawn(python,['-X','utf8','-B',path.join(__dirname,script),
    ...options.delisted?['--delisted']:[],
    ...options.unloaded?['--unloaded']:[],
    ...options.single?['--single',options.single]:[],
    ...options.compareGrid?['--compare-grid']:[],
    ...options.distant?['--distant']:[],
    ...options.groups?['--groups']:[],
    ...options.continuous?['--continuous']:[],
    ...retain?['--retain']:[],...rejected?['--reject']:[],...real?['--real-model']:[],
    ...premature?['--premature']:[],...cross?['--cross-item']:[],...variantUrl?['--variant-url']:[],...options.slow?['--slow']:[],...options.native?['--native']:[]],
    {windowsHide:true,stdio:['ignore','pipe','pipe'],env:{...process.env,ZHIZAO_LIVE_RESEARCH:'0'}});
  t.after(()=>{if (child.exitCode==null) child.kill();});
  let errors='',ready;
  const started=new Promise(resolve=>{ready=resolve;});
  const lines=[];
  createInterface({input:child.stdout}).on('line',l=>{const data=JSON.parse(l);if(data.port)ready(data.port);else lines.push(data);});
  child.stderr.on('data',s=>errors+=s.toString());
  const closed=new Promise((resolve,reject)=>{
    child.on('error',reject);child.on('close',code=>{ready(null);resolve({code,lines,errors});});
  });
  const port=await started;
  assert.ok(port,errors);
  return {base:'http://127.0.0.1:'+port,closed,lines};
}
module.exports={home,list,item,docs,html,alternate,otherProducts,sibling,siblingPages,gridPages,gridComparison,host};
