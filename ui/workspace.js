/* Workspace preferences and on-demand monitoring */
const workspaceDesk=(()=>{
 const dlg=document.createElement('dialog');dlg.className='hub';dlg.id='wsDesk';
 dlg.setAttribute('aria-label','Workspace and system monitor');
 dlg.innerHTML='<header><strong class="grow">Workspace</strong><button id="wsLayouts">Profiles</button><button id="wsStats">System monitor</button><button id="wsClose">Close</button></header><section></section><div id="wsNote" role="status"></div>';
 document.body.append(dlg);
 const page=dlg.querySelector('section'),note=$('wsNote');
 let generation=0,timers=[];
 function reset(){
  generation++;timers.forEach(clearTimeout);timers=[];note.textContent='';page.replaceChildren()
 }
 function node(parent,tag,label='',cls=''){
  const el=document.createElement(tag);el.textContent=label;el.className=cls;parent.append(el);return el
 }
 function button(parent,label,action,cls=''){
  const b=node(parent,'button',label,cls);b.onclick=action;return b
 }
 function row(parent){return node(parent,'div','','hrow')}
 function confirm(b,action){b.textContent='Confirm';b.onclick=action}
 async function profiles(){
  const seq=generation;
  node(page,'h2','Workspace profiles');
  node(page,'p','Save your current layout, theme, accent, panel sizes, inspector tabs and visible controls. Your model, chats and tool permissions stay the same.');
  const request=async(action,args={})=>{
   const result=await call('workspace',action,args);
   if(seq!==generation||!dlg.open)return;
   if(!result||result.error){note.textContent=result?.error||'Workspace unavailable.';return}
   return result
  };
  const position=row(page);
  node(position,'strong','Inspector position','grow');
  for(const left of [true,false])button(position,left?'Left':'Right',async()=>{
   if(await request('position',{left}))open('profiles')
  },left===!!S.inspector_left?'active':'');
  const create=row(page),name=node(create,'input','','grow');
  name.maxLength=60;name.placeholder='Profile name, e.g. Game development';name.setAttribute('aria-label','Profile name');
  async function save(name,replace=false){
   if(!name.trim()){note.textContent='Enter a profile name.';return}
   rememberUI();await saving;
   if(await request('save',{name,replace,theme:document.documentElement.dataset.theme,wide:document.body.classList.contains('bigPanel')})){
    open('profiles');note.textContent='Saved '+name
   }
  }
  const submit=button(create,'Save current layout',()=>save(name.value),'primary');
  name.onkeydown=e=>{if(e.key==='Enter')submit.click()};
  const r=await request('list');if(!r)return;
  if(!Object.keys(r.profiles).length)node(page,'small','Resize or rearrange your workspace, then give it a name to save it here.');
  for(const [label,x] of Object.entries(r.profiles)){
   const card=node(page,'article'),bar=row(card);
   node(bar,'strong',label,'grow');
   button(bar,'Apply',async()=>{
    await saving;
    const result=await request('apply',{name:label});if(!result)return;
    setupDesk(result.appearance);document.body.classList.toggle('bigPanel',!!S.wide_inspector);
    renderChrome();renderTools();renderPanel();deskResponsive();dlg.close();toast('Applied '+label)
   },'primary');
   button(bar,'Update',e=>confirm(e.target,()=>save(label,true)));
   button(bar,'Delete',e=>confirm(e.target,async()=>{if(await request('remove',{name:label}))open('profiles')}));
   node(card,'small',[x.appearance.layout||'Develop',x.appearance.theme,x.sidebar_collapsed?'Chat list hidden':'Chat list '+x.sidebar_width+' px',
    x.panel_open?'Inspector '+(x.inspector_left?'left':'right')+' · '+(x.wide_inspector?'wide':x.panel_width+' px'):'Inspector hidden'].join('  ·  '))
  }
 }
 function monitor(){
  const seq=generation,active=()=>seq===generation&&dlg.open;
  node(page,'h2','System monitor');
  node(page,'p','Runs while this view is open. The connection check reads the active server’s model list every 30 seconds. It sends no chat messages.');
  const card=node(page,'article'),bar=row(card),status=node(bar,'strong','Checking model list…','grow');
  const check=button(bar,'Check now',()=>probe()),detail=node(card,'small'),trend=node(card,'small');
  let last='',samples=[],scheduled;
  async function probe(){
   clearTimeout(scheduled);check.disabled=true;
   const r=await call('workspace','health',{});
   if(!active())return;
   check.disabled=false;
   status.textContent=r?.status||'Check unavailable';
   if(last!==r?.model){samples=[];last=r?.model}
   detail.textContent=[last,new Date().toLocaleTimeString(),r?.ms!=null?r.ms+' ms':''].filter(Boolean).join(' · ');
   samples.push(r?.status?.startsWith('Online')?r.ms+' ms':'—');samples=samples.slice(-6);
   trend.textContent='Recent checks   '+samples.join('   /   ');
   scheduled=setTimeout(probe,30000);timers[0]=scheduled
  }
  probe();
  node(page,'h3','This computer');
  node(page,'small','System-wide readings every 3 seconds. Remote model servers are excluded.');
  const grid=node(page,'div','','pair'),time=node(page,'small');
  function metric(name,pct,hint){
   const box=node(grid,'article');node(box,'strong',name+'   '+(pct==null?'Unavailable':pct+'%'));
   if(pct!=null){const progress=node(box,'progress');progress.max=100;progress.value=pct;progress.setAttribute('aria-label',name)}
   if(hint)node(box,'small',hint)
  }
  async function update(){
   const r=await call('workspace','resources',{});
   if(!active())return;
   grid.replaceChildren();
   if(!r||r.error){time.textContent='Resource readings unavailable.';return}
   metric('CPU',r.cpu);metric('RAM',r.ram,r.used+' / '+r.total+' GiB');
   for(const gpu of r.gpus){
    metric('GPU',gpu.load,gpu.name);
    const known=gpu.total&&gpu.used!=null;
    metric('VRAM',known?Math.round(100*gpu.used/gpu.total):null,known?gpu.used+' / '+gpu.total+' MiB':gpu.name)
   }
   if(!r.gpus.length)metric('GPU / VRAM',null,'Requires NVIDIA’s system utility or supported Linux graphics counters.');
   time.textContent='Updated '+new Date().toLocaleTimeString();
   timers[1]=setTimeout(update,3000)
  }
  update()
 }
 function open(tab){
  reset();if(!dlg.open)dlg.showModal();
  $('wsLayouts').classList.toggle('active',tab==='profiles');$('wsStats').classList.toggle('active',tab==='monitor');
  if(tab==='profiles')profiles();else monitor()
 }
 $('connection').onclick=$('wsStats').onclick=()=>open('monitor');
 $('wsLayouts').onclick=()=>open('profiles');$('wsClose').onclick=()=>dlg.close();
 dlg.onclose=()=>{if(!dlg.open)reset()};dlg.onkeydown=e=>e.stopPropagation();
 return open
})();

