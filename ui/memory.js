/* Memory Manager. Each mutating preview is bound to its original file hashes. */
(()=>{
 const dlg=$('memoryManager'),nav=$('mNav'),page=$('mPage'),scope=$('mScope'),notice=$('mNotice');
 const E=x=>pEsc(String(x??'')).replaceAll('"','&quot;'),N=n=>Number(n).toLocaleString(),at=t=>new Date(t*1000).toLocaleString();
 const pages=['Overview','Documents','Search','Knowledge','Suggestions','Maintenance','Revisions','Activity','Preferences'];
 const id=k=>$('mm'+k),row=h=>'<div class="hrow">'+h+'</div>',card=h=>'<div class="mCard">'+h+'</div>';
 const btn=(k,t,primary=false)=>'<button id="mm'+k+'"'+(primary?' class="primary"':'')+'>'+E(t)+'</button>';
 const select=(k,items,val)=>'<select aria-label="'+E(k)+'" id="mm'+k+'">'+items.map(([v,t])=>'<option value="'+E(v)+'"'+(v===val?' selected':'')+'>'+E(t)+'</option>').join('')+'</select>';
 const check=(k,t,v)=>'<label class="mCheck"><input id="mm'+k+'" type="checkbox" '+(v?'checked':'')+'>'+E(t)+'</label>';
 const text=(k,v,n=8)=>'<textarea aria-label="'+k+'" id="mm'+k+'" rows="'+n+'" spellcheck="false">'+E(v)+'</textarea>';
 const field=(k,t,v='',type='text')=>'<label class="grow">'+E(t)+'<input type="'+type+'" id="mm'+k+'" value="'+E(v)+'"></label>';
 const small=t=>'<small>'+E(t)+'</small>',pre=t=>'<pre>'+E(t)+'</pre>';
 const head=(title,blurb)=>'<div class="mCaption">'+E(project||'Workspace')+'</div><h2>'+E(title)+'</h2><p>'+E(blurb)+'</p>';
 const keyName=k=>({'@index':'Workspace index','@global':'Global ledger'}[k]||k);
 const meter=(s,b)=>'<div class="mMeter '+(b&&s/b>=.85?'warn':'')+'"><i style="width:'+(b?Math.min(100,s/b*100):0)+'%"></i></div>';
 let data,project='',tab=0,key='',dirty=false,busy=false,serial=0,query='',hits=[];
 const say=(t,bad=false)=>{notice.textContent=t;notice.classList.toggle('bad',bad)};
 function discard(){return !dirty||confirm('Discard unsaved edits in Memory?')}
 function click(k,f){if(id(k))id(k).onclick=()=>work(f)}
 async function work(fn){
   if(busy)return;
   busy=true;const seq=serial;
   page.inert=true;scope.disabled=true;nav.inert=true;
   say('Reading workspace…');
   try{await fn();if(notice.textContent==='Reading workspace…')say(data?.root||'Ready')}
   catch(e){if(seq===serial)say(e.message||String(e),true)}
   finally{busy=false;page.inert=false;scope.disabled=false;nav.inert=false}
 }
 async function api(action,args={}){
   const seq=serial;
   const res=await call('memory_manager',action,{project,root:data?.root,...args});
   if(seq!==serial)throw Error('Closed');
   if(!res||res.error)throw Error(res?.error||'Memory Manager unavailable.');
   return res
 }
 async function refresh(){
   data=await api('status',{project:''});
   if(!data.projects.some(p=>p.name===project))project='';
   scope.innerHTML=[['','Workspace'],...data.projects.map(p=>[p.name,p.name])].map(([v,t])=>'<option value="'+E(v)+'">'+E(t)+'</option>').join('');
   scope.value=project;
 }
 function drawNav(){
   nav.innerHTML=pages.map((t,i)=>(i===3?small('LEARNING'):i===5?small('MANAGE'):'')+
     '<button class="'+(tab===i?'active':'')+'">'+t+(i===4&&data.queue.length?' · '+data.queue.length:'')+'</button>').join('');
   nav.querySelectorAll('button').forEach((b,i)=>b.onclick=()=>{if(discard())work(()=>show(i))});
 }
 async function show(i=tab){
   tab=i;dirty=false;drawNav();page.scrollTop=0;
   await [overview,documents,search,knowledge,suggestions,maintenance,revisions,activity,preferences][tab]();
 }
 function monitor(){page.querySelectorAll('textarea,input,select').forEach(el=>el.addEventListener('input',()=>dirty=true))}
 function move(name,i,k=''){project=name;scope.value=name;key=k;hits=[];return show(i)}
 function openDoc(k){return move(k[0]==='@'?project:k.split('/')[0],1,k)}
 function overview(){
   const ps=data.projects,selected=project?ps.filter(p=>p.name===project):ps;
   const tile=(label,v)=>'<div>'+small(label)+'<strong>'+E(v)+'</strong></div>';
   page.innerHTML=head('Memory health','Markdown holds your knowledge. The local catalog helps DeskPilot find relevant sections.')+
    '<div class="mGrid">'+tile('Projects',ps.length)+tile('Documents',N(ps.reduce((a,p)=>a+p.files,0)))+
    tile('Indexes near limit',data.cfg.project?ps.filter(p=>p.size>=data.cfg.project*.85).length:'Off')+
    tile('Suggestions',data.queue.length)+'</div>'+
    card(row('<b class="grow">Workspace index</b>'+btn('Index','Read')+btn('Manage','Review',!!data.issues.length))+
     small(data.index)+small(N(data.size)+' / '+(data.workspace_chars?N(data.workspace_chars)+' characters':'off'))+
     meter(data.size,data.workspace_chars)+data.issues.map(small).join(''))+
    selected.map((p,i)=>card(row('<b class="grow">'+E(p.name)+'</b>'+btn('Read'+i,'Documents')+btn('Plan'+i,'Review',!!p.changes))+
      small(N(p.files)+' files · '+N(p.size)+' / '+(data.cfg.project?N(data.cfg.project)+' index characters':'off'))+
      meter(p.size,data.cfg.project)+small(p.issues.length||p.changes?p.issues.length+(p.issues.length===1?' check':' checks')+' to review · '+p.changes+(p.changes===1?' proposed file change':' proposed file changes'):'No issues found by the index checks'))).join('')+
    (!ps.length?small('Use Projects to create your first project.'):'');
   click('Index',()=>openDoc('@index'));click('Manage',()=>move('',5));
   selected.forEach((p,i)=>{click('Read'+i,()=>move(p.name,1));click('Plan'+i,()=>move(p.name,5))})
 }
 async function updateOptions(changes){
   await api('options',{options:data.options,cfg:changes});dirty=false;await refresh()
 }
 async function documents(){
   const {keys}=await api('list');
   if(!keys.includes(key))key=keys.includes(project+'/MEMORY.md')?project+'/MEMORY.md':'@index';
   const r=await api('read',{key}),global=key==='@global';
   const entries=global?r.text.split('\n').filter(Boolean).map(s=>JSON.parse(s)):[];
   page.innerHTML=head('Documents',global?'Global entries are shared across chats. Use the pinned tag to prioritize a preference when global recall is enabled.':'Select a project above to browse its index, notes and references.')+
    select('Document',keys.map(k=>[k,keyName(k)]),key)+
    card(row((key.startsWith('@')?'':check('pins','Pin excerpt',data.cfg.pins.includes(key)))+
      check('excluded','Exclude from recall',data.cfg.excluded.includes(key))+check('private','Local recall only',data.cfg.private.includes(key)))+
      small('These controls affect memory retrieval and managed index injection. Direct file reads and prior chat messages are separate.')+btn('Flags','Save recall options'))+
    (global?'<div id="mmLedger"></div>'+btn('Add','Add preference'):text('Body',r.text,16))+
    row('<span class="grow" id="mmCount">'+small(N(r.text.length)+' characters · saved with revision history')+'</span>'+btn('Save','Save document',true))+'<div id="mmConflict" aria-live="polite"></div>';
   if(!global)id('Body').value=r.text;
   id('Document').onchange=()=>{if(!discard()){id('Document').value=key;return}key=id('Document').value;work(()=>show(1))};
   function ledger(){
     id('Ledger').innerHTML=entries.map((e,i)=>card(small(e.ts+' · '+e.source)+text('Note'+i,e.text,3)+field('Tags'+i,'Tags, separated by commas',(e.tags||[]).join(', '))+check('Delete'+i,'Remove on save',false))).join('');
   }
   function readEntries(){
     entries.forEach((e,i)=>{e.text=id('Note'+i).value;e.tags=id('Tags'+i).value.split(',').map(t=>t.trim()).filter(Boolean);e.remove=id('Delete'+i).checked})
   }
   if(global){
     ledger();
     click('Add',()=>{readEntries();entries.push({ts:new Date().toISOString(),source:'Manual',chat_id:'',text:'',tags:[]});
       const removed=entries.map(x=>x.remove);ledger();removed.forEach((v,i)=>id('Delete'+i).checked=!!v);dirty=true;id('Note'+(entries.length-1)).focus();count();dirty=true})
   }
   let flags=false;
   for(const k of ['pins','excluded','private'])if(id(k))id(k).onchange=()=>{flags=true;count()};
   function flagValues(){
     const cfg={};for(const k of ['pins','excluded','private'])if(id(k))cfg[k]=[...data.cfg[k].filter(v=>v!==key),...(id(k).checked?[key]:[])];
     return cfg
   }
   click('Flags',async()=>{const changed=global?entries.some((e,i)=>!e.ts||id('Delete'+i).checked||id('Note'+i).value!==e.text||id('Tags'+i).value!==(e.tags||[]).join(', ')):id('Body').value!==r.text;await updateOptions(flagValues());dirty=changed;flags=false;count();say('Recall options saved.')});
   function draft(){
     if(!global)return id('Body').value;
     readEntries();
     return entries.filter(e=>!e.remove&&e.text.trim()).map(({remove,...e})=>JSON.stringify(e)).join('\n')
   }
   const original=draft();
   function count(){
     const value=draft();
     dirty=flags||value!==original;
     id('Count').textContent=N([...value].length)+' characters'+(dirty?' - Unsaved changes':' - Saved')
   }
   function conflict(){
     const area=id('Conflict');
     area.innerHTML=card('<strong>File changed on disk. Your draft is still here.</strong>'+
       small('Compare or copy your draft before reloading. Reload replaces any unsaved changes.')+
       row(btn('CopyDraft','Copy draft')+btn('Compare','Compare')+btn('Reload','Reload from disk'))+
       '<div id="mmComparison"></div>');
     click('CopyDraft',async()=>{
       const result=await call('copy_text',draft());
       if(!result?.ok)throw Error('Copy failed. Your draft is still in the editor.');
       say('Draft copied.')
     });
     click('Compare',async()=>{
       const diff=await api('compare',{key,text:draft()});
       id('Comparison').innerHTML=pre(diff.diff);
       say('Minus lines are on disk. Plus lines are in your draft.')
     });
     click('Reload',async()=>{
       if(!discard())return;
       await documents();say('Reloaded from disk.')
     });
     area.scrollIntoView({block:'nearest'});
     say('Save stopped. The file changed on disk.',true)
   }
   click('Save',async()=>{
     const body=draft();
     let saved;
     try{
       saved=body===original?{unchanged:true}:await api('save',{key,text:body,revision:r.revision});
     }catch(e){
       if(!/File changed\. Reload before saving/i.test(e.message))throw e;
       conflict();return
     }
     if(flags)await updateOptions(flagValues());else await refresh();
     await show(1);say(saved?.unchanged?'Document unchanged. No revision created.':'Saved. The previous version is in Revisions.')
   });
   const editor=global?id('Ledger'):id('Body');
   editor.addEventListener('input',()=>{count();if(id('Comparison'))id('Comparison').textContent=''});
   count();
 }
 function search(){
   page.innerHTML=head('Search memory',project?'Look through this project and the global ledger.':'Search across your projects and global ledger.')+
   row(field('Query','Keywords or question',query)+btn('Search','Search',true))+
   (data.cfg.embedding?check('Semantic','Hybrid search · send query and eligible sections to the configured embedding server',false):'')+
   '<div id="mmResults"></div>';
   function render(){
     id('Results').innerHTML=hits.map((r,i)=>card(row('<b class="grow">'+E(r.title||keyName(r.key))+'</b>'+btn('Hit'+i,'Open'))+small(keyName(r.key)+(r.match?' · '+r.match:''))+pre(r.body))).join('');
     hits.forEach((r,i)=>click('Hit'+i,()=>openDoc(r.key)))
   }
   render();
   click('Search',async()=>{query=id('Query').value.trim();if(!query)return say('Enter search terms.');
     const result=await api('search',{query,semantic:!!id('Semantic')?.checked});
     hits=result.rows;render();say(hits.length+(hits.length===1?' result':' results')+(result.note?' · '+result.note:'')+(result.ms!=null?' · '+N(result.ms)+' ms':''))});
   id('Query').onkeydown=e=>{if(e.key==='Enter')id('Search').click()};
 }
 async function knowledge(){
   if(!project){page.innerHTML=head('Project knowledge','Choose a project above to record its current state, decisions or lessons.');return}
   const {rows}=await api('records');
   page.innerHTML=head('Project knowledge','Saved in history/deskpilot-records.md. Previous states and replaced records stay in the file and leave active recall.')+
    card(row(select('Kind',['Note','State','Decision','Lesson'].map(x=>[x,x]),'Note')+
      select('Previous',[['','New record'],...rows.map(r=>[r.id,'Replace '+r.title])],''))+text('Record','',5)+btn('RecordSave','Save record',true))+
    rows.map(r=>card('<b>'+E(r.title)+'</b>'+pre(r.body))).join('');
   monitor();
   click('RecordSave',async()=>{await api('record',{body:id('Record').value,kind:id('Kind').value,previous:id('Previous').value});await refresh();await show();say('Project knowledge saved.')})
 }
 function suggestions(){
   const items=data.queue.filter(q=>!project||q.project===project);
   page.innerHTML=head('Review suggestions','Review and edit each excerpt before saving it. Suggestions do not enter recall until approved.')+
   (!items.length?card(data.cfg.suggestions?'No suggestions waiting.':'Capture is off. Enable suggestions in Preferences.'):'')+
   items.map((q,i)=>card('<b>'+E(q.project)+'</b>'+small(q.source+' · '+at(q.at))+text('Draft'+i,q.body,7)+
     row(select('Type'+i,['Note','Decision','Lesson','State'].map(x=>[x,x]),'Note')+btn('Dismiss'+i,'Dismiss')+btn('Approve'+i,'Approve',true)))).join('');
   items.forEach((q,i)=>{
    for(const a of ['Approve','Dismiss'])click(a+i,async()=>{
      if(items.some((other,j)=>i!==j&&id('Draft'+j).value!==other.body)&&!confirm('Discard edits to other suggestions?'))return;
      await api(a==='Approve'?'record':'dismiss',{id:q.id,project:q.project,kind:id('Type'+i).value,body:id('Draft'+i).value});
      await refresh();await show();say(a==='Approve'?'Saved to project knowledge.':'Suggestion dismissed.')
    })
   });monitor()
 }
 async function preview(action,args={}){
   const r=await api(action,args);
   if(r.cancelled)return say('Cancelled.');
   if(!r.files.length){
     if(action==='restore'){
       page.innerHTML=head('No changes','This revision already matches the files on disk.')+row(btn('Back','Back')+'<button id="mmApply" disabled>Already restored</button>');
       click('Back',()=>show());say('No file changes needed.');return
     }
     return say('No file changes needed.')
   }
   page.innerHTML=head('Review changes','A backup will be made before applying these changes. Existing files shown below will be replaced with the previewed versions.')+
    row(btn('Back','Back')+btn('Apply','Apply '+r.files.length+(r.files.length===1?' file change':' file changes'),true))+
    card(r.files.map(k=>small(keyName(k))).join(''))+
    (r.issues||[]).filter(x=>/still exceeds|Kept important/.test(x)).map(small).join('')+
    (r.shortened?small('Long preview shortened to 180,000 characters.'):'')+
    '<pre>'+r.diff.split('\n').map(l=>'<span class="'+(l.startsWith('+')?'plus':l.startsWith('-')?'minus':'')+'">'+E(l)+'</span>').join('\n')+'</pre>'+
    (!r.diff?small('Review file metadata before applying.'):'');
   page.scrollTop=0;click('Back',()=>show());click('Apply',async()=>{
    await api(action,{...args,token:r.token});hits=[];await refresh();await show();say('Changes applied. Backups are available under Revisions.')
   })
 }
 let lastRebuild=null;
 function maintenance(){
   const p=data.projects.find(x=>x.name===project),issues=p?p.issues:data.issues;
   const receipt=data.rebuild?'Rebuilt '+at(data.rebuild.at)+' - '+N(data.rebuild.total)+' sections indexed.':lastRebuild?.root===data.root?lastRebuild.message:'';
   page.innerHTML=head('Maintenance',project?'Review unlisted documents, invalid links and aging notes. Long indexes can be split into complete sections. Ambiguous references stay unchanged.':'Review workspace registrations. Select a project above to check and repair its own index.')+
    card('<h3>'+(p?'Project index':'Workspace index')+'</h3>'+issues.map(x=>small('• '+x)).join('')+
      (!issues.length?small('No index issues detected.'):'')+(p?small(N(p.changes)+' proposed file changes including eligible section splits.'):'')+btn('Repair','Preview repairs',true))+
    card('<h3>Local search catalog</h3>'+small(data.fts?'SQLite FTS5 · sections are refreshed on search.':'SQLite keyword fallback · FTS5 unavailable.')+
      small('Rebuilding refreshes Markdown and clears cached embeddings. '+N(data.vectors||0)+' cached vectors across this workspace.')+row(btn('Rebuild','Rebuild catalog')+btn('ClearVectors','Clear vectors only'))+(receipt?'<p role="status" id="mmReceipt"><strong>'+E(receipt)+'</strong></p>':''))+
    card('<h3>Transfer all memory</h3>'+small('The ZIP contains workspace and project Markdown plus the global ledger. It can contain personal information. Review imported replacements before applying.')+
      row(btn('Export','Export ZIP')+btn('Import','Preview import')));
   click('Repair',()=>preview('repair'));click('Import',()=>preview('import'));
   click('Rebuild',async()=>{const r=await api('rebuild');lastRebuild={root:data.root,message:'Rebuilt at '+new Date().toLocaleTimeString()+' · '+N(r.total)+' sections indexed.'};await refresh();await show();id('Receipt')?.scrollIntoView({block:'nearest'});say(lastRebuild.message)});
   click('ClearVectors',async()=>{
     if(!confirm('Clear all cached vectors for this workspace? Your Markdown and keyword index will stay intact.'))return;
     await api('clear_vectors');await refresh();await show();say('Vector cache cleared.')
   });
   click('Export',async()=>{const r=await api('export');say(r.path?'Saved to '+r.path:'Export cancelled.')})
 }
 async function revisions(){
   const rows=(await api('history')).rows;
   page.innerHTML=head('Revisions','The most recent 100 backups for this workspace. Compare a backup with current files before restoring.')+
    (rows.length?rows.map((r,i)=>card(row('<b class="grow">'+E(r.reason)+'</b>'+btn('Review'+i,'Compare & restore'))+small(at(r.at))+small(r.files.map(keyName).join(' · ')))).join(''):card('No revisions yet.'));
   rows.forEach((r,i)=>click('Review'+i,()=>preview('restore',{id:r.id})))
 }
 async function activity(){
   const events=(await api('activity')).events.filter(e=>!project||project===e.project||e.files?.some(k=>k.startsWith(project+'/')));
   page.innerHTML=head('Activity','Recent changes and retrieved excerpts prepared for chats, agents and workflow steps. Tokens are estimates for these excerpts only.')+
    (events.length?events.map(e=>card('<b>'+E(e.kind)+'</b>'+small([at(e.at),e.project,e.who,e.model,e.tokens?'≈ '+N(e.tokens)+' tokens':''].filter(Boolean).join(' · '))+
      small(e.files.map(keyName).join(' · '))+(e.excerpt?'<details><summary>View retrieved text</summary>'+pre(e.excerpt)+'</details>':''))).join(''):card('No activity recorded yet.'))
 }
 function preferences(){
   const c=data.cfg,num=(k,t)=>field(k,t,c[k],'number'),flag=(k,t)=>check(k,t,c[k]);
   page.innerHTML=head('Memory preferences','Settings apply to this workspace. Automatic retrieval leaves the model free to investigate other sources.')+
    card('<h3>Context budgets</h3>'+small('Workspace index · '+N(data.workspace_chars)+' characters. Adjust in Settings → Chats and memory. Zero disables the respective automatic allowance.')+
     '<div class="pair">'+num('project','Project index · characters')+num('recall','Chat excerpts · characters')+num('agent','Agent & workflow excerpts · characters')+num('stale','Review age · days')+'</div>'+
     small('Near a full context, DeskPilot reduces the allowance. Explicit model searches are separate.'))+
    card('<h3>Recall and privacy</h3>'+flag('automatic','Automatically retrieve relevant excerpts')+
     (data.search_off?'<p role="status"><strong>Automatic excerpts paused.</strong> Memory search is Off. Enable it in the Memory permissions group to allow retrieval. Your preference is saved.</p>':'')+
     flag('local_only','Limit new memory searches and recall to loopback or private IP endpoints')+
     flag('global_recall','Include matching global preferences and pinned entries')+
     flag('cross','Allow recall and model searches across projects')+
     small('Tools off or disabling Memory search also pauses automatic chat excerpts. Existing index injection is separate. Mark an index Local recall only in Documents to withhold it from remote connections. Direct file tools, shared team notes, chat history and explicit ledger reads are separate. Hostnames other than localhost count as remote. Retrieved excerpts are stored in local Activity.'))+
    card('<h3>Learning and upkeep</h3>'+flag('suggestions','Queue excerpts after completed turns, compaction and successful agent reports')+
     flag('maintain','Back up and maintain the project index automatically after a new memory note')+
     small('Maintenance can move detailed sections to separate Markdown files, add pointers and repair line endings. Preview it in Maintenance first.'))+
    card('<h3>Optional semantic search</h3>'+small('Use an independent CPU or GPU embedding server. DeskPilot sends the query and uncached memory sections in scope, then stores vectors on this PC. Keyword search still works offline.')+
     row(btn('LocalOllama','Use local Ollama')+small('Requires Ollama with nomic-embed-text installed.'))+
     field('embedding','Embeddings URL',c.embedding)+field('embedding_model','Embedding model ID',c.embedding_model)+
     flag('embedding_lan','Allow a trusted LAN embedding server')+
     small('Use localhost or a private IP, e.g. http://192.168.1.20:11434/v1/embeddings. HTTP is unencrypted. Excluded documents and local-only documents are never embedded over LAN.')+
     flag('embedding_auto','Include semantic matches in automatic chat, agent and workflow recall')+
     (project?check('SkipProject','Keep automatic recall keyword-only for '+project,(c.embedding_skip||[]).includes(project)):'')+
     small('Optional. Run Hybrid search first to warm the cache. Automatic recall may send your prompt to the embedding server. Leave unchecked for manual searches only.')+
     row(btn('TestEmbedding','Test connection')+'<small id="mmProbeResult" role="status"></small>')+
     small('The test sends a sample phrase only. Clear the URL and turn off automatic semantic matches to disconnect.'))+
    btn('Prefs','Save preferences',true);
   click('LocalOllama',()=>{
     id('embedding').value='http://127.0.0.1:11434/v1/embeddings';
     id('embedding_model').value='nomic-embed-text';
     id('embedding_lan').checked=false;dirty=true;
     id('ProbeResult').textContent='Test the connection before saving.';
   });
   click('TestEmbedding',async()=>{
     const status=id('ProbeResult');
     status.textContent='Testing…';
     try{
       const r=await api('test_embedding',{cfg:{embedding:id('embedding').value.trim(),embedding_model:id('embedding_model').value.trim(),embedding_lan:id('embedding_lan').checked}});
       status.textContent='Connected · '+N(r.dimensions)+' dimensions · '+N(r.milliseconds)+' ms';
     }catch(e){status.textContent=e.message;throw e}
   });
   monitor();click('Prefs',async()=>{
     const values={};
     for(const [k,v] of Object.entries(c)){
       const x=id(k);if(!x||Array.isArray(v))continue;
       values[k]=typeof v==='boolean'?x.checked:typeof v==='number'?Number(x.value):x.value.trim();
       if(typeof v==='number'&&(!x.value||!Number.isSafeInteger(values[k])||values[k]<0||values[k]>100000))return say('Enter whole numbers from 0 to 100,000.',true)
     }
     if(project&&id('SkipProject'))values.embedding_skip=[...(c.embedding_skip||[]).filter(n=>n!==project),...(id('SkipProject').checked?[project]:[])];
     await updateOptions(values);await show();say('Preferences saved.')
   })
 }
 $('memoryOpen').onclick=()=>{
   if(dlg.open||busy)return;
   project=(Array.isArray(S.chats)?S.chats:[]).find(c=>c.id===S.current)?.project||'';key='';query='';hits=[];dirty=false;
   data=null;page.textContent='Reading memory indexes…';nav.innerHTML='';scope.innerHTML='';dlg.showModal();
   work(async()=>{await refresh();await show(0)})
 };
 scope.onchange=()=>{if(!discard()){scope.value=project;return}work(()=>move(scope.value,tab))};
 $('mRefresh').onclick=()=>{if(discard())work(async()=>{hits=[];await refresh();await show(data?tab:0)})};
 $('mClose').onclick=()=>{if(!busy&&discard())dlg.close()};
 dlg.oncancel=e=>{if(busy||!discard())e.preventDefault()};
 dlg.onclose=()=>{serial++;page.innerHTML='';nav.innerHTML='';data=null;hits=[];dirty=false};
 dlg.addEventListener('keydown',e=>e.stopPropagation())
})();
