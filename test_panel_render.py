# -*- coding: utf-8 -*-
r"""Batch 3, visual proof: the inspector panel as Chromium actually lays it out.

test_inspector_panel.py proves the DATA (real checkpoints -> honest states). This proves the
RENDERING, which no amount of Python can see: whether the panel is really a third column, whether
.main gives up width for it, whether the mirrored sash drags the right way, whether a card click
reaches the bridge. The 2026-11-09 lesson is that a green gate with zero visual proofs passed a
broken sidebar all evening, and the chip-colour and modal-centring defects were both invisible to
grep.

Every section opens with a VACUITY GUARD, per test_shell_render.py: two harnesses passed this week
while testing nothing, one because it dispatched MouseEvent at pointer-capture handlers that ignore
it. PointerEvent with a pointerId is what these handlers actually listen for.
"""
import io
import json
import sys
import pathlib
import re

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _browser as B                                       # noqa: E402

# The live page source, for the checks that must read the FILE rather than the rendered DOM: an
# undefined CSS custom property is invisible to a single element's computed styles, because the
# browser quietly substitutes the inherited value instead of reporting a missing var().
UI = (HERE / "web_ui.html").read_bytes().decode("utf-8")

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, extra))


if not B.browser_available():
    print("SKIP  no ms-playwright chromium on disk - install the Playwright MCP browser")
    sys.exit(0)

CARDS = [
    {"key": "t1|C:\\ws\\created.txt", "turn_id": "t1", "turn_ts": "2026-11-10T04:00:00",
     "path": "C:\\ws\\created.txt", "name": "created.txt", "dir": "C:\\ws",
     "state": "new", "bytes": None, "now_bytes": 2048},
    {"key": "t1|C:\\ws\\modified.txt", "turn_id": "t1", "turn_ts": "2026-11-10T04:00:00",
     "path": "C:\\ws\\modified.txt", "name": "modified.txt", "dir": "C:\\ws",
     "state": "modified", "bytes": 100, "now_bytes": 180},
    {"key": "t1|C:\\ws\\doomed.txt", "turn_id": "t1", "turn_ts": "2026-11-10T04:00:00",
     "path": "C:\\ws\\doomed.txt", "name": "doomed.txt", "dir": "C:\\ws",
     "state": "deleted", "bytes": 40, "now_bytes": None},
    {"key": "t1|C:\\ws\\huge.txt", "turn_id": "t1", "turn_ts": "2026-11-10T04:00:00",
     "path": "C:\\ws\\huge.txt", "name": "huge.txt", "dir": "C:\\ws",
     "state": "too-large", "bytes": None, "now_bytes": 30000000},
]
DIFF = {"ok": True, "state": "modified", "path": "C:\\ws\\modified.txt",
        "diff": "--- before\n+++ after\n@@ -1,2 +1,2 @@\n-line two\n+line TWO\n",
        "note": ""}


def doc(chrome=None, **kw):
    c = {"panel_open": False, "panel_width": 380, "panel_tab": "files",
         "panel_files": [], "panel_revertable": 0, "tools": [],
         "sidebar_width": 260, "composer_height": 0}
    c.update(chrome or {})
    c.update(kw)
    return B.shell_doc(chrome=c)


# ── 1. it exists and starts closed ──────────────────────────────────────────────────────────
print("=== panel exists, closed by default ===")
r = B.run_html(doc(), """
  const out = {};
  const p = document.getElementById('panel');
  const sash = document.getElementById('panelSash');
  const main = document.querySelector('.main');
  if (!p || !sash || !main)
    return {FATAL: 'no #panel/#panelSash/.main - everything below would be vacuous'};
  out.closedAtBoot = p.classList.contains('hidden');
  out.sashHiddenWithIt = sash.classList.contains('hidden');
  out.mainW = Math.round(main.getBoundingClientRect().width);
  out.sideW = Math.round(document.querySelector('.sidebar').getBoundingClientRect().width);
  out.shellW = Math.round(document.querySelector('.shell').getBoundingClientRect().width);
  out.btnExists = !!document.getElementById('panelBtn');
  out.tabs = [...document.querySelectorAll('#panelTabs .p-tab')].map(b => b.dataset.tab);
  out.errors = window.__dpErrors || [];
  return out;
""")
check("no JS errors on boot", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:300])
check("panel starts closed (default is off)", r.get("closedAtBoot") is True)
check("sash hidden with it (no stray drag band)", r.get("sashHiddenWithIt") is True)
check("toggle button exists", r.get("btnExists") is True)
check("five tabs, in this order (v1.2.149: Diff is in Files, Live in Activity)",
      r.get("tabs") == ["files", "plan", "agents", "shell", "context"], str(r.get("tabs")))
closed_main = r.get("mainW")
# .shell holds the sidebar AND main, so "fills the shell" means shell minus sidebar - not the
# whole shell. Asserting main == shell was my error, and it went red on correct layout.
check("main fills everything left by the sidebar while the panel is closed",
      closed_main and abs((closed_main + r.get("sideW", 0)) - r.get("shellW")) <= 2,
      "main=%r side=%r shell=%r" % (closed_main, r.get("sideW"), r.get("shellW")))

# ── 2. opening costs main real width ────────────────────────────────────────────────────────
print("\n=== opening makes it a third column ===")
r = B.run_html(doc(panel_open=True, panel_width=420), """
  const out = {};
  const p = document.getElementById('panel');
  const main = document.querySelector('.main');
  const side = document.querySelector('.sidebar');
  if (!p || p.classList.contains('hidden')) return {FATAL: 'panel not open - checks vacuous'};
  const pr = p.getBoundingClientRect(), mr = main.getBoundingClientRect();
  const sr = side.getBoundingClientRect(), shell = document.querySelector('.shell');
  out.visible = pr.width > 100;
  out.width = Math.round(pr.width);
  out.rightEdge = Math.round(pr.right);
  out.shellRight = Math.round(shell.getBoundingClientRect().right);
  out.mainW = Math.round(mr.width);
  out.sideW = Math.round(sr.width);
  out.noOverlap = pr.left >= mr.right - 1;
  out.onRight = pr.left > mr.left;
  out.overflowX = document.documentElement.scrollWidth <= window.innerWidth + 1;
  return out;
""")
check("no JS errors with the panel open", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:300])
check("panel is visible and has width", r.get("visible") is True, str(r.get("width")))
check("panel took the persisted width (420, not the 380 fallback)",
      r.get("width") == 420, "width=%r" % r.get("width"))
check("panel is the right-most column", r.get("onRight") is True, str(r))
check("panel and main do not overlap", r.get("noOverlap") is True,
      "main.right vs panel.left: %s" % str(r))
check("panel ends at the shell's right edge",
      abs(r.get("rightEdge") - r.get("shellRight")) <= 2,
      "%r vs %r" % (r.get("rightEdge"), r.get("shellRight")))
check("main gave up width for it", r.get("mainW") < closed_main - 300,
      "closed=%r open=%r" % (closed_main, r.get("mainW")))
check("no horizontal page overflow (the flex row still fits)",
      r.get("overflowX") is True, str(r.get("overflowX")))

# ── 3. the sash: mirrored direction, capture, persistence ───────────────────────────────────
print("\n=== panel sash (mirrored: dragging LEFT widens) ===")
r = B.run_html(doc(panel_open=True, panel_width=400), """
  const out = {};
  const sash = document.getElementById('panelSash');
  const p = document.getElementById('panel');
  if (!sash || sash.classList.contains('hidden') || !p)
    return {FATAL: 'no visible #panelSash - checks below would be vacuous'};
  const W = () => Math.round(p.getBoundingClientRect().width);
  const r = sash.getBoundingClientRect();
  const cx = r.x + r.width / 2, cy = r.y + 140;
  const mk = (t, x) => sash.dispatchEvent(new PointerEvent(t, {bubbles: true, clientX: x,
      clientY: cy, button: 0, pointerId: 7, isPrimary: true}));
  out.captureAsked = typeof sash.setPointerCapture === 'function';
  out.before = W();
  mk('pointerdown', cx);
  for (let i = 1; i <= 5; i++) mk('pointermove', cx - 30 * i);   // drag LEFT
  out.afterLeftDrag = W();
  mk('pointerup', cx - 150);
  out.afterRelease = W();
  out.saved = (window.__calls || []).filter(c => c[0] === 'set_panel_width')
                .map(c => c[1][0]);   // c[1] is the ARGS ARRAY, not the first argument
  // Now the other way, and prove a chrome push cannot undo it.
  mk('pointerdown', cx);
  mk('pointermove', cx + 60);                                    // drag RIGHT
  out.afterRightDrag = W();
  mk('pointerup', cx + 60);
  S.panel_width = out.afterRelease;
  renderChrome();
  out.afterChromePush = Math.round(p.getBoundingClientRect().width);
  return out;
""")
check("no JS errors while dragging the sash", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:300])
check("sash uses pointer capture", r.get("captureAsked") is True)
check("dragging LEFT WIDENS the right-hand panel",
      r.get("afterLeftDrag") > r.get("before"),
      "%r -> %r" % (r.get("before"), r.get("afterLeftDrag")))
check("dragging RIGHT narrows it",
      r.get("afterRightDrag") < r.get("afterRelease"),
      "%r -> %r" % (r.get("afterRelease"), r.get("afterRightDrag")))
check("width held after release", r.get("afterRelease") == r.get("afterLeftDrag"),
      "%r vs %r" % (r.get("afterRelease"), r.get("afterLeftDrag")))
check("the drag was persisted through the bridge", len(r.get("saved") or []) >= 1,
      str(r.get("saved"))[:160])
check("a chrome push did not clobber the dragged width",
      r.get("afterChromePush") == r.get("afterRelease"),
      "%r vs %r" % (r.get("afterChromePush"), r.get("afterRelease")))

# ── 4. clamping happens in the page too ─────────────────────────────────────────────────────
print("\n=== sash clamps to the same bounds Python enforces ===")
r = B.run_html(doc(panel_open=True, panel_width=400), """
  const out = {};
  const sash = document.getElementById('panelSash');
  const p = document.getElementById('panel');
  if (!sash || sash.classList.contains('hidden')) return {FATAL: 'no visible sash'};
  const W = () => Math.round(p.getBoundingClientRect().width);
  const r = sash.getBoundingClientRect();
  const cx = r.x + r.width / 2, cy = r.y + 140;
  const mk = (t, x) => sash.dispatchEvent(new PointerEvent(t, {bubbles: true, clientX: x,
      clientY: cy, button: 0, pointerId: 9, isPrimary: true}));
  mk('pointerdown', cx);
  mk('pointermove', cx - 4000);                       // far past the max
  out.atMax = W();
  mk('pointerup', cx - 4000);
  mk('pointerdown', cx);
  mk('pointermove', cx + 4000);                       // far past the min
  out.atMin = W();
  mk('pointerup', cx + 4000);
  out.sent = (window.__calls || []).filter(c => c[0] === 'set_panel_width').map(c => c[1][0]);
  return out;
""")
check("no JS errors on an extreme drag", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:200])
check("drag past the maximum clamps to 900", r.get("atMax") == 900, str(r.get("atMax")))
check("drag past the minimum clamps to 260", r.get("atMin") == 260, str(r.get("atMin")))
check("clamped values are what got sent", (r.get("sent") or [])[:2] == [900, 260],
      str(r.get("sent")))

# ── 5. cards render, and render honestly ────────────────────────────────────────────────────
print("\n=== file cards ===")
r = B.run_html(doc(panel_open=True, panel_files=CARDS), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  const cards = [...body.querySelectorAll('.p-card')];
  out.count = cards.length;
  out.names = cards.map(c => c.querySelector('.p-nm').textContent);
  out.pills = cards.map(c => c.querySelector('.p-state').textContent);
  out.dirs = [...body.querySelectorAll('.fdir')].map(e => e.title);
  out.states = cards.map(c => c.querySelector('.p-state').textContent);
  out.classes = cards.map(c => c.querySelector('.p-state').className);
  out.turns = cards.map(c => c.dataset.turn);
  out.paths = cards.map(c => c.dataset.path);
  return out;
""")
check("no JS errors rendering cards", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:200])
check("one card per file", r.get("count") == 4, str(r.get("count")))
check("names are basenames", r.get("names") == ["created.txt", "modified.txt", "doomed.txt",
                                                "huge.txt"], str(r.get("names")))
check("the state pill sits on the file's line",
      r.get("pills") == ["new", "modified", "deleted", "too-large"], str(r.get("pills")))
check("*** files of one folder share one heading ***", r.get("dirs") == ["C:\\ws"],
      str(r.get("dirs")))
check("states shown as recorded", r.get("states") == ["new", "modified", "deleted", "too-large"],
      str(r.get("states")))
check("each state carries its own class (so colours can differ)",
      all(("p-state " + s) in c for s, c in zip(r.get("states") or [], r.get("classes") or [])),
      str(r.get("classes")))
check("cards carry turn + path for the diff call",
      r.get("turns") == ["t1"] * 4 and r.get("paths")[0] == "C:\\ws\\created.txt",
      str(r.get("turns"))[:80] + " " + str(r.get("paths"))[:80])

print("\n=== card colours are actually distinct (the .allow/.always class trap) ===")
r = B.run_html(doc(panel_open=True, panel_files=CARDS), """
  const out = {};
  const cards = [...document.querySelectorAll('#panelBody .p-card')];
  if (cards.length < 4) return {FATAL: 'cards did not render - colour check vacuous'};
  out.colours = cards.map(c => getComputedStyle(c.querySelector('.p-state')).color);
  out.distinct = new Set(out.colours.filter(c => c !== 'rgb(92, 102, 120)')).size;
  out.tooLargeDim = out.colours[3];
  return out;
""")
cols = r.get("colours") or []
check("no JS errors reading computed styles", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:200])
check("new is green, modified is amber, deleted is red (three distinct colours)",
      len(set(cols[:3])) == 3, str(cols))
check("too-large is deliberately muted, not alarming",
      cols[3] != cols[0] and cols[3] != cols[1] and cols[3] != cols[2], str(cols))

# ── 6. clicking a card opens its changes below it ───────────────────────────────────
print("\n=== card click -> diff ===")
# The wrapper is NOT async (it calls a plain function and then resolves a returned promise), so
# waiting is done by RETURNING a promise rather than with `await`. The stub answers {} for any
# unstaged method, so the diff payload must be staged or the page would render "no differences".
r = B.run_html(doc(panel_open=True, panel_files=CARDS), """
  const out = {};
  const card = document.querySelector('#panelBody .p-card');
  if (!card) return {FATAL: 'no card to click - checks below would be vacuous'};
  window.__dpResponses = {panel_diff: %s};
  card.click();
  out.tabAfterClick = S.panel_tab;
  out.activeTab = (document.querySelector('#panelTabs .p-tab.active') || {}).dataset.tab;
  out.loadingShown = (document.getElementById('panelBody').textContent || '').includes('Loading');
  out.diffCall = (window.__calls || []).filter(c => c[0] === 'panel_diff')
                   .map(c => c[1]);           // flatten the args array
  out.tabCall = (window.__calls || []).filter(c => c[0] === 'set_panel_tab').map(c => c[1][0]);
  return new Promise((resolve) => setTimeout(() => {
    const body = document.getElementById('panelBody');
    const pre = body.querySelector('pre.p-diff');
    out.diffRendered = !!pre;
    out.diffText = pre ? pre.textContent : '';
    out.addSpans = pre ? pre.querySelectorAll('.add').length : 0;
    out.delSpans = pre ? pre.querySelectorAll('.del').length : 0;
    out.hunkSpans = pre ? pre.querySelectorAll('.hunk').length : 0;
    out.note = (body.querySelector('.p-note') || {}).textContent || '';
    resolve(out);
  }, 250));
""" % json.dumps(DIFF))
check("no JS errors on card click", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:300])
check("*** clicking a file stays on the Files tab ***", r.get("tabAfterClick") == "files" and
      r.get("activeTab") == "files" and r.get("tabCall") == [], str(r.get("tabAfterClick")))
check("the diff was fetched through the bridge", len(r.get("diffCall") or []) == 1,
      str(r.get("diffCall"))[:200])
check("the bridge got the card's real turn + path",
      (r.get("diffCall") or [[None, None]])[0] == ["t1", "C:\\ws\\created.txt"],
      str(r.get("diffCall"))[:200])
check("diff rendered as a <pre> (monospace, preserved whitespace)",
      r.get("diffRendered") is True)
check("added line shown", "+line TWO" in (r.get("diffText") or ""),
      repr(r.get("diffText"))[:200])
check("removed line shown", "-line two" in (r.get("diffText") or ""),
      repr(r.get("diffText"))[:200])
check("additions and deletions are separately coloured",
      r.get("addSpans") == 1 and r.get("delSpans") == 1,
      "add=%r del=%r" % (r.get("addSpans"), r.get("delSpans")))
check("hunk header recognised", r.get("hunkSpans") == 1, str(r.get("hunkSpans")))

print("\n=== a saved Diff tab opens Files ===")
r = B.run_html(doc(panel_open=True, panel_tab="diff", panel_files=CARDS), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  out.text = (body.textContent || '').trim();
  out.hasContent = out.text.length > 10;
  return out;
""")
check("the files are listed", "created.txt" in (r.get("text") or ""), repr(r.get("text"))[:160])

# ── 7. honest empty + later-batch states ────────────────────────────────────────────────────
print("\n=== states that must never look like a bug ===")
r = B.run_html(doc(panel_open=True, panel_files=[]), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  out.emptyText = (body.textContent || '').trim();
  out.cards = body.querySelectorAll('.p-card').length;
  return out;
""")
check("no cards when nothing was written", r.get("cards") == 0, str(r.get("cards")))
check("empty state explains itself", "No files written" in (r.get("emptyText") or ""),
      repr(r.get("emptyText"))[:160])

r = B.run_html(doc(panel_open=True, panel_tab="agents", panel_files=CARDS), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  out.text = (body.textContent || '').trim();
  out.hasContent = out.text.length > 10;
  return out;
""")
# The Agents tab shipped in batch 8, so these three checks - "not blank", "names its batch",
# "says what is live" - now apply to the tab that used to be the placeholder. The invariant
# is the same one batch 3 pinned for every unbuilt tab: never a blank pane.
check("the Agents tab is not a blank pane", r.get("hasContent") is True,
      repr(r.get("text"))[:160])
check("and explains itself when no subagent has run",
      "No subagents have run" in (r.get("text") or ""), repr(r.get("text"))[:160])
check("and tells the user how to get content here",
      "delegate" in (r.get("text") or "").lower(), repr(r.get("text"))[:160])

# ── 8. the revert button tells the truth ────────────────────────────────────────────────────
print("\n=== revert button reflects reality ===")
r = B.run_html(doc(panel_open=True, panel_revertable=0), """
  const out = {};
  const b = document.getElementById('revertBtn');
  if (!b) return {FATAL: 'no #revertBtn'};
  out.disabledAtZero = b.disabled;
  out.noteAtZero = (document.getElementById('revertNote').textContent || '').trim();
  S.panel_revertable = 3; panelSig = ''; renderPanel();
  out.enabledAtThree = !b.disabled;
  out.noteAtThree = (document.getElementById('revertNote').textContent || '').trim();
  S.panel_revertable = 1; panelSig = ''; renderPanel();
  out.noteAtOne = (document.getElementById('revertNote').textContent || '').trim();
  b.click();
  out.called = (window.__calls || []).some(c => c[0] === 'revert_turn');
  return out;
""")
check("no JS errors on the revert control", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:200])
check("disabled when nothing is revertable", r.get("disabledAtZero") is True)
check("enabled once a turn can be undone", r.get("enabledAtThree") is True)
check("count is shown", "3 revertable turns" in (r.get("noteAtThree") or ""),
      repr(r.get("noteAtThree")))
check("singular is grammatical", r.get("noteAtOne") == "1 revertable turn",
      repr(r.get("noteAtOne")))
check("clicking it calls the bridge", r.get("called") is True)

# ── 9. toggle persists and repaints ─────────────────────────────────────────────────────────
print("\n=== the toggle ===")
r = B.run_html(doc(panel_open=False), """
  const out = {};
  const b = document.getElementById('panelBtn');
  const p = document.getElementById('panel');
  if (!b || !p) return {FATAL: 'no #panelBtn/#panel - checks vacuous'};
  out.before = p.classList.contains('hidden');
  b.click();
  out.afterClick = p.classList.contains('hidden');
  out.openCall = (window.__calls || []).filter(c => c[0] === 'set_panel_open').map(c => c[1][0]);
  out.btnActive = b.classList.contains('active');
  out.sashNowVisible = !document.getElementById('panelSash').classList.contains('hidden');
  b.click();
  out.afterSecondClick = p.classList.contains('hidden');
  out.closeCall = (window.__calls || []).filter(c => c[0] === 'set_panel_open').map(c => c[1][0]);
  return out;
""")
check("no JS errors toggling", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:200])
check("closed before the click", r.get("before") is True)
check("click opens it", r.get("afterClick") is False)
check("the open was persisted", (r.get("openCall") or [])[:1] == [True], str(r.get("openCall")))
check("button lights while open", r.get("btnActive") is True)
check("sash appears with it", r.get("sashNowVisible") is True)
check("second click closes it", r.get("afterSecondClick") is True)
check("the close was persisted too", (r.get("closeCall") or []) == [True, False],
      str(r.get("closeCall")))

# ── 10. 20 Hz discipline ────────────────────────────────────────────────────────────────────
print("\n=== renderChrome runs at 20 Hz: the body must not rebuild every push ===")
r = B.run_html(doc(panel_open=True, panel_files=CARDS), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body || !body.querySelector('.p-card'))
    return {FATAL: 'no cards to count - the rebuild check would be vacuous'};
  const first = body.querySelector('.p-card');
  for (let i = 0; i < 20; i++) renderChrome();
  out.sameNodes = body.querySelector('.p-card') === first;
  S.panel_files = S.panel_files.slice(0, 2);
  renderChrome();
  out.rebuiltOnChange = body.querySelector('.p-card') !== first;
  out.countAfterChange = body.querySelectorAll('.p-card').length;
  return out;
""")
check("20 identical pushes did NOT rebuild the cards", r.get("sameNodes") is True,
      "a rebuild every push is the appliedComposerH reflow bug")
check("a real change DOES rebuild", r.get("rebuiltOnChange") is True)
check("and shows the new data", r.get("countAfterChange") == 2, str(r.get("countAfterChange")))

# ── 11. escaping ────────────────────────────────────────────────────────────────────────────
print("\n=== a hostile path cannot inject markup ===")
# NOTE: the payload must NOT contain a literal `</script>`. The chrome dict is injected into the
# stub bridge's own <script> block, so that sequence closes the tag early, the page never boots,
# no cards render, and every "nothing was injected" assertion below would pass VACUOUSLY. That is
# exactly the class of check that passed while the sidebar was broken, so the guard below asserts a
# card really rendered before claiming the panel is clean.
EVIL = [{"key": "t1|x", "turn_id": 't1"><img src=x onerror=window.__pwned=1>',
         "turn_ts": "2026-11-10T04:00:00",
         "path": 'C:\\ws\\<img src=x onerror=window.__pwned=1>.txt',
         "name": '<img src=x onerror=window.__pwned=1>.txt',
         "dir": '"><b>bold</b> and &amp; entities', "state": "new",
         "bytes": None, "now_bytes": 10}]
r = B.run_html(doc(panel_open=True, panel_files=EVIL), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  return new Promise((resolve) => setTimeout(() => {
    out.cards = body.querySelectorAll('.p-card').length;
    if (!out.cards) { out.FATAL = 'no card rendered - the escaping checks below are vacuous';
                      resolve(out); return; }
    out.pwned = window.__pwned;
    out.imgs = body.querySelectorAll('img').length;
    out.boldTags = body.querySelectorAll('b').length;
    out.text = (body.textContent || '');
    out.nameText = (body.querySelector('.p-nm') || {}).textContent || '';
    out.dirText = (body.querySelector('.fdir') || {}).title || '';
    resolve(out);
  }, 150));
""")
check("the hostile card actually rendered (so the checks below are not vacuous)",
      r.get("cards") == 1, "%r %s" % (r.get("cards"), r.get("FATAL", "")))
check("no injected <img> in the panel", r.get("imgs") == 0, str(r.get("imgs")))
check("no injected <b> element either", r.get("boldTags") == 0, str(r.get("boldTags")))
check("the payload never executed", r.get("pwned") is None, str(r.get("pwned")))
check("the path is still readable as TEXT", "onerror" in (r.get("nameText") or ""),
      repr(r.get("nameText"))[:200])
check("angle brackets survive as characters",
      "<img" in (r.get("nameText") or ""), repr(r.get("nameText"))[:200])
check("the directory is escaped too", "<b>" in (r.get("dirText") or ""),
      repr(r.get("dirText"))[:200])
check("and an ampersand is not double-escaped", "&" in (r.get("dirText") or ""),
      repr(r.get("dirText"))[:200])

# ── 12. the font defect the owner reported ──────────────────────────────────────────────────
print("\n=== composer text and chat text must be the SAME size ===")
# Reported 2026-11-10: "when I type my font is very small compared to what is in the chat box".
# Cause was in transcript_html, not in CSS: the emitted ratio divided a Tk tag size (which already
# carries FONT_DELTA = ui_font_size - FONT_BASE) by a hardcoded 13, so ui_font_size leaked into the
# transcript while the composer used --cfs directly. Measured here because only computed styles show
# the collision - grep says both rules reference --cfs and looks correct.
for ui, chat in ((16, 11), (12, 12), (20, 15)):
    r = B.run_html(doc(ui_font_size=ui, chat_font_size=chat), """
      const cs = (el) => el ? getComputedStyle(el).fontSize : null;
      const out = {};
      const tr = document.querySelector('.transcript');
      if (!tr) return {FATAL: 'no .transcript - the size comparison is vacuous'};
      const row = document.createElement('div');
      row.className = 'body';
      row.textContent = 'size comparison';
      tr.appendChild(row);
      out.ui = ui_font;
      out.composer = cs(document.getElementById('text'));
      out.chatBody = cs(row);
      out.cfs = getComputedStyle(document.documentElement).getPropertyValue('--cfs').trim();
      out.fs = getComputedStyle(document.documentElement).getPropertyValue('--fs').trim();
      return out;
    """.replace("ui_font", str(ui)))
    want = "%dpx" % chat
    check("ui %d / chat %d: --cfs is the chat setting" % (ui, chat),
          r.get("cfs") == want, "--cfs=%r want %r" % (r.get("cfs"), want))
    check("ui %d / chat %d: composer == chat body" % (ui, chat),
          r.get("composer") == r.get("chatBody") == want,
          "composer=%r chatBody=%r want=%r" % (r.get("composer"), r.get("chatBody"), want))

print("\n=== ui_font_size must not move chat text at all ===")
sizes = []
for ui in (10, 14, 20):
    r = B.run_html(doc(ui_font_size=ui, chat_font_size=11), """
      const tr = document.querySelector('.transcript');
      if (!tr) return {FATAL: 'no .transcript'};
      const row = document.createElement('div');
      row.className = 'body'; row.textContent = 'x';
      tr.appendChild(row);
      return {chat: getComputedStyle(row).fontSize,
              ui: getComputedStyle(document.body).fontSize};
    """)
    sizes.append((ui, r.get("chat"), r.get("ui")))
    check("ui %d: chat body measured" % ui, bool(r.get("chat")), str(r)[:120])
chat_sizes = {s[1] for s in sizes}
check("chat text identical across ui_font_size 10/14/20 (no leak)",
      len(chat_sizes) == 1 and None not in chat_sizes, str(sizes))
ui_sizes = {s[2] for s in sizes}
check("and the UI font DOES still change chrome (the setting is not inert)",
      len(ui_sizes) == 3, str(sizes))

print("\n=== Context tab (batch 4: C3 breakdown + S2 tools row) ===")
SEGS = {"system": 1589, "tools": 6100, "mcp": 1007, "messages": 33500, "total": 42196,
        "tools_count": 22, "mcp_count": 7}
r = B.run_html(doc(panel_open=True, panel_tab="context", panel_files=CARDS,
                   ctx_used=41200, ctx_window=159000, ctx_pct=26, ctx_segments=SEGS), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  /* Restyled to the owner's screenshot: donut + Used/Free figures + a one-line legend with a
     stacked bar. The old .cx-row/.cx-big/.cx-meter/.cx-sub/.cx-bar selectors are gone; every
     assertion below keeps its MEANING, only the hook it reads changed. */
  out.rows = [...body.querySelectorAll('.srow .lab')].map(b => b.textContent);
  out.vals = [...body.querySelectorAll('.srow .num')].map(b => b.textContent);
  out.pcts = [...body.querySelectorAll('.srow .pct')].map(b => b.textContent);
  out.subs = [...body.querySelectorAll('.srow')].map(b => b.getAttribute('title') || '');
  out.big = (body.querySelector('.donut b') || {}).textContent || '';
  out.of = (body.querySelector('.donut span') || {}).textContent || '';
  out.deg = body.querySelector('.donut')
          ? body.querySelector('.donut').style.getPropertyValue('--deg') : '';
  out.figs = [...body.querySelectorAll('.fig')].map(f =>
      f.querySelector('.lab').textContent + '=' + f.querySelector('.num').textContent);
  out.note = (body.querySelector('.cx-note') || {}).textContent || '';
  out.bars = [...body.querySelectorAll('.stack i')].map(i => i.style.width);
  out.allTotal = (body.querySelector('.ctx-all .num') || {}).textContent || '';
  out.activeTab = (document.querySelector('#panelTabs .p-tab.active') || {}).dataset.tab;
  return out;
""")
check("no JS errors on the Context tab", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:300])
check("the Context tab is the active one", r.get("activeTab") == "context",
      str(r.get("activeTab")))
# Order is now the screenshot's (system, tools, mcp, messages) rather than size-descending: a fixed
# order means rows do not jump between repaints as one segment overtakes another.
check("four segment rows, in the fixed legend order",
      r.get("rows") == ["System prompt", "Tools", "MCP tools", "Messages"], str(r.get("rows")))
check("headline figure is the MEASURED one, not the estimate",
      r.get("big") == "26%", repr(r.get("big")))
check("the donut states the window it is a share of", r.get("of") == "of 159k",
      repr(r.get("of")))
check("the arc angle tracks the percentage", r.get("deg") == "93.6deg", repr(r.get("deg")))
check("Used is the measured figure", "Used=41.2k" in (r.get("figs") or []), str(r.get("figs")))
check("Free is the remainder", "Free=117.8k" in (r.get("figs") or []), str(r.get("figs")))
check("every segment value is marked as an estimate (~)",
      all(v.startswith("~") for v in (r.get("vals") or [])) and len(r.get("vals") or []) == 4,
      str(r.get("vals")))
check("each segment also states its share of the window",
      len(r.get("pcts") or []) == 4 and all(p.endswith("%") for p in r.get("pcts") or []),
      str(r.get("pcts")))
# The stacked bar is relative to the SEGMENT TOTAL, not the window: at a 159k window a 6.1k tools
# block is a 4% sliver that shows nothing. Segments follow the LEGEND order now (the bar and the
# rows must read as one thing), so this asserts order + total rather than "largest first".
_bars = [float(x.rstrip("%")) for x in (r.get("bars") or [])]
check("the stacked bar follows the legend order",
      [round(x, 2) for x in _bars] == [3.77, 14.46, 2.39, 79.39], str(r.get("bars")))
check("and its segments sum to the whole request",
      abs(sum(_bars) - 100.0) < 0.5, str(_bars))
check("and its total is stated", r.get("allTotal") == "42.2k", repr(r.get("allTotal")))
# The per-row explanation lives in .cx-sub, not in the label or the footer note - the first draft
# searched those and went red on a page that rendered the text correctly.
_subs = " ".join(r.get("subs") or [])
check("each segment row carries an explanation", len(r.get("subs") or []) == 4,
      str(r.get("subs"))[:200])
check("the tools row states the schema count (S2's point: it is a fixed per-request cost)",
      "22 tool schemas" in _subs, repr(_subs)[:220])
check("and that a red chip removes it", "red chip" in _subs, repr(_subs)[:220])
check("the MCP row counts servers' tools", "from connected servers" in _subs,
      repr(_subs)[:220])
check("and the estimate-vs-measured gap is stated", "tokens larger" in (r.get("note") or ""),
      repr(r.get("note"))[:220])

print("\n=== Context tab: 'Compacts in' appears only when auto-compaction is on ===")
# The row is driven by ctx_compact_pct, which is 0 when the setting is off. Showing "Compacts in 0k"
# on a chat that will never compact is the same class of lie as a fabricated exit code.
r = B.run_html(doc(panel_open=True, panel_tab="context", panel_files=CARDS,
                   ctx_used=41200, ctx_window=159000, ctx_pct=26, ctx_segments=SEGS,
                   ctx_compact_pct=80), """
  const b = document.getElementById('panelBody');
  return {figs: [...b.querySelectorAll('.fig')].map(f => f.querySelector('.lab').textContent
          + '=' + f.querySelector('.num').textContent)};
""")
# 80% of a 159k window is 127.2k; 127.2k - 41.2k used = 86k of headroom. (An earlier draft of this
# line said 45k, having subtracted the threshold from the wrong figure - the assertion was wrong and
# the code was right, which is exactly why the number is written out here.)
check("with the threshold at 80% it states the headroom (127.2k - 41.2k)",
      "Compacts in=86k" in (r.get("figs") or []), str(r.get("figs")))
r = B.run_html(doc(panel_open=True, panel_tab="context", panel_files=CARDS,
                   ctx_used=41200, ctx_window=159000, ctx_pct=26, ctx_segments=SEGS,
                   ctx_compact_pct=0), """
  const b = document.getElementById('panelBody');
  return {labs: [...b.querySelectorAll('.fig .lab')].map(e => e.textContent)};
""")
check("and omits the row entirely when compaction is off",
      "Compacts in" not in (r.get("labs") or []), str(r.get("labs")))

print("\n=== Context tab before any turn: honest empty state, not zeros ===")
r = B.run_html(doc(panel_open=True, panel_tab="context", panel_files=CARDS,
                   ctx_used=0, ctx_window=159000, ctx_pct=0, ctx_segments={}), """
  const out = {};
  const body = document.getElementById('panelBody');
  if (!body) return {FATAL: 'no #panelBody'};
  out.text = (body.textContent || '').trim();
  out.rows = body.querySelectorAll('.srow').length;
  out.hasEmpty = !!body.querySelector('.p-empty');
  return out;
""")
check("no segment rows invented from nothing", r.get("rows") == 0, str(r.get("rows")))
check("and it says why", "first turn" in (r.get("text") or ""), repr(r.get("text"))[:200])
check("rendered as the empty-state element", r.get("hasEmpty") is True)

print("\n=== a tab's number means running or needs you ===")
r = B.run_html(doc(panel_open=True, panel_files=CARDS, ctx_segments=SEGS, plan_chars=90, todos=[],
                   panel_shell=[{"idx": 1, "name": "x", "args": "", "state": "ok", "chars": 1}],
                   panel_live=[{"id": "a", "state": "running"}, {"id": "b", "state": "ok"}],
                   panel_bg=[{"id": "c", "running": True, "command": "x"}],
                   panel_agents=[{"id": "1", "state": "idle"}, {"id": "2", "state": "running"}]), """
  const g = () => [...document.querySelectorAll('#panelTabs .p-count')]
                    .map(e => e.classList.contains('hidden') ? '-' : e.textContent).join(' ');
  const out = {busy: g()};
  S.todos = [{text: 'a', done: false}]; S.panel_live = []; S.panel_bg = []; S.panel_agents = [];
  panelSig = ''; renderPanel();
  out.quiet = g();
  return out;
""")
check("*** plan to approve 1, agents at work 1, commands running 2 ***", r.get("busy") == "1 1 2", str(r))
check("*** nothing running or waiting: no numbers ***", r.get("quiet") == "- - -", str(r))

print("\n=== the close button ===")
r = B.run_html(doc(panel_open=True), """
  const out = {};
  const x = document.getElementById('panelClose');
  const p = document.getElementById('panel');
  if (!x || !p) return {FATAL: 'no #panelClose - checks vacuous'};
  out.openBefore = !p.classList.contains('hidden');
  x.click();
  out.openAfter = !p.classList.contains('hidden');
  out.saved = (window.__calls || []).filter(c => c[0] === 'set_panel_open').map(c => c[1][0]);
  return out;
""")
check("panel starts open in this fixture", r.get("openBefore") is True)
check("the close button closes it", r.get("openAfter") is False)
check("and persists the change", r.get("saved") == [False], str(r.get("saved")))

# ── 13. the restyle actually renders (the parts that can fail SILENTLY) ─────────────────────
print("\n=== restyle: values that fail silently if unsupported ===")
r = B.run_html(doc(panel_open=True, panel_files=CARDS), """
  const out = {};
  const g = (sel, prop) => { const e = document.querySelector(sel);
                             return e ? getComputedStyle(e)[prop] : null; };
  const card = document.querySelector('.p-card');
  if (!card) return {FATAL: 'no card rendered - every style check below is vacuous'};
  out.cardRadius = getComputedStyle(card).borderRadius;
  out.cardTransition = getComputedStyle(card).transitionProperty;
  out.pillBorder = [...document.querySelectorAll('.p-state')]
                     .map(s => getComputedStyle(s).borderTopColor);
  out.pillRadius = g('.p-state', 'borderTopLeftRadius');
  out.tabRadius = g('.p-tab', 'borderTopLeftRadius');
  out.tabGap = g('.panel-tabs', 'gap');
  const act = document.querySelector('#panelTabs .p-tab.active');
  const inact = [...document.querySelectorAll('#panelTabs .p-tab')]
                  .find(b => !b.classList.contains('active'));
  out.activeBg = act ? getComputedStyle(act).backgroundColor : null;
  out.inactiveBg = inact ? getComputedStyle(inact).backgroundColor : null;
  out.activeColor = act ? getComputedStyle(act).color : null;
  out.inactiveColor = inact ? getComputedStyle(inact).color : null;
  setCount("cShell", 1);                       // Files has no number since v1.2.149
  const tabs = document.querySelectorAll('#panelTabs .p-tab');
  tabs.forEach(b => b.classList.toggle('active', b.dataset.tab === 'shell'));
  out.badgeBg = g('.p-tab.active .p-count', 'backgroundColor');
  out.badgeColor = g('.p-tab.active .p-count', 'color');
  const svg = document.querySelector('.p-tab svg');
  out.svgBox = svg ? [Math.round(svg.getBoundingClientRect().width),
                      Math.round(svg.getBoundingClientRect().height)] : null;
  out.svgStroke = svg ? getComputedStyle(svg).stroke : null;
  out.panelBorderLeft = g('.panel', 'borderLeftWidth');
  out.titleSpacing = g('.panel-title', 'letterSpacing');
  out.closeSize = (() => { const c = document.getElementById('panelClose');
    if (!c) return null; const r2 = c.getBoundingClientRect();
    return [Math.round(r2.width), Math.round(r2.height)]; })();
  /* Long Windows paths must wrap inside the card, not push a horizontal scrollbar. */
  out.cardScroll = card.scrollWidth - card.clientWidth;
  out.bodyScroll = document.getElementById('panelBody').scrollWidth
                   - document.getElementById('panelBody').clientWidth;
  return out;
""")
check("a card rendered (so the style checks below are not vacuous)",
      not str(r).startswith("{'FATAL"), str(r)[:160])
# color-mix() is the silent one: an engine that does not support it drops the declaration and the
# state pills lose their coloured outline, leaving a flat grey panel that still "passes" a grep. It
# resolves to `color(srgb r g b / a)` here, NOT to rgb() - the first draft accepted only the rgb()
# prefix and went red on a value that had resolved correctly. What matters is that it resolved to a
# real colour rather than being dropped, which yields transparent.
pill = r.get("pillBorder") or []
check("state-pill borders resolved to real colours (color-mix() is supported here)",
      len(pill) == 4 and all(c and "rgba(0, 0, 0, 0)" not in c and "transparent" not in c
                             and (c.startswith("rgb") or c.startswith("color("))
                             for c in pill), str(pill))
check("and the three alarming states differ from each other", len(set(pill[:3])) == 3,
      str(pill))
check("cards are rounded, not square", r.get("cardRadius") == "10px", str(r.get("cardRadius")))
check("cards animate (hover feedback)", "border-color" in (r.get("cardTransition") or "")
      or r.get("cardTransition") == "all", str(r.get("cardTransition")))
check("tabs are pills", r.get("tabRadius") in ("999px", "7.99995e+02px"),
      str(r.get("tabRadius")))
check("pills are pills", r.get("pillRadius") in ("999px", "7.99995e+02px"),
      str(r.get("pillRadius")))
check("active tab differs from inactive in BOTH fill and text colour",
      r.get("activeBg") != r.get("inactiveBg")
      and r.get("activeColor") != r.get("inactiveColor"),
      "%r/%r vs %r/%r" % (r.get("activeBg"), r.get("activeColor"),
                          r.get("inactiveBg"), r.get("inactiveColor")))
check("the active badge inverts (accent fill, dark text) so it reads as a count",
      r.get("badgeBg") != r.get("badgeColor") and bool(r.get("badgeBg")),
      "%r / %r" % (r.get("badgeBg"), r.get("badgeColor")))
check("tab icons actually have size (an unsized inline SVG collapses to 0x0)",
      (r.get("svgBox") or [0, 0]) == [14, 14], str(r.get("svgBox")))
# getComputedStyle resolves currentColor to the USED colour, so it can never equal the literal
# string. Assert the attribute in the markup, and separately that the resolved stroke equals the
# tab's own text colour - which is what "inherits" actually means.
check("tab icons declare stroke=currentColor in the markup",
      UI.count('stroke="currentColor"') >= 5, str(UI.count('stroke="currentColor"')))
check("and the resolved stroke equals the tab's text colour (real inheritance)",
      r.get("svgStroke") == r.get("activeColor") or r.get("svgStroke") == r.get("inactiveColor"),
      "stroke=%r tabs=%r/%r" % (r.get("svgStroke"), r.get("activeColor"),
                                r.get("inactiveColor")))
check("the panel is separated from the transcript by a rule", r.get("panelBorderLeft") == "1px",
      str(r.get("panelBorderLeft")))
check("the header title is letterspaced (the uppercase label treatment)",
      r.get("titleSpacing") not in (None, "normal", "0px"), str(r.get("titleSpacing")))
check("the close button is a real hit target", (r.get("closeSize") or [0, 0])[1] >= 18,
      str(r.get("closeSize")))
# 0 overflow is the PASSING result, and `0 or 99` is 99 in Python - the first draft failed the
# good outcome. Test for None explicitly.
_cs, _bs = r.get("cardScroll"), r.get("bodyScroll")
check("a long Windows path wraps instead of scrolling the card",
      _cs is not None and _cs <= 1, "overflow %r px" % (_cs,))
check("and does not scroll the panel body", _bs is not None and _bs <= 1,
      "overflow %r px" % (_bs,))

print("\n=== the grey scale must be three levels, not one (--muted was undefined) ===")
# --muted was referenced 8 times and defined nowhere, so every var(--muted) fell back to the
# inherited --text and the whole panel rendered in one brightness. The file's real scale is
# --dim / --faint; the panel now uses those. Asserted on the LIVE file, because a missing token is
# invisible to any check that only looks at computed colours of one element.
check("no undefined --muted token is referenced anywhere in the page",
      "var(--muted" not in UI, "%d uses remain" % UI.count("var(--muted"))
check("the tokens the panel uses ARE defined in :root",
      all(re.search(r"%s\s*:" % tok, UI) for tok in
          ("--dim", "--faint", "--text", "--surface2", "--surface3", "--accent",
           "--success", "--warning", "--danger", "--border", "--mono")),
      [tok for tok in ("--dim", "--faint") if not re.search(r"%s\s*:" % tok, UI)])
r = B.run_html(doc(panel_open=True, panel_files=CARDS), """
  const out = {};
  const col = (sel) => { const e = document.querySelector(sel);
                         return e ? getComputedStyle(e).color : null; };
  out.tabActive = col('#panelTabs .p-tab.active');
  out.tabInactive = [...document.querySelectorAll('#panelTabs .p-tab')]
                      .filter(b => !b.classList.contains('active')
                                && !b.classList.contains('soon'))
                      .map(b => getComputedStyle(b).color)[0] || null;
  out.dir = col('.fdir');
  out.meta = col('.fmeta');
  out.title = col('.panel-title');
  out.name = col('.p-nm');
  out.mutedVar = getComputedStyle(document.documentElement).getPropertyValue('--muted').trim();
  return out;
""")
check("--muted is genuinely gone (still undefined, and nothing asks for it)",
      r.get("mutedVar") == "", repr(r.get("mutedVar")))
check("active tab text is brighter than an inactive tab (the tab bar has hierarchy)",
      r.get("tabActive") != r.get("tabInactive") and r.get("tabActive") is not None,
      "active=%r inactive=%r" % (r.get("tabActive"), r.get("tabInactive")))
check("file name is brighter than its directory line", r.get("name") != r.get("dir"),
      "name=%r dir=%r" % (r.get("name"), r.get("dir")))
check("and than its date", r.get("meta") and r.get("name") != r.get("meta"),
      "name=%r dir=%r meta=%r" % (r.get("name"), r.get("dir"), r.get("meta")))
check("nothing in the panel renders in full --text by accident",
      r.get("dir") != r.get("name") and r.get("title") != r.get("name"),
      "title=%r name=%r" % (r.get("title"), r.get("name")))

print("\nPANEL RENDER OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
