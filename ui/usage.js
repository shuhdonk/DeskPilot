/* Usage is local. Do not turn tokens into an invented subscription percentage. */
(()=>{
const btn=$("usageOpen");
if(!btn)return;
const fmt=n=>n==null?"—":Number(n).toLocaleString(),
 money=n=>n==null?"—":n>0&&n<.00001?"<$0.00001":"$"+Number(n).toFixed(5).replace(/0{1,3}$/,""),
 esc=v=>String(v??"").replace(/[&<>"']/g,c=>"&#"+c.charCodeAt(0)+";"),
 total=r=>(r.inp||0)+(r.output||0),
 option=(value,label)=>'<option value="'+esc(value)+'">'+esc(label)+'</option>';
const views=["Roles","Models","Chats","Projects","Daily","Requests","Saved chat"];
// Keep only the controls for this window's lifetime. Every open reads fresh totals.
const selection={view:"Roles",period:"today",scope:"all",source:"",scopeLabel:""};
const changes={
 baseline:"Baseline",unchanged:"Input unchanged",appended:"Input added at the end",
 options:"Request options changed",tools:"Tool definitions changed",instructions:"Instructions changed",
 user:"User message changed",assistant:"Assistant message changed",tool_call:"Tool call changed",
 tool_result:"Tool result changed",shorter:"Shorter input",other:"Other input changed"
};
function comparison(r){
 const k=r.prefix_kind;
 if(!Object.hasOwn(changes,k))return "";
 const count=r.prefix_count,n=r.prefix_total;
 const match=k!=="baseline"&&n>0&&count!=null
   ?" \u00b7 "+fmt(count)+"/"+fmt(n)+" initial items matched":"";
 return '<small>'+esc(changes[k]+match)+'</small>';
}
function continuitySummary(c){
 if(!c?.compared)return "";
 const reads=c.preserved?' Of those, '+fmt(c.reported-c.zero_reads)+' reported reuse, '+
  fmt(c.zero_reads)+' reported zero reads and '+fmt(c.preserved-c.reported)+' omitted the count.':'';
 return '<p><b>ChatGPT plan</b> · '+fmt(c.preserved)+' of '+fmt(c.compared)+
  ' follow-ups in this selection kept the previous input intact.'+reads+'</p>';
}
function cacheCell(r,write,recent){
 const value=write?r.cache_write:r.cached;
 const reports=write?r.cache_write_reports:r.cache_n;
 const detail=[];
 if(!recent&&value!=null){
  // Older summaries have only the raw read count. Omit impossible legacy ratios.
  const paired=Object.hasOwn(r,"cache_read_paired")?r.cache_read_paired:value;
  if(!write&&r.cache_input>0&&paired!=null&&paired<=r.cache_input)
   detail.push((100*paired/r.cache_input).toLocaleString(undefined,{maximumFractionDigits:1})+"%");
  if(reports>0&&reports<r.n)detail.push(fmt(reports)+"/"+fmt(r.n)+" reports");
  if(!write&&r.cache_paired_n!=null&&r.cache_paired_n<reports)
   detail.push(fmt(r.cache_paired_n)+"/"+fmt(reports)+" with input");
 }
 return '<td>'+fmt(value)+(detail.length?'<small>'+esc(detail.join(" · "))+'</small>':"")+'</td>';
}
btn.onclick=()=>{
 // The close event can arrive after an immediate reopen.
 const previous=$("usageBox");
 if(previous?.open)return;
 previous?.remove();
 const d=document.createElement("dialog");
 d.id="usageBox";
 d.innerHTML=`<style>
#usageBox{box-sizing:border-box;width:min(1080px,96vw);height:min(810px,94vh);max-width:96vw;max-height:94vh;resize:both;overflow:auto;background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:14px;padding:0;font:calc(var(--fs)*14/12) var(--sans)}
#usageBox::backdrop{background:#05091499}
#usageBox .ubody{padding:18px;display:grid;gap:14px;grid-template-columns:minmax(0,1fr)}
#usageBox :is(header,.ufilters,.utabs,.urow){display:flex;align-items:center;flex-wrap:wrap;gap:8px}
#usageBox header strong{font-size:calc(var(--fs)*21/12);flex:1}
#usageBox :is(button,select){font:inherit;padding:7px 10px;border-radius:7px;cursor:pointer;max-width:100%;border:1px solid var(--border);color:inherit;background:var(--surface2)}
#usageBox .utabs button{border-color:transparent;background:none;color:var(--dim)}
#usageBox .utabs button[aria-pressed=true],#usageBox button:hover{color:var(--accent);border-color:var(--accent)}
#usageBox #uScope{flex:1;min-width:140px}
#usageBox .ucards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px}
#usageBox .ucard,#usageBox .uinfo{padding:12px;border-radius:9px;border:1px solid var(--border);background:var(--surface)}
#usageBox .ucard b{display:block;font:600 calc(var(--fs)*19/12) var(--mono);margin:6px 0;overflow-wrap:anywhere}
#usageBox small,#usageBox .unote{font-size:var(--fs);line-height:1.55;color:var(--dim)}
#usageBox .utable{max-height:36vh;overflow:auto;border:1px solid var(--border);border-radius:8px}
#usageBox table{border-collapse:collapse;width:100%;font-size:calc(var(--fs)*13/12);font-variant-numeric:tabular-nums}
#usageBox th,#usageBox td{padding:9px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--border)}
#usageBox th{position:sticky;top:0;background:var(--surface2);color:var(--dim);font-weight:500}
#usageBox :is(th,td):first-child{text-align:left;white-space:normal;min-width:135px;overflow-wrap:anywhere}
#usageBox td small{display:block;max-width:330px}
#usageBox .ubar{height:4px;background:var(--accent);margin-top:5px;border-radius:3px}
#usageBox .uinfo{line-height:1.55;font-size:calc(var(--fs)*13/12)}
#usageBox .uinfo ul{padding-left:18px;margin:5px 0}
#usageBox .umix{display:flex;height:7px;border-radius:6px;overflow:hidden;margin:9px 0}
#usageBox .urow small{white-space:nowrap}
#usageBox .uwarn{color:var(--warning)}
</style>
<div class="ubody">
<header><strong>Usage</strong><button id="uCacheTest" title="Compare automatic and explicit caching on the ChatGPT plan">Cache test</button><button id="uAccount">ChatGPT usage ↗</button><button id="uRouter">OpenRouter ↗</button><button id="uRefresh">Refresh</button><button id="uClose">Close</button></header>
<div class="ufilters"><select id="uTime" aria-label="Period"><option value="today">Today</option><option value="week">This week (Mon–Sun)</option><option value="month">This month</option><option value="all">All recorded</option></select><select id="uScope" aria-label="Scope"><option value="all">All chats</option><option value="current">Current chat</option></select><select id="uSource" aria-label="Provider"><option value="">All providers</option></select></div>
<div id="uCards" class="ucards"></div>
<div id="uTabs" class="utabs"></div><div id="uData"></div>
<div id="uTips" class="uinfo"></div><div id="uNote" class="unote" role="status"></div>
</div>`;
 document.body.appendChild(d);
 d.onclose=()=>d.remove();
 const q=id=>d.querySelector("#u"+id);
 q("Close").onclick=()=>d.close();
 q("CacheTest").onclick=()=>window.openPlanCacheTest?.(refresh);
 q("Account").onclick=()=>call("open_url","https://chatgpt.com/settings/usage");
 q("Router").onclick=()=>call("open_url","https://openrouter.ai/activity");
 let data,view=selection.view,generation=0;
 // Dynamic choices arrive with the report. Show the last choice immediately so
 // the first request (and a quick Refresh) already uses the correct filters.
 q("Time").value=selection.period;
 if(selection.scope!=="all"&&selection.scope!=="current")
  q("Scope").add(new Option(selection.scopeLabel,selection.scope));
 if(selection.source)q("Source").add(new Option(selection.source,selection.source));
 q("Scope").value=selection.scope;
 q("Source").value=selection.source;
 function render(){
  if(!data)return;
  const s=data.total;
  const card=(name,value,note)=>'<div class="ucard"><small>'+name+'</small><b>'+value+'</b><small>'+note+'</small></div>';
  const cacheNote=(label,value,n)=>label+" "+fmt(value)+(n>0?" · "+fmt(n)+(n===1?" report":" reports"):"");
  q("Cards").innerHTML=card("Responses",fmt(s.n),fmt(s.auto||0)+" on auto turns")+
   card("Input tokens",fmt(s.inp),cacheNote("Cache read",s.cached,s.cache_n)+"<br>"+cacheNote("Cache write",s.cache_write,s.cache_write_reports))+
   card("Output tokens",fmt(s.output),fmt(s.reasoning)+" reasoning · "+fmt(s.reason_n)+" reports")+
   card("Known API cost",money(s.usd),fmt(s.estimated||0)+" estimated · "+fmt(s.unpriced||0)+" unpriced");
  q("Tabs").innerHTML=views.map(v=>'<button aria-pressed="'+(view===v)+'">'+v+'</button>').join("");
  q("Tabs").querySelectorAll("button").forEach(b=>b.onclick=()=>{selection.view=view=b.textContent;render()});
  const saved=view==="Saved chat",recent=view==="Requests";
  const rows=({Roles:data.roles,Models:data.models,Chats:data.by_chat,Projects:data.projects,Daily:data.daily,Requests:data.recent,"Saved chat":data.saved})[view];
  const cols=saved?["Input","Output","Cost"]:["Input","Cache read","Cache write","Output","Reasoning","Cost"];
  let html=saved?'<p>Saved lifetime counters for <b>'+esc(data.active)+'</b> only. Filters and totals above do not apply. Partial history excludes separate consultations and reviews. Never add these counts to the ledger.</p>':recent?'<p>Latest 60 recorded responses in this selection.</p>':"";
  if(recent)html=continuitySummary(data.continuity)+html;
  if(recent&&rows.some(r=>r.prefix_kind)){
   html+='<p class="unote">DeskPilot compares ChatGPT plan requests within each chat, agent task, workflow or review. The first request sets a baseline. The match count shows how many items at the start of the previous input stayed the same. ChatGPT reports cache reuse separately.</p>';
  }
  if(rows.length){
   html+='<div class="utable"><table><thead><tr><th>'+view+'</th>'+(!saved&&!recent?'<th>Replies</th>':'')+cols.map(c=>'<th>'+c+'</th>').join("")+'</tr></thead><tbody>';
   for(const r of rows){
    const label=r.title||r.day||(view==="Projects"?r.project||"No project":view==="Models"?r.model:r.role+(r.actor?" · "+r.actor:""));
    const sub=[recent?r.stamp.replace("T"," "):"",r.source,view==="Models"?"":r.model,r.wake_start?"Auto start":r.auto?"Auto":"",r.team_received?"Team update":"",r.retry?"Retry":""].filter(Boolean).join(" · ");
    const bar=!saved&&!recent&&total(s)?'<div class="ubar" style="width:'+Math.min(100,100*total(r)/total(s))+'%"></div>':"";
    html+='<tr><td>'+esc(label)+'<small>'+esc(sub)+'</small>'+(recent?comparison(r):"")+bar+'</td>'+(!saved&&!recent?'<td>'+fmt(r.n)+'</td>':'')+
     '<td>'+fmt(r.inp)+'</td>'+(saved?"":cacheCell(r,false,recent)+cacheCell(r,true,recent))+
     '<td>'+fmt(r.output)+'</td>'+(saved?"":'<td>'+fmt(r.reasoning)+'</td>')+
     '<td>'+(r.estimated?"≈ ":"")+money(r.usd)+'</td></tr>';
   }
   html+='</tbody></table></div>';
   if(!saved)html+='<small>Input includes cache reads (tokens reused) and writes (tokens saved for possible reuse). A dash means unreported. Zero means none.'+
    (!recent&&rows.some(r=>r.cache_input>0)?' Read percentages use only responses that reported both input and cache reads.':'')+'</small>';
  }else html+='<div class="uinfo">No records for this view. New responses appear after Refresh. For earlier work, open the conversation and choose Saved chat.</div>';
  q("Data").innerHTML=html;
  const mix=[["History",Math.max(0,s.history-s.tool_results),"#6c9cff"],["Tool results",s.tool_results,"#41c8b6"],["Tool definitions",s.tools,"#bf95ef"],["Instructions",s.instructions,"#efb850"],["Memory",s.memory,"#ee839c"],["Latest input",s.current,"#9dd16c"]].filter(x=>x[1]>0);
  const mixSum=mix.reduce((a,b)=>a+b[1],0),tips=[];
  let why="";
  if(mixSum){
    why='<b>Estimated main chat input mix</b><div class="umix">'+mix.map(([l,n,c])=>'<div style="width:'+100*n/mixSum+'%;background:'+c+'"></div>').join("")+'</div><div class="urow">'+mix.map(([l,n,c])=>'<small><span style="color:'+c+'">●</span> '+l+' '+Math.round(100*n/mixSum)+'%</small>').join("")+'</div>';
    if(s.history>mixSum*.45)tips.push("History and tool results dominate. Start a fresh chat with a project handoff when changing tasks. Ask agents for short reports and focused diffs.");
    if(s.tools>mixSum*.15)tips.push("Tool definitions repeat on each step. Disable unused tool groups or MCP servers for this task.");
  }
  const reviews=data.roles.filter(r=>r.source==="ChatGPT plan"&&r.role.endsWith("review")).reduce((a,r)=>a+total(r),0);
  if(reviews)tips.push(fmt(reviews)+" reported ChatGPT tokens went to reviews. In Settings → Agents → Reviews, choose reviewers that are not on ChatGPT to spend fewer.");
  if(s.auto)tips.push(fmt(s.wakes||0)+" recorded auto-wake starts. "+fmt(s.auto)+" responses on automatic turns ("+fmt(s.auto_tokens)+" reported tokens)."+(s.legacy_auto?" "+fmt(s.legacy_auto)+" older responses lack turn markers.":""));
  if(s.mid_updates)tips.push(fmt(s.mid_updates)+" responses received team updates during an existing turn. These updates did not start another turn.");
  if(data.roles.some(r=>r.role==="Chat title"&&r.source==="ChatGPT plan"))tips.push("Enable Skip ChatGPT title requests in Agents → Reviews to use the opening message as the title.");
  if(s.retry)tips.push(fmt(s.retry)+" main responses followed another attempt at the same step. Check Activity for repeated errors.");
  q("Tips").innerHTML=why+'<div style="margin-top:6px"><b>Usage tips</b></div>'+(tips.length?'<ul>'+tips.map(t=>'<li>'+t+'</li>').join("")+'</ul>':"Choose ChatGPT plan to isolate subscription activity. Use Roles to compare helpers and reviews.")+'<small>Suggestions follow the filters above. Token counts do not predict the percentage of your ChatGPT allowance. Check ChatGPT usage for your account.</small>';
  q("Note").innerHTML=(data.warning?'<div class="uwarn">'+esc(data.warning)+'</div>':'')+'Local tracking '+(data.first?'since '+esc(data.first.replace("T"," ")):'begins with your next response')+'. Output includes reasoning tokens. Bars show token share. — means unavailable. '+(s.missing||0)+' responses lack complete counts. Costs use reported USD or ≈ list-price estimates. Excludes subscriptions, local power and missing usage. Requests without responses may be absent.';
 }
 async function refresh(){
  if(!d.isConnected)return;
  const g=++generation,scope=q("Scope").value,source=q("Source").value;
  q("Note").textContent="Reading local usage…";
  const r=await call("usage_dashboard",{scope,source,period:q("Time").value});
  if(g!==generation||!d.isConnected)return;
  if(!r?.total){q("Note").textContent=r?.error||"Usage unavailable";return}
  data=r;
  q("Scope").innerHTML=option("all","All chats")+option("current","Current chat")+r.projectList.map(p=>option("project:"+p,"Project · "+(p||"No project"))).join("")+r.chatList.map(([id,t])=>option("chat:"+id,"Chat · "+t)).join("");
  q("Scope").value=scope;
  q("Source").innerHTML=option("","All providers")+r.sources.map(v=>option(v,v)).join("");
  q("Source").value=source;
  // A reset ledger can remove a previously selected chat, project or provider.
  if(q("Scope").value!==scope||q("Source").value!==source){
   if(q("Scope").value!==scope)q("Scope").value="all";
   if(q("Source").value!==source)q("Source").value="";
   return filtersChanged();
  }
  render();
 }
 function filtersChanged(){
  selection.period=q("Time").value;
  selection.scope=q("Scope").value;
  selection.scopeLabel=q("Scope").selectedOptions[0]?.textContent||"";
  selection.source=q("Source").value;
  return refresh();
 }
 for(const id of ["Time","Scope","Source"])q(id).onchange=filtersChanged;
 q("Refresh").onclick=refresh;
 d.showModal();refresh();
};
})();
