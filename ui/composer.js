/* ---- input --------------------------------------------------------------- */
const ta = $("text");
/* The floor lives in CSS (min-height, derived from --cfs). Read it instead of repeating
   a literal, or the first keystroke would silently undo any change made there. */
function minTextHeight() {
  return parseFloat(getComputedStyle(ta).minHeight) || 32;
}
/* The height the user dragged the grip to, or 0 for "autosize to content". When non-zero it is
   the box's height, floor AND ceiling (textMax() below raises the CSS cap to meet it), so the
   box holds the size you set and scrolls internally as you type more. What this replaces is the
   old behaviour where autosize() rewrote ta.style.height on every keystroke and silently
   collapsed a dragged box back toward one line (measured: 300px -> 30px on the first input). */
function pinnedHeight() {
  const h = Math.round(Number(S.composer_height) || 0);
  /* A pin at or below the one-line floor expresses no preference - it cannot make the box shorter
     than the floor - but it DOES freeze the box at whatever the floor happened to be when it was
     written. Measured on the owner's profile: stored 34px was exactly the OLD floor at
     chat_font_size 16 (16*1.5+10), so after the floor dropped to 25 the box still rendered 34px and
     the whole change was invisible. Treat <= floor as "autosize to content". A deliberate drag
     always lands above the floor, so real preferences are untouched. */
  if (h <= minTextHeight()) return 0;
  /* A LEGACY floor value is also no preference. The floor used to be cfs*1.5+10, so a box sitting at
     exactly that was never dragged there - it was the one-line minimum, stored by a stray click on
     the handle (the drag clamps to the floor, so a downward drag writes it too). The owner's stored
     34 is precisely 16*1.5+10 at chat_font_size 16, which is why shrinking the CSS floor alone left
     their box unchanged. Matched against the OLD formula rather than a guessed band, so a deliberate
     drag is never cleared. */
  const legacyFloor = Math.round(parseFloat(getComputedStyle(ta).fontSize) * 1.5 + 10);
  return h === legacyFloor ? 0 : h;
}
function textMax() {
  /* The CSS cap has to clear the pinned height or the drag is defeated: with max-height:220px a
     drag to 420 set the inline style to 420px and the box still RENDERED 220px, so the top half
     of the grip's range did nothing at all. */
  return Math.max(220, pinnedHeight());
}
function applyTextMax() {
  document.documentElement.style.setProperty("--text-max", textMax() + "px");
}
function autosize() {
  const floor = Math.max(minTextHeight(), pinnedHeight());
  ta.style.height = "auto";
  ta.style.height = Math.min(textMax(), Math.max(floor, ta.scrollHeight)) + "px";
}
ta.addEventListener("input", autosize);
/* Agent-team Batch D: tell the app the user is typing, so no turn starts by itself meanwhile. At most one bridge call per 2 s. */
let typedAt = 0;
ta.addEventListener("input", () => {
  draftLater();
  const now = Date.now();
  if (now - typedAt > 2000) {
    typedAt = now;
    call("composer_typing");
  }
});
ta.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault(); doSend();
  }
});
/* ---- v1.2.175 (owner): Up / Down recall previously SENT messages, like a shell. ------------
   Up only takes over when the caret is on the FIRST line (Down: the LAST line) with nothing
   selected, so moving through a multi-line draft still works; once a message has been recalled
   and left unedited, Up/Down keep stepping through history wherever the caret is. Down past the
   newest entry gives back the draft that was in the box. Kept in localStorage (best-effort) so it
   survives a page reload or restart; newest last, consecutive repeats once, at most SENT_MAX. */
const SENT_MAX = 100, SENT_KEY = "dp_sent_history";
let sentHist = (() => {
  try { const a = JSON.parse(localStorage.getItem(SENT_KEY) || "[]");
        return Array.isArray(a) ? a.filter((x) => typeof x === "string" && x.trim()).slice(-SENT_MAX) : []; }
  catch (e) { return []; }
})();
let sentIdx = -1, sentDraft = "", sentShown = null;
function rememberSent(v) {
  if (!v || !v.trim()) return;
  if (sentHist[sentHist.length - 1] !== v) sentHist.push(v);
  if (sentHist.length > SENT_MAX) sentHist = sentHist.slice(-SENT_MAX);
  try { localStorage.setItem(SENT_KEY, JSON.stringify(sentHist)); } catch (e) {}
  sentIdx = -1; sentShown = null;
}
function showSent(v) {
  ta.value = v; sentShown = v;
  const end = v.length; ta.setSelectionRange(end, end);
  autosize();
  ta.dispatchEvent(new Event("input"));      // the app's "user is typing" signal, as for keys
}
ta.addEventListener("keydown", (e) => {
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
  if (e.shiftKey || e.ctrlKey || e.altKey || e.metaKey || e.isComposing || !sentHist.length) return;
  const s = ta.selectionStart, en = ta.selectionEnd, v = ta.value;
  const browsing = sentIdx >= 0 && v === sentShown;
  if (!browsing) sentIdx = -1;
  if (e.key === "ArrowUp") {
    if (!browsing && (s !== en || v.slice(0, s).includes("\n"))) return;
    if (sentIdx === 0) { e.preventDefault(); return; }          // already at the oldest
    if (sentIdx < 0) { sentDraft = v; sentIdx = sentHist.length; }
    sentIdx -= 1;
    e.preventDefault();
    showSent(sentHist[sentIdx]);
  } else {
    if (sentIdx < 0) return;                                   // not browsing: a normal Down
    if (!browsing && (s !== en || v.slice(en).includes("\n"))) return;
    e.preventDefault();
    if (sentIdx >= sentHist.length - 1) { sentIdx = -1; showSent(sentDraft); sentShown = null; return; }
    sentIdx += 1;
    showSent(sentHist[sentIdx]);
  }
});
/* ---- C7: selection quotes -------------------------------------------------
   Ports Quecto's QuotePopover.svelte + lib/quote.ts. Three rules worth stating
   because each one is a deliberate restriction rather than an omission:

   1. The popover opens only when the selection STARTS AND ENDS inside the SAME
      [data-quote] element (holder() compares the two closest ancestors). Quecto
      does this so a drag across two replies, or across a reply and a tool drawer,
      cannot produce a quote that misrepresents what was said.
   2. Only assistant-authored blocks carry data-quote - the renderer's _QUOTABLE
      set. The user's own text, tool drawers and reasoning are excluded, so this
      can never quote your own message back at the model.
   3. Q is handled on the DOCUMENT, and ignored while focus is in a field. So the
      flow is select-then-Q; once you click into the composer the popover is gone
      (the selection was cleared) and the chip is what remains. The buttons are
      always clickable, so Q is a shortcut, never the only way in.

   Built in JS and appended to <body> rather than written into the markup: an
   ancestor with a transform/filter would silently become the containing block of
   a position:fixed element, and body is the one element guaranteed not to be. */

function quoteHolder() {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
  const r = sel.getRangeAt(0);
  const ea = r.startContainer.nodeType === 3 ? r.startContainer.parentElement : r.startContainer;
  const eb = r.endContainer.nodeType === 3 ? r.endContainer.parentElement : r.endContainer;
  const ha = ea && ea.closest("[data-quote]");
  const hb = eb && eb.closest("[data-quote]");
  if (!ha || ha !== hb || !tr.contains(ha)) return null;
  return ha;
}

function placeQPop() {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount) return hideQPop();
  const rect = sel.getRangeAt(0).getBoundingClientRect();
  if (!rect.width && !rect.height) return hideQPop();
  /* The selection has been scrolled out of view - by the transcript's own autoscroll while the
     model streams, or by the user scrolling away. Placing the popover at its rect would put it
     off-screen: present, clickable by accident, and invisible. There is nothing to anchor to, so
     hide it; re-selecting brings it back. */
  if (rect.bottom < 0 || rect.top > window.innerHeight) return hideQPop();
  const w = qpop.offsetWidth, h = qpop.offsetHeight;
  /* Anchor to the POINTER, not to the end of the selection.
     getBoundingClientRect() on a range is the UNION of every line box in it, so for a multi-line
     selection rect.right is the rightmost line - nowhere near the pointer. The old
     `x = rect.right - w` therefore tracked the mouse while you dragged (the rect was still one
     short line) and then jumped to the right margin the instant you released and the rect grew to
     the full paragraph. Owner report 2026-11-12.
     Stored as a DELTA from the selection rect rather than as a screen point, so scrolling still
     carries the popover along with the text it belongs to. */
  const near = qLastMouse
            && qLastMouse.x >= rect.left - 24 && qLastMouse.x <= rect.right + 24
            && qLastMouse.y >= rect.top - 24 && qLastMouse.y <= rect.bottom + 24;
  let x, y;
  /* The anchor is keyed to the pointer position that produced it. Reusing it blindly would freeze
     the popover where a drag BEGAN instead of following the caret to where it ends, so it is only
     honoured while the pointer has not moved - which is exactly the scroll case it exists for (the
     text moves, the pointer does not) and not the drag case. */
  const samePointer = qpopAnchor && qLastMouse
                   && qpopAnchor.mx === qLastMouse.x && qpopAnchor.my === qLastMouse.y;
  if (samePointer) {
    x = rect.left + qpopAnchor.dx;
    y = rect.top + qpopAnchor.dy;
  } else if (near) {
    x = qLastMouse.x - 12;              // under the caret, not out at the selection's end
    y = qLastMouse.y + 16;              // clear of the pointer and of the text line
  } else {
    /* Keyboard selection (shift-arrows) or a stale pointer: no trustworthy mouse position, so
       anchor to the selection itself. rect.bottom keeps it below the text as before. */
    x = rect.right - w;
    y = rect.bottom + 6;
  }
  x = Math.max(8, Math.min(x, window.innerWidth - w - 8));
  if (y + h > window.innerHeight - 8) y = Math.max(8, rect.top - h - 6);
  qpopAnchor = { dx: x - rect.left, dy: y - rect.top,
                 mx: qLastMouse ? qLastMouse.x : -1,
                 my: qLastMouse ? qLastMouse.y : -1 };
  qpop.style.left = x + "px";
  qpop.style.top = y + "px";
}

document.addEventListener("selectionchange", () => {
  if (!quoteHolder()) return hideQPop();
  qpop.classList.remove("hidden");   // must be visible before it can be measured
  placeQPop();
});
/* Reposition, do not hide, on scroll: the transcript scrolls while you read, and a
   popover that vanishes the instant the text moves is unusable. getBoundingClientRect
   is viewport-relative, which is exactly what position:fixed wants. */
/* Track the pointer while it is over the transcript, so the popover follows a drag instead of
   snapping only on release. mousemove + mouseup rather than mouseup alone: with only the release
   position, the whole drag would take the no-pointer fallback and then jump ~100px to the caret the
   instant you let go - the same class of jump the owner reported, in the opposite direction.
   Scoped to the transcript, not the document, so a click in the composer cannot move the anchor. */
tr.addEventListener("mousemove", (e) => { qLastMouse = { x: e.clientX, y: e.clientY }; });
tr.addEventListener("mouseup", (e) => { qLastMouse = { x: e.clientX, y: e.clientY }; });
tr.addEventListener("scroll", () => { if (!qpop.classList.contains("hidden")) placeQPop(); });
window.addEventListener("resize", () => { if (!qpop.classList.contains("hidden")) placeQPop(); });

function renderQuotes() {
  queueDraft();
  const box = $("qchips");
  box.innerHTML = "";
  box.classList.toggle("hidden", quotes.length === 0);
  quotes.forEach((q, i) => {
    const c = document.createElement("div");
    c.className = "qchip";
    c.innerHTML = '<span class="qt">Q</span><span class="qm"></span><span class="x">×</span>';
    c.querySelector(".qm").textContent = q.trim().slice(0, 400) + (q.length > 400 ? " …" : "");
    c.title = q;
    c.querySelector(".x").onclick = () => { quotes.splice(i, 1); renderQuotes(); };
    box.appendChild(c);
  });
}

function doQuote() {
  const sel = window.getSelection();
  const text = sel ? sel.toString() : "";
  if (!text.trim()) return;
  quotes.push(text.replace(/\s+$/, ""));
  renderQuotes();
  sel.removeAllRanges();
  hideQPop();
  ta.focus();
}

qBtn.onclick = doQuote;
qCopy.onclick = () => {
  const sel = window.getSelection();
  const text = sel ? sel.toString() : "";
  if (!text) return;
  const a = api();
  if (a) a.copy_text(text);   // the bridge, like the code-block copy button - not navigator
  qCopy.textContent = "copied";
  setTimeout(() => { qCopy.textContent = "copy"; }, 1200);
};

document.addEventListener("keydown", (e) => {
  if (qpop.classList.contains("hidden")) return;
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT"
            || t.isContentEditable)) return;   // never steal a keystroke from a field
  if (e.key === "q" || e.key === "Q") { e.preventDefault(); doQuote(); }
  else if (e.key === "Escape") { e.preventDefault(); const s = window.getSelection();
                                 if (s) s.removeAllRanges(); hideQPop(); }
}, true);

/* Port of quote.ts withQuotes(): each quote becomes its own blockquote, then the
   typed text. filter(Boolean) is what lets a quote be sent with no text at all. */
function withQuotes(qs, text) {
  const blocks = qs.map(q => q.split("\n").map(l => (l.trim() ? "> " + l : ">")).join("\n"));
  return [...blocks, text.trim()].filter(Boolean).join("\n\n");
}

/* ---- C10: edit + resend ------------------------------------------------
   Quecto puts a Resend button on the last user message and truncates on SUBMIT
   (engine.go Resend). Two choices carried over deliberately:

   1. Nothing is destroyed until Send. Opening the editor is read-only, so Escape
      or "Cancel" costs nothing. Truncating on open would mean a change of heart
      loses the reply and everything the model did with it.
   2. The discarded work is COUNTED AND NAMED before the user confirms - message
      count and tool-call count - because a reply that already wrote files leaves
      the disk mutated while the transcript claims the turn never happened. The
      confirm says so and points at the panel's Revert, which is the only undo.

   The banner reuses .qchip from C7 rather than adding CSS: an undefined custom
   property fails silently, and this needed no new visual vocabulary.

   pendingEdit is CLIENT state, so a chat switch must clear it: the index refers to
   the chat that was open when it was staged, and sending it into a different chat
   would rewind the wrong conversation. The backend cannot catch that (Api.send
   stages and sends inside one marshalled UI-thread transaction, so no switch can
   interleave), which is exactly why the client has to own it. */
function renderEditBar() {
  const box = $("editbar");
  box.innerHTML = "";
  if (!pendingEdit) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  const d = pendingEdit.discarded || {};
  const later = Math.max(0, (d.messages || 0) - 1);
  const bits = [];
  if (later) bits.push(later + " later message" + (later === 1 ? "" : "s"));
  if (d.tool_calls) bits.push(d.tool_calls + " tool call" + (d.tool_calls === 1 ? "" : "s"));
  const c = document.createElement("div");
  c.className = "qchip";
  c.innerHTML = '<span class="qt">\u21ba</span><span class="qm"></span><span class="x">\u00d7</span>';
  c.querySelector(".qm").textContent =
    "resending replaces your last message"
    + (bits.length ? " and discards " + bits.join(" and ") : "")
    + " \u2014 files already written are NOT undone";
  c.title = "\u00d7 sends this as a NEW message instead, keeping the reply below";
  c.querySelector(".x").onclick = () => { pendingEdit = null; renderEditBar(); renderAttachments(); };
  box.appendChild(c);
}

function editLast() {
  const owner = S.current;
  call("edit_last_message").then((r) => {
    if (owner !== S.current) return;
    if (!r || r.error) { toast((r && (r.note || r.error)) || "cannot edit"); return; }
    if (!r.ok) { toast(r.note || "nothing to edit yet"); return; }
    /* Native prompt(), matching rename/delete: the shell already routes those through
       the platform dialog, so a third modal implementation here would be a defect. */
    const txt = window.prompt("Resend this message", r.text);
    if (txt === null) return;                       // cancelled: nothing was destroyed
    if (!txt.trim() && !(r.attachments || []).length) { toast("an empty message is not sent"); return; }
    const d = r.discarded || {};
    const later = Math.max(0, (d.messages || 0) - 1);
    if (later) {
      const n = d.tool_calls ? (d.tool_calls + " tool call" + (d.tool_calls === 1 ? "" : "s")) : "";
      const warn = "Discard " + later + " later message" + (later === 1 ? "" : "s")
                 + (n ? " and " + n : "") + "?\n\n"
                 + "Any files those tools already wrote STAY written - the panel's Revert "
                 + "is the only way to undo them.";
      if (!window.confirm(warn)) return;
    }
    pendingEdit = { index: r.index, attachments: r.attachments || [], discarded: d };
    ta.value = txt;
    autosize();
    renderEditBar(); renderAttachments();
    ta.dispatchEvent(new Event("input"));
    ta.focus();
  });
}

$("edit").onclick = editLast;

/* Per-chat draft recovery. Save text and quotes, never a pending destructive rewind. */
let sessionClient='',sessionSeq=0,recoveryCards=[],sessionQueued=false;
/* While you type, wait for a short pause: each call to the app needs its window thread, which must
   not be kept busy by every letter. At most 2 s behind; leaving the window saves at once. */
let draftTimer=0,draftSince=0;
function draftLater(){
 const now=Date.now();
 draftSince=draftSince||now;
 clearTimeout(draftTimer);
 draftTimer=setTimeout(queueDraft,Math.min(400,Math.max(0,draftSince+2000-now)));
}
addEventListener("blur",()=>{if(draftSince)queueDraft()});
function queueDraft(){
 clearTimeout(draftTimer);draftSince=0;
 if(!sessionClient||detached||sessionQueued)return;
 sessionQueued=true;
 queueMicrotask(()=>{
  sessionQueued=false;
  const drafts=Object.create(null);
  function add(key,d){
   if(d&&(d.text||d.quotes?.length))drafts[key||'']={text:d.text||'',quotes:d.quotes||[],edit:null}
  }
  for(const [key,d] of chatDrafts)add(key,d);
  for(const [key,d] of pendingSends)add(key,d);
  add(S.current,readDraft());
  call('save_session',sessionClient,++sessionSeq,drafts)
 })
}
function resumeSession(r){
 if(!r?.client)return;
 recoveryCards=r.cards||[];
 for(const [id,d] of Object.entries(r.drafts||{})){
  if(!d||typeof d.text!=='string'||!Array.isArray(d.quotes))continue;
  const draft={text:d.text,quotes:d.quotes.filter(x=>typeof x==='string'),edit:null};
  if(id===(S.current||'')){
   if(!draftHasContent(readDraft()))putDraft(draft)
  }else chatDrafts.set(id||null,draft)
 }
 sessionClient=r.client;
 updateRecoveryBadge();
 if(r.error)toast('Session recovery: '+r.error);
 else if(recoveryCards.length)toast('Interrupted work is available in Recovery.')
}
function updateRecoveryBadge(){
 $('recoveryOpen').textContent='Recovery'+(recoveryCards.length?' ('+recoveryCards.length+')':'');
 $('recoveryOpen').classList.toggle('hasPending',!!recoveryCards.length)
}
/* What is settled in the meantime needs no reminder any more. */
function keepRecoveryCards(ids){
 const left=recoveryCards.filter(c=>!ids||ids.includes(c.id));
 if(left.length!==recoveryCards.length){recoveryCards=left;updateRecoveryBadge()}
}
const historyDialog=$('historyDialog'),historyBox=$('historyBox');
function historyPage(title){
 deskClose();$('historyHeading').textContent=title;historyBox.replaceChildren();historyBox.scrollTop=0;
 if(!historyDialog.open)historyDialog.showModal()
}
$('historyClose').onclick=()=>historyDialog.close();
historyDialog.addEventListener('keydown',e=>e.stopPropagation());
/* What happened to the stored chats while DeskPilot was not running. Stays until it is closed. */
function historyNotes(notes){
 if(!notes?.length)return;
 historyPage('Good to know');
 for(const text of notes){const p=document.createElement('p');p.textContent=text;historyBox.append(p)}
}
function historyButton(text,fn){
 const b=document.createElement('button');b.textContent=text;b.onclick=fn;return b
}
$('branchOpen').onclick=async()=>{
 const cid=S.current;
 if(!cid||S.busy){toast('Select an idle conversation first.');return}
 const result=await call('branch_history',cid);
 if(!result?.rows||cid!==S.current)return;
 historyPage('Branch conversation');
 historyBox.innerHTML='<p>Choose a reply to continue after it, or a prompt to edit and resend in a new conversation. Branches share project files. Save a snapshot first if you need to roll back code.</p>'+
  '<label>New conversation name<input id="branchTitle" maxlength="120" placeholder="Branch of this conversation"></label><input type="search" id="branchFind" placeholder="Find a message" aria-label="Find a message"><div id="branchRows"></div>';
 if(result.origin){
  historyBox.prepend(historyButton('Open parent · '+result.origin.title,async()=>{
   const r=await call('select_chat',result.origin.id);
   if(r?.current===result.origin.id)historyDialog.close()
  }))
 }
 function render(){
  const needle=$('branchFind').value.toLowerCase(),rows=$('branchRows');rows.replaceChildren();
  const choices=result.rows.filter(x=>x.text.toLowerCase().includes(needle)).reverse();
  if(!choices.length)rows.textContent='No matching messages.';
  for(const item of choices){
   const block=document.createElement('article');block.className='version';
   block.innerHTML='<div class="grow"><small>'+(item.role==='user'?'You':'Assistant')+' · Message '+(item.index+1)+'</small><div>'+pEsc(item.text)+'</div></div>';
   const b=historyButton(item.role==='user'?'Edit in branch':'Branch here',async()=>{
    rows.inert=true;
    const r=await call('branch_chat',{cid,index:item.index,revision:result.revision,title:$('branchTitle').value});
    rows.inert=false;
    if(r?.branch_result){
     const d=r.branch_result;
     if(d.draft){
      const draft={text:d.draft,quotes:[],edit:null};
      if(S.current===d.id)putDraft(draft);else chatDrafts.set(d.id,draft)
     }
     queueDraft();historyDialog.close();ta.focus();toast('New branch created. Original conversation preserved.')
    }else $('historyHeading').textContent=r?.error||'Could not branch.'
   });
   block.append(b);rows.append(block)
  }
 }
 $('branchFind').oninput=render;render()
};
$('recoveryOpen').onclick=()=>{
 historyPage('Session recovery');
 historyBox.innerHTML='<p>Drafts reopen with their chat. Interrupted commands and AI turns stay paused. Review the details before resuming work.</p><h3>Interrupted work and pending reviews</h3>';
 const chatName=id=>S.chats.find(x=>x.id===id)?.title||'Conversation';
 async function open(id,extra=''){
  if(id!==S.current){
   const r=await call('select_chat',id);
   if(r?.current!==id){$('historyHeading').textContent='Conversation unavailable';return}
  }
  if(extra){
   const d=readDraft();d.text+=(d.text?'\n\n':'')+extra;putDraft(d)
  }
  historyDialog.close();ta.focus()
 }
 if(!recoveryCards.length)historyBox.insertAdjacentHTML('beforeend','<small>No pending work from the previous session.</small>');
 for(const card of recoveryCards){
  const el=document.createElement('article');el.className='recoveryItem';
  el.innerHTML='<b>'+pEsc(card.title)+'</b><small>'+pEsc(chatName(card.cid))+' · '+new Date(card.created*1000).toLocaleString()+'</small><pre>'+pEsc(card.detail)+'</pre><div class="hrow"></div>';
  el.querySelector('.hrow').append(historyButton('Open chat',()=>open(card.cid)),
    historyButton('Add to draft',()=>open(card.cid,'Continue after checking the current project state. '+card.title+':\n'+card.detail)),
    historyButton('Dismiss',async()=>{
     const r=await call('dismiss_session',card.id);
     if(r?.ok){recoveryCards=recoveryCards.filter(x=>x.id!==card.id);updateRecoveryBadge();$('recoveryOpen').click()}
    }));
  historyBox.append(el)
 }
 historyBox.insertAdjacentHTML('beforeend','<h3>Unsent drafts</h3>');
 const drafts=new Map(chatDrafts);drafts.set(S.current,readDraft());
 let count=0;
 for(const [id,d] of drafts){
  if(!draftHasContent(d))continue;
  const b=historyButton('',()=>open(id));
  b.className='entry';b.innerHTML='<b>'+pEsc(chatName(id))+'</b><small>'+pEsc(d.text.slice(0,175)||'Quoted text')+'</small>';
  historyBox.append(b);count++
 }
 if(!count)historyBox.insertAdjacentHTML('beforeend','<small>No unsent messages.</small>')
};

function readDraft() {
  return {text: ta.value, quotes: quotes.slice(), edit: pendingEdit};
}
function draftHasContent(d) {
  return d && (d.text || d.quotes.length || d.edit);
}
const pendingSends = new Map();
function showPendingSend() {
  const el = $("sendingDraft"), d = pendingSends.get(S.current);
  el.hidden = !d;
  el.textContent = d ? "Sending… " + (d.text || d.quotes.join(" ") || "Attachment").slice(0,240) : "";
}
function putDraft(d) {
  showPendingSend();
  ta.value = d ? d.text : "";
  quotes.length = 0;
  if (d) quotes.push(...d.quotes);
  pendingEdit = d ? d.edit : null;
  renderQuotes(); renderEditBar(); renderAttachments(); autosize();
  $("recoverDraft").classList.toggle("hidden", !failedDrafts.has(S.current));
  ta.dispatchEvent(new Event("input"));
}
/* A dictated phrase, for the end of the draft of the chat where dictation was started. The app sends it again until this returns true. */
let lastDictated = 0;
function dictated({cid, text, n}) {
  if (!sessionClient) return false;       // the saved drafts are not back yet, and they would replace it
  if (n === lastDictated) return true;
  lastDictated = n;
  const join = old => (old && !/\s$/.test(old) ? " " : "") + text;
  if (cid && cid !== S.current) {
    const draft = chatDrafts.get(cid) || {text: "", quotes: [], edit: null};
    draft.text += join(draft.text);
    chatDrafts.set(cid, draft);
    queueDraft();
  } else {
    const end = ta.value.length, follow = ta.selectionStart === end;
    ta.setRangeText(join(ta.value), end, end, follow ? "end" : "preserve");
    ta.dispatchEvent(new Event("input"));
    if (follow) ta.scrollTop = ta.scrollHeight;
  }
  return true;
}
$("recoverDraft").onclick = () => {
  const queue = failedDrafts.get(S.current);
  if (!queue || !queue.length) return;
  const saved = queue.shift(), current = readDraft();
  if (draftHasContent(current)) queue.push(current);
  if (!queue.length) failedDrafts.delete(S.current);
  putDraft(saved); ta.focus();
};

function doSend() {
  const owner = S.current, draft = readDraft(), rep = draft.edit;
  const msg = withQuotes(draft.quotes, draft.text);
  if (!msg.trim() && !(S.attachments || []).length && !(rep && rep.attachments.length)) return;
  if (sendingChats.has(owner)) { toast("Waiting for the previous send"); return; }
  sendingChats.add(owner);
  pendingSends.set(owner,draft);
  putDraft(null); stick = true;
  // Keep a structured copy until the bridge explicitly acknowledges delivery.
  // A late response must never replace a newer draft or move it to a different chat.
  call("send", msg, rep ? rep.index : null, rep ? rep.attachments : null, owner || "").then(r => {
    sendingChats.delete(owner);
    pendingSends.delete(owner);
    showPendingSend();
    queueDraft();
    if (r && r.sent === true) { rememberSent(draft.text); return; }
    const here = S.current === owner;
    const newer = here ? readDraft() : chatDrafts.get(owner);
    if (draftHasContent(newer)) {
      const queue = failedDrafts.get(owner) || [];
      queue.push(draft);
      failedDrafts.set(owner, queue);
      if (here) $("recoverDraft").classList.remove("hidden");
    } else if (here) {
      putDraft(draft); ta.focus();
    } else chatDrafts.set(owner, draft);
    if (!r || r.sent !== false) toast("Delivery unconfirmed. Check the chat before retrying.");
  });
}
$("send").onclick = doSend;
async function stopCurrentTurn(){
  const b=$("stop");
  b.textContent="Stopping...";
  const answer=await call("stop");
  if(!answer?.stopping || !S.busy)b.textContent="Stop";
}
$("stop").onclick = stopCurrentTurn;
$("stopAll").onclick = async () => {
  const b=$("stopAll");
  b.disabled=true;
  try {
    const r=await call("stop_all",S.current);
    toast(r?.stopping ? "Stopping all work in this chat" : "Could not stop work. Check the selected chat.");
  } finally { b.disabled=false; }
};
{
  const panel = $("sidebarTools");
  try {panel.open = localStorage.getItem("sidebarToolsOpen") === "1";} catch {}
  panel.ontoggle = () => {try {localStorage.setItem("sidebarToolsOpen",panel.open?"1":"0");} catch {}};
  const badges = ["flowBadge","pdBadge","pdQueue","recoveryOpen"].map(id=>$(id));
  function updateToolCounts(){
    const [flow,unread,queue,recovery] = badges.map(el=>el.textContent.trim());
    $("toolCounts").textContent = [flow && "Flows "+flow, unread && "Tasks "+unread, queue,
      recovery.includes("(") && recovery].filter(Boolean).join(" · ");
  }
  const observer = new MutationObserver(updateToolCounts);
  badges.forEach(el=>observer.observe(el,{childList:true,subtree:true,characterData:true}));
  updateToolCounts();
}
$("new").onclick = () => createVisibleChat();
$("selDel").onclick = () => {
  const ids = [...selSet];
  if (!ids.length) return;
  selSet.clear();
  deleteWithUndo(ids, "Deleted " + ids.length + (ids.length === 1 ? " chat" : " chats"));
};
  $("selUp").onclick = () => call("move_chats", [...selSet], -1);
  $("selDown").onclick = () => call("move_chats", [...selSet], 1);

  /* ---- drag to reorder (ports _chat_list_press/_drag/_release) --------------
     Moving DOM nodes only: a bridge round trip per mousemove would block the
     pywebview worker on the UI thread, and at 60 Hz that is 60 blocking calls for
     one gesture. The order is read back off the DOM once, on release. */
  let drag = null;
  // mouseup is followed by a `click` on the nearest common ancestor of the down/up targets -
  // after a reorder that is the LIST, so without this the gesture would also select whatever
  // chat ended up under the pointer. Swallow exactly ONE click then disarm: a time window
  // (250 ms) swallowed real clicks made shortly after releasing, which test B caught twice.
  let swallowNextClick = false;
  function eatOneClick(e) {
    if (!swallowNextClick) return;
    swallowNextClick = false;
    $("chats").removeEventListener("click", eatOneClick, true);
    if (e) { e.stopPropagation(); e.preventDefault(); }   // target may BE the row (drop in place)
  }

  $("chats").addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    eatOneClick();          // never carry a stale guard into a new press
    if (e.shiftKey || e.ctrlKey || e.metaKey) {
      if (e.target.closest(".chatrow")) e.preventDefault();
      return;
    }
    const head = e.target.closest(".cgroup");
    if (head && head.dataset.group) {                    // a project with all its chats. "No project" stays last
      drag = { group: head.dataset.group, el: head, y0: e.clientY, active: false };
      e.preventDefault();
      return;
    }
    const row = e.target.closest(".chatrow");
    if (!row || !$("chats").contains(row)) return;
    if (e.target.closest(".chat-acts")) return;          // ✎ / ✕ stay clickable
    drag = { id: row.dataset.id, el: row, y0: e.clientY, active: false };
    e.preventDefault();                                  // no text selection while dragging
  });

  window.addEventListener("mousemove", (e) => {
    if (!drag) return;
    if (!(e.buttons & 1)) { endDrag(false); return; }    // let go where the page could not see it
    edgeY = e.clientY;                                 // the rAF loop reads this, not e
    if (!drag.active) {
      if (Math.abs(e.clientY - drag.y0) < 6) return;     // still a plain click (Tk: same 6px)
      drag.el = [...$("chats").querySelectorAll(drag.group ? ".cgroup" : ".chatrow")]
        .find((r) => drag.group ? r.dataset.group === drag.group : r.dataset.id === drag.id);
      if (!drag.el) { drag = null; return; }             // the list was drawn again since the press, and the chat is gone
      drag.active = true;
      drag.el.classList.add("dragging");
      $("chats").classList.add("dragging");
      edgeY = e.clientY;
      if (!edgeRaf) edgeRaf = requestAnimationFrame(edgeScrollStep);   // runs while it rests
    }
    // Placement only. The scroll loop is armed once at drag start - calling
    // edgeScrollStep() from here too would schedule a second rAF chain per mousemove and
    // they would all keep running, each re-arming itself.
    placeAt(e.clientY);
  });

  /* Drop position for a given pointer Y. One function, called from mousemove AND from the
     scroll loop: after the list scrolls, rows have moved under a stationary pointer, so the
     insertion point must be recomputed or the row lands where the pointer used to be. */
  function placeAt(clientY) {
    const box = $("chats");
    if (drag.group) { placeGroupAt(box, clientY); return; }
    /* When grouped, only rows in the dragged row's own group are drop candidates. Not a
       safety measure - grouping is a view over chat["project"] and reordering cannot change
       which project memory is injected - but a row dropped into another section would be
       moved back by the next render, which reads as the app ignoring you. */
    const pinned = (r) => pref.pins.includes(r.dataset.id);          // pinned chats stay at the top, among themselves
    const same = (r) => (!S.chats_grouped || r.dataset.group === drag.el.dataset.group) && pinned(r) === pinned(drag.el);
    const cand = [...box.querySelectorAll(".chatrow:not(.dragging)")].filter(same);
    const after = cand.find((r) => {
      const b = r.getBoundingClientRect();
      return clientY < b.top + b.height / 2;
    });
    if (after) { box.insertBefore(drag.el, after); drag.by = [after.dataset.id, false]; return; }
    const last = cand[cand.length - 1];
    if (last) { box.insertBefore(drag.el, last.nextSibling); drag.by = [last.dataset.id, true]; return; }
    /* No same-group candidate at all: the dragged row is alone in its group. Leave it where
       it is rather than appending it under another project's header, which the next render
       would undo. */
  }

  /* A group is its heading and the rows under it. It goes before the first other group whose middle is below the pointer. */
  function placeGroupAt(box, clientY) {
    const part = (k) => [...box.children].filter((x) => x.dataset.group === k);
    const others = [...box.querySelectorAll(".cgroup")].map((h) => h.dataset.group).filter((k) => k && k !== drag.group);
    if (!others.length) return;
    const next = others.find((k) => {
      const all = part(k), top = all[0].getBoundingClientRect().top, end = all[all.length - 1].getBoundingClientRect().bottom;
      return clientY < (top + end) / 2;
    });
    const mine = part(drag.group), last = part(others[others.length - 1]);
    const before = next === undefined ? last[last.length - 1].nextSibling : part(next)[0];
    if (mine[mine.length - 1].nextSibling !== before && !mine.includes(before)) for (const x of mine) box.insertBefore(x, before);
    drag.by = next === undefined ? [others[others.length - 1], true] : [next, false];
  }

  /* Edge auto-scroll. #chats IS the scroller (.chatlist{flex:1; overflow-y:auto}) - an
     earlier revision used box.parentElement, i.e. .sidebar, which has no overflow, so it
     silently never scrolled. Driven by rAF rather than mousemove so holding the pointer at
     an edge keeps going; speed scales with depth into the zone for fine control right at
     the boundary. Deliberately gentle: Tk's Listbox version was pathologically fast and
     made precise placement near the ends impossible. */
  const EDGE = 28, MAX_STEP = 14;
  let edgeY = null, edgeRaf = 0;

  function edgeScrollStep() {
    if (!drag || !drag.active) { edgeRaf = 0; return; }   // single self-perpetuating chain
    const lb = $("chats");
    if (lb.scrollHeight > lb.clientHeight + 1 && edgeY !== null) {
      const b = lb.getBoundingClientRect();
      let d = 0;
      if (edgeY < b.top + EDGE) d = -Math.min(1, (b.top + EDGE - edgeY) / EDGE);
      else if (edgeY > b.bottom - EDGE) d = Math.min(1, (edgeY - (b.bottom - EDGE)) / EDGE);
      if (d) {
        const before = lb.scrollTop;
        lb.scrollTop += Math.round(d * MAX_STEP);
        if (lb.scrollTop !== before) placeAt(edgeY);     // rows moved: re-place under pointer
      }
    }
    edgeRaf = requestAnimationFrame(edgeScrollStep);
  }

  window.addEventListener("mouseup", () => endDrag(true));
  window.addEventListener("blur", () => endDrag(false));

  function endDrag(released) {
    if (!drag) return;
    const wasDrag = drag.active;
    edgeY = null;
    if (edgeRaf) { cancelAnimationFrame(edgeRaf); edgeRaf = 0; }
    if (wasDrag) {
      if (released) {                                    // a click follows the release
        swallowNextClick = true;
        $("chats").addEventListener("click", eatOneClick, {capture: true});
      }
      $("chats")._sig = "";                              // the rows were moved by hand
      drag.el.classList.remove("dragging");
      $("chats").classList.remove("dragging");
      if (drag.by) (drag.group ? call("place_group", drag.group, ...drag.by) : call("place_chat", drag.id, ...drag.by)).then(renderChats);   // saved once
      else renderChats();
    }
    drag = null;
  }
$("settings").onclick = () => call("open_settings");
$("search").oninput = (e) => call("search", e.target.value);
$("search").onkeydown = (e) => {
  if (e.key === "Enter") { e.preventDefault(); call("search_commit"); }
};
$("thinking").onchange = (e) => call("set_thinking", e.target.value);
$("temp").onchange = (e) => call("set_temperature", e.target.value);
$("studioMode").onchange = e => call("set_studio_mode", e.target.value);
$("planBox").onchange = () => call("toggle_plan");
$("promptBox").onchange = () => call("toggle_prompt");
$("toolsOffBox").onchange = (e) => call("toggle_tools_off", e.target.checked);
$("reviewsOffBox").onchange = (e) => call("toggle_reviews_off", e.target.checked);
$("toolsOnBtn").onclick = () => call("toggle_tools_off", false);
$("toast").onclick = () => $("toast").classList.remove("show");
$("attach").onclick = () => call("attach", S.current || "");
$("tts").onclick = () => call("tts");
$("mic").onclick = () => call("mic");

document.addEventListener("keydown", (e) => {
  if(detached)return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
    e.preventDefault(); createVisibleChat();
  }
  /* v1.2.161: Ctrl+K jumps to the chat filter; Ctrl+Z inside the Undo window undoes a delete. */
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault(); const s = $("search"); s.focus(); s.select();
  }
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && pendingDel
           && !(e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA"))) {
    e.preventDefault(); undoDelete();
  }
});
/* v1.2.161: Esc stops a running turn. Registered last and in the bubble phase, and it skips any
   Escape another handler already used (dialog, lightbox, artifact, quote popover all
   preventDefault), so it only fires when nothing else on screen wanted the key. */
document.addEventListener("keydown", (e) => {
  if(detached||$("codeDiff").open||$("historyDialog").open||$("hub").open)return;
  if (e.key !== "Escape" || e.defaultPrevented || !S.busy) return;
  if (!$("modal").classList.contains("hidden")) return;
  /* v1.2.165: Esc that closes the right-click menu is not a Stop. */
  const cm = document.getElementById("ctxm");
  if (cm && !cm.classList.contains("hidden")) return;
  e.preventDefault(); stopCurrentTurn();
});

/* v1.2.161: drop files on the composer, or paste an image/file into it, to attach. The page
   has no path for either, so the bytes go over as base64 (Api.attach_data). Text pastes are
   untouched: only a clipboard that carries FILES is taken over. */
const ATTACH_MAX = 25 * 1024 * 1024;
function attachFiles(files) {
  const owner = S.current || "";
  [...files].forEach((f) => {
    if (f.size > ATTACH_MAX) { toast(f.name + " is over 25 MB - use the paperclip"); return; }
    const rd = new FileReader();
    rd.onload = () => {
      const s = String(rd.result || ""), b64 = s.slice(s.indexOf(",") + 1);
      const ext = (f.type.split("/")[1] || "png").replace("jpeg", "jpg");
      call("attach_data", f.name || ("pasted." + ext), b64, owner).then((r) => {
        if (r && r.ok === false) toast(r.error || "could not attach " + f.name);
      });
    };
    rd.readAsDataURL(f);
  });
}
(function dropAndPaste() {
  const zone = $("text").closest(".composer") || $("text").parentElement;
  const hasFiles = (e) => [...((e.dataTransfer && e.dataTransfer.types) || [])].includes("Files");
  /* Without a document-level dragover/drop handler a file dropped anywhere else NAVIGATES the
     window to it, replacing the whole app with a file viewer. */
  document.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  document.addEventListener("drop", (e) => { if (hasFiles(e)) e.preventDefault(); });
  zone.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault(); e.dataTransfer.dropEffect = "copy"; zone.classList.add("drop-on");
  });
  zone.addEventListener("dragleave", (e) => {
    if (!zone.contains(e.relatedTarget)) zone.classList.remove("drop-on");
  });
  zone.addEventListener("drop", (e) => {
    zone.classList.remove("drop-on");
    if (!hasFiles(e)) return;
    e.preventDefault(); e.stopPropagation();
    attachFiles(e.dataTransfer.files);
  });
  $("text").addEventListener("paste", (e) => {
    const files = (e.clipboardData && e.clipboardData.files) || [];
    if (!files.length) return;
    e.preventDefault();
    attachFiles(files);
  });
})();

function delChat(c) {
  /* The row ✕ used to delete exactly one chat no matter how many were shift-selected, which
     is what "multi-select doesn't work" looked like. Tk has no per-row delete at all - its
     Delete acts on the Listbox selection - so a ✕ on a row that IS part of a selection now
     deletes the whole selection. A ✕ on an unselected row still means just that row. */
  const ids = (selSet.size > 1 && selSet.has(c.id)) ? [...selSet] : [c.id];
  const many = ids.length > 1;
  const what = many ? ids.length + " chats" : '"' + (c.title || "New chat") + '"';
  selSet.clear();
  deleteWithUndo(ids, "Deleted " + what);
}

/* v1.2.161: Undo instead of a confirm() prompt. The delete is HELD for UNDO_MS: the rows
   disappear at once, a bar offers Undo, and only when the window closes does the page ask the
   app to delete - so Undo needs no trash on disk (deleting also reclaims the chat's images and
   checkpoints, which could not be brought back). Starting another delete, or closing the app,
   commits the one waiting; closing before the call goes out just keeps the chats. */
const UNDO_MS = 7000;
var pendingDel = null;          // {ids, timer} (var: chatRow reads it before this line runs)
function deleteWithUndo(ids, label) {
  flushPendingDeletes();
  pendingDel = {ids: ids.slice(), timer: setTimeout(flushPendingDeletes, UNDO_MS)};
  renderChats();
  showUndo(label);
}
function flushPendingDeletes() {
  const p = pendingDel;
  if (!p) return;
  pendingDel = null;
  clearTimeout(p.timer);
  hideUndo();
  if (p.ids.length > 1) call("delete_chats", p.ids);
  else call("delete_chat", p.ids[0]);
}
function undoDelete() {
  const p = pendingDel;
  if (!p) return;
  pendingDel = null;
  clearTimeout(p.timer);
  hideUndo();
  renderChats();
}
function showUndo(label) {
  let bar = $("undoBar");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "undoBar";
    bar.innerHTML = '<span class="u-msg"></span><button class="u-btn">Undo</button>';
    bar.querySelector(".u-btn").onclick = undoDelete;
    document.body.appendChild(bar);
  }
  bar.querySelector(".u-msg").textContent = label;
  bar.classList.add("show");
}
function hideUndo() { const b = $("undoBar"); if (b) b.classList.remove("show"); }
window.addEventListener("beforeunload", flushPendingDeletes);

/* ---- composer resize grip ------------------------------------------------ */
(function grip() {
  const g = $("grip");
  let startY = 0, startH = 0;
  /* Pointer capture, same reason as the sidebar sash: releasing outside the window never
     delivers a window-level mouseup, which left body.style.userSelect = "none" stuck (no text
     selectable anywhere in the app) and leaked both listeners. A captured pointer gets its
     up/cancel wherever the pointer is. */
  g.addEventListener("pointerdown", (e) => {
    startY = e.clientY; startH = ta.clientHeight;
    composerDragging = true;
    document.body.style.userSelect = "none";
    try { g.setPointerCapture(e.pointerId); } catch (err) {}
    const move = (ev) => {
      const h = Math.max(minTextHeight(), Math.min(600, startH - (ev.clientY - startY)));
      /* Raise the cap as the drag grows, or the box stops following the pointer at 220px. */
      document.documentElement.style.setProperty("--text-max", Math.max(220, h) + "px");
      ta.style.height = h + "px";
    };
    const up = (ev) => {
      g.removeEventListener("pointermove", move);
      g.removeEventListener("pointerup", up);
      g.removeEventListener("pointercancel", up);
      try { g.releasePointerCapture(ev.pointerId); } catch (err) {}
      document.body.style.userSelect = "";
      composerDragging = false;
      const h = Math.round(ta.clientHeight);
      /* Persist ONLY on a real drag. pointerup fires after a click on the grip with no movement at
         all, which used to store the then-current height as a permanent pin - the owner's stored
         34px is exactly the old one-line floor, so a stray click on the handle silently froze the
         box and later CSS changes could not shrink it. startH is the height at pointerdown. */
      if (h === Math.round(startH)) { applyTextMax(); return; }
      /* Same trap the sash documented: set_composer_height returns {ok} only, so call() leaves
         S.composer_height stale and the next chrome push would re-apply the old floor and undo
         the drag. Update S first, then persist. appliedComposerH is stamped too, or renderChrome
         sees a "change" and re-runs autosize over the height we just set. */
      S.composer_height = h;
      appliedComposerH = h;
      applyTextMax();
      call("set_composer_height", h);
    };
    g.addEventListener("pointermove", move);
    g.addEventListener("pointerup", up);
    g.addEventListener("pointercancel", up);
    e.preventDefault();
  });
  /* Double-click the grip to go back to autosize (one line, grows as you type). Without this
     there is no way to un-pin: the floor is a number, and dragging to the minimum still leaves a
     fixed height rather than restoring the autosize behaviour. */
  g.addEventListener("dblclick", (e) => {
    e.preventDefault();
    S.composer_height = 0;
    appliedComposerH = 0;
    applyTextMax();
    autosize();
    call("set_composer_height", 0);
    toast("Chat box: autosize");
  });
})();

initGrouping();
initPanel();
bindDesk();
