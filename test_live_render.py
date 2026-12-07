# -*- coding: utf-8 -*-
r"""Since v1.2.149 Live is the top of the Activity tab ("shell"). Batch 11 (11b/11c): the Live tab, proven in a real browser on painted geometry.

Why a browser suite at all: the backend can publish bytes perfectly and the tab can still show the
first chunk forever, because the panel only repaints when panelSignature() changes. A running
command's ROW COUNT never changes - one command is one row - so a signature term built on length is
inert. That is the exact defect c134 was written about in batch 10, and control c154 re-breaks it
here to prove this suite would notice.

Visual claims are checked on getBoundingClientRect()/scrollTop, not on class names or computed
properties: the project's own lesson is that a computed value can read perfectly correct while
nothing paints that way.
"""
import io
import json
import pathlib
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# Do NOT redirect LOCALAPPDATA here. This suite imports only _browser (it never constructs the app),
# and _browser finds chromium under %LOCALAPPDATA%\ms-playwright - so redirecting it, as an earlier
# draft did, made browser_available() return False and the whole visual half silently SKIP. The skip
# message correctly reported UNVERIFIED rather than passing, which is the only reason this was
# obvious on the first run instead of looking like 40 green checks.
import _browser as B                                                       # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:300]))
    ok += bool(cond)
    fail += (not cond)


if not B.browser_available():
    print("*** SKIP: no chromium - the Live tab is UNVERIFIED, not verified ***")
    sys.exit(1)


def row(rid="lv1", cmd="python train.py", state="running", rc=None, nbytes=1200, kind="shell",
        elapsed=3.5, sid=""):
    return {"id": rid, "name": "run_shell", "kind": kind, "summary": cmd, "state": state,
            "rc": rc, "bytes": nbytes, "dropped": 0, "elapsed": elapsed, "sid": sid}


def doc(chrome=None):
    c = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                    "selected": True}],
         "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
         "version": "test", "ctx_pct": 12, "ctx_used": 1200, "ctx_window": 10000,
         "ctx_text": "1.2k / 10k", "msgs": 4, "status": "", "speed": "", "ttft": "",
         "thinking": "Default", "temperature": "0.7", "studio": "off", "prompt_on": True,
         "tools": [], "tools_off": False, "attachments": [], "mcp": [], "search_hits": [],
         "search_note": "", "search_q": "", "ui_font_size": 13, "chat_font_size": 13,
         "sidebar_collapsed": False, "panel_open": True, "panel_tab": "live",
         "panel_width": 460, "panel_revertable": 0, "panel_files": [],
         "ctx_segments": {"total": 100, "tools": 40, "mcp": 0, "messages": 60},
         "panel_shell": [], "panel_bg": [], "panel_agents": [], "panel_plan": [],
         "panel_live": []}
    c.update(chrome or {})
    return B.shell_doc(chrome=c)


# The b10 step harness: each step runs in its own setTimeout so a throw inside one is recorded
# rather than silently rejecting the chain, and DOM work between steps gets a tick to land.
# burn(N) is expanded HERE, in Python: inside the r""" bodies below it is literal text, and a first
# draft left it to JavaScript, where `burn` does not exist - the script threw ReferenceError and the
# whole section died instead of testing anything.
def steps_js(body, gap=60):
    # Each burned step must be a real no-op ARROW FUNCTION. A first draft emitted bare `()`, which
    # is a call expression with no callee - a syntax error inside the array literal, so the whole
    # script would have failed to parse rather than test nothing.
    body = re.sub(r"burn\((\d+)\)",
                  lambda m: "() => {},\n    " * (int(m.group(1)) - 1) + "() => {}", body)
    return ("const out = {__stepErrors: []};\n" + body +
            "\nreturn steps.reduce((p, fn, i) => p.then(() => new Promise("
            "res => setTimeout(() => { try { fn(); } catch (e) "
            "{ out.__stepErrors.push(i + ': ' + String(e)); } res(); }, %d))), "
            "Promise.resolve()).then(() => out);" % gap)


# No Python burn() helper: every burn(N) in this file sits inside a raw JS body, so steps_js()'s
# regex is the only thing that ever expands them. A Python function with the same name was dead code
# that read as wired - the exact class of defect batch 10 shipped twice.


# A STATEFUL fake for the two Live methods, mirroring _panel_live_output's real contract: return
# text[since:], report next = total kept, pass the note through.
#
# Why not window.__dpResponses: that stub answers every call with the SAME staged object, so a poll
# loop that correctly asks for the next delta is handed the whole tail again and correctly appends it
# twice. The first draft of this suite blamed the page for "COPY MECOPY ME" and doubled offsets - the
# fake was the bug. A stub that ignores its own arguments cannot prove delta semantics, and a test
# that fails against a bad fake gets "fixed" by weakening the assertion, which is how a real
# regression ends up blessed. api() reads window.pywebview.api at CALL time, so replacing it here is
# picked up without touching the page.
LIVE_STUB = r"""
  window.__liveStore = {};
  window.__feed = (id, s) => {
    const st = window.__liveStore[id] || (window.__liveStore[id] =
      {text: '', state: 'running', rc: null, note: ''});
    st.text += s;
  };
  window.__setState = (id, state, rc, note) => {
    const st = window.__liveStore[id] || (window.__liveStore[id] =
      {text: '', state: 'running', rc: null, note: ''});
    st.state = state; st.rc = (rc === undefined ? null : rc); st.note = note || '';
  };
  (function () {
    const real = window.pywebview.api;
    window.pywebview.api = new Proxy({}, {get: (_t, k) => (...a) => {
      if (k === 'panel_live_output') {
        window.__calls.push([String(k), a]);
        const id = String(a[0]);
        const since = Number(a[1] || 0);
        const st = window.__liveStore[id] || (window.__liveStore[id] =
          {text: '', state: 'running', rc: null, note: ''});
        return Promise.resolve({ok: true,
          output: since >= st.text.length ? '' : st.text.slice(since),
          next: st.text.length, state: st.state, rc: st.rc, bytes: st.text.length,
          elapsed: 1.0, note: st.note});
      }
      if (k === 'panel_live_clear') {
        window.__calls.push([String(k), a]);
        const n = Object.keys(window.__liveStore).length;
        window.__liveStore = {};
        return Promise.resolve({ok: true, cleared: n});
      }
      /* Passthrough: the underlying stub already records the call, so pushing here too would
         double-count every non-Live method and make call-count assertions meaningless. */
      return real[k](...a);
    }, has: () => true});
  })();
"""


# ── 1. the tab exists and is reachable ─────────────────────────────────────
print("=== 1. the tab is in the strip and opens ===")
r = B.run_html(doc({"panel_live": [row()]}), steps_js(r"""
  const $ = (i) => document.getElementById(i);
  const tabs = [...document.querySelectorAll('#panelTabs .p-tab')].map(b => b.dataset.tab);
  const live = document.querySelector('#panelTabs .p-tab[data-tab="shell"]');
  const lr = live.getBoundingClientRect();
  const steps = [
    () => {
      out.tabs = tabs;
      out.painted = lr.width > 0 && lr.height > 0;
      /* The tab's OWN label span, not the button's textContent - that also contains the badge
         count, so the whole button reads "Live1" and an equality check on the label fails. */
      out.label = (live.querySelector("span") || {}).textContent;
      out.badge = $('cShell') ? $('cShell').textContent : null;
      out.badgeShown = !!($('cShell') && !$('cShell').classList.contains('hidden'));
    },
    () => { live.click(); },
    burn(12),
    () => {
      /* NO card was clicked. The running command must have opened itself - a tab whose whole point
         is "watch it happen" cannot start as a list of collapsed rows. (Owner, 2026-11-12: "the
         current live one should always be expanded by default".) */
      out.cards = document.querySelectorAll('.lv-card').length;
      out.cmd = (document.querySelector('.lv-cmd') || {}).textContent;
      out.pill = (document.querySelector('.lv-pill') || {}).textContent;
      out.autoOpen = !!document.querySelector('.lv-body');
      out.autoSel = liveDebug().sel;
      out.tailPainted = (() => { const t = document.querySelector('.lv-tail');
        return !!t && t.getBoundingClientRect().height > 0; })();
      out.calls = window.__calls.map(c => c[0]);
    },
    () => { document.querySelector('.lv-head').click(); },   // collapse it
    burn(4),
    () => {
      out.collapsed = !document.querySelector('.lv-body');
      out.selNull = liveDebug().sel === null;
      out.dismissed = liveDebug().dismissed;
    },
    () => {
      /* A chrome push while it is running must NOT re-open what the user just closed, or the card
         is impossible to collapse (pushes arrive every ~50 ms). */
      window.dpUpdate({chrome: {panel_live: [{id: "lv1", name: "run_shell", kind: "shell",
          summary: "python train.py", state: "running", rc: null, bytes: 4200, dropped: 0,
          elapsed: 6.0, sid: ""}]}});
    },
    burn(4),
    () => { out.staysClosed = !document.querySelector('.lv-body');
           out.stillThere = document.querySelectorAll('.lv-card').length; },
  ];
"""))
check("no step threw", not r.get("__stepErrors"), r.get("__stepErrors"))
check("five tabs", r.get("tabs") == ["files", "plan", "agents", "shell", "context"], r.get("tabs"))
check("the Live tab is PAINTED (not just in the DOM)", r.get("painted") is True, r)
check("it is labelled Activity", (r.get("label") or "").strip() == "Activity", r.get("label"))
check("the badge counts the one RUNNING command", r.get("badge") == "1"
      and r.get("badgeShown") is True, (r.get("badge"), r.get("badgeShown")))
check("clicking it renders one card", r.get("cards") == 1, r.get("cards"))
check("the card shows the command", r.get("cmd") == "python train.py", r.get("cmd"))
check("and a running pill", r.get("pill") == "running", r.get("pill"))
check("the running card OPENED ITSELF, with no click", r.get("autoOpen") is True, r)
check("and it is the running command that got selected", r.get("autoSel") == "lv1",
      r.get("autoSel"))
check("its tail is PAINTED", r.get("tailPainted") is True, r)
check("auto-expand starts the fetch", "panel_live_output" in (r.get("calls") or []),
      r.get("calls"))
check("clicking the open card collapses it", r.get("collapsed") is True, r)
check("and clears the selection", r.get("selNull") is True, r.get("selNull"))
check("recording the dismissal", r.get("dismissed") == ["lv1"], r.get("dismissed"))
check("a further push does NOT re-open what the user closed", r.get("staysClosed") is True, r)
check("while the card itself is still listed", r.get("stillThere") == 1, r.get("stillThere"))

# ── 2. the badge must not light for finished work ─────────────────────────
print("\n=== 2. the badge means 'running', not 'rows' ===")
r2 = B.run_html(doc({"panel_live": [row(state="ok", rc=0, nbytes=900),
                                    row("lv2", "dir", "error", 1, 40)]}), steps_js(r"""
  const $ = (i) => document.getElementById(i);
  const steps = [
    () => {
      out.badge = $('cShell').textContent;
      out.shown = !$('cShell').classList.contains('hidden');
      out.cards = document.querySelectorAll('.lv-card').length;
      /* Nothing is running, so nothing auto-opens: the default is for the LIVE command, not a
         rule that some card must always be expanded. */
      out.autoOpen = !!document.querySelector('.lv-body');
      out.sel = liveDebug().sel;
      out.pills = [...document.querySelectorAll('.lv-card .lv-pill')]
                   .map(p => p.textContent).filter(t => /exit|ok/.test(t));
    },
  ];
"""))
check("no step threw", not r2.get("__stepErrors"), r2.get("__stepErrors"))
check("finished rows are left to the list below", r2.get("cards") == 0, r2.get("cards"))
check("but finished rows do NOT auto-expand", r2.get("autoOpen") is False
      and r2.get("sel") is None, (r2.get("autoOpen"), r2.get("sel")))
check("but the badge is hidden - finished work is not asking for attention",
      r2.get("shown") is False or r2.get("badge") == "0",
      (r2.get("badge"), r2.get("shown")))
# ── 3. THE SIGNATURE: bytes advance ⇒ the tab repaints ─────────────────────
print("\n=== 3. bytes advancing repaints the card (the c154 target) ===")
r3 = B.run_html(doc({"panel_live": [row(nbytes=1200)]}), steps_js(r"""
  const word = () => {
    const c = document.querySelector('.lv-card[data-lvid="lv1"]');
    if (!c) return '(gone)';
    const p = [...c.querySelectorAll('.lv-pill')].map(x => x.textContent).join(' | ');
    return p;
  };
  const steps = [
    () => { out.before = word(); out.sigBefore = panelSig; },
    () => {
      /* Exactly what a chrome push looks like when a command has produced more output and NOTHING
         else changed: same id, same state, same row count. Only bytes moved. */
      window.dpUpdate({chrome: {panel_live: [{id: "lv1", name: "run_shell", kind: "shell",
          summary: "python train.py", state: "running", rc: null, bytes: 9600, dropped: 0,
          elapsed: 3.5, sid: ""}]}});
    },
    () => { out.after = word(); out.sigAfter = panelSig; },
    () => {
      /* A push that changes nothing must NOT churn the panel. */
      window.dpUpdate({chrome: {panel_live: [{id: "lv1", name: "run_shell", kind: "shell",
          summary: "python train.py", state: "running", rc: null, bytes: 9600, dropped: 0,
          elapsed: 3.5, sid: ""}]}});
    },
    () => { out.stable = panelSig === out.sigAfter; },
    () => {
      /* A finish is a different state and must repaint too. */
      window.dpUpdate({chrome: {panel_live: [{id: "lv1", name: "run_shell", kind: "shell",
          summary: "python train.py", state: "ok", rc: 0, bytes: 9600, dropped: 0,
          elapsed: 4.1, sid: ""}]}});
    },
    () => { out.done = word(); out.cardRunClass =
             !!document.querySelector('.lv-card.run'); },
  ];
"""))
check("no step threw", not r3.get("__stepErrors"), r3.get("__stepErrors"))
check("before: the card reports the first byte count", "1.2k out" in (r3.get("before") or ""),
      r3.get("before"))
check("after: the SAME row with more bytes repaints the card",
      "9.6k out" in (r3.get("after") or ""), r3.get("after"))
check("the signature changed - this is what makes the repaint happen",
      r3.get("sigBefore") != r3.get("sigAfter"),
      (r3.get("sigBefore"), r3.get("sigAfter")))
check("an identical push does not churn it", r3.get("stable") is True, r3.get("stable"))
check("finishing repaints it to exit 0", "exit 0" in (r3.get("done") or ""), r3.get("done"))
check("and the running highlight comes off", r3.get("cardRunClass") is False,
      r3.get("cardRunClass"))

# ── 4. deltas: append, never re-send ───────────────────────────────────────
print("\n=== 4. the tail is a delta, appended not replaced ===")
r4 = B.run_html(doc({"panel_live": [row()]}), steps_js(LIVE_STUB + r"""
  const tail = () => { const t = document.querySelector('.lv-tail'); return t ? t.textContent : null; };
  const fetches = () => window.__calls.filter(c => c[0] === 'panel_live_output')
                                     .map(c => c[1][1]);
  const steps = [
    () => { window.__feed('lv1', 'chunk one\n'); },
    burn(14),
    () => { out.firstSince = fetches()[0]; out.afterFirst = tail(); },
    () => { window.__feed('lv1', 'chunk two\n'); },
    burn(14),
    () => { out.afterSecond = tail(); out.since = fetches(); },
    () => { window.__setState('lv1', 'ok', 0,
             'output exceeded the 256 KB tail; 4,096 bytes were dropped'); },
    burn(14),
    () => { out.note = (document.querySelector('.lv-note') || {}).textContent;
           out.final = tail(); out.sinceFinal = fetches(); },
  ];
""", gap=60))
check("no step threw", not r4.get("__stepErrors"), r4.get("__stepErrors"))
check("the first fetch asks for offset 0", r4.get("firstSince") == 0, r4.get("firstSince"))
check("the first chunk renders", (r4.get("afterFirst") or "").startswith("chunk one"),
      r4.get("afterFirst"))
check("the second fetch asks for the NEXT offset, not 0 (a delta, not a resend)",
      10 in (r4.get("since") or []), r4.get("since"))
check("the second chunk is APPENDED, not a replacement",
      (r4.get("afterSecond") or "") == "chunk one\nchunk two\n", repr(r4.get("afterSecond")))
check("no chunk is ever shown twice (the stateless-stub failure mode)",
      (r4.get("final") or "").count("chunk one") == 1
      and (r4.get("final") or "").count("chunk two") == 1, repr(r4.get("final")))
check("a truncation note is shown to the user", "dropped" in (r4.get("note") or ""),
      r4.get("note"))

# ── 5. follow: sticks to bottom, and yields to a scroll up ─────────────────
print("\n=== 5. auto-scroll follows, and stops fighting the user ===")
LONG = "\n".join("line %d" % i for i in range(400))
r5 = B.run_html(doc({"panel_live": [row()]}), steps_js(LIVE_STUB + r"""
  const geom = () => {
    const t = document.querySelector('.lv-tail');
    if (!t) return null;
    return {top: Math.round(t.scrollTop), max: Math.round(t.scrollHeight - t.clientHeight),
            h: Math.round(t.getBoundingClientRect().height)};
  };
  const btn = () => { const b = document.querySelector('[data-livefollow]');
                      return b ? {text: b.textContent, on: b.classList.contains('on')} : null; };
  const steps = [
    () => { window.__feed('lv1', __LONG__); },
    burn(14),
    () => { out.followDefault = btn(); out.scrolled = geom(); },
    () => {
      /* A deliberate drag upward must turn following off, or the next chunk yanks the user back
         to the bottom while they are reading the middle. */
      const t = document.querySelector('.lv-tail');
      t.scrollTop = 40;
      t.dispatchEvent(new Event('scroll'));
    },
    burn(4),
    () => { out.afterScroll = btn(); out.stayed = geom(); },
    () => { window.__feed('lv1', '\nMORE\n'); },
    burn(14),
    () => { out.afterChunk = geom(); out.text = document.querySelector('.lv-tail').textContent; },
  ];
""".replace("__LONG__", json.dumps(LONG)), gap=60))
check("no step threw", not r5.get("__stepErrors"), r5.get("__stepErrors"))
check("following is ON by default", (r5.get("followDefault") or {}).get("on") is True,
      r5.get("followDefault"))
check("and the tail is PAINTED scrolled to the bottom",
      (r5.get("scrolled") or {}).get("h", 0) > 0
      and abs((r5.get("scrolled") or {}).get("top", -1)
              - (r5.get("scrolled") or {}).get("max", -999)) <= 2, r5.get("scrolled"))
check("scrolling up switches following off", (r5.get("afterScroll") or {}).get("on") is False,
      r5.get("afterScroll"))
check("the position is kept, not yanked back", (r5.get("stayed") or {}).get("top", -1) < 200,
      r5.get("stayed"))
check("a new chunk does NOT drag the reader to the bottom",
      (r5.get("afterChunk") or {}).get("top", 9e9) < 300, r5.get("afterChunk"))
check("while the text still arrives", "MORE" in (r5.get("text") or ""),
      (r5.get("text") or "")[-40:])

# ── 5b. the ~1-in-8 flake in "following is ON by default" was a REAL bug ──────────────
# A scroll event is dispatched at the NEXT rendering opportunity, not synchronously, so it can land
# after liveAttach()'s setTimeout(0) has cleared its `programmatic` guard AND after a panel repaint
# replaced the element that the handler closed over (the panel body is rewritten wholesale on every
# push). A detached element reports scrollTop 0 while panelLiveScroll holds the NEW node's large
# value, so the "the user dragged up" comparison reads true and following switches itself OFF with
# no gesture at all. Measured in _scratch/_detached_scroll.py: nodeDetachedWhenItFired True,
# scrollTopSeenByHandler 0, panelLiveScroll 1500 -> up true.
#
# Reproducing the RACE would just add another flake, so construct the precondition instead: capture
# the tail, force a repaint so it is detached, then deliver the late scroll on the OLD node.
# The opposite case - a real drag on the CONNECTED node must still turn following off - is already
# pinned by "scrolling up switches following off" above, so it is not repeated here.
print("\n=== 5b. a late scroll from a DETACHED tail must not turn following off ===")
r5b = B.run_html(doc({"panel_live": [row()]}), steps_js(LIVE_STUB + r"""
  const btn = () => { const b = document.querySelector('[data-livefollow]');
                      return b ? {text: b.textContent, on: b.classList.contains('on')} : null; };
  const steps = [
    () => { window.__feed('lv1', __LONG__); },
    burn(14),
    () => {
      out.before = btn();
      const t = document.querySelector('.lv-tail');
      out.hadTail = !!t;
      // Put it at the bottom so panelLiveScroll is large - the value the stale handler compares
      // against. Follow is ON here, so the app already did this itself; assert it rather than trust.
      out.topBefore = t ? Math.round(t.scrollTop) : null;
      window.__stale = t;                      // keep the reference on purpose
    },
    burn(4),
    () => { window.__feed('lv1', '\nMORE\n'); },   // repaint replaces the tail element
    burn(10),
    () => {
      const now = document.querySelector('.lv-tail');
      out.replaced = !!(window.__stale && now && window.__stale !== now);
      out.staleDetached = !!(window.__stale && !window.__stale.isConnected);
      out.staleReadsZero = !!(window.__stale && window.__stale.scrollTop === 0);
      out.newTop = now ? Math.round(now.scrollTop) : null;
      // The app's OWN programmatic scroll, delivered late - no user involved.
      if (window.__stale) window.__stale.dispatchEvent(new Event('scroll'));
    },
    burn(4),
    () => { out.after = btn(); },
  ];
""".replace("__LONG__", json.dumps(LONG)), gap=60))
check("no step threw", not r5b.get("__stepErrors"), r5b.get("__stepErrors"))
check("the fixture had a tail scrolled away from the top",
      r5b.get("hadTail") is True and (r5b.get("topBefore") or 0) > 0, r5b)
check("the repaint really replaced the tail element", r5b.get("replaced") is True, r5b)
check("and the captured node is detached (the precondition the bug needs)",
      r5b.get("staleDetached") is True, r5b)
check("a detached node reports scrollTop 0, which is what makes the comparison lie",
      r5b.get("staleReadsZero") is True, r5b)
check("the live tail is at its bottom, so panelLiveScroll is large",
      (r5b.get("newTop") or 0) > 0, r5b)
check("following was ON before the stale event",
      (r5b.get("before") or {}).get("on") is True, r5b.get("before"))
check("a stale scroll from the detached node does NOT turn following off",
      (r5b.get("after") or {}).get("on") is True, r5b.get("after"))

# ── 6. copy uses the one delegated handler and the real bridge ─────────────
print("\n=== 6. copy goes through the bridge, not a nonexistent helper ===")
r6 = B.run_html(doc({"panel_live": [row()]}), steps_js(LIVE_STUB + r"""
  const steps = [
    () => { window.__feed('lv1', 'COPY ME'); window.__setState('lv1', 'ok', 0, ''); },
    burn(12),
    () => { out.hasCopy = !!document.querySelector('.lv-body .scopy');
           out.tail = (document.querySelector('.lv-tail') || {}).textContent; },
    () => { document.querySelector('.lv-body .scopy').click(); },
    burn(3),
    () => {
      out.copyCalls = window.__calls.filter(c => c[0] === 'copy_text').map(c => c[1][0]);
      out.errors = (window.__dpErrors || []);
      out.relabelled = (document.querySelector('.lv-body .scopy') || {}).textContent;
    },
  ];
"""))
check("no step threw", not r6.get("__stepErrors"), r6.get("__stepErrors"))
check("the open tail offers copy", r6.get("hasCopy") is True, r6)
check("the tail holds the text exactly once", (r6.get("tail") or "") == "COPY ME",
      repr(r6.get("tail")))
check("copy calls the bridge ONCE with the tail text",
      (r6.get("copyCalls") or []) == ["COPY ME"], r6.get("copyCalls"))
check("and the control confirms it", r6.get("relabelled") == "copied", r6.get("relabelled"))
check("and nothing threw (the first draft called a function that does not exist)",
      not (r6.get("errors") or []), r6.get("errors"))

# ── 7. one detail at a time, and who may take over the open card ──────────
print("\n=== 7. only one detail open; auto-open never interrupts reading ===")
r7 = B.run_html(doc({"panel_live": [row("lv2", "sleep")], "panel_shell": [
        {"idx": 5, "name": "run_shell", "args": "old", "kind": "shell", "state": "ok", "chars": 3}]}),
    steps_js(LIVE_STUB + r"""
  const push = (rows) => window.dpUpdate({chrome: {panel_live: rows}});
  const R = (id, state) => ({id: id, name: "run_shell", kind: "shell", summary: id, state: state,
                             rc: state === "ok" ? 0 : null, bytes: Math.random(), elapsed: 1});
  const open = () => document.querySelectorAll('#panelBody .lv-body').length + "/"
                   + document.querySelectorAll('#panelBody .sdetail').length;
  const steps = [
    () => { out.auto = open() + liveDebug().sel; },
    () => { push([R("lv2", "ok")]); }, burn(2),
    () => { out.finished = open() + liveDebug().sel; },
    () => { push([R("lv3", "running"), R("lv2", "ok")]); }, burn(2),
    () => { out.next = open() + liveDebug().sel; },
    () => { document.querySelector('.scard[data-idx="5"]').click(); }, burn(2),
    () => { push([R("lv3", "running")]); }, burn(2),
    () => { out.reading = open() + liveDebug().sel; },
    () => { document.querySelector('.scard[data-idx="5"]').click(); }, burn(2),
    () => { out.closed = open() + liveDebug().sel; },
  ];
"""))
check("no step threw", not r7.get("__stepErrors"), r7.get("__stepErrors"))
check("the running command opened itself", r7.get("auto") == "1/0lv2", r7)
check("*** its output stays when it finishes ***", r7.get("finished") == "1/0lv2", r7)
check("*** the next command takes its place ***", r7.get("next") == "1/0lv3", r7)
check("*** an older command you opened is not closed by a running one ***",
      r7.get("reading") == "0/1null", r7)
check("a second click closes it, and the running one opens again", r7.get("closed") == "1/0lv3", r7)

# ── 8. the empty state must explain, not look broken ───────────────────────
print("\n=== 8. empty state ===")
r8 = B.run_html(doc({"panel_live": []}), steps_js(r"""
  const steps = [
    () => {
      const e = document.querySelector('#panelBody .p-empty');
      const b = document.querySelector('#panelBody');
      out.text = e ? e.textContent : null;
      out.painted = !!e && e.getBoundingClientRect().height > 0;
      out.bodyPainted = b.getBoundingClientRect().height > 0;
      out.calls = window.__calls.map(c => c[0]).filter(k => k.indexOf('panel_live') === 0);
    },
  ];
"""))
check("no step threw", not r8.get("__stepErrors"), r8.get("__stepErrors"))
check("the empty state is PAINTED, not a blank pane", r8.get("painted") is True, r8)
check("an idle tab makes NO bridge calls", r8.get("calls") == [], r8.get("calls"))

# ── 9. chat switch must not carry an open card across ──────────────────────
print("\n=== 9. switching chats closes the open card ===")
r9 = B.run_html(doc({"panel_live": [row()]}), steps_js(LIVE_STUB + r"""
  const steps = [
    () => { window.__feed('lv1', 'secret'); },
    burn(10),
    () => { out.openBefore = !!document.querySelector('.lv-body'); out.selBefore = liveDebug().sel; },
    () => {
      window.dpUpdate({chrome: {current: "a2", id: "a2",
                                chats: [{id: "a2", title: "Other", msgs: 1, project: "",
                                         running: false, selected: true}],
                                panel_live: []}});
    },
    burn(4),
    () => {
      out.selAfter = liveDebug().sel;
      out.bodyAfter = !!document.querySelector('.lv-body');
      out.emptyAfter = !!document.querySelector('#panelBody .p-empty');
    },
  ];
"""))
check("no step threw", not r9.get("__stepErrors"), r9.get("__stepErrors"))
check("the card is open before the switch", r9.get("openBefore") is True, r9)
check("and its output was fetched", r9.get("selBefore") == "lv1", r9.get("selBefore"))
check("switching chats drops the selection (no stale id pointing at another chat)",
      r9.get("selAfter") is None, r9.get("selAfter"))
check("the other chat sees the honest empty state, not a stuck detail",
      r9.get("bodyAfter") is False and r9.get("emptyAfter") is True,
      (r9.get("bodyAfter"), r9.get("emptyAfter")))

# ── 10. escaping: a command is untrusted text ──────────────────────────────
print("\n=== 10. markup in a command or its output cannot inject ===")
EVIL = "<img src=x onerror=\"window.__pwned=1\">"
r10 = B.run_html(doc({"panel_live": [row(cmd=EVIL)]}), steps_js(LIVE_STUB + r"""
  const steps = [
    () => { window.__feed('lv1', __E__); },
    burn(12),
    () => {
      out.pwned = !!window.__pwned;
      out.imgs = document.querySelectorAll('.lv-card img, .lv-tail img').length;
      out.shown = (document.querySelector('.lv-cmd') || {}).textContent || '';
      out.tail = (document.querySelector('.lv-tail') || {}).textContent || '';
    },
  ];
""".replace("__E__", json.dumps(EVIL))))
check("no step threw", not r10.get("__stepErrors"), r10.get("__stepErrors"))
check("no image element was created from the command", r10.get("imgs") == 0, r10.get("imgs"))
check("nothing executed", r10.get("pwned") is not True, r10.get("pwned"))
check("the command is shown as literal text", EVIL in (r10.get("shown") or ""),
      r10.get("shown"))
check("and so is its output", EVIL in (r10.get("tail") or ""), (r10.get("tail") or "")[:80])

# ── 11. drain-on-finish: the last chunk must not be lost ────────────────────
print("\n=== 11. a command that finishes still gets its final output drained ===")
r11 = B.run_html(doc({"panel_live": [row(nbytes=8)]}), steps_js(LIVE_STUB + r"""
  const tail = () => { const t = document.querySelector('.lv-tail'); return t ? t.textContent : null; };
  const fetches = () => window.__calls.filter(c => c[0] === 'panel_live_output').length;
  const steps = [
    () => { window.__feed('lv1', 'partial\n'); },
    burn(14),
    () => { out.fetches1 = fetches(); out.text1 = tail(); },
    () => {
      /* The process writes its last line and exits. chrome reports the finish on the NEXT push,
         which is AFTER the final poll - so a poll loop that stops on state !== 'running' loses this
         text permanently, and it is usually the error line that matters most. */
      window.__feed('lv1', 'FINAL ERROR LINE\n');
      window.__setState('lv1', 'ok', 1, 'output exceeded the 256 KB tail; 4,096 bytes were dropped');
    },
    () => { window.dpUpdate({chrome: {panel_live: [{id: "lv1", name: "run_shell", kind: "shell",
        summary: "python train.py", state: "ok", rc: 1, bytes: 23, dropped: 4096, elapsed: 4.0,
        sid: ""}]}}); },
    burn(14),
    () => { out.fetches2 = fetches(); out.text2 = tail();
           out.note = (document.querySelector('.lv-note') || {}).textContent || ''; },
    burn(14),
    () => { out.fetches3 = fetches(); out.settled = liveDebug().settled; },
  ];
""", gap=60))
check("no step threw", not r11.get("__stepErrors"), r11.get("__stepErrors"))
check("while running, the tail is polled and shows what has arrived so far",
      (r11.get("fetches1") or 0) >= 1 and (r11.get("text1") or "") == "partial\n",
      (r11.get("fetches1"), r11.get("text1")))
# Relative counts, deliberately - and NOT an exact delta. A periodic poll can legitimately land in
# the ~120 ms between the finish step and the previous capture, so "exactly one more" would be a
# coin flip. What is deterministic: at least one fetch happens AFTER the finish is observed (the
# drain - proven substantive by the final line appearing below), and NOTHING further happens once
# settled, which is the actual guarantee panelLiveSettled exists to give.
check("after it finishes, the poll fetches again instead of stopping",
      (r11.get("fetches2") or 0) > (r11.get("fetches1") or 0),
      (r11.get("fetches1"), r11.get("fetches2")))
check("so the final line is shown, not lost", "FINAL ERROR LINE" in (r11.get("text2") or ""),
      repr(r11.get("text2")))
check("and the truncation note arrives with it", "dropped" in (r11.get("note") or ""),
      r11.get("note"))
check("then it stops - no polling once settled, so an idle tab costs zero calls",
      r11.get("fetches3") == r11.get("fetches2"),
      (r11.get("fetches2"), r11.get("fetches3")))
check("and the row is marked settled", r11.get("settled") == ["lv1"], r11.get("settled"))

# ── 12. an attachment alone is a sendable message ───────────────────────────
print("\n=== 12. attach a file with nothing typed: Send must work ===")
r12 = B.run_html(doc({"panel_live": []}), steps_js(r"""
  const sends = () => window.__calls.filter(c => c[0] === 'send');
  const steps = [
    () => {
      /* The owner's report: picking a file left the chip sitting there looking ready while Send did
         nothing, because doSend() gated on the TEXT only. The backend has always allowed an empty
         message with attachments. */
      S.attachments = ["C:/shots/thing.png"];
      $("text").value = "";
      window.__calls = [];
    },
    () => { doSend(); },
    burn(3),
    () => { out.attachmentOnly = sends().length; out.arg = (sends()[0] || [null, [null]])[1][0]; },
    () => {
      /* The guard must still refuse a genuinely empty send, or Enter spams turns. */
      S.attachments = [];
      $("text").value = "   ";
      window.__calls = [];
    },
    burn(2),
    () => { doSend(); },
    burn(3),
    () => { out.blankRefused = sends().length === 0; },
    () => {
      /* And text with an attachment still goes through as one message. */
      S.attachments = ["C:/shots/thing.png"];
      $("text").value = "look at this";
      window.__calls = [];
    },
    burn(2),
    () => { doSend(); },
    burn(3),
    () => { out.withText = sends().length; out.textArg = (sends()[0] || [null, [null]])[1][0]; },
  ];
"""))
check("no step threw", not r12.get("__stepErrors"), r12.get("__stepErrors"))
check("an attachment with NO text sends", r12.get("attachmentOnly") == 1, r12)
check("and the text argument is empty rather than a stray placeholder",
      (r12.get("arg") or "") == "", repr(r12.get("arg")))
check("a blank box with nothing attached is still refused", r12.get("blankRefused") is True, r12)
check("text + attachment sends once", r12.get("withText") == 1, r12.get("withText"))
check("carrying the text through", r12.get("textArg") == "look at this", repr(r12.get("textArg")))

# ── 13. an empty RUNNING card says why it is empty ────────────────────────
print("\n=== 13. running + zero output: the card explains itself ===")
# The owner's screenshot was a running card reading "0 captured" / "(no output yet)" with
# nothing else. That is the TRUE state for a command that buffers, but it is also exactly
# what a broken panel would look like, so the card now distinguishes them. Asserted on
# computed style, because an unstyled italic line in the middle of a terminal-looking card
# reads as captured output - the failure class this project already documents.
r13 = B.run_html(doc({"panel_live": [row(nbytes=0)]}), steps_js(LIVE_STUB + r"""
  const steps = [
    /* NO liveOpen() here. A running card auto-expands (that is the shipped behaviour and
       what the owner's screenshot shows), so calling liveOpen() TOGGLES IT SHUT - which is
       how a first draft of this section failed every assertion while the page was fine. */
    burn(25),
    () => {
      out.fetched = (window.__calls || [])
              .filter(c => String(c[0]) === 'panel_live_output').length;
      const el = document.querySelector('.lv-idle');
      out.found = !!el;
      if (el) {
        const cs = getComputedStyle(el);
        out.cursor = cs.cursor;
        out.size = parseFloat(cs.fontSize);
        out.color = cs.color;
        out.border = cs.borderTopStyle;
        out.text = el.textContent;
        const b = el.getBoundingClientRect();
        out.painted = b.width > 40 && b.height > 6;
      }
      /* Must NOT be inside the tail: copy reads .lv-tail textContent, so prose in the
         <pre> would land in the user's clipboard as if it were command output. */
      out.tail = (document.querySelector('.lv-tail') || {}).textContent || '';
      out.idleIsInsideTail = !!(document.querySelector('.lv-tail .lv-idle'));
    },
  ];
"""))
check("no step threw", not r13.get("__stepErrors"), r13.get("__stepErrors"))
check("a fetch landed, so the card is showing a real state", r13.get("fetched", 0) >= 1,
      r13.get("fetched"))
check("a running card with no output yet explains itself", r13.get("found") is True, r13)
check("the explanation is painted, not just in the DOM", r13.get("painted") is True, r13)
check("it is styled as a hint, not as output (dashed border, not clickable)",
      r13.get("border") == "dashed" and r13.get("cursor") != "pointer", r13)
check("it is smaller than the tail text", (r13.get("size") or 99) <= 12, r13.get("size"))
check("it says the buffering is the command's, not the panel's",
      "buffer" in (r13.get("text") or ""), r13.get("text"))
check("it is NOT inside the tail, so copy stays clean",
      r13.get("idleIsInsideTail") is False and "buffer" not in (r13.get("tail") or ""),
      repr(r13.get("tail")))

r13b = B.run_html(doc({"panel_live": [row(state="ok", rc=0, nbytes=0)]}), steps_js(LIVE_STUB + r"""
  const steps = [
    /* A FINISHED card does not auto-expand, so this one does need opening - and the stub
       store defaults to 'running', so the state has to be set for the fetch to agree. */
    () => { window.__setState('lv1', 'ok', 0, ''); },
    () => { liveOpen('lv1'); },                 // v1.2.149: only its open card is still shown
    /* Long wait, and then PROOF a fetch actually landed. The first draft of this check
       asserted "no .lv-idle" after burn(10) = 600ms against a 400ms poll, which passed on
       an idle machine and failed inside the gate where 53 suites are competing for timers:
       asserting absence without proving the state was ever rendered is a vacuous check
       wearing a green badge, and it is the same class of defect this file already calls out
       twice. Assert the fetch happened FIRST, then assert the absence. */
    burn(25),
    () => { out.fetched = (window.__calls || [])
              .filter(c => String(c[0]) === 'panel_live_output').length;
            out.open = !!document.querySelector('.lv-tail');
            out.idleWhenFinished = !!document.querySelector('.lv-idle'); },
  ];
"""))
check("a tail fetch really landed before the absence was asserted", r13b.get("fetched", 0) >= 1,
      r13b.get("fetched"))
check("the finished card was actually open for that check", r13b.get("open") is True, r13b)
check("a FINISHED card with no output does not get the hint - it really was quiet",
      r13b.get("idleWhenFinished") is False, r13b)

r13c = B.run_html(doc({"panel_live": [row(nbytes=1200)]}), steps_js(LIVE_STUB + r"""
  const steps = [
    () => { window.__feed('lv1', 'step one\n'); },
    burn(25),
    () => { out.fetched = (window.__calls || [])
              .filter(c => String(c[0]) === 'panel_live_output').length;
            out.hasOutput = ((document.querySelector('.lv-tail') || {}).textContent || '').trim();
            out.idleWithOutput = !!document.querySelector('.lv-idle'); },
  ];
"""))
check("output did arrive for that check", "step one" in (r13c.get("hasOutput") or ""), r13c)
check("the hint is gone because output is arriving, not because nothing rendered yet",
      r13c.get("fetched", 0) >= 1, r13c.get("fetched"))
check("once output is arriving the hint disappears by itself",
      r13c.get("idleWithOutput") is False, r13c)

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
