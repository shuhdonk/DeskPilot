(function projectHub(){
 const hub=$('hub'), page=$('hubPage'), drop=$('projectDrop'), esc=pEsc;
 const sections=['Overview','Profile','Instructions','Memory','Files','Tasks','Commands','Snapshots'];
 const commands=['run','build','test','package'];
 let projects=[],templates=[],p=null,seq=0,dirty=false,tab='',working=false,models={};
 const q=s=>page.querySelector(s), all=s=>[...page.querySelectorAll(s)];
 const options=(values,value)=>values.map(x=>'<option'+(x===value?' selected':'')+'>'+esc(x)+'</option>').join('');
 const button=(label,cls='')=>'<button class="'+cls+'">'+esc(label)+'</button>';
 const row=html=>'<div class="hrow">'+html+'</div>';
 const input=(key,label,value='',max=2000)=>'<label class="grow">'+esc(label)+'<input maxlength="'+max+'" data-field="'+key+'" value="'+esc(value)+'"></label>';
 const area=(key,label,value,lines,max)=>'<label>'+esc(label)+'<textarea data-field="'+key+'" rows="'+lines+'" maxlength="'+max+'">'+esc(value)+'</textarea></label>';
 function note(text='',bad=false){$('hubNote').textContent=text;$('hubNote').classList.toggle('bad',bad)}
 async function apiHub(action,data={}){
  const ticket=seq;
  const r=await call('projects',action,data);
  if(ticket!==seq||(!hub.open&&!resumeProjects))return null;
  if(!r||r.error){note(r?.error||'Project request failed.',true);return null}
  return r.cancelled?null:r
 }
 function leave(){
  if(working)return false;
  if(dirty&&!window.confirm('Discard unsaved project changes?'))return false;
  dirty=false;return true
 }
 function close(){if(leave()){seq++;hub.close()}}
 hub.oncancel=e=>{e.preventDefault();close()};
 hub.addEventListener('keydown',e=>e.stopPropagation());
 $('hubClose').onclick=close;
 $('hubOpen').innerHTML=deskIcon('layout')+'Projects';
 $('hubOpen').onclick=async()=>{
  deskClose();hub.showModal();page.innerHTML='';$('hubFind').value='';$('hubList').innerHTML='';
  seq++;note('Loading projects…');
  const ticket=seq;
  const [r,m]=await Promise.all([apiHub('list'),call('model_menu')]);
  if(!r||ticket!==seq)return;
  projects=r.projects;templates=r.templates;models=m||{};
  const current=projects.find(x=>x.name===S.project)||projects.find(x=>x.name===pref.lastProject)||projects[0];
  if(current)show(current);
  else welcome()
 };
 function list(){
  const needle=$('hubFind').value.toLowerCase();
  const rows=projects.filter(x=>(x.name+' '+x.folder).toLowerCase().includes(needle));
  $('hubList').innerHTML=rows.map(x=>'<button class="'+(p?.name===x.name?'active':'')+'">'+esc(x.name)+'<small>'+esc(x.status||'Active')+' · '+x.tasks.filter(t=>t.state!=='Done').length+' open</small></button>').join('')||'<small>No matching projects</small>';
  $('hubList').querySelectorAll('button').forEach((b,i)=>b.onclick=()=>{if(leave())show(rows[i])})
 }
 $('hubFind').oninput=list;
 function reset(){seq++;note();page.scrollTop=0;dirty=false}
 function welcome(){
  reset();p=null;list();
  page.innerHTML='<h2>Start a project</h2><p>Bring an existing folder into DeskPilot or start from a template. Your files stay where they are.</p>'+button('Browse for a folder','primary')+'<h3>Templates</h3><div class="cards">'+templates.map(t=>button(t)).join('')+'</div>';
  q('.primary').onclick=()=>browse(false);
  all('.cards button').forEach((b,i)=>b.onclick=()=>create('',templates[i]))
 }
 async function browse(newProject){
  if(!leave())return;
  const r=await apiHub('pick');
  if(r)create(r.folder,newProject?templates[0]:'')
 }
 $('hubImport').onclick=()=>browse(false);
 $('hubNew').onclick=()=>{if(leave())create('',templates[0])};
 drop.ondragover=e=>{e.preventDefault();drop.classList.add('over')};
 drop.ondragleave=()=>drop.classList.remove('over');
 drop.ondrop=e=>{e.preventDefault();drop.classList.remove('over');note('If the folder path is unavailable, use Import folder.')};
 window.projectDrop=folder=>{if(!hub.open)return;if(!folder){note('Drop one folder, or use Import folder.',true);return}if(leave())create(folder,'')};
 function folderField(value,label){
  return row('<label class="grow">'+label+'<input data-field="folder" value="'+esc(value)+'" readonly placeholder="Choose a folder"></label>'+button('Browse','pick'))
 }
 function pick(after){
  q('.pick').onclick=async()=>{
    const r=await apiHub('pick');if(!r)return;
    q('[data-field=folder]').value=r.folder;dirty=true;if(after)after(r.folder)
  }
 }
 function destinationPreview(){
  const field=q('[data-field=name]'),parent=q('[data-field=folder]'),box=q('#destination'),save=q('.primary');
  let generation=0,timer;
  function update(search=false){
   search=search===true;
   const current=++generation,name=field.value,folder=parent.value;
   clearTimeout(timer);save.disabled=true;save.textContent='Create project';
   delete save.dataset.destination;delete save.dataset.nested;
   box.textContent=name.trim()?(search?'Searching workspace…':'Checking folders…'):'Enter a name to see the destination.';
   if(!name.trim())return;
   timer=setTimeout(async()=>{
    if(!box.isConnected||current!==generation)return;
    const r=await call('projects','preview',{name,folder,search});
    if(!box.isConnected||current!==generation)return;
    if(!r||r.error||r.warning){box.textContent=r?.error||r?.warning||'Could not check the destination.';return}
    const matches=r.matches.map(item=>{
     const linked=projects.find(x=>x.name===item.profile)||projects.find(x=>x.folder===item.folder);
     return {...item,linked}
    });
    let warning=r.registered?'This project name is already registered. Open it or change the name.':
      r.exists?'That path already exists. Choose a folder below or change the name.':
      r.nested?'The new folder would repeat its parent’s name.':
      matches.length?'Similar folders already exist. Choose one or create a separate project.':'';
    box.innerHTML=(r.destination?'<small>New project folder</small><p class="targetPath">'+esc(r.destination)+'</p>':'<p>Choose a parent folder to preview the new path.</p>')+
     (warning?'<p class="targetWarning">'+esc(warning)+'</p>':'')+
     matches.map(x=>'<div class="targetMatch"><span class="grow">'+esc(x.folder)+'</span>'+
       button(x.linked?'Open '+x.linked.name:'Use this folder')+'</div>').join('')+
     (r.limited?'<small>Only some matching locations could be checked.</small>':'')+
     (r.searchable&&!search?button('Search deeper in workspace','findFolders'):search&&!matches.length?'<small>No matching folders found in the locations checked.</small>':'');
    if(q('.findFolders'))q('.findFolders').onclick=()=>update(true);
    box.querySelectorAll('.targetMatch button').forEach((b,i)=>b.onclick=()=>{
     const item=matches[i];
     if(item.linked)show(item.linked);
     else create(item.folder,'',r.registered?'':name)
    });
    if(!r.destination||r.exists||r.registered)return;
    save.dataset.destination=r.destination;
    if(r.nested){save.dataset.nested='yes';save.textContent='Create nested project'}
    else if(matches.length)save.textContent='Create separate project';
    save.disabled=false
   },180)
  }
  field.addEventListener('input',update);update();return update
 }
 function create(folder,template,suggested){
  reset();p=null;list();tab='Create';
  page.innerHTML='<h2>'+(template?'New project':'Import existing folder')+'</h2><p>'+(template?'Creates a new subfolder using the normalized project name. Existing folders are left untouched.':'DeskPilot checks file types and framework markers. Importing does not move files or run commands.')+'</p>'+
   (template?'<div class="pair">':'')+input('name','Project name',suggested??folder.split(/[\\/]/).pop(),80)+
   (template?'<label>Template<select data-field="template">'+options(templates,template)+'</select></label></div>':'')+
   folderField(folder,template?'Parent folder':'Project folder')+(template?'<div id="destination" aria-live="polite"></div>':'<div id="analysis"></div>')+
   (template?'':'<div class="pair">'+input('language','Language')+input('framework','Framework')+'</div>')+button(template?'Create project':'Import project','primary');
  async function inspect(path){
   const el=q('#analysis');el.textContent='Checking files…';
   const r=await apiHub('analyze',{folder:path});
   if(!r||q('[data-field=folder]').value!==path)return;
   el.textContent=r.count+(r.partial?'+':'')+(r.count===1&&!r.partial?' file found':' files found');
   for(const k of ['language','framework'])q('[data-field='+k+']').value=r[k]
  }
  if(folder&&!template)inspect(folder);
  pick(template?destinationPreview():inspect);bindSave()
 }
 function bindSave(){
  q('.primary').onclick=async()=>{
   if(working)return;
   const data={...p};
   all('[data-field]').forEach(el=>data[el.dataset.field]=el.value);
   if(tab==='Create'&&(!data.folder||!data.name.trim())){note('Choose a folder and enter a name.',true);return}
   if(tab==='Create'&&data.template){
    const action=q('.primary');
    if(action.disabled||!action.dataset.destination)return;
    data.destination=action.dataset.destination;
    if(action.dataset.nested){
     if(!confirm('Create a second folder with the same project name?\n\n'+data.destination+'\n\nCancel to choose an existing folder instead.'))return;
     data.confirm_nested=data.destination
    }
   }
   if(tab==='Tasks'&&q('#taskTitle').value.trim())q('.add').click();
   if(tab==='Tasks')data.tasks=all('.task').map(el=>({title:el.querySelector('input').value.trim(),state:el.querySelector('select').value}));
   working=true;page.inert=true;
   let r;
   try{r=await apiHub('save',data)}finally{working=false;page.inert=false}
   if(!r)return;
   projects=[r.profile,...projects.filter(x=>x.name!==r.profile.name)];
   show(r.profile,tab==='Create'?'Overview':tab);note('Saved '+r.profile.name)
  }
 }
 async function develop(rel='',game=false){
  if(!leave())return;
  const r=await call('open_development',p,rel,game);
  if(r?.ok)close();else note(r?.error||'Could not open Develop.',true)
 }
 function show(project,section='Overview'){
  reset();p=project;tab=section;list();
  if(pref.lastProject!==p.name){pref.lastProject=p.name;rememberUI()}
  page.innerHTML=row('<h2 class="grow">'+esc(p.name)+'</h2>'+button('Develop ↗','develop'))+'<p>'+esc(p.folder)+'</p><nav>'+sections.map(x=>button(x,x===tab?'active':'')).join('')+'</nav><div id="hubContent"></div>';
  q('.develop').insertAdjacentHTML('beforebegin',button('Game Studio','openGame'));
  q('.openGame').onclick=()=>develop('',true);
  q('.develop').onclick=()=>develop();
  all('nav button').forEach((b,i)=>b.onclick=()=>{if(leave())show(p,sections[i])});
  const box=q('#hubContent');
  if(tab==='Snapshots'){snapshots(box);return}
  if(tab==='Overview'){overview(box);return}
  if(tab==='Files'){explore();return}
  if(tab==='Memory'){editMemory(box);return}
  if(tab==='Profile'){
   const names=modelNames();
   box.innerHTML=folderField(p.folder,'Project folder')+'<div class="pair">'+input('language','Language',p.language)+input('framework','Framework',p.framework)+
    '<label>Model for new chats<select data-field="model">'+options(names,p.model)+'</select></label><label>Status<select data-field="status">'+options(['Active','Paused','Complete'],p.status)+'</select></label></div>'+
    area('development','Development settings and conventions',p.development,4,2000)+'<p>These settings guide linked chats. A chat keeps its own model, and you can change it at the top of the window. The global File Workspace stays unchanged.</p>';
   pick()
  }
  if(tab==='Instructions')box.innerHTML='<p>Added to linked conversations on the next turn, except in Studio pure mode.</p>'+area('instructions','Project instructions',p.instructions,13,8000);
  if(tab==='Tasks'){
   box.innerHTML='<div id="tasks"></div>'+row('<input class="grow" id="taskTitle" maxlength="300" placeholder="New task" aria-label="New task">'+button('Add task','add'))+'<p>Use Save changes to keep edits and removals.</p>';
   function task(t){
    q('#tasks').insertAdjacentHTML('beforeend','<div class="task hrow"><input aria-label="Task title" class="grow" maxlength="300" value="'+esc(t.title)+'"><select aria-label="Task status">'+options(['To do','Doing','Done'],t.state)+'</select>'+button('Remove')+'</div>');
    const el=q('#tasks').lastElementChild, state=el.querySelector('select');
    state.onchange=()=>el.classList.toggle('done',state.value==='Done');state.onchange();
    el.querySelector('button').onclick=()=>{el.remove();dirty=true}
   }
   p.tasks.forEach(task);
   const field=q('#taskTitle');
   q('.add').onclick=()=>{if(field.value.trim()){task({title:field.value.trim()});field.value='';dirty=true;field.focus()}};
   field.onkeydown=e=>{if(e.key==='Enter')q('.add').click()}
  }
  if(tab==='Commands'){
   box.innerHTML='<p>Runs in the project folder using the system shell. Review each command before starting it. See Activity for output and Stop.</p>'+commands.map(k=>row(input(k,k[0].toUpperCase()+k.slice(1),p[k])+button('Start','start'))).join('');
   all('.start').forEach((b,i)=>b.onclick=async()=>{
    if(dirty){note('Save your changes first.',true);return}
    const kind=commands[i];b.disabled=true;
    const r=await apiHub('execute',{...p,cid:S.current,kind,command:p[kind]});b.disabled=false;
    if(r?.ok){close();revealPanel('shell')}
   })
  }
  box.insertAdjacentHTML('beforeend',button('Save changes','primary'));bindSave()
 }
 page.addEventListener('input',e=>{if(e.target.matches('[data-field],.task input,.task select,#taskTitle'))dirty=true});
 async function snapshots(box,chosen=''){
  const model={name:p.name,updated:p.updated};
  const data=await apiHub('snapshot_list',model);
  if(!data||!box.isConnected||tab!=='Snapshots')return;
  const items=data.items,green=data.working,good=items.find(x=>x.id===green);
  const time=x=>new Date(x.created*1000).toLocaleString();
  const names=items.map(x=>'<option value="'+esc(x.id)+'">'+(x.id===green?'★ ':'')+esc(x.title)+' · '+time(x)+'</option>').join('');
  box.innerHTML='<div class="snapshotTop">'+row('<input id="snapName" class="grow" placeholder="Name this version, e.g. Playable level 1" aria-label="Snapshot name" maxlength="120">'+button('Save snapshot','primary'))+
   '<small>Snapshots cover saved project files, including binary assets. Git metadata, linked paths, build and dependency folders, local environment files and common key files are excluded.</small>'+
   '<small>Limits · 128 MiB per file, 2 GiB or 30,000 files per project. Stored locally until removed outside DeskPilot.</small></div>'+
   (good?'<div class="working">'+row('<div class="grow"><small>★ Last known working version</small><strong>'+esc(good.title)+'</strong><small>'+time(good)+'</small></div>'+button('Review restore','quickRestore'))+'</div>':'')+
   (!items.length?'<h3>No snapshots yet</h3><p>Save a named version or let DeskPilot capture a restore point before an AI edit.</p>':
   '<h3>Compare versions</h3>'+row('<select aria-label="From" class="grow" id="snapLeft"><option value="">Current files</option>'+names+'</select><span>→</span><select class="grow" aria-label="To" id="snapRight">'+names+'</select>'+button('Compare','snapCompare'))+
   '<div id="snapDiff"></div><h3>Timeline</h3>'+row('<input id="snapFilter" type="search" placeholder="Find a snapshot or conversation" class="grow"><select class="grow" id="snapKind" aria-label="Filter snapshot type"><option value="">All versions</option><option value="named">Named</option><option value="auto">Automatic</option><option value="safety">Before restore</option></select>')+'<div id="snapTimeline"></div>');
  async function mutate(action,args,message){
   if(working)return;
   working=true;page.inert=true;note(message);
   let result;
   try{result=await apiHub('snapshot_'+action,{...model,...args})}
   finally{working=false;page.inert=false}
   if(!result)return;
   await snapshots(box,result.id||args.id);
   note(action==='restore'?result.restored+(result.restored===1?' file':' files')+' restored. A safety snapshot was saved. Reopen any changed files in Develop.':
    action==='mark'?(args.id?'Last known working version updated.':'Working marker cleared.'):'Snapshot saved.')
  }
  const title=q('#snapName');
  q('.primary').onclick=()=>mutate('save',{title:title.value},'Saving project files…');
  title.onkeydown=e=>{if(e.key==='Enter')q('.primary').click()};
  const scope=document.createElement('details');
  scope.innerHTML=`<summary>Snapshot coverage and warnings</summary>
    <p>Excluded project-relative paths, one per line. * matches within a name. Protected files always stay excluded.</p>
    <textarea rows="6" aria-label="Snapshot exclusions" style="width:100%"></textarea>
    <div style="display:flex;flex-wrap:wrap;gap:6px"><button type="button">Preview only</button><button type="button">Save exclusions</button><button type="button">Reset to defaults</button></div>
    <pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:220px;overflow:auto"></pre>`;
  const editor=scope.querySelector('textarea'), output=scope.querySelector('pre');
  function coverage(data,preview=false){
    const info=data.report||{};
    if(!preview) editor.value=(data.rules||[]).join('\n');
    const warnings=info.errors||[];
    output.textContent=[preview?'Preview only':'Latest saved snapshot',
      info.count==null?'No capture report yet':`${info.count} included · ${info.size.toLocaleString()} bytes`,
      ...warnings,...Object.entries(info.excluded||{}).map(([k,v])=>k+' — '+v)].join('\n');
    if(warnings.length)scope.open=true;
  }
  scope.querySelectorAll('button').forEach((b,i)=>b.onclick=async()=>{
    const action=['preview','policy','reset'][i];
    const data=await apiHub(i?'snapshot_policy':'snapshot_preview',{...model,reset:i===2,rules:editor.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)});
    if(data){if(i&&box.isConnected)await snapshots(box);else coverage({report:data},true);}
  });
  q('.snapshotTop').append(scope);
  coverage(data);
  if(data.warnings?.length){
    scope.open=true;
    const warnings=document.createElement('p');
    warnings.style.whiteSpace='pre-wrap';
    warnings.textContent=data.warnings.map(w=>time(w)+' · '+w.kind+' · No usable snapshot saved: '+w.error).join('\n');
    scope.prepend(warnings);
  }
  if(!items.length)return;
  const left=q('#snapLeft'),right=q('#snapRight'),out=q('#snapDiff');
  if(chosen&&items.some(x=>x.id===chosen))right.value=chosen;
  let revision=0;
  left.onchange=right.onchange=()=>{revision++;out.replaceChildren()};
  async function compare(){
   const args={...model,left:left.value,right:right.value},ticket=++revision;
   if(args.left===args.right){note('Choose two different versions.',true);return}
   out.textContent='Comparing files…';note();
   const r=await apiHub('snapshot_compare',args);
   if(ticket!==revision)return;
   out.replaceChildren();if(!r)return;
   if(!r.rows.length){out.textContent='No differences in shared coverage. Exclusions and unrecorded legacy paths are not compared.';return}
   const live=!args.left,removed=r.rows.filter(x=>x.state==='Removed').length;
   out.innerHTML='<p>'+r.rows.length+(r.rows.length===1?' difference':' differences')+' · '+(live?'Select files to restore. Files added since the snapshot are kept unless explicitly selected for removal.':'Comparing saved versions. Choose Current files on the left to restore.')+'</p>'+
    (live?row(button('Select restorable','snapAll')+button('Clear','snapNone')+'<span class="grow"></span>'+button('Restore selected','restoreFiles')):'')+
    '<div class="snapshotFiles"></div><div id="snapPreview"></div>';
   const entries=q('.snapshotFiles'), preview=q('#snapPreview'),checks=[];
   let diffTicket=0;
   for(const change of r.rows){
    const el=document.createElement('div');el.className='hrow change';
    el.innerHTML=(live?'<input type="checkbox" aria-label="Select '+esc(change.path)+'">':'')+'<button class="grow">'+esc(change.path)+'</button><small class="'+(change.state==='Removed'?'doff':'')+'">'+(live?({Added:'Recreate',Removed:'Remove',Modified:'Replace'})[change.state]:change.state)+'</small>';
    if(live){
     const check=el.querySelector('input');
     checks.push({check,...change});check.onchange=()=>count()
    }
    el.querySelector('button').onclick=async()=>{
     const i=++diffTicket;preview.textContent='Loading comparison…';
     const d=await apiHub('snapshot_diff',{...args,path:change.path});
     if(i!==diffTicket||!d)return;
     preview.innerHTML='<pre>'+d.diff.split('\n').map(s=>'<span class="'+(s.startsWith('+')?'dalways':s.startsWith('-')?'doff':'')+'">'+esc(s)+'</span>').join('\n')+'</pre>'
    };
    entries.append(el)
   }
   function count(){
    const n=checks.filter(x=>x.check.checked).length;
    const b=q('.restoreFiles');b.disabled=!n;b.textContent='Restore selected ('+n+')'
   }
   if(live){
    q('.snapAll').onclick=()=>{checks.forEach(x=>x.check.checked=x.state!=='Removed');count()};
    q('.snapNone').onclick=()=>{checks.forEach(x=>x.check.checked=false);count()};
    q('.restoreFiles').onclick=()=>{
     const selected=checks.filter(x=>x.check.checked),remove=selected.filter(x=>x.state==='Removed');
     if(!selected.length||!confirm('Restore '+selected.length+(selected.length===1?' selected file':' selected files')+' from “'+items.find(x=>x.id===args.right).title+'”?'+
       (remove.length?'\n\nRemove '+remove.length+(remove.length===1?' file':' files')+' absent from that snapshot:\n'+remove.slice(0,10).map(x=>x.path).join('\n'):'')+
       '\n\nDeskPilot will save the current files first. Stop external programs that are writing to this folder.'))return;
     mutate('restore',{id:args.right,expected:r.expected,paths:selected.map(x=>x.path)},'Saving a safety snapshot and restoring files…')
    };
    count()
   }
  }
  function review(id){left.value='';right.value=id;compare();out.scrollIntoView({block:'nearest'})}
  q('.snapCompare').onclick=compare;
  if(good)q('.quickRestore').onclick=()=>review(green);
  function timeline(){
   const needle=q('#snapFilter').value.toLowerCase(),kind=q('#snapKind').value;
   const rows=items.filter(x=>(!kind||x.kind===kind)&&(x.title+' '+x.chat).toLowerCase().includes(needle));
   const target=q('#snapTimeline');
   target.innerHTML=rows.map(x=>'<article class="version'+(x.id===green?' verified':'')+'"><div class="grow"><small>'+time(x)+' · '+esc(x.kind)+'</small><b>'+(x.id===green?'★ ':'')+esc(x.title)+'</b><small>'+x.count+(x.count===1?' file':' files')+' · '+(x.size/1048576).toFixed(2)+' MiB</small>'+
      (x.cid?'<button class="sourceChat" title="Open conversation">'+esc(x.chat||'Chat')+' · '+x.messages+' messages</button>':'')+'</div>'+
       button('Compare / restore','restoreOne')+button(x.id===green?'Unmark':'Mark working','markGood')+'</article>').join('')||'<small>No matching snapshots.</small>';
   target.querySelectorAll('article').forEach((el,i)=>{
    const x=rows[i],chat=el.querySelector('.sourceChat');
    el.querySelector('.restoreOne').onclick=()=>review(x.id);
    el.querySelector('.markGood').onclick=()=>{
     if(x.id===green||confirm('Have you verified that “'+x.title+'” works? Mark it as the recovery version for this project.'))
      mutate('mark',{id:x.id===green?'':x.id},'Updating working version…')
    };
    if(chat)chat.onclick=async()=>{
      const r=await call('select_chat',x.cid);
      if(r?.current===x.cid)close();else note('This conversation is no longer available.',true)
    }
   })
  }
  q('#snapFilter').oninput=q('#snapKind').onchange=timeline;timeline()
 }

 // "Use current model" is how a project without a model of its own has always been saved.
 function modelNames(){
  return [...new Set(['Use current model',...(models.profiles||[]).map(m=>m.name),...(models.models||[]).map(m=>'Model · '+m),...(p.model?[p.model]:[])])]
 }
 async function overview(box){
  const open=p.tasks.filter(t=>t.state!=='Done'),linked=S.chats.find(x=>x.id===S.current)?.project===p.name;
  box.innerHTML=row(button(linked?'Linked to current chat':'Link current chat','primary')+button('New chat here','newHere')+
    '<label class="startModel">New chats start with <select id="startModel">'+options(modelNames(),p.model||'Use current model')+'</select></label><small>'+esc([p.language,p.framework].filter(Boolean).join(' · '))+'</small>')+
    '<div class="cards"><button><small>Status</small><strong>'+esc(p.status||'Active')+'</strong></button><button><small>Open tasks</small><strong>'+open.length+' / '+p.tasks.length+'</strong></button><button><small>Files</small><strong id="fileCount">…</strong></button></div>'+
    '<h3>Up next</h3>'+open.slice(0,4).map(t=>'<p>'+esc(t.title)+' · '+esc(t.state)+'</p>').join('')+
    (!open.length?'<p>No open tasks</p>':'')+'<h3>Recently modified</h3><div id="recentFiles"></div>';
  q('.primary').disabled=linked||!S.current||S.busy;
  if(S.busy&&!linked)q('.primary').title='The open chat is working. You can link it when it has finished.';
  async function link(fresh){
   if(working)return;
   if(!fresh&&S.project&&S.project!==p.name&&!confirm('Move the current chat from '+S.project+' to '+p.name+'?'))return;
   working=true;
   try{
    const target=fresh?await createVisibleChat():S;
    if(!target?.current||target.error){note('Could not select a chat.',true);return}
    const r=await apiHub('link',{...p,cid:target.current,fresh});
    if(r?.linked){
      await call('state');
      if(fresh){hub.close();revealCreatedChat(target.current);$('text').focus()}
      else if(box.isConnected){show(p);note('Linked to '+p.name)}
    }
   }finally{working=false}
  }
  q('.primary').onclick=()=>link(false);
  q('.newHere').onclick=()=>link(true);
  q('#startModel').options[0].text='The default model';
  q('#startModel').onchange=async e=>{
    const r=await apiHub('save',{...p,model:e.target.value});if(!r)return;
    projects=[r.profile,...projects.filter(x=>x.name!==r.profile.name)];
    show(r.profile);note('New chats in '+r.profile.name+' start with '+(r.profile.model==='Use current model'?'the default model':r.profile.model)+'. Open chats keep theirs.')
  };
  all('.cards button').forEach((b,i)=>b.onclick=()=>show(p,['Profile','Tasks','Files'][i]));
  const r=await apiHub('analyze',p);if(!r||!box.isConnected)return;
  q('#fileCount').textContent=r.count+(r.partial?'+':'');
  q('#recentFiles').innerHTML=r.recent.map(([stamp,path])=>'<button class="entry">'+esc(path)+'<small>'+new Date(stamp*1000).toLocaleString()+'</small></button>').join('')||'<p>No files found</p>';
  all('.entry').forEach((b,i)=>b.onclick=()=>{show(p,'Files');explore(r.recent[i][1])})
 }
 async function editMemory(box){
  const r=await apiHub('memory',p);if(!r)return;
  box.innerHTML='<p>'+esc(r.path)+'</p>'+area('text','Project memory · adjust the index budget in Memory',r.text,13,500000)+button('Save memory','primary');
  q('.primary').onclick=async()=>{
    if(working)return;
    working=true;page.inert=true;
    try{
      const next=await apiHub('memory',{...p,text:q('textarea').value,revision:r.revision});
      if(next){r.revision=next.revision;dirty=false;note('Project memory saved.')}
    }finally{working=false;page.inert=false}
  }
 }
 async function explore(rel='',query='',line=0){
  seq++;note();const box=q('#hubContent');
  const parent=rel.split('/').slice(0,-1).join('/');
  box.innerHTML=row(button('Root','root')+(rel?button('Up','up'):'')+'<input type="search" aria-label="Project search" placeholder="Find filenames or text" class="grow" value="'+esc(query)+'">'+button('Search','search'))+
    '<h3>'+esc(rel||p.name)+'</h3><p>Hidden files, dependency and build folders are skipped. Search checks text files up to 1 MB.</p><div id="results">Loading…</div>';
  q('.root').onclick=()=>explore();if(rel)q('.up').onclick=()=>explore(parent);
  q('.search').onclick=()=>explore('',q('input').value.trim());q('input').onkeydown=e=>{if(e.key==='Enter')q('.search').click()};
  const r=await apiHub('files',{...p,rel,query:rel?'':query});if(!r)return;
  const out=q('#results');
  if(r.partial)note('Partial results. A file, time, size or result limit was reached.');
  if('text' in r){
   out.innerHTML=button('Open in editor','editorOpen')+(query?button('Back to results','back'):'')+'<pre>'+r.text.split('\n').map((s,i)=>i+1===line?'<mark>'+esc(s)+'</mark>':esc(s)).join('\n')+'</pre>';
   q('.editorOpen').onclick=()=>develop(rel);
   if(query)q('.back').onclick=()=>explore('',query);
   q('mark')?.scrollIntoView({block:'center'});return
  }
  out.innerHTML=r.rows.map(([dir,path,detail])=>'<button class="entry">'+(dir?'▸  ':'')+esc(query?path:path.split('/').pop())+'<small>'+esc(detail)+'</small></button>').join('')||'<p>No matches or empty folder</p>';
  all('.entry').forEach((b,i)=>b.onclick=()=>explore(r.rows[i][1],query,r.rows[i][3]))
 }
})();
function applyTheme(t) {
  document.documentElement.dataset.theme = ["light","midnight","oled","nord"].includes(t) ? t : "dark";
  try { localStorage.setItem("dp_theme", t); } catch (e) {}
}
applyTheme((() => { try { return localStorage.getItem("dp_theme") || "dark"; }
                    catch (e) { return "dark"; } })());
$("sideBtn").onclick = () => call("toggle_sidebar");

