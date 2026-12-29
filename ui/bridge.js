/* ---- plumbing ------------------------------------------------------------ */
function call(name, ...args) {
  const a = api();
  if (!a || !a[name]) { toast("not wired: " + name); return Promise.resolve(null); }
  let response;
  try { response = a[name](...args); }
  catch (e) { toast(String(e)); return Promise.resolve(null); }
  return Promise.resolve(response).then(r => {
    if (r && r.error) toast(r.error + (r.trace ? "\n" + r.trace : ""));
    if (r && !r.error && r.chats && pressHeld) delete pressHeld.chrome;       // older than this answer
    if (r && !r.error && r.chats) { S = Object.assign({}, S, r); renderChrome(); }
    if (r && typeof r.html === "string") setTranscript(r.html);
    return r;
  }).catch(e => { toast(String(e)); });
}

/* v1.2.152: and while the mouse button is down, pushes wait for the release, so a change that does
   arrive mid-click cannot eat it either - anywhere on the page. At most PRESS_MAX ms: a release the
   page never hears about (a scrollbar, outside the window) must not freeze it. */
const PRESS_MAX = 600;
let pressTimer = 0, pressHeld = null;
function pressEnd() {
  clearTimeout(pressTimer); pressTimer = 0;
  const p = pressHeld; pressHeld = null;
  if (p) window.dpUpdate(p);
}
addEventListener("pointerdown", () => {
  clearTimeout(pressTimer); pressTimer = setTimeout(pressEnd, PRESS_MAX);
}, true);
for (const ev of ["pointerup", "pointercancel"]) addEventListener(ev, () => {
  if (!pressTimer) return;
  clearTimeout(pressTimer); pressTimer = setTimeout(pressEnd, 20);      // after the click
}, true);

// Keep the wire snapshot independent of selection and pointer holds. Either
// hold may defer a paint while subsequent updates depend on the prior frame.
let wireFrame = 0, wireHtml = "";
window.dpUpdate = function (p) {
  if (!p) return;
  if (p.base) {
    if (wireFrame !== p.base) return -1;
    const at = wireHtml.lastIndexOf(p.split);
    if (at < 0) return -1;
    p.html = wireHtml.slice(0, at) + p.tail;
  }
  if (p.frame) {
    wireFrame = p.frame;
    wireHtml = p.html;
  } else if (typeof p.html === "string") {
    wireFrame = 0;
    wireHtml = "";
  }
  if (pressTimer) {
    const h = pressHeld = pressHeld || {};
    if (p.chrome) h.chrome = Object.assign(h.chrome || {}, p.chrome);
    if (typeof p.html === "string") { h.html = p.html; h.frame = p.frame; }
    if (p.toasts) h.toasts = (h.toasts || []).concat(p.toasts);
    return p.frame;
  }
  /* CHROME FIRST. It carries the chat identity, and setTranscript()'s selection-hold has
     to learn the chat changed BEFORE it decides whether to paint - otherwise a switch
     holds the new chat's html behind the old chat's selection and has to be flushed a
     beat later. boot() already ordered it this way; these two live paths did not.
     A payload can carry html with NO chrome (_push_view sends chrome only when dirty), so
     this reorder is not a guarantee on its own - the renderChrome guard above is what
     makes a switch safe. Together they make it immediate instead of two paints. */
  if (p.chrome) { S = Object.assign({}, S, p.chrome); renderChrome(); }
  if (typeof p.html === "string") setTranscript(p.html);
  (p.toasts || []).forEach(t => showToast(t));
  return p.frame;
};

window.dpEvent = function (e) {
  if (!e) return;
  if (e.kind === "development") {
    const {cid,text}=e.payload;
    if(cid!==S.current)return;
    const draft=readDraft();
    draft.text+=(draft.text?'\n\n':'')+text;
    putDraft(draft);ta.focus();toast('Added to your draft. Review before sending.');return
  }
  if (e.kind === "dictated") return dictated(e.payload);
  if (e.kind === "toast") return showToast(e.payload);
  if (e.kind === "dismiss") {                // nobody waits for the answer any more
    if (String(modalKey) === String(e.payload.key)) closeModal();
    document.querySelectorAll("dialog.wfApproval").forEach(d=>{
      if(d.dataset.key===String(e.payload.key)) d.remove();
    });
    return;
  }
  if (e.kind === "dialog") return showModal(e.payload);
};

function showToast(p) {
  const t = $("toast");
  t.textContent = (p.title ? p.title + " — " : "") + (p.message || "");
  t.style.borderColor = p.level === "error" ? "var(--danger)"
    : p.level === "warn" ? "var(--warning)" : "var(--border)";
  t.classList.add("show");
  clearTimeout(toast._h);
  toast._h = setTimeout(() => t.classList.remove("show"), 4200);
}

/* ---- modal (replaces tkinter dialogs) ------------------------------------ */
let modalKey = null, resumeProjects = false;
function workflowApproval(p) {
  const dlg=document.createElement("dialog");
  dlg.className="wfApproval";
  dlg.dataset.key=String(p.key);
  dlg.setAttribute("aria-label",p.title);
  function add(parent,tag,text,cls=""){
    const el=document.createElement(tag);
    el.className=cls;
    el.textContent=text;
    parent.append(el);
    return el;
  }
  const head=add(dlg,"header","");
  add(head,"small","WAITING FOR APPROVAL");
  add(head,"h2",p.title);
  const content=add(dlg,"section","");
  add(content,"strong",p.team||"Temporary team");
  add(content,"p","Project \u00b7 "+(p.project||"Current chat")+(p.folder?"\n"+p.folder:""));
  if(p.message)add(content,"p",p.message,"goal");
  for(const step of p.steps){
    const card=add(content,"article","");
    const line=add(card,"div","");
    add(line,"b",step.number+". "+step.role);
    add(line,"span",step.access);
    add(card,"p",step.model);
    if(step.after.length)add(card,"small","After step "+step.after.join(", "));
    if(step.instructions)add(card,"p",step.instructions);
  }
  const buttons=add(dlg,"footer","");
  const decline=add(buttons,"button","Decline","btn");
  const accept=add(buttons,"button",p.saving?"Save team":"Run workflow","btn primary");
  function finish(value){
    if(!dlg.isConnected)return;
    dlg.close();dlg.remove();
    api().dialog_answer(p.key,value);
  }
  decline.onclick=()=>finish(false);
  accept.onclick=()=>finish(true);
  dlg.oncancel=e=>{e.preventDefault();finish(false)};
  dlg.onkeydown=e=>e.stopPropagation();
  document.body.append(dlg);
  dlg.showModal();
  decline.focus();
}
function showModal(p) {
  if(p.kind==="workflow")return workflowApproval(p);
  if($('hub').open){resumeProjects=true;$('hub').close()}
  if($('historyDialog').open)$('historyDialog').close();
  modalKey = p.key;
  $("m-title").textContent = p.title || "";
  $("m-icon").textContent = p.level === "error" ? "✕" : "!";
  $("m-msg").textContent = p.message || "";
  // Multi-line messages are tool previews: render them monospaced so the argument
  // list keeps its shape instead of reading as one wrapped sentence.
  $("m-msg").classList.toggle("mono", (p.message || "").indexOf("\n") !== -1);
  const inp = $("m-input");
  const needsText = p.kind === "string" || p.kind === "integer" || p.kind === "question";
  inp.classList.toggle("hidden", !needsText);
  /* Prefill the box with the value being edited. The router sent `initialvalue` and the page
     cleared the field to "" regardless, so renaming a chat meant retyping its whole title.
     `prefill` and `default` are different things and stay separate: default is the answer
     returned when NOBODY answers, and for a permission prompt that must remain False. */
  inp.value = (p.prefill === undefined || p.prefill === null) ? "" : String(p.prefill);
  const row = $("m-btns");
  row.innerHTML = "";
  /* fromInput decides whether the button submits the typed text or its own value. It
     defaults to needsText so every existing kind behaves exactly as before; the question
     dialog needs both in one dialog - option buttons answer with their label, while the
     typed answer submits the input. */
  const mk = (label, val, cls, fromInput) => {
    const b = document.createElement("button");
    b.className = "btn" + (cls ? " " + cls : "");
    b.textContent = label;
    const useInput = (fromInput === undefined) ? needsText : fromInput;
    b.onclick = () => answer(useInput ? (inp.value || null) : val);
    row.appendChild(b);
  };
  /* v1.2.165: Cancel and Skip pass fromInput=false. Left to default (needsText) they SUBMITTED the
     typed text: edit a chat's name, press Cancel, and it was renamed anyway. */
  if (p.kind === "yesnocancel") { mk("Cancel", null, "", false); mk("No", false); mk("Yes", true, "primary"); }
  else if (p.kind === "okcancel") { mk("Cancel", false); mk("OK", true, "primary"); }
  else if (p.kind === "question") {
    /* Options answer with their own label; the input stays visible so the user can always
       type something none of the buttons offered. Skip is the explicit non-answer.
       ⚠ This branch MUST precede the generic `needsText` branch below: needsText is TRUE for
       kind==="question", so testing it first swallowed every question and rendered Cancel/OK
       instead of the options. That made plan approval impossible - the dialog had no "Approve
       and execute" button, so the only answer available was OK-on-an-empty-input, which the
       backend reported as "the user chose to keep planning". Found by the owner asking why
       approval kept coming back unchanged (2026-11-13), and invisible to the A9 tests, which
       assert the Python side and never looked at the buttons actually shown. */
    (p.options || []).forEach((o) => mk(String(o), String(o), "", false));
    mk("Send answer", null, "primary", true);
    mk("Skip", null, "danger", false);
  }
  else if (needsText) { mk("Cancel", null, "", false); mk("OK", true, "primary"); }
  else if (p.kind === "permission") {
    /* Deny | Allow | Always allow, left to right in rising commitment, matching the Tk
       modal. Values are strings so the backend can tell a one-time grant from a permanent
       one; the backend normalises and treats anything unrecognised as a refusal. */
    mk("Deny", "deny"); mk("Allow", "allow"); mk("Always allow", "always", "primary");
  }
  else { mk("No", false); mk("Yes", true, "primary"); }
  $("modal").classList.remove("hidden");
  if (needsText) setTimeout(() => inp.focus(), 30);
}

function closeModal() {
  $("modal").classList.add("hidden");
  const k = modalKey; modalKey = null;
  if(resumeProjects){resumeProjects=false;$('hub').showModal()}
  return k;
}
function answer(v) {
  const k = closeModal();
  const a = api();
  if (a && k) a.dialog_answer(k, v);
}
$("m-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); answer($("m-input").value || null); }
  if (e.key === "Escape") { e.preventDefault(); answer(null); }
});
/* Escape must also work on a yes/no dialog. The handler above is on #m-input, and for
   kind:"yesno" that element is .hidden and never focused (showModal only focuses it when
   needsText), so the keystroke went nowhere: the README's "Esc closes a dialog" was true for
   text prompts and false for the permission prompt, which is the dialog users actually see.
   Document-level, guarded on the modal being open, and after the quote popover's own Escape
   handler so a selection in progress is cleared first rather than the dialog vanishing. */
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if ($("modal").classList.contains("hidden")) return;
  e.preventDefault();
  answer(null);
});

/* ---- C15: image zoom ------------------------------------------------------- */
/* Monotonic token: the full-size fetch is async, so a reply for an image you already replaced must
   not overwrite the one now on screen. */
let lbSeq = 0;
function showLightbox(src, alt, full) {
  if (!src) return;
  const im = $("lb-img");
  const seq = ++lbSeq;
  /* Paint the thumbnail FIRST so the overlay opens instantly, then swap in the original when it
     arrives. Making the user wait for a fetch would feel like the click did nothing again. */
  im.src = src;
  im.alt = alt || "image";
  $("lightbox").classList.remove("hidden");
  const hint = document.querySelector("#lightbox .lb-hint");
  if (!full) {
    /* No file behind it (an inline data: URL from the model, or the file was deleted): the
       thumbnail genuinely IS all there is, so say that instead of silently showing the same size. */
    if (hint) hint.textContent = "no larger copy available";
    return;
  }
  if (hint) hint.textContent = "loading full size\u2026";
  call("image_full", full).then((r) => {
    if (seq !== lbSeq) return;              // superseded by a later click, or already closed
    const uri = r && r.uri;
    if (uri) {
      im.src = uri;
      if (hint) hint.textContent = "click outside, or press Esc, to close";
    } else if (hint) {
      hint.textContent = "original unavailable \u2014 showing preview";
    }
  });
}
function hideLightbox() {
  lbSeq++;                       // invalidate any in-flight full-size fetch
  $("lightbox").classList.add("hidden");
  /* Drop the source: a full-size screenshot decodes to many megabytes of bitmap, and keeping it
     alive after close would hold that memory for the rest of the session. */
  $("lb-img").removeAttribute("src");
}
/* Clicking the image itself does NOT close it - you may be reading it. Only the backdrop does,
   which is why the container carries cursor:zoom-out and the image overrides it to default. */
$("lightbox").onclick = (e) => { if (e.target !== $("lb-img")) hideLightbox(); };
/* ---- C8: artifacts --------------------------------------------------------- */
/* Two layers of containment, and BOTH are needed - the sandbox alone still lets the frame call out
   to the network, and a CSP meta alone does not stop a same-origin frame reaching the host. Shape
   taken from Quecto's ArtifactPage.svelte (MIT).
   - sandbox="allow-scripts" and NOTHING else: no allow-same-origin, so the frame gets an opaque
     origin and cannot read DeskPilot's DOM, its bridge (window.pywebview), or its storage.
   - default-src 'none' blocks every fetch, image, frame and navigation the document might try.
     script-src/style-src 'unsafe-inline' is what lets the author's own code and CSS run, which is
     the point of the feature; img-src/font-src data: so inline assets still show.
   Scripts are allowed deliberately: a model-written diagram or page is the thing being previewed.
   It runs as if from another site, which is the strongest isolation available without a real
   separate origin. */
const ART_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
              + "img-src data:; font-src data:";

function artifactDoc(lang, source) {
  /* Strip a leading doctype so it is not nested inside the one this function adds.
     NOTE how the pattern below is written, which is load-bearing rather than stylistic: an HTML
     comment OPENER (a bang followed by two dashes) inside a script element puts the tokenizer in
     "script data escaped" state, and in that state a later closing script tag does NOT end the
     element. The first version of this line matched leading HTML comments too, so its own pattern
     contained that sequence, and the page's script swallowed the rest of the document - the whole UI
     went blank. `node --check` passes on it (Node does not tokenize HTML), so the gate's JS-syntax
     step cannot see it; test_artifacts_c8.py section 0 is the canary. Do not write that sequence in
     a comment here either - the comment is inside the same script element. */
  const body = source.replace(/^\s*<!doctype[^>]*>/i, "");
  /* Closing tags are written by concatenation. The headless harness injects its result writer by
     locating a closing body tag, and while it now anchors on the LAST one (so a literal here is
     harmless), the first version anchored on the FIRST - which pasted the writer into the middle of
     a JavaScript string and killed the page outright. Splitting costs nothing and cannot be reached
     by that class of bug. Do not write the sequence out in a comment either: this text is inside the
     same script element. */
  const CLOSE_HEAD = "</" + "head>", CLOSE_BODY = "</" + "body>", CLOSE_HTML = "</" + "html>";
  const csp = '<meta http-equiv="Content-Security-Policy" content="' + ART_CSP + '">';
  const style = "<style>html{color-scheme:light}body{margin:0;padding:14px;" +
                "font:13px/1.5 system-ui,sans-serif;background:#fff;color:#111}</style>";
  if (/<html[\s>]/i.test(body)) {
    /* The author wrote a WHOLE document (the common case for a model-generated page). Wrapping it
       would nest <html> inside <body>, which browsers silently repair in ways that can drop the
       author's own <style> - so use their document and inject ours into ITS head. A CSP meta only
       applies if it precedes content, hence immediately after <head>, or first thing if there is no
       head at all. */
    /* v1.2.165: the policy goes FIRST, always. Placed after the first "<head" match it could land
       inside a comment, after an earlier script, or inside an attribute - and not apply. Before
       everything, the parser opens the head for it and the author's own head joins that one. */
    return "<!doctype html>" + csp + style + body;
  }
  /* A fragment (bare <svg>, a div, a table) gets the full shell. An <svg> dropped into an HTML body
     renders as a real SVG, so there is no separate svg path to maintain. */
  return "<!doctype html><html><head>" + csp + style + CLOSE_HEAD + "<body>" + body
         + CLOSE_BODY + CLOSE_HTML;
}

function showArtifact(lang, source) {
  if (!source || !source.trim()) { toast("nothing to render"); return; }
  const fr = $("artFrame");
  $("artTitle").textContent = lang === "svg" ? "SVG artifact" : "HTML preview";
  /* srcdoc, not a blob: URL or data: URL. A blob: inherits the host origin, which would undo the
     sandbox; srcdoc with no allow-same-origin gives the frame an opaque origin. */
  fr.srcdoc = artifactDoc(lang, source);
  $("artifact").classList.remove("hidden");
}

function hideArtifact() {
  $("artifact").classList.add("hidden");
  /* Drop the document, not just the overlay: a mounted artifact keeps its timers, listeners and any
     decoded images alive as long as the frame holds a document. */
  $("artFrame").removeAttribute("srcdoc");
}

$("artifact").onclick = (e) => { if (e.target.id !== "artFrame") hideArtifact(); };

/* Escape closes the topmost thing only. This is a CAPTURE listener on document, so it runs BEFORE
   any bubble-phase handler on the element under focus - including the permission modal's own Escape
   binding on #m-input. stopPropagation is therefore load-bearing, not tidiness: without it one
   Escape keypress would close the image AND answer "no" to a permission dialog that was open behind
   it. The lightbox is z-index 40 against the modal's 30, so it genuinely is the topmost layer and
   genuinely should win. It bails while hidden, so a closed overlay steals nothing. */
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  /* The artifact sits above the lightbox (z-index 41 vs 40), so it closes first. Both bail when
     hidden, and stopPropagation keeps one Escape from also dismissing a permission modal behind
     them. */
  if (!$("artifact").classList.contains("hidden")) {
    e.preventDefault();
    e.stopPropagation();
    hideArtifact();
    return;
  }
  if ($("lightbox").classList.contains("hidden")) return;
  e.preventDefault();
  e.stopPropagation();
  hideLightbox();
}, true);

