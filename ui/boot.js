// Shared dialogs are centered. Resize symmetrically to keep the grip under the pointer.
;(() => {
  for (const dlg of document.querySelectorAll("dialog.hub")) {
    const grip = document.createElement("span");
    grip.className = "sizeGrip";
    grip.title = "Drag to resize. Double-click to maximize or restore. Arrow keys resize.";
    grip.tabIndex = 0;
    grip.setAttribute("aria-label","Resize dialog");
    grip.setAttribute("role","button");
    dlg.append(grip);
    let drag = null, restore = null;
    function size(w,h) {
      dlg.style.width = Math.min(innerWidth*.98,Math.max(450,w))+"px";
      dlg.style.height = Math.min(innerHeight*.97,Math.max(330,h))+"px";
    }
    function toggle(){
      if (restore) {
        Object.assign(dlg.style,restore); restore=null;
      } else {
        restore={width:dlg.style.width,height:dlg.style.height};
        dlg.style.width="98vw";dlg.style.height="97vh";
      }
    }
    grip.ondblclick=toggle;
    grip.onkeydown=e=>{
      if (e.key==="Enter" || e.key===" ") toggle();
      else if (["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)) {
        restore=null;
        size(dlg.offsetWidth+(e.key==="ArrowRight"?24:e.key==="ArrowLeft"?-24:0),
             dlg.offsetHeight+(e.key==="ArrowDown"?24:e.key==="ArrowUp"?-24:0));
      } else return;
      e.preventDefault();e.stopPropagation();
    };
    grip.onpointerdown=e=>{
      if (e.button!==0) return;
      drag={x:e.clientX,y:e.clientY,w:dlg.offsetWidth,h:dlg.offsetHeight,id:e.pointerId};
      try { grip.setPointerCapture(e.pointerId); } catch (_) { /* pointer already released */ }
      e.preventDefault();
    };
    grip.onpointermove=e=>{
      if(!drag || e.pointerId!==drag.id) return;
      restore=null;
      size(drag.w+2*(e.clientX-drag.x),drag.h+2*(e.clientY-drag.y));
    };
    grip.onpointerup=grip.onpointercancel=grip.onlostpointercapture=()=>{drag=null};
  }
})();
/* ---- boot ---------------------------------------------------------------- */
(function boot() {
  const a = api();
  if (typeof a?.[detached?"inspector_state":"boot"] !== "function") {
    setTimeout(boot, 120); return;
  }
  if(detached){
    let appearanceKey;
    const refresh=async()=>{
      if(!document.hidden&&!document.querySelector("#panelBody :is(input,textarea,select):focus")){
        try{
          const r=await a.inspector_state();
          if(r?.chrome){
            S=r.chrome;
            const key=JSON.stringify(r.appearance);
            if(key!==appearanceKey){setupDesk(r.appearance);appearanceKey=key}
            renderChrome()
          }
        }catch(e){toast(String(e))}
      }
      setTimeout(refresh,850)
    };
    refresh();return;
  }
  a.boot().then(r => {
    if (!r) return;
    if (r.error) { toast(r.error + (r.trace ? "\n" + r.trace : "")); return; }
    setupDesk(r.appearance);
    appearanceReady=true;
    if (r.css) {
      const s = document.createElement("style");
      s.textContent = r.css;
      document.head.appendChild(s);
    }
    if (r.chrome) { S = Object.assign({}, S, r.chrome);document.body.classList.toggle('bigPanel',!!S.wide_inspector); renderChrome(); }
    if (r.html) setTranscript(r.html);
    (r.pending_toasts || []).forEach(t => showToast(t));
    historyNotes(r.notes);
    resumeSession(r.recovery);
    $("search").value = r.chrome && r.chrome.search_q ? r.chrome.search_q : "";
    autosize();
    ta.focus();
  }).catch(e => toast("boot failed: " + e));
})();
