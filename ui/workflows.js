/* Project workflows share the Agents panel's transcript, approvals and change viewer. */
(function(){
 const dlg=$('flows'), page=$('flowPage'), bar=$('flowBar'), status=$('flowStatus'), E=pEsc;
 const tabs=['Builder','Activity','Messages','History','Models & automation'];
 let data,cid,draft,tab=0,selected='',detail=0,timer,loading=false,version=0,pending=false;
 const el=k=>$('wf'+k);
 const btn=(k,t,primary=false)=>'<button id="wf'+k+'" class="'+(primary?'primary':'')+'">'+E(t)+'</button>';
 const click=(k,f)=>{if(el(k))el(k).onclick=f};
 const row=s=>'<div class="hrow">'+s+'</div>',pair=s=>'<div class="pair">'+s+'</div>';
 const box=s=>'<div class="flowCard">'+s+'</div>';
 const label=(t,s)=>'<label>'+E(t)+s+'</label>';
 const input=(k,v,type='text')=>'<input id="wf'+k+'" type="'+type+'" value="'+E(v)+'" '+(type==='number'?'min="0"':'')+'>';
 const select=(k,values,v)=>'<select id="wf'+k+'">'+Object.entries(values).map(([id,t])=>'<option value="'+E(id)+'"'+(id===v?' selected':'')+'>'+E(t)+'</option>').join('')+'</select>';
 const elapsed=s=>s.started?Math.max(0,Math.round((s.ended||Date.now()/1000)-s.started))+'s':'—';
 const current=()=>[data.run,...data.history].find(x=>x&&x.id===selected)||data.run||data.history[0];
 const chip=s=>'<span class="wfState" data-state="'+E(s)+'">'+E(s)+'</span>';
 const note=t=>status.textContent=t;
 const field=(id,obj,k)=>{el(id).oninput=()=>obj[k]=el(id).value};
 const stamp=x=>new Date(x.started*1000).toLocaleString();
 function agentPanel(){
   dlg.close();
   if(!S.panel_open)$('panelBtn').click();
   openPanelTab('agents');
 }
 function preset(key){
   const team=data.teams[key.slice(2)], first=Object.keys(data.models)[0]||'';
   const goal=draft?.goal||'';
   draft=key.startsWith('c:')?JSON.parse(JSON.stringify(team)):{
    name:key.slice(2),parallel:2,minutes:0,limit:0,tokens:0,steps:data.templates[key.slice(2)].map(([role,after],j)=>({
      role,after:[...after],instructions:'',model:role==='Reviewer'&&j===1&&key==='p:Multi-model review'?'':first
    }))};
   draft.goal=goal;draft.key=key;
 }
 function render(reset=true){
   const top=page.scrollTop;
   bar.innerHTML=tabs.map((t,i)=>'<button class="'+(tab===i?'active':'')+'">'+t+(i===1&&data.run?' •':'')+'</button>').join('');
   [...bar.children].forEach((b,i)=>b.onclick=()=>{tab=i;selected='';detail=0;render()});
   $('flowProject').textContent=data.project||'Current chat';
   [builder,activity,messages,history,access][tab]();
   page.scrollTop=reset?0:top;
 }
 async function checkModels(manual=false){
   const choices=data?.access?.choices;
   if(!choices?.some(x=>x.enabled))return;
   const v=version;
   function paint(results){
     choices.forEach((x,i)=>{
       x.status=!x.enabled?'Disabled':results.get(x.id)||'Availability unknown';
       if(el('Health'+i))el('Health'+i).textContent=x.status;
     });
     paintModels();
     if(el('Probe')){
       el('Probe').disabled=data.checking||!!el('Changed')?.textContent;
       el('Probe').textContent=data.checking?'Checking…':'Check enabled models';
     }
   }
   data.checking=true;
   paint(new Map(choices.map(x=>[x.id,'Checking…'])));
   let result;
   try{result=await call('workflows','probe',{cid})}catch{}
   if(v!==version||!dlg.open)return;
   data.checking=false;
   paint(new Map((result?.access?.choices||[]).map(x=>[x.id,x.status])));
   if(manual)note(result?.error||(!result?.access?'Availability unknown.':'Model checks complete. Availability can change.'));
 }
 async function load(a='get',args={},next=tab){
   if(pending)return;
   pending=true;const v=++version;
   note(a==='start'?'Starting workflow…':'Loading…');
   const r=await call('workflows',a,{...args,cid});
   if(v!==version)return;
   pending=false;
   if(!r||r.error||r.cancelled){note(r?.error||(r?.cancelled?'Declined. No workflow started.':'Workflow data unavailable.'));return}
   data={...r,access:r.access&&{...r.access,choices:r.access.choices.map(x=>({...x}))}};
   if(!draft)preset('p:'+Object.keys(data.templates)[0]);
   if(a==='save')draft.key='c:'+draft.name.trim();
   if(a==='delete')preset('p:'+Object.keys(data.templates)[0]);
   if(a==='start'||a==='recover')selected=r.run?.id||'';
   if(a==='preferences'&&!draft.goal&&draft.key?.startsWith('p:'))preset(draft.key);
   tab=next;render();
   if(a==='preferences')checkModels();
   note(({preferences:'Workflow preferences saved.',probe:'Model checks complete. Availability can change.',recover:'Continuing review.',save:'Team saved. The task stays in this chat.',delete:'Team removed.',start:'Workflow started. You can close this window.',stop:'Workflow stopped.'})[a]||'Open Agents for permissions, messages and proposed changes.');
 }
 $('flowOpen').onclick=async()=>{
   if(cid!==S.current){draft=null;selected='';detail=0}
   cid=S.current;data=null;page.innerHTML='';bar.innerHTML='';dlg.showModal();
   await load('get',{},S.workflow?1:0);
   if(!dlg.open)return;
   checkModels();
   clearInterval(timer);timer=setInterval(poll,1100);
 };
 $('flowClose').onclick=()=>dlg.close();
 $('flowAgents').onclick=agentPanel;
 dlg.addEventListener('keydown',e=>e.stopPropagation());
 dlg.onclose=()=>{version++;pending=false;clearInterval(timer)};
 async function poll(){
   if(!data||pending||loading||!dlg.open||!data.run)return;
   loading=true;const v=version;
   const r=await call('workflows','poll',{cid});
   loading=false;if(v!==version||!dlg.open||!r||r.error)return;
   if(!r.run){await load('get',{},tab);return}
   data.run=r.run;
   if(tab===1&&!page.matches(':focus-within')&&!String(window.getSelection())){
     const expanded=[...page.querySelectorAll('details')].map(x=>x.open);
     render(false);
     [...page.querySelectorAll('details')].forEach((x,i)=>x.open=!!expanded[i]);
   }
   if(tab===2&&current()?.id===data.run.id)refreshLog();
 }
 function access(){
   const cfg=data.access;
   if(!cfg){page.textContent='Reopen Workflows to refresh the model list.';return}
   const options={'':'No preference',...Object.fromEntries([...Object.keys(data.templates),...Object.keys(data.teams)].map(x=>[x,x]))};
   page.innerHTML='<h2>Models & automation</h2><p>Choose which configured models you and the main assistant can use in workflows. These choices apply across chats. Model Lab and normal chat are unchanged.</p>'+
    box(row('<b class="grow">Available to workflows</b>'+btn('Probe','Check enabled models'))+
     '<small>Opening Workflows checks enabled servers automatically without generating text. Listed means advertised, not necessarily loaded. Results are advisory and expire after five minutes.</small>'+
     row(btn('All','Select all')+btn('None','Clear all'))+
     (cfg.choices.map((x,i)=>'<label class="wfChoice"><input type="checkbox" id="wfAllow'+i+'" '+(x.enabled?'checked':'')+'><span class="grow">'+E(x.label)+'</span><small id="wfHealth'+i+'">'+E(x.status)+'</small></label>').join('')||'<p>Configure a model in Settings first.</p>'))+
    box('<h3>Assistant access</h3>'+label('Workflow launches',select('Mode',{'Manual':'Manual · only you','Ask first':'Ask first · preview the team','Automatic':'Automatic · let the AI decide'},cfg.mode))+
     '<small id="wfModeNote"></small>'+
     '<label class="wfChoice"><input id="wfContinue" type="checkbox" '+(cfg.continuation?'checked':'')+'><span>Continue the main chat after an AI workflow finishes</span></label>'+
     '<small>Requires auto-wake in Agents. Otherwise the next chat turn receives the result. Each request can incur model charges.</small>'+
     (data.project?label('Preferred team for '+E(data.project),select('Preferred',options,cfg.preferred)):'<small>Link a project to set its preferred team.</small>'))+
    row(btn('ApplyPrefs','Save preferences',true)+'<small id="wfChanged"></small>');
   const describe=()=>el('ModeNote').textContent={
     'Manual':'The workflow tool is hidden from the main model. You can still use Builder.',
     'Ask first':'A suggestion in chat does not start a workflow. When the assistant requests a run, DeskPilot opens an approval window. Choose Run workflow or Decline.',
     'Automatic':'The assistant can start teams with any enabled model. Saved test commands, saving new teams and existing permissions still require their usual approvals.'
   }[el('Mode').value];
   describe();el('Mode').onchange=describe;
   const mark=()=>{el('Changed').textContent='Save to apply changes and check models.';el('Probe').disabled=true};
   page.querySelectorAll('input,select').forEach(x=>x.addEventListener('change',mark));
   for(const k of ['All','None'])click(k,()=>{cfg.choices.forEach((x,i)=>el('Allow'+i).checked=k==='All');mark()});
   if(data.checking){el('Probe').disabled=true;el('Probe').textContent='Checking…'}
   click('Probe',()=>checkModels(true));
   click('ApplyPrefs',async()=>{
     const enabled=cfg.choices.filter((x,i)=>el('Allow'+i).checked).map(x=>x.id);
     await load('preferences',{mode:el('Mode').value,enabled,preferred:el('Preferred')?.value||'',continuation:el('Continue').checked},4);
   });
 }
 function recovery(r){
   const reviewers=r.steps.slice(0,-1);
   if(data.run||r.state==='Done'||r.project!==data.project||r.steps.at(-1)?.role!=='Lead'||!reviewers.length||
      !reviewers.every(x=>x.role==='Reviewer'&&!x.after.length))return '';
   const count=reviewers.filter(x=>x.state==='Done').length;
   const failed=reviewers.length-count;
   return box('<h3>Continue this review</h3><p>'+count+' completed report(s) will be reused. A retry starts a fresh agent with any partial notes. Previous reports describe the project at the time of the original run.</p>'+
    r.steps.filter(x=>x.state!=='Done').map(x=>label(x.role+' · step '+x.number,select('RetryModel'+x.number,{'':'Select an enabled model',...data.models},x.model))).join('')+
    label('New token budget per agent · 0 for unlimited',input('RetryBudget',0,'number'))+
    row(btn('Retry',failed?'Retry failed reviews & run Lead':'Retry Lead',true)+(failed&&count?btn('Partial','Run Lead with completed reviews only'):''))+
    '<small>Only the selected steps make new model requests. Charges may apply.</small>');
 }
 function recover(r,partial){
   const assignments={};
   for(const x of r.steps){
     if(x.state==='Done'||(partial&&x.role!=='Lead'))continue;
     const id=el('RetryModel'+x.number)?.value;
     if(!id)return note('Choose a model for step '+x.number+'.');
     assignments[x.number]=id
   }
   const tokens=Number(el('RetryBudget').value);
   if(!Number.isSafeInteger(tokens)||tokens<0)return note('Use zero or a positive whole number.');
   load('recover',{id:r.id,partial,tokens,assignments},1)
 }
 function paintModels(){
   page.querySelectorAll('select[id^="wfModel"],select[id^="wfRetryModel"]').forEach(menu=>{
     const choice=data.access?.choices?.find(x=>x.id===menu.value);
     const name=data.models[menu.value]||'';
     const state=menu.value?(name?choice?.status||'Availability unknown':'Unavailable'):'Choose a model';
     const label=menu.closest('label');
     let status=label.querySelector('.wfAvailability');
     if(!status){
       status=document.createElement('small');status.className='wfAvailability';status.id=menu.id+'Status';
       const full=document.createElement('small');full.className='wfModelName';
       label.append(status,full);
       menu.setAttribute('aria-describedby',status.id);
     }
     status.textContent=state;
     menu.title=name;
     label.querySelector('.wfModelName').textContent=name;
   });
 }
 function builder(){
   const d=draft;
   const teams=Object.fromEntries([...Object.keys(data.templates).map(t=>['p:'+t,t]),...Object.keys(data.teams).map(t=>['c:'+t,'Saved · '+t])]);
   if(!d.key)teams['']='Previous run';
   const roles=Object.fromEntries(Object.keys(data.roles).map(k=>[k,k]));
   const reviewers=d.steps.filter(s=>s.role==='Reviewer');
   const same=reviewers.length>1&&new Set(reviewers.map(s=>s.model)).size<reviewers.length;
   page.innerHTML='<h2>Build a workflow</h2><p>Choose who handles each step. Independent steps can run together. Each agent receives your task and the reports and proposed changes from its selected prerequisites.</p>'+
    row(btn('Access','Models & automation')+'<small>'+E(data.access?.mode||'')+' · '+Object.keys(data.models).length+' enabled</small>')+
    pair(label('Team preset',select('Preset',teams,d.key))+label('Team name',input('Name',d.name)))+
    '<label>Task or code to review<textarea id="wfGoal" maxlength="24000" rows="3" placeholder="Describe the goal, files and acceptance checks…">'+E(d.goal)+'</textarea></label>'+
    row('<strong class="grow">Steps · '+d.steps.length+'</strong>'+btn('Add','+ Add step'))+
    d.steps.map((s,i)=>{
     const test=s.role==='Test',missing=s.model&&!data.models[s.model];
     return box(row('<b class="grow">'+(i+1)+' · '+E(s.role)+'</b>'+chip(test?'Project command':s.role==='Developer'?'Private edits':'Read only')+
       (d.steps.length>1?btn('Remove'+i,'Remove'):''))+
       pair(label('Role',select('Role'+i,roles,s.role))+(test?'<div><small>Saved command</small><code>'+E(data.test||'Set a test command in Projects')+'</code></div>':
        label('Model',select('Model'+i,{'':'Choose a model',...(missing?{[s.model]:'Unavailable · choose another'}:{}),...data.models},s.model))))+
       '<small>'+E(data.roles[s.role])+'</small>'+
       (test?'<small>'+E(data.folder)+'</small>':'<input aria-label="Instructions for step '+(i+1)+'" placeholder="Additional instructions (optional)" id="wfHint'+i+'" maxlength="4000" value="'+E(s.instructions)+'">')+
       (i?'<div class="wfDeps"><small>Wait for</small>'+d.steps.slice(0,i).map((x,j)=>'<label><input type="checkbox" id="wfDep'+i+'_'+j+'" '+(s.after.includes(j+1)?'checked':'')+'> '+(j+1)+' · '+E(x.role)+'</label>').join('')+'</div>':''));
    }).join('')+
    (same?'<p class="wfWarn">Multiple reviewers share a model. Choose separate models for independent model comparisons.</p>':'')+
    '<h3>Resource limits</h3><div class="wfLimits">'+[['parallel','Parallel steps · 1–4'],['minutes','Run minutes'],['limit','Steps per agent'],['tokens','Tokens per agent']].map(([k,t])=>label(t,input(k,d[k]||0,'number'))).join('')+'</div>'+
    '<p>Zero tokens means unlimited. A positive budget counts all input and output across requests, including repeated context. Zero minutes adds no workflow timer. Zero steps uses agent settings. Model charges may apply.</p>'+
    (d.steps.some(x=>x.role==='Test')?'<p>Tests use the saved command in the linked folder. After proposed edits, review changes in Agents and resume here.</p>':'')+
    row(btn('Start',data.run?'Run in progress':'Start workflow',true)+btn('Save','Save team')+(d.key.startsWith('c:')?btn('Delete','Delete preset'):'')+btn('More','+ Add step'));
   paintModels();
   field('Name',d,'name');field('Goal',d,'goal');
   for(const k of ['parallel','minutes','limit','tokens'])field(k,d,k);
   el('Preset').onchange=()=>{preset(el('Preset').value);render()};
   d.steps.forEach((s,i)=>{
    el('Role'+i).onchange=()=>{s.role=el('Role'+i).value;render(false)};
    if(s.role!=='Test'){
     field('Hint'+i,s,'instructions');
     el('Model'+i).onchange=()=>{s.model=el('Model'+i).value;render(false)};
    }
    for(let j=0;j<i;j++){
     const checkbox=el('Dep'+i+'_'+j);
     checkbox.onchange=()=>s.after=checkbox.checked?[...s.after,j+1]:s.after.filter(x=>x!==j+1);
    }
    click('Remove'+i,()=>{d.steps.splice(i,1);d.steps.forEach(x=>x.after=x.after.filter(n=>n!==i+1).map(n=>n>i+1?n-1:n));render(false)});
   });
   function add(){
    if(d.steps.length>=12){note('A workflow supports up to 12 steps.');return}
    d.steps.push({role:'Reviewer',after:[d.steps.length],model:Object.keys(data.models)[0]||'',instructions:''});
    render(false);el('Role'+(d.steps.length-1)).scrollIntoView({block:'center'});
   }
   click('Add',add);click('More',add);
   click('Access',()=>{tab=4;render()});
   el('Start').disabled=!!data.run||d.steps.some(s=>s.role!=='Test'&&!data.models[s.model]);
   if(el('Start').disabled&&!data.run)page.insertAdjacentHTML('beforeend','<p class="wfWarn">Choose an enabled model for each AI step.</p>');
   click('Start',()=>load('start',{...d,project:data.project,folder:data.folder,test:data.test},1));
   click('Save',()=>{
    if(!d.name.trim()||d.name.trim().length>70)return note('Enter a team name of up to 70 characters.');
    if(data.teams[d.name.trim()]&&el('Save').textContent!=='Confirm overwrite'){el('Save').textContent='Confirm overwrite';return}
    load('save',d,0);
   });
   click('Delete',()=>{el('Delete').textContent='Confirm deletion';el('Delete').onclick=()=>load('delete',{name:d.key.slice(2)},0)});
 }
 function empty(){
   page.innerHTML='<h2>No workflow runs yet</h2><p>Choose a team and assign a task to start tracking progress in this chat.</p>'+btn('Build','Open builder',true);
   click('Build',()=>{tab=0;render()});
 }
 function activity(){
   const r=current();if(!r)return empty();
   const live=r.id===data.run?.id,done=r.steps.filter(s=>s.state==='Done').length;
   const paused=r.steps.some(s=>s.state==='Paused');
   page.innerHTML=row('<h2 class="grow">'+E(r.name)+'</h2>'+chip(r.state)+
    (live?btn('Stop','Stop workflow'):btn('Reuse','Use again')))+
    '<p>'+E(stamp(r))+' · '+elapsed(r)+' · '+done+' of '+r.steps.length+' complete</p>'+
    '<progress max="'+r.steps.length+'" value="'+done+'"></progress>'+
    (r.goal?'<details><summary>Task</summary><pre>'+E(r.goal)+'</pre></details>':'')+
    (r.note?'<p class="wfWarn">'+E(r.note)+'</p>':'')+
    recovery(r)+
    (paused&&live?box('<b>Review changes before testing</b><p>Apply the changes you want in Agents. The command will run against the files currently in your project.</p>'+row(btn('Check','Open Agents')+btn('Resume','Test current project',true))):'')+
    r.steps.map((s,i)=>box(row('<b class="grow">'+s.number+' · '+E(s.role)+(s.agent?' / '+E(s.agent):'')+'</b>'+chip(s.outcome||s.state))+
     '<small>'+E(s.label)+' · '+elapsed(s)+(s.after.length?' · after '+s.after.join(', '):'')+'</small>'+
     (s.uid?'<small>'+E(s.steps||0)+' steps · '+E(s.calls||0)+' tool calls · '+E(s.spend||(s.tokens?s.tokens+' tokens':'Usage unavailable'))+'</small>':'')+
     (s.shortened?'<p class="wfWarn">Input shortened for this model. Open the earlier steps for full reports.</p>':'')+
     (s.activity?'<p>'+E(s.activity)+'</p>':'')+
     (s.report&&s.report.includes('probably not converging')?'<p class="wfWarn">Previous cumulative token budget reached. This includes repeated input from every request. You can retry above with a fresh budget.</p>':'')+
     (s.report?'<details '+(!live?'open':'')+'><summary>Report'+(s.changes?' · '+s.changes+' proposed changes':'')+'</summary><pre>'+E(s.report)+'</pre></details>':'')+
     (s.uid?row(btn('Log'+i,'Messages')+(s.changes?btn('Edit'+i,'Review in Agents') :'')):'')
    )).join('');
   r.steps.forEach((s,i)=>{
    click('Log'+i,()=>{tab=2;detail=i;selected=r.id;render()});click('Edit'+i,agentPanel);
   });
   paintModels();
   page.querySelectorAll('select[id^="wfRetryModel"]').forEach(x=>x.onchange=paintModels);
   click('Retry',()=>recover(r,false));click('Partial',()=>recover(r,true));
   click('Check',agentPanel);click('Resume',()=>load('resume',{id:r.id},1));
   click('Stop',()=>load('stop',{id:r.id},1));
   click('Reuse',()=>{draft={...JSON.parse(JSON.stringify(r)),key:''};draft.steps=r.steps.map(s=>({role:s.role,after:s.after,model:s.model,instructions:s.instructions}));tab=0;render()});
 }
 function messages(){
   const r=current();if(!r)return empty();
   if(!r.steps[detail])detail=0;
   page.innerHTML='<h2>Messages & handoffs</h2><p>'+E(r.name)+' · '+E(stamp(r))+'</p>'+
    select('SelectStep',Object.fromEntries(r.steps.map((s,i)=>[i,s.number+' · '+s.role+' · '+s.state])),String(detail))+
    '<div id="wfLog"></div>';
   el('SelectStep').onchange=()=>{detail=Number(el('SelectStep').value);messages()};
   refreshLog();
 }
 async function refreshLog(){
   const r=current(),s=r?.steps[detail],target=el('Log');if(!s||!target)return;
   const response=s.uid?await call('workflows','log',{cid,uid:s.uid}):{};
   if(target!==el('Log')||s.uid!==current()?.steps[detail]?.uid)return;
   const html=s.after.map(i=>box('<b>From step '+i+' · '+E(r.steps[i-1].role)+'</b><pre>'+E(r.steps[i-1].report||'Waiting for report')+'</pre>')).join('')+
    (response?.entries||[]).map(x=>box('<b>'+E(x.sender||x.kind)+'</b><pre>'+E(x.text)+'</pre>')).join('')+
    (s.report?box('<b>Outcome</b><pre>'+E(s.report)+'</pre>'):'');
   if(target.dataset.key!==html){target.innerHTML=html||'<p>Waiting for activity.</p>';target.dataset.key=html}
 }
 function history(){
   if(!data.history.length){
     if(!data.run)return empty();
     page.innerHTML='<h2>Performance history</h2><p>Your first workflow is running. Its results will appear here when it finishes.</p>'+btn('Active','View activity',true);
     click('Active',()=>{tab=1;render()});return
   }
   const totals=new Map();
   for(const run of data.history)for(const s of run.steps)if(s.started){
    const k=s.role+' · '+s.label;
    let a=totals.get(k)||{n:0,done:0,time:0,timed:0,tokens:0};
    a.n++;a.done+=Number(s.state==='Done');a.tokens+=s.tokens||0;
    if(s.ended){a.time+=s.ended-s.started;a.timed++}
    totals.set(k,a);
   }
   page.innerHTML='<h2>Performance history</h2><p>Up to 12 recent workflows in this chat. Completion measures whether the agent returned a report or the test exited successfully. Review the results to judge quality.</p>'+
    [...totals].map(([k,a])=>box('<b>'+E(k)+'</b><small>'+a.done+'/'+a.n+' complete · '+(a.timed?(a.time/a.timed).toFixed(1)+'s average':'Duration unavailable')+' · '+(a.tokens?a.tokens+' reported tokens':'No token data')+'</small>')).join('')+
    '<h3>Runs</h3>'+data.history.map((r,i)=>box(row('<span class="grow"><b>'+E(r.name)+'</b><small>'+E(stamp(r))+' · '+r.steps.length+' steps</small></span>'+chip(r.state)+btn('View'+i,'View')))).join('');
   data.history.forEach((r,i)=>click('View'+i,()=>{tab=1;selected=r.id;render()}));
 }
})();

