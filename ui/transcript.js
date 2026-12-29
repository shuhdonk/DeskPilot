/* ---- sidebar width (ports the Tk Panedwindow sash) -------------------------
   The drag writes a CSS variable only; the width is read off the element once, on
   mouseup, and persisted through one bridge call. MIN matches Tk's pane minsize for
   the sidebar (170); the half-viewport cap keeps the transcript usable on a narrow
   window, which Tk's minsize alone does not guard. */
(function sideSash() {
  const sash = $("sash"), side = document.querySelector(".sidebar");
  // MAX must not be tighter than what the Tk build writes (it saves winfo_width()
  // uncapped; the live profile holds 800). The half-viewport cap below is the limit that
  // actually matters on screen, so this one only stops a runaway value.
  const MIN = 170, MAX = 900;
  let pending = 0;                            // width awaiting its one save

  /* Pointer capture, not mouseup-on-window. Releasing the button OUTSIDE the window - over
     the taskbar, another monitor, past the frame - is exactly what a drag toward the
     transcript does, and then the browser never delivers mouseup: the width looked right for
     the session but was never saved, and sideDragging stayed true so the saved value was
     never re-applied either. A captured pointer routes move/up/cancel to this element
     wherever the pointer is. */
  function flush() {
    if (!pending) return;
    const w = pending;
    pending = 0;
    /* set_sidebar_width returns {ok} only - no state - so call() leaves S.sidebar_width at the
       OLD value. renderChrome re-applies S.sidebar_width whenever it differs from the live CSS
       variable, so the next 20 Hz chrome push (a keystroke, a status change, anything) would
       snap the pane straight back to the old width. Update S locally to match what we just
       dragged to and saved; the app has the same number on disk. */
    S.sidebar_width = w;
    call("set_sidebar_width", w);             // one round trip per gesture, not per pixel
  }

  sash.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();                       // no text selection while dragging
    sideDragging = true;
    pending = 0;
    sash.classList.add("active");
    document.body.style.userSelect = "none";
    try { sash.setPointerCapture(e.pointerId); } catch (err) { /* older engines */ }

    const move = (ev) => {
      const cap = Math.min(MAX, Math.round(window.innerWidth * 0.5));
      const w = Math.max(MIN, Math.min(cap, ev.clientX));
      document.documentElement.style.setProperty("--side-w", w + "px");
      /* Track the live width here, not only on release. The pagehide/visibilitychange flush is
         the safety net for a gesture that never gets an up - if `pending` were only set in
         end(), that net would have nothing to save and the case it exists for would still be
         lost. (Caught by _verify_sash.py: disk stayed at the previous value after a mid-drag
         pagehide.) */
      pending = w;
    };
    const end = (ev) => {
      sash.removeEventListener("pointermove", move);
      sash.removeEventListener("pointerup", end);
      sash.removeEventListener("pointercancel", end);
      try { sash.releasePointerCapture(ev.pointerId); } catch (err) {}
      sash.classList.remove("active");
      document.body.style.userSelect = "";
      pending = Math.round(side.getBoundingClientRect().width);
      sideDragging = false;
      flush();
    };
    sash.addEventListener("pointermove", move);
    sash.addEventListener("pointerup", end);
    sash.addEventListener("pointercancel", end);
  });

  /* Last line of defence: if the gesture somehow ends without an up (window closed mid-drag,
     capture lost), persist before the page goes away rather than losing it silently. */
  window.addEventListener("pagehide", flush);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush();
  });
})();

/* ---- transcript ---------------------------------------------------------- */
const tr = $("transcript");
tr.addEventListener("scroll", () => {
  stick = (tr.scrollHeight - tr.scrollTop - tr.clientHeight) < 60;
});

/* Chat links. DELEGATED on the container rather than wired per element like the
   data-hook block in decorate(), because the failure mode of a missed wire here is
   not "a link does nothing" - an <a href> whose click is not prevented makes
   WebView2 NAVIGATE the whole window away from the transcript, losing the view of a
   run in progress. A listener on a node that exists at boot cannot miss a link that
   arrives in a later paint.
   Selector is a[data-link], NOT [data-link]: the renderer puts data-link="1" on
   <img> thumbnails too (pinned by the C15 zoom test), and those already have their
   own lightbox handler - matching them here would steal the click. */
tr.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (!a) return;
  /* Always prevent, even when the scheme turns out to be one we will not open: the
     href is already in the DOM, so letting the default run is the one outcome that
     cannot be allowed. The guard is re-checked here rather than trusted from the
     renderer - defence in depth, since this is the call that reaches the OS. */
  e.preventDefault();
  const href = a.getAttribute("href") || "";
  if (!/^https?:\/\//i.test(href)) { toast("refused: only http(s) links open"); return; }
  const s = window.getSelection();
  if (s && !s.isCollapsed && s.containsNode(a, true)) return;   // a drag to select text, not a click
  call("open_url", href);
});
/* The middle button does the same; left alone, it would load the page inside DeskPilot. */
tr.addEventListener("auxclick", (e) => {
  const a = e.button === 1 && e.target.closest("a[data-link]");
  if (a) { e.preventDefault(); a.click(); }
});
/* v1.2.157: while a reply streams the chat is redrawn about 20 times a second, and a link replaced
   between press and release gets no click. Hold the redraw while one is pressed. */
var linkDown = false;
tr.addEventListener("pointerdown", (e) => { linkDown = !!e.target.closest("a[data-link]"); });
["pointerup", "pointercancel", "blur"].forEach((n) => window.addEventListener(n, () => {
  if (linkDown) setTimeout(() => { linkDown = false; document.dispatchEvent(new Event("selectionchange")); }, 0);
}));

/* C7: declared HERE, above setTranscript(), which hides it. Function declarations hoist but
   `const` does not - a top-level setTranscript() call placed before this line would throw a
   ReferenceError inside the TDZ. Every current caller is async so it happened to work, which is
   precisely the kind of ordering accident that breaks silently later. */
const quotes = [];
const qpop = document.createElement("div");
qpop.className = "qpop hidden";
qpop.innerHTML = '<button class="qq" type="button">quote<kbd>Q</kbd></button>'
               + '<button class="qc" type="button">copy</button>';
document.body.appendChild(qpop);
const qBtn = qpop.querySelector(".qq"), qCopy = qpop.querySelector(".qc");
/* mousedown, not click: the default action of mousedown collapses the selection,
   which would empty the very text the button is about to read. */
qpop.addEventListener("mousedown", (e) => e.preventDefault());

/* Where the popover sits, relative to the selection rect, and where the pointer last was.
   selectionchange carries no coordinates, so the last mouse position inside the transcript is the
   only record of where the user actually was. */
var qpopAnchor = null;
var qLastMouse = null;

function hideQPop() {
  qpop.classList.add("hidden");
  /* Drop the anchor with the popover: the next selection must re-anchor to the next pointer
     position, or every later popover lands where the first one happened to go. */
  qpopAnchor = null;
}

/* The transcript HTML we last rendered. Compared against the INCOMING html, never against
   tr.innerHTML: decorate() below mutates the DOM after assignment (copy buttons, drawer hooks),
   so the live innerHTML is never equal to the next freshly-rendered string. The old guard
   `if (tr.innerHTML === html) return` therefore NEVER fired, and the entire transcript was
   rebuilt on every chrome push (~20 Hz). Replacing innerHTML detaches the node a drag-selection
   is anchored to, and Chromium then extends the selection to the top of the container - the
   owner's report: "clicking and trying to drag and highlight text/lines of text and it then
   selects everything above it in the chat window". Proven by node identity: push identical HTML
   twice and the marked node is gone the second time. */
var trHtml = null;
var trOwner = null;

/* ── hold the repaint while the reader has text selected ─────────────────
   The guard below only skips pushes whose HTML is IDENTICAL. While a reply STREAMS
   the HTML genuinely changes, so the DOM is still replaced ~20x/s and a drag started
   mid-stream loses its anchor node - Chromium then extends the selection to the top
   of the container, which is the owner's original complaint. Diffing the DOM instead
   would need a stable address for a Range inside a tree that just changed, and an
   off-by-one there is worse than no fix.

   So: while a non-collapsed selection sits inside the transcript, hold the incoming
   HTML and paint nothing. A user who is selecting is READING, not watching the
   stream, and the push after they release shows everything - intermediate frames are
   never needed, so only the latest is kept.

   Freezing only between mousedown and mouseup would NOT work: replacing innerHTML
   destroys an established selection too, not just an in-progress drag, so the hold
   has to last as long as the selection does.

   No time bound. A cap would destroy the selection of anyone who reads a passage for
   longer than the cap, reintroducing the bug. The hold can only persist while pushes
   arrive (i.e. during a turn), and chrome/topbar keep updating - only the transcript
   body waits. Release is selectionchange, which is proven to fire for programmatic
   ranges too, so a test can drive the real path rather than a hook nothing calls. */
var pendingHtml = null;

function readingSelected() {
  if (linkDown) return true;
  const s = window.getSelection();
  if (!s || s.isCollapsed || !s.rangeCount) return false;
  const a = s.anchorNode, f = s.focusNode;
  // Both ends must be inside the transcript: a selection that starts in the chat
  // and ends in the composer must not freeze the chat.
  return !!(a && f && tr.contains(a) && tr.contains(f));
}

// Compare renderer output, never decorated DOM. The markers stand only between complete siblings. What is before the
// first sibling that changed stays as it is. If that one is an answer, what is before its first changed block stays too.
// Blank lines are siblings of their own, and how many of them follow the answer changes all the time while it grows.
function patchStream(html) {
  if (!trHtml) return false;
  const open = '<div class="turn asst">', close = "</div>";
  // The first sibling that changed: its text before and now, the marker in front of it and the siblings after it
  function change(parent, name, before, after) {
    const sep = "\n<!--" + name + "-->", a = before.split(sep), b = after.split(sep);
    let i = 0;
    while (i < Math.min(a.length,b.length)-1 && a[i] === b[i]) i++;
    let mark = null;
    for (let n = parent.firstChild, left = i; left && n; n = n.nextSibling)
      if (n.nodeType === 8 && n.data === name && !--left) mark = n;
    return i && !mark ? null : {was:a[i], now:b[i], mark, more:b.slice(i+1).map(x => sep + x).join("")};
  }
  function replace(parent, after, tail) {
    const fragment = document.createElement("template");
    fragment.innerHTML = tail;
    while (parent.lastChild !== after) parent.lastChild.remove();
    parent.append(fragment.content);
  }
  const top = change(tr, "dp-turn", trHtml, html);
  if (!top) return false;
  const turn = top.mark ? top.mark.nextSibling : tr.firstChild;
  if (turn?.nodeType === 1 && turn.matches(".turn.asst") &&
      [top.was,top.now].every(s => s.startsWith(open) && s.endsWith(close) && !s.includes('<div class="turn ',open.length))) {
    const inner = change(turn, "dp-block", ...[top.was,top.now].map(s => s.slice(open.length,-close.length)));
    if (inner?.mark) {
      replace(turn, inner.mark, inner.now + inner.more);
      replace(tr, turn, top.more);
      return true;
    }
  }
  if (!top.mark) return false;
  replace(tr, top.mark, top.now + top.more);
  return true;
}
// Most reasoning frames just extend a text node. Keep that node, its
// ancestors and all decorated history intact. Any markup change falls back
// to the regular block renderer, including escaping and link handling.
function appendStreamText(html) {
  if (!trHtml || html.length <= trHtml.length) return false;
  const turn = tr.lastElementChild;
  if (!turn?.matches(".turn.asst")) return false;
  const line = turn.lastElementChild;
  if (!line?.matches("div.dim,div.asst_body") || line.hasAttribute("data-tool")) return false;
  let leaf = line.lastChild, end = "</div></div>";
  if (leaf?.nodeName === "SPAN") { end = "</span>" + end; leaf = leaf.lastChild; }
  if (leaf?.nodeType !== Node.TEXT_NODE || !trHtml.endsWith(end) || !html.endsWith(end)) return false;
  const at = trHtml.length - end.length;
  const extra = html.slice(at, -end.length);
  if (/[<&\r\0]/.test(extra) || !html.startsWith(trHtml.slice(0,at))) return false;
  leaf.appendData(extra);
  return true;
}
function setTranscript(html) {
  if (html === trHtml && trOwner === S.current) pendingHtml = null;
  if (html === trHtml && trOwner === S.current) return;   // nothing changed in this chat
  if (readingSelected()) { pendingHtml = html; return; }   // hold it; paint on release
  pendingHtml = null;
  if (trOwner === S.current && appendStreamText(html)) {
    trHtml = html;
    if (stick) tr.scrollTop = tr.scrollHeight;
    return;
  }
  const restoreActivity = window.beforeActivityPaint?.();
  // Keep a user's expanded report open through streaming repaints in this chat.
  const sameChat=trOwner===S.current;
  const openReviews=new Set(sameChat?[...tr.querySelectorAll("details.review-report[open]")].map(e=>e.dataset.report):[]);
  const focused=sameChat&&document.activeElement?.closest?.("details.review-report > summary")?.parentElement.dataset.report;
  const patched = sameChat && patchStream(html);
  trHtml = html;
  trOwner = S.current;
  if (!patched) tr.innerHTML = html;
  hideQPop();   // the block the popover was anchored to no longer exists
  decorate();
  foldReviews(openReviews,focused);
  window.paintActivity?.(restoreActivity);
  if (stick) tr.scrollTop = tr.scrollHeight;
}

document.addEventListener("selectionchange", () => {
  if (pendingHtml === null || readingSelected()) return;
  const held = pendingHtml;
  pendingHtml = null;
  setTranscript(held);
});

// A report can share a wake-up with team questions. Only headers marked by
// the renderer for actual automated reviews get a disclosure. User text,
// including a pasted report, never opts itself in.
function reviewTitle(line){
  const m=/^Round (\d+), (.+?), of the \d+ file\(s\)/.exec(line);
  /* DeskPilot's own words, also in older chats. Anything but a plain count needs a look. */
  return m?["Review \u00b7 Round "+m[1]+" \u00b7 "+m[2],!/^(no findings|\d+ finding(s|\(s\))?)$/.test(m[2])]:["Automated review",false];
}
function keepTitle(text){
  return text.startsWith("[Keep going:")?["Keep going \u00b7 "+(/^Work on this step now: (.+)$/m.exec(text)?.[1]||(text.startsWith("[Keep going: the time is over]")?"the time is over":"next step")),false]:null;
}
function foldReviews(open,focused){
  tr.querySelectorAll(".turn.user > .user_hdr[data-review-id]").forEach(h=>{
    const turn=h.parentElement, id=h.dataset.reviewId;
    const text=JSON.parse(h.dataset.prompt), [title,issue]=keepTitle(text)||reviewTitle(text.split("\n",2)[1]||"");
    const box=document.createElement("details"), summary=document.createElement("summary");
    box.className="review-report";box.dataset.report=id;
    box.open=open.has(id);
    summary.textContent=title;
    if(issue)summary.classList.add("review-warning");
    turn.classList.add("review-turn");
    box.append(summary,...Array.from(turn.childNodes));
    turn.append(box);
    if(focused===id)summary.focus({preventScroll:true});
  });
}

function decorate() {
  tr.querySelectorAll(".turn.user .user_hdr[data-prompt]").forEach(h=>{
    if(h.querySelector(".copyPrompt"))return;
    const b=document.createElement("button");
    b.className="copyPrompt"; b.type="button"; b.textContent="Copy";
    b.title=h.dataset.reviewId?"Copy this message":"Copy entire prompt";
    b.onclick=async()=>{
      const result=await call("copy_text", JSON.parse(h.dataset.prompt));
      b.textContent=result?.ok?"Copied":"Copy failed";
      setTimeout(()=>b.textContent="Copy",1300);
    };
    h.append(b);
  });
  tr.querySelectorAll("pre.code_block").forEach(pre => {
    if (pre.querySelector(".copy")) return;
    /* The in-flight placeholder is inserted tagged code_block so it inherits the drawer's mono
       styling, which meant decorate() offered "copy" on a box whose entire content is the word
       "Running…" - copying it hands you a useless string. The real output replaces this text
       in place the moment the tool returns, and the button appears then. */
    if (pre.textContent.trim() === "Running…") return;
    const b = document.createElement("button");
    b.className = "copy";
    b.textContent = "copy";
    b.onclick = () => {
      const code = Array.from(pre.childNodes)
        .filter(n => !(n.classList && (n.classList.contains("copy")      // v1.2.165: and the
                                       || n.classList.contains("view"))))  // render button
        .map(n => n.textContent).join("");
      const a = api();
      if (a) a.copy_text(code);
      b.textContent = "copied";
      setTimeout(() => { b.textContent = "copy"; }, 1200);
    };
    pre.appendChild(b);
  });
  /* C8: an svg or html block the model wrote is code the author meant to LOOK at. Offered only for
     those two languages - the renderer stamps data-lang from an allow-list, so this never sees an
     arbitrary hint. */
  tr.querySelectorAll("pre.code_block[data-lang]").forEach(pre => {
    if (pre.querySelector(".view")) return;
    const lang = pre.dataset.lang;
    if (lang !== "svg" && lang !== "html") return;
    const v = document.createElement("button");
    v.className = "view";
    v.textContent = lang === "svg" ? "render" : "preview";
    v.title = "Mount this block in a sandboxed frame (scripts run, but with no network and no "
            + "access to DeskPilot)";
    v.onclick = (e) => {
      e.stopPropagation();
      /* textContent, not innerHTML: the highlighted spans carry the source as text, so this reads
         back exactly what was typed even after C9 wrapped tokens in <span>. Exclude BOTH buttons or
         the word "render" ends up inside the rendered document. */
      const code = Array.from(pre.childNodes)
        .filter(n => !(n.classList && (n.classList.contains("copy")
                                    || n.classList.contains("view"))))
        .map(n => n.textContent).join("");
      showArtifact(lang, code);
    };
    pre.appendChild(v);
  });
  tr.querySelectorAll("pre.code_block").forEach(codeActions);
  tr.querySelectorAll("img.thumb").forEach(img => {
    if (img.dataset.wired) return;
    img.dataset.wired = "1";
    /* Was window.open(img.src, "_blank"), which does nothing here: a pywebview window has no
       tab target, so the click was swallowed silently while cursor:zoom-in kept promising a zoom.
       C15 round 2: showing img.src alone was ALSO wrong - the embedded URI is a 400px thumbnail, so
       the overlay faithfully displayed a 400px picture at 400px and the owner saw no change. The
       renderer now carries the original's path in data-full and the lightbox fetches that. */
    img.onclick = () => showLightbox(img.src, img.alt, img.dataset.full || "");
  });
  /* Accordion headers, inline links and embedded buttons carry data-hook: the tag the
     app bound <Button-1> to. The click is forwarded so the APP decides what it means. */
  tr.querySelectorAll("[data-hook]").forEach(el => {
    if (el.dataset.wired) return;
    el.dataset.wired = "1";
    el.onclick = (e) => { e.stopPropagation(); call("hook", el.dataset.hook); };
  });
}

/* ---- sidebar ------------------------------------------------------------- */
let selSet = new Set();
let chatAnchor = null;
// True while the sash is being dragged. renderChrome() must not write the SAVED width
// during a drag: chrome is pushed at 20 Hz and would snap the pane back under the pointer.
let sideDragging = false;
/* True while the composer grip is being dragged. Same hazard as sideDragging: chrome is pushed
   at 20 Hz and renderChrome re-applies the persisted composer height, which would fight the
   pointer mid-gesture. Declared here (not inside the grip IIFE) because renderChrome is defined
   earlier in the file and must see it. */
let composerDragging = false;
// The composer height renderChrome last applied, so it only re-sizes on an actual change
// instead of forcing a reflow on every 20 Hz push.
let appliedComposerH = -1;
function renderSelbar() {
  $("selbar").classList.toggle("hidden", selSet.size === 0);
  $("selcount").textContent = selSet.size + " selected";
}
/* ── chat-list rendering, flat and project-grouped (SOW batch 6) ───────
   One function owns the list either way; grouping only decides how the same rows are laid out.
   Two constraints the existing code imposes, both easy to break by accident:
     * drag reads the order back with querySelectorAll(".chatrow") on #chats, so a header row must
       NOT carry that class or it would be persisted as a chat id;
     * placeAt() measures .chatrow siblings for the drop position, so headers must not be .chatrow
       either. Both hold: headers are .cgroup. */
let groupClosed = {};      /* project -> collapsed. Session-only on purpose: persisting the folds
                              would need a third settings key and nobody has asked for folds to
                              survive a restart. */

function groupKey(c) {
  return (c && c.project) ? String(c.project) : "";
}

/* v1.2.152: a turn pushes the page up to 20 times a second, and rebuilding a list that did not change
   takes the button out from under the mouse: press and release land on different elements and the
   click is lost (owner, CachyOS: the tool buttons did nothing while the AI worked). True = the box
   already shows exactly this, leave it alone. */
function unchanged(box, sig) {
  if (box._sig === sig) return true;
  box._sig = sig;
  return false;
}

const titleTip=document.createElement("div");
titleTip.id="titleTip";titleTip.hidden=true;titleTip.setAttribute("role","tooltip");
document.body.append(titleTip);
let titleTimer;
function hideTitle(){clearTimeout(titleTimer);titleTip.hidden=true}
$("chats").addEventListener("pointerover",e=>{
  const label=e.target.closest(".ctitle");
  hideTitle();
  if(!label||label.scrollWidth<=label.clientWidth)return;
  titleTimer=setTimeout(()=>{
    if(!label.isConnected||label.scrollWidth<=label.clientWidth)return;
    const rect=label.closest(".chatrow").getBoundingClientRect();
    titleTip.textContent=label.textContent;titleTip.hidden=false;
    titleTip.style.left=Math.max(6,Math.min(rect.right+8,innerWidth-titleTip.offsetWidth-8))+"px";
    const y=rect.bottom+8+titleTip.offsetHeight<innerHeight?rect.bottom+8:rect.top-titleTip.offsetHeight-8;
    titleTip.style.top=Math.max(4,y)+"px";
  },350);
});
for(const ev of ["pointerout","pointerdown","scroll"])$("chats").addEventListener(ev,hideTitle,true);
window.addEventListener("resize",hideTitle);
window.addEventListener("blur",hideTitle);
new MutationObserver(hideTitle).observe($("chats"),{childList:true});
// Reveal only after an explicit creation. Ordinary repaints must leave the reader in place.
async function createVisibleChat() {
  if ($("search").value || S.search_q) {
    $("search").value = "";
    await call("search", "");
  }
  const result = await call("new_chat");
  if (result?.current && !result.error) revealCreatedChat(result.current);
  return result;
}

function revealCreatedChat(id) {
  if (S.current !== id) return;
  const chat = S.chats.find(c => c.id === id);
  if (!chat) return;
  if (S.chats_grouped) delete groupClosed[groupKey(chat)];
  if (navFilter && !navRows().some(c => c.id === id)) filterNav("");
  else renderChats();
  requestAnimationFrame(() => {
    if (S.current !== id) return;
    const box = $("chats"), row = box.querySelector(".chatrow.sel");
    if (!row || row.dataset.id !== String(id)) return;
    const view = box.getBoundingClientRect(), item = row.getBoundingClientRect();
    if (item.top < view.top) box.scrollTop += Math.floor(item.top - view.top) - 4;
    else if (item.bottom > view.bottom) box.scrollTop += Math.ceil(item.bottom - view.bottom) + 4;
  });
}

function renderChats() {
  if ($("chats").classList.contains("dragging")) return;      // the drop draws the list again
  if (S.chats_grouped) return renderChatsGrouped();
  return renderChatsFlat();
}

function chatRow(c) {
  const d = document.createElement("div");
  d.className = "chatrow" + (c.id === S.current ? " sel" : "") +
                (selSet.has(c.id) ? " multi" : "");
  d.dataset.id = c.id;            /* drag reads the final order back off the DOM */
  d.dataset.group = groupKey(c);  /* drag restricts drops to the same group when grouped */
  d.innerHTML = '<div class="ctitle"></div>' +
    '<div class="cmeta"><span class="tag"></span><span class="cmodel"></span><span class="n"></span></div>' +
    '<div class="chat-acts">' +
      '<button title="Rename">\u270e</button>' +
      '<button class="exp" title="Export as Markdown">\u2913</button>' +
      '<button class="del" title="Delete">\u2715</button></div>';
  /* v1.2.161: a chat waiting out its Undo window is hidden, not removed - it is still in the
     server's order until the delete actually runs. */
  if (pendingDel && pendingDel.ids.includes(c.id)) d.style.display = "none";
  d.querySelector(".ctitle").textContent = c.title || "New chat";
  const meta = d.querySelector(".cmeta");
  /* C12: at most ONE state marker per row, highest priority wins. Three dots would be noise, and the
     states are mutually exclusive in practice: 'pending' means the turn is BLOCKED on you, which is
     strictly more actionable than 'running'; 'finished' only applies once nothing is running. */
  if (c.pending) {
    /* A word, not a dot: "waiting for you" is the one state where a glance is not enough - the user
       has to know an answer is owed, and no colour alone says that. */
    const s = document.createElement("span");
    s.className = "cstate pend";
    s.textContent = "waiting";
    s.title = "A permission or question dialog is open on this chat - the turn is paused until you answer";
    meta.insertBefore(s, meta.firstChild);
  } else if (c.running) {
    /* A dot rather than a word: the row is already crowded and activity is a glance signal. This
       is the chat the worker is generating for, so a background turn is visible from here. */
    const dot = document.createElement("span");
    dot.className = "crun";
    dot.title = "Generating";
    meta.insertBefore(dot, meta.firstChild);
  } else if (c.unread_reply) {
    const badge=document.createElement("span");
    badge.className="cstate done";badge.textContent="Unread";badge.title="New reply";
    meta.prepend(badge);
  } else if (c.finished) {
    const s = document.createElement("span");
    s.className = "cstate done";
    s.textContent = "done";
    s.title = "The last turn ended while you were reading another chat";
    meta.insertBefore(s, meta.firstChild);
  }
  const tag = d.querySelector(".tag");
  if (c.project) tag.textContent = c.project; else tag.remove();
  const model = d.querySelector(".cmodel");
  model.textContent = (c.model || "").split("/").pop();
  model.title = c.model || "";
  d.querySelector(".n").textContent = (c.msgs || 0) + ((c.msgs || 0) === 1 ? " msg" : " msgs");
  markRow(d,c);
  d.onclick = (e) => {
    const toggle = e.ctrlKey || e.metaKey;
    if (e.shiftKey) {
      // Use the displayed order, including pinned rows and expanded groups only.
      const ids = [...$("chats").querySelectorAll(".chatrow")]
        .filter(row => row.style.display !== "none").map(row => row.dataset.id);
      const end = ids.indexOf(c.id);
      if (end < 0) return;
      let start = ids.indexOf(chatAnchor);
      if (start < 0) {
        chatAnchor = c.id;
        start = end;
      }
      if (!toggle) selSet.clear();
      for (const id of ids.slice(Math.min(start, end), Math.max(start, end) + 1)) selSet.add(id);
      renderChats();
      return;
    }
    chatAnchor = c.id;
    if (toggle) {
      if (selSet.has(c.id)) selSet.delete(c.id); else selSet.add(c.id);
      renderChats();
      return;
    }
    if (selSet.size) {
      selSet.clear();
      renderChats();
    }
    call("select_chat", c.id);
  };
  d.querySelector(".chat-acts button").onclick = (e) => {
    e.stopPropagation(); call("rename_chat", c.id);
  };
  d.querySelector(".chat-acts .del").onclick = (e) => {
    e.stopPropagation(); delChat(c);
  };
  d.querySelector(".chat-acts .exp").onclick = (e) => {
    e.stopPropagation(); call("export_chat", c.id);
  };
  return d;
}

function pruneSelection(list) {
  if (!selSet.size && chatAnchor === null) return;
  const visible = new Set(list.filter(c => !(S.chats_grouped && groupClosed[groupKey(c)]) &&
    !(pendingDel && pendingDel.ids.includes(c.id))).map(c => c.id));
  for (const id of selSet) if (!visible.has(id)) selSet.delete(id);
  if (!visible.has(chatAnchor)) chatAnchor = null;
}

function renderChatsFlat() {
  const box = $("chats");
  const list = navRows();
  pruneSelection(list);
  if (unchanged(box, JSON.stringify([list, [...selSet], S.current, 0, pendingDel && pendingDel.ids]))) return;
  box.innerHTML = "";
  for (const c of list) box.appendChild(chatRow(c));
  renderSelbar();
}

function renderChatsGrouped() {
  const box = $("chats");
  const list = navRows();
  pruneSelection(list);
  if (unchanged(box, JSON.stringify([list, S.group_order, [...selSet], S.current, groupClosed, pendingDel && pendingDel.ids]))) return;
  box.innerHTML = "";
  /* Preserve the stored order WITHIN a group. The groups stand as the user dragged them (S.group_order);
     one that is not in there comes before those, by first appearance. */
  const order = [], byKey = new Map();
  for (const c of list) {
    const k = groupKey(c);
    if (!byKey.has(k)) { byKey.set(k, []); order.push(k); }
    byKey.get(k).push(c);
  }
  /* Project-less chats last regardless of where the first one sits: a heading of "" reads as a
     rendering glitch, and the named projects are what the eye is scanning for. */
  const rank = k => k === "" ? Infinity : (S.group_order || []).indexOf(k);
  const at = new Map(order.map(k => [k, rank(k)]));
  order.sort((a, b) => at.get(a) === at.get(b) ? 0 : at.get(a) - at.get(b));
  for (const k of order) {
    const rows = byKey.get(k) || [];
    const hdr = document.createElement("div");
    /* NOT .chatrow - that class is how the drag code identifies a draggable chat. */
    hdr.className = "cgroup" + (groupClosed[k] ? " closed" : "");
    hdr.dataset.group = k;
    hdr.innerHTML = '<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/>' +
      '</svg><span class="cname"></span><span class="cn"></span>';
    hdr.querySelector(".cname").textContent = k || "No project";
    hdr.querySelector(".cn").textContent = String(rows.length);
    hdr.title = (groupClosed[k] ? "Expand " : "Collapse ") + (k || "No project") + (k ? ". Drag to move" : "");
    hdr.onclick = () => {
      groupClosed[k] = !groupClosed[k];
      renderChatsGrouped();
    };
    box.appendChild(hdr);
    if (groupClosed[k]) continue;
    for (const c of rows) box.appendChild(chatRow(c));
  }
  renderSelbar();
}

function paintGroupBtn() {
  const b = $("groupBtn");
  if (!b) return;
  const anyProject = (S.chats || []).some(c => c.project);
  /* Hidden when nothing has a project and grouping is off: a control that visibly does nothing
     reads as broken. Once grouping is on it stays visible so it can be turned back off. */
  b.classList.toggle("hidden", !anyProject && !S.chats_grouped);
  b.classList.toggle("on", !!S.chats_grouped);
  b.textContent = S.chats_grouped ? "Grouped" : "Group by project";
}

function initGrouping() {
  const b = $("groupBtn");
  if (!b) return;
  b.onclick = () => {
    S.chats_grouped = !S.chats_grouped;
    paintGroupBtn();
    renderChats();
    call("set_chats_grouped", S.chats_grouped);
  };
  paintGroupBtn();
}

function renderHits() {
  const box = $("hits");
  const list = S.search_hits || [];
  box.innerHTML = "";
  box.classList.toggle("hidden", list.length === 0);
  $("hitnote").classList.toggle("hidden", !S.search_note);
  $("hitnote").textContent = S.search_note || "";
  for (const h of list) {
    const d = document.createElement("div");
    d.className = "hit";
    d.innerHTML = '<div class="ht"></div><div class="hs"></div>';
    d.querySelector(".ht").textContent = h.title + "  ·  " + h.n + "×";
    d.querySelector(".hs").textContent = h.snippet;
    d.onclick = () => call("open_hit", h.cid);
    box.appendChild(d);
  }
}

/* ---- attachments --------------------------------------------------------- */
function renderAttachments() {
  const box = $("chips");
  const reused = pendingEdit ? pendingEdit.attachments : [];
  const list = [...new Set([...reused, ...(S.attachments || [])])];
  if (unchanged(box, JSON.stringify([S.current, reused, list]))) return;
  box.innerHTML = "";
  box.classList.toggle("hidden", list.length === 0);
  for (const p of list) {
    const c = document.createElement("div");
    c.className = "filechip";
    const name = String(p).split(/[\\/]/).pop();
    const ext = (name.split(".").pop() || "").toUpperCase().slice(0, 4);
    c.innerHTML = '<span class="ft"></span><span class="nm"></span><span class="x">✕</span>';
    c.querySelector(".ft").textContent = ext || "FILE";
    c.querySelector(".nm").textContent = name;
    c.title = String(p) + "  (click ✕ to remove)";
    c.querySelector(".x").onclick = () => {
      if (pendingEdit) pendingEdit.attachments = pendingEdit.attachments.filter(x => x !== p);
      if ((S.attachments || []).includes(p)) call("remove_attachment", p, S.current || "");
      renderAttachments();
    };
    box.appendChild(c);
  }
}

/* ---- tool chips ---------------------------------------------------------- */
/* The Python side publishes the effective state per tool. JS must not guess it:
   Studio withholding turns a chip red even when its stored permission is "always",
   and that predicate lives in the app (_studio_chip_fg). So we render from
   chrome.tools, which is computed by the app.

   The app's level names are PERM_CYCLE = ("always", "ask", "off"), so "always"
   (not "allow") is what arrives over the bridge. Normalise here so the CSS class
   and the backend vocabulary cannot drift apart - a mismatch renders every
   allowed chip in neutral grey with no error, which is exactly what happened. */
const CHIP_CLASS = { always: "allow", allow: "allow", ask: "ask", off: "off",
                     withheld: "off", granted: "allow", mixed: "mixed" };
function renderTools() {
  const box = $("tools");
  const list = S.tools || [];
  const same = unchanged(box, JSON.stringify(list));
  if (!same) box.innerHTML = "";
  for (const t of same ? [] : list) {
    const b = document.createElement("button");
    if (t.group) {
      /* One header per MCP server, and TWO controls on it, because the owner wants both:
           name  -> set every tool of the server at once (allow -> ask -> off), shift-click to undo
           arrow -> fold/unfold the list so each tool can be set individually
       Folding changes only what the strip shows: no tool leaves the request's tools array and no
       permission changes, which is why the arrow does not route through cycle_perm. */
      /* v1.2.145: a BUILT-IN group (the agent tools) uses the same header and the same two
         controls; only the bridge methods differ, because its members are app tools, not one
         MCP server's. */
      b.className = "tb-chip grp " + (CHIP_CLASS[t.state] || "mixed") + (t.builtin ? " builtin" : " mcp");
      b.title = t.tip || "";
      const nm = document.createElement("span");
      nm.className = "gnm";
      nm.textContent = (t.icon || "🔌") + " " + t.label;
      nm.onclick = (e) => {
        e.stopPropagation();
        if (t.builtin) call(e.shiftKey ? "restore_tool_group_perm" : "set_tool_group_perm", t.server);
        else call(e.shiftKey ? "restore_mcp_group_perm" : "set_mcp_group_perm", t.server);
      };
      const ar = document.createElement("span");
      ar.className = "garw";
      ar.textContent = t.expanded ? "▾" : "▸";
      ar.onclick = (e) => {
        e.stopPropagation();
        if (t.builtin) call("toggle_tool_group", t.server);
        else call("toggle_mcp_group", t.server);
      };
      b.append(nm, ar);
      box.appendChild(b);
      continue;
    }
    b.className = "tb-chip " + (CHIP_CLASS[t.state] || "ask") + (t.mcp ? " mcp" : "");
    b.textContent = t.icon ? t.icon + " " + t.label : t.label;
    b.title = t.tip || (t.label + " — click to cycle allow → ask → off");
    b.onclick = () => call("cycle_perm", t.name);
    box.appendChild(b);
  }
  /* v1.2.145: the whole strip folds down to its "Tools" heading (owner 2026-12-06). The app
     persists the choice; the page only reflects it. Folded chips are hidden, not removed from the
     request - their permissions are untouched. */
  const strip = box.closest(".toolstrip");
  if (strip) strip.classList.toggle("collapsed", !!S.tools_collapsed);
  const farw = $("toolsFoldArw");
  if (farw) farw.textContent = S.tools_collapsed ? "▸" : "▾";
  const fold = $("toolsFold");
  if (fold && !fold.onclick) {
    fold.onclick = (e) => { e.stopPropagation(); call("toggle_tools_strip"); };
    fold.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); call("toggle_tools_strip"); }
    };
  }
  // "Tools off" checkbox reflects the app's stored snapshot state.
  $("toolsOffBox").checked = !!S.tools_off;
  $("toolsOffWrap").classList.toggle("on", !!S.tools_off);
  $("reviewsOffBox").checked = !!S.reviews_off;
  $("reviewsOffWrap").classList.toggle("on", !!S.reviews_off);
  keepUI();
  aloudShow();
  dictationShow();
  document.body.classList.toggle("no-times", S.minimal_times === false);
  $("toolsOffBar").classList.toggle("hidden", !S.tools_off);
  permissionBar();
}

