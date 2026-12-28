/* Chat & productivity */
;(()=>{
 const dlg=document.createElement('dialog');
 dlg.id='productivityDesk';dlg.className='hub';dlg.setAttribute('aria-label','Productivity');
 dlg.innerHTML='<header><strong class="grow">Productivity</strong><button id="pdCommands">Commands</button><button id="pdClose">Close</button></header><main><aside></aside><section></section></main><div role="status" id="pdNotice"></div>';
 document.body.append(dlg);
 const page=dlg.querySelector('section'),side=dlg.querySelector('aside'),notice=$('pdNotice');
 const groups={Prompts:'Insert a reusable prompt into your draft.',Bookmarks:'Select text in a chat and choose Bookmark, or save a decision here.',Snippets:'Save code from a chat or add a snippet here. Use the tag for its language.',Summaries:'Create a summary of the open conversation and review it before saving.',Personas:'Apply a persona to replace the global system prompt. Your previous instructions are saved here.'};
 const pages=['Prompts','Bookmarks','Snippets','Search','Summaries','Queue','Notifications','Personas','Shortcuts','Export'];
 const actions={'Updates and diagnostics':'t-ver','Workspace profiles':'wsProfiles','System monitor':'wsMonitor','New chat':'new','Projects':'hubOpen','Model Lab':'labOpen','Workflows':'flowOpen','Settings':'settings','Focus composer':null};
 const defaults={Commands:'Ctrl+Shift+P',Search:'Ctrl+Shift+F',Prompts:'Ctrl+Shift+L'};
 const commands=['Commands',...pages,...Object.keys(actions)];
 let data={},tab='',cid,serial=0,record=null,bindings={},summary=null,working=false;
 const chord=e=>[e.ctrlKey?'Ctrl':'',e.altKey?'Alt':'',e.shiftKey?'Shift':'',e.key.length===1?e.key.toUpperCase():e.key].filter(Boolean).join('+');
 const btn=(label,fn,cls='')=>{
  const b=document.createElement('button');b.type='button';b.className=cls;b.textContent=label;b.onclick=fn;return b
 };
 const block=(parent,cls='',tag='div',value='')=>{
  const el=document.createElement(tag);el.className=cls;el.textContent=value;parent.append(el);return el
 };
 const row=parent=>block(parent,'hrow');
 const small=(parent,text)=>block(parent,'','small',text);
 const field=(parent,placeholder,value='',type='text')=>{
  const el=block(parent,'',type==='area'?'textarea':'input');
  if(type!=='area')el.type=type;
  el.placeholder=placeholder;el.setAttribute('aria-label',placeholder);el.value=value;return el
 };
 const stamp=x=>(x||'').replace('T',' ').slice(0,16);
 const activeKeys=()=>({...defaults,...S.productivity?.keys,...data.keys});
 function nav(){
  side.replaceChildren();
  for(const k of pages){
   const count=k==='Notifications'?data.events?.filter(x=>!x.seen).length:k==='Queue'?S.productivity?.waiting:0;
   side.append(btn((k==='Export'?'Export / import':k)+(count?'  ·  '+count:''),()=>show(k),tab===k?'active':''));
   if(k==='Queue')side.lastElementChild.dataset.queueTab='yes';
  }
 }
 const alertBox=document.createElement('div');
 alertBox.id='replyAlert';alertBox.hidden=true;alertBox.setAttribute('role','status');alertBox.title='Drag to move';
 alertBox.innerHTML='<strong></strong><button class="dbtn">Open chat</button><button class="dbtn" aria-label="Dismiss reply alert">\u00d7</button>';
 document.body.append(alertBox);
 /* Goes by itself after 5 seconds, but not while the mouse or the keyboard is on it, during a drag or in a minimized window. */
 let known=null,showing=null,leaving=0,over=false,grab=null,moved=null;
 const hideAlert=()=>{clearTimeout(leaving);alertBox.hidden=true;showing=grab=null;over=false};
 const leaveSoon=()=>{clearTimeout(leaving);leaving=setTimeout(()=>over||grab||document.hidden||alertBox.contains(document.activeElement)?leaveSoon():hideAlert(),5000)};
 /* Where it was dragged to, else at the top of the chat, beside the Inspector and its tabs. Always inside the window. */
 const placeAlert=()=>{
  if(alertBox.hidden)return;
  const chat=document.querySelector('.transcript-wrap').getBoundingClientRect(),s=alertBox.style;
  s.maxWidth=Math.max(220,Math.min(470,chat.width-36))+'px';
  const w=alertBox.offsetWidth,h=alertBox.offsetHeight,[x,y]=moved||S.reply_at||[chat.right-w-18,chat.top+12];
  s.left=Math.max(6,Math.min(innerWidth-w-6,x))+'px';s.top=Math.max(6,Math.min(innerHeight-h-6,y))+'px';
 };
 addEventListener('resize',placeAlert);
 alertBox.onpointerenter=()=>{over=true};
 alertBox.onpointerleave=()=>{over=false;if(showing)leaveSoon()};
 alertBox.onpointerdown=e=>{
  if(e.button||e.target.closest('button'))return;
  const r=alertBox.getBoundingClientRect();
  grab={x:e.clientX,y:e.clientY,dx:e.clientX-r.left,dy:e.clientY-r.top,far:false};
  try{alertBox.setPointerCapture(e.pointerId)}catch{ /* already released */ }
  e.preventDefault();
 };
 alertBox.onpointermove=e=>{
  if(!grab||!(grab.far||=Math.hypot(e.clientX-grab.x,e.clientY-grab.y)>3))return;
  moved=[e.clientX-grab.dx,e.clientY-grab.dy];placeAlert();
 };
 alertBox.onpointerup=alertBox.onpointercancel=alertBox.onlostpointercapture=()=>{
  if(!grab)return;
  const {far}=grab;grab=null;leaveSoon();
  if(far){const r=alertBox.getBoundingClientRect();moved=[Math.round(r.left),Math.round(r.top)];call('set_reply_alert',...moved)}
 };
 alertBox.lastChild.onclick=hideAlert;
 alertBox.querySelector('button').onclick=()=>{if(showing)call('select_chat',showing.cid)};
 function replyStatus(rows){
  const fresh=known&&rows.find(x=>!known.has(x.id)&&x.cid!==S.current);
  known=new Set(rows.map(x=>x.id));
  showing=fresh||rows.find(x=>x.id===showing?.id&&x.cid!==S.current);
  if(!showing)return hideAlert();
  if(fresh)leaveSoon();
  alertBox.hidden=false;
  alertBox.firstChild.textContent='Reply ready in '+showing.title;
  placeAlert();
 }
 window.productivityRefresh=()=>{
  const {unread=0,waiting=0}=S.productivity||{};
  const qTab=side.querySelector('[data-queue-tab]');
  if(qTab)qTab.textContent=waiting?'Queue · '+waiting:'Queue';
  $('pdBadge').textContent=unread?' '+unread:'';
  $('pdQueue').textContent=waiting?' Q '+waiting:'';
  if(S.productivity?.replies)replyStatus(S.productivity.replies);
  $('pdOpen').title='Productivity · '+unread+' unread · '+waiting+' queued';
  if(dlg.open && (tab==='Queue'||tab==='Notifications') && !record && (tab==='Queue'?waiting!==page.querySelectorAll('article').length:unread!==data.events?.filter(e=>!e.seen).length))notice.textContent='Activity changed. Refresh for the latest entries.'
 };
 const apiDo=async(action,args={})=>{
  const seq=serial,r=await call('productivity',action,{...args,cid});
  if(seq!==serial||!dlg.open)return;
  if(!r||r.error){notice.textContent=r?.error||'Could not complete this action.';return}
  if(r.items){data=r;nav();notice.textContent=data.warning||''}
  return r
 };
 function title(name,hint){
  page.replaceChildren();page.scrollTop=0;
  block(page,'','h2',name);if(hint)block(page,'','p',hint)
 }
 async function open(k='Prompts',item){
  cid=S.current;data={};record=null;serial++;notice.textContent='';
  if(!dlg.open)dlg.showModal();
  if(k==='Commands'){show(k);return}
  title('Loading…');side.replaceChildren();
  if(await apiDo('get'))show(k,item);
 }
 async function show(k,item){
  if(!data.items && k!=='Commands')return open(k,item);
  tab=k;record=null;serial++;notice.textContent=data.warning||'';nav();
  if(k==='Commands')return palette();
  if(k in groups)return item?editor(item):collection();
  title(k);
  if(k==='Search')search();
  if(k==='Queue')await queue();
  if(k==='Notifications')events();
  if(k==='Shortcuts')shortcuts();
  if(k==='Export')exportsPage()
 }
 function run(k){
  if(k in actions){dlg.close();if(k==='Workspace profiles'||k==='System monitor')workspaceDesk(k==='System monitor'?'monitor':'profiles');else if(actions[k])$(actions[k]).click();else ta.focus();return}
  if(dlg.open)show(k);else open(k)
 }
 function palette(){
  title('Commands');
  const query=field(page,'Find a command…'),list=block(page,'pdList');
  function filter(){
   list.replaceChildren();
   for(const k of commands.slice(1).filter(k=>k.toLowerCase().includes(query.value.trim().toLowerCase()))){
    const b=btn(k,()=>run(k),'entry');
    if(activeKeys()[k])block(b,'','kbd',activeKeys()[k]);list.append(b)
   }
   if(!list.children.length)small(list,'No matching commands.')
  }
  query.oninput=filter;filter();query.focus();
  query.onkeydown=e=>{if(e.key==='Enter')list.querySelector('button')?.click()};
  page.onkeydown=e=>{
   if(tab!=='Commands'||!['ArrowUp','ArrowDown'].includes(e.key))return;
   e.preventDefault();const next=e.key==='ArrowDown';
   (e.target===query?(next?list.firstElementChild:list.lastElementChild):(next?e.target.nextElementSibling:e.target.previousElementSibling)||query)?.focus()
  }
 }
 function shortcuts(){
  title('Shortcuts','Select a command, then press Ctrl or Alt with a letter or number. Backspace clears a binding. Escape cancels recording.');
  bindings=activeKeys();const list=block(page,'pdList');
  function draw(){
   list.replaceChildren();
   for(const k of commands){
    const line=row(list);block(line,'grow','span',k);
    line.append(btn(record===k?'Press keys…':bindings[k]||'Assign',()=>{record=k;draw()},record===k?'active':''))
   }
  }
  draw();const bar=row(page);
  bar.append(btn('Save shortcuts',async()=>{
   if(await apiDo('shortcuts',{keys:bindings})){S.productivity={...S.productivity,keys:bindings};record=null;draw();notice.textContent='Shortcuts saved.'}
  },'primary'),btn('Restore defaults',()=>{record=null;bindings={...defaults};draw()}));
  dlg.onkeydown=e=>{
   if(!record||tab!=='Shortcuts')return;
   e.preventDefault();
   if(e.key==='Escape'){record=null;draw();return}
   const clear=e.key==='Backspace',key=clear?'':chord(e);
   if(!clear&&(!e.ctrlKey&&!e.altKey||!/^[a-z0-9]$/i.test(e.key)))return;
   if(key&&(/^Ctrl\+[ACVXZYNK]$/.test(key)||Object.keys(bindings).some(x=>x!==record&&bindings[x]===key))){
    notice.textContent='That shortcut is already in use.';return
   }
   bindings[record]=key;record=null;notice.textContent='Save to apply changes.';draw()
  }
 }
 function insert(text){
  const d=readDraft();d.text+=(d.text?'\n\n':'')+text;putDraft(d);dlg.close();ta.focus()
 }
 async function jump(x){
  if(await apiDo('jump',{target:x.cid,index:x.index??null}))dlg.close()
 }
 function editor(x){
  title((x.id?'Edit ':'Save ')+(tab==='Summaries'?'summary':tab.toLowerCase().slice(0,-1)));
  const pair=block(page,'pair'),name=field(pair,'Title',x.title),tag=field(pair,'Tag',x.tag);
  const body=field(page,tab==='Personas'?'System instructions':'Text',x.text,'area');body.rows=12;
  const bar=row(page);
  bar.append(btn('Save',async e=>{
   e.target.disabled=true;
   const r=await apiDo('add',{id:x.id,group:tab,title:name.value,tag:tag.value,text:body.value});
   if(r){if(x===summary)summary=null;show(tab)}else e.target.disabled=false
  },'primary'),btn('Cancel',()=>show(tab)));
  name.focus()
 }
 function confirmRemove(b,action){
  b.textContent='Confirm removal';b.onclick=action
 }
 function collection(){
  title(tab,groups[tab]);
  const noun=tab==='Summaries'?'Summary':tab.slice(0,-1),heading=page.querySelector('h2');
  const top=block(page,'hrow pdHeading');page.prepend(top);heading.className='grow';
  top.append(heading,btn('＋ New '+noun,()=>editor({}),'primary'));
  if(tab==='Summaries'){
   small(page,'Sends chat text and extracted file text to '+(data.model||'the selected model')+'. Long chats may need multiple requests.');
   const bar=row(page);
   const b=btn(working?'Summarizing…':'Summarize with '+data.model,async()=>{
    const origin=cid,seq=serial,name=data.title,model=data.model;
    working=true;b.disabled=true;b.textContent='Summarizing…';
    const r=await call('productivity','summary',{cid:origin,model});
    working=false;
    if(r?.text)summary={title:name||'Summary',tag:model,text:r.text,cid:origin};
    if(seq===serial&&dlg.open){
     if(r?.text)show('Summaries',summary);
     else{notice.textContent=r?.error||'Summary unavailable.';b.disabled=false;b.textContent='Try again'}
    }else if(dlg.open&&tab==='Summaries'&&!page.querySelector('textarea'))collection()
   },'primary');
   b.disabled=working||!data.model||!cid||!!summary;bar.append(b);
   if(summary){
    if(cid===summary.cid)bar.append(btn('Review summary',()=>editor(summary)));
    else small(bar,'Summary ready in '+summary.title);
    bar.append(btn('Discard summary',e=>confirmRemove(e.target,()=>{summary=null;collection()})))
   }
  }
  const bar=block(page,'pdSearch');
  bar.innerHTML='<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>';
  const q=field(bar,'Search saved '+tab.toLowerCase()+'…','','search');
  q.title='Filter by title, text, project or tag';
  const list=block(page,'pdList');
  function fill(){
   list.replaceChildren();
   for(const x of data.items.filter(x=>x.group===tab&&[x.title,x.text,x.tag,x.project].join(' ').toLowerCase().includes(q.value.trim().toLowerCase()))){
    const card=block(list,'','article'),line=row(card);
    block(line,'grow','strong',x.title);
    small(line,[x.project,x.tag,stamp(x.created)].filter(Boolean).join(' · '));
    const pre=block(card,'','pre',x.text);pre.tabIndex=0;
    const bar=row(card);
    if(tab==='Personas'){
     const on=data.enabled&&x.text===data.persona;
     const apply=btn(on?'Active':'Apply globally',async()=>{if(await apiDo('persona',{id:x.id}))collection()},'primary');
     apply.disabled=on;bar.append(apply)
    }else bar.append(btn('Insert',()=>insert(x.text),'primary'));
    bar.append(btn('Copy',async()=>{try{await navigator.clipboard.writeText(x.text);notice.textContent='Copied.'}catch{notice.textContent='Select the text and press Ctrl+C.'}}));
    if(x.cid&&['Snippets','Bookmarks','Summaries'].includes(tab))bar.append(btn('Open chat',()=>jump(x)));
    bar.append(btn('Edit',()=>editor(x)),btn('Remove',e=>confirmRemove(e.target,async()=>{if(await apiDo('remove',{id:x.id}))fill()})))
   }
   if(!list.children.length){
    const empty=block(list,'pdEmpty');
    block(empty,'','strong',q.value?'No matches':'No saved '+tab.toLowerCase()+' yet');
    small(empty,q.value?'Try another title, tag, project or phrase.':'Choose New '+noun+' above to save your first '+noun.toLowerCase()+'.')
   }
  }
  q.oninput=fill;fill();if(data.items.some(x=>x.group===tab))q.focus()
 }
 function search(){
  title('Search conversations','Filter chats by project, model or attachment. Dates narrow the messages searched. Model history starts with this release.');
  const q=field(page,'Search titles or message text…'),grid=block(page,'pair');
  const project=block(grid,'','select');project.setAttribute('aria-label','Project');
  project.add(new Option('All projects',''));for(const p of data.projects)project.add(new Option(p,p));
  const model=field(grid,'Model name'),from=field(block(grid,'','label','From'),'From','','date'),to=field(block(grid,'','label','Through'),'Through','','date');
  const file=field(grid,'Attachment name'),check=block(grid,'hrow','label','Has attachments'),attached=field(check,'Has attachments','','checkbox');
  const list=block(page,'pdList');
  async function go(){
   list.textContent='Searching…';
   const r=await apiDo('search',{query:q.value,project:project.value,model:model.value,from:from.value,to:to.value,file:file.value,attached:attached.checked});
   list.replaceChildren();if(!r)return;
   small(list,r.total+' conversations'+(r.total>200?' · showing the latest 200':''));
   for(const x of r.hits){
    const b=btn(x.title,()=>jump(x),'entry');
    small(b,[x.project,stamp(x.date),...x.models,...x.files].filter(Boolean).join(' · '));
    block(b,'','div',x.preview);list.append(b)
   }
  }
  list.before(btn('Search',go,'primary'));for(const i of [q,model,file])i.onkeydown=e=>{if(e.key==='Enter')go()};
  q.focus()
 }
 async function queue(args={}){
  const previous=S.productivity?.waiting;
  const r=await apiDo('queue',args);if(!r)return;
  if(cid!==S.current || (previous!==S.productivity?.waiting && r.rows.length!==S.productivity?.waiting)){
   notice.textContent='Queue changed. Reopen to see current messages.';
   return;
  }
  if(S.productivity)S.productivity.waiting=r.rows.length;
  title('Message queue','Pending follow-ups are delivered at the next step. Save each edit before reordering.');
  page.append(btn('Refresh',()=>queue()));
  if(!r.rows.length)block(page,'','p','No pending messages in this chat.');
  r.rows.forEach((x,index)=>{
   const card=block(page,'','article');small(card,[String(index+1),...x.files].join(' · '));
   const body=field(card,'Message',x.text,'area');body.rows=3;body.disabled=!x.editable;
   const bar=row(card),op=op=>queue({op,index,text:body.value,token:r.token});
   if(x.editable)bar.append(btn('Save edit',()=>op('edit'),'primary'));
   if(index)bar.append(btn('Move up',()=>op('up')));
   if(index+1<r.rows.length)bar.append(btn('Move down',()=>op('down')));
   bar.append(btn('Remove',()=>op('remove')))
  })
  window.productivityRefresh()
 }
 function events(){
  title('Notifications');
  const bar=row(page);bar.append(btn('Refresh',()=>open(tab)),btn('Mark all read',async()=>{if(await apiDo('read'))events()}),
   btn('Clear',e=>confirmRemove(e.target,async()=>{if(await apiDo('clear'))events()})));
  if(!data.events.length)small(page,'Replies, agent results, errors and reviews will appear here.');
  for(const x of data.events){
   const card=block(page,'','article');
   block(card,'','strong',(x.seen?'':'●  ')+x.kind+' · '+x.title);small(card,stamp(x.created));
   block(card,'','p',x.text);
   const bar=row(card);
   const read=()=>apiDo('read',{id:x.id});
   bar.append(btn('Open chat',async()=>{if(await read())await jump(x)}));
   if(!x.seen)bar.append(btn('Mark read',async()=>{if(await read())events()}))
  }
 }
 /* Chats in a file for another computer. One list serves both ways: tick what should go. */
 function pick(name,hint,rows,label,go){
  title(name,hint);
  const find=field(page,'Find a chat or project'),bar=row(page),list=block(page,'chatPick');
  const boxes=rows.map(x=>{
   const line=block(list,'chatPickRow','label'),box=document.createElement('input');
   box.type='checkbox';box.checked=!x.here;box.disabled=!!x.here;box.onchange=count;line.append(box);
   const text=block(line,'grow','span');block(text,'','strong',x.title);
   small(text,[x.project||'No project',x.messages+' messages',stamp(x.created),x.here?'already here':''].filter(Boolean).join(' · '));
   return {x,line,box}
  });
  const shown=b=>!b.line.hidden&&!b.box.disabled;
  const send=btn('',async()=>{
   const ids=boxes.filter(b=>b.box.checked).map(b=>b.x.id);
   send.disabled=true;
   try{await go(ids)}finally{count()}
  },'primary');
  function count(){const n=boxes.filter(b=>b.box.checked).length;send.textContent=label+' · '+n;send.disabled=!n}
  bar.append(btn('All',()=>{boxes.filter(shown).forEach(b=>b.box.checked=true);count()}),
   btn('None',()=>{boxes.filter(shown).forEach(b=>b.box.checked=false);count()}),send,btn('Back',()=>show('Export')));
  find.oninput=()=>{const q=find.value.trim().toLowerCase();
   for(const b of boxes)b.line.hidden=!(b.x.title+' '+(b.x.project||'')).toLowerCase().includes(q)};
  count()
 }
 const lost=r=>r.missing?' '+r.missing+' picture'+(r.missing===1?' was':'s were')+' no longer available.':'';
 async function saveChats(ids){
  notice.textContent='Choose where to save the chats…';
  const r=await apiDo('chats_save',{ids});
  if(r)notice.textContent=r.path?'Saved and checked '+r.count+(r.count===1?' chat':' chats')+': '+r.path+'.'+lost(r):'Nothing saved.'
 }
 function transfer(){
  const box=block(page,'','article');
  block(box,'','h3','Move chats to another computer');
  small(box,'Saves complete chats with their pictures and tool steps, so you can continue them in DeskPilot on another computer. Project files, settings and keys are not included. Keep the file private.');
  const bar=row(box),one=btn('Save this chat…',()=>saveChats([cid]));
  one.disabled=!cid;
  const many=btn('Save several or all…',async()=>{
   const r=await apiDo('chats_list');
   if(r)pick('Save chats','All chats are ticked. Untick the ones you want to leave out.',r.rows,'Save',saveChats)
  });
  many.disabled=!data.chat_count;
  bar.append(one,many,btn('Import chats…',async()=>{
   notice.textContent='Choose a chats file…';
   const r=await apiDo('chats_open');
   if(!r)return;
   if(r.cancelled){notice.textContent='Nothing imported.';return}
   notice.textContent='';
   pick('Import chats','From '+r.name+'. Chats are added to the ones you have. Nothing is replaced.',r.rows,'Import',async ids=>{
    notice.textContent='Importing…';
    const a=await apiDo('chats_add',{ids});
    if(!a)return;
    await open('Export');
    notice.textContent='Imported '+a.count+(a.count===1?' chat.':' chats. They are at the top of the list.')+lost(a)
   })
  },'primary'))
 }
 function exportsPage(){
  title('Export and import');
  transfer();
  block(page,'','h3','A copy to read · '+(data.title||'open a conversation first'));
  small(page,'Includes user and assistant text, including extracted attachment text. Images and tool logs are omitted.');
  const grid=block(page,'pair');
  for(const [fmt,name] of Object.entries({md:'Markdown',html:'HTML',pdf:'PDF · image pages',json:'Structured JSON'})){
   const b=btn(name,async()=>{
    b.disabled=true;notice.textContent='Choose a destination…';
    const r=await apiDo('export',{format:fmt});b.disabled=false;
    if(r)notice.textContent=r.path?'Saved to '+r.path:'Export cancelled.'
   });b.disabled=!cid;grid.append(b)
  }
  const all=block(page,'','article');
  block(all,'','h3','A readable copy of all chats · '+(data.chat_count||0));
  small(all,'One local ZIP across all projects, including unassigned chats and archived turns. Extract it and open index.html to browse Markdown and JSON transcripts. Includes extracted attachment text. Omits images, tool logs and settings. Keep the ZIP private.');
  const save=btn('Export all chats (.zip)',async()=>{
   save.disabled=true;notice.textContent='Choose where to save the ZIP.';
   try{
    const r=await apiDo('export_all',{});
    if(r)notice.textContent=r.path?'Saved '+r.count+' chats to '+r.path:'Export cancelled.';
   }finally{save.disabled=false}
  },'primary');
  save.disabled=!data.chat_count;all.append(save)
 }
 $('pdClose').onclick=()=>dlg.close();$('pdCommands').onclick=()=>show('Commands');
 $('pdOpen').onclick=()=>open(S.productivity?.unread?'Notifications':S.productivity?.waiting?'Queue':'Prompts');
 dlg.addEventListener('keydown',e=>e.stopPropagation());
 dlg.addEventListener('close',()=>{if(dlg.open)return;serial++;record=null;data={};page.replaceChildren()});
 document.addEventListener('keydown',e=>{
  if(detached||e.isComposing||e.repeat||(!e.ctrlKey&&!e.altKey)||document.querySelector('dialog[open]')||!$('modal').classList.contains('hidden'))return;
  const k=commands.find(k=>activeKeys()[k]===chord(e));
  if(k){e.preventDefault();e.stopImmediatePropagation();run(k)}
 },true);
 window.saveDeskText=(k,text,title='',tag='')=>open(k,{text,title,tag});
 qpop.append(btn('Bookmark',()=>{
  const text=window.getSelection()?.toString();hideQPop();
  if(text)window.saveDeskText('Bookmarks',text)
 }))
})();

