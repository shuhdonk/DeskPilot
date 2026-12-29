/* ---- chrome -------------------------------------------------------------- */


/* ── right-hand inspector panel (SOW batch 3; restyled + Context tab in batch 4) ──
   Python owns the data: _chrome_state carries panel_files (one stat() per file, no content) and
   ctx_segments (batch 2's M1' snapshot); the diff is fetched on click. The page holds no second
   idea about which files changed or what a request costs. */
const PANEL_MIN = 260, PANEL_MAX = 900;   // must match PANEL_W_MIN/MAX in web_main.py
let panelSig = "";
let panelDragging = false;
let panelSel = null;        // {turn_id, path} of the card whose diff is on screen
let panelDiff = null;       // last fetched diff payload
let panelFileQ = "";        // v1.2.149: the Files tab's search text
let panelFailOnly = false;  // the Activity tab shows only what failed
let earlierActivity = null;
let activityRequest = 0;
let panelPlanDoc = null;    // the plan text: true = shown, false = hidden, null = by itself
let panelPlanDone = false;  // the finished steps are unfolded

/* Diff moved into Files and Live into Activity ("shell"); old names still work. */
function panelTab() {
  const t = (isMinimal() && miniTab) || S.panel_tab || "files";
  return t === "diff" ? "files" : (t === "live" ? "shell" : t);
}
let panelShellSel = null;   // C14: {idx} of the command card whose output is on screen
let panelShellOut = null;   // last fetched command output
let panelBgSel = null;      // Batch 10: id of the LIVE command whose output is open
let panelBgOut = null;      // last fetched live output

/* The page has no HTML escaper and these strings are manifest/model-derived, so escape here
   rather than trusting a path to contain no markup. */
function pEsc(s) {
  return String(s === null || s === undefined ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function pK(n) {
  n = Number(n) || 0;
  return n >= 1000 ? (Math.round(n / 100) / 10) + "k" : String(n);
}

function panelSignature() {
  const f = S.panel_files || [];
  const c = S.ctx_segments || {};
  return [S.release_check, JSON.stringify(S.task_progress),JSON.stringify(S.dialog_watch), S.panel_open, panelTab(), S.panel_width, S.panel_revertable,
          S.ctx_used, S.ctx_pct, f.length,
          f.map(x => x.state + ":" + (x.now_bytes === null ? "-" : x.now_bytes)).join(","),
          /* The command log changes DURING a turn while none of the above moves, so it needs its
             own term or a new command would not repaint until something else did. */
          JSON.stringify(S.panel_reads || []),
          JSON.stringify(S.panel_commands || []),
          (S.panel_shell || []).length,
          (S.panel_shell || []).map(x => x.idx + ":" + x.state).join(","),
          /* Batch 10: a background command finishing changes nothing else in this signature.
             The row carries no state word (it has running/killed/rc), so the term encodes all
             three - reading x.state here would be a constant and the term would be inert. */
          (S.panel_bg || []).length,
          (S.panel_bg || []).map(x => x.id + ":"
              + (x.running ? "r" : x.killed ? "k" : String(x.rc))).join(","),
          /* Batch 11: the LIVE tab. A running command's ROW COUNT never changes - one command is
             one row from start to finish - so `length` alone would be inert and the tab would show
             the first chunk then freeze while the process kept producing. The term must carry
             BYTES, the only field that moves mid-run. (Exactly the mistake c134 was written about;
             c154 now proves it.) */
          (S.panel_live || []).length,
          (S.panel_live || []).map(x => x.id + ":" + x.state + ":" + x.bytes + ":" + (x.move || "")).join(","),
          c.at || 0, c.total || 0, c.tools || 0, c.mcp || 0, c.messages || 0,
          /* Batch 7: plan mode can flip, a plan can land and a step can be ticked while
             none of the above moves. Each needs its own term, or the tab shows a stale
             checklist until something unrelated happens to repaint the panel. */
          S.plan ? 1 : 0, Number(S.plan_chars) || 0, (S.todos || []).length,
          (S.todos || []).map((t) => (t.done ? "x" : "-")).join(""),
          /* Batch 8: a subagent finishes mid-turn, when the file list and the context
             figures may not have moved at all. Without its own term the new run would
             not appear until something else repainted the panel. */
          (S.panel_agents || []).length,
          /* Agent-team Batch C: a live agent's steps and activity move without its state
             changing; the app throttles those pushes to one a second (_agent_tick). */
          (S.panel_agents || []).map((x) => x.id + ":" + x.state + ":" + (x.steps || 0)
            + ":" + (x.live ? (x.preview || "") : "") + ":" + (x.review || "") + ":" + (x.title || "")
            + ":" + (x.fell || "") + ":" + (x.pending || 0) + ":" + (x.hung ? 1 : 0)).join(","),
          panelAgentSel ? panelAgentSel.id : ""].join("|");
}

function setCount(id, n) {
  const el = $(id);
  if (!el) return;
  el.textContent = n > 0 ? String(n) : "";
  el.classList.toggle("hidden", !(n > 0));
}

function renderPanel() {
  document.body.classList.toggle('leftInspect',!!S.inspector_left&&!detached);
  const open = !!S.panel_open;
  $("panel").classList.toggle("hidden", !open);
  $("panelSash").classList.toggle("hidden", !open);
  $("panelBtn").classList.toggle("active", open);
  const pw = Math.round(Number(S.panel_width) || 380);
  /* Skipped while the sash is held: S.panel_width is the last SAVED width, so writing it mid-drag
     would snap the panel back to where the drag started. */
  if (!panelDragging &&
      document.documentElement.style.getPropertyValue("--panel-w") !== pw + "px")
    document.documentElement.style.setProperty("--panel-w", pw + "px");
  const n = Number(S.panel_revertable) || 0;
  $("revertBtn").disabled = !n;
  $("revertNote").textContent = n ? (n + " revertable turn" + (n === 1 ? "" : "s")) : "";
  /* v1.2.149 (owner): a number means something is running or needs you. Totals like "103 files"
     sat there all day and said nothing, so Files and Context have none. */
  const runs = (a) => (a || []).filter(x => x.running || x.state === "running").length;
  setCount("cShell", runs(S.panel_live) + runs(S.panel_bg));
  /* a plan waiting for your approval */
  setCount("cPlan", (Number(S.plan_chars) || 0) && !(S.todos || []).length ? 1 : 0);
  setCount("cAgents", (S.panel_agents || []).filter(agentActive).length);
  /* Batch D: amber when an agent is waiting on someone (a question, a permission card). */
  $("cAgents").classList.toggle("need", (S.panel_agents || []).some((x) => x.need));
  const sig = panelSignature();
  if (sig === panelSig) return;      // 20 Hz: rebuild only on a real change
  panelSig = sig;
  renderPanelBody();
}

/* ── Context tab (C3 breakdown + S2 tools row) ────────────────────────
   Every number here is an ESTIMATE from the same char/4 heuristic the app uses elsewhere, so all
   four carry '~'. The exact server figure stays the headline number. Nothing on this tab decides
   anything - it is a readout, deliberately separate from the gauge that gates compaction. */
function renderContext() {
  /* Context meter to match the owner's screenshot: a donut for the window, Used / Free /
     "Compacts in" beside it, then each part of the outgoing request with its size AND its share of
     the window, then one stacked bar of the whole.

     Numbers are labelled the way they are earned: the headline figure is what the server reported,
     the segment sizes are the app's char/4 estimates, so they carry a "~" and the note says which
     is which. A donut is drawn with a conic-gradient rather than an SVG so it scales with --fs and
     needs no new dependency. */
  const c = S.ctx_segments || {};
  const used = Number(S.ctx_used) || 0, total = Number(S.ctx_window) || 0;
  const pct = total ? Math.min(100, Math.round(used / total * 100)) : 0;
  const free = Math.max(0, total - used);
  const hot = pct >= 90 ? "full" : pct >= 75 ? "hot" : "";
  const COMPACT_COLORS = ["var(--success)", "var(--accent2)", "var(--warning)", "var(--accent)"];

  let h = '<div class="ctx-top"><div class="donut ' + hot + '" style="--deg:' + (pct * 3.6).toFixed(1)
        + 'deg"><div><b>' + pct + "%</b><span>of " + pK(total) + "</span></div></div>"
        + '<div class="ctx-fig">'
        + '<div class="fig"><span class="dot ok"></span><span class="lab">Used</span>'
        +   '<span class="num">' + pK(used) + "</span></div>"
        + '<div class="fig"><span class="dot"></span><span class="lab">Free</span>'
        +   '<span class="num">' + pK(free) + "</span></div>";
  /* "Compacts in" only when auto-compaction is actually on: ctx_compact_pct is 0 when the setting
     is off, and a row reading "0k" would look like an imminent compaction that will never come. */
  const cp = Number(S.ctx_compact_pct) || 0;
  if (cp > 0 && total > 0) {
    const at = Math.round(total * cp / 100);
    const inTok = Math.max(0, at - used);
    h += '<div class="fig"><span class="dot warn"></span><span class="lab">Compacts in</span>'
       + '<span class="num">' + pK(inTok) + "</span></div>";
  }
  h += "</div></div>";
  /* v1.2.179 (owner, NEXT_UP #1): compact this chat now, whatever the gauge says - the same
     summary the automatic compaction makes. Off while a turn (or a compaction) runs, and when the
     chat has nothing in it yet. */
  h += '<div class="ctx-act"><button class="p-btn" id="compactNow" title="Summarize the older '
     + "part of this chat now, the same way automatic compaction does. The most recent messages "
     + "stay word for word and the originals stay readable in this chat's archive. Stop cancels "
     + 'it."' + ((S.busy || !used) ? " disabled" : "") + ">\u{1F4E6} Compact now</button></div>";

  if (!c.total) {
    h += '<div class="p-empty">No request has been sent in this conversation yet, so there is '
       + "nothing to break down. The split appears after the first turn and refreshes every step."
       + "</div>";
    return h;
  }
  const rows = [
    ["System prompt", c.system, COMPACT_COLORS[2], "Instructions, project brief and system framing"],
    ["Workspace index", c.workspace_index, COMPACT_COLORS[1], "Workspace MEMORY.md included in this request"],
    ["Project index", c.project_index, COMPACT_COLORS[0], "Active project MEMORY.md included in this request"],
    ["Recall", c.recall, COMPACT_COLORS[3], "Automatically retrieved excerpts"],
    ["Latest input", c.current_input, COMPACT_COLORS[2], "Latest user message or follow-up instruction"],
    ["Tools", c.tools, COMPACT_COLORS[3], (c.tools_count || 0) + " tool schemas sent with every request "
     + "- the largest fixed cost, and the one a red chip removes"],
    ["MCP tools", c.mcp, COMPACT_COLORS[1], (c.mcp_count || 0) + " from connected servers"],
    [c.attempts?"History and results":"Messages", c.messages, COMPACT_COLORS[0], "conversation history + this turn's tool results"],
  ];
  h += '<div class="ctx-segs">';
  rows.forEach(function (r) {
    const v = Number(r[1]) || 0;
    if (!v) return;
    const share = total ? (v / total * 100) : 0;
    /* The explanation is a tooltip, not a second line: the screenshot's legend is one clean row per
       part, and the per-row detail ("22 tool schemas ... a red chip removes it") is worth keeping
       without spending a line on it. A test was written for that text, so dropping it would have
       been a silent loss of information. */
    h += '<div class="srow" title="' + pEsc(r[3] || "") + '" style="--sw:' + r[2] + '">'
       + '<span class="dot" style="background:' + r[2] + '"></span>'
       + '<span class="lab">' + pEsc(r[0]) + "</span>"
       + '<span class="num">~' + pK(v) + "</span>"
       + '<span class="pct">' + (share < 10 ? share.toFixed(1) : Math.round(share)) + "%</span></div>";
  });
  h += "</div>";

  /* One bar of the whole request. Widths are relative to the SEGMENT TOTAL, not the window: at a
     159k window a 7k tools block is a 4% sliver that tells you nothing about where the request
     actually goes. The window share is already stated per row above. */
  const segTotal = rows.reduce((a, r) => a + (Number(r[1]) || 0), 0) || 1;
  /* No "All windows" label: the segments are already colour-coded in the rows above and the bar
     below repeats that coding, so the words only cost a line. The figure stays right-aligned. */
  h += '<div class="ctx-all"><span class="num">' + pK(segTotal)
     + '</span></div><div class="stack">'
     + rows.filter(r => Number(r[1]) || 0).map((r) => '<i style="width:'
       + ((Number(r[1]) || 0) / segTotal * 100).toFixed(2) + "%;background:" + r[2]
       + '"></i>').join("") + "</div>";

  h += '<div class="cx-note">Segments are estimates (~) based on four characters per token. Images and provider formatting can change the total.</div>';
  if(c.attempts){
    const fmt=v=>v==null?'unavailable':Number(v).toLocaleString();
    const ms=v=>v==null?'unavailable':v<1?'&lt;1 ms':fmt(v)+' ms';
    h+='<div class="p-card"><b>Latest request</b><div class="cx-note">Step '+fmt(c.step)+' / '+fmt(c.attempts)+' requests / '+fmt(c.retries)+' retries or continuations</div>';
    if(c.elapsed_ms!=null){
      h+='<div class="cx-note">Provider input '+fmt(c.reported_in)+'<br>Provider output '+fmt(c.reported_out)+
         (c.reasoning!=null?'<br>Reasoning tokens '+fmt(c.reasoning):'')+
         '<br>First output '+ms(c.first_ms)+'<br>Streaming span '+ms(c.stream_ms)+'<br>Request time '+ms(c.elapsed_ms)+'</div>';
      h+='<b>Turn so far</b><div class="cx-note">'+ms(c.turn_ms)+' including waits through this response.'+
         (c.reported?'<br>'+fmt(c.turn_in)+' input and '+fmt(c.turn_out)+' output tokens reported across '+fmt(c.reported)+' of '+fmt(c.attempts)+' requests.':'<br>No complete provider usage received.')+
         '<br>Counts cover assistant requests visible to DeskPilot. Repeated input counts again.</div>';
    }else h+='<div class="cx-note">'+(S.busy?'Waiting for usage.':'No final measurement.')+'</div>';
    h+='</div>';
  }
  return h;
}

function diffHtml() {
  const d = panelDiff;
  if (!d) return '<div class="p-empty">Loading changes\u2026</div>';
  let h = "";
  if (d.note) h += '<div class="p-note">' + pEsc(d.note) + "</div>";
  if (d.diff) h += '<pre class="p-diff">' + colorDiff(d.diff) + "</pre>";
  else if (!d.note) h += '<div class="p-note">No differences to show.</div>';
  return h;
}

/* v1.2.149 (owner): each file once, under its folder, newest first. Clicking it opens its changes
   right below; a file changed in several turns offers each one. */
function filesHtml() {
  const rows = S.panel_files || [];
  if (!rows.length)
    return '<div class="p-empty">No files written in this conversation yet. Every file a turn creates '
         + "or edits appears here.</div>";
  const key = (p) => String(p || "").toLowerCase();
  const files = new Map();
  rows.forEach((x) => {
    const k = key(x.path);
    if (!files.has(k)) files.set(k, {top: x, edits: []});
    files.get(k).edits.push(x);
  });
  const all = [...files.values()];
  const q = panelFileQ.trim().toLowerCase();
  const hits = all.filter((g) => !q || key(g.top.path).includes(q));
  const dirs = new Map();
  hits.forEach((g) => {
    const d = g.top.dir || "";
    if (!dirs.has(d)) dirs.set(d, []);
    dirs.get(d).push(g);
  });
  const when = (x) => (x.turn_ts || "").replace("T", " ").slice(5, 16);
  let h = '<div class="fbar"><input class="fq" type="search" placeholder="Find a file" aria-label="Find a file" '
        + 'value="' + pEsc(panelFileQ) + '"><span>' + hits.length + " file" + (hits.length === 1 ? "" : "s")
        + "</span></div>";
  if (!hits.length) h += '<div class="p-empty">No changed file matches that.</div>';
  dirs.forEach((list, d) => {
    h += '<div class="fdir" title="' + pEsc(d) + '">'
       + pEsc(d.split(/[\\/]/).filter(Boolean).slice(-2).join(" \u203a ") || "Files") + "</div>";
    h += list.map((g) => {
      const x = g.top, on = panelSel && key(panelSel.path) === key(x.path);
      /* created in this conversation stays "new", however often it was edited after that */
      const st = x.state !== "deleted" && g.edits.some((e) => e.state === "new") ? "new" : x.state;
      let c = '<div class="p-card fcard' + (on ? " sel" : "") + '" data-turn="' + pEsc(x.turn_id)
        + '" data-path="' + pEsc(x.path) + '" title="' + pEsc(x.path) + '">'
        + '<span class="p-nm">' + pEsc(x.name) + '</span><span class="fmeta">'
        + (g.edits.length > 1 ? g.edits.length + " edits \u00b7 " : "") + pEsc(when(x)) + "</span>"
        + '<span class="p-state ' + pEsc(st) + '">' + pEsc(st) + "</span></div>";
      if (on) {
        c += '<div class="fdetail">';
        if (g.edits.length > 1)
          c += '<div class="fedits">' + g.edits.map((e) => '<button class="fedit'
            + (e.turn_id === panelSel.turn_id ? " on" : "") + '" data-turn="' + pEsc(e.turn_id)
            + '" data-path="' + pEsc(e.path) + '">' + pEsc(when(e) || "earlier") + "</button>").join("") + "</div>";
        c += diffHtml() + "</div>";
      }
      return c;
    }).join("");
  });
  return h;
}

function openFile(turn, path) {
  panelSel = {turn_id: turn, path: path};
  panelDiff = null;
  const mine = panelSel;
  renderPanelBody();
  call("panel_diff", turn, path).then((r) => {
    if (panelSel !== mine) return;          // another file was opened meanwhile
    panelDiff = r || {note: "the app did not answer", state: "error", diff: ""};
    if (panelTab() === "files") renderPanelBody();
  });
}

function colorDiff(t) {
  return String(t).split("\n").map((ln) => {
    const e = pEsc(ln);
    if (ln.startsWith("@@")) return '<span class="hunk">' + e + "</span>";
    if (ln.startsWith("+++") || ln.startsWith("---")) return '<span class="meta">' + e + "</span>";
    if (ln.startsWith("+")) return '<span class="add">' + e + "</span>";
    if (ln.startsWith("-")) return '<span class="del">' + e + "</span>";
    return e;
  }).join("\n");
}

/* C14: the command log. Newest call first, one card per tool result, output fetched on click and
   rendered INLINE under the card it belongs to. The card shows what was asked (the announcing
   tool_call's arguments), whether it came back ERROR, and how big the result was. Duration and exit
   code render only when the tool actually reported them - rows written before `dur` existed show
   neither rather than a 0s or an `Exit 0` that never happened. */
function shellHtml() {
  /* Terminal-style command log (owner's screenshot). Each call is a card whose HEADING is the
     command itself, and clicking it opens exactly what happened: the command echoed after a `$`
     prompt, then its output, then the exit status - the way a real terminal reads.

     Two honesty rules, both enforced by the data layer rather than here:
       - the exit pill renders only when the code is actually known (run_shell, or a trailing
         "[exit code N]" marker). A pill reading "Exit 0" on a tool that never reported a status
         would be a fabricated fact.
       - the duration renders only when the tool row carries one. Rows written before this change
         existed have none, and show no duration rather than a 0s that never happened. */
  const rows = earlierActivity || S.panel_shell || [];
  const live = S.panel_bg || [];
  const reads = (S.panel_reads || []).map(x =>
    '<div class="p-card"><b>' + pEsc(x.state) + '</b> · ' + pEsc(x.label) +
    (x.preview ? '<div class="scmd">' + pEsc(x.preview) + '</div>' : '') + '</div>').join('');
  const commands = (S.panel_commands || []).map(x =>
    '<div class="ssub"><span class="scmd">' + pEsc(x.label) + '</span><span>' +
    pEsc(x.state) + '</span></div>').join("");
  const now = liveHtml();
  if (!commands && !reads && !rows.length && !live.length && !now)
    return '<div class="p-empty">Nothing yet. What the assistant does in this conversation appears '
         + 'here: what is running now at the top, with its output as it arrives, and finished steps '
         + 'below.</div>';
  /* The live section renders when there are rows OR when one of them is open: an open job
     that got reaped has nothing else to answer from, and bgSectionHtml's orphan guard only
     runs if this call happens. (Patch F gated on live.length alone, which made that guard
     unreachable - the click appeared to do nothing.) */
  const bgHtml = (live.length || panelBgSel !== null) ? bgSectionHtml(live) : "";
  const busy = (S.panel_live || []).some(x => x.state === "running");
  const top = (commands ? '<div class="p-card"><b>Command group</b>' + commands + '</div>' : '')
    + (reads ? '<div class="fdir">Local reads</div>' + reads : '') + (now ? '<div class="fdir">' + (busy ? "Running now" : "Just finished") + "</div>" + now : "") + bgHtml;
  if (!rows.length) return top;
  const isBad = (x) => x.state === "error" || (x.rc !== null && x.rc !== undefined && x.rc !== 0);
  const failed = rows.filter(isBad).length;
  const only = panelFailOnly && failed > 0;
  const sum = rows.length + " step" + (rows.length === 1 ? "" : "s") + ", newest first";
  const selIdx = panelShellSel ? Number(panelShellSel.idx) : null;
  const detail = shellDetailHtml();
  const head = rows.filter(x => !only || isBad(x)).map((x) => {
    const sel = selIdx !== null && Number(x.idx) === selIdx;
    const cmd = x.args || x.name;
    const bits = [];
    /* When it ran, first: the log reads newest-first, so the time is the orienting fact and the
       rest is detail. Omitted for rows written before tool messages carried a timestamp. */
    if (x.when) bits.push(x.when);
    if (x.dur !== null && x.dur !== undefined) bits.push("Ran " + shellDur(x.dur));
    bits.push(pK(x.chars) + " out");
    return '<div class="p-card scard' + (sel ? " sel" : "") + (isBad(x) ? " bad" : "")
         + '" data-idx="' + pEsc(x.idx) + '">'
      /* v1.2.149: plain words first ("Read web_ui.html"); the command itself under it */
      + '<div class="scmd' + (x.kind === "shell" ? " shell" : "") + (x.title ? " plain" : "") + '">'
      + pEsc(x.title || cmd) + "</div>"
      + (x.title && x.detail ? '<div class="sdet">' + pEsc(x.detail) + "</div>" : "")
      + '<div class="ssub"><span>' + pEsc(bits.join(" \u00b7 ")) + "</span>"
      + (x.state === "error" && (x.rc === null || x.rc === undefined)
         ? '<span class="xpill n">Failed</span>' : "")
      + (x.rc === null || x.rc === undefined ? ""
         : '<span class="xpill ' + (x.rc === 0 ? "z" : "n") + '">Exit ' + pEsc(x.rc) + "</span>")
      + "</div></div>"
      /* The answer goes immediately after its own command, not at the foot of the list. */
      + (sel ? detail : "");
  }).join("");
  /* A selection whose card has VANISHED still has to answer, or the click reads as doing nothing.
     C10's edit+resend rewinds the message list, so a staged idx can stop existing between the click
     and this repaint; the backend already replies "that entry is no longer in this conversation",
     and that note is all the user gets if it is dropped for want of a card to sit on. */
  const orphan = selIdx !== null && !rows.some(x => Number(x.idx) === selIdx
                                                   && (!only || isBad(x))) ? detail : "";
  const earlier = rows.length >= 60 && rows.at(-1).idx > 0;
  const pages = (earlierActivity ? '<button class="p-btn" data-activity-page="latest">Latest</button>' : '') +
    (earlier ? '<button class="p-btn" data-activity-page="earlier">Older</button>' : '');
  return top + '<div class="ssum sbar"><span>' + pEsc(sum) + "</span>" + pages
    + (failed ? '<button class="sfail' + (only ? " on" : "") + '" aria-pressed="' + only + '">'
        + failed + " failed</button>" : "") + "</div>" + head + orphan;
}

/* Batch 10 (A4): the LIVE section - one card per background command this conversation owns,
   newest first, each with its own stop control.

   State is derived from the row's running/killed/rc rather than a word the backend would
   have to keep in step: "running" is only honest because _bg_tick polls every pump cycle,
   and dur is measured app-side so this view and the `processes` tool cannot disagree. */
function bgState(x) {
  if (x.running) return "running";
  if (x.timed_out) return "timed out";
  if (x.killed) return "stopped";
  return (x.rc === null || x.rc === undefined) ? "gone" : "exit " + x.rc;
}

function bgSectionHtml(live) {
  if (!live.length)
    /* No live rows. Still answer if one is open, or the click that opened it reads as doing
       nothing once the job is reaped. No summary line: "0 background" would be noise. */
    return panelBgSel !== null ? bgDetailHtml() : "";
  const run = live.filter(x => x.running).length;
  const cards = live.map((x) => {
    const on = panelBgSel !== null && String(panelBgSel) === String(x.id);
    const bits = [];
    if (x.dur !== null && x.dur !== undefined)
      bits.push((x.running ? "up " : "ran ") + shellDur(x.dur));
    const n = (x.out_chars || 0) + (x.err_chars || 0);
    if (n) bits.push(pK(n) + " out");
    return '<div class="p-card scard live' + (x.running ? "" : " done") + (on ? " sel" : "")
         + '" data-bgid="' + pEsc(x.id) + '">'
      + '<div class="scmd shell">' + pEsc(x.command) + "</div>"
      + '<div class="ssub"><span><span class="slive">' + pEsc(bgState(x)) + "</span>"
      + (bits.length ? "  \u00b7  " + pEsc(bits.join("  \u00b7  ")) : "") + "</span>"
      + (x.running
         ? '<span class="skill" role="button" tabindex="0" data-bgid="' + pEsc(x.id)
           + '">stop</span>' : "")
      + "</div></div>"
      + (on ? bgDetailHtml() : "");
  }).join("");
  return '<div class="ssum">' + pEsc(live.length + " background"
         + (run ? ", " + run + " running" : "")) + "</div>" + cards
       /* A selected job whose card vanished - reaped, or the chat was switched - still has to
          answer, exactly like an orphaned log card, or the click reads as doing nothing. */
       + (panelBgSel !== null && !live.some(x => String(x.id) === String(panelBgSel))
          ? bgDetailHtml() : "");
}

function bgDetailHtml() {
  if (panelBgSel === null) return "";
  const d = panelBgOut;
  if (!d) return '<div class="sdetail"><div class="p-empty">Loading output\u2026</div></div>';
  let h = '<div class="sdetail"><div class="slog"><span>' + pEsc(d.command || panelBgSel)
        + "  \u00b7  " + pEsc(d.state || "") + "</span>"
        + '<span class="scopy" role="button" tabindex="0">copy</span></div>';
  if (d.note) h += '<div class="p-note">' + pEsc(d.note) + "</div>";
  if (!d.ok && !d.output) return h + "</div>";
  return h + '<pre class="sterm">' + pEsc(d.output || "(no output yet)") + "</pre></div>";
}

/* The opened output for the selected command, or "" when nothing is selected. Rendered by shellHtml()
   directly after the card it belongs to. */
function shellDetailHtml() {
  if (!panelShellSel) return "";
  const d = panelShellOut;
  if (!d) return '<div class="sdetail"><div class="p-empty">Loading output\u2026</div></div>';
  /* The detail header: what ran, how long, and the copy affordance the code blocks already use. */
  const meta = [];
  if (d.name) meta.push(d.name);
  if (d.dur !== null && d.dur !== undefined) meta.push("ran " + shellDur(d.dur));
  if (d.rc !== null && d.rc !== undefined) meta.push("exit " + d.rc);
  let h = '<div class="sdetail"><div class="slog"><span>' + pEsc(meta.join("  \u00b7  ")) + "</span>"
        + '<span class="scopy" role="button" tabindex="0">copy</span></div>';
  if (d.note) return h + '<div class="p-note">' + pEsc(d.note) + "</div></div>";
  /* The terminal block: prompt line first, exactly as it would have appeared on screen. */
  h += '<pre class="sterm">'
     + (d.args ? '<span class="sprompt">$</span> ' + pEsc(d.args) + "\n" : "")
     + pEsc(d.output || "") + "</pre>";
  if (!d.output) h += '<div class="p-note">The tool returned no output.</div>';
  if (d.truncated) h += '<button class="p-btn" data-full-activity>Show full output</button>';
  return h + "</div>";
}

/* 27s / 4m 12s / 1h 3m - the photo's "Ran 27s" shape, without pretending a sub-second call took a
   whole second. */
function shellDur(s) {
  const n = Number(s) || 0;
  if (n < 1) return "<1s";
  if (n < 60) return (n < 10 ? n.toFixed(1).replace(/\.0$/, "") : Math.round(n)) + "s";
  const m = Math.floor(n / 60), r = Math.round(n % 60);
  if (m < 60) return m + "m" + (r ? " " + r + "s" : "");
  return Math.floor(m / 60) + "h " + (m % 60) + "m";
}

/* ══ Batch 11: the LIVE tab ═══════════════════════════════════════════════
   Output from the command running RIGHT NOW, appended as it arrives.

   Why this exists: _run_cancellable already streams (reader threads read1() into capped lists
   while the poll loop ticks), so the bytes are in memory the whole run and nothing published them.
   The transcript never showed them either - it inserts "Running…" once and replaces it when the
   tool returns. This is the first place in the app where tool output appears as it happens.

   Two rules shape everything below:
   - Output NEVER rides chrome. The chrome row carries a byte COUNT; the bytes come from
     panel_live_output as a DELTA, and only while a card is open on this tab. A 400 KB command
     costs 400 KB total, not 400 KB per push at 20 Hz.
   - Only run_shell, run_javascript and generate_local_image stream. Everything else returns in one
     piece, so the empty state has to say that rather than look broken. */
var panelLiveSel = null;      // id of the card whose tail is open
var panelLiveOut = {};        // id -> {text, next, state, note, rc}
var panelLiveFollow = {};     // id -> bool, auto-scroll (default true)
var panelLiveScroll = 0;      // restored when follow is OFF, since a repaint replaces innerHTML
var panelLiveBusy = {};       // id -> true while a fetch is in flight (no overlapping requests)
var panelLiveTimer = null;
var panelLiveAuto = null;     // id of the card that opened by itself
var panelLiveDismissed = {};  // id -> true when the user collapsed it: never auto-reopen that one
var panelLiveSettled = {};    // id -> true once a fetch has reported the command FINISHED
var LIVE_POLL_MS = 400;       // ~2.5 rows/s of tail updates; the pump is 20 Hz, this need not be

/* Batch 11: the running command opens itself. A tab whose whole purpose is "watch it happen" must not
   start as a list of collapsed rows you have to click before anything is live - and the backend
   cannot do this, because which card is open is page state. */
function autoExpandLive() {
  if ((S.panel_live || []).some(x => x.state === "background" && String(x.id) === panelLiveSel)) {
    panelLiveSel = panelLiveAuto = null;
    liveStop();
  }
  /* Bail if ANY card is open, not just if the running one is. A first draft only skipped when the
     SAME id was open, so clicking a finished card while a command ran had auto-expand yank the
     selection back to the running one on the next push - the user could never read a finished
     command while something else was running. Opening a card is the user taking control; the
     default only applies while nothing is open. */
  const rows = S.panel_live || [];
  if (panelShellSel || panelBgSel !== null) return;       // reading an older command, same tab now
  if (panelLiveSel !== null) {
    /* ... except one that opened by itself and has finished: the next command takes its place */
    const cur = rows.find(x => String(x.id) === String(panelLiveSel));
    if (panelLiveAuto !== String(panelLiveSel) || (cur && cur.state === "running")) return;
  }
  const run = rows.filter(x => x.state === "running");
  if (!run.length) return;              // finished rows stay closed; only what is LIVE opens
  const id = String(run[0].id);         // rows arrive newest-first
  if (panelLiveDismissed[id]) return;   // the user collapsed THIS one deliberately; respect it
  panelLiveSel = panelLiveAuto = id;
  panelLiveScroll = 0;
  if (!panelLiveOut[id]) panelLiveOut[id] = null;
}

function liveState(x) {
  if (x.state === "running") return "running";
  if (x.state === "killed") return "stopped";
  if (x.state === "background") return "moved";
  if (x.state === "gone") return "gone";
  return (x.rc === null || x.rc === undefined) ? "done" : "exit " + x.rc;
}

function liveFollowOn(id) {
  // Default ON: a firehose you have to scroll manually is not a live view.
  return panelLiveFollow[id] !== false;
}

/* v1.2.149: the top of the Activity tab. Finished commands are in the list below it, so here only
   what is running, and the card you still have open. */
function liveHtml() {
  const isSel = (x) => panelLiveSel !== null && String(panelLiveSel) === String(x.id);
  const rows = (S.panel_live || []).filter(x => x.state === "running" || isSel(x));
  /* an open card whose row vanished must still answer */
  if (!rows.some(isSel) && panelLiveSel !== null) return liveDetailHtml() + rows.map(liveCard).join("");
  return rows.map(liveCard).join("");
}

function moveCommand(x) {
  if (x.state !== "running" || !x.move) return "";
  if (x.move === "full" || x.move === "requested")
    return '<div class="lv-idle">' + (x.move === "full"
      ? "Waiting for a free background slot…" : "Moving to background…") + '</div>';
  return '<div class="lv-bar"><button data-move-live="' + pEsc(x.id) + '">Move to background</button></div>'
    + '<div class="lv-idle">' + (x.move === "always" ? 'Sending a message also moves long commands. ' : '')
    + 'Keeps the original timeout. Use Stop All to cancel background work.</div>';
}

function liveCard(x) {
  const on = panelLiveSel !== null && String(panelLiveSel) === String(x.id);
  const bits = [shellDur(x.elapsed || 0)];
  if (x.bytes) bits.push(pK(x.bytes) + " out");
  return '<div class="lv-card' + (x.state === "running" ? " run" : "") + '" data-lvid="' + pEsc(x.id) + '">'
    + '<div class="lv-head" role="button" tabindex="0" data-lvid="' + pEsc(x.id) + '">'
    + '<span class="lv-cmd">' + pEsc(x.summary || x.name) + "</span>"
    + '<span class="lv-pill ' + pEsc(x.state) + '">' + pEsc(liveState(x)) + "</span>"
    + '<span class="lv-pill">' + pEsc(bits.join(" \u00b7 ")) + "</span></div>"
    + moveCommand(x) + (on ? liveDetailHtml() : "") + "</div>";
}

function liveDetailHtml() {
  if (panelLiveSel === null) return "";
  const d = panelLiveOut[panelLiveSel];
  const follow = liveFollowOn(panelLiveSel);
  let h = '<div class="lv-body">'
        + '<div class="lv-bar">'
        + '<button data-livefollow="' + pEsc(panelLiveSel) + '" class="' + (follow ? "on" : "")
        + '">' + (follow ? "following" : "follow") + "</button>"
        + '<span>' + (d ? pEsc(pK((d.next || 0)) + " captured") : "loading\u2026") + "</span>"
        + '<span style="flex:1 1 auto"></span>'
        + '<span class="scopy" role="button" tabindex="0">copy</span></div>';
  if (!d) return h + '<pre class="lv-tail"></pre></div>';
  if (d.note) h += '<div class="lv-note">' + pEsc(d.note) + "</div>";
  /* No data-autoscroll marker: liveAttach() decides from liveFollowOn(), and a second source of
     truth for the same fact is how a flag ends up read by nothing while looking load-bearing. */
  h += '<pre class="lv-tail">'
     + pEsc(d.text || "(no output yet)") + "</pre>";
  /* An empty RUNNING card is ambiguous: it can mean "quiet" or "nothing has reached us". Say
     which, because the difference is the OS pipe, not the panel. Python children now run with
     PYTHONUNBUFFERED (see _child_env) so they stream line by line; a cmd built-in, git or node
     still hands bytes over in blocks or at exit, and no display change can make that earlier.
     Own class, deliberately NOT .lv-note: the tests read the FIRST .lv-note for the backend's
     truncation message, and sharing the class would let this line mask it. */
  if (d.state === "running" && !(d.text || "").trim())
    h += '<div class="lv-idle">waiting for output \u2014 some commands buffer until they finish</div>';
  return h + "</div>";
}

/* Wire the open card, and start/stop the poll. Called after every panel repaint, because the panel
   body is replaced wholesale each time - so handlers must be re-bound and the scroll position
   restored from panelLiveScroll rather than trusted to survive the swap. */
function liveAttach() {
  const body = $("panelBody");
  if (!body) { liveStop(); return; }
  body.querySelectorAll(".lv-head").forEach((el) => {
    el.onclick = (e) => {
      if (e.target && e.target.closest && e.target.closest("button,span[role=button]")) return;
      liveOpen(el.dataset.lvid);
    };
  });
  body.querySelectorAll("[data-livefollow]").forEach((b) => {
    b.onclick = (e) => {
      e.stopPropagation();
      const id = b.dataset.livefollow;
      panelLiveFollow[id] = !liveFollowOn(id);
      renderPanelBody();
    };
  });
  /* No copy handler here on purpose. The panel body already has ONE delegated .scopy handler
     (see $("panelBody").onclick) that serves Shell, Agents and now Live; my first draft bound a
     second one here calling copyText(), a function that does not exist, so clicking copy would have
     thrown ReferenceError. Extending the existing handler is also what its own comment prescribed. */
  const tail = body.querySelector(".lv-tail");
  if (tail) {
    /* Position first, then bind, and ignore the scroll events the positioning itself fires. Without
       the guard, restoring a saved offset would look like a user gesture and switch following off on
       every repaint. */
    let programmatic = true;
    if (liveFollowOn(panelLiveSel)) tail.scrollTop = tail.scrollHeight;
    else tail.scrollTop = panelLiveScroll;
    panelLiveScroll = tail.scrollTop;
    tail.onscroll = () => {
      if (programmatic) return;
      /* A scroll event is dispatched at the NEXT RENDERING OPPORTUNITY, not synchronously, so it
         can arrive after the setTimeout(0) above has already cleared `programmatic` - and after a
         panel repaint replaced this very element (the body is rewritten wholesale on every push).
         The closure still points at the OLD node, and a detached element reports scrollTop 0 while
         panelLiveScroll holds the NEW node's large value, so the comparison below reads as "the
         user dragged up" and silently turns following OFF with no user gesture at all.
         Measured (_scratch/_detached_scroll.py): nodeDetachedWhenItFired True,
         scrollTopSeenByHandler 0, panelLiveScroll 1500 -> up true. That is the ~1-in-8 flake in
         test_live_render.py's "following is ON by default", and it is a real product bug: long
         output switching follow off by itself. Returning early also keeps panelLiveScroll from
         being clobbered to 0 a few lines below. */
      if (!tail.isConnected) return;
      const up = tail.scrollTop < panelLiveScroll - 8;   // a deliberate drag, not rounding
      panelLiveScroll = tail.scrollTop;
      /* SOW 11c: auto-scroll must not fight a user who scrolled up to read. The next chunk would
         yank them back to the bottom, so that gesture turns following off - and the button is
         updated in place rather than by a repaint, which would reset the scroll we just honoured. */
      if (up && liveFollowOn(panelLiveSel)) {
        panelLiveFollow[panelLiveSel] = false;
        const b = body.querySelector("[data-livefollow]");
        if (b) { b.classList.remove("on"); b.textContent = "follow"; }
      }
    };
    setTimeout(() => { programmatic = false; }, 0);
  }
  liveTick();
}

function liveOpen(id) {
  if (panelLiveSel !== null && String(panelLiveSel) === String(id)) {
    /* Collapsing the running card is a deliberate dismissal. Without recording it, the next chrome
       push (every ~50 ms while a command runs) would auto-expand it again and the card would be
       impossible to close - auto-expand fighting the user is the same mistake as auto-scroll
       yanking them back up, which is why follow has its own toggle. */
    panelLiveDismissed[String(id)] = true;
    panelLiveSel = null;
  }
  else {
    panelLiveAuto = null;                    // opened by hand: it stays until closed by hand
    delete panelLiveDismissed[String(id)];   // reopened: auto-expand may claim it again later

    panelLiveSel = id;
    panelLiveScroll = 0;
    if (!panelLiveOut[id]) panelLiveOut[id] = null;
  }
  /* One detail open at a time, across all three tabs that have one. The copy control resolves its
     target with a single querySelector on the panel body, so two open details would make it copy
     whichever happens to come first in the DOM - a wrong-clipboard bug that looks like a random one.
     panelShellSel/panelBgSel are objects/ids compared with String(), so null is the only "closed". */
  if (panelLiveSel !== null) { panelShellSel = null; panelBgSel = null; }
  renderPanelBody();
}

function liveTick() {
  /* Poll ONLY while: this tab is showing, a card is open, and that command is still running. Any
     other combination has nothing new to fetch, so the tab costs zero bridge calls when idle. */
  const rows = S.panel_live || [];
  const sel = panelLiveSel === null ? null
    : rows.find(x => String(x.id) === String(panelLiveSel));
  /* Fetch while: this tab is showing, a card is open, and nothing is in flight; AND at least one of
     - nothing has been fetched yet (a FINISHED card must still be filled: batch 11 keeps finished
       rows so you can read what a command did, and gating on state === "running" alone left them
       sitting on "loading…" forever - the row was kept, its output was not),
     - the command is still running (the tail itself),
     - it has just finished and we have not drained yet.

     That third term is not redundant with the second. The last chunk a process writes lands after
     the final poll, so stopping the instant chrome reports "ok" would permanently hide the tail of
     every command - often the error line - and the truncation note would never arrive either. One
     extra fetch drains it, then `settled` ends the loop, so a finished card costs exactly two calls
     and an idle tab still costs zero. */
  const loaded = panelLiveOut[panelLiveSel] != null;
  const want = panelTab() === "shell" && !!sel && !panelLiveBusy[panelLiveSel]
            && (!loaded || sel.state === "running" || !panelLiveSettled[panelLiveSel]);
  if (!want) { liveStop(); return; }
  if (panelLiveTimer) return;
  panelLiveTimer = setTimeout(() => { panelLiveTimer = null; liveFetch(); }, LIVE_POLL_MS);
}

function liveStop() {
  if (panelLiveTimer) { clearTimeout(panelLiveTimer); panelLiveTimer = null; }
}

function liveFetch() {
  const id = panelLiveSel;
  if (id === null) return;
  const d = panelLiveOut[id] || { text: "", next: 0, state: "", note: "" };
  panelLiveBusy[id] = true;
  call("panel_live_output", String(id), d.next || 0).then((r) => {
    panelLiveBusy[id] = false;
    if (!r || !r.ok) {
      panelLiveOut[id] = { text: d.text, next: d.next || 0, state: (r && r.state) || "gone",
                           note: (r && r.note) || "output no longer available" };
      liveStop();
      return;
    }
    /* Append the DELTA. Replacing the text would re-send everything each poll; dropping the
       append would make the tab lie about what the command produced. */
    panelLiveOut[id] = { text: d.text + (r.output || ""), next: r.next || d.next || 0,
                         state: r.state, note: r.note || "", rc: r.rc };
    /* Only a response that says the command is over ends the poll. Keyed on the RESPONSE rather
       than on chrome's row state, because chrome may report the finish a push before this fetch
       returns - the drain has to be counted from what we actually received. */
    if (r.state && r.state !== "running") panelLiveSettled[id] = true;
    renderPanelBody();
  });
}

/* Test seam: top-level `var` is a window property, so the browser suite can read the poll state
   without reaching into closures (a top-level `const` would NOT be visible on window). */
function liveDebug() {
  return { sel: panelLiveSel, timer: !!panelLiveTimer, busy: Object.keys(panelLiveBusy),
           dismissed: Object.keys(panelLiveDismissed),
           settled: Object.keys(panelLiveSettled),
           loaded: Object.keys(panelLiveOut).map(k => panelLiveOut[k] != null),
           bytes: Object.keys(panelLiveOut).map(k => (panelLiveOut[k] || {}).next || 0) };
}

let panelPlan = null;          // the fetched {doc, steps, todos}, or null while loading
let panelPlanKey = "";         // what panelPlan was fetched FOR, so a repaint does not refetch

/* Batch 7 (A1 + A2): the plan and its checklist.

   Read-only by design. The model owns the list - it seeds it on approval and ticks it
   with todo_write - so a checkbox the user could click would be a second writer with no
   path back into the conversation, and the next todo_write would silently overwrite the
   edit. If a step is wrong, the user says so in chat and the model rewrites it.

   The plan text is shown as ESCAPED pre-wrap, not rendered markdown: Python owns
   markdown in this app (the transcript renderer is the only parser, and the parity tests
   enforce that), so a JS-side parser here would be a second implementation free to
   disagree with the first. A plan is a short list; pre-wrap reads fine.

   The doc is fetched on demand rather than shipped in chrome, because this pane repaints
   at up to 20 Hz and a plan can be 20 KB - the same reason C14 pages command output in
   one card at a time. */
function planHtml() {
  const todos = S.todos || [];
  const chars = Number(S.plan_chars) || 0;
  /* Keyed on the CHAT too: switching conversations has to invalidate a fetched plan,
     or the pane shows the previous chat's document under the new chat's title. */
  /* S.current, NOT S.id. There is no top-level "id" in the chrome payload - the only id is
     per-row inside S.chats - so S.id was always undefined and the first segment of this key
     was always "". Verified by calling the real _chrome_state(): its keys include `current`
     and no `id`. The other two segments happen to differ between chats, which is why the
     symptom was intermittent rather than constant, and why reading the line alone was not
     enough to call it. */
  const key = (S.current || "") + ":" + chars + ":" + (S.plan_title || "");
  if (chars && panelPlanKey !== key) {
    panelPlanKey = key;
    panelPlan = null;
    call("panel_plan").then((r) => {
      panelPlan = r || {note: "the app did not answer"};
      if (panelTab() === "plan") renderPanelBody();
    });
  }
  let h = S.plan
    ? '<div class="pl-mode">Plan mode is ON. The assistant can read, research and draft, '
      + 'but every tool that would change something is refused until you approve the plan.</div>'
    : '';
  if (!chars && !todos.length) {
    h += '<div class="p-empty">No plan yet. Turn on the Plan toggle (or ask the assistant to '
      + 'plan first) and the draft it writes appears here, with the checklist it becomes once '
      + 'you approve it.</div>';
    return h;
  }
  /* v1.2.149 (owner): how far along first, then the steps still to do with the current one marked.
     Finished steps and the plan's full text fold away; an unapproved plan is shown, it is yours
     to read. */
  const done = todos.filter((t) => t.done).length, next = todos.findIndex((t) => !t.done);
  const more = (what, open, label) => '<button class="pl-more" data-more="' + what + '" aria-expanded="'
    + open + '">' + (open ? "\u25be " : "\u25b8 ") + pEsc(label) + "</button>";
  const asks = Object.fromEntries(S.keep?.asks || []);
  const step = (t, i) => '<div class="pl-item' + (t.done ? ' done' : (i === next ? ' now' : '')) + '">'
    + '<span class="tick">' + (t.done ? '\u2713' : (i === next ? '\u25b6' : '\u25cb')) + '</span>'
    + '<span class="txt">' + pEsc(t.text) + (asks[t.text] ? '<div class="p-note">Needs you: ' + pEsc(asks[t.text]) + '</div>' : '')
    + '</span></div>';
  if (todos.length) {
    h += '<div class="pl-head"><span class="pl-title">' + pEsc(S.plan_title || "Checklist")
      + '</span><span class="pl-sub">' + done + ' of ' + todos.length + ' done</span></div>'
      + '<div class="pl-bar"><i style="width:' + Math.round(done / todos.length * 100) + '%"></i></div>';
    h += todos.map((t, i) => t.done ? "" : step(t, i)).join("");
    if (done) {
      h += more("done", panelPlanDone, done + " finished step" + (done === 1 ? "" : "s"));
      if (panelPlanDone) h += todos.map((t, i) => t.done ? step(t, i) : "").join("");
    }
  } else {
    h += '<div class="pl-head"><span class="pl-title">' + pEsc(S.plan_title || "Plan") + '</span></div>'
      + '<div class="p-note">Not approved yet. The assistant asks for your OK when the plan is '
      + 'ready, and the steps then become a checklist here.</div>';
  }
  if (chars) {
    const open = panelPlanDoc === null ? !todos.length : panelPlanDoc;
    h += more("doc", open, "Full plan");
    if (open) {
      if (!panelPlan) h += '<div class="p-note">Loading plan\u2026</div>';
      else if (panelPlan.note) h += '<div class="p-note">' + pEsc(panelPlan.note) + '</div>';
      else h += '<div class="pl-doc">' + pEsc(panelPlan.doc || "") + '</div>';
    }
  }
  return h;
}

let panelAgentSel = null;    // {id} of the run whose report is open
let panelAgentFin = false;   // v1.2.148: the Finished list is unfolded
let panelAgentOut = null;    // the fetched {report, note}, or null while loading
/* Agent-team Batch F: the open agent's Changes view, fetched on demand (never polled):
   {id, loading, data, open} - `open` remembers expanded files across repaints. */
let panelAgentChg = null;
/* Agent-team Batch C: the open agent's TRANSCRIPT. Fetched as a delta (entries after `next`)
   and polled only while its card is open, this tab is visible and the agent is still working -
   an idle tab costs nothing, exactly like the Live tab. `open` remembers which drawers the user
   expanded, because every repaint rebuilds the card's HTML. */
var panelAgentLog = null;    // {id, entries, next, first, live, state, note, loaded, open}
var panelAgentTimer = null;
var panelAgentBusy = false;
/* Batch D: what the user is typing to an agent. Kept here, not only in the textarea, because a
   poll that brings news rebuilds the card's HTML - and must not eat a half-written message. */
var panelAgentDraft = {id: "", text: ""};
const AGENT_POLL_MS = 1000;
const AGENT_VIEW_KEEP = 300; // matches the app's in-memory tail

function agentLogReset(id) {
  panelAgentLog = {id: id, entries: [], next: 0, first: 1, live: false, state: "",
                   note: "", loaded: false, open: {}};
  agentStop();
}

function agentStop() {
  if (panelAgentTimer) { clearTimeout(panelAgentTimer); panelAgentTimer = null; }
}

/* Batch D: an idle agent can become busy again without this window doing anything (the lead
   gives it a follow-up), so "live" is also read off its roster row, which every push refreshes. */
const AGENT_BUSY_STATES = ["running", "queued", "waiting_on_lead", "waiting_permission"];
function agentRowLive(id) {
  return (S.panel_agents || []).some((x) => x.id === id && AGENT_BUSY_STATES.indexOf(x.state) >= 0);
}

/* SOW H6: an IDLE agent whose work is being reviewed - keep polling until the review ends, so
   its findings appear without the user re-opening the card. */
function agentReviewing(L) {
  return !!(L && ((L.review && L.review.state === "reviewing")
    || (S.panel_agents || []).some((x) => x.id === L.id && /^reviewing/.test(x.review || ""))));
}

function agentSchedule() {
  const L = panelAgentLog;
  const want = L && panelAgentSel && panelAgentSel.id === L.id
    && panelTab() === "agents" && (L.live || agentRowLive(L.id) || agentReviewing(L))
    && !panelAgentBusy;
  if (!want) { agentStop(); return; }
  if (panelAgentTimer) return;
  panelAgentTimer = setTimeout(() => { panelAgentTimer = null; agentFetch(); }, AGENT_POLL_MS);
}

function agentFetch() {
  const L = panelAgentLog;
  if (!L) return;
  const id = L.id;
  panelAgentBusy = true;
  call("panel_agent_transcript", id, L.next || 0).then((r) => {
    panelAgentBusy = false;
    if (panelAgentLog !== L || panelAgentLog.id !== id) { agentSchedule(); return; }
    const wasLive = L.live, wasLoaded = L.loaded, wasState = L.state;
    L.loaded = true;
    if (!r || !r.ok) {
      L.live = false;
      L.note = (r && r.note) || "the transcript is not available";
      if (!wasLoaded || L.note) renderPanelBody();
      return;
    }
    /* Append the DELTA, keep the newest AGENT_VIEW_KEEP. Replacing would resend everything per
       poll; not trimming would grow the page without bound on a long-running agent. */
    if (r.entries && r.entries.length) {
      L.entries = L.entries.concat(r.entries);
      if (L.entries.length > AGENT_VIEW_KEEP) L.entries = L.entries.slice(-AGENT_VIEW_KEEP);
    }
    L.next = r.next || L.next || 0;
    L.first = L.entries.length ? L.entries[0].seq : (r.first || 1);
    L.live = !!r.live; L.state = r.state || ""; L.note = r.note || "";
    L.commandStatus = r.command_status || "";
    L.meta = {activity: r.activity || "", steps: r.steps || 0, calls: r.calls || 0,
              tokens: r.tokens || 0, elapsed: r.elapsed};
    /* Batch D: the pending card and which controls apply. Only a registered agent sends these;
       a run read back from its file after a restart has none, so its window shows no controls. */
    const wasPend = JSON.stringify([L.question || "", L.perm || null, L.hung || ""]);
    L.question = r.question || ""; L.perm = r.perm || null;
    L.canMsg = !!r.can_message; L.canStop = !!r.can_stop; L.canRetire = !!r.can_retire;
    L.ws = r.workspace || ""; L.taskNo = r.task_no || 0;
    /* Batch E: the hung flag (a reason, never a kill) and the restart control - a row read back
       after an app restart sends can_restart too, so an interrupted agent can be run again. */
    L.hung = r.hung || ""; L.canRestart = !!r.can_restart; L.restartedTo = r.restarted_to || "";
    L.rowNote = r.row_note || "";
    /* SOW H6: the Review section. When a review ENDS, its findings were appended to the report
       after the report was fetched, so the report is fetched again. */
    const wasRev = JSON.stringify(L.review || null);
    L.review = r.review || null;
    const revChanged = wasLoaded && wasRev !== JSON.stringify(L.review);
    if (revChanged && L.review && L.review.state !== "reviewing" && !L.live
        && panelAgentSel && panelAgentSel.id === id) {
      call("panel_agent_report", id).then((rr) => {
        if (panelAgentSel && panelAgentSel.id === id) {
          panelAgentOut = rr || {note: "the app did not answer"};
          if (panelTab() === "agents") renderPanelBody();
        }
      });
    }
    const pendChanged = wasPend !== JSON.stringify([L.question, L.perm, L.hung]);
    /* Repaint ONLY on change - new entries, a state change, or the first load. A poll that
       brings nothing costs one bridge call and no DOM work (the pump-cost rule). */
    if (r.changed || !wasLoaded || wasState !== L.state || wasLive !== L.live || pendChanged
        || revChanged) {
      if (wasLive && !L.live && panelAgentSel && panelAgentSel.id === id) {
        /* It just finished: the report exists now, so fetch it once. */
        call("panel_agent_report", id).then((rr) => {
          if (panelAgentSel && panelAgentSel.id === id) {
            panelAgentOut = rr || {note: "the app did not answer"};
          if (panelTab() === "agents") renderPanelBody();
          }
        });
      }
      renderPanelBody();
    } else {
      // A quiet command can run for minutes. Update just the two text nodes
      // using the normal transcript poll, preserving scroll, selection and focus.
      const status = $("agentCommandStatus"), elapsed = $("agentTaskElapsed");
      if (status && status.textContent !== L.commandStatus) {
        status.textContent = L.commandStatus;
        status.hidden = !L.commandStatus;
      }
      if (elapsed && typeof r.elapsed === "number") {
        const text = "Task " + shellDur(Math.floor(r.elapsed));
        if (elapsed.textContent !== text) elapsed.textContent = text;
      }
    }
    agentSchedule();
  });
}

/* SOW 2026-12-06 H6: the Review section - the review agents are listed UNDER the agent whose
   changes they read (they are not team members), each with what it found and its own bill. The
   findings themselves are the review part of the report, shown here on their own. */
/* at work, waiting for someone, or being reviewed: what the Agents tab shows unfolded, and counts */
/* Commands of this chat that run in the background, and whether anybody works besides the turn itself. */
function commandsRunning() {
  return (S.panel_bg || []).filter(x => x.running || x.state === "running").length;
}
function othersAtWork() {
  return !!S.workflow || (S.panel_agents || []).some(agentActive)
    || (S.live || []).some(r => r.chat === S.current);                    // such as handoff notes, which no turn is running for
}
function agentActive(x) {
  return !!(x.live || x.hung || x.need || x.state === 'running' || x.state === 'queued'
    || x.state === 'waiting_on_lead' || x.state === 'waiting_permission'
    || /^reviewing/.test(x.review || ''));
}

/* green only when every reviewer checked everything and found nothing */
function revCls(b) {
  b = b || '';                   /* "clean", "partial" and "1 of 2" are from chats before 1.3.0 */
  return / \(| of |reviewing|failed|cancelled|partial|incomplete/.test(b) ? ' run' : (/^(no findings$|clean)/.test(b) ? ' clean' : ' find');
}
function agentReviewHtml(L) {
  const R = L && L.review;
  if (!R) return '';
  let h = '<div class="areview"><div class="ahead"><span class="pl-title">Review'
    + (R.round ? ' (round ' + R.round + ')' : '') + '</span><span class="arev'
    + revCls(R.badge) + '">'
    + pEsc(R.badge || '') + '</span></div>';
  h += (R.reviewers || []).map((v) => '<div class="arv' + (v.failed ? ' bad' : '') + '">'
    + '<b>' + pEsc(v.name) + '</b>' + (v.where ? ' <span class="achk">(' + pEsc(v.where) + ')</span>' : '')
    + ' - ' + pEsc(v.result || (R.state === 'reviewing' ? 'reading…' : 'no answer'))
    + (v.spend ? ' <span class="achk">· ' + pEsc(v.spend) + '</span>' : '') + '</div>').join('');
  if (R.note) h += '<div class="p-note">' + pEsc(R.note) + '</div>';
  if (R.state === 'reviewing') {
    h += '<div class="p-note">The assistant hears about this work when the review ends.</div>';
  } else if (R.text) {
    h += '<div class="al-pre arvtxt">' + pEsc(R.text) + '</div>';
  }
  return h + '</div>';
}

/* Agent-team Batch F: the Changes view. Fetched on demand when the user clicks Changes (an agent's
   diff can be large, so it is never pushed or polled); clicking again closes it. */
function agentChangesHtml(x) {
  const C = panelAgentChg;
  if (!C || C.id !== x.id) return '';
  if (C.loading) return '<div class="achg"><div class="p-note">Reading its changes…</div></div>';
  const r = C.data || {};
  if (!r.ok) return '<div class="achg"><div class="p-note">' + pEsc(r.note || 'no changes available')
    + '</div></div>';
  let h = '<div class="achg"><div class="ahead"><span class="pl-title">Changes</span>'
    + '<span class="asub">into ' + pEsc(r.base || '') + '</span></div>';
  const files = r.files || [];
  if (!files.length) return h + '<div class="p-note">' + pEsc(r.note || 'no changes') + '</div></div>';
  h += files.map((f) => {
    const st = f.status || '';
    const ready = st === 'ready', bad = st.indexOf('refused') === 0;
    /* a deletion is never part of "Apply all": it gets its own button, named for what it does */
    const del = f.kind === 'deleted' && st.indexOf('name it') >= 0;
    return '<details class="achf" data-rel="' + pEsc(f.rel) + '"' + (C.open[f.rel] ? ' open' : '')
      + '><summary><span class="achk' + (ready ? ' ok' : (bad ? ' bad' : '')) + '">'
      + pEsc(ready ? 'ready' : (del ? 'deleted by the agent' : st)) + '</span> ' + pEsc(f.rel)
      + ' <span class="asub">[' + pEsc(f.kind || '') + ']</span>'
      + (ready ? ' <button class="abtn" data-apply="' + pEsc(f.rel) + '">Apply</button>' : '')
      + (del ? ' <button class="abtn danger" data-apply="' + pEsc(f.rel) + '">Delete it too</button>' : '')
      + '</summary>' + (f.diff ? '<pre class="al-pre">' + pEsc(f.diff) + '</pre>' : '') + '</details>';
  }).join('');
  if (r.summary) h += '<div class="p-note">' + pEsc(r.summary) + '</div>';
  h += '<div class="actl">' + (r.ready ? '<button class="abtn go" data-apply="*">Apply ' + r.ready
    + ' ready file' + (r.ready === 1 ? '' : 's') + '</button>' : '')
    + '<span class="p-note">A refused file changed in the real tree after the agent’s copy was '
    + 'taken - it is never overwritten. A deleted file is applied only from its own Apply.</span></div>';
  return h + '</div>';
}

function agentChanges(id) {
  if (panelAgentChg && panelAgentChg.id === id && !panelAgentChg.loading) {
    panelAgentChg = null;                      // second click closes it
    renderPanelBody();
    return;
  }
  panelAgentChg = {id: id, loading: true, data: null, open: {}};
  renderPanelBody();
  call("panel_agent_changes", id).then((r) => {
    if (!panelAgentChg || panelAgentChg.id !== id) return;
    panelAgentChg.loading = false;
    panelAgentChg.data = r || {ok: false, note: "the app did not answer"};
    if (panelTab() === "agents") renderPanelBody();
  });
}

function agentApply(id, which) {
  const r = panelAgentChg && panelAgentChg.id === id ? panelAgentChg.data : null;
  if (!r || !r.ok) return;
  const files = which === "*" ? null : [which];
  const n = files ? 1 : (r.ready || 0);
  if (!window.confirm("Apply " + (files ? which : n + " file" + (n === 1 ? "" : "s"))
      + " from this agent into\n" + (r.base || "the real project") + " ?\n\nThe real file"
      + (n === 1 ? " is" : "s are") + " overwritten. A file that changed since the agent's copy "
      + "is refused, not overwritten.")) return;
  call("panel_agent_apply", id, files).then((res) => {
    toast(((res && res.note) || "the app did not answer").split("\n")[0]);
    if (panelAgentChg && panelAgentChg.id === id) { panelAgentChg = null; agentChanges(id); }
  });
}

/* Batch D (D4): send what the user typed to the open agent. The app decides what it means - a
   follow-up task if the agent is idle, a redirect if it is working, the answer if it asked - and
   says so; that sentence is the toast, so the user learns what happened in the agent's terms. */
function agentSend() {
  if (!panelAgentSel) return;
  const ta = $("panelBody").querySelector(".acomp textarea");
  const text = (ta ? ta.value : "").trim();
  if (!text) return;
  const id = panelAgentSel.id;
  const btn = $("panelBody").querySelector(".asend");
  if (btn) btn.disabled = true;
  call("panel_agent_message", id, text).then((r) => {
    if (r && r.ok) {
      if (panelAgentDraft.id === id) panelAgentDraft = {id: "", text: ""};
      const t2 = $("panelBody").querySelector(".acomp textarea");
      if (t2 && panelAgentSel && panelAgentSel.id === id) t2.value = "";
      toast(r.note || "Sent");
      agentFetch();
    } else {
      toast("Not sent: " + ((r && r.note) || "the app did not answer"));
      if (btn) btn.disabled = false;
    }
  });
}

function agentShort(s, n) {
  s = String(s || "").replace(/\s+/g, " ").trim();
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

function agentTok(n) {
  n = Number(n) || 0;
  return n >= 1000 ? (Math.round(n / 100) / 10) + "k tok" : n + " tok";
}

/* The transcript, in the same order the agent lived it: brief (collapsed), task, each reply,
   each tool call WITH its result in one drawer, errors, and how it ended. Escaped pre-wrap text,
   the panel's rule for model output (Python owns markdown; a JS parser would be a second one). */
function alogHtml() {
  const L = panelAgentLog;
  if (!L) return "";
  let h = '<div class="ahead"><span class="pl-title">Transcript</span><span class="pl-sub">'
    + (L.live ? "live" : "") + '</span></div>';
  if (!L.loaded) return h + '<div class="p-note">Loading transcript…</div>';
  if (!L.entries.length) {
    return h + '<div class="p-note">' + pEsc(L.note || (L.live ? "Starting…"
      : "Nothing was recorded.")) + '</div>';
  }
  const results = {}, calls = {};
  L.entries.forEach((e) => {
    if (e.kind === "result" && e.id) results[e.id] = e;
    if (e.kind === "call" && e.id) calls[e.id] = 1;
  });
  h += '<div class="alog">';
  if (L.first > 1) {
    h += '<div class="p-note">' + (L.first - 1) + ' earlier entr' + (L.first - 1 === 1 ? 'y' : 'ies')
      + ' not shown (the full record is in the transcript file).</div>';
  }
  const op = (seq) => (L.open[seq] ? " open" : "");
  for (const e of L.entries) {
    const t = e.text || "";
    if (e.kind === "brief") {
      h += '<details class="al-brief" data-seq="' + e.seq + '"' + op(e.seq) + '><summary>Brief '
        + '(what the agent was told)</summary><div class="al-pre">' + pEsc(t) + '</div></details>';
    } else if (e.kind === "checkpoint") {
      const phase = e.phase === "compact" ? " · context compacted" : e.phase === "trim" ? " · older results shortened" : "";
      h += '<details class="al-checkpoint" data-seq="' + pEsc(e.seq) + '"' + op(e.seq)
        + '><summary style="display:list-item;list-style:revert">Agent checkpoint' + phase
        + '</summary><div class="al-pre">' + pEsc(t) + '</div></details>';
    } else if (e.kind === "task") {
      const on = [e.endpoint, e.model].filter(Boolean).join(" · ");
      h += '<div class="al-task"><div class="al-lab">' + (e.followup ? 'Task ' + e.followup
        + ' (follow-up, same conversation)' : 'Task') + (on ? ' · ' + pEsc(on) : '')
        + '</div><div class="al-pre">' + pEsc(t) + '</div></div>';
    } else if (e.kind === "message" || e.kind === "inbox") {
      /* Batch D: "inbox" = sent (not read yet); "message" = delivered at a step boundary. */
      const who = e.sender === "user" ? "You" : "The lead";
      h += '<div class="al-msg' + (e.sender === "user" ? ' user' : '') + '"><div class="al-lab">'
        + who + (e.kind === "inbox" ? ' sent' : ' → delivered') + '</div><div class="al-pre">'
        + pEsc(t) + '</div></div>';
    } else if (e.kind === "progress") {
      h += '<div class="al-prog">Check-in: ' + pEsc(t) + '</div>';
    } else if (e.kind === "question") {
      h += '<div class="al-q">Asked the lead: ' + pEsc(t) + '</div>';
    } else if (e.kind === "permission") {
      h += '<div class="al-q">Asked permission for ' + pEsc(e.name || "a tool") + ': '
        + pEsc(agentShort(t, 200)) + '</div>';
    } else if (e.kind === "note") {
      h += '<div class="al-note">' + pEsc(t) + '</div>';
    } else if (e.kind === "hung") {
      h += '<div class="al-hung">⚠ May be stuck: ' + pEsc(t) + ' (nothing was killed)</div>';
    } else if (e.kind === "assistant") {
      h += '<div class="al-asst"><div class="al-lab">Step ' + (e.step || "") + '</div>'
        + '<div class="al-pre">' + pEsc(t) + '</div></div>';
    } else if (e.kind === "call") {
      const res = results[e.id];
      let st = res ? (res.state || "ok") : (e.state === "refused" ? "error"
        : (L.live ? "running" : "no result"));
      const cls = st === "ok" ? "ok" : (st === "running" ? "live" : "error");
      h += '<details class="al-call" data-seq="' + e.seq + '"' + op(e.seq) + '><summary>'
        + '<span class="al-tool">' + pEsc(e.name || "tool") + '</span> '
        + '<span class="al-args">' + pEsc(agentShort(e.args, 90)) + '</span>'
        + '<span class="p-state ' + cls + '">' + pEsc(st === "running" ? "running…" : st)
        + '</span></summary><div class="al-pre">' + pEsc(e.args || "")
        + (res ? '\n\n── result' + (res.chars ? ' (' + res.chars + ' chars)' : '')
          + ' ──\n' + pEsc(res.text || "") : '') + '</div></details>';
    } else if (e.kind === "result") {
      if (e.id && calls[e.id]) continue;          // drawn inside its call
      h += '<div class="al-asst"><div class="al-lab">Result of ' + pEsc(e.name || "a tool")
        + '</div><div class="al-pre">' + pEsc(t) + '</div></div>';
    } else if (e.kind === "error") {
      h += '<div class="al-err">' + pEsc(t) + '</div>';
    } else if (e.kind === "end") {
      h += '<div class="al-end ' + (e.state === "done" ? "ok" : "bad") + '">Task ended: '
        + pEsc(e.state || "") + ' · ' + (e.steps || 0) + ' steps · ' + (e.calls || 0)
        + ' tool calls · ' + agentTok(e.tokens) + (t ? ' — ' + pEsc(t) : '') + '</div>';
    }
  }
  return h + '</div>';
}

/* Batch 8 (A3): subagent runs.

   The list is the run log the app writes when a child finishes, so the step and call
   counts here are facts from the child's own loop - they exist nowhere in the parent's
   transcript, which is the whole point of delegating. Read-only by design: a run is a
   historical record, and nothing in the UI can re-run or edit it.

   The report body is fetched on click rather than shipped in chrome, for the same reason
   as the Plan tab and the Shell tab: chrome is rebuilt mid-stream at up to 20 Hz. */
/* v1.2.162 (owner: "the review agents do not show up in the agents tab"): each reviewer of an
   agent's changes gets a row under that agent. Reviewers are not agents - no transcript, no
   slot, they never write - so the card is small: who, on which model, how it went, and on click
   what it said. data-rev (never data-run) keeps the agent click handler away from it. */
const revOpen = new Set();
function agentToggleHtml(x, open) {
  const label = open ? "Collapse" : "View";
  const key = (x.kind === "reviewer" ? "review:" : "agent:") + x.id;
  return '<button type="button" class="abtn" data-agent-toggle="' + pEsc(key)
    + '" aria-expanded="' + !!open + '" aria-label="' + label + ' details for '
    + pEsc(x.name || "Agent") + '" title="' + (open ? "Collapse details without stopping the task" : "View details")
    + '">' + label + '</button>';
}
function reviewerCardHtml(x, where, secs) {
  const open = revOpen.has(x.id);
  const reving = x.state === 'reviewing', bad = x.state === 'error';
  /* v1.2.183: reviews of the main model's own edits also wait, and can be cut off by a close */
  const waiting = x.state === 'queued', gone = x.state === 'interrupted' || x.state === 'skipped';
  const stTxt = x.state === 'cancelled' ? 'Cancelled' : reving ? 'Reviewing' : waiting ? 'Waiting' : x.state === 'interrupted' ? 'Interrupted'
    : x.state === 'skipped' ? 'Skipped' : (bad ? 'Failed' : 'Done');
  const stCls = x.state === 'cancelled' ? 'wait' : reving ? 'live' : waiting ? 'wait' : (bad || gone ? 'error' : 'ok');
  const sum = x.summary || (reving ? 'Reading the changes\u2026' : '');
  const foot = [x.where ? where(x.where === "the consultant" ? 'consultant' : 'main') : '',
                x.model || '', typeof x.dur === 'number' ? secs(x.dur) : '',
                x.tokens ? agentTok(x.tokens) : ''].filter(Boolean).join(' \u00b7 ');
  let c = '<div class="p-card acard rcard' + (reving ? ' live' : (bad ? ' bad' : ' fin'))
    + (open ? ' sel' : '') + '" data-rev="' + pEsc(x.id) + '" title="'
    + (open ? 'Click to close' : 'A review agent: it only reads and reports') + '">'
    + '<div class="ahd"><span class="anm">\u21b3 ' + pEsc(x.name) + '</span>'
    + '<span class="arole">reviewer</span>'
    + '<span class="p-state ' + stCls + '">' + stTxt + '</span>' + agentToggleHtml(x, open) + '</div>'
    + '<div class="atask">' + pEsc(x.title || '') + '</div>';
  if (sum) c += '<div class="adoing' + (bad ? ' rbad' : '') + '">' + pEsc(sum) + '</div>';
  if (foot) c += '<div class="aft"><span class="awhere">' + pEsc(foot) + '</span></div>';
  if (x.canCancel) c += '<button class="abtn" data-cancel-review>Cancel reviewer</button>';
  if (open && x.history) c += '<pre class="rtext">Recent activity\n' + pEsc(x.history) + '</pre>';
  if (open && x.preview) {
    c += '<pre class="rtext">' + pEsc(x.preview) + (x.more ? '\n\u2026' : '') + '</pre>'
      + (x.more ? '<div class="aprev">' + (x.main && x.file ? 'The full review: ' + pEsc(x.file)
        : 'The full review is at the end of the agent\'s report.') + '</div>' : '');
  }
  return c + '</div>';
}

function agentsHtml() {
  const rows = S.panel_agents || [];
  if (!rows.length) {
    return '<div class="p-empty"><button class="dbtn wfLaunch">Build a workflow</button><br><br>No subagents have run in this conversation yet. Ask the '
      + 'assistant to delegate some work, and each child it spawns appears here with the '
      + 'model it ran on, the steps it took and what it reported.</div>';
  }
  /* v1.2.148 (owner): one tidy card per agent at work - name, role, what it is doing - and everyone
     else folded under Finished. Steps, tokens, money and the folder are in the opened card. */
  const active = agentActive;
  const where = (n) => (!n || n === 'primary' || n === 'main') ? 'Main model'
    : (n === 'consultant' ? 'Consultant' : n);
  const secs = (d) => d < 60 ? Math.round(d) + 's' : Math.floor(d / 60) + 'm ' + Math.round(d % 60) + 's';
  const now = rows.filter(active), fin = rows.filter((x) => !active(x));
  const todo = fin.filter((x) => x.team && x.pending).length;
  let h = '<div class="ssum atop"><button class="dbtn wfLaunch">Workflows</button><b>' + (now.length ? now.length + ' active' : 'No agents working right now')
    + '</b><label title="When the assistant is idle and an agent asks it something, or the last '
    + 'working agent finishes, start a turn so the assistant can deal with it (at most 6 an hour)">'
    + '<input type="checkbox" class="awake"' + (S.agent_autowake === false ? '' : ' checked')
    + '>auto-wake</label></div>';
  const cardHtml = (x) => {
    if (x.kind === 'reviewer') return reviewerCardHtml(x, where, secs);
    const sel = panelAgentSel && panelAgentSel.id === x.id;
    const bits = [];
    if (x.agent) bits.push(x.agent);
    if (x.tasks > 1) bits.push('task ' + x.tasks);
    bits.push((x.steps || 0) + ' step' + ((x.steps || 0) === 1 ? '' : 's'));
    bits.push((x.calls || 0) + ' tool call' + ((x.calls || 0) === 1 ? '' : 's'));
    /* Batch G: tokens in/out and the money across all its tasks; the money only when priced
       ("≥" = some replies could not be priced). Older rows have no spend: the token count then. */
    if (x.spend) bits.push(x.spend);
    else if (x.tokens) bits.push(agentTok(x.tokens));
    if (x.chars) bits.push(Math.round(x.chars / 1024 * 10) / 10 + ' KB report');
    if (!x.live && typeof x.dur === 'number') bits.push(x.dur.toFixed(1) + 's');
    /* which model really ran (from config, never the model's word) */
    if (x.model) bits.push(x.model);
    if (x.changed_n) bits.push(x.changed_n + ' file' + (x.changed_n === 1 ? '' : 's') + ' changed');
    const live = (x.state === 'running' || x.state === 'queued');
    /* Batch D: waiting = amber (someone has to answer), idle = on the team and free. */
    const wait = (x.state === 'waiting_on_lead' || x.state === 'waiting_permission');
    const idle = x.state === 'idle';
    const reving = /^reviewing/.test(x.review || '');
    /* Batch E: HUNG is a red flag on a working agent, not a state - it may still recover, and
       nothing is killed. INTERRUPTED is a row an app restart cut off mid-task. */
    const hung = !!x.hung;
    const good = x.state === 'ok' || idle;
    const stCls = hung ? 'error' : (wait ? 'wait' : ((live || reving) ? 'live' : (good ? 'ok' : 'error')));
    const stTxt = hung ? 'May be stuck' : (reving && !live && !wait ? 'Being reviewed'
      : ({running: 'Working', queued: 'Queued', waiting_on_lead: 'Asks the assistant',
          waiting_permission: 'Needs your OK', ok: 'Done', idle: 'Done', cancelled: 'Stopped',
          stopped: 'Stopped', interrupted: 'Interrupted', error: x.outcome || 'Failed'}[x.state] || x.state));
    let doing = '';
    if (wait) doing = x.preview || '';
    else if (live) doing = x.preview ? 'Now: ' + x.preview : '';
    else if (reving) doing = 'The reviewers are reading its changes';
    let c = '<div class="p-card acard' + (sel ? ' sel' : '') + (active(x) ? '' : ' fin')
      + (hung ? ' hung' : (wait ? ' wait' : ((live || reving) ? ' live' : (good ? '' : ' bad'))))
      + '" data-run="' + pEsc(x.id) + '">'
      + '<div class="ahd"' + (sel ? ' title="Click to close"' : '') + '><span class="anm">'
      + pEsc(x.name || 'Agent') + '</span><span class="arole">' + pEsc(x.role || '') + '</span>'
      + '<span class="p-state ' + stCls + '">' + pEsc(stTxt) + '</span>' + agentToggleHtml(x, sel) + '</div>'
      + '<div class="atask">' + pEsc(x.title || x.task || '(no task recorded)') + '</div>';
    if (doing && !sel) c += '<div class="adoing">' + pEsc(doing) + '</div>';
    if (hung) c += '<div class="ahung">\u26a0 ' + pEsc(x.hung) + '</div>';
    else if (x.state === 'interrupted' && x.note && !sel) c += '<div class="aprev">' + pEsc(x.note) + '</div>';
    if (x.routing) c += '<div class="aprev" style="white-space:normal;overflow-wrap:anywhere">' + pEsc(x.routing) + '</div>';
      /* the foot: which model and how long; then the review result, work to apply, and the buttons */
    c += '<div class="aft"><span class="awhere' + (x.fell ? ' fell' : '') + '">'
      + pEsc(x.fell ? where(x.fell) + ' offline, using main model' : where(x.endpoint))
      + (sel && live ? ' \u00b7 <span id="agentTaskElapsed">Task '
          + pEsc(shellDur(Math.floor((panelAgentLog?.id === x.id ? panelAgentLog.meta?.elapsed : null) ?? x.dur ?? 0))) + '</span>'
          : typeof x.dur === 'number' ? ' \u00b7 ' + secs(x.dur) : '') + '</span>'
      + (x.review && !reving ? '<span class="arev' + revCls(x.review)
          + '" title="What the review agents found in its changes (they only report)">'
          + pEsc(x.review) + '</span>' : '')
      + (x.team && x.pending && !active(x) ? '<span class="apendn">' + x.pending + ' change'
          + (x.pending === 1 ? '' : 's') + ' to apply</span>' : '')
      + (wait && !sel ? '<button class="abtn go">' + (x.state === 'waiting_permission'
          ? 'Review request' : 'Answer') + '</button>' : '')
      + '<button class="abtn" data-pop="' + pEsc(x.id) + '" title="Open this agent in its own window '
      + '- it keeps following this agent when you switch conversations">Pop out</button></div>';
    if (sel) {
      c += '<div class="asub"><span>' + pEsc(bits.join(' \u00b7 ')) + '</span>'
        + (x.folder ? '<span class="afold" data-open="' + pEsc(x.id) + '" role="button" tabindex="0" '
            + 'title="Open ' + pEsc(x.workspace || x.folder) + ' in Explorer">\ud83d\udcc1 '
            + pEsc(x.folder) + '</span>' : '') + '</div>';
      if (x.title && x.task && x.title !== x.task) c += '<div class="aprev">' + pEsc(x.task) + '</div>';
    }
    if (sel) {
      const L = (panelAgentLog && panelAgentLog.id === x.id) ? panelAgentLog : null;
      /* Batch D: header controls. Stop ends the current TASK (the agent stays, idle, with its
         context); Retire lets it go; the folder is its workspace copy. Batch E: Restart runs the
         same task again from scratch as a new agent (the old record stays for comparison). */
      /* Batch F: Changes, once its task has ended and it has a workspace (a row after an app
         restart included, while that workspace still exists). */
      const canChg = !live && !wait && !!((L && L.ws) || x.workspace);
      if (L && L.loaded) {
        c += '<div class="actl">'
          + (L.canStop ? '<button class="abtn" data-act="stop" title="Stop the current task; the '
            + 'agent stays on the team, idle, with its context">Stop task</button>' : '')
          + (L.canRestart ? '<button class="abtn' + (hung || x.state === 'interrupted' ? ' go' : '')
            + '" data-act="restart" title="Run the same task again from scratch, as a new agent in a '
            + 'fresh copy (this record stays for comparison)">Restart</button>' : '')
          + (L.canRetire ? '<button class="abtn danger" data-act="retire" title="Let this agent '
            + 'go: it leaves the team (its report and transcript stay)">Retire</button>' : '')
          + (L.ws ? '<button class="abtn" data-act="open" title="' + pEsc(L.ws)
            + '">Open workspace</button>' : '')
          + (canChg ? '<button class="abtn' + (panelAgentChg && panelAgentChg.id === x.id ? ' go' : '')
            + '" data-chg="1" title="What it changed in its workspace, and apply it to the real '
            + 'files">Changes</button>' : '')
          + '</div>';
      }
      c += agentChangesHtml(x);
      if (L && L.restartedTo) {
        c += '<div class="p-note">Restarted as ' + pEsc(L.restartedTo) + ' - this is the old record.</div>';
      }
      /* Batch C: the transcript first (it is what the user opened the window to watch), the
         report below it once there is one. A live agent shows what it is doing right now. */
      if ((live || wait) && x.preview) c += '<div class="aprev">Now: ' + pEsc(x.preview) + '</div>';
      if (live) c += '<div id="agentCommandStatus" style="font-size:var(--fs);line-height:1.5;font-variant-numeric:tabular-nums"'
        + (L?.commandStatus ? '' : ' hidden') + '>' + pEsc(L?.commandStatus || '') + '</div>';
      /* Batch D: the pending card - a permission request only YOU can answer (never a modal),
         or the agent's question to the lead, which you may answer too (the lead is cc'd). */
      if (L && L.perm) {
        const p = L.perm;
        const always = p.scope === 'project'
          ? 'Always allow this command in ' + (p.project || 'this project')
          : 'Always allow ' + (p.tool || 'this tool') + ' (everywhere)';
        c += '<div class="apend"><div class="alab">Wants to run ' + pEsc(p.tool || 'a tool')
          + ' - waiting for you</div><div class="al-pre">' + pEsc(p.command || p.detail || '')
          + '</div><div class="actl">'
          + '<button class="abtn go" data-perm="once">Allow once</button>'
          + '<button class="abtn" data-perm="always">' + pEsc(always) + '</button>'
          + '<button class="abtn danger" data-perm="deny">Deny</button></div></div>';
      } else if (L && L.question) {
        c += '<div class="apend"><div class="alab">Asks the lead</div><div class="al-pre">'
          + pEsc(L.question) + '</div><div class="p-note">The assistant will answer; you can '
          + 'answer it yourself below (the assistant is told what you said).</div></div>';
      }
      c += alogHtml();
      c += agentReviewHtml(L);                                        /* SOW H6 */
      if (L && L.canMsg) {
        /* Batch D (D4): talk to the agent directly. What a message does depends on its state,
           and the placeholder says which, so nobody has to guess. */
        const ph = idle ? 'Give ' + (x.name || 'it') + ' a follow-up task (it keeps its context)\u2026'
          : (x.state === 'waiting_on_lead' ? 'Answer its question\u2026'
            : 'Redirect or tell it something - delivered at its next step\u2026');
        const draft = (panelAgentDraft.id === x.id) ? panelAgentDraft.text : '';
        c += '<div class="acomp"><textarea rows="2" placeholder="' + pEsc(ph) + '">'
          + pEsc(draft) + '</textarea><div class="arow"><span>The assistant is cc\u2019d on '
          + 'what you send. Ctrl+Enter sends.</span><button class="abtn go asend">Send</button>'
          + '</div></div>';
      }
      if (live || wait) { /* no report yet */ }
      else if (!panelAgentOut) c += '<div class="p-note">Loading report\u2026</div>';
      else if (panelAgentOut.note && !panelAgentOut.report) {
        c += '<div class="p-note">' + pEsc(panelAgentOut.note) + '</div>';
      } else {
        // Batch 5: name the copy the child worked in, so its diff can be found later.
        if (x.workspace) {
          c += '<div class="p-note">Worked in ' + pEsc(x.workspace) + '</div>';
        }
        /* SOW H6: the reviews have their own section above; the Report shows the agent's own
           words (the copy button still copies the whole report, reviews included) */
        let rep = panelAgentOut.report || '';
        const rcut = (L && L.review) ? rep.indexOf('\n\n# Review (round ') : -1;
        if (rcut >= 0) rep = rep.slice(0, rcut) + '\n\n(the review is in the Review section above)';
        c += '<div class="ahead"><span class="pl-title">Report</span>'
          + '<span class="scopy" role="button" tabindex="0">copy</span></div>'
          + '<div class="arep">' + pEsc(rep) + '</div>';
      }
    }
    return c + '</div>';
  };
  h += now.map(cardHtml).join('');
  if (fin.length) {
    /* an open card stays in view when its agent finishes and moves down here */
    const open = panelAgentFin || (panelAgentSel && fin.some((x) => x.id === panelAgentSel.id));
    h += '<button class="afinh" aria-expanded="' + (open ? 'true' : 'false') + '"><span>'
      + (open ? '\u25be' : '\u25b8') + ' Finished (' + fin.length + ')</span><span class="apendn">'
      + (todo ? todo + (todo === 1 ? ' has' : ' have') + ' changes to apply' : '') + '</span></button>'
      + '<div class="afin' + (open ? '' : ' shut') + '">' + fin.map(cardHtml).join('') + '</div>';
  }
  return h;
}

function renderPanelBody() {
  const tab = panelTab();
  document.querySelectorAll("#panelTabs .p-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  const body = $("panelBody");
  if (tab === "context") { body.innerHTML = renderContext(); return; }
  if (tab === "shell") {
    autoExpandLive();
    keepScroll(body, ".sterm", panelShellSel ? panelShellSel.idx : "b" + panelBgSel, watchCard()+taskCard()+(S.release_check ? '<div class="p-note">'+pEsc(S.release_check)+'</div>' : '')+shellHtml());
    liveAttach();
    return;
  }
  if (tab === "plan") { keepScroll(body, ".pl-doc", "plan", planHtml()); return; }
  if (tab === "agents") {
    /* Batch C: a repaint rebuilds the transcript, so keep the reader's place - stuck to the
       bottom if they were following along, otherwise where they had scrolled to. */
    const old = body.querySelector(".alog");
    const atEnd = !old || (old.scrollHeight - old.scrollTop - old.clientHeight < 24);
    const top = old ? old.scrollTop : 0;
    /* Batch D: keep the composer's focus and caret across the rebuild (its text is in
       panelAgentDraft, which agentsHtml writes back in). */
    const ta0 = body.querySelector(".acomp textarea");
    const focused = !!ta0 && document.activeElement === ta0;
    const caret = ta0 ? [ta0.selectionStart, ta0.selectionEnd] : null;
    const toggle = body.querySelector("[data-agent-toggle]:focus")?.dataset.agentToggle;
    const checkpoint = document.activeElement?.closest(".alog .al-checkpoint")?.dataset.seq;
    body.innerHTML = '<div class="ssum"><button class="p-btn repeatReview" title="Run reviewers on the last assistant edits captured in this chat this session">Review last changes</button></div>'+agentsHtml();
    const nu = body.querySelector(".alog");
    if (nu) nu.scrollTop = atEnd ? nu.scrollHeight : top;
    const ta1 = body.querySelector(".acomp textarea");
    if (ta1 && focused) {
      ta1.focus();
      try { ta1.setSelectionRange(caret[0], caret[1]); } catch (_) { /* detached */ }
    }
    // Keep keyboard focus through live updates, including a move into Finished.
    if (toggle) {
      const button = Array.from(body.querySelectorAll("[data-agent-toggle]"))
        .find(b => b.dataset.agentToggle === toggle);
      const target = button?.closest(".afin.shut") ? body.querySelector(".afinh") : button;
      target?.focus({preventScroll:true});
    }
    if (checkpoint && nu) {
      Array.from(nu.querySelectorAll(".al-checkpoint")).find(d => d.dataset.seq === checkpoint)
        ?.querySelector("summary").focus({preventScroll:true});
    }
    agentSchedule();
    return;
  }
  /* keep the search box's focus and caret across the rebuild */
  const q0 = body.querySelector(".fq"), typing = !!q0 && document.activeElement === q0;
  const caret = q0 ? q0.selectionStart : 0;
  keepScroll(body, ".p-diff", panelSel && panelSel.turn_id + panelSel.path, filesHtml());
  const q1 = body.querySelector(".fq");
  if (typing && q1) { q1.focus(); q1.setSelectionRange(caret, caret); }
}

/* Replace the body; the open text keeps its place when it is still the same text. */
function keepScroll(body, sel, key, html) {
  const old = body.querySelector(sel), top = old && body.dataset.keep === sel + key ? old.scrollTop : 0;
  body.innerHTML = html;
  body.dataset.keep = sel + key;
  const nu = body.querySelector(sel);
  if (nu && top) nu.scrollTop = top;
}

function openPanelTab(tab) {
  if(isMinimal()){
    miniTab=tab;
    panelSig="";
    renderPanelBody();
    paintTabs();
    return;
  }
  if(detached)floatTab=tab;
  if(pref.hidden.includes(tab)){toggleEntry(pref.hidden,tab);rememberUI()}
  S.panel_tab = tab;
  S.panel_tab = tab = panelTab();
  panelSig = "";                 // force the rebuild; the save may not echo back
  renderPanelBody();
  paintTabs(); if(!detached)call("set_panel_tab", tab);
}

function initPanel() {
  $("panelBtn").onclick = () => {
    S.panel_open = !S.panel_open;
    panelSig = "";
    renderPanel();
    call("set_panel_open", S.panel_open);
  };
  $("panelClose").onclick = () => {
    S.panel_open = false;
    panelSig = "";
    renderPanel();
    call("set_panel_open", false);
  };
  /* A staged command output belongs to the conversation it came from, and its idx is a position in
     that message list. Carrying it into another chat would show the wrong output under a real-
     looking card, so it is dropped on switch (the backend re-checks the index too). */
  document.querySelectorAll("#panelTabs .p-tab").forEach((b) => {
    b.onclick = () => openPanelTab(b.dataset.tab);
  });
  /* Agent-team Batch D: the agent composer. Its text is mirrored into panelAgentDraft so a repaint
     cannot lose it; Ctrl+Enter sends, like the main composer's keyboard path. */
  $("panelBody").addEventListener("input", (e) => {
    if (e.target.matches && e.target.matches(".fq")) {
      panelFileQ = e.target.value;
      renderPanelBody();
      return;
    }
    if (e.target.matches && e.target.matches(".acomp textarea") && panelAgentSel) {
      panelAgentDraft = {id: panelAgentSel.id, text: e.target.value};
    }
  });
  $("panelBody").addEventListener("keydown", (e) => {
    if (e.target.matches && e.target.matches(".acomp textarea") && e.key === "Enter"
        && !e.isComposing && e.keyCode !== 229 && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      agentSend();
    }
  });
  $("panelBody").onclick = (e) => {
    const move = e.target.closest?.("[data-move-live]");
    if (move) {
      const chat = S.current;
      move.disabled = true;
      call("panel_live_background", move.dataset.moveLive).then(r => {
        if (chat !== S.current) return;
        if (!r?.ok) {
          move.disabled = false;
          toast(r?.error || "Could not move this command.");
        }
      });
      return;
    }
    const page=e.target.closest?.("[data-activity-page]");
    if(page){
      const chat=S.current, ticket=++activityRequest;
      const show=rows=>{
        earlierActivity=rows; panelShellSel=panelShellOut=null;
        if(panelTab()==="shell"){renderPanelBody();$("panelBody").scrollTop=0}
      };
      if(page.dataset.activityPage==="latest"){show(null);return}
      const last=(earlierActivity||S.panel_shell||[]).at(-1);
      if(last)call("activity_earlier",chat,last.idx).then(r=>{
        if(chat!==S.current||ticket!==activityRequest)return;
        if(!r?.rows?.length){toast("No older tool calls in this chat.");return}
        show(r.rows);
      });
      return;
    }
    if(e.target.closest?.("[data-full-activity]") && panelShellSel){
      const target=panelShellSel,chat=S.current;
      call("activity_full_output",chat,target.idx).then(r=>{
        if(target!==panelShellSel||chat!==S.current)return;
        if(!r?.ok){toast("This result is no longer available.");return}
        panelShellOut=r;
        if(panelTab()==="shell")renderPanelBody();
      });
      return;
    }
    if(e.target.closest?.("#watchOpen")){openWatch();return;}
    /* v1.2.165: the end of a drag-select is a click too; it collapsed the card being read. */
    const _sel = window.getSelection();
    if (_sel && !_sel.isCollapsed && $("panelBody").contains(_sel.anchorNode)
        && !(e.target.closest && e.target.closest("button, a, input, summary"))) return;
    if (e.target.closest && e.target.closest("#compactNow")) {   // v1.2.179: Context tab
      const cb = e.target.closest("#compactNow");
      if (!cb.disabled) { cb.disabled = true; call("compact_now"); }
      return;
    }
    /* Batch D: the agent window's own controls, matched BEFORE the card lookup (like the Shell
       tab's stop) - otherwise a click on Send or Allow would re-open the card instead. */
    if (e.target.closest && e.target.closest(".acomp textarea")) return;
    const rerun=e.target.closest?.('.repeatReview');
    if(rerun){
      rerun.disabled=true;
      call("review_last_changes",S.current).then(r=>{if(r?.ok)toast("Review started")}).finally(()=>rerun.disabled=false);
      return
    }
    if(e.target.closest?.('.wfLaunch')){$('flowOpen').click();return}
    const aw = e.target.closest ? e.target.closest(".awake") : null;
    if (aw) {
      S.agent_autowake = !!aw.checked;
      call("set_agent_autowake", !!aw.checked);
      return;
    }
    if (e.target.closest && e.target.closest(".ssum label")) return;  // the box gets its own click
    if (e.target.closest && e.target.closest(".afinh")) {          // v1.2.148: fold / unfold Finished
      const shut = e.target.closest(".afinh").getAttribute("aria-expanded") === "true";
      panelAgentFin = !shut;
      if (shut && panelAgentSel && $("panelBody").querySelector(".afin .acard.sel")) {
        panelAgentSel = null; panelAgentOut = null;
      }
      renderPanelBody();
      return;
    }
    const sb = e.target.closest ? e.target.closest(".asend") : null;
    if (sb) { agentSend(); return; }
    /* SOW H6: a row's folder link opens that agent's folder - matched before the card lookup,
       so the click does not open (or close) the card as well. */
    const fo = e.target.closest ? e.target.closest("[data-open]") : null;
    if (fo) {
      call("panel_agent_control", fo.dataset.open, "open").then((r) => {
        toast((r && r.note) || "the app did not answer");
      });
      return;
    }
    /* Batch F: the Changes view - matched before [data-act] and the card lookup, for the same
       reason as Send: a click inside it must never re-open (and so repaint away) the card. */
    const cg = e.target.closest ? e.target.closest("[data-chg]") : null;
    if (cg && panelAgentSel) { agentChanges(panelAgentSel.id); return; }
    /* Batch G: pop this agent out into its own OS window (pinned to this chat and agent). */
    const po = e.target.closest ? e.target.closest("[data-pop]") : null;
    if (po) {
      call("panel_agent_popout", po.dataset.pop).then((r) => {
        toast((r && r.note) || "the app did not answer");
      });
      return;
    }
    const ap = e.target.closest ? e.target.closest("[data-apply]") : null;
    if (ap && panelAgentSel) { e.preventDefault(); agentApply(panelAgentSel.id, ap.dataset.apply); return; }
    const inChg = e.target.closest ? e.target.closest(".achg") : null;
    if (inChg) {
      const sm = e.target.closest("summary");
      const dt = sm ? sm.parentElement : null;
      if (dt && panelAgentChg && dt.dataset.rel) {
        if (dt.open) delete panelAgentChg.open[dt.dataset.rel];   // click fires before the toggle
        else panelAgentChg.open[dt.dataset.rel] = 1;
      }
      return;
    }
    const ab = e.target.closest ? e.target.closest("[data-act]") : null;
    if (ab && panelAgentSel) {
      const id = panelAgentSel.id, act = ab.dataset.act;
      ab.disabled = true;
      call("panel_agent_control", id, act).then((r) => {
        toast((r && r.note) || "the app did not answer");
        if (act !== "open") agentFetch();
      });
      return;
    }
    const pb = e.target.closest ? e.target.closest("[data-perm]") : null;
    if (pb && panelAgentSel) {
      const id = panelAgentSel.id;
      pb.parentElement.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      call("panel_agent_permission", id, pb.dataset.perm).then((r) => {
        if (!(r && r.ok)) toast("Not answered: " + ((r && r.note) || "the app did not answer"));
        agentFetch();
      });
      return;
    }
    const cp = e.target.closest ? e.target.closest(".scopy") : null;
    if (cp) {
      /* The Shell tab detail is .sterm and the Agents tab detail is .arep. One
         handler serves both; a second .scopy branch would be a second copy of
         the same bridge call. */
      /* Batch 11 added .lv-tail. Order is irrelevant now that only one detail can be open at a
         time (liveOpen and the card handlers clear each other), but the live tail is listed first
         because it is the one that changes under the user's eyes. */
      const pre = $("panelBody").querySelector(".lv-tail")
        || $("panelBody").querySelector(".sterm")
        || $("panelBody").querySelector(".arep");
      if (pre) {
        const a = api();
        /* SOW H6: an agent's Report box hides its reviews (they have their own section);
           copy still gives the WHOLE report */
        const txt = (pre.classList.contains("arep") && panelAgentOut && panelAgentOut.report)
          ? panelAgentOut.report : pre.textContent;
        if (a) a.copy_text(txt);   // the bridge, like the code-block copy button
        cp.textContent = "copied";
        setTimeout(() => { cp.textContent = "copy"; }, 1200);
      }
      return;
    }
    /* Batch 10: "stop" sits inside a live card, so it has to be matched BEFORE the card
       lookup - otherwise clicking stop would open the card and never stop anything. */
    const sk = e.target.closest ? e.target.closest(".skill") : null;
    if (sk) {
      const id = sk.dataset.bgid;
      sk.textContent = "\u2026";
      call("panel_bg_kill", id).then((r) => {
        toast((r && r.ok) ? (r.killed ? "Stopped " + id : id + " had already finished")
                          : "Could not stop it" + ((r && r.error) ? ": " + r.error : ""));
      });
      return;
    }
    /* Agent-team Batch C: clicks inside an open transcript belong to the transcript (expanding a
       tool call), not to the card - otherwise every drawer click would re-open the card and
       throw the transcript away. A drawer's open state is remembered across repaints. */
    const inLog = e.target.closest ? e.target.closest(".alog") : null;
    if (inLog) {
      const sm = e.target.closest("summary");
      const dt = sm ? sm.parentElement : null;
      if (dt && panelAgentLog && dt.dataset.seq) {
        /* click fires before the toggle, so the NEW state is the opposite of the current one */
        if (dt.open) delete panelAgentLog.open[dt.dataset.seq];
        else panelAgentLog.open[dt.dataset.seq] = 1;
      }
      return;
    }
    const btn = e.target.closest ? e.target.closest(".fedit,.sfail,.pl-more") : null;
    if (btn) {                                          // v1.2.149: the tabs' own small buttons
      if (btn.classList.contains("fedit")) { openFile(btn.dataset.turn, btn.dataset.path); return; }
      if (btn.classList.contains("sfail")) panelFailOnly = !panelFailOnly;
      else if (btn.dataset.more === "doc") panelPlanDoc = btn.getAttribute("aria-expanded") !== "true";
      else panelPlanDone = !panelPlanDone;
      renderPanelBody();
      return;
    }
    const card = e.target.closest ? e.target.closest(".p-card") : null;
    if (!card) return;
    /* Shell cards carry data-idx and Files cards carry data-turn. Dispatch on the ATTRIBUTE, not on
       the tab: a card clicked just after a tab switch would otherwise be read by the wrong branch
       and fetch a diff for a command index. */
    if (card.dataset.rev !== undefined) {         // v1.2.162: a reviewer row opens in place
      const stop = e.target.closest("[data-cancel-review]");
      if (stop) {
        stop.disabled = true;
        call("panel_agent_control", card.dataset.rev, "cancel_review").then(r =>
          toast((r && r.note) || "The app did not answer"));
        return;
      }
      if (revOpen.has(card.dataset.rev)) revOpen.delete(card.dataset.rev);
      else revOpen.add(card.dataset.rev);
      renderPanelBody();
      return;
    }
    if (card.dataset.run !== undefined) {
      /* v1.2.148: the header of the open card closes it */
      if (panelAgentSel && panelAgentSel.id === card.dataset.run && e.target.closest(".ahd")) {
        panelAgentSel = null; panelAgentOut = null;
        renderPanelBody();
        return;
      }
      const same = panelAgentLog && panelAgentLog.id === card.dataset.run;
      const selection = panelAgentSel = {id: card.dataset.run};
      panelAgentOut = null;
      if (!same) panelAgentChg = null;          // Batch F: another agent's changes do not carry over
      /* Batch C: open its transcript (a click on the card that is already open keeps it). */
      if (!same) { agentLogReset(card.dataset.run); agentFetch(); }
      renderPanelBody();
      call("panel_agent_report", panelAgentSel.id).then((r) => {
        if (panelAgentSel !== selection) return;  // closed or switched before this reply
        panelAgentOut = r || {note: "the app did not answer"};
        if (panelTab() === "agents") renderPanelBody();
      });
      return;
    }
    /* No lvid branch here: a Live card carries class "lv-card", not "p-card", so this lookup can
       never see one and the branch would be dead code that reads as wired. Live cards are opened by
       their own .lv-head handler in liveAttach(). (Batch 10 shipped exactly this class of defect -
       a handler that could never run because the element it matched was never the element clicked.) */
    if (card.dataset.bgid !== undefined) {
      if (panelBgSel === card.dataset.bgid) {
        panelBgSel = panelBgOut = null;
        renderPanelBody();
        return;
      }
      panelBgSel = card.dataset.bgid;
      panelBgOut = null;
      panelLiveSel = null;               // one detail open at a time (see the copy control)
      panelShellSel = null;              // one detail open at a time (see the copy control)
      renderPanelBody();
      call("panel_bg_output", panelBgSel).then((r) => {
        panelBgOut = r || {ok: false, note: "the app did not answer"};
        if (panelTab() === "shell") renderPanelBody();
      });
      return;
    }
    if (card.dataset.idx !== undefined && card.dataset.turn === undefined) {
      if (panelShellSel && panelShellSel.idx === Number(card.dataset.idx)) {
        panelShellSel = panelShellOut = null;           // v1.2.149: a second click closes it
        renderPanelBody();
        return;
      }
      panelShellSel = {idx: Number(card.dataset.idx)};
      panelShellOut = null;
      panelLiveSel = null;               // one detail open at a time (see the copy control)
      panelBgSel = null;                 // one detail open at a time (see the copy control)
      renderPanelBody();
      const target=panelShellSel;
      call("panel_shell_output", panelShellSel.idx).then((r) => {
        if(target!==panelShellSel)return;
        panelShellOut = r || {note: "the app did not answer"};
        if (panelTab() === "shell") renderPanelBody();
      });
      return;
    }
    if (card.classList.contains("sel")) { panelSel = panelDiff = null; renderPanelBody(); return; }
    openFile(card.dataset.turn, card.dataset.path);
  };
  $("revertBtn").onclick = () => call("revert_turn");
  initPanelSash();
}

function initPanelSash() {
  const sash = $("panelSash");
  let startX = 0, startW = 0, pending = 0;
  const setVar = (px) => document.documentElement.style.setProperty("--panel-w", px + "px");
  sash.addEventListener("pointerdown", (e) => {
    panelDragging = true;
    startX = e.clientX;
    startW = Math.round($("panel").getBoundingClientRect().width) || Number(S.panel_width) || 380;
    if (document.body.classList.contains("bigPanel")) {
      setVar(startW);
      document.body.classList.remove("bigPanel");
      call("workspace","wide",{wide:false});
    }
    pending = startW;
    sash.classList.add("active");
    /* Pointer capture, not a window-level mouseup: a drag released outside the 6px band used to
       never reach its handler, which is how the sidebar lost widths. */
    try { sash.setPointerCapture(e.pointerId); } catch (err) {}
    e.preventDefault();
  });
  sash.addEventListener("pointermove", (e) => {
    if (!panelDragging) return;
    /* Dragging LEFT widens this panel - it is the right-hand column, so the mirror image of the
       sidebar sash, where dragging right widens. */
    const w = Math.max(PANEL_MIN, Math.min(PANEL_MAX, startW + (S.inspector_left?-1:1)*(startX - e.clientX)));
    pending = w;
    setVar(w);
  });
  const finish = (e) => {
    if (!panelDragging) return;
    panelDragging = false;
    sash.classList.remove("active");
    try { sash.releasePointerCapture(e.pointerId); } catch (err) {}
    if (pending && pending !== Number(S.panel_width)) {
      S.panel_width = pending;
      call("set_panel_width", pending);
    }
    deskResponsive();
  };
  sash.addEventListener("pointerup", finish);
  sash.addEventListener("pointercancel", finish);
  /* A drag interrupted by closing the window never fires pointerup, so flush what the user saw.
     Saving in the setter is the rule; this is the same setter, reached earlier. */
  const flush = () => { if (panelDragging && pending) call("set_panel_width", pending); };
  window.addEventListener("pagehide", flush);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush();
  });
}
let noticeText = "", noticeEnds = 0;
function showNotice() {
  const text = S.busy && noticeText !== "Ready" && Date.now() < noticeEnds ? noticeText : "";
  $("t-status").textContent = $("t-status").title = text || "";
}
function renderChrome() {
  $('flowBadge').textContent=S.workflow||'';
  window.productivityRefresh?.();
  window.refreshLabSignal?.();
  window.refreshMemorySignal?.();
  if(detached){S.panel_open=true;S.panel_tab=floatTab;S.sidebar=false}
  /* A highlight belongs to the chat you were READING, so switching chats must drop it.
     Without this the v1.2.94 hold strands the PREVIOUS chat's transcript on screen while
     the sidebar shows the new chat selected - wrong content, not a cosmetic glitch. The
     path is real because the sidebar's mousedown calls preventDefault() (below, to stop a
     drag-start from selecting text), which PRESERVES the document selection across the
     click, so readingSelected() is still true when the new chat's html arrives.
     Measured: _scratch/_probe_strand.py -> stillShowingA True, showingB False.

     Keyed on the chat id, so it fires on a switch and never on the ~20 chrome pushes a
     second that a streaming turn produces. A textarea selection is NOT the document
     selection (measured: focusing the composer collapses it), so this cannot eat the
     composer's caret. Function property, not a new binding, to stay scope-independent. */
  if (renderChrome._chat !== S.current) {
    renderChrome._chat = S.current;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) sel.removeAllRanges();
  }
  const fs = Number(S.ui_font_size || 13);
  if (fs >= 8 && fs <= 24) {
    document.documentElement.style.setProperty("--fs", fs + "px");
  }
  const cfs = Number(S.chat_font_size || 13);
  if (cfs >= 8 && cfs <= 24) {
    document.documentElement.style.setProperty("--cfs", cfs + "px");
  }
  $("t-title").textContent = S.title || "New chat";
  // "Project: " spells out what the label is - owner 2026-11-13. The bare middle-dot separator it
  // replaced read as decoration next to the chat title, which is why it was nearly deleted.
  $("t-proj").textContent = S.project ? "Project: " + S.project : "";
  $("t-model").textContent = (S.model || "no model") +
    (S.server ? "  @  " + S.server.replace(/^https?:\/\//, "") : "") +
    // Which upstream actually answered, when the server is a router. One model id can
    // be served by dozens of providers at different quantizations, and a bad upstream
    // is the usual cause of garbage output on a router - so the provider name is the
    // single most useful diagnostic the user can be shown. It was already captured
    // (_set_served_by) and never displayed, which made that diagnosis impossible.
    (S.served_by ? "  \u2192  " + S.served_by : "");
  $("t-ver").textContent = "v" + (S.version || "");
  // A short notice from the app, such as "MCP connected". Owner 2026-11-13: only while a turn is running, because a
  // lingering one read as stuck. Who is working on what stands above the message box.
  if (S.status !== noticeText) {
    noticeText = S.status;
    noticeEnds = Date.now() + 8000;
    setTimeout(showNotice, 8000);
  }
  showNotice();

  $("thinking").value = S.thinking || "default";
  $("temp").value = S.temperature == null ? "" : String(S.temperature);
  {
    const select = $("studioMode"), mode = S.studio || "off";
    const legacy = {empty:"Empty", neutral:"Neutral", brief:"Brief only"}[mode];
    if (select.dataset.rendered !== mode) {
      select.querySelector("option[disabled]")?.remove();
      if (legacy) {
        const saved = new Option("Saved: " + legacy, mode);
        saved.disabled = true;
        select.add(saved);
      }
      select.dataset.rendered = mode;
    }
    select.value = mode;
    select.title = legacy ? "Original test settings preserved for this chat. Changing mode leaves the test."
                          : select.selectedOptions[0]?.title || "Studio mode";
    $("studioWrap").classList.toggle("on", mode !== "off");
  }
  /* Plan mode: painted from S.plan, which Python derived through _plan_chat_view() -
     the same predicate the execution wall uses, so the toggle cannot read off while
     tools are being refused. */
  $("planBox").checked = !!S.plan;
  $("planWrap").classList.toggle("on", !!S.plan);
  $("promptBox").checked = !!S.prompt_on;
  $("promptWrap").classList.toggle("on", !!S.prompt_on);

  const pct = Math.max(0, Math.min(100, S.ctx_pct || 0));
  const fill = $("ctxFill");
  fill.style.width = pct + "%";
  fill.classList.toggle("warn", pct >= 70 && pct < 90);
  fill.classList.toggle("crit", pct >= 90);
  // The desktop gauge leads with the USED figure (fmt_ctx_used -> "98K/159K"); a bare
  // percentage told you nothing about how much context the turn actually cost. Percent
  // stays in the tooltip next to the exact numbers.
  $("ctx-t").textContent = (S.busy ? "Last " : "") + (S.ctx_used || 0).toLocaleString();
  // v1.2.161: with no known window a bare number read like a percentage; name the unit instead.
  $("ctx-max").textContent = S.ctx_window ? "/ " + S.ctx_window.toLocaleString() : "tokens";
  $("ctxBlock").title = (S.ctx_used || 0).toLocaleString() + " / " +
    (S.ctx_window || 0).toLocaleString() + " tokens (" + pct.toFixed(1) + "%)" +
    (S.ctx_source ? " - from " + S.ctx_source : "");

  renderAttachments();
  renderHits();
  renderTools();
  const side = document.querySelector(".sidebar");
  side.classList.toggle("collapsed", S.sidebar === false);
  $("sash").classList.toggle("hidden", S.sidebar === false);
  // Apply the persisted width only when idle - see sideDragging.
  const sw = Math.round(Number(S.sidebar_width) || 0);
  if (sw && !sideDragging &&
      document.documentElement.style.getPropertyValue("--side-w") !== sw + "px")
    document.documentElement.style.setProperty("--side-w", sw + "px");
  /* The composer floor, from the same persisted-settings path as the width. Only acted on when
     the value actually changed (appliedComposerH) - renderChrome runs at 20 Hz and autosize()
     reads scrollHeight, so calling it unconditionally would force a reflow 20 times a second.
     Skipped while the grip is held, or a push mid-drag would fight the pointer. */
  const ch = Math.round(Number(S.composer_height) || 0);
  if (!composerDragging && ch !== appliedComposerH) {
    appliedComposerH = ch;
    applyTextMax();
    autosize();
  }
  /* A pending resend belongs to the chat it was staged in. Switching chats must drop
     it, or the index would rewind a different conversation. */
  if (S.current !== appliedEditChat) {
    const previous = appliedEditChat;
    appliedEditChat = S.current;
    const draft = readDraft();
    if (draftHasContent(draft)) chatDrafts.set(previous, draft);
    else chatDrafts.delete(previous);
    sentIdx = -1; sentShown = null; sentDraft = "";
    putDraft(chatDrafts.get(S.current));
    chatDrafts.delete(S.current);
    hideArtifact();
    /* Same reason for the command log, and the same sentinel rather than a second mechanism:
       panelShellSel.idx is a position in THAT chat's message list, so carrying it across would
       render one conversation's output under another conversation's card. */
    panelSel = panelDiff = panelPlanDoc = null;       // an open file, search or filter too
    panelFileQ = ""; panelFailOnly = panelPlanDone = false;
    earlierActivity = null; activityRequest++;
    panelShellSel = null; panelShellOut = null;
    /* v1.2.97: the plan and the open agent report, for the same reason. panelPlan is the
       fetched document and panelPlanKey is what it was fetched FOR; carrying them across a
       switch showed chat A's plan under chat B until something refetched it, and
       panelAgentSel is an id into the OTHER chat's run list. Both caches are keyed by chat
       now, but a stale entry is still a frame of wrong content, and the reset is free. */
    panelPlan = null; panelPlanKey = "";
    panelAgentSel = null; panelAgentOut = null; panelAgentChg = null;   // Batch F: the Changes view too
    panelAgentLog = null; agentStop();      // agent-team Batch C: the transcript, same reason
    /* Batch 10: same reason for a live card. panel_bg is already filtered to the current
       conversation app-side, so a carried-over id would point at a job this chat cannot
       see and the detail would read as another conversation's output. */
    panelBgSel = null; panelBgOut = null;
    /* Batch 11: same rule for the Live tab. The backend already refuses to serve another chat's
       tail, so carrying the id across would not leak - it would render a confusing "no longer
       available" where the honest answer is "nothing is open". panelLiveOut is keyed by id, so it
       is dropped too rather than left to grow one entry per command per session. */
    panelLiveSel = null; panelLiveOut = {}; panelLiveScroll = 0;
    panelLiveSettled = {};
    /* Dismissals are per-command, and ids are unique for the app's lifetime, so leaving this
       populated would grow it one entry per collapsed card per session for no benefit - a fresh
       chat starts with nothing the user has dismissed. */
    panelLiveDismissed = {};
    liveStop();
  }
  $("sideBtn").classList.toggle("active", S.sidebar === false);
  for (const id of ["mic","tts"]) {
    const on = !!S[id + "_on"];
    $(id).classList.toggle("on", on);
    $(id).setAttribute("aria-pressed", String(on));
  }
  $("stop").classList.toggle("hidden", !S.busy);
  const working = othersAtWork() || (S.busy && (S.chats||[]).some(x=>x.id===S.current && x.running)), commands = commandsRunning();
  const stopAll = $("stopAll");
  stopAll.classList.toggle("hidden", !S.current || !(working || commands));
  stopAll.textContent = working || !commands ? "Stop All" : commands === 1 ? "Stop command" : "Stop commands";
  stopAll.title = working || !commands ? "Stop this chat's turn, agents, reviews, handoff notes, workflow and background commands"
    : "Nobody is working. This ends what still runs in the background, such as an app that was started for you.";
  if(!S.busy)$("stop").textContent="Stop";
  $("stop").title="Stop this turn. Separate agents and background commands have their own Stop controls.";
  const activeShell = S.busy && (S.panel_live || []).find(x => x.state === "running" && x.move);
  $("send").classList.toggle("hidden", !!S.busy && !activeShell);
  $("send").closest(".composer-foot").style.flexWrap = activeShell ? "wrap" : "";
  const box = $("text");
  if (activeShell) {
    if (!box.dataset.shellPlaceholder) box.dataset.shellPlaceholder = box.placeholder;
    box.placeholder = activeShell.move === "always" ? "Send a message to keep chatting while the command runs…"
      : activeShell.move === "ask" ? "Use Activity → Move to background to get a reply now…"
      : activeShell.move === "full" ? "Waiting for a free background slot…" : "Moving to background…";
  } else if (box.dataset.shellPlaceholder) {
    box.placeholder = box.dataset.shellPlaceholder;
    delete box.dataset.shellPlaceholder;
  }
  renderChats();
  renderPanel();   // every chrome push repaints the inspector (SOW batch 3)
  keepRecoveryCards(S.recovery);
  paintGroupBtn();
  deskStatus();paintTabs();
  window.refreshActivity?.();
}


function taskCard(){
  const p=S.task_progress;
  if(!p || !Array.isArray(p.observed))return "";
  const filesByState=[["Changed",p.changed_files],["Missing",p.missing_files],["Unverified",p.unverified_files]];
  const rows=[...(filesByState.some(([,a])=>Array.isArray(a))?filesByState:[["Recheck",p.invalid]]),
    ["Blocked",p.blocked],["Failed",p.failed],["Unconfirmed",p.unconfirmed],["Observed",p.observed]];
  const list=rows.filter(([,a])=>Array.isArray(a)&&a.length).map(([label,a])=>
    '<div style="display:block;overflow-wrap:anywhere"><strong>'+label+'</strong> '+a.map(x=>pEsc(String(x))).join(" · ")+'</div>').join("");
  const counts=p.checked?'<div>Commands with checked outputs · '+Number(p.checked)+'</div>':"";
  const files=Array.isArray(p.files)&&p.files.length?'<details><summary>Checked outputs ('+p.files.length+')</summary><div style="overflow-wrap:anywhere">'+p.files.map(x=>pEsc(String(x))).join(' · ')+'</div></details>':"";
  const cp=p.checkpoint?'<div>'+pEsc(String(p.checkpoint))+' last saved after '+Number(p.through)+' checked commands</div>':"";
  return '<section class="watchCard"><b>Last task checkpoint</b>'+counts+cp+list+files+'</section>';
}
function watchCard(){
  const m=S.dialog_watch;
  if(!m?.supported)return "";
  const last=m.rows[0];
  return '<section class="watchCard"><div><b>Dialog recovery</b><button class="p-btn" id="watchOpen">Configure</button></div>'+
    '<span>'+pEsc(m.cfg.mode)+(m.linux?' · '+pEsc(m.platform):'')+' · '+m.running+' monitored · '+m.dialogs+' open dialogs</span>'+
    (last?'<p>'+pEsc(last.at+' · '+last.label+' · '+last.message)+'</p>':'')+'</section>';
}

async function openWatch(){
  const m=await call("command_monitor");
  if(!m?.supported || $("watchBox"))return;
  const dlg=document.createElement("dialog");
  dlg.id="watchBox";
  const cfg=m.cfg;
  const modes={
    "Off":"Leave all windows and commands alone.",
    "Monitor":"Report dialogs and quiet commands. All buttons stay under your control.",
    "Automatic":"Acknowledge recognized single-OK errors after the delay. Check the result before assuming the task succeeded.",
    "AI Adaptive":"Ask the configured model whether to acknowledge an eligible error. Only the category and prior action count are sent. This may cost tokens. On uncertainty the dialog stays open."
  };
  const number=(k,title,min,max)=>'<label>'+title+'<input required type="number" name="'+k+'" min="'+min+'" max="'+max+'" value="'+cfg[k]+'"></label>';
  dlg.innerHTML='<form><header><strong>Dialog recovery</strong><button class="p-btn" type="button" id="watchClose">Close</button></header>'+
    (m.linux?'<p>Linux · '+pEsc(m.platform)+' · All chats</p>'+
      '<p>Recovery uses AT-SPI for accessible dialogs from commands started by DeskPilot. Some apps do not expose their dialogs. Only recognized errors with a single OK button are eligible.</p>'+
      '<button class="p-btn" type="button" id="watchTest">Check accessibility</button> <span id="watchDiagnostic" role="status"></span>':
      '<p>Windows commands launched by DeskPilot · All chats</p>')+
    '<label>Mode<select name="mode">'+Object.keys(modes).map(s=>'<option>'+s+'</option>').join("")+'</select></label>'+
    '<p id="watchHint"></p><div class="watchGrid">'+number("delay","Delay (seconds)",3,120)+number("limit","OK limit per command",1,5)+number("quiet","Quiet alert (seconds)",15,3600)+'</div>'+
    '<label><input name="notify" type="checkbox"> Show in-app notifications</label>'+
    '<label><input name="preview" type="checkbox"> Allow local previews of recognized errors on request</label>'+
    '<p>In Automatic and AI Adaptive, a main shell command still waiting on an unresolved dialog after five more seconds can move to Activity. It keeps running there without the foreground timeout until you resolve it or stop it. Quiet commands keep running. Changing settings ends monitoring for running jobs. New commands use the saved settings.</p>'+
    '<button class="p-btn" id="watchSave">Save settings</button><span id="watchStatus" role="status"></span></form>'+
    '<section><header><b>This chat · Current session</b><button id="watchPreview" class="p-btn">Preview dialog</button></header>'+
    '<div id="watchImage"></div><div id="watchEvents"></div></section>';
  document.body.append(dlg);
  const form=dlg.querySelector("form"), f=form.elements;
  if(m.linux){
    f.preview.closest('label').style.display="none";
    const test=$("watchTest"), status=$("watchDiagnostic");
    test.onclick=async()=>{
      test.disabled=true;
      status.textContent="Checking AT-SPI…";
      try{
        const result=await call("dialog_diagnostic");
        status.textContent=result?.message||"Unable to check AT-SPI.";
      }catch{status.textContent="Unable to check AT-SPI."}
      finally{test.disabled=false}
    };
  }
  f.mode.value=cfg.mode;
  f.mode.onchange=()=>{$("watchHint").textContent=modes[f.mode.value]};
  f.mode.onchange();
  f.notify.checked=cfg.notify;f.preview.checked=cfg.preview;
  function refresh(data){
    if(!dlg.open)return;
    $("watchPreview").hidden=!!m.linux||!data.cfg.preview||!data.dialogs;
    $("watchEvents").innerHTML=data.rows.map(r=>'<p><b>'+pEsc(r.at+' · '+r.label)+'</b> '+pEsc(r.message)+'</p>').join("")||'<p>No events yet.</p>';
    if(!data.dialogs||!data.cfg.preview)$("watchImage").replaceChildren();
  }
  $("watchClose").onclick=()=>{dlg.close();cleanup()};
  $("watchPreview").onclick=async()=>{
    const r=await call("dialog_preview");
    if(!dlg.open)return;
    const box=$("watchImage");
    box.replaceChildren();
    if(r?.image){const img=new Image();img.src=r.image;img.alt="Local dialog preview";box.append(img)}
    else box.textContent=r?.error||"Preview unavailable.";
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    const data=await call("command_monitor",{mode:f.mode.value,delay:+f.delay.value,limit:+f.limit.value,quiet:+f.quiet.value,notify:f.notify.checked,preview:f.preview.checked});
    if(!dlg.open)return;
    $("watchStatus").textContent=data?.cfg?"Saved":(data?.error||"Could not save.");
    if(data?.cfg)refresh(data);
  };
  dlg.showModal();refresh(m);
  const chat=S.current;
  const timer=setInterval(()=>{if(chat!==S.current)dlg.close();else if(S.dialog_watch)refresh(S.dialog_watch)},1200);
  function cleanup(){clearInterval(timer);dlg.remove()}
  dlg.onclose=cleanup;
}
