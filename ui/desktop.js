/* The Python side owns ALL rendering of the transcript: the app's real MarkdownStream
   writes into a TranscriptBuffer and the shell turns that into this div's HTML. So this
   file contains no markdown logic at all - deliberately. A second markdown
   implementation here would drift from the Tk one, and the drift would be invisible. */
let S = {chats: [], current: null, busy: false};
let stick = true;           // follow the tail unless the user scrolled up
let savedPerms = null;      // snapshot taken when "Tools off" is checked
/* C10, declared HERE with the other mutable state rather than in the C10 block ~970 lines below:
   renderChrome() reads pendingEdit, and function declarations hoist while `let` does not, so a
   top-level renderChrome() call placed above the block would throw a TDZ ReferenceError. Every
   current caller is async, which is an accident waiting to stop being true. */
let pendingEdit = null;     // staged resend: {index, attachments, discarded} or null
let appliedEditChat = null; // the chat pendingEdit was staged against
const chatDrafts = new Map(), failedDrafts = new Map(), sendingChats = new Set();

const $ = (id) => document.getElementById(id);
const api = () => (window.pywebview ? window.pywebview.api : null);

function toast(msg) { showToast({ level: "info", message: msg }); }

/* ---- theme --------------------------------------------------------------- */
const deskPaths={
 Files:'M3 19V5h7l2 3h9v11Z',
 Web:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M3 12h18M12 3Q4 12 12 21Q20 12 12 3',
 Run:'M3 4h18v16H3zM7 9l3 3-3 3m6 0h4',
 Media:'M3 4h18v16H3zM4 17l5-6 4 4 3-3 5 5M16 8h.1',
 Memory:'M5 4h14v16H5zM9 4v16M12 9h4m-4 4h3',
 Agents:'M4 8h16v11H4zM12 4v4M9 13v1m6-1v1M2 12v3m20-3v3',
 MCP:'M7 8v4a5 5 0 0 0 10 0V8ZM9 4v4m6-4v4m-3 9v4',
 model:'M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10',
 down:'M6 9l6 6 6-6',up:'M6 15l6-6 6 6',right:'M9 6l6 6-6 6',
 speed:'M3 18a10 10 0 1 1 18 0M12 15l5-6M11 15a1 1 0 1 0 2 0 1 1 0 1 0-2 0',
 clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 6v6l4 2',
 activity:'M2 12h5l3-8 4 16 3-8h5',tools:'M4 6h7m4 0h5M4 12h2m4 0h10M4 18h10m4 0h2M11 4h4v4h-4zM6 10h4v4H6zM14 16h4v4h-4z',
 check:'M5 12l4 4L19 6',close:'M6 6l12 12M6 18L18 6'}
Object.assign(deskPaths,{
minimal:'M4 4h16v16H4zM8 10h8m-8 4h5',restore:'M3 4h18v16H3zM3 9h18M9 9v11',
historyPane:'M3 4h18v16H3zM9 4v16',
menu:'M4 6h16M4 12h16M4 18h16',inspector:'M3 4h18v16H3zM15 4v16',sun:'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M19 5l-1 1M6 18l-1 1',
attach:'M20 12l-8 8a6 6 0 0 1-8-8l9-9a4 4 0 0 1 6 6l-9 9a2 2 0 0 1-3-3l8-8',
edit:'M4 16 17 3l4 4L8 20l-5 1zM14 6l4 4',mic:'M9 5a3 3 0 0 1 6 0v6a3 3 0 1 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v4M9 22h6',
tts:'M3 9h4l5-4v14l-5-4H3zM16 8q4 4 0 8m3-11q7 7 0 14',
settings:'M10 3h4l1 2 2 1 2-1 2 4-2 2v2l2 2-2 4-2-1-2 1-1 2h-4l-1-2-2-1-2 1-2-4 2-2v-2L3 9l2-4 2 1 2-1zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
pin:'M9 3h9l-1 3v5l3 3H7l3-3V6zM13 14v7',star:'M12 3l3 6 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1z',
detach:'M13 4h7v7M20 4l-9 9M9 5H4v15h15v-5',focus:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',layout:'M3 4h18v16H3zM9 4v16M9 11h12',
plus:'M5 12h14M12 5v14',export:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
more:'M5 12h.1m7 0h.1m7 0h.1'})
const deskIcon=k=>'<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="'+deskPaths[k]+'"/></svg>'
const detached = document.body.dataset.detached || "";
let floatTab=detached, navFilter="", deskAnchor=null, permissionOpen="", lastProject="";
const menuBox=$("deskMenu"), tabs=[...$("panelTabs").querySelectorAll(".p-tab")];
const tabKeys=tabs.map(t=>t.dataset.tab);
const pref={pins:[],stars:[],recent:[],lastProject:'',order:tabKeys.slice(),hidden:[],fixed:[],layout:"Develop",theme:"",accent:"",classic:false,advanced:false,
 activityMode:'compact',minimalist:false,miniPinChats:false,miniPinInspector:false,miniControls:false};
// A live chrome update can render a project before boot returns the saved
// pins, recent projects and layout. Never save the placeholder preferences.
let appearanceReady=false, saving=Promise.resolve();
function rememberUI(){
 if(detached||!appearanceReady)return;
 const values=JSON.parse(JSON.stringify(pref));
 saving=saving.then(()=>call("save_appearance",values));
}
function deskClose(){
 if(deskAnchor)deskAnchor.setAttribute("aria-expanded","false");
 deskAnchor=null;permissionOpen="";menuBox.classList.add("hidden");
}
function placeDesk(){
 if(!deskAnchor)return;
 const r=deskAnchor.getBoundingClientRect(),h=menuBox.offsetHeight;
 menuBox.style.left=Math.max(6,Math.min(innerWidth-menuBox.offsetWidth-8,r.left))+"px";
 menuBox.style.top=Math.max(6,Math.min(innerHeight-h-8,r.top>innerHeight/2?r.top-h-6:r.bottom+6))+"px";
}
function deskMenu(b,title,html,wide=false){
 deskClose();deskAnchor=b;b.setAttribute("aria-expanded","true");
 menuBox.classList.toggle("wide",wide);
 menuBox.innerHTML='<div class="menuHead">'+pEsc(title)+'<button class="dtext" title="Close">'+deskIcon("close")+'</button></div>'+html;
 menuBox.querySelector("button").onclick=deskClose;
 menuBox.classList.remove("hidden");menuBox.scrollTop=0;placeDesk();
}
function deskOption(label,on=false){
 return '<button class="dbtn option'+(on?' on':'')+'">'+pEsc(label)+(on?deskIcon('check'):'')+'</button>';
}

/* The two drawers use the real sidebar and Inspector. Their visibility,
   pinning and temporary tab are independent of the saved workspace layout. */
let miniActive=false, miniTab="", miniLayoutKey="";
// Open panes belong to this Minimalist session. Only pins survive leaving it.
const miniOpen=new Set(), miniSides=["Chats","Inspector"];
const isMinimal=()=>miniActive;
const miniPane=side=>$(side==="Chats"?"chatSidebar":"panel");
const miniBlocked=()=>document.querySelector("dialog[open],#modal:not(.hidden),#artifact:not(.hidden),#lightbox:not(.hidden),#ctxm:not(.hidden),.qpop:not(.hidden)");
function miniReflow(change){
 // Anchor the visible message when the text rewraps, without rebuilding
 // the transcript or disturbing selections and unsent draft attachments.
 const tail=tr.scrollHeight-tr.scrollTop-tr.clientHeight<4;
 const top=tr.getBoundingClientRect().top;
 const anchor=!tail&&Array.from(tr.children).find(el=>el.getBoundingClientRect().bottom>top);
 const offset=anchor&&anchor.getBoundingClientRect().top-top;
 change();
 autosize();
 if(tail)tr.scrollTop=tr.scrollHeight;
 else if(anchor)tr.scrollTop+=anchor.getBoundingClientRect().top-tr.getBoundingClientRect().top-offset;
}
function miniLayout(){
 const attention=(S.panel_agents||[]).some(a=>a.need)?"agents":(S.plan_chars>0&&!S.todos?.length?"plan":"");
 const key=[innerWidth,S.sidebar_width,S.panel_width,pref.miniPinChats,pref.miniPinInspector,attention,...miniOpen].join("|");
 if(key===miniLayoutKey)return;
 miniLayoutKey=key;
 const rail=$("miniInspector");
 rail.dataset.attention=attention;
 rail.classList.toggle("need",!!attention);
 rail.title=attention?"Inspector - "+(attention==="plan"?"Plan awaiting approval":"Agent needs your attention"):"Inspector";
 rail.setAttribute("aria-label",rail.title);
 // Reserve real space for each open pane. When a readable chat column
 // would no longer fit, put the panes above the chat, never over the text.
 const shell=rail.parentElement, available=shell.clientWidth;
 const widths={Chats:Math.max(246,Math.min(350,+S.sidebar_width||278)),
               Inspector:Math.max(300,Math.min(460,+S.panel_width||380))};
 const total=[...miniOpen].reduce((w,side)=>w+widths[side],0);
 const above=total>0 && available-total<400;
 shell.classList.toggle("mini-above",above);
 shell.classList.toggle("mini-pair",miniOpen.size===2);
 shell.classList.toggle("mini-stack",above&&miniOpen.size===2&&available<580);
 for(const side of miniSides){
  const pane=miniPane(side),pin=$("miniPin"+side);
  const open=miniOpen.has(side),pinned=pref["miniPin"+side];
  pane.style.setProperty("--mini-width",widths[side]+"px");
  pane.classList.toggle("mini-open",open);
  $("mini"+side).setAttribute("aria-expanded",String(open));
  pin.setAttribute("aria-pressed",String(pinned));
  pin.title=(pinned?"Unpin ":"Pin ")+(side==="Chats"?"chat history":"Inspector")+
    (pinned?" (keep open for this session)":" to reopen in Minimalist mode");
  pin.setAttribute("aria-label",pin.title);
 }
 syncMiniHeight();
}
function syncMiniHeight(){
 if(!isMinimal())return;
 // Measure the actual chat pane (pinned panels take space) and the live
 // numbers. Keep every readout reachable even with a large UI font.
 const metrics=$("miniMetrics"), foot=$("send").closest(".composer-foot");
 const margin=Math.floor(foot.closest(".main").getBoundingClientRect().right-foot.getBoundingClientRect().right);
 // At desktop scaling a million-token count can fit in the margin on
 // its own line. Measure the two groups independently of current wrapping.
 const ctx=$("ctxBlock"), style=getComputedStyle(ctx);
 const pad=parseFloat(style.paddingLeft)+parseFloat(style.paddingRight);
 const gap=parseFloat(style.columnGap);
 const width=el=>el.getBoundingClientRect().width;
 const label=width(ctx.querySelector(".ctrl-label"))+gap+width($("ctxPercent"));
 const counts=width($("ctx-t"))+gap+width($("ctx-max"));
 const stack=margin-26<pad+label+gap+counts;
 const room=margin-(stack?16:26); // 8px either side when stacked, otherwise 14px + 12px.
 const outside=room>=Math.max(pad+Math.max(label,counts),width($("miniTimings")));
 // Keep the readouts out of the input area even when both sidebars
 // leave too little margin for the counts. The same Context button
 // moves below the composer, including any expanded tool controls.
 const parent=outside?foot:foot.closest(".composer-inner");
 if(metrics.parentElement!==parent)parent.append(metrics);
 metrics.style.setProperty("--mini-room",Math.max(0,room)+"px");
 metrics.classList.toggle("outside",outside);
 metrics.classList.toggle("stack-context",outside&&stack);
 const height=document.querySelector(".composer-wrap").offsetHeight+$("composerControls").offsetHeight;
 document.body.style.setProperty("--mini-composer",height+"px");
}
function miniShow(side,focus=true){
 if(!miniOpen.has(side))miniReflow(()=>{miniOpen.add(side);miniLayout()});
 if(focus)(side==="Chats"?$("search"):$("panelTabs").querySelector(".active")||$("panelClose")).focus({preventScroll:true});
}
function miniHide(side){
 if(!miniOpen.has(side))return;
 const pinned=pref["miniPin"+side];
 pref["miniPin"+side]=false;
 miniReflow(()=>{miniOpen.delete(side);miniLayout()});
 if(pinned)rememberUI();
 $("text").focus({preventScroll:true});
}
function paintMiniControls(){
 // Reveal the actual controls so all existing handlers and permission
 // states carry over. Keep the standard layout's More/Less choice separate.
 const open=isMinimal()&&pref.miniControls, button=$("miniControls");
 document.body.classList.toggle("mini-controls",open);
 button.setAttribute("aria-expanded",String(open));
 button.title=(open?"Hide":"Show")+" editing, tool permissions and chat settings";
}
function setMinimal(on,save=true){
 if(detached||on===isMinimal())return;
 deskClose();
 miniReflow(()=>{
  miniActive=pref.minimalist=on;
  document.body.classList.toggle("minimalist",on);
  paintMiniControls();
  $("minimalBtn").setAttribute("aria-pressed",String(on));
  miniTab=miniLayoutKey="";
  miniOpen.clear();
  if(on)for(const side of miniSides)if(pref["miniPin"+side])miniOpen.add(side);
  paintTimings();
  if(on){
   $("miniTimings").append($("t-tps"),$("t-ttft"));
   $("miniMetrics").append($("ctxBlock"));
  }else{
   $("t-model").after($("t-tps"),$("t-ttft"));
   $("t-ver").before($("ctxBlock"));
   $("miniInspector").parentElement.classList.remove("mini-above","mini-pair","mini-stack");
   for(const side of miniSides)miniPane(side).classList.remove("mini-open");
  }
  deskResponsive();
  renderPanel();
  paintTabs();
 });
 if(save){rememberUI();$("text").focus({preventScroll:true})}
}
function bindMinimal(){
 if(detached)return;
 for(const [id,icon] of Object.entries({minimalBtn:"minimal",miniExit:"restore",miniChats:"historyPane",
     miniInspector:"inspector",miniPinChats:"pin",miniPinInspector:"pin",miniCloseChats:"close"}))$(id).innerHTML=deskIcon(icon);
 $("minimalBtn").onclick=()=>setMinimal(true);
 $("miniExit").onclick=()=>setMinimal(false);
 $("miniControls").innerHTML="Controls"+deskIcon("down");
 $("miniControls").onclick=()=>{
  if(!isMinimal())return;
  deskClose();
  pref.miniControls=!pref.miniControls;
  miniReflow(paintMiniControls);
  syncMiniHeight();
  rememberUI();
 };
 $("miniChats").onclick=()=>miniShow("Chats");
 $("miniInspector").onclick=()=>{
  const tab=$("miniInspector").dataset.attention;
  if(tab)revealPanel(tab);
  else miniShow("Inspector");
 };
 $("miniCloseChats").onclick=()=>miniHide("Chats");
 $("panelClose").addEventListener("click",e=>{
  if(isMinimal()){e.stopImmediatePropagation();miniHide("Inspector")}
 },true);
 for(const side of miniSides){
  $("miniPin"+side).onclick=()=>{
   pref["miniPin"+side]=!pref["miniPin"+side];
   miniLayout();
   rememberUI();
  };
 }
 // Size the narrow layout around the composer and any open controls.
 const foot=document.querySelector(".composer-wrap"), controls=$("composerControls");
 // Moving the readouts to the row below changes the height we're
 // observing. Finish this resize delivery before choosing a new row.
 const resizeComposer=new ResizeObserver(()=>{
  if(isMinimal())requestAnimationFrame(syncMiniHeight);
 });
 // The content caps at 960px. A window resize or pinned drawer can
 // change just the side padding, leaving the content box unchanged.
 resizeComposer.observe(foot,{box:"border-box"});
 resizeComposer.observe(controls);
 resizeComposer.observe($("miniTimings"));
 resizeComposer.observe($("ctxBlock"));
}
document.addEventListener('pointerdown',e=>{
 if(deskAnchor&&!menuBox.contains(e.target)&&!deskAnchor.contains(e.target))deskClose();
},true);
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&deskAnchor){e.preventDefault();e.stopImmediatePropagation();deskAnchor.focus();deskClose();return}
 if(detached||$('hub').open||$('historyDialog').open)return;
 if((e.ctrlKey||e.metaKey||e.key==='Escape')&&!e.isComposing&&!miniBlocked()){
  const mod=(e.ctrlKey||e.metaKey)&&!e.altKey;
  const toggle=mod&&e.shiftKey&&e.key.toLowerCase()==="m";
  // Escape is an explicit keyboard close only for the focused pane.
  const close=e.key==="Escape"&&isMinimal()&&miniSides.find(side=>
   miniOpen.has(side)&&miniPane(side).contains(document.activeElement));
  if(toggle||close){
   e.preventDefault();e.stopImmediatePropagation();
   if(!e.repeat){if(toggle)setMinimal(!isMinimal());else miniHide(close)}
   return;
  }
  if(mod&&!e.shiftKey&&e.key.toLowerCase()==="k"&&isMinimal())miniShow("Chats",false);
 }
 if((e.key==='F11'||(e.key==='Escape'&&document.body.classList.contains('focus')&&!S.busy))
    &&['modal','artifact','lightbox'].every(id=>$(id).classList.contains("hidden"))&&!$('codeDiff').open){
    e.preventDefault();e.stopImmediatePropagation();if(!e.repeat)$('focusBtn').click()
 }
},true);
function deskResponsive(){
 if(isMinimal()){
  document.body.classList.remove("tight","slim");
  miniLayout();
  return;
 }
 const w=(S.sidebar===false?0:+S.sidebar_width||246);
 const p=S.panel_open?(document.body.classList.contains('bigPanel')?innerWidth*.65:+S.panel_width||380):0;
 document.body.classList.toggle('tight',innerWidth-w-p<405);
 document.body.classList.toggle('slim',innerWidth-w<390);
}
window.addEventListener("resize",()=>{deskResponsive();placeDesk()});
function deskLook(){
 applyTheme(pref.theme||document.documentElement.dataset.theme||'dark');
 const style=document.documentElement.style;
 if(/^#[0-9a-f]{6}$/i.test(pref.accent)){
   style.setProperty('--accent',pref.accent);
   style.setProperty('--accent2','color-mix(in srgb,'+pref.accent+' 77%,#061128)');
 }else{style.removeProperty('--accent');style.removeProperty('--accent2')}
 document.body.dataset.layout=pref.layout;
 $('layoutName').textContent=pref.layout;
 document.body.classList.toggle('simple',!pref.advanced);
 $('advanced').setAttribute('aria-expanded',String(!!pref.advanced));
 $('advanced').innerHTML=deskIcon('tools')+(pref.advanced?'Less':'More');
 if(!['compact','quiet','detailed'].includes(pref.activityMode))pref.activityMode='compact';
 window.setActivityMode?.(pref.activityMode);
}
function setupDesk(values){
 if(values&&typeof values==="object"){
  for(const k of Object.keys(pref)){
   if(Array.isArray(pref[k])){if(Array.isArray(values[k]))pref[k]=values[k].filter(v=>typeof v==='string')}
   else if(typeof values[k]===typeof pref[k])pref[k]=values[k]
  }
 }
 pref.order=[...new Set([...pref.order,...tabKeys])].filter(x=>tabKeys.includes(x));
 if(tabKeys.every(x=>pref.hidden.includes(x)))pref.hidden=[];
 deskLook();paintTabs();
 if(!detached)setMinimal(pref.minimalist,false);
}
function themeMenu(){
 const themes=['dark','light','midnight','oled','nord'];
 const colors=['#4c8dff','#9978ff','#24b3a2','#e49945','#e96a8e'];
 deskMenu($('themeBtn'),'Appearance',themes.map(t=>deskOption(({oled:"OLED Black",dark:"DeskPilot Dark",light:"Light",midnight:"Midnight",nord:"Nord"})[t],document.documentElement.dataset.theme===t)).join('')+
 '<p class="hint">Accent color</p><div class="dline">'+colors.map(c=>'<button class="swatch" title="'+c+'" style="background:'+c+'"></button>').join('')+'<input type="color" aria-label="Custom accent" value="'+(/^#[0-9a-f]{6}$/i.test(pref.accent)?pref.accent:'#4c8dff')+'"><button class="dtext" id="resetAccent">Reset</button></div>'+
 '<div class="rowp"><span>Tool permissions</span><button class="dbtn" id="classic">'+(pref.classic?'Classic':'Grouped')+' '+deskIcon('down')+'</button></div>'+
 '<div class="rowp"><label for="activityMode">Chat activity</label><select id="activityMode" class="dbtn" aria-describedby="activityHelp">'+
 '<option value="detailed">Detailed</option><option value="compact">Compact</option><option value="quiet">Quiet</option></select></div>'+
 '<p class="hint" id="activityHelp"></p>');
 function accent(c){pref.accent=c;deskLook();rememberUI()}
 menuBox.querySelectorAll('.option').forEach((b,i)=>b.onclick=()=>{pref.theme=themes[i];deskLook();rememberUI();themeMenu()});
 menuBox.querySelectorAll('.swatch').forEach((b,i)=>b.onclick=()=>{accent(colors[i]);themeMenu()});
 menuBox.querySelector('input').onchange=e=>accent(e.target.value);
 $('resetAccent').onclick=()=>{accent('');themeMenu()};
 $('classic').onclick=()=>{pref.classic=!pref.classic;rememberUI();renderTools();themeMenu()};
 const mode=$('activityMode');
 const describe=()=>{
  $('activityHelp').textContent=({
   detailed:'Show each tool call with its result.',
   compact:'Group tool calls between messages. Expand a group for details.',
   quiet:'Show live activity above the message box. Open Activity for the full history.'
  })[mode.value];
  placeDesk();
 };
 mode.value=pref.activityMode;describe();
 mode.onchange=()=>{
  pref.activityMode=mode.value;window.setActivityMode?.(mode.value);
  describe();rememberUI();
 };
}
function revealPanel(tab){
 if(isMinimal()){openPanelTab(tab);miniShow("Inspector");return}
 if(!S.panel_open){S.panel_open=true;call("set_panel_open",true)}
 openPanelTab(tab);renderPanel();deskResponsive()
}
function layoutMenu(){
 const modes=['Chat','Develop','Studio'];
 deskMenu($('layoutBtn'),'Workspace layout',modes.map((m,i)=>deskOption(m+'  ·  '+['Conversation','Files and tools','Wide preview'][i],pref.layout===m)).join('')+'<p class="hint">Layouts only change the workspace. Studio tool restrictions are separate.</p>');
 menuBox.querySelectorAll('.option').forEach((b,i)=>b.onclick=()=>{
  deskClose();pref.layout=modes[i];pref.advanced=i===1;deskLook();rememberUI();
  if((S.sidebar!==false)!==(i!==2))call('toggle_sidebar');
  if(i===1)revealPanel('files');else if(S.panel_open)$('panelClose').click();
  if(!!S.tools_collapsed!==(i===0))call('toggle_tools_strip');
  if(document.body.classList.contains('bigPanel'))call('workspace','wide',{wide:false});
  document.body.classList.remove('bigPanel');deskResponsive()
 });
 menuBox.insertAdjacentHTML('beforeend','<div class="dline"><button class="dbtn" id="wsProfiles">Workspace profiles</button> <button class="dbtn" id="wsMonitor">System monitor</button></div>');
 $('wsProfiles').onclick=()=>{deskClose();workspaceDesk('profiles')};
 $('wsMonitor').onclick=()=>{deskClose();workspaceDesk('monitor')};placeDesk()
}
async function modelMenu(){
 const b=$('modelPick');
 deskMenu(b,'Select model','<p class="hint">Loading saved connections…</p>');
 const data=await call('model_menu');
 if(deskAnchor!==b)return;
 const picks=[];
 let html='<input type="search" placeholder="Filter models and profiles" class="filter">';
 if(S.busy)html+='<p class="hint">You can switch when this chat has finished its turn. Other chats are not affected.</p>';
 else html+='<p class="hint">Changes this chat only.</p>';
 for(const [kind,label,items] of [['profile','Saved connections',data?.profiles||[]],['model','Current server',data?.models||[]]]){
  if(items.length)html+='<div class="hint">'+label+'</div>';
  const star=x=>kind==='profile'?!!x.star:!!data?.stars?.includes(x);
  for(const item of items.slice().sort((a,b)=>Number(star(b))-Number(star(a)))){
    const m=kind==='profile'?item.model:item;
    picks.push([kind,kind==='profile'?item.name:item]);
    html+=deskOption((star(item)?'★ ':'')+(kind==='profile'?item.name+' · '+(m||'No model'):m),kind==='model'&&m===S.model)
  }
 }
 if(String(data?.server||'').startsWith('https://chatgpt-plan.invalid/'))html+='<button class="dbtn" id="managePlanUsage" title="Check your actual usage and limits in ChatGPT">Manage usage ↗</button>';
 if(S.model_own&&!S.busy)html+='<button class="dbtn" id="useDefault">Use the default · '+pEsc(data?.default||'none')+'</button>'+
  (S.model_gone?'':' <button class="dbtn" id="makeDefault" title="For new chats, and for chats without a model of their own">Make this the default</button>');
 deskMenu(b,'Select model',html+'<button class="dbtn option" id="manageModels">Manage connections in Settings</button>',true);
 if($('useDefault'))$('useDefault').onclick=()=>{deskClose();call('choose_model','default','',data.server)};
 if($('makeDefault'))$('makeDefault').onclick=async()=>{deskClose();const r=await call('default_model');if(r&&!r.error)toast('New chats now start with '+S.model+'.')};
 const planUsage=menuBox.querySelector('#managePlanUsage');
 if(planUsage)planUsage.onclick=()=>call('open_url','https://chatgpt.com/settings/usage');
 const btns=[...menuBox.querySelectorAll('.option:not(#manageModels)')];
 btns.forEach((el,i)=>{el.disabled=!!S.busy;el.onclick=()=>{deskClose();call("choose_model",...picks[i],data.server)}});
 const input=menuBox.querySelector('input');input.oninput=()=>{for(const el of btns)el.classList.toggle('hidden',!el.textContent.toLowerCase().includes(input.value.toLowerCase()));placeDesk()};
 input.focus();$('manageModels').onclick=()=>{deskClose();call('open_settings')}
}
function paintTabs(){
 for(const key of pref.order){
  const b=tabs.find(t=>t.dataset.tab===key);
  b.style.order=pref.order.indexOf(key)+(pref.fixed.includes(key)?0:10);
  b.classList.toggle('pinned',pref.fixed.includes(key));
  b.classList.toggle('hidden',pref.hidden.includes(key)&&key!==panelTab())
 }
}
function tabMenu(){
 deskMenu($('tabOptions'),'Inspector tabs','<div class="hint">Pinned tabs appear first. Use the arrows to reorder within a section.</div>'+pref.order.map((k,i)=>{
 const fixed=pref.fixed.includes(k),hidden=pref.hidden.includes(k);
 return '<div class="rowp"><span>'+({files:'Files',plan:'Plan',agents:'Agents',shell:'Activity',context:'Context'})[k]+'</span>'+
 '<button title="Move up">'+deskIcon('up')+'</button><button title="Move down">'+deskIcon('down')+'</button><button title="'+(fixed?'Unpin':'Pin')+'" class="'+(fixed?'dalways':'')+'">'+deskIcon('pin')+'</button><button>'+(hidden?'Show':'Hide')+'</button></div>'
 }).join(''));
 menuBox.querySelectorAll('.rowp').forEach((row,i)=>row.querySelectorAll('button').forEach((b,j)=>{
  const k=pref.order[i],same=pref.order.filter(x=>pref.fixed.includes(x)===pref.fixed.includes(k));
  const dest=same[same.indexOf(k)+(j===0?-1:1)];
  b.disabled=j<2?!dest:j===3&&!pref.hidden.includes(k)&&pref.hidden.length>=4;
  b.onclick=()=>{
    if(j<2){const n=pref.order.indexOf(dest);[pref.order[n],pref.order[i]]=[k,dest]}
    else{const a=j===2?pref.fixed:pref.hidden;toggleEntry(a,k);
      if(pref.hidden.includes(panelTab()))openPanelTab(pref.order.find(x=>!pref.hidden.includes(x)))}
    paintTabs();rememberUI();tabMenu()
  }
 }))
}
function toggleEntry(a,k){const i=a.indexOf(k);if(i<0)a.push(k);else a.splice(i,1)}
function navRows(){
 const list=S.chats||[];
 if(navFilter==='stars')return list.filter(c=>pref.stars.includes(c.id));
 if(navFilter==='pins')return list.filter(c=>pref.pins.includes(c.id));
 if(navFilter)return list.filter(c=>c.project===navFilter.slice(2));
 return pref.pins.length?list.slice().sort((a,b)=>Number(pref.pins.includes(b.id))-Number(pref.pins.includes(a.id))):list
}
function markRow(row,c){
 const bar=row.querySelector('.chat-acts');
 ['edit','export','trash'].forEach((k,i)=>bar.children[i].innerHTML=deskIcon(k));
 for(const [key,icon,label] of [['pins','pin','Pin'],['stars','star','Favorite']]){
  const on=pref[key].includes(c.id),b=document.createElement('button');
  b.title=on?(key==='pins'?'Unpin':'Remove favorite'):label;b.classList.toggle('marked',on);
  b.innerHTML=deskIcon(icon);
  if(on)row.querySelector('.cmeta').insertAdjacentHTML('beforeend','<span class="markStar">'+deskIcon(icon)+'</span>');
  b.onclick=e=>{e.stopPropagation();toggleEntry(pref[key],c.id);rememberUI();$('chats')._sig=null;renderChats()};bar.append(b)
 }
}
function filterNav(k){
 navFilter=navFilter===k?'':k;
 for(const id of ['stars','pins','recent'])$(id).setAttribute('aria-pressed',String(navFilter===id||(id==='recent'&&navFilter.startsWith('p:'))));
 $('navReset').classList.toggle('hidden',!navFilter);
 $('navReset').textContent=(navFilter.startsWith('p:')?navFilter.slice(2):navFilter==='pins'?'Pinned':'Favorites')+'  ×';
 $('chats')._sig=null;renderChats()
}
function recentMenu(){
 const projects=[...new Set([...pref.recent,...(S.chats||[]).map(c=>c.project)])].filter(n=>n&&(S.chats||[]).some(c=>c.project===n));
 deskMenu($('recent'),'Recent projects',projects.map(p=>deskOption(p,navFilter==='p:'+p)).join('')||'<p class="hint">No project chats yet.</p>');
 menuBox.querySelectorAll('.option').forEach((b,i)=>b.onclick=()=>{deskClose();filterNav('p:'+projects[i])})
}

const permLevels=['always','ask','off'], permWords=['Allow','Ask','Off'];
function dState(t){return t.state==='allow'?'always':t.state}
function permDetails(anchor,key){
 const rows=S.permission_sections[key];if(!rows)return deskClose();
 const buttons=(name,selected,locked)=>'<div class="rowp"><span>'+pEsc(name)+'</span>'+permLevels.map((v,i)=>'<button '+(locked?'disabled ':'')+'class="'+(selected===v?'pick d'+v:'')+'">'+permWords[i]+'</button>').join('')+'</div>';
 const mixed=new Set(rows.map(dState));
 let html='<p class="hint">Green = Allow · Amber = Ask · Red = Off<br>Permissions apply across chats. Studio grants apply only here.</p>';
 if(S.tools_off)html+='<p class="hint">Choose a tool below to enable it. All other tools will stay off.</p>';
 html+=buttons('Entire group',mixed.size===1?dState(rows[0]):'',S.tools_off||rows.some(t=>t.mode));
 for(const t of rows){
  html+=t.mode?'<div class="rowp"><span>'+pEsc(t.label)+'</span><small>'+pEsc(t.mode==='Plan'?'Blocked by Plan':t.stored==='off'?'Off in settings':t.mode)+'</small>'+(t.mode==='Plan'||(t.stored==='off'&&t.mode!=='Granted')?'':'<button>'+(t.mode==='Granted'?'Revoke':'Grant')+'</button>')+'</div>':buttons(t.label,dState(t),false)
 }
 const scroll=menuBox.scrollTop;
 deskMenu(anchor,key+' permissions',html,true);permissionOpen=key;
 menuBox.querySelectorAll('.rowp').forEach((row,i)=>{
   const t=rows[i-1];if(t)row.title=t.name;
   row.querySelectorAll('button').forEach((btn,j)=>btn.onclick=async()=>{
     
     const r=t&&t.mode?await call('cycle_perm',t.name):await call('permission_level',key,t?t.name:'',permLevels[j],S.current||'');
     if(r?.error)deskClose()
   })
 });
 menuBox.scrollTop=scroll
}
function permissionBar(){
 const el=$('permissions'), sections=S.permission_sections, use=!!sections&&!pref.classic;
 document.querySelector('.toolstrip').classList.toggle('hidden',use);
 el.classList.toggle('hidden',!use);
 if(!use){if(permissionOpen)deskClose();el._sig=null;return}
 if(unchanged(el,JSON.stringify([S.current,S.tools_collapsed,S.tools_off,sections])))return;
 const opened=permissionOpen;
 el.classList.toggle('folded',!!S.tools_collapsed);
 el.innerHTML='<button class="dtext" id="foldPerm" aria-expanded="'+!S.tools_collapsed+'">'+deskIcon('tools')+'Tools '+deskIcon(S.tools_collapsed?'right':'down')+'</button>';
 $('foldPerm').onclick=()=>call('toggle_tools_strip');
 if(S.tools_collapsed){if(opened)deskClose();return}
 for(const [k,rows] of Object.entries(sections)){
   if(!rows.length)continue;
   const b=document.createElement('button'),used=permLevels.map(v=>rows.filter(t=>dState(t)===v).length);
   b.className='dbtn';b.title=k+' · '+used.map((n,i)=>n+' '+permWords[i]).join(' · ');
   b.setAttribute('aria-label',b.title);
   b.innerHTML=deskIcon(Object.hasOwn(deskPaths,k)?k:'MCP')+'<span class="cut">'+pEsc(k)+'</span><span class="marks">'+used.map((n,i)=>n?'<i class="dlamp d'+permLevels[i]+'"></i>':'').join('')+'</span>';
   b.onclick=()=>permissionOpen===k?deskClose():permDetails(b,k);el.append(b);
   if(k===opened)permDetails(b,k)
 }
 if(opened&&!sections[opened])deskClose()
}
function paintTimings(){
 // The bridge sends "rate · cumulative tokens · TTFT". Keep the full count
 // in the normal status bar, and only the measured timings beside Send.
 const split=String(S.speed||"").trim().split(/\s*·\s*TTFT\s*/i);
 const rate=String(S.tps||split[0]);
 $("t-tps").textContent=isMinimal()?(rate.split(/\s*·\s*/).find(s=>/tok\/s/i.test(s))||""):rate;
 $("t-ttft").textContent=S.ttft?"TTFT "+S.ttft+"s":split[1]?"TTFT "+split[1]:"";
}
let shownPlanLimit=0, shownPlanPause=0;
function planBar(kind,text,label,go){
 $('planNotice')?.remove();
 const bar=document.createElement('div');
 bar.id='planNotice';
 bar.dataset.kind=kind;
 bar.setAttribute('role','alert');
 bar.style.cssText='display:flex;align-items:center;flex-wrap:wrap;gap:6px;padding:7px 10px;margin-bottom:6px;border:1px solid var(--warning);border-radius:8px;font-size:calc(var(--fs)*13/12)';
 bar.innerHTML='<span style="flex:1 1 190px">'+pEsc(text)+'</span><button class="p-btn" id="planReview">'+label+'</button><button class="p-btn" id="planDismiss">Dismiss</button>';
 $('text').closest('.composer').before(bar);
 $('planReview').onclick=go;
 $('planDismiss').onclick=()=>bar.remove();
}
function deskStatus(){
 if(S.plan_limit_notice && shownPlanLimit!==S.plan_limit_notice){
   shownPlanLimit=S.plan_limit_notice;
   planBar('limit','ChatGPT reported an app or plan limit. Plan requests paused. Resume in Settings > Models after checking usage.','Manage usage',()=>call('open_url','https://chatgpt.com/settings/usage'));
 }
 const paused=S.plan_paused||{};
 if((paused.at||0)!==shownPlanPause){
   shownPlanPause=paused.at||0;
   if(paused.text)planBar('paused','Your message was not sent. '+paused.text,'Open Settings',()=>call('open_settings'));
   else if($('planNotice')?.dataset.kind==='paused')$('planNotice').remove();
 }
 const status=S.server?(S.endpoint_status||'Unknown'):'No server';
 const conn=$('connection');conn.classList.toggle('good',status==='Connected');
 conn.classList.toggle('bad',/failed|error|unavailable/i.test(status));
 $('endpoint').textContent=status;
 const planOn=String(S.server||'').startsWith('https://chatgpt-plan.invalid/');
 $('modelName').textContent=(planOn?'Using ChatGPT plan · ':'')+(S.model_gone?S.model_gone+' is gone. Pick a model':S.model||'Choose model');
 $('modelPick').title=$('t-model').title=$('t-model').textContent;
 $('t-title').title=$('t-title').textContent;
 $('t-proj').textContent=S.project||'';
 $('projectTrail').classList.toggle('hidden',!S.project);
 $('projectTrail').title='Project: '+(S.project||'');
 paintTimings();
 $('ctxPercent').textContent=S.ctx_window?Math.round(S.ctx_pct||0)+'%':'';
 const jobs=[...(S.panel_bg||[]),...(S.panel_live||[])].filter(x=>x.running||x.state==='running').length,
       agents=(S.panel_agents||[]).filter(agentActive).length, count=jobs+agents;
 $('jobLabel').textContent=count?count+' background task'+(count===1?'':'s'):(S.busy?'Working':S.stopped?'Stopped':'Idle');
 $('jobs').title=jobs+' active commands, '+agents+' active agents or reviews';
 $('jobs').classList.toggle('active',count>0||!!S.busy);
 $('jobs').onclick=()=>revealPanel(jobs||!agents?'shell':'agents');
 if(appearanceReady&&!detached&&S.project&&lastProject!==S.project){
   lastProject=S.project;
   if(pref.recent[0]!==S.project){pref.recent=[S.project,...pref.recent.filter(p=>p!==S.project)].slice(0,15);rememberUI()}
 }
 if(detached)document.querySelector('.panel-title').textContent='Inspector · '+(S.title||'New chat');
 deskResponsive()
}
function codeActions(pre,index){
 if(pre.closest('.codeframe')||!pre.querySelector('.copy')||pre.closest('details'))return;
 const lang=pre.dataset.lang||'text',ext=({python:'py',javascript:'js',typescript:'ts',bash:'sh',csharp:'cs',markdown:'md',text:'txt'})[lang]||lang;
 const prev=pre.previousElementSibling?.textContent.trim()||'';
 const hint=prev.match(/([\w.-]+\.[a-z0-9]{1,10})[\s:\x60*]*$/i);
 const name=hint?hint[1]:'snippet-'+(index+1)+'.'+ext;
 const source=()=>Array.from(pre.childNodes).filter(n=>!n.matches?.('.copy,.view')).map(n=>n.textContent).join('');
 const wrap=document.createElement('div');wrap.className='codeframe';
 const head=document.createElement('div');head.className='codehead';
 head.innerHTML='<strong title="'+pEsc(name)+'">'+pEsc(name)+'</strong><span class="lang">'+pEsc(lang)+'</span><button class="dtext">Compare</button><button class="dtext">Save</button>';
 pre.before(wrap);wrap.append(head,pre);
 const lines=source().replace(/\n$/,'').split('\n').length;
 pre.dataset.numbers=Array.from({length:lines},(_,i)=>i+1).join('\n');
 pre.style.setProperty('--gutter',(String(lines).length+3)+'ch');
 head.querySelectorAll('button').forEach((b,i)=>b.onclick=async()=>{
  const out=await call('code_file',i?'save':'compare',name,source());
  if(out?.saved)toast('Saved '+out.saved);
  if(out&&typeof out.diff==='string'){
   $('diffTitle').textContent=out.name+' → '+name;
   $('diffSource').innerHTML=colorDiff(out.diff||'No line differences.');
   $('codeDiff').showModal()
  }
 })
 const snippet=document.createElement('button');snippet.className='dtext';snippet.textContent='Snippet';
 snippet.onclick=()=>window.saveDeskText('Snippets',source(),name,lang);head.lastElementChild.before(snippet);
 new ResizeObserver(()=>pre.style.setProperty('--lineTop',(head.offsetHeight+10)+'px')).observe(head);
}
function bindDesk(){
 bindMinimal();
 const icons={sideBtn:'menu',panelBtn:'inspector',themeBtn:'sun',attach:'attach',edit:'edit',mic:'mic',tts:'tts',settings:'settings',new:'plus',focusBtn:'focus',panelWide:'focus',popPanel:'detach',tabOptions:'tools',panelClose:'close',pins:'pin',stars:'star'};
 for(const [id,k] of Object.entries(icons))$(id).innerHTML=deskIcon(k);
 $('projectTrail').insertAdjacentHTML('afterbegin',deskIcon('Files'));
 $('layoutBtn').innerHTML=deskIcon('layout')+'<span id="layoutName">Develop</span>';
 $('modelPick').innerHTML=deskIcon('model')+'<span id="modelName">Choose model</span>'+deskIcon('down');
 $('jobs').innerHTML=deskIcon('activity')+'<span id="jobLabel">Idle</span>';
 $('recent').innerHTML=deskIcon('clock')+'Recent';
 $('stars').onclick=()=>filterNav('stars');$('pins').onclick=()=>filterNav('pins');$('recent').onclick=recentMenu;
 $('navReset').onclick=()=>filterNav('');
 $('modelPick').onclick=modelMenu;$('themeBtn').onclick=themeMenu;$('layoutBtn').onclick=layoutMenu;
 $('advanced').onclick=()=>{pref.advanced=!pref.advanced;deskLook();rememberUI()};
 $('ctxBlock').onclick=()=>revealPanel('context');
 $('tabOptions').onclick=tabMenu;
 $('panelWide').onclick=()=>{
  const wide=document.body.classList.toggle('bigPanel');
  if(!detached)call('workspace','wide',{wide});deskResponsive()
 };
 $('popPanel').onclick=async()=>{const r=await call('detach_inspector',panelTab());if(r?.ok)$('panelClose').click()};
 $('focusBtn').onclick=async()=>{
  if($('focusBtn').disabled)return;
  $('focusBtn').disabled=true;const r=await call('focus_fullscreen');$('focusBtn').disabled=false;
  const active=document.body.classList.toggle('focus');
  $('focusBtn').title=active?'Leave focus (F11)':'Fullscreen focus (F11)';
  $('focusBtn').innerHTML=active?deskIcon('close'):deskIcon('focus');
  if(!r?.ok)toast('Using in-window focus mode')
 };
 $('diffClose').onclick=()=>$('codeDiff').close();
}

/* Project dashboard. Each edit starts from an explicit saved profile revision. */
