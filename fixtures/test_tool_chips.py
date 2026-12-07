# -*- coding: utf-8 -*-
r"""Tool-chip contract: the vocabulary the Python side emits MUST match the CSS it lands in.

WHY THIS SUITE EXISTS. The chips rendered neutral grey instead of green for sixteen of
twenty-nine tools and NOTHING raised an error. Python published PERM_CYCLE's own level
names ("always"/"ask"/"off") into chrome.tools; the stylesheet only knew .allow/.ask/.off.
A missing CSS class is a silent failure - no exception, no console error, just a wrong
colour - so no existing test could have caught it. The fix normalises on the JS side and
adds .always to the CSS; this suite pins BOTH halves so the pair cannot drift again.

The rule: for every state Python can emit, web_ui.html must contain a styling rule for
that exact token (or a documented alias of it). If someone renames a level, this fails.
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app

PASS = FAIL = 0
fails = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        fails.append(name)
        print("FAIL  %s   %s" % (name, str(detail)[:400]))


# ── isolate the store BEFORE importing/constructing anything ───────────────
tmp = Path(tempfile.mkdtemp(prefix="chip_"))
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1",
             "model_name": "test-model", "api_key": "",
             "window_geometry": "1280x800+100+100"})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"

# No network, no MCP children, no engine probes.
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
api = web_main.Api(w)

# The bridge marshals every call onto the pump thread and blocks the caller. That is
# correct for pywebview's worker thread, and this suite is a caller too - so the pump
# must actually be running, which is also a real assertion about the app.
check("pump thread is alive, so bridge calls can be marshalled",
      w._pump.is_alive(), w._pump)

print("=== 1. the vocabulary Python emits ===")
check("PERM_CYCLE is the three levels the UI cycles",
      app.PERM_CYCLE == ("always", "ask", "off"), app.PERM_CYCLE)

# v1.2.145: built-in groups (the agent tools) fold by default, which hides their member chips. This
# suite is about every registry tool reaching the page, so it unfolds them; folding itself is
# covered by test_tool_strip_fold_h.py. A group HEADER is not a tool and is not counted.
w.settings["tool_groups_expanded"] = [g[0] for g in app.TOOL_GROUPS]
chrome = w._chrome_state()
tools = [t for t in (chrome.get("tools") or []) if not (t.get("group") and t.get("builtin"))]
check("chrome.tools covers every built-in tool (MCP tools are appended too)",
      len(tools) >= len(app.TOOLS),
      "%d vs %d" % (len(tools), len(app.TOOLS)))
check("chrome.tools is a list of dicts with name+state+label",
      all(isinstance(t, dict) and "name" in t and "state" in t and "label" in t
          for t in tools),
      [t for t in tools if not isinstance(t, dict)][:2])

states = sorted({t["state"] for t in tools})
# "mixed" is not a permission - it is a server header reporting that its tools do NOT agree. It is in
# the vocabulary deliberately so the page styles it neutrally instead of falling back to amber and
# claiming "ask".
check("every emitted state is in the app's own vocabulary",
      set(states) <= set(app.PERM_CYCLE) | {"allow", "withheld", "granted", "mixed"}, states)

# The default mix must survive to the page. Asserted as an INVARIANT against DEFAULT_PERMS rather
# than a literal count: the pinned "16 always / 13 ask" went red the moment batch 5 added
# ask_user_question, exactly like the "28 tools" and "one bump for this turn" pins before it. What
# actually matters is that the page shows the same mix the settings define - true for any registry.
from collections import Counter
mix = Counter(t["state"] for t in tools)
expect = Counter(app.DEFAULT_PERMS[n] for n, _ in app.TOOLS)
check("the page's default mix equals DEFAULT_PERMS exactly", dict(mix) == dict(expect),
      "page=%r settings=%r" % (dict(mix), dict(expect)))
check("and every registry tool is represented in that mix",
      sum(mix.values()) == len(app.TOOLS), "%d chips for %d tools"
      % (sum(mix.values()), len(app.TOOLS)))
check("the mix has both an always-group and an ask-group (not all one setting)",
      mix.get("always", 0) > 0 and mix.get("ask", 0) > 0, dict(mix))

print("\n=== 2. the stylesheet must style EVERY token Python can emit ===")
ui = (HERE / "web_ui.html").read_text(encoding="utf-8")
css_classes = set(re.findall(r"\.tb-chip\.([a-z]+)\s*\{", ui))
check("css defines .tb-chip rules", len(css_classes) >= 4, sorted(css_classes))

# JS normalises the backend vocabulary to CSS class names; read that map out of the file
# so the assertion is about the REAL pairing, not a hand-typed duplicate.
m = re.search(r"const CHIP_CLASS\s*=\s*\{(.*?)\};", ui, re.S)
check("web_ui.html defines a CHIP_CLASS normalisation map", m is not None)
chip_class = {}
if m:
    for k, v in re.findall(r'([a-z]+)\s*:\s*"([a-z]+)"', m.group(1)):
        chip_class[k] = v

for st in states:
    target = chip_class.get(st)
    check("state %r maps to a CSS class" % st, target is not None, st)
    if target:
        check("CSS has .tb-chip.%s (target of %r)" % (target, st),
              target in css_classes, sorted(css_classes))

# Unmapped states fall back to "ask"; that fallback must itself be a real class.
check("fallback class in the JS is styled", "ask" in css_classes, sorted(css_classes))

print("\n=== 3. cycle_perm walks PERM_CYCLE and persists ===")
name = app.TOOLS[0][0]
start = w._perm_get(name)
seen = [start]
for _ in range(3):
    api.cycle_perm(name)
    seen.append(w._perm_get(name))
check("cycle returns to its start after 3 clicks", seen[0] == seen[3], seen)
check("cycle visits all three levels exactly once",
      sorted(seen[:3]) == sorted(app.PERM_CYCLE), seen)
check("cycle order follows PERM_CYCLE",
      seen[:3] == list(app.PERM_CYCLE[app.PERM_CYCLE.index(start):] +
                       app.PERM_CYCLE[:app.PERM_CYCLE.index(start)]), seen)

on_disk = json.loads((tmp / "deskpilot_settings.json").read_text(encoding="utf-8"))
check("cycle_perm persisted to disk",
      on_disk.get("tool_permissions", {}).get(name) == w._perm_get(name),
      on_disk.get("tool_permissions", {}).get(name))

print("\n=== 4. 'Tools off' snapshots and restores the exact mix ===")
before = dict(w.settings.get("tool_permissions") or {})
before_mix = Counter(before.values())
check("the pre-toggle map is mixed, so restore is a real test",
      len(before_mix) > 1, dict(before_mix))

api.toggle_tools_off(True)
off_map = dict(w.settings.get("tool_permissions") or {})
check("checking turns every tool off", set(off_map.values()) == {"off"},
      Counter(off_map.values()))
check("chrome reports tools_off while checked",
      w._chrome_state().get("tools_off") is True)
check("chips all read 'off' while checked",
      {t["state"] for t in w._chrome_state()["tools"]} == {"off"},
      {t["state"] for t in w._chrome_state()["tools"]})

api.toggle_tools_off(False)
after = dict(w.settings.get("tool_permissions") or {})
check("unchecking restores the EXACT previous per-tool map", after == before,
      [ (k, before.get(k), after.get(k)) for k in before if before.get(k) != after.get(k)][:5])
check("snapshot key is cleared after restore",
      "tools_off_snapshot" not in w.settings)
check("chrome reports tools_off cleared",
      w._chrome_state().get("tools_off") is False)

print("\n=== 5. Studio withholding wins over a stored 'always' ===")
# The app's own predicate is the oracle; the chip must agree with it, not with _perm_get.
victim = None
for n in app.DEFAULT_PERMS:
    if app.DEFAULT_PERMS[n] == "always":
        victim = n
        break
check("found a default-always tool to test withholding", victim is not None, victim)
if victim:
    check("stored level is always before the test", w._perm_get(victim) == "always",
          w._perm_get(victim))
    # studio_tool_withheld must drive the chip, so patch the oracle rather than the chip.
    orig = app.studio_tool_withheld
    app.studio_tool_withheld = lambda *a, **k: True
    try:
        check("withheld tool reports state 'off', not 'always'",
              w._tool_chip_state(victim) == "off", w._tool_chip_state(victim))
        check("withheld tool maps to the danger class",
              chip_class.get("off") == "off" and "off" in css_classes)
    finally:
        app.studio_tool_withheld = orig
    check("restoring the oracle restores the chip", w._tool_chip_state(victim) == "always",
          w._tool_chip_state(victim))

print("\n=== 6. toggle_tools_off honours its argument (the checkbox bug) ===")
# The JS originally called toggle_tools_off() with no argument; the default was True,
# so UNCHECKING the box re-sent True and never restored anything.
sig_ok = re.search(r'\$\("toolsOffBox"\)\.onchange\s*=\s*\(e\)\s*=>\s*call\("toggle_tools_off",\s*e\.target\.checked\)', ui) is not None
check("checkbox passes e.target.checked, not a bare call", sig_ok,
      "bare call would default to True and make unchecking a no-op")
api.toggle_tools_off(False)
check("toggle_tools_off(False) is a restore, not a no-op",
      w._chrome_state().get("tools_off") is False and
      "tools_off_snapshot" not in w.settings)

print("\n=== 7. MCP tools fold under one header per server ===")
# The owner's 2026-11-10 complaint: a connected Playwright server painted 21 chips across four rows.
# The Tk bar already folds them (`_mcp_rebuild_permissions_bar`); the web strip did not. Sections 1-6
# run with `_mcp_connect_all` stubbed out, so NOTHING above exercises the MCP branch at all - a
# grouping bug could sit there untouched while this suite reported 33 passes.
_real_map = dict(getattr(w, "_mcp_tool_map", {}) or {})
FAKE = {"mcp_Playrght_browser_navigate": ("Playrght", "navigate"),
        "mcp_Playrght_browser_click": ("Playrght", "click"),
        "mcp_Playrght_browser_snapshot": ("Playrght", "snapshot"),
        "mcp_OtherSrv_alpha": ("OtherSrv", "alpha"),
        "mcp_OtherSrv_beta": ("OtherSrv", "beta")}


def chips():
    ts = w._chrome_state()["tools"]
    # MCP server headers only: v1.2.145 added a BUILT-IN group (the agent tools, mcp=False),
    # which test_tool_strip_fold_h.py covers.
    grp = [t for t in ts if t.get("group") and t.get("mcp")]
    mem = [t for t in ts if t.get("mcp") and not t.get("group")]
    return grp, mem


try:
    w._mcp_tool_map = dict(FAKE)
    grp, mem = chips()
    check("two servers -> two headers", len(grp) == 2, [(g["label"], g.get("server")) for g in grp])
    check("a freshly connected server is COLLAPSED by default", not mem,
          "expanding it unprompted is what filled the strip")
    check("header label is 'server (count)'",
          any(g["label"] == "Playrght (3)" for g in grp), [g["label"] for g in grp])
    check("header carries the fields the page needs to fold it",
          all({"server", "count", "expanded", "group"} <= set(g) for g in grp),
          [sorted(g) for g in grp][:1])
    check("folding does NOT withdraw tools from the model",
          len(w._mcp_tool_map) == 5,
          "presentation only: the request's tools array is built from _mcp_tool_map")

    # Shared state with the Tk bar, not a web-only key: both UIs must agree about what is open.
    check("the header reports the app's own collapsed state",
          all(g["expanded"] is False for g in grp), [g["expanded"] for g in grp])
    check("_mcp_is_collapsed agrees with what the page was told",
          all(w._mcp_is_collapsed(g["server"]) for g in grp), "")

    api.toggle_mcp_group("Playrght")
    grp, mem = chips()
    check("expanding one server reveals exactly its own tools",
          sorted(t["name"] for t in mem) == sorted(
              n for n, (s, _) in FAKE.items() if s == "Playrght"),
          [t["name"] for t in mem])
    check("the other server stays folded", not any(g["server"] == "OtherSrv" and g["expanded"]
                                                   for g in grp), [g["expanded"] for g in grp])
    check("member label is 'tool (server)'",
          any(t["label"] == "navigate (Playrght)" for t in mem), [t["label"] for t in mem])
    check("expansion persisted to the app's own key",
          "Playrght" in (json.loads((tmp / "deskpilot_settings.json")
                                    .read_text(encoding="utf-8"))
                         .get("mcp_bar_expanded") or []),
          "a web-only key would drift from the Tk bar")
    check("the Tk bar now agrees it is expanded",
          w._mcp_is_collapsed("Playrght") is False, "")

    # The interaction that would make the fold useless: clicking a member chip must NOT collapse the
    # group, or the chip vanishes under the cursor mid-cycle and a 25-tool server is impossible to
    # configure. Verified by hand first, then pinned here.
    api.cycle_perm("mcp_Playrght_browser_navigate")
    grp, mem = chips()
    check("cycling a member's permission leaves the group open",
          any(g["server"] == "Playrght" and g["expanded"] for g in grp),
          [g["expanded"] for g in grp])
    check("and the chip just clicked is still on screen",
          any(t["name"] == "mcp_Playrght_browser_navigate" for t in mem),
          [t["name"] for t in mem])
    check("cycling a member does not touch the expanded list",
          w.settings.get("mcp_bar_expanded") == ["Playrght"],
          repr(w.settings.get("mcp_bar_expanded")))

    api.toggle_mcp_group("Playrght")
    grp, mem = chips()
    check("clicking again folds it back", not mem, [t["name"] for t in mem])

    # The hazard of a header that looks like a chip: if the page routed it through cycle_perm it would
    # write a bogus permission key and silently change what the model may call.
    perms_before = dict(w.settings.get("tool_permissions") or {})
    api.toggle_mcp_group("Playrght")
    api.toggle_mcp_group("Playrght")
    perms_after = dict(w.settings.get("tool_permissions") or {})
    check("folding a server changes NO permission", perms_after == perms_before,
          [(k, perms_before.get(k), perms_after.get(k))
           for k in set(perms_before) | set(perms_after)
           if perms_before.get(k) != perms_after.get(k)][:4])
    check("no 'mcp_group:' key ever reaches tool_permissions",
          not any(k.startswith("mcp_group:") for k in perms_after),
          "the header's chip name is a UI handle, not a tool")

    # Header hue: one colour only when the group agrees. A green header over a mixed server would
    # read as "all allowed" and invite a wrong assumption about a tool that still asks.
    w.settings.setdefault("tool_permissions", {})
    # ⚠ The mixed states must EXCLUDE the value a mixed header is expected to report. A first version
    # mixed {always, ask} and asserted the header says "ask" - but the broken code returns
    # next(iter(states)), and set order for strings is hash-randomised per process, so the broken code
    # sometimes yielded "ask" and the check passed on broken code by luck. Control c64 caught it: the
    # suite stayed green when the bug was reintroduced. Mixing always + off makes it deterministic -
    # no member is "ask", so any member's state is provably wrong.
    w.settings["tool_permissions"].update(
        {"mcp_Playrght_browser_navigate": "always",
         "mcp_Playrght_browser_click": "off",
         "mcp_Playrght_browser_snapshot": "always"})
    grp, _ = chips()
    ph = next(g for g in grp if g["server"] == "Playrght")
    # ⚠ v1.2.63 reported "ask" for a mixed group; the owner's 2026-11-11 ask makes the distinction the
    # whole point ("the label will be green, amber or red if they are all allow, ask or deny"), so a
    # mixed server must say so rather than borrow a real level's colour.
    check("a MIXED server header reports 'mixed', not a permission it does not have",
          ph["state"] == "mixed", ph["state"])
    check("and it is not simply some member's state",
          ph["state"] not in {"always", "off", "ask"}, ph["state"])
    check("a mixed header maps to a styled class", chip_class.get("mixed") in css_classes,
          "%r -> %r (a missing key falls back to amber and claims 'ask')"
          % ("mixed", chip_class.get("mixed")))
    check("and the page declares the group UNANIMOUS only when it is",
          ph.get("unanimous") is False, repr(ph.get("unanimous")))
    w.settings["tool_permissions"].update(
        {"mcp_Playrght_browser_navigate": "always",
         "mcp_Playrght_browser_click": "always",
         "mcp_Playrght_browser_snapshot": "always"})
    grp, _ = chips()
    ph = next(g for g in grp if g["server"] == "Playrght")
    check("a UNANIMOUS server header reports that state", ph["state"] == "always", ph["state"])
    check("and declares itself unanimous", ph.get("unanimous") is True, repr(ph.get("unanimous")))
    check("and that token maps to a styled class, like every other chip state",
          chip_class.get(ph["state"]) in css_classes,
          "%r -> %r" % (ph["state"], chip_class.get(ph["state"])))

    tip = ph.get("tip") or ""
    check("a folded header's tooltip names its tools so it is not opaque",
          "navigate" in tip and "click the name" in tip, tip[:200])

    # ── the page half: this suite exists because a missing CSS class fails silently ──
    check("the page has a group branch that does not route through cycle_perm",
          re.search(r'if \(t\.group\)[\s\S]{0,1600}?call\("toggle_mcp_group", t\.server\)', ui)
          is not None, "a header clicked as a chip would cycle a non-existent permission")
    check("CSS styles .tb-chip.grp (the header's own class)", "grp" in css_classes,
          sorted(css_classes))
    check("Api exposes toggle_mcp_group for the page's call",
          hasattr(api, "toggle_mcp_group"), "the gate's bridge check would also catch this")

    # The affordance that removes the clutter must not re-create it. Expanding this server measured 9
    # rows / 146px inside the composer column, and .transcript-wrap is flex:1 min-height:0 - so an
    # uncapped strip eats the chat. Pinned at the source because the failure is silent: it only shows
    # up as a squashed window, which no DOM assertion here would notice.
    strip_rule = re.search(r"\.toolstrip\s*\{([^}]*)\}", ui)
    body = " ".join((strip_rule.group(1) if strip_rule else "").split()).replace(" ", "")
    # Assert a REAL cap, not the mere presence of the property: `max-height:none` contains
    # "max-height", so a substring test passes on the uncapped version and the check is vacuous.
    check("the strip caps its height to a real value",
          re.search(r"max-height:(?!none)", body) is not None, body[:150])
    check("and scrolls instead of growing", "overflow-y:auto" in body, body[:150])
    # ── 8. the half a source grep CANNOT see: computed colour ──────────────────────────────
    # This suite was entirely source-grep until now, and that is precisely why the bug below was
    # invisible to it. `.tb-chip.mcp{color:var(--accent)}` sat AFTER .allow/.ask/.off at the SAME
    # specificity, so it won the cascade and painted every MCP chip blue whatever its permission. The
    # classes on the element were correct, the state in the data was correct, the click handler was
    # correct - only the rendered colour lied. Owner 2026-11-11: "you can't click on each one once you
    # open it up to change their permissions. They are all blue in color".
    # So: assert the COLOUR AN ELEMENT ACTUALLY COMPUTES, and assert it against a built-in chip in the
    # same state rather than against a remembered hex (the two palettes differ, and a palette change
    # must not turn this red).
    import _browser as B  # noqa: E402
    w.settings["mcp_bar_expanded"] = ["Playrght"]
    w.settings["tool_permissions"].update(
        {"mcp_Playrght_browser_navigate": "always",
         "mcp_Playrght_browser_click": "off",
         "mcp_Playrght_browser_snapshot": "ask"})
    # A reference colour per state, taken from BUILT-IN chips. DEFAULT_PERMS contains no "off" tool,
    # so one built-in is forced off here - otherwise there is no built-in to compare an off MCP chip
    # against and the check silently has nothing to assert.
    # app.TOOLS entries are (name, icon) tuples, not objects - the same shape that broke an earlier
    # teardown in this file.
    builtin_off = next(t[0] for t in app.TOOLS if t[0] not in FAKE)
    w.settings["tool_permissions"][builtin_off] = "off"
    bdoc = B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>")
    bres = B.run_html(bdoc, r"""
      const chips = [...document.querySelectorAll('#tools .tb-chip')];
      const LV = ['allow', 'ask', 'off'];
      const ref = {};            /* state -> colour, taken from BUILT-IN chips */
      const mcp = [];
      for (const c of chips) {
        if (c.classList.contains('grp')) continue;
        const st = LV.find(x => c.classList.contains(x));
        const col = getComputedStyle(c).color;
        if (c.classList.contains('mcp')) mcp.push({t: c.textContent.trim().slice(0, 26),
                                                   state: st, color: col});
        else if (st && !ref[st]) ref[st] = col;
      }
      const grp = chips.find(c => c.classList.contains('grp') && c.classList.contains('mcp'));
      const head = document.querySelector('.tb-head');
      const hcs = head ? getComputedStyle(head) : null;
      /* .size belongs OUTSIDE the Set. As written, `new Set(els.map(...).size)` builds a Set from a
         NUMBER: new Set(4) is an EMPTY set (a number is not iterable), so this returned an empty Set
         for every layout, JSON.stringify turned it into "{}", and the row check below compared {} to
         {} and passed no matter how many rows the strip had. Caught only because the same helper was
         written a second time in a throwaway probe and probed with a sanity guard on it. */
      const rows = els => new Set(els.map(c => { const r = c.getBoundingClientRect();
                          return Math.round(r.top + r.height / 2); }));
      const strip = document.querySelector('.toolstrip');
      const srows = rows([...strip.querySelectorAll('.tb-chip, .tb-head')]);
      return {headBorder: hcs ? hcs.borderTopWidth + ' ' + hcs.borderTopStyle : null,
              // getBoundingClientRect, NOT getComputedStyle: an element with `display:contents` paints
              // no box, yet its computed style still reports the specified border and background. A
              // check that reads only computed style passes on the exact bug it is meant to catch.
              headDisplay: hcs ? hcs.display : null,
              headW: head ? Math.round(head.getBoundingClientRect().width) : 0,
              headH: head ? Math.round(head.getBoundingClientRect().height) : 0,
              headBg: hcs ? hcs.backgroundColor : null,
              keyColor: head ? getComputedStyle(head.querySelector('.tb-key span')).color : null,
              titleColor: head ? getComputedStyle(head.querySelector('.tb-title')).color : null,
              headCursor: hcs ? hcs.cursor : null,
              headClickable: !!(head && head.onclick),
              titleTransform: head ? getComputedStyle(head.querySelector('.tb-title'))
                                       .textTransform : null,
              // Rows by vertical CENTRE: a 13px pill and a 15px chip share a flex line but have
              // different `top`, and counting by top invents a row that is not there.
              rowsWithLegend: srows.size,
              rowsChipsOnly: rows([...strip.querySelectorAll('.tb-chip')]).size,
              // Guard on the helper itself: a 0 here means every row assertion is meaningless, so it
              // must fail loudly instead of comparing two zeros.
              rowsSane: rows([...strip.querySelectorAll('.tb-chip')]).size > 0,
              ref: ref, mcp: mcp, distinct: new Set(mcp.map(m => m.color)).size,
              grpClass: grp ? grp.className : null,
              grpColor: grp ? getComputedStyle(grp).color : null,
              halves: grp ? [...grp.querySelectorAll('span')].map(s => s.className) : [],
              refColors: new Set(Object.values(ref)).size};
    """) or {}
    print("\n=== 8. computed colour (the check a source grep cannot do) ===")
    check("the reference colours really are distinct", bres.get("refColors") == 3,
          "built-in chips compute %s colours: %s" % (bres.get("refColors"), bres.get("ref")))
    check("three MCP tools in three states render in three DIFFERENT colours",
          bres.get("distinct") == 3,
          "%s - one colour means the cascade is overriding the state class" % bres.get("distinct"))
    for m in (bres.get("mcp") or []):
        check("MCP chip %r matches a built-in chip in state %r" % (m["t"], m["state"]),
              m["color"] == (bres.get("ref") or {}).get(m["state"]),
              "mcp %s vs built-in %s" % (m["color"], (bres.get("ref") or {}).get(m["state"])))
    check("the header splits into two controls (bulk-set + fold)",
          sorted(bres.get("halves") or []) == ["garw", "gnm"], bres.get("halves"))
    check("a mixed header computes a colour of its own",
          "mixed" in (bres.get("grpClass") or ""), bres.get("grpClass"))

    # ── the legend must read as a LABEL, not as one more tool ────────────────────────────
    # Owner 2026-11-11: "it just blends in ... it just looks like an additional tool". It used to be
    # `display:contents`, so its parts were bare flex items at the chips' baseline, and "🔐 Tools" had
    # the same icon+word silhouette as "🔎 Web". Asserted here rather than left to a screenshot because
    # the regression is silent: reverting one CSS line makes it blend back in.
    check("the legend paints a real box (not display:contents)",
          (bres.get("headDisplay") or "contents") != "contents"
          and (bres.get("headW") or 0) > 40 and (bres.get("headH") or 0) > 0,
          "display=%r %sx%s px - a contents element has no box, so border and background are "
          "specified but never painted" % (bres.get("headDisplay"), bres.get("headW"),
                                           bres.get("headH")))
    def contrast(fg, bg):
        """WCAG 2.x ratio from two painted 'rgb(r, g, b)' strings.

        Read off the LIVE page, not from token names: a token retune elsewhere must be able to fail
        this check, which is the whole point - the faintness was introduced by ME last turn when I set
        the legend to --faint while quieting it as a unit (2.72:1 against the pill, under AA's 4.5).
        """
        def lin(u):
            u = u / 255.0
            return u / 12.92 if u <= 0.03928 else ((u + 0.055) / 1.055) ** 2.4

        def L(c):
            m = re.findall(r"[\d.]+", str(c))[:3]
            if len(m) < 3:
                return None
            r, g, b = (lin(float(x)) for x in m)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        la, lb = L(fg), L(bg)
        if la is None or lb is None:
            return None
        hi, lo = max(la, lb), min(la, lb)
        return (hi + 0.05) / (lo + 0.05)

    kc = contrast(bres.get("keyColor"), bres.get("headBg"))
    tc = contrast(bres.get("titleColor"), bres.get("headBg"))
    check("the key words clear WCAG AA against the pill (4.5:1)",
          kc is not None and kc >= 4.5,
          "%.2f:1 (%s on %s) - --faint measured 2.72:1 and read as smudges"
          % (kc or 0, bres.get("keyColor"), bres.get("headBg")))
    check("the heading clears AA too", tc is not None and tc >= 4.5,
          "%.2f:1 (%s)" % (tc or 0, bres.get("titleColor")))
    check("and the keys stay BELOW the heading, so the pill has a hierarchy",
          kc is not None and tc is not None and kc < tc,
          "keys %.2f vs heading %.2f" % (kc or 0, tc or 0))
    check("the legend is a contained unit, not a bare flex item",
          (bres.get("headBorder") or "").startswith("1px dashed")
          and (bres.get("headBg") or "rgba(0, 0, 0, 0)") != "rgba(0, 0, 0, 0)",
          "border=%r bg=%r" % (bres.get("headBorder"), bres.get("headBg")))
    check("and reads as a label (uppercase, tracked)",
          bres.get("titleTransform") == "uppercase", bres.get("titleTransform"))
    check("DASHED, unlike a control's solid border",
          "dashed" in (bres.get("headBorder") or ""),
          "a solid box here would make the legend look like the server header, which IS clickable")
    check("it is not clickable and does not look clickable",
          bres.get("headClickable") is False and bres.get("headCursor") != "pointer",
          "onclick=%r cursor=%r" % (bres.get("headClickable"), bres.get("headCursor")))
    check("the row counter counts at all", bres.get("rowsSane") is True,
          "rows(chips)=%r - zero means the next check proves nothing"
          % bres.get("rowsChipsOnly"))
    check("standing out did not cost a row",
          bres.get("rowsWithLegend") == bres.get("rowsChipsOnly")
          and (bres.get("rowsWithLegend") or 0) > 0,
          "%s rows with the legend vs %s without" % (bres.get("rowsWithLegend"),
                                                     bres.get("rowsChipsOnly")))

    # Click each half and see which bridge method it reaches. The header LOOKS like a chip, so the
    # hazard is that clicking it cycles a permission that does not exist, or that folding the list
    # quietly rewrites every tool under it.
    # ⚠ The payload must be an OBJECT. _browser.run_html parses the result div by its container and
    # returns nothing usable for a bare array, raising "result div holds no payload" even though the
    # page wrote the answer - a trap that cost a detour earlier in this session and is worth pinning
    # here so the next probe does not rediscover it.
    click_res = B.run_html(bdoc, r"""
      const g = document.querySelector('#tools .tb-chip.grp.mcp');
      const out = [];
      g.querySelector('.garw').click();
      out.push((window.__calls || []).slice(-1)[0]);
      g.querySelector('.gnm').click();
      out.push((window.__calls || []).slice(-1)[0]);
      g.querySelector('.gnm').dispatchEvent(new MouseEvent('click', {shiftKey: true,
                                                                     bubbles: true}));
      out.push((window.__calls || []).slice(-1)[0]);
      return {calls: out};
    """) or {}
    calls = [c.get("m") if isinstance(c, dict) else c
             for c in (click_res.get("calls") or [])]
    print("\n=== 9. what each half of the header actually calls ===")
    check("the arrow folds, and does not touch permissions",
          "toggle_mcp_group" in str(calls[0]), str(calls[0]))
    check("the name bulk-sets the server", "set_mcp_group_perm" in str(calls[1]), str(calls[1]))
    check("shift-clicking the name undoes it", "restore_mcp_group_perm" in str(calls[2]),
          str(calls[2]))

    # ── 10. the bulk control itself ──────────────────────────────────────────────────────
    print("\n=== 10. setting a whole server at once ===")
    w.settings["tool_permissions"].update(
        {"mcp_Playrght_browser_navigate": "always",
         "mcp_Playrght_browser_click": "off",
         "mcp_Playrght_browser_snapshot": "ask"})
    mix_before = {n: (w.settings["tool_permissions"].get(n) or "default")
                  for n in FAKE if n.startswith("mcp_Playrght")}
    api.set_mcp_group_perm("Playrght", "always")
    grp, mem = chips()
    check("every tool of that server is now allow",
          all(t["state"] == "always" for t in mem), {t["name"][-9:]: t["state"] for t in mem})
    check("the header now claims the shared level, not 'mixed'",
          next(g for g in grp if g["server"] == "Playrght")["state"] == "always", "")
    check("the OTHER server is untouched",
          all((w.settings["tool_permissions"].get(n) or "default") == "default"
              for n in FAKE if n.startswith("mcp_OtherSrv")), "")
    api.restore_mcp_group_perm("Playrght")
    mix_after = {n: (w.settings["tool_permissions"].get(n) or "default")
                 for n in FAKE if n.startswith("mcp_Playrght")}
    check("undo puts the tuned mix back exactly",
          mix_after == mix_before, "%s -> %s" % (mix_before, mix_after))
    check("and the header goes back to reporting mixed",
          next(g for g in chips()[0] if g["server"] == "Playrght")["state"] == "mixed", "")
    check("bulk change persists to disk",
          "mcp_group_snapshot" in json.loads((tmp / "deskpilot_settings.json")
                                             .read_text(encoding="utf-8")),
          "a bulk change that dies on restart is not a setting")
    check("it does NOT reuse the 'Tools off' snapshot key",
          "tools_off_snapshot" not in (json.loads((tmp / "deskpilot_settings.json")
                                                  .read_text(encoding="utf-8"))),
          "two bulk features sharing a key means restoring one clobbers the other")
    check("Api exposes both bulk methods the page calls",
          hasattr(api, "set_mcp_group_perm") and hasattr(api, "restore_mcp_group_perm"), "")
finally:
    # Restore the map this suite borrowed. The permission edits and the expanded list are NOT rolled
    # back: they live in a throwaway temp profile that nothing else reads, and a first attempt here
    # tried to rebuild the permission map from app.TOOLS and died with a ValueError in cleanup - a
    # teardown that crashes is worse than one that does nothing, because it hides the real result.
    w._mcp_tool_map = _real_map

print("\n" + "=" * 70)
print("PASS %d   FAIL %d" % (PASS, FAIL))
if FAIL:
    print("FAILED: " + ", ".join(fails))
sys.exit(1 if FAIL else 0)
