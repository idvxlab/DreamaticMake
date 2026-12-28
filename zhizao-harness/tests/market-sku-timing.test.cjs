'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {reviewVariants}=require('../tools/market-sku.cjs');

// Fake the isolated controls *after* inspect() and advance a virtual clock.
// This exercises the exact last two readback frames without a real browser.
function fixture({ready=0,signal=false,kept=false,decide,advance,detailWait}={}) {
  const product={url:'https://item.taobao.com/item.htm?id=71',title:'联轴器'};
  const s={url:product.url,frame:-1,events:[],clicks:[],blocked:false};
  const option=(name,label,value,selected=false)=>({kind:'option',name,label,value:String(value),
    selected,source:'',selector:'#v'+value,point:{x:value,y:10},busy:false});
  s.short=option('型号','短款',71,!kept);
  s.long=option('型号','长款',72,kept);
  s.pack=option('包装','含插头',81);
  s.items=[s.short,s.long];
  const loading={...option('型号','正在加载',91),kind:'signal'};
  const page={
    url:()=>s.url,
    async $$(selector) {
      const items=[...s.items];
      if (signal && s.frame>=0 && s.frame<ready) items.push(loading);
      return items.map(item=>({
        async evaluate(){return item.removed?null:{...item};},
        async dispose(){},async scrollIntoViewIfNeeded(){}
      }));
    },
    async screenshot(){return null;},
    async waitForTimeout(ms) {
      if (ms!==300) return;
      if (s.frame>=0) {
        s.frame++;
        if (s.frame===ready) {s.short.selected=false;s.long.selected=true;}
      }
      advance?.(s);
    },
    mouse:{async click(x) {
      s.clicks.push(x);
      if (x===72) {
        s.frame=0;
        if (!ready) {s.short.selected=false;s.long.selected=true;}
      } else if (x===81) s.pack.selected=true;
      else assert.fail('unexpected click');
    }}
  };
  s.run=()=>reviewVariants(page,{detailWait,async guard(){
    if (s.blocked) throw Object.assign(new Error('verification'),{cua:'verification_required'});
  }},product,async(_,event)=>{
    s.events.push(event);
    if (event.stage==='sku') return 0;
    decide?.(event,s);
    return event.group==='型号'?1:0;
  });
  return s;
}

for (const ready of [46,47]) test('目标款式在第 '+(ready+1)+' 帧才回显，补足三帧确认且不重击',async()=>{
  const s=fixture({ready,signal:true});
  const out=await s.run();
  assert.equal(out.selected,'长款');
  assert.equal(out.sku.status,'confirmed');
  assert.equal(s.frame,ready+2);
  assert.deepEqual(s.clicks,[72]);
  assert.deepEqual(s.events.map(e=>e.stage),['variant','sku']);
});

test('没有加载提示也等待旧高亮切换，但不无限轮询',async()=>{
  for (const ready of [32,100]) {
    const s=fixture({ready});
    const out=await s.run();
    assert.equal(out.sku.status,ready===32?'confirmed':'unconfirmed');
    assert.equal(out.selected,ready===32?'长款':'');
    assert.equal(s.frame,ready===32?34:47);
    assert.deepEqual(s.clicks,[72]);
  }
});

test('仅原款仍可辨认时继续等旧高亮，换号换图或取消选项都不复用决定',async()=>{
  for (const mode of ['delay','identity','image','removed','duplicate']) {
    const s=fixture({ready:120,detailWait:{},advance(s){
      if(s.frame!==46)return;
      if(mode==='identity')s.long.value='782';
      if(mode==='image')s.long.source='different.png';
      if(mode==='removed')s.items.pop();
      if(mode==='duplicate')s.items.push({...s.long,value:'782'});
    }});
    const out=await s.run();
    assert.equal(out.awaitingReadback,mode==='delay');
    assert.equal(out.sku.status,'unconfirmed');
    assert.equal(out.selected,'');
    assert.equal(out.discardDetails,true);
    assert.deepEqual(s.clicks,[72]);
  }
});

test('补充确认期间换号或恢复加载，禁止采信短暂高亮',async()=>{
  for (const busy of [false,true]) {
    const s=fixture({ready:47,signal:true,advance(s){
      if (s.frame===48) {
        if (busy) s.long.busy=true;
        else s.long.value='777';
      }
    }});
    const out=await s.run();
    assert.equal(out.selected,'');
    assert.equal(out.sku.status,busy?'loading':'unconfirmed');
    assert.equal(out.discardDetails,true);
    assert.deepEqual(s.clicks,[72]);
  }
});

for (const kept of [false,true]) test('模型选款期间追加规格组，保留原决定并复核新组 '+(kept?'已选':'未选'),async()=>{
  const s=fixture({kept,decide(e,s){if (e.group==='型号') s.items.push(s.pack);}});
  const out=await s.run();
  assert.equal(out.selected,'型号=长款 | 包装=含插头');
  assert.deepEqual(out.sku.actions,[kept?'kept':'clicked','clicked']);
  assert.deepEqual(s.events.map(e=>e.group),['型号','包装']);
  assert.deepEqual(s.events[1].previous,[{name:'型号',selected:'长款'}]);
  assert.deepEqual(s.clicks,kept?[81]:[72,81]);
});

for (const mode of ['identity','image','overlay','replaced','purchase','gate','url','reordered','newOption'])
  test('异步追加规格期间仍拦截 '+mode,async()=>{
    const s=fixture({decide(e,s){
      s.items.push(s.pack);
      if (mode==='reordered') s.items.reverse();
      if (mode==='newOption') s.items.push({...s.long,label:'超长',value:'73',selector:'#v73'});
    },advance(s){
      if (mode==='identity') s.long.value='777';
      if (mode==='image') s.long.source='different.png';
      if (mode==='overlay') s.long.point=null;
      if (mode==='replaced') {s.items[1]={...s.long};s.long.removed=true;}
      if (mode==='purchase') s.long.removed=true; // inspect() rejects transaction controls.
      if (mode==='gate') s.blocked=true;
      if (mode==='url') s.url+='&different';
    }});
    await assert.rejects(s.run(),err=>err.cua===(mode==='gate'?'verification_required':'cua_target_changed'));
    assert.deepEqual(s.clicks,[]);
  });
