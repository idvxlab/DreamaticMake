'use strict';
const home='https://www.jd.com/';
const rows=[
  {query:'微型电机 12V',link:'https://item.jd.com/2312.html',name:'直流电机',sku:'标准款',want:'12V',other:'24V',size:'20*30*40mm'},
  {query:'微型水泵 5V',link:'https://item.jd.com/5105.html',name:'微型水泵',sku:'小型款',want:'5V',other:'9V',size:'15*16*18mm'}
];
const list=row=>'https://search.jd.com/Search?keyword='+encodeURIComponent(row.query);
const pages=new Map([[home,'<div id="search"><input id="key" value="隐私" style="left:80px;width:200px">'+
  '<button style="left:310px">搜索</button></div><script>document.querySelector("button").onclick=()=>'+
  'location.assign("https://search.jd.com/Search?keyword="+encodeURIComponent(document.querySelector("input").value))</script>']]);
for(const [i,r] of rows.entries()){
  const x=100+i*300;
  pages.set(list(r),'<a style="left:'+x+'px" href="'+r.link+'?tracking=discard" target="_blank"><h3>'+
    r.name+' '+r.want+' 和 '+r.other+'</h3></a>');
  pages.set(r.link,'<h1>'+r.name+' '+r.sku+' '+r.other+'</h1><div class="skuPanel" data-group="规格">'+
    '<span class="skuItem" style="left:'+x+'px">'+r.sku+' '+r.want+'</span>'+
    '<span class="skuItem selected" style="left:'+(x+175)+'px">'+r.sku+' '+r.other+'</span></div>'+
    '<div id="description"><h4>'+r.want+'</h4><ul><li>工作电压：'+r.want+'</li><li>产品尺寸：'+r.size+'</li></ul>'+
    '<h4>'+r.other+'</h4><ul><li>工作电压：'+r.other+'</li><li>产品尺寸：25*30*40mm</li></ul></div>'+
    '<script>document.querySelector(".skuItem").onclick=e=>{document.querySelector(".selected").classList.remove("selected");'+
    'e.target.classList.add("selected");document.querySelector("h1").textContent="'+r.name+' "+e.target.innerText}</script>');
}
const html=body=>'<!doctype html><meta charset="utf-8"><style>body{font:20px/1.5 sans-serif}h1{font-size:22px}'+
  'input,button,a,.skuItem{position:absolute;top:90px;margin:0;height:40px;line-height:40px;font-size:20px}h3{margin:0}'+
  'button,.skuItem{width:130px}.selected{outline:2px solid red}#description{margin-top:120px}'+
  'aside{position:absolute;left:800px;top:490px;background:red;width:100px;height:68px}</style>'+body+'<aside>隐私</aside>';
module.exports={home,rows,pages,list,html};
