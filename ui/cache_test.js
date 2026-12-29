/* Manual ChatGPT plan probe. Only an intentional Run click may start requests. */
(()=>{
// Order bridge calls across dialog instances. A close during start must stop
// that run before a newly opened dialog checks status or starts another run.
let queue=Promise.resolve();
function send(action){
 queue=queue.then(()=>call("plan_cache_test",action)).catch(()=>null);
 return queue;
}
const valid=n=>Number.isSafeInteger(n)&&n>=0;
const count=n=>valid(n)?n.toLocaleString():"—";
const text=s=>typeof s==="string"?s:"";
window.openPlanCacheTest=refresh=>{
 if(document.getElementById("planCacheTest"))return;
 const d=document.createElement("dialog");
 d.id="planCacheTest";
 d.setAttribute("aria-labelledby","pcHeading");
 d.setAttribute("aria-describedby","pcPlan");
 d.innerHTML=`<style>
#planCacheTest{width:min(935px,96vw);max-width:96vw;max-height:94vh;padding:0;overflow:auto;resize:both;border:1px solid var(--border);border-radius:14px;background:var(--bg);color:var(--text);font:calc(var(--fs)*14/12)/1.5 var(--sans);box-shadow:0 18px 60px #0005}
#planCacheTest::backdrop{background:#05091488}
#planCacheTest .pcBody{display:grid;grid-template-columns:minmax(0,1fr);gap:13px;padding:18px}
#planCacheTest :is(header,.pcControls){display:flex;flex-wrap:wrap;gap:10px;align-items:center}
#planCacheTest h2{font-size:calc(var(--fs)*20/12);line-height:1.2;margin:0}
#planCacheTest p{margin:0}
#planCacheTest :is(p,small,td){overflow-wrap:anywhere}
#planCacheTest #pcModel{color:var(--dim);font:calc(var(--fs)*13/12) var(--mono);overflow-wrap:anywhere}
#planCacheTest button{padding:7px 13px;border-radius:8px;background:var(--surface2);border:1px solid var(--border);font-weight:600}
#planCacheTest button:hover:enabled{border-color:var(--accent)}
#planCacheTest button:disabled{opacity:.55;cursor:default}
#planCacheTest #pcClose{margin-left:auto}
#planCacheTest #pcStart{color:white;background:var(--accent2)}
#planCacheTest .pcTests{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:12px}
#planCacheTest .pcTests[hidden]{display:none}
#planCacheTest .pcTest{display:flex;flex-direction:column;align-items:flex-start;justify-content:space-between;gap:10px;padding:12px;border:1px solid var(--border);border-radius:9px}
#planCacheTest #pcStop{color:var(--danger);border-color:currentColor}
#planCacheTest #pcState{flex:1 1 200px;font-size:calc(var(--fs)*13/12)}
#planCacheTest #pcPlan{padding:11px 13px;background:var(--surface);border:1px solid var(--border);border-radius:9px}
#planCacheTest .pcHint{font-size:calc(var(--fs)*13/12);color:var(--dim)}
#planCacheTest #pcResults{overflow:auto;max-height:45vh;border-radius:8px;border:1px solid var(--border)}
#planCacheTest table{width:100%;border-collapse:collapse;font-size:calc(var(--fs)*13/12);font-variant-numeric:tabular-nums;text-align:right}
#planCacheTest :is(td,th){padding:7px 9px;vertical-align:top}
#planCacheTest th{background:var(--surface2);position:sticky;top:0;white-space:nowrap;font-weight:600}
#planCacheTest :is(td,th):nth-child(-n+2),#planCacheTest .pcReason{text-align:left;min-width:100px}
#planCacheTest td.pcNum{white-space:nowrap;overflow-wrap:normal}
#planCacheTest tr.pcGroup td{border-top:1px solid var(--border)}
#planCacheTest .pcHit{color:var(--success);font-weight:600}
#planCacheTest tr:nth-child(even){background:var(--surface)}
</style>
<div class="pcBody">
 <header><h2 id="pcHeading">Cache test</h2><span id="pcModel"></span><button id="pcClose" autofocus>Close</button></header>
 <p id="pcPlan"><strong>Both tests use your active ChatGPT plan allowance.</strong> Only synthetic data is sent. No chats, project data, tool execution or paid API fallback.</p>
 <div class="pcTests" id="pcTests">
  <div class="pcTest">
   <p id="pcQuickInfo"><b>Quick test</b> repeats and extends a short prompt with text alone, inactive tool definitions, then tools with an explicit cache marker.</p>
   <button id="pcStart" aria-describedby="pcPlan pcQuickInfo" disabled>Run test · up to 9 requests</button>
  </div>
  <div class="pcTest">
   <p id="pcCompareInfo"><b>Session comparison</b> alternates requests with and without a stable session ID. It uses an estimated <strong>75,000–85,000 input tokens</strong> across 16 requests.</p>
   <button id="pcCompare" aria-describedby="pcPlan pcCompareInfo" disabled>Compare sessions · 16 requests</button>
  </div>
 </div>
 <div class="pcControls">
  <button id="pcStop" hidden>Stop test</button>
  <p id="pcState" role="status">Checking the ChatGPT connection…</p>
 </div>
 <div id="pcResults" hidden tabindex="0" role="region" aria-label="Test results">
  <table aria-label="Cache test token counts"><thead><tr id="pcHead"></tr></thead><tbody id="pcRows"></tbody></table>
 </div>
 <p id="pcLegend" class="pcHint" hidden>Input includes cache reads and writes. A dash means unreported. Zero means none. Session percentages exclude the first request in each group and missing reports. Quick test diagnostics compare each follow-up with its baseline.</p>
 <p class="pcHint">Closing stops a running test. You can reopen these results until the next test or app exit. Settings stay unchanged.</p>
</div>`;
 const q=key=>d.querySelector("#pc"+key);
 const start=q("Start"),compare=q("Compare"),stop=q("Stop"),state=q("State");
 let timer,version=0,running=false,closed=false,stopping=false;
 function showRows(rows){
  q("Legend").hidden=q("Results").hidden=!rows.length;
  const cols=[["Group","group"],["Request","step"],["Input","inp"],["Cache read","cached"],["Cache write","written"]];
  for(const [label,key] of [["Reusable","reusable"],["Missed","missed"]]){
   if(rows.some(r=>valid(r[key])))cols.push([label,key]);
  }
  if(rows.some(r=>text(r.diagnostic)))cols.push(["Diagnostic","diagnostic"]);
  const head=cols.map(([label,key])=>{
   const th=document.createElement("th");
   th.scope="col";th.textContent=label;
   if(key==="diagnostic")th.className="pcReason";
   return th;
  });
  const body=rows.map((row,i)=>{
   const tr=document.createElement("tr");
   if(i&&row.group!==rows[i-1].group)tr.className="pcGroup";
   for(const [,key] of cols){
    const td=document.createElement("td"),v=row[key];
    if(key==="group"||key==="step"||key==="diagnostic"){
     td.textContent=text(v)||"—";
     if(key==="diagnostic")td.className="pcReason";
    }else{
     td.textContent=count(v);
     td.className=key==="cached"&&valid(v)&&v>0?"pcNum pcHit":"pcNum";
    }
    tr.append(td);
   }
   return tr;
  });
  q("Head").replaceChildren(...head);
  q("Rows").replaceChildren(...body);
 }
 async function request(action){
  clearTimeout(timer);
  const id=++version;
  if(action==="start"||action==="compare"){
   running=true;
   stop.hidden=false;stop.disabled=false;
   if(document.activeElement===start||document.activeElement===compare)stop.focus();
   q("Tests").hidden=true;
   state.textContent="Starting test…";
   showRows([]);
  }else if(action==="stop"){
   if(document.activeElement===stop)q("Close").focus();
   stopping=true;stop.disabled=true;
   state.textContent="Stopping test…";
  }
  const result=await send(action);
  if(closed||id!==version)return;
  const active=running;
  if(!result||typeof result.running!=="boolean"){
   state.textContent="Could not check test status. Close and reopen the test to retry.";
   start.disabled=compare.disabled=true;
   stop.disabled=false;
   stopping=false;
   return;
  }
  running=result.running;
  if(!running)stopping=false;
  if(!running&&document.activeElement===stop)q("Close").focus();
  q("Tests").hidden=running;start.disabled=compare.disabled=running||result.available!==true;
  stop.hidden=!running;stop.disabled=stopping;
  q("Model").textContent=text(result.model);
  const rows=Array.isArray(result.rows)?result.rows.filter(r=>r&&typeof r==="object"):[];
  showRows(rows);
  const msg=text(result.message)||(running?"Running test…":start.disabled?"Select an active ChatGPT plan connection.":"Ready to run.");
  if(state.textContent!==msg)state.textContent=msg;
  if(running)timer=setTimeout(()=>request("status"),700);
  else if(active)refresh?.();
 }
 function dismiss(){
  if(closed)return;
  closed=true;
  clearTimeout(timer);
  window.removeEventListener("keydown",escape,true);
  if(running&&!stopping)send("stop").then(()=>refresh?.());
  else if(stopping)queue.then(()=>refresh?.());
  if(d.open)d.close();
  d.remove();
 }
 // Intercept Escape before the global shortcut can stop the main conversation.
 function escape(e){
  if(e.key!=="Escape"||(e.target!==document.body&&!d.contains(e.target)))return;
  e.preventDefault();e.stopPropagation();dismiss();
 }
 q("Close").onclick=dismiss;
 d.oncancel=e=>{e.preventDefault();dismiss()};
 d.onclose=dismiss;
 start.onclick=()=>{if(!closed&&!running&&!start.disabled)request("start")};
 compare.onclick=()=>{if(!closed&&!running&&!compare.disabled)request("compare")};
 stop.onclick=()=>{if(!closed&&running&&!stopping)request("stop")};
 document.body.appendChild(d);
 window.addEventListener("keydown",escape,true);
 d.showModal();
 request("status");
};
})();
