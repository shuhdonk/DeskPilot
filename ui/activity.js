/* Transcript activity is a view of the rendered chat only. The original drawers
   stay in the DOM and the bridge supplies full contents only on an explicit open. */
(()=>{
  const style = document.createElement("style");
  style.textContent = `
#transcript .activity-source, #transcript .act-group [hidden], #transcript .act-group[hidden],
.activity-hud[hidden]{display:none!important}
.act-group,.activity-hud{
 --act-dim:color-mix(in srgb,var(--dim) 72%,var(--text));
 --act-blue:color-mix(in srgb,var(--accent) 59%,var(--text));
 --act-gold:color-mix(in srgb,var(--warning) 64%,var(--text));
 --act-green:color-mix(in srgb,var(--success) 68%,var(--text));
 --act-red:color-mix(in srgb,var(--danger) 83%,var(--text));
 font-size:clamp(var(--fs),.93em,1.2em);color:var(--act-dim);min-width:0;
}
.act-group{margin:7px 0 10px;line-height:1.45}
.act-summary,.act-call,.activity-hud,.act-copy{
 display:flex;align-items:center;text-align:left;gap:8px;line-height:1.45;
 color:inherit;background:transparent;border:none;border-radius:7px;padding:6px 8px;
 min-width:0;max-width:100%;font-weight:500;user-select:none
}
:is(.act-summary,.act-call,.activity-hud,.act-copy):hover{background:var(--surface2);color:var(--text)}
:is(.act-summary,.act-call,.activity-hud,.act-copy):focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.act-summary{flex-wrap:wrap;row-gap:3px}
.act-summary .ico,.act-call .ico,.activity-hud .ico{width:14px;height:14px;flex:none}
.act-summary[aria-expanded=true]>.ico,.act-call[aria-expanded=true]>.ico{transform:rotate(90deg)}
.act-total{font-weight:600}
.act-time{color:var(--act-dim);font-variant-numeric:tabular-nums;font-size:.93em;white-space:nowrap}
.act-alert,.act-row[data-state=failed] .act-name,.act-row[data-state=failed] .act-mark,
.activity-hud[data-alert=true] .act-label{color:var(--act-red)}
.act-alert{font-weight:600}
.act-mark,.act-good{color:var(--act-green);display:inline-flex;align-items:center;justify-content:center;width:14px;flex:none}
.act-row[data-state=unknown] .act-mark,.act-row[data-shell=true] .act-name{color:var(--act-gold)}
.act-label,.act-name{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1 1 auto}
.act-label,.act-name,.act-live{color:var(--act-blue)}
.act-live{font-size:.98em;overflow-wrap:anywhere;margin:0 0 4px 30px}
.act-row[data-state=failed] .act-name{color:var(--act-red)}
.act-list{min-width:0}
.act-summary:not([hidden])+.act-list{border-left:1px solid var(--border);padding-left:8px;margin-left:14px}
.act-call{width:100%}
.act-row+.act-row{margin-top:1px}
.act-pulse{display:inline-block;flex:none;width:7px;height:7px;border-radius:50%;background:var(--accent);margin:0 3px}
@media(prefers-reduced-motion:no-preference){.act-pulse{animation:actPulse 1.5s infinite ease-in-out}}
@keyframes actPulse{0%,100%{opacity:.65}50%{opacity:1;box-shadow:0 0 0 4px color-mix(in srgb,var(--accent) 12%,transparent)}}
.act-data{margin:3px 5px 10px 15px;padding:9px 12px;min-width:0;border:1px solid var(--border);
 border-radius:9px;background:var(--surface);overflow-wrap:anywhere}
.act-data .act-head{display:flex;align-items:center;gap:8px;justify-content:space-between;font-weight:600}
.act-data .act-head b{font-weight:600}
.act-copy{font-size:.92em;padding:3px 8px;flex:none}
#transcript .act-data pre{max-height:min(45vh,380px);margin:5px 0 10px;overflow:auto;line-height:1.55;
 white-space:pre-wrap;overflow-wrap:anywhere;font: .96em/1.55 var(--mono);color:var(--text);user-select:text;tab-size:4}
#transcript .act-data pre:last-child{margin-bottom:2px}
.activity-hud{width:100%;color:var(--act-dim);margin:0 0 5px;font-size:max(var(--fs),.95em);flex-wrap:wrap;row-gap:0}
.activity-hud .act-label{font-weight:550;flex:0 1 auto;max-width:calc(100% - 48px)}
.activity-hud .act-time{flex:1 1 0;min-width:min(24ch,70%);white-space:normal}
.activity-hud .act-pulse[hidden]{display:none}
.live-peek{max-height:9.5em;overflow:auto;margin:0 0 6px;padding:7px 9px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text);font-size:var(--fs);line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere}
.live-peek[hidden]{display:none}
.activity-hud[data-slow=true] :is(.act-label,.act-time){color:var(--act-gold)}
@media(max-width:650px){.act-data{margin-inline:0;padding:7px}.act-summary:not([hidden])+.act-list{margin-left:6px;padding-left:3px}.act-call,.activity-hud{gap:5px;padding-inline:4px}}
`;
  document.head.append(style);

  const node=(tag,cls,text)=>{
    const el=document.createElement(tag);
    if(cls)el.className=cls;
    if(text!=null)el.textContent=text;
    return el;
  };
  const button=cls=>{const el=node("button",cls);el.type="button";return el};
  const icon=(name,cls)=>{
    const el=node("span",cls);
    el.innerHTML=deskIcon(name);
    return el;
  };
  const count=(n,unit)=>n+" "+unit+(n===1?"":"s");
  function progress(row){
    const action={Read:"Reading",Edited:"Editing",Wrote:"Writing",Checked:"Checking",
      Ran:"Running",Opened:"Opening",Searched:"Searching",Saved:"Saving",Asked:"Asking",
      Loaded:"Loading",Listed:"Listing",Applied:"Applying",Looked:"Looking",Started:"Starting",
      Updated:"Updating",Gave:"Giving",Used:"Using",Made:"Making",Took:"Taking",Set:"Setting"};
    return row.label.replace(/^\w+/,v=>action[v]||v);
  }

  const hud=button("activity-hud");
  hud.hidden=true;
  hud.title="Open Activity in the Inspector";
  const peek=node("pre","live-peek");
  peek.hidden=true;peek.tabIndex=0;peek.setAttribute("aria-label","What the model is writing now");
  let looking=false,asking=false;
  hud.onclick=e=>{
    if(!canLook() || e.target.closest(".ico"))return revealPanel("shell");
    looking=!looking;showLook();
  };
  // Only while the main model of this chat sends something that can be read.
  function canLook(){
    return !!S.busy && (S.live||[]).some(r=>r.chat===S.current && r.kind==="chat" && r.chars && !r.doing.startsWith("run "));
  }
  function showLook(){
    const can=canLook(), show=looking && can, cid=S.current;
    hud.title=can?(looking?"Hide what is being written":"Show what is being written"):"Open Activity in the Inspector";
    if(can)hud.setAttribute("aria-expanded",String(looking));else hud.removeAttribute("aria-expanded");
    if(!show){peek.hidden=true;return}
    if(asking)return;
    asking=true;
    call("writing_now",cid).then(r=>{
      if(!looking || S.current!==cid || !r || r.error || !r.text)return;
      const below=peek.hidden || peek.scrollTop+peek.clientHeight>=peek.scrollHeight-8;
      peek.hidden=false;
      if(peek.textContent!==r.text)peek.textContent=r.text;
      if(below)peek.scrollTop=peek.scrollHeight;
    }).finally(()=>{asking=false});
  }
  const hudPulse=node("span","act-pulse"),hudText=node("span","act-label"),hudMore=node("span","act-time");
  hudText.setAttribute("aria-live","polite");
  hud.append(hudPulse,hudText,hudMore,icon("activity"));
  document.querySelector(".composer-inner").prepend(hud,peek);

  let mode="compact",owner=null,groups=[],records=new Map(),active=null,tick=null;
  // A group remains open while the reader has explicitly opened it, even if
  // more tool calls arrive, the tool changes status, or the turn finishes.
  const expanded=new Set(), quietReveals=new Set(), details=new Map(), liveSince=new Map();
  function clear(){
    owner=S.current;
    groups=[];records.clear();active=null;
    expanded.clear();quietReveals.clear();details.clear();liveSince.clear();
    hud.hidden=true;
    clearInterval(tick);tick=null;
  }
  function unchangedOwner(){return owner===S.current && trOwner===S.current}
  function runningHere(){
    const chat=(S.chats||[]).find(x=>x.id===S.current);
    return !!S.busy && (chat?.running??true);
  }

  // Never parse natural language supplied by the model to decide which parts
  // of the transcript may be hidden. Only renderer-marked tool drawers qualify.
  function collect(){
    const keys=new Map();
    for(const turn of tr.querySelectorAll(".turn.asst")){
      let block=null,spacing=[];
      for(const h of Array.from(turn.children)){
        if(h.classList.contains("act-group"))continue;
        const d=h.dataset;
        if(!d.tool || !["call","output"].includes(d.kind)){
          if(block && h.matches("pre.code_block") && /^Running(?:\.{1,3}|…)\s*$/.test(h.textContent.trim()) &&
             h.previousElementSibling?.dataset.state==="running"){
            block.sources.push(h);
          }else if(block && h.matches(".blank"))spacing.push(h);
          else {block=null;spacing=[]}
          continue;
        }
        if(!block){
          block={rows:[],sources:[]};
          groups.push(block);
        }
        block.sources.push(...spacing,h);
        spacing=[];
        const name=d.tool,id=d.toolId||"";
        // History may be [call A, call B, output A, output B]. IDs take
        // precedence over order. Legacy calls without IDs use name + FIFO.
        let row=d.kind==="output" && block.rows.find(r=>!r.output && r.id===id && r.name===name);
        if(!row){
          const base=id||d.ref||d.hook;
          const n=(keys.get(base)||0)+1;
          keys.set(base,n);
          const key=JSON.stringify([owner,base,n]);
          row={key,id,name,group:block,duration:null,state:"unknown",
               label:d.label||name.replaceAll("_"," "),hint:d.detail||""};
          block.rows.push(row);
          records.set(key,row);
        }
        row[d.kind]=h;
        if(["ok","failed","running","unknown"].includes(d.state))row.state=d.state;
        if(d.duration && Number.isFinite(+d.duration) && +d.duration>=0)row.duration=+d.duration;
      }
    }
    const working=runningHere();
    for(const group of groups){
      group.key=group.rows[0].key;
      for(const row of group.rows){
        if(!row.output && !working || row.state==="running" && !working)row.state="unknown";
        if(row.state==="running" && !liveSince.has(row.key))liveSince.set(row.key,performance.now());
      }
    }
    for(const key of liveSince.keys())if(records.get(key)?.state!=="running")liveSince.delete(key);
    for(const key of details.keys())if(!records.has(key))details.delete(key);
    for(const key of expanded)if(!records.has(key))expanded.delete(key);
    for(const key of quietReveals)if(!records.has(key))quietReveals.delete(key);
  }

  async function fetchDetail(row){
    const chat=owner;
    const answer=await call("tool_activity_detail",chat,row.id,row.call?.dataset.ref||"",row.output?.dataset.ref||"");
    if(!unchangedOwner() || chat!==owner || !records.has(row.key))return null;
    if(answer?.ok)return {call:answer.call||"",output:answer.output||""};
    return null;
  }
  function payload(box,heading,text){
    const title=node("div","act-head");
    title.append(node("b","",heading));
    if(text){
      const copy=button("act-copy");
      copy.textContent="Copy";copy.title="Copy "+heading;
      copy.onclick=async()=>{
        const r=await call("copy_text",text);
        copy.textContent=r?.ok?"Copied":"Copy failed";
        setTimeout(()=>copy.textContent="Copy",1400);
      };
      title.append(copy);
    }
    box.append(title,node("pre","",text||"(empty)"));
  }
  // Opening a long result is a reading action. Don't jump past it on the
  // next streaming repaint, or leave auto-follow off if the result still fits.
  function holdPosition(){
    if(tr.scrollHeight-tr.clientHeight-tr.scrollTop>=60)stick=false;
  }
  function showDetail(row){
    const signature=JSON.stringify([row.state,row.call?.dataset.ref,row.output?.dataset.ref]);
    let info=details.get(row.key);
    if(!info || info.signature!==signature){
      const box=node("div","act-data","Loading tool details…");
      info={box,signature};
      details.set(row.key,info);
      fetchDetail(row).then(value=>{
        if(details.get(row.key)!==info)return;
        box.replaceChildren();
        if(!value){
          box.append(node("div","act-alert","Full details unavailable. Reopen the conversation to try again."));
          for(const h of [row.call,row.output])if(h)box.append(node("pre","",h.textContent.trim()));
          return;
        }
        payload(box,row.name+" · Arguments",value.call);
        if(row.state==="running" || !row.output){
          box.append(node("div","",row.state==="running"?"Running…":"No result recorded"));
        }else payload(box,"Output",value.output);
        if(box.isConnected && box.offsetHeight)holdPosition();
      });
    }
    row.element.append(info.box);
    row.button.setAttribute("aria-expanded","true");
  }
  function rowElement(row){
    const el=row.element=node("div","act-row");
    const b=row.button=button("act-call");
    b.dataset.activityKey=row.key;
    b.innerHTML=deskIcon("right");
    b.setAttribute("aria-expanded","false");
    el.dataset.state=row.state;
    el.dataset.shell=String(row.name==="run_shell" || row.name==="run_background");
    const label=row.state==="running"?progress(row):row.label;
    const state={ok:"Completed",failed:"Failed",unknown:"No result",running:"Running"}[row.state];
    const mark=row.state==="running"?node("span","act-pulse"):
               row.state==="unknown"?node("span","act-mark","?"):icon(row.state==="failed"?"close":"check","act-mark");
    row.clock=node("span","act-time",liveTime(row.duration));
    b.append(mark,node("span","act-name",label));
    if(row.state==="failed" || row.state==="unknown")b.append(node("span","act-alert",state));
    b.append(row.clock);
    b.title=[label,row.name,row.hint].filter(Boolean).join("\n");
    b.setAttribute("aria-label",[state,label,row.name,liveTime(row.duration)].filter(Boolean).join(", "));
    b.onclick=()=>{
      const info=details.get(row.key);
      if(info){
        details.delete(row.key);info.box.remove();
        b.setAttribute("aria-expanded","false");
      }else showDetail(row);
    };
    el.append(b);
    if(details.has(row.key))showDetail(row);
    return el;
  }

  function syncDisclosure(group){
    const open=expanded.has(group.key), detailed=mode==="detailed";
    group.element.hidden=mode==="quiet" && !group.errors && !group.missing && !quietReveals.has(group.key);
    group.summary.hidden=detailed;
    group.summary.setAttribute("aria-expanded",String(open));
    group.list.hidden=!detailed && !open;
    if(!group.list.hidden && !group.list.childElementCount){
      for(const row of group.rows)group.list.append(rowElement(row));
    }
    if(group.live)group.live.hidden=detailed || open;
  }
  function makeGroup(group){
    const rows=group.rows;
    group.pending=rows.find(r=>r.state==="running");
    group.errors=rows.filter(r=>r.state==="failed").length;
    group.missing=rows.filter(r=>r.state==="unknown").length;
    group.elapsed=rows.every(r=>r.duration!=null || r.state==="running")?
      rows.reduce((s,r)=>s+(r.duration||0),0):null;
    const el=group.element=node("section","act-group");
    const b=group.summary=button("act-summary");
    b.innerHTML=deskIcon("right");
    b.dataset.activityKey=group.key;
    const total=count(rows.length,"tool call");
    if(group.pending)b.append(node("span","act-pulse"),node("span","act-total","Working · "+total));
    else {
      if(!group.errors && !group.missing)b.append(icon("check","act-good"));
      b.append(node("span","act-total",total));
    }
    if(group.errors)b.append(node("span","act-alert",group.errors+" failed"));
    if(group.missing)b.append(node("span","act-alert",group.missing+" without a result"));
    group.count=node("span","act-time");
    group.count.hidden=true;
    group.clock=node("span","act-time",liveTime(group.elapsed));
    group.clock.title="Time spent running tools";
    group.clock.hidden=group.elapsed==null;
    b.append(group.count,group.clock);
    b.onclick=()=>{
      if(expanded.has(group.key)){
        expanded.delete(group.key);
        quietReveals.delete(group.key);
      }
      else expanded.add(group.key);
      syncDisclosure(group);
      if(expanded.has(group.key))holdPosition();
    };
    group.list=node("div","act-list");
    el.append(b,group.list);
    if(group.pending){
      group.live=node("div","act-live",progress(group.pending)+"…");
      el.append(group.live);
    }else group.live=null;
    syncDisclosure(group);
    group.sources[0].before(el);
    for(const h of group.sources)h.classList.add("activity-source");
  }

  // Tick only the active row, never the full history, while a tool is running.
  function updateElapsed(){
    if(!active)return;
    const row=active.pending;
    const seconds=Math.max(0,(performance.now()-liveSince.get(row.key))/1000);
    active.clock.hidden=false;
    active.clock.textContent=liveTime((active.elapsed||0)+seconds);
    if(row.clock)row.clock.textContent=liveTime(seconds);
  }
  function refresh(){
    if(owner!==S.current)clear();
    const busy=runningHere();
    const n=(S.panel_agents||[]).filter(agentActive).length;
    if(active && !busy){
      for(const row of active.rows)if(row.state==="running")row.state="unknown";
      active.element.remove();
      makeGroup(active);
      active=null;
    }
    if(active){
      active.count.hidden=!n;
      active.count.textContent=n?count(n,"agent"):"";
    }
    showLive();
  }
  // The line above the message box. The page counts the seconds itself, the app only reports changes.
  function showLive(){
    updateElapsed();
    const attention=(S.panel_agents||[]).some(a=>agentActive(a) && (a.need || a.hung || a.state==="waiting_permission"));
    const line=liveLine(S,Date.now()/1000,active?progress(active.pending)+"…":"",othersAtWork()?0:commandsRunning());
    const visible=!!line || attention, changed=hud.hidden===visible;
    hud.hidden=!visible;
    if(visible){
      const text=attention?"Agent needs attention":line.text, more=line?.more||"";
      hud.dataset.alert=String(attention);
      hud.dataset.slow=String(!!line?.slow);
      hudPulse.hidden=!!line?.still;
      if(hudText.textContent!==text)hudText.textContent=text;
      if(hudMore.textContent!==more)hudMore.textContent=more;
    }
    showLook();
    if(visible!==!!tick){
      clearInterval(tick);
      tick=visible?setInterval(showLive,1000):null;
    }
    if(changed && stick)tr.scrollTop=tr.scrollHeight;
  }
  const beforePaint=()=>{
    for(const {box} of details.values()){
      for(const pre of box.querySelectorAll("pre"))if(pre.scrollTop)pre.dataset.y=pre.scrollTop;
    }
    const b=document.activeElement;
    if(!unchangedOwner() || !b?.dataset.activityKey || !tr.contains(b))return;
    return {key:b.dataset.activityKey,summary:b.classList.contains("act-summary")};
  };
  function paint(focus){
    if(owner!==S.current)clear();
    const prior=new Map(groups.map(g=>[g.key,g]));
    groups=[];records.clear();active=null;
    collect();
    for(let i=0;i<groups.length;i++){
      let group=groups[i];
      const old=prior.get(group.key);
      if(old?.element.isConnected && old.sources.length===group.sources.length &&
         old.sources.every((h,j)=>h===group.sources[j]) &&
         old.rows.length===group.rows.length &&
         old.rows.every((r,j)=>r.state===group.rows[j].state && r.key===group.rows[j].key)){
        groups[i]=group=old;
        for(const row of group.rows)records.set(row.key,row);
        prior.delete(group.key);
      }else makeGroup(group);
      if(group.pending)active=group;
    }
    for(const old of prior.values())old.element.remove();
    refresh();
    for(const {box} of details.values()){
      for(const pre of box.querySelectorAll("pre[data-y]"))if(pre.offsetHeight){
        pre.scrollTop=+pre.dataset.y;
        delete pre.dataset.y;
      }
    }
    if(focus){
      const row=records.get(focus.key);
      const b=focus.summary?row?.group.summary:row?.button;
      if(b?.isConnected)b.focus({preventScroll:true});
    }
  }
  function setMode(value){
    const next=["detailed","quiet"].includes(value)?value:"compact";
    if(mode===next)return;
    mode=next;
    quietReveals.clear();
    const follow=stick;
    for(const group of groups)syncDisclosure(group);
    if(follow)tr.scrollTop=tr.scrollHeight;
  }
  function openRecord(key){
    const row=records.get(key);
    if(!row || !unchangedOwner())return false;
    expanded.add(row.group.key);
    if(mode==="quiet")quietReveals.add(row.group.key);
    syncDisclosure(row.group);
    if(!details.has(key))showDetail(row);
    stick=false;
    row.button.focus({preventScroll:true});
    row.element.scrollIntoView({block:"start",inline:"nearest"});
    return true;
  }
  Object.assign(window,{
    setActivityMode:setMode,refreshActivity:refresh,paintActivity:paint,beforeActivityPaint:beforePaint,
    getActivityHistory:()=>unchangedOwner()?Array.from(records.values(),({key,name,label,duration,state})=>
      ({key,name,label,duration,state})):[],
    activityDetail:key=>records.has(key)&&unchangedOwner()?fetchDetail(records.get(key)):Promise.resolve(null),
    openActivityHistory:openRecord
  });
})();
