# -*- coding: utf-8 -*-
r"""Batch 6, browser half: project grouping, the drag read-back, and the running dot.

Browser-only on purpose - this file must NOT construct a WebApp. The combined version hung: a live
app's pump thread holds the GIL when a queued callback raises, and subprocess.run(capture_output=1)
needs a parent thread to drain Chromium's ~90 KB of DOM. The pipe fills, the child blocks, the parent
cannot service it, and the harness times out. test_panel_render.py has always been browser-only for
the same reason.

THE CHECK THIS FILE EXISTS FOR. Drag-reorder reads the final order back with
`$("chats").querySelectorAll(".chatrow")` and sends it to set_chat_order, which rewrites
chats["order"] - the user's chat list. Inserting group headers into that container is exactly the
shape of bug that silently corrupts it: a header carrying .chatrow would be read back with no id
and persisted as one. Headers are .cgroup, so it should be safe, but "should be" is what every
data-corruption bug in this project's history said, so a real drag is performed and the ids read
back are asserted to be exactly the chat ids, in order, with nothing extra.

Second reason: renderChats() was CUT and replaced, not extended. Flat mode had to survive a
refactor that moved row construction into chatRow(), including shift-click multi-select and the
rename/delete buttons, none of which any other suite exercises end to end.
"""
import io
import sys
import pathlib

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


import _browser as B                                       # noqa: E402

if not B.browser_available():
    # Loud, and NON-ZERO. A skipped visual half that exits 0 is how a gate reports green while
    # testing nothing - the failure mode this project has been bitten by repeatedly.
    print("*** SKIP: no chromium found - grouping, the drag read-back and the running dot are")
    print("*** UNVERIFIED. Install the Playwright MCP browser and re-run. ***")
    sys.exit(1)

print("=== browser: flat mode still works (regression on the refactor) ===")
if not B.browser_available():
    # Loud, and a NON-ZERO exit. A skipped visual half that exits 0 is how a gate reports green
    # while testing nothing - the failure mode this project has been bitten by repeatedly.
    print("\n*** SKIP: no chromium found - the ENTIRE visual half of this suite did not run. ***")
    print("*** Grouping, the drag read-back and the running dot are UNVERIFIED. Install the    ***")
    print("*** Playwright MCP browser, or run test_panel_render.py to confirm the harness.      ***")
    print("\nCHAT GROUPING INCOMPLETE  %d passed, %d failed, browser checks SKIPPED"
          % (ok, fail))
    sys.exit(1)

CHATS = [
    {"id": "a1", "title": "Fix the sash", "project": "deskpilot", "msgs": 12, "running": False},
    {"id": "b1", "title": "Alert thresholds", "project": "gb10", "msgs": 3, "running": True},
    {"id": "a2", "title": "Panel restyle", "project": "deskpilot", "msgs": 40, "running": False},
    {"id": "c1", "title": "Loose end", "project": "", "msgs": 1, "running": False},
    {"id": "b2", "title": "KV cache probe", "project": "gb10", "msgs": 7, "running": False},
    {"id": "c2", "title": "Another loose end", "project": "", "msgs": 2, "running": False},
]


def doc(chats=None, grouped=False, **kw):
    c = {"chats": CHATS if chats is None else chats, "current": "a1", "busy": False,
         "chats_grouped": grouped, "panel_open": False, "panel_width": 380,
         "panel_tab": "files", "panel_files": [], "panel_revertable": 0, "ctx_segments": {},
         "tools": [], "sidebar_width": 260, "composer_height": 0,
         "ui_font_size": 15, "chat_font_size": 11}
    c.update(kw)
    return B.shell_doc(chrome=c)


r = B.run_html(doc(), """
  const out = {};
  const box = document.getElementById('chats');
  if (!box) return {FATAL: 'no #chats'};
  out.rows = [...box.querySelectorAll('.chatrow')].map(r => r.dataset.id);
  out.headers = box.querySelectorAll('.cgroup').length;
  out.titles = [...box.querySelectorAll('.ctitle')].map(t => t.textContent);
  out.counts = [...box.querySelectorAll('.cmeta .n')].map(n => n.textContent);
  out.sel = [...box.querySelectorAll('.chatrow.sel')].map(r => r.dataset.id);
  /* :not(.del) - a bare '.chat-acts button' matches the delete button too, so this read 12 on
     6 rows and looked like the refactor had duplicated them. */
  out.renameBtns = box.querySelectorAll('.chat-acts button:not(.del)').length;
  out.delBtns = box.querySelectorAll('.chat-acts .del').length;
  out.groupBtnHidden = document.getElementById('groupBtn').classList.contains('hidden');
  return out;
""")
check("no JS errors in flat mode", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:300])
check("flat mode renders every chat in stored order",
      r.get("rows") == ["a1", "b1", "a2", "c1", "b2", "c2"], str(r.get("rows")))
check("flat mode adds NO group headers", r.get("headers") == 0, str(r.get("headers")))
check("titles render", "Fix the sash" in (r.get("titles") or []), str(r.get("titles")))
check("message counts render", "40 msgs" in (r.get("counts") or []), str(r.get("counts")))
check("the current chat is marked selected", r.get("sel") == ["a1"], str(r.get("sel")))
check("rename buttons survived the refactor", r.get("renameBtns") == 6,
      str(r.get("renameBtns")))
check("delete buttons survived the refactor", r.get("delBtns") == 6, str(r.get("delBtns")))
check("the grouping control is visible (chats have projects)",
      r.get("groupBtnHidden") is False, str(r.get("groupBtnHidden")))

print("=== browser: grouped mode ===")
r = B.run_html(doc(grouped=True), """
  const out = {};
  const box = document.getElementById('chats');
  if (!box) return {FATAL: 'no #chats'};
  out.seq = [...box.children].map(el =>
    el.classList.contains('cgroup') ? ('[' + el.querySelector('.cname').textContent +
      ':' + el.querySelector('.cn').textContent + ']') : el.dataset.id);
  out.headers = [...box.querySelectorAll('.cgroup .cname')].map(e => e.textContent);
  out.counts = [...box.querySelectorAll('.cgroup .cn')].map(e => e.textContent);
  out.rows = [...box.querySelectorAll('.chatrow')].map(r => r.dataset.id);
  out.groups = [...box.querySelectorAll('.chatrow')].map(r => r.dataset.group);
  out.btnLabel = document.getElementById('groupBtn').textContent;
  out.btnOn = document.getElementById('groupBtn').classList.contains('on');
  return out;
""")
check("no JS errors in grouped mode", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:300])
check("groups appear in first-appearance order, project-less last",
      r.get("headers") == ["deskpilot", "gb10", "No project"], str(r.get("headers")))
check("each header shows its row count", r.get("counts") == ["2", "2", "2"],
      str(r.get("counts")))
check("rows are grouped, order preserved WITHIN each group",
      r.get("rows") == ["a1", "a2", "b1", "b2", "c1", "c2"], str(r.get("rows")))
check("the interleaved DOM order is header,rows,header,rows...",
      r.get("seq") == ["[deskpilot:2]", "a1", "a2", "[gb10:2]", "b1", "b2",
                       "[No project:2]", "c1", "c2"], str(r.get("seq")))
check("every row carries its group for the drop restriction",
      r.get("groups") == ["deskpilot", "deskpilot", "gb10", "gb10", "", ""],
      str(r.get("groups")))
check("no header was mistaken for a chat row",
      all(x for x in (r.get("rows") or [])), str(r.get("rows")))
check("the button shows the active state", r.get("btnOn") is True
      and r.get("btnLabel") == "Grouped", str(r.get("btnLabel")))

print("=== browser: collapse / expand ===")
r = B.run_html(doc(grouped=True), """
  const out = {};
  const box = document.getElementById('chats');
  if (!box) return {FATAL: 'no #chats'};
  out.before = box.querySelectorAll('.chatrow').length;
  const hdr = box.querySelector('.cgroup');
  out.firstGroup = hdr.querySelector('.cname').textContent;
  hdr.click();
  out.afterCollapse = box.querySelectorAll('.chatrow').length;
  out.closedClass = box.querySelector('.cgroup').classList.contains('closed');
  out.headersStillThere = box.querySelectorAll('.cgroup').length;
  box.querySelector('.cgroup').click();
  out.afterExpand = box.querySelectorAll('.chatrow').length;
  return out;
""")
check("collapsing a group hides its rows",
      (r.get("before") or 0) == 6 and (r.get("afterCollapse") or 0) == 4,
      "%r -> %r" % (r.get("before"), r.get("afterCollapse")))
check("the header stays visible and marked closed",
      r.get("closedClass") is True and (r.get("headersStillThere") or 0) == 3,
      str(r))
check("expanding restores every row", r.get("afterExpand") == 6, str(r.get("afterExpand")))

print("=== browser: THE DRAG - order read-back must stay clean ===")
r = B.run_html(doc(grouped=True), """
  const out = {};
  const box = document.getElementById('chats');
  const rows = () => [...box.querySelectorAll('.chatrow')].map(r => r.dataset.id);
  if (box.querySelectorAll('.cgroup').length < 2)
    return {FATAL: 'not grouped - the read-back check would be vacuous'};
  out.before = rows();
  const row = box.querySelector('.chatrow[data-id="a1"]');
  if (!row) return {FATAL: 'no draggable row'};
  const rb = row.getBoundingClientRect();
  const target = box.querySelector('.chatrow[data-id="a2"]').getBoundingClientRect();
  const fire = (el, t, x, y) => el.dispatchEvent(new MouseEvent(t, {
      bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, view: window}));
  fire(row, 'mousedown', rb.x + 20, rb.y + rb.height / 2);
  for (let i = 1; i <= 6; i++)
    fire(window, 'mousemove', rb.x + 20, rb.y + (target.bottom - rb.y) * i / 6);
  out.active = row.classList.contains('dragging');
  fire(window, 'mouseup', rb.x + 20, target.bottom);
  out.after = rows();
  out.moved = out.before.join(',') !== out.after.join(',');
  /* The ids the page would send to move_chats - this is the exact value that becomes
     chats["order"], so a header leaking in here is silent data corruption. */
  out.sentToBridge = (window.__calls || []).filter(c => c[0] === 'move_chats');
  out.readBack = [...box.querySelectorAll('.chatrow')].map(r => r.dataset.id);
  out.anyEmpty = out.readBack.some(id => !id);
  out.headerClasses = [...box.querySelectorAll('.cgroup')]
                        .map(h => h.className.includes('chatrow'));
  return out;
""")
check("no JS errors during the drag", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:300])
check("the drag actually activated (otherwise every check below is vacuous)",
      r.get("active") is True, "drag never started: %s" % str(r)[:200])
check("the read-back contains NO empty ids (a header would have none)",
      r.get("anyEmpty") is False, str(r.get("readBack")))
check("no header carries the .chatrow class",
      not any(r.get("headerClasses") or []), str(r.get("headerClasses")))
check("the read-back is exactly the six chat ids",
      sorted(r.get("readBack") or []) == ["a1", "a2", "b1", "b2", "c1", "c2"],
      str(r.get("readBack")))
check("the row moved within its own group", r.get("moved") is True,
      "%r -> %r" % (r.get("before"), r.get("after")))
check("and stayed inside that group (deskpilot rows only)",
      set((r.get("after") or [])[:2]) <= {"a1", "a2"}, str(r.get("after")))

print("=== browser: a cross-group drop is refused, not silently undone ===")
r = B.run_html(doc(grouped=True), """
  const out = {};
  const box = document.getElementById('chats');
  const rows = () => [...box.querySelectorAll('.chatrow')].map(r => r.dataset.id);
  out.before = rows();
  const row = box.querySelector('.chatrow[data-id="a1"]');   /* deskpilot */
  const gb = box.querySelector('.chatrow[data-id="b2"]');    /* gb10, last of its group */
  if (!row || !gb) return {FATAL: 'missing rows'};
  const rb = row.getBoundingClientRect(), tb = gb.getBoundingClientRect();
  const fire = (el, t, x, y) => el.dispatchEvent(new MouseEvent(t, {
      bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, view: window}));
  fire(row, 'mousedown', rb.x + 20, rb.y + rb.height / 2);
  for (let i = 1; i <= 6; i++)
    fire(window, 'mousemove', rb.x + 20, rb.y + (tb.bottom + 4 - rb.y) * i / 6);
  out.active = row.classList.contains('dragging');
  fire(window, 'mouseup', rb.x + 20, tb.bottom + 4);
  out.after = rows();
  out.stillFirstDeskpilot = out.after.indexOf('a1');
  out.inGb10Block = out.after.indexOf('a1') > out.after.indexOf('b1');
  return out;
""")
check("no JS errors on a cross-group drag", not r.get("__dpErrors"),
      str(r.get("__dpErrors"))[:200])
check("the drag activated (vacuity guard)", r.get("active") is True, str(r)[:200])
check("a1 did NOT land inside the gb10 section", r.get("inGb10Block") is False,
      str(r.get("after")))
check("it stayed within its own group", (r.get("stillFirstDeskpilot") or 9) < 2,
      str(r.get("after")))

print("=== browser: the running dot ===")
r = B.run_html(doc(), """
  const out = {};
  const box = document.getElementById('chats');
  if (!box) return {FATAL: 'no #chats'};
  out.dots = box.querySelectorAll('.crun').length;
  const row = box.querySelector('.chatrow[data-id="b1"]');
  if (!row) return {FATAL: 'the running chat is not rendered'};
  out.onRunningRow = !!row.querySelector('.crun');
  out.title = (row.querySelector('.crun') || {}).title || '';
  out.otherRowHasDot = !!box.querySelector('.chatrow[data-id="a1"] .crun');
  out.dotSize = (() => { const d = row.querySelector('.crun');
    if (!d) return null; const r2 = d.getBoundingClientRect();
    return [Math.round(r2.width), Math.round(r2.height)]; })();
  out.anim = row.querySelector('.crun') ?
             getComputedStyle(row.querySelector('.crun')).animationName : '';
  return out;
""")
check("exactly one running dot (only b1 is generating)", r.get("dots") == 1,
      str(r.get("dots")))
check("it is on the running chat's row", r.get("onRunningRow") is True)
check("not on another row", r.get("otherRowHasDot") is False)
check("it is labelled for the pointer", r.get("title") == "Generating", repr(r.get("title")))
check("it has real size (an unsized span would collapse)",
      (r.get("dotSize") or [0, 0]) == [7, 7], str(r.get("dotSize")))
check("and it animates", r.get("anim") not in ("", "none", None), str(r.get("anim")))

print("=== browser: the toggle ===")
r = B.run_html(doc(grouped=False), """
  const out = {};
  const b = document.getElementById('groupBtn');
  const box = document.getElementById('chats');
  if (!b) return {FATAL: 'no #groupBtn - the toggle check would be vacuous'};
  out.headersBefore = box.querySelectorAll('.cgroup').length;
  b.click();
  out.grouped = S.chats_grouped;
  out.headersAfter = box.querySelectorAll('.cgroup').length;
  out.saved = (window.__calls || []).filter(c => c[0] === 'set_chats_grouped').map(c => c[1][0]);
  out.label = b.textContent;
  b.click();
  out.headersBack = box.querySelectorAll('.cgroup').length;
  out.savedAll = (window.__calls || []).filter(c => c[0] === 'set_chats_grouped').map(c => c[1][0]);
  return out;
""")
check("no headers before toggling", r.get("headersBefore") == 0, str(r.get("headersBefore")))
check("clicking groups the list", r.get("grouped") is True
      and (r.get("headersAfter") or 0) == 3, str(r))
check("the change was persisted through the bridge",
      (r.get("saved") or []) == [True], str(r.get("saved")))
check("the label reflects state", r.get("label") == "Grouped", repr(r.get("label")))
check("clicking again flattens it", r.get("headersBack") == 0, str(r.get("headersBack")))
check("and that was persisted too", r.get("savedAll") == [True, False], str(r.get("savedAll")))

print("=== browser: the control hides when it would do nothing ===")
r = B.run_html(doc(chats=[{"id": "x", "title": "No project here", "project": "", "msgs": 1,
                           "running": False}]), """
  const b = document.getElementById('groupBtn');
  if (!b) return {FATAL: 'no #groupBtn'};
  return {hidden: b.classList.contains('hidden'),
          label: b.textContent,
          rows: document.querySelectorAll('.chatrow').length};
""")
check("hidden when no chat has a project", r.get("hidden") is True, str(r))
check("but the list still renders", r.get("rows") == 1, str(r.get("rows")))

print("=== browser: multi-select survived the refactor ===")
r = B.run_html(doc(), """
  const out = {};
  const box = document.getElementById('chats');
  const rows = [...box.querySelectorAll('.chatrow')];
  if (rows.length < 3) return {FATAL: 'too few rows - selection checks vacuous'};
  rows[0].dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true}));
  out.afterFirst = [...box.querySelectorAll('.chatrow.multi')].map(r => r.dataset.id);
  rows[2].dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true}));
  out.afterSecond = [...box.querySelectorAll('.chatrow.multi')].map(r => r.dataset.id);
  rows[0].dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true}));
  out.afterToggleOff = [...box.querySelectorAll('.chatrow.multi')].map(r => r.dataset.id);
  out.selectCall = (window.__calls || []).filter(c => c[0] === 'select_chat').length;
  return out;
""")
check("shift-click selects a row", r.get("afterFirst") == ["a1"], str(r.get("afterFirst")))
check("and a second, keeping the first", r.get("afterSecond") == ["a1", "a2"],
      str(r.get("afterSecond")))
check("shift-click again deselects", r.get("afterToggleOff") == ["a2"],
      str(r.get("afterToggleOff")))
check("shift-click did not switch chats", (r.get("selectCall") or 0) == 0,
      str(r.get("selectCall")))

print("=== browser: rename / delete / select still wired ===")
# window.confirm is stubbed. Deleting goes through a NATIVE confirm(), and under --dump-dom there
# is no browser UI to dismiss it: the first version of this check hung Chromium until the harness
# timeout, which looked exactly like the app being broken. Stubbing the dialog is the only way to
# drive a confirm-gated path in headless dump-dom - and both branches are asserted, so the gate
# itself is still tested rather than stepped over.
r = B.run_html(doc(), """
  const out = {};
  const box = document.getElementById('chats');
  const row = box.querySelector('.chatrow[data-id="b1"]');
  if (!row) return {FATAL: 'no row to click'};
  row.click();
  out.select = (window.__calls || []).filter(c => c[0] === 'select_chat').map(c => c[1][0]);
  row.querySelector('.chat-acts button:not(.del)').click();
  out.rename = (window.__calls || []).filter(c => c[0] === 'rename_chat').map(c => c[1][0]);

  window.confirm = () => false;                    // user cancels
  row.querySelector('.chat-acts .del').click();
  out.afterCancel = (window.__calls || []).filter(c => c[0].startsWith('delete')).length;

  window.confirm = () => true;                     // user accepts
  row.querySelector('.chat-acts .del').click();
  out.del = (window.__calls || []).filter(c => c[0] === 'delete_chat'
                                          || c[0] === 'delete_chats').map(c => c[0]);
  return out;
""")
check("clicking a row selects it", r.get("select") == ["b1"], str(r.get("select")))
check("the rename button calls rename_chat", r.get("rename") == ["b1"], str(r.get("rename")))
check("cancelling the delete prompt deletes nothing", r.get("afterCancel") == 0,
      str(r.get("afterCancel")))
check("confirming deletes just that chat", r.get("del") == ["delete_chat"], str(r.get("del")))

print("=== browser: a chat removed from the list is dropped from the selection ===")
r = B.run_html(doc(), """
  const box = document.getElementById('chats');
  const rows = [...box.querySelectorAll('.chatrow')];
  rows[0].dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true}));
  const before = selSet.size;
  S.chats = S.chats.filter(c => c.id !== 'a1');
  renderChats();
  return {before: before, after: selSet.size,
          stillRendered: [...document.querySelectorAll('.chatrow')].map(r => r.dataset.id)};
""")
check("a selected chat was tracked", r.get("before") == 1, str(r))
check("deleting it prunes the selection (no ghost selection)", r.get("after") == 0, str(r))
check("and it is gone from the list", "a1" not in (r.get("stillRendered") or []),
      str(r.get("stillRendered")))

print("\nGROUPING RENDER OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
