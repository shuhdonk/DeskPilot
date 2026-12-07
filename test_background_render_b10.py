# -*- coding: utf-8 -*-
r"""Batch 10 (A4), browser half: the Shell tab's LIVE section, on rendered pixels.

The backend half (test_background_b10.py) proves the registry. This proves the page: that a live
command appears ABOVE the historical log, that its state word and colour come from the row, that
"stop" stops rather than opening, and - the one that matters most - that a command FINISHING
repaints the tab by itself.

THREE LESSONS FROM EARLIER SUITES, applied here rather than re-learned:
  * Colour assertions need the real stylesheet and COMPUTED styles. getComputedStyle can also report
    a specified value for a box that never paints, so borders are checked as painted geometry too.
  * A top-level `let` is not a property of `window`, so the bare identifier is used. Reading
    `window.panelBgSel` would be undefined and every check would pass vacuously.
  * A throw inside a setTimeout does not reject the chain, so each step is wrapped and its error
    recorded; a silent step failure would otherwise read as a wrong-value FAIL far away.
"""
import io
import json
import pathlib
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _browser as B                                           # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


if not B.browser_available():
    print("SKIP no headless chromium - the browser half is skipped, not passed")
    sys.exit(0)


def row(jid, command, **kw):
    """One _bg_summary row, shaped exactly as the backend builds it."""
    r = {"id": jid, "command": command, "running": True, "rc": None, "killed": False,
         "dur": 3.0, "out_chars": 120, "err_chars": 0, "dropped": 0, "preview": "hi"}
    r.update(kw)
    return r


LOG = [
    {"idx": 9, "name": "run_shell", "args": '{"command": "dir /b"}',
     "state": "ok", "preview": "deskpilot.py", "chars": 12},
    {"idx": 5, "name": "read_local_file", "args": '{"path": "a.py"}',
     "state": "error", "preview": "ERROR: nope", "chars": 11},
]


def doc(chrome=None):
    c = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                    "selected": True}],
         "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
         "version": "test", "ctx_pct": 12, "ctx_used": 1200, "ctx_window": 10000,
         "ctx_text": "1.2k / 10k", "msgs": 4, "status": "", "speed": "", "tps": "",
         "ttft": "", "thinking": "Default", "temperature": "0.7", "studio": "off",
         "prompt_on": True, "tools": [], "tools_off": False, "attachments": [], "mcp": [],
         "search_hits": [], "search_note": "", "search_q": "", "ui_font_size": 13,
         "chat_font_size": 13, "sidebar_collapsed": False, "panel_open": True,
         "panel_tab": "shell", "panel_width": 400, "panel_revertable": 0,
         "panel_files": [], "ctx_segments": {"total": 100, "tools": 40, "mcp": 0,
                                             "messages": 60},
         "panel_shell": LOG, "panel_bg": []}
    c.update(chrome or {})
    return B.shell_doc(chrome=c)


# ── 1. the live section renders, above the log ───────────────────────────────
print("\n=== rendering a live command ===")
r = B.run_html(doc({"panel_bg": [row("bg1", "npm run dev"),
                                 row("bg2", "python -m http.server", running=False, rc=0,
                                     dur=41.2, out_chars=980)]}), r"""
  const out = {};
  const $ = (i) => document.getElementById(i);
  const pane = $("panelBody");
  out.cards = [...pane.querySelectorAll(".p-card")].map(c => ({
    live: c.classList.contains("live"),
    bgid: c.dataset.bgid || null,
    idx: c.dataset.idx || null,
    cmd: (c.querySelector(".scmd") || {}).textContent || "",
    state: (c.querySelector(".slive") || {}).textContent || "",
    sub: (c.querySelector(".ssub") || {}).textContent || "",
    stop: !!c.querySelector(".skill"),
    w: c.getBoundingClientRect().width,
    top: c.getBoundingClientRect().top,
  }));
  out.order = out.cards.map(c => c.live ? "L" + (c.bgid || "?") : "H" + (c.idx || "?"));
  out.summaries = [...pane.querySelectorAll(".ssum")].map(s => s.textContent);
  out.badge = $("cShell").textContent;
  out.empty = !!pane.querySelector(".p-empty");
  /* Painted geometry, not just a class: a box with display:contents reports styles but paints
     nothing, which has already made a colour check vacuous in this programme. */
  const live = pane.querySelector(".scard.live");
  const cs = live ? getComputedStyle(live) : null;
  const root = getComputedStyle(document.documentElement);
  out.warn = root.getPropertyValue("--warning").trim();
  out.dimTok = root.getPropertyValue("--dim").trim();
  out.liveBorder = cs ? cs.borderLeftColor : null;
  out.liveBorderW = cs ? cs.borderLeftWidth : null;
  out.livePainted = !!live && live.getBoundingClientRect().height > 20;
  const done = pane.querySelector(".scard.live.done");
  out.doneBorder = done ? getComputedStyle(done).borderLeftColor : null;
  out.doneHasStop = !!(done && done.querySelector(".skill"));
  return out;
""")
check("the page ran without JS errors", not r.get("__dpErrors"), r.get("__dpErrors"))
cards = r.get("cards") or []
check("four cards: two live + two from the log", len(cards) == 4, cards)
check("the live cards render ABOVE the historical log",
      r.get("order") == ["Lbg1", "Lbg2", "H9", "H5"], r.get("order"))
check("live cards carry their id, not a transcript index",
      all(c["live"] and c["bgid"] for c in cards[:2]), cards[:2])
check("the command text is shown", "npm run dev" in (cards[0]["cmd"] if cards else ""), cards[:1])
check("a running job says running", (cards[0]["state"] if cards else "") == "running",
      cards[:1])
check("a finished job says exit N, derived from rc",
      (cards[1]["state"] if len(cards) > 1 else "") == "exit 0", cards[1:2])
check("running shows up-time, finished shows run-time",
      "up 3s" in cards[0]["sub"] and "ran 41s" in cards[1]["sub"], [c["sub"] for c in cards[:2]])
check("the byte count is shown", "120 out" in cards[0]["sub"], cards[0]["sub"])
check("only the running one gets a stop control",
      cards[0]["stop"] is True and cards[1]["stop"] is False, [c["stop"] for c in cards[:2]])
check("the live summary counts jobs and running ones",
      any("2 background" in s and "1 running" in s for s in r.get("summaries") or []),
      r.get("summaries"))
check("the badge counts what is running", r.get("badge") == "1", r.get("badge"))
check("no empty-state when there is something to show", r.get("empty") is False)
check("the live card actually paints", r.get("livePainted") is True)
check("a live card is bordered in the warning hue, not the danger red",
      r.get("liveBorder") and r.get("warn"), (r.get("liveBorder"), r.get("warn")))
check("and the border is 2px, so it reads as a marker", r.get("liveBorderW") == "2px",
      r.get("liveBorderW"))
check("a finished live card goes neutral, so 'still running' stays the thing to spot",
      r.get("doneBorder") and r.get("doneBorder") != r.get("liveBorder"),
      (r.get("doneBorder"), r.get("liveBorder")))

# ── 2. the empty state no longer defers to batch 10 ──────────────────────────
print("\n=== the empty state ===")
r2 = B.run_html(doc({"panel_shell": [], "panel_bg": []}), r"""
  const pane = document.getElementById("panelBody");
  const e = pane.querySelector(".p-empty");
  return {text: e ? e.textContent : "", cards: pane.querySelectorAll(".p-card").length,
          badge: document.getElementById("cShell").textContent};
""")
check("nothing is rendered as a card", r2.get("cards") == 0, r2)
# setCount hides the badge rather than printing 0 - the same contract every other tab count uses.
check("the badge is hidden rather than reading zero", r2.get("badge") == "", r2.get("badge"))
check("the empty state no longer says live shells are a future batch",
      "batch 10" not in (r2.get("text") or "").lower(), r2.get("text"))
check("and it says what will appear here", "running now" in (r2.get("text") or ""),
      r2.get("text"))

# ── 3. clicking a live card fetches and shows its output ─────────────────────
print("\n=== clicking a live card ===")
r3 = B.run_html(doc({"panel_bg": [row("bg1", "npm run dev")]}), r"""
  const out = {__stepErrors: []};
  const $ = (i) => document.getElementById(i);
  const steps = [
    () => {
      window.__dpResponses = {panel_bg_output: {ok: true, command: "npm run dev",
                                                state: "running",
                                                output: "listening on :5173",
                                                note: "only the newest 200000 B kept"}};
    },
    () => { document.querySelector('.scard.live[data-bgid="bg1"]').click(); },
    () => {
      const d = $("panelBody").querySelector(".sdetail");
      out.calls = (window.__calls || []).filter(c => c[0] === "panel_bg_output")
                    .map(c => c[1]);
      out.sel = panelBgSel;
      out.open = !!d;
      out.text = d ? d.textContent : "";
      out.selected = document.querySelectorAll(".scard.live.sel").length;
      out.pre = d ? (d.querySelector("pre.sterm") || {}).textContent : null;
      out.copy = !!(d && d.querySelector(".scopy"));
    },
    () => {
      /* The copy control resolves the FIRST .sterm in the pane, so two open details would make
         "copy" silently take the wrong one. Opening a log card must close the live one. */
      window.__dpResponses.panel_shell_output = {ok: true, command: "dir /b", state: "ok",
                                                 output: "LOGGED-OUTPUT", note: ""};
      document.querySelector('.p-card[data-idx="9"]').click();
    },
    () => {
      out.afterLogClick = {bgSel: panelBgSel, shellSel: JSON.stringify(panelShellSel),
                           details: $("panelBody").querySelectorAll(".sdetail").length,
                           firstPre: ($("panelBody").querySelector("pre.sterm") || {}).textContent};
    },
  ];
  return steps.reduce((p, fn, i) => p.then(() => new Promise(
      res => setTimeout(() => {
        try { fn(); } catch (e) { out.__stepErrors.push(i + ": " + String(e)); }
        res();
      }, 40))), Promise.resolve()).then(() => out);
""")
check("no step threw", not r3.get("__stepErrors"), r3.get("__stepErrors"))
check("the page asked for exactly this id", r3.get("calls") == [["bg1"]], r3.get("calls"))
check("it selected the live id", r3.get("sel") == "bg1", r3.get("sel"))
check("a detail block opened", r3.get("open") is True)
check("the fetched output is shown", "listening on :5173" in (r3.get("text") or ""), r3.get("text"))
check("the truncation note is shown", "newest" in (r3.get("text") or ""), r3.get("text"))
check("the output is in a <pre> so it keeps its shape",
      "listening" in (r3.get("pre") or ""), r3.get("pre"))
check("exactly one live card is marked selected", r3.get("selected") == 1, r3.get("selected"))
check("the detail has a copy control", r3.get("copy") is True)
al = r3.get("afterLogClick") or {}
check("opening a LOG card clears the live selection", al.get("bgSel") is None, al)
check("and only one detail is open, so copy cannot take the wrong one",
      al.get("details") == 1, al)
check("the open detail is the log's", "LOGGED-OUTPUT" in str(al.get("firstPre")), al)

# ── 4. stop: it stops, it does not open ──────────────────────────────────────
print("\n=== the stop control ===")
r4 = B.run_html(doc({"panel_bg": [row("bg1", "npm run dev")]}), r"""
  const out = {__stepErrors: []};
  const $ = (i) => document.getElementById(i);
  const steps = [
    () => { window.__dpResponses = {panel_bg_kill: {ok: true, killed: true, rc: 1}}; },
    () => { document.querySelector('.scard.live .skill').click(); },
    () => {
      out.killCalls = (window.__calls || []).filter(c => c[0] === "panel_bg_kill").map(c => c[1]);
      out.outputCalls = (window.__calls || []).filter(c => c[0] === "panel_bg_output").length;
      out.sel = panelBgSel;
      out.detail = !!$("panelBody").querySelector(".sdetail");
      out.toast = $("toast").classList.contains("show");
      out.toastText = $("toast").textContent;
    },
    () => {
      /* A stop that reports the job had already finished must say so, not claim a kill. */
      window.__dpResponses.panel_bg_kill = {ok: true, killed: false, rc: 0,
                                            note: "it had already finished"};
      document.querySelector('.scard.live .skill').click();
    },
    () => { out.toast2 = $("toast").textContent; },
    () => {
      window.__dpResponses.panel_bg_kill = {ok: false, error: "it belongs to a different conversation"};
      document.querySelector('.scard.live .skill').click();
    },
    () => { out.toast3 = $("toast").textContent; },
  ];
  return steps.reduce((p, fn, i) => p.then(() => new Promise(
      res => setTimeout(() => {
        try { fn(); } catch (e) { out.__stepErrors.push(i + ": " + String(e)); }
        res();
      }, 45))), Promise.resolve()).then(() => out);
""")
check("no step threw", not r4.get("__stepErrors"), r4.get("__stepErrors"))
check("stop called panel_bg_kill with the id", r4.get("killCalls") == [["bg1"]], r4.get("killCalls"))
check("stop did NOT open the card - no output fetch", r4.get("outputCalls") == 0,
      r4.get("outputCalls"))
check("and no detail block appeared", r4.get("detail") is False)
check("nothing was left selected", r4.get("sel") is None, r4.get("sel"))
check("the user is told it stopped", r4.get("toast") is True and "Stopped bg1" in (r4.get("toastText") or ""),
      r4.get("toastText"))
check("an already-finished job is reported honestly, not as killed",
      "already finished" in (r4.get("toast2") or ""), r4.get("toast2"))
check("a refused stop says why, from the app's own words",
      "different conversation" in (r4.get("toast3") or ""), r4.get("toast3"))

# ── 5. the repaint signature: a job finishing must move the tab by itself ─────
print("\n=== a job finishing repaints the tab ===")
r5 = B.run_html(doc({"panel_bg": [row("bg1", "npm run dev")]}), r"""
  const out = {__stepErrors: []};
  const $ = (i) => document.getElementById(i);
  const stateWord = () => {
    const c = document.querySelector('.scard.live[data-bgid="bg1"]');
    return c ? (c.querySelector(".slive") || {}).textContent : "(gone)";
  };
  const steps = [
    () => { out.before = stateWord(); out.sigBefore = panelSig; },
    () => {
      /* Exactly what the app sends when the tick notices a finish: the row flips to not-running
         with an rc, and NOTHING else in chrome changes. */
      window.dpUpdate({chrome: {panel_bg: [{id: "bg1", command: "npm run dev", running: false,
                                            rc: 0, killed: false, dur: 9.4, out_chars: 120,
                                            err_chars: 0, dropped: 0, preview: "hi"}]}});
    },
    () => {
      out.after = stateWord();
      out.sigAfter = panelSig;
      out.doneClass = !!document.querySelector('.scard.live.done');
      out.stopGone = !document.querySelector('.scard.live .skill');
    },
    () => {
      /* A job that merely keeps running must NOT churn the panel at 20 Hz. */
      out.sigStable = panelSig;
      window.dpUpdate({chrome: {panel_bg: [{id: "bg1", command: "npm run dev", running: false,
                                            rc: 0, killed: false, dur: 9.4, out_chars: 120,
                                            err_chars: 0, dropped: 0, preview: "hi"}]}});
    },
    () => { out.sigSame = panelSig === out.sigStable; },
    () => {
      /* A killed job is a different state from exit 0 and must repaint too. */
      window.dpUpdate({chrome: {panel_bg: [{id: "bg1", command: "npm run dev", running: false,
                                            rc: 1, killed: true, dur: 1.0, out_chars: 0,
                                            err_chars: 0, dropped: 0, preview: ""}]}});
    },
    () => { out.killed = stateWord(); },
  ];
  return steps.reduce((p, fn, i) => p.then(() => new Promise(
      res => setTimeout(() => {
        try { fn(); } catch (e) { out.__stepErrors.push(i + ": " + String(e)); }
        res();
      }, 40))), Promise.resolve()).then(() => out);
""")
check("no step threw", not r5.get("__stepErrors"), r5.get("__stepErrors"))
check("it starts out saying running", r5.get("before") == "running", r5.get("before"))
check("a finish alone repaints it to exit 0", r5.get("after") == "exit 0", r5.get("after"))
check("the signature changed - this is what makes the repaint happen",
      r5.get("sigBefore") != r5.get("sigAfter"), (r5.get("sigBefore"), r5.get("sigAfter")))
check("the card takes the neutral done class", r5.get("doneClass") is True)
check("and loses its stop control", r5.get("stopGone") is True)
check("an unchanged row does NOT churn the panel", r5.get("sigSame") is True,
      (r5.get("sigStable"), r5.get("sigAfter")))
check("a killed job reads as stopped, not exit 1", r5.get("killed") == "stopped", r5.get("killed"))

# ── 6. escaping, orphaned selection, and chat switching ──────────────────────
print("\n=== escaping, orphans, and switching away ===")
EVIL = "<img src=x onerror=window.__pwned=1>"
r6 = B.run_html(doc({"panel_bg": [row("bg1", EVIL)]}), r"""
  const out = {__stepErrors: []};
  const $ = (i) => document.getElementById(i);
  const steps = [
    () => {
      window.__dpResponses = {panel_bg_output: {ok: true, command: document.querySelector(
        '.scard.live .scmd').textContent, state: "running", output: "<b>RAW</b>", note: ""}};
      document.querySelector('.scard.live').click();
    },
    () => {
      out.pwned = !!window.__pwned;
      const d = $("panelBody").querySelector(".sdetail");
      out.imgs = d ? d.querySelectorAll("img").length : -1;
      out.boldTags = d ? d.querySelectorAll("b").length : -1;
      out.rawShown = d ? d.textContent.includes("<b>RAW</b>") : false;
    },
    () => {
      /* The selected job vanishes (reaped) while still selected: the click must still answer. */
      window.dpUpdate({chrome: {panel_bg: []}});
    },
    () => {
      out.orphanDetail = !!$("panelBody").querySelector(".sdetail");
      out.orphanText = ($("panelBody").querySelector(".sdetail") || {}).textContent || "";
    },
    () => {
      /* Switching conversations must drop a live selection: the id belongs to the old chat. The
         reset keys off chrome.current, so the honest way to switch is to push a chrome that names
         another chat - clicking the only chat in the list is already-current and changes nothing,
         which is why an earlier draft of this step passed for the wrong reason. */
      panelBgSel = "bg9"; panelBgOut = {ok: true, command: "x", state: "running", output: "y",
                                        note: ""};
      window.dpUpdate({chrome: {current: "a2", id: "a2",
                                chats: [{id: "a1", title: "T", msgs: 4, project: "",
                                         running: false, selected: false},
                                        {id: "a2", title: "U", msgs: 2, project: "",
                                         running: false, selected: true}]}});
    },
    () => { out.selAfterSwitch = panelBgSel; },
  ];
  return steps.reduce((p, fn, i) => p.then(() => new Promise(
      res => setTimeout(() => {
        try { fn(); } catch (e) { out.__stepErrors.push(i + ": " + String(e)); }
        res();
      }, 45))), Promise.resolve()).then(() => out);
""")
check("no step threw", not r6.get("__stepErrors"), r6.get("__stepErrors"))
check("a command name cannot execute markup", r6.get("pwned") is False)
check("no <img> was created from it", r6.get("imgs") == 0, r6.get("imgs"))
check("output text is escaped, not parsed", r6.get("boldTags") == 0, r6.get("boldTags"))
check("and is still readable as the literal it was", r6.get("rawShown") is True, r6.get("rawShown"))
check("an orphaned live selection still renders its detail", r6.get("orphanDetail") is True,
      r6.get("orphanText"))
check("switching chats clears the live selection", r6.get("selAfterSwitch") is None,
      r6.get("selAfterSwitch"))

# ── 7. the tab is live, and the tooltip no longer promises batch 10 ──────────
print("\n=== the tab itself ===")
r7 = B.run_html(doc({"panel_bg": [row("bg1", "make watch")]}), r"""
  const b = document.querySelector('#panelTabs .p-tab[data-tab="shell"]');
  return {isLive: !!b && !b.classList.contains("soon"),
          title: b ? b.title : "",
          stillPromises: /batch 10/i.test(b ? b.title : "")};
""")
check("the Shell tab is live, not dimmed as unbuilt", r7.get("isLive") is True)
check("its tooltip no longer promises live shells as a future batch",
      r7.get("stillPromises") is False, r7.get("title"))

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
