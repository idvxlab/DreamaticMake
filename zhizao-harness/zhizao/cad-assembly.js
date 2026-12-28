// Offline M1 controls. CAD meshes always stay in the assembly coordinate system.
fitting=(()=>{
  const plan=data.walkthrough,steps=plan?.steps||[],tools=[],zero=[0,0,0];
  const home={bounds,high,center,diameter},buttons=new Map();
  let index=-1,current=null,visible=null,progress=1,start=null,autoRun=false,follow=true;
  let originalView,route;
  const controls={},saved=new Map();
  const cross=(p,q)=>p.map((_,k)=>p[(k+1)%3]*q[(k+2)%3]-p[(k+2)%3]*q[(k+1)%3]);
  function entryRoute(step){
    const vector=v=>Array.isArray(v)&&v.length===3&&v.every(Number.isFinite);
    if(step?.kind!=='place'||!vector(step.entry_mm)||!vector(step.offset_mm))return null;
    // Both positions are displacements from the assembled pose, in world axes.
    const first=step.entry_mm.map((v,k)=>v-step.offset_mm[k]);
    const a=Math.hypot(...first),b=Math.hypot(...step.offset_mm);
    if(!a)return null;
    const path={turn:a/(a+b),axis:b?step.offset_mm:first};
    if(!b)return path;
    // A view oblique to the path plane keeps both legs visible, including the turn.
    const u=first.map(v=>v/a),v=step.offset_mm.map(d=>d/b),n=cross(u,v),length=Math.hypot(...n);
    if(length>1e-6){
      const sign=n[0]-n[1]+n[2]>=0?1:-1;
      path.view=n.map((d,k)=>sign*d/length+.6*(u[k]+v[k]));
    }
    return path;
  }
  const duration=()=>current.tool?2200:route?2600:1350;
  function toolMesh(tool,i){
    const {at,axis:a,length,radius,inner_radius:bore=0}=tool;
    const d=cross(a,Math.abs(a[2])<.9?[0,0,1]:[1,0,0]),u=d.map(x=>x/Math.hypot(...d)),v=cross(a,u);
    const vertices=[],faces=[],n=40;
    for(let j=0;j<n;j++){
      const t=j*2*Math.PI/n;
      for(const [z,r] of [[0,radius],[length,radius],[length,bore],[0,bore]])
        vertices.push(at.map((x,k)=>x+z*a[k]+r*(Math.cos(t)*u[k]+Math.sin(t)*v[k])));
      for(let k=0;k<4;k++){
        if(!bore&&k===2)continue;
        const m=4*j,l=4*((j+1)%n),h=(k+1)%4;
        faces.push([m+k,l+k,l+h],[m+k,l+h,m+h]);
      }
    }
    return {toolStep:i,vertices,faces,color:'#ee8725',stage:1,approach:zero};
  }
  steps.forEach((step,i)=>{if(step.tool)tools.push(toolMesh(step.tool,i))});
  function extent(){
    if(!current){({bounds,high,center,diameter}=home);return}
    bounds=[Infinity,Infinity,Infinity]; high=[-Infinity,-Infinity,-Infinity];
    for(const part of renderParts){
      const tool=part.toolStep===index;
      if(!tool&&!visible.has(part.id))continue;
      const moving=!tool&&current.moving.includes(part.id);
      const delta=tool?current.tool.axis.map(v=>v*current.tool.withdrawal_mm):
        moving&&current.offset_mm||zero;
      const entry=moving&&route?current.entry_mm:zero;
      for(const v of part.vertices)for(let k=0;k<3;k++){
        bounds[k]=Math.min(bounds[k],v[k],v[k]+delta[k],v[k]+entry[k]);
        high[k]=Math.max(high[k],v[k],v[k]+delta[k],v[k]+entry[k]);
      }
    }
    center=bounds.map((lo,k)=>(lo+high[k])/2);
    diameter=Math.hypot(...bounds.map((lo,k)=>high[k]-lo));
  }
  function shift(part){
    if(part.toolStep!==undefined){
      if(part.toolStep!==index)return null;
      // Approach, pause at the working face, then withdraw on the same axis.
      const distance=current.tool.withdrawal_mm*Math.max(0,Math.abs(progress-.5)*2.5-.25);
      return current.tool.axis.map(d=>d*distance);
    }
    if(!current)return zero;
    if(!visible.has(part.id))return null;
    if(!current.moving.includes(part.id)||!current.offset_mm||progress===1)return zero;
    if(route&&progress<route.turn){
      const t=progress/route.turn;
      return current.entry_mm.map((d,k)=>d+(current.offset_mm[k]-d)*t);
    }
    const remaining=route?(1-progress)/(1-route.turn):1-progress;
    return current.offset_mm.map(d=>d*remaining);
  }
  function playLabel(){
    controls.play.textContent=autoRun?'暂停演示':'连续演示';
    controls.play.setAttribute('aria-pressed',String(autoRun));
  }
  function select(n,play=false){
    if(index<0){
      originalView={yaw,pitch};
      for(const p of data.parts)saved.set(p,p.hidden);
    }
    index=n;current=steps[index]||null;autoRun=!!(play&&current&&!current.hold);
    route=entryRoute(current);
    resetMotion();section=1;
    const cut=document.querySelector('[aria-label="水平剖切高度"]');
    if(cut){cut.value='100';cut.oninput()}
    controls.open.hidden=!!current;
    controls.group.hidden=!current;
    $('motion').hidden=!!current||!motion;
    $('heading').hidden=$('instruction').hidden=!!current;
    visible=current?new Set(current.overview||[...current.installed,...current.moving,...(current.part?[current.part]:[])]):null;
    for(const [part,b] of buttons){
      b.hidden=!!current&&!visible.has(part.id);
      b.classList.toggle('activePart',!!current?.focus.includes(part.id));
      part.hidden=current?false:saved.get(part);
      b.setAttribute('aria-pressed',String(!part.hidden));
    }
    extent();
    if(!current)({yaw,pitch}=originalView);
    else if(follow&&route?.view){
      const [x,y,z]=route.view;
      yaw=Math.atan2(-x,-y);pitch=Math.atan2(z,Math.hypot(x,y));
    }else if(follow){
      const entry=current.tool?.axis||route?.axis||current.offset_mm||current.view_from;
      if(entry){
        const [x,y,z]=entry,h=Math.hypot(x,y);
        // Look from the entry side, with a slight oblique view so that
        // axial movement and hidden fasteners don't collapse into a dot.
        yaw=h>1e-6?Math.atan2(-x,-y)+.58:-.8;
        pitch=h>1e-6?Math.max(-1.06,Math.min(1.06,Math.atan2(z,h)+.31)):Math.sign(z)*.86;
      }else({yaw,pitch}=originalView);
    }
    if(current){
      controls.pick.value=String(index);
      controls.prev.disabled=index===0;controls.next.disabled=index===steps.length-1;
      controls.action.textContent=current.action;
      controls.notes.replaceChildren();
      for(const note of current.notes){
        const li=document.createElement('li');li.textContent=note;controls.notes.append(li);
      }
      controls.details.hidden=!current.notes.length;controls.details.open=!!current.hold;
      controls.schedule.replaceChildren();
      controls.schedule.hidden=!current.schedule?.length;
      if(current.schedule?.length){
        const head=controls.schedule.createTHead().insertRow();
        for(const name of ['顺序','程序','操作','外电及执行器接点']){
          const cell=document.createElement('th');cell.scope='col';cell.textContent=name;head.append(cell);
        }
        const body=controls.schedule.createTBody();
        let previous,group;
        current.schedule.forEach(([program,action,contacts],i)=>{
          const row=body.insertRow();
          row.insertCell().textContent=String(i+1);
          if(previous!==program){
            group=row.insertCell();group.textContent=program;previous=program;
          }else group.rowSpan++;
          row.insertCell().textContent=action;row.insertCell().textContent=contacts;
        });
      }
      controls.tag.textContent='r'+String(plan.revision).padStart(3,'0')+' · '+
        (current.bench?'机外预装':current.kind==='checkpoint'?'现场复核':'机内试装')+
        (current.tool?' · 橙色为操作空间':'')+(current.hold?' · 请先核对手册':'');
      const moving=!!(current.tool||current.offset_mm);
      controls.scrub.hidden=controls.repeat.hidden=!moving;
      controls.turn.hidden=!route||route.turn===1;
      progress=moving?0:1;controls.scrub.value=String(progress*100);
      start=performance.now();playLabel();
    }else{start=null}
    request();
  }
  function tick(now){
    if(start===null||!current)return;
    const elapsed=now-start,ms=duration();
    if(current.offset_mm||current.tool){
      progress=Math.max(0,Math.min(1,elapsed/ms)); controls.scrub.value=String(progress*100);
    }
    if(autoRun&&elapsed>=Math.max(3000,ms+1100)){
      if(index+1<steps.length){select(index+1,true);return}
      autoRun=false;playLabel();
    }
    if(autoRun||progress<1)request();else start=null;
  }
  function mount(){
    const css=document.createElement('style');
    css.textContent='html,body{background:#f3f6f6;color:#233537}main{padding:10px 15px}main>h1,main>small,section>.controls{display:none}'+
      '#motion .controls{display:flex;gap:6px 12px;font-size:14px}#motion[hidden],[hidden]{display:none!important}'+
      '#trigger-note{color:#4c6263;margin:6px 0 0}#position{font-variant-numeric:tabular-nums}#slider{vertical-align:middle}'+
      'canvas{height:clamp(170px,calc(100vh - 209px),680px)}h2{font-size:16px;margin:0}p,li{font-size:13px}section{padding:9px 0}'+
      'button,select{display:inline-flex;align-items:center;gap:6px;margin:2px 5px 0 0;padding:4px 8px;color:#183d40;'+
      'background:white;border:1px solid #ced9d8;border-radius:6px;font:13px/1.4 system-ui,sans-serif}'+
      'button i{width:10px;height:10px;border-radius:50%}button[aria-pressed=false] i,button[aria-pressed=false] span{opacity:.45}'+
      'button[aria-pressed=false] span{text-decoration:line-through}button:hover{border-color:#187f91}'+
      'button.activePart{border-color:#187f91;background:#e1f1f1}button.primary{background:#14696c;color:#fff;border-color:#14696c}'+
      '#fitGuide{margin-top:7px}#fitGuide select{max-width:100%;width:100%;font-size:14px;font-weight:600}'+
      '#fitGuide summary{cursor:pointer;color:#126b70;font-size:13px}#fitGuide ul{padding-left:19px;margin:4px 0}'+
      '#fitGuide table{font-size:12px;border-collapse:collapse;width:100%;margin:8px 0;overflow-wrap:anywhere}'+
      '#fitGuide td,#fitGuide th{padding:5px;border-bottom:1px solid #d3e0df;text-align:left}#fitGuide th{background:#e3eeec}'+
      '#fitGuide td[rowspan]{font-family:monospace;color:#135961;max-width:145px}#fitGuide th:first-child{min-width:37px}'+
      '#fitGuide input{width:100%;margin:5px 0}#fitGuide small{font-size:12px}body:has(#fitGuide:not([hidden])) canvas{height:clamp(160px,calc(100vh - 297px),610px)}';
    document.head.append(css);
    const el=(tag,parent,text='')=>{const node=document.createElement(tag);node.textContent=text;parent.append(node);return node};
    const button=(parent,text,click)=>{const b=el('button',parent,text);b.onclick=click;return b};
    const legend=el('div',$('instruction').parentNode);
    for(const p of data.parts){
      const b=button(legend,'',()=>{p.hidden=!p.hidden;b.setAttribute('aria-pressed',String(!p.hidden));request()});
      el('i',b).style.background=p.color;el('span',b,p.name);
      b.title=p.id;b.setAttribute('aria-pressed','true');buttons.set(p,b);
    }
    if(!steps.length)return;
    const bar=canvas.previousElementSibling;
    const camera=button(bar,'自动视角',()=>{
      follow=!follow;camera.textContent=follow?'自动视角':'保留视角';
      camera.setAttribute('aria-pressed',String(follow));
      if(follow&&current)select(index);
    });
    camera.title='按装入方向调整视角，或保留手动旋转的角度';
    camera.setAttribute('aria-pressed','true');
    controls.open=button(bar,'分步试装 · '+steps.length+' 步',()=>select(0));
    controls.open.id='fitOpen';controls.open.className='primary';bar.prepend(controls.open);
    const group=controls.group=el('div',canvas.parentNode);group.id='fitGuide';group.hidden=true;canvas.after(group);
    controls.tag=el('small',group);
    const pick=controls.pick=el('select',group);pick.setAttribute('aria-label','试装步骤');
    steps.forEach((s,i)=>{el('option',pick,(i+1)+' / '+steps.length+'　'+s.title).value=String(i)});
    pick.onchange=()=>select(Number(pick.value));
    const scrub=controls.scrub=el('input',group);scrub.type='range';scrub.max='100';scrub.step='.1';
    scrub.setAttribute('aria-label','本步行程');
    function seek(t){
      start=null;autoRun=false;playLabel();progress=t;scrub.value=String(t*100);request();
    }
    scrub.oninput=()=>seek(Number(scrub.value)/100);
    controls.prev=button(group,'上一步',()=>select(index-1));
    controls.next=button(group,'下一步',()=>select(index+1));controls.next.className='primary';
    controls.repeat=button(group,'重放本步',()=>select(index));
    controls.turn=button(group,'查看转折点',()=>seek(route.turn));
    controls.play=button(group,'连续演示',()=>{
      if(autoRun){autoRun=false;start=null;playLabel()}
      else if(index===steps.length-1&&(!route||progress===1||current.hold))select(0,true);
      else if(current.hold)select(index+1,true);
      else{autoRun=true;start=performance.now()-progress*duration();playLabel();request()}
    });
    button(group,'返回总装',()=>select(-1));
    controls.action=el('p',group);controls.action.setAttribute('aria-live','polite');
    controls.details=el('details',group);el('summary',controls.details,'本步操作与注意事项');
    controls.notes=el('ul',controls.details);
    controls.schedule=el('table',controls.details);controls.schedule.setAttribute('aria-label','空载验证的接线顺序');
    el('small',group,plan.scope);
  }
  return {tools,tick,shift,mount};
})();
