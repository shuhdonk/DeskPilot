/* Model Lab • scoped to the desktop chat shell */
(function(){
 const dialog=$('modelLab'),body=$('labBody'),nav=$('labNav'),note=$('labNote'),E=pEsc;
 const pages=['Overview','Routing','Model settings','Performance','Compare','Benchmarks'];
 let data,page=0,focusId='',cid,chain=[],prompt='',results='',running=false,benchmark='Python',pair=[],timer,seq=0;
 const button=(id,text,on=false)=>'<button id="ml'+id+'" class="'+(on?'primary':'')+'">'+E(text)+'</button>';
 const field=(title,html)=>'<label>'+E(title)+html+'</label>';
 const F=id=>$('ml'+id), val=id=>F(id)?.value||'';
 const option=(k,t,v)=>'<option value="'+E(k)+'"'+(k===v?' selected':'')+'>'+E(t)+'</option>';
 const pick=(id,arr,v,empty)=>'<select id="ml'+id+'">'+(empty?option('',empty,v):'')+arr.map(x=>Array.isArray(x)?option(...x,v):option(x,x,v)).join('')+'</select>';
 const input=(id,v='',type='text')=>'<input id="ml'+id+'" type="'+type+'" value="'+E(v)+'" '+(type==='number'?'min="0" step="any"':'')+'>';
 const box=h=>'<div class="labBox">'+h+'</div>',grid=h=>'<div class="pair">'+h+'</div>',row=h=>'<div class="hrow">'+h+'</div>';
 const model=i=>data.models.find(m=>m.id===i),label=i=>model(i)?.label||'Unavailable';
 const cfg=i=>data.configs[i]||{};
 const choices=()=>data.models.slice().sort((a,b)=>Number(!!cfg(b.id).favorite)-Number(!!cfg(a.id).favorite)).map(m=>[m.id,(cfg(m.id).favorite?'★ ':'')+m.label+(m.id===data.active?' · current':'')]);
 const models=(id,i,empty)=>pick(id,choices().concat(i&&!model(i)?[[i,'Unavailable · reassign']]:[]),i,empty);
 const taskPick=(key='')=>pick('Task',data.tasks,key,'Detect from text');
 const click=(id,fn)=>{if(F(id))F(id).onclick=fn};
 async function act(a,d={},message=''){
   const chat=cid;
   const r=await call('lab',a,{...d,cid:chat});
   if(chat!==cid)return;
   if(!r||r.error){note.textContent=r?.error||'Could not open Model Lab.';return}
   data=r;S.routing=r.status;
   if(!model(focusId))focusId=model(data.active)?data.active:data.models[0]?.id||'';
   draw();indicator();note.textContent=r.status.warning||message||'Changes to routing and model settings take effect on the next turn.';
 }
 async function open(tab=0){
   if(cid!==S.current){results='';prompt='';focusId='';pair=[]}
   page=tab;cid=S.current;body.innerHTML='Loading…';nav.innerHTML='';note.textContent='';
   if(!dialog.open)dialog.showModal();
   await act('get');
 }
 dialog.addEventListener('keydown',e=>e.stopPropagation());
 $('labOpen').onclick=()=>open();
 $('labClose').onclick=()=>dialog.close();
 $('labRefresh').onclick=()=>act('get');
 $('labSignal').onclick=()=>open();
 function indicator(){
   const b=$('labSignal'),r=S.routing||{},mode=r.mode||'Manual',next=r.once?.label;
   b.hidden=!next&&mode==='Manual';
   b.textContent=next?'Next · '+next:mode+' · Model Lab';
   b.title='Review routing and choose a model for one turn';
   clearTimeout(timer);let t=++seq;
   const text=$('text').value;
   if(mode==='Suggest'&&!next&&text.trim())timer=setTimeout(async()=>{
     const result=await call('lab','preview',{text,cid:S.current});
     if(t!==seq||!result?.task)return;
     const best=result.ranking[0];
     b.textContent='Suggest · '+result.task+' · '+(result.pick?best.label+' · '+result.confidence:'Needs more evidence');
     b.title=result.pick?best.why:'Open Model Lab to compare models';
   },550);
 }
 window.refreshLabSignal=indicator;
 $('text').addEventListener('input',indicator);
 function draw(){
   nav.innerHTML=pages.map((p,i)=>'<button class="'+(i===page?'active':'')+'">'+p+'</button>').join('')+'<small>Chat routing</small><b>'+E(data.status.mode)+'</b>';
   [...nav.querySelectorAll('button')].forEach((b,i)=>b.onclick=()=>{page=i;draw()});
   body.scrollTop=0;
   if(!data.models.length){body.innerHTML='<h2>Connect a model</h2><p>Add a server and model in Settings. Save connections to keep them available across servers.</p>';return}
   [overview,routing,config,performance,()=>runPage(false),()=>runPage(true)][page]();
 }
 function overview(){
   const {last:l,once:o,mode}=data.status;
   body.innerHTML='<h2>Model Lab</h2><p>Current selection · '+E(label(data.active))+' · '+E(mode)+'</p>'+
     box('<b>Next chat turn</b><p>Choose a model once or set a task category. This includes the tool steps for that turn.</p>'+
       grid(field('Model',models('Once',o.id,'Follow '+mode))+field('Task',taskPick(o.task)))+
       row(button('Apply','Apply once',true)+button('Clear','Clear override'))+'<div id="mlAdvice"></div>')+
     (l.token?box('<b>Latest turn · '+E(l.label)+'</b><p>'+E(l.task)+' · '+E(l.why)+(l.trimmed?' · '+l.trimmed+' older turns omitted':'')+'</p>'+
       (l.ready?row(pick('Rating',data.ratings,'','Rate this turn…')+button('Rate','Save rating')):E(l.rating||'No rating available'))):'')+
     '<h3>Connections · '+data.models.length+'</h3><p>Save a connection in Settings to keep a model available when you change servers. Stars also appear in the top model menu.</p>'+
     '<input type="search" id="mlSearch" placeholder="Find a model or saved connection">'+
     choices().map(([i,t])=>'<div class="labModel" data-model="'+i+'"><button aria-label="Favorite" class="'+(cfg(i).favorite?'active':'')+'">'+(cfg(i).favorite?'★':'☆')+'</button><span class="grow">'+E(t.replace(/^★ /,''))+'</span><button>Settings</button><button>Use once</button></div>').join('');
   F('Search').oninput=()=>body.querySelectorAll('[data-model]').forEach(x=>x.hidden=!x.textContent.toLowerCase().includes(val('Search').toLowerCase()));
   const once=async(id,task)=>{await act('once',{id,task},id||task?'Next turn updated.':'Override cleared.')};
   click('Apply',()=>once(val('Once'),val('Task')));click('Clear',()=>once('',''));
   click('Rate',()=>val('Rating')&&act('rate',{rating:val('Rating'),token:l.token},'Rating saved.'));
   body.querySelectorAll('[data-model]').forEach(x=>{
     let i=x.dataset.model,[star,edit,use]=x.querySelectorAll('button');
     star.onclick=()=>act('star',{id:i});edit.onclick=()=>{focusId=i;page=2;draw()};use.onclick=()=>once(i,'');
   });
   async function explain(){
     const el=F('Advice'),text=$('text').value;
     const r=await call('lab','preview',{text,task:val('Task'),cid});
     if(!r?.task||el!==F('Advice'))return;
     const rule=data.rules[r.task];
     el.innerHTML='<h3>Draft · '+E(r.task)+' · '+E(r.confidence)+' confidence</h3>'+
      (mode==='Rules'?'<p>Rule · '+E(rule?label(rule):'Keep selection')+'</p>':'')+
      (mode==='Automatic'?'<p>Automatic · '+E(r.automatic?label(r.automatic):'Keep selection')+'</p>':'')+
      '<p>Text preview only. Image attachments can change the category. '+(r.pick?'':'No clear recommendation yet.')+'</p>'+
      r.ranking.slice(0,5).map(x=>'<p><b>'+x.score+' / 100 · '+E(x.label)+'</b><br>'+E(x.why)+' · '+x.evidence+' distinct checks and ratings</p>').join('')+
      (r.pick?button('Accept','Use suggestion once'):'');
     click('Accept',()=>once(r.pick,r.task));
   }
   F('Task').onchange=explain;explain();
 }
 function routing(){
   const descriptions=['Keep your selected model.','Show a suggestion as you type. You choose whether to use it.','Use your task assignments. Unassigned categories keep your selection.','Switch only when the two leading models each have at least three distinct checks or ratings in this category, the best scores 60+ and leads by at least five points. Otherwise keep your selection.'];
   body.innerHTML='<h2>Routing</h2><p>Applies to main chat turns. Every enabled connection is eligible, including paid endpoints. One-turn choices take priority.</p>'+
    box(field('Mode',pick('Mode',data.modes,data.status.mode))+'<p id="mlModeText"></p>'+
      field('Fallback chains',pick('Fallback',[['off','Off'],['on','Use configured backups on initial request failure']],data.fallback?'on':'off'))+
      '<p>Backups receive the conversation. Set their order in Model settings. A started stream never switches endpoints.</p>'+button('SaveRules','Save routing',true))+
    '<h3>Evidence weights</h3><p>Only measured factors count. A model needs a benchmark result or a personal rating for this task. A score is a weighted average, not a probability. History uses your ratings. Speed reaches full credit at 50 tokens/s. Context compares the window to estimated input. Cost uses 100 ÷ (1 + average USD/request).</p>'+
    '<div class="cards">'+Object.entries(data.weights).map(([k,v])=>field(k,input(k,v,'number'))).join('')+'</div>'+
    '<h3>Rules by task</h3><p>DeskPilot matches keywords locally. Override the category from Overview.</p>'+
    grid(data.tasks.map((k,j)=>field(k,models('Rule'+j,data.rules[k],'Keep selection'))).join(''))+button('SaveRulesEnd','Save routing',true);
   F('Mode').onchange=()=>F('ModeText').textContent=descriptions[F('Mode').selectedIndex];F('Mode').onchange();
   function save(){act('settings',{mode:val('Mode'),fallback:val('Fallback')==='on',weights:Object.fromEntries(Object.keys(data.weights).map(k=>[k,val(k)])),rules:Object.fromEntries(data.tasks.map((k,j)=>[k,val('Rule'+j)]))},'Routing saved.')}
   click('SaveRules',save);click('SaveRulesEnd',save);
 }
 function config(){
   const m=model(focusId),c=cfg(focusId),caps=Object.keys(m.caps),fields={temperature:'Temperature · 0–2',top_p:'Top P · 0–1',max_tokens:'Maximum output tokens',trim:'History budget · 1–100% of window',input:'Input USD / million',output:'Output USD / million'};
   chain=[...(c.chain||[])];
   body.innerHTML='<h2>Model settings</h2>'+models('Model',focusId)+
    '<h3>Presets</h3><p>Blank fields inherit existing settings. A history budget drops whole older turns from the outgoing request only, preserving the latest turn and system instructions. It needs a known window. Prices are optional estimates.</p>'+
    grid(Object.entries(fields).map(([k,t])=>field(t,input(k,c[k],'number'))).join(''))+
    box('<b>Fallback order · '+(data.fallback?'Enabled':'Off in Routing')+'</b><div id="mlChain"></div>'+row('<div class="grow">'+models('AddModel','','Choose a backup')+'</div>'+button('Add','Add')))+
    '<h3>Capabilities</h3><p>Verified means a built-in probe passed. Reported comes from server metadata. Inferred uses the model name. Overrides are informational and never block a request. Run probes in Benchmarks.</p>'+
    grid(caps.map((k,j)=>field(k+' · '+m.caps[k].join(' '),k==='Context'?input('Cap'+j,c.caps?.[k],'number'):pick('Cap'+j,['Yes','No'],c.caps?.[k],'Detect'))).join(''))+
    button('SaveModel','Save model settings',true);
   F('Model').onchange=()=>{focusId=val('Model');config()};
   function list(){
     F('Chain').innerHTML=chain.map((i,j)=>row('<span class="grow">'+(j+1)+'. '+E(label(i))+'</span>'+button('Up'+j,'Move up')+button('Remove'+j,'Remove'))).join('');
     chain.forEach((i,j)=>{click('Remove'+j,()=>{chain.splice(j,1);list()});click('Up'+j,()=>{if(j){chain.splice(j,1);chain.splice(j-1,0,i);list()}})});
   }
   list();click('Add',()=>{let i=val('AddModel');if(i&&i!==focusId&&!chain.includes(i)){chain.push(i);list()}else note.textContent='Choose a different model.'});
   click('SaveModel',()=>act('config',{id:focusId,config:{...c,chain,...Object.fromEntries(Object.keys(fields).map(k=>[k,val(k)])),caps:Object.fromEntries(caps.map((k,j)=>[k,val('Cap'+j)]))}},'Model settings saved.'));
 }
 function performance(){
   body.innerHTML='<h2>Performance</h2><p>Streaming chat averages reflect your server, network and settings. A dash means no measurement. Ratings and benchmark checks are separate from speed. Project builds and tests are linked to the latest turn in the chat, with no effect on scoring.</p>'+
    grid(field('Connection',models('Model',focusId))+field('Task',pick('Category',data.tasks,'','All tasks')))+'<div id="mlStats"></div>'+button('Reset','Clear model history');
   function paint(){
     focusId=val('Model');let cat=val('Category'),s=data.stats[focusId]||{},r={};
     for(const [k,x] of Object.entries(s))if(!cat||cat===k)for(const [key,v] of Object.entries(x))if(typeof v==='number')r[key]=(r[key]||0)+v;
     const avg=(k,u='')=>r[k+'N']?(r[k]/r[k+'N']).toFixed(2)+u:'—',rate=k=>r[k+'N']?Math.round(r[k]/(k==='tools'||k==='benchmarks'?100:1))+' / '+r[k+'N']:'—',money=k=>r[k+'N']?'$'+r[k].toFixed(5):'—';
     const metrics={'Chat requests':r.requestsN||0,'Generation · tok/s':avg('speed'),'First token':avg('ttft',' s'),'Prompt · tok/s':avg('prefill'),'Request duration':avg('requests',' s'),'Turn duration':avg('duration',' s'),'Prompt / window':avg('context','%'),'Input tokens':r.input??'—','Output tokens':r.output??'—','Request errors':r.failures||0,'Connection errors':r.connections||0,'Invalid arguments':r.invalid||0,'Tool success¹':rate('tools'),'Builds passed':rate('build'),'Tests passed':rate('test'),'Reported spend':money('reported'),'Estimated spend':money('estimated'),'Probe duration':avg('probes',' s'),'Checks passed':rate('benchmarks'),'Personal score':avg('history',' / 100'),'Ratings':r.historyN||0};
     F('Stats').innerHTML='<div class="cards">'+Object.entries(metrics).map(([k,v])=>box('<small>'+k+'</small><strong>'+v+'</strong>')).join('')+'</div><p>¹ Tool success uses returned error markers. Usage and costs cover measured chat requests only. Provider swaps and changes to sampling presets can affect averages.</p>'+
      Object.entries(s).filter(([k,v])=>v.served&&(!cat||k===cat)).map(([k,v])=>'<small>'+E(k)+' · last served by '+E(v.served)+'</small>').join('');
   }
   paint();F('Model').onchange=F('Category').onchange=paint;
   click('Reset',()=>{const b=F('Reset');b.textContent='Confirm clearing measurements and verifications for this model';b.onclick=()=>act('reset',{id:focusId},'History cleared.')});
 }
 function runPage(test){
   const tests=data.tests.concat(data.custom.map((t,i)=>['#'+i,t.name+' · custom']));
   if(!model(pair[0]))pair[0]=focusId;
   if(pair[1]===undefined)pair[1]=test?'':data.models.find(x=>x.id!==pair[0])?.id||'';
   if(pair[1]&&!model(pair[1]))pair[1]='';
   body.innerHTML='<h2>'+(test?'Benchmarks':'Compare models')+'</h2><p>'+(test?'Small, repeatable checks measure specific responses. Creative and open-ended results need your judgment. Generated code and tool calls never run. Long context uses about 2,000 repeated items.':'Send the same standalone prompt to two connections with their saved presets. No chat history is sent.')+'</p>'+
    grid(field('First model',models('First',pair[0]))+field('Second model',models('Second',pair[1],test?'Skip second model':'Select a different model')))+
    (test?field('Check',pick('Test',tests,benchmark))+'<small id="mlDescription"></small>':'<label>Prompt<textarea rows="5" id="mlPrompt">'+E(prompt)+'</textarea></label>')+
    row(button('Run',running?'Running…':test?'Run check':'Compare',true)+'<small>Selected providers may charge for these requests.</small>')+
    '<div class="pair" id="mlResults">'+results+'</div>'+
    (test?box('<details><summary>Create a custom check</summary><br>'+grid(field('Name',input('Name'))+field('Category',pick('CustomTask',data.tasks,'Coding')))+
     '<label>Prompt<textarea id="mlCustom" rows="3"></textarea></label><label>Exact answer · leave blank for personal review<textarea id="mlExpected" rows="2"></textarea></label>'+button('Create','Save check')+'</details>')+
      data.custom.map((x,i)=>row('<span class="grow">'+E(x.name)+'</span>'+button('Delete'+i,'Remove'))).join(''):'');
   F('First').onchange=()=>pair[0]=val('First');F('Second').onchange=()=>pair[1]=val('Second');
   if(!test)F('Prompt').oninput=()=>prompt=val('Prompt');
   else{
     const descriptions={'Python':'Trace a Python slice assignment.','Web':'Calculate a CSS box width.','Games':'Trace sprite motion over three ticks.','Debugging':'Identify the fix for a mutable default.','Multi-file':'Trace imports across three Python files.','Editing':'Rename one identifier without changing another.','Planning':'Order four dependencies.','Tools':'Return a single function call with exact arguments.','Instructions':'Follow casing and formatting instructions.','Long context':'Recall an early marker after repeated filler.','Review':'Find a line that raises an exception.','Creative':'Write a short game opening for personal review.','Parallel tools':'Return two function calls together.','Structured output':'Return one JSON field with the required type.','Vision':'Identify the color of a synthetic image.'};
     F('Test').onchange=()=>{benchmark=val('Test');F('Description').textContent=benchmark.startsWith('#')?data.custom[Number(benchmark.slice(1))].prompt:descriptions[benchmark]||''};F('Test').onchange();
     click('Create',()=>act('custom',{name:val('Name'),task:val('CustomTask'),prompt:val('Custom'),expected:val('Expected')},'Check saved locally.'));
     data.custom.forEach((x,index)=>click('Delete'+index,()=>{benchmark='Python';act('remove',{index})}));
   }
   F('Run').disabled=running;
   click('Run',async()=>{
     const ids=[val('First'),val('Second')].filter(Boolean),name=test?val('Test'):'';
     if(ids[0]===ids[1]||(!test&&ids.length!==2)){note.textContent='Select two different connections.';return}
     if(!test&&!prompt.trim()){note.textContent='Enter a prompt first.';return}
     const runChat=cid;
     running=true;F('Run').disabled=true;F('Run').textContent='Running…';note.textContent='Waiting for the selected models…';
     let r=await call('lab','run',{ids,test:name,prompt:test?'':prompt,cid});
     running=false;
     if(runChat!==cid){if(dialog.open&&page>=4)draw();return}
     results=(r?.results||[]).map(x=>box('<small>'+E(name.startsWith('#')?'Custom check':name||'Comparison')+'</small><b>'+E(x.label)+'</b>'+(x.failure?'<p>'+E(x.failure)+'</p>':'<h3>'+(x.passed===null?'Review manually':x.passed?'Passed':'Missed')+' · '+x.seconds+' s</h3><pre>'+E(x.answer||'(Empty response)')+'</pre>'+(x.expected?'<small>Expected · '+E(x.expected)+'</small>':'')))).join('');
     if(dialog.open&&page>=4)await act('get',{},r?.error||'Finished. Results stay in this window until the next run.');
   });
 }
})();

