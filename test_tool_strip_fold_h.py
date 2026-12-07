# -*- coding: utf-8 -*-
r"""v1.2.145: the tool strip folds, and the agent tools fold under one header (owner 2026-12-06).

Claims:

1. The whole strip folds down to its "Tools" heading. The app persists the choice
   (tools_strip_collapsed) and publishes it as chrome.tools_collapsed; the page hides the key and
   every chip. Folding hides chips only: no permission changes, the chip list is unchanged.
   Only the heading WORD is the control - the legend pill around it is still not clickable.
2. The agent tools (app.TOOL_GROUPS "agents") collapse under ONE header, like an MCP server: placed
   where its first member (Subagent) was, folded by default, label "Agents (6)", state = the members'
   shared level or "mixed". Unfolding shows the six chips right after it, in order; the choice
   persists (tool_groups_expanded).
3. The header's name sets all six at once (allow -> ask -> off), saving the previous mix under its
   OWN key (tool_group_snapshot - never mcp_group_snapshot or tools_off_snapshot); shift-click puts
   the mix back. No tool outside the group is touched.
4. Folding is presentation only: the member tools stay in the request's tools array.
5. The page routes each control to the right bridge method, and the MCP header still uses its own.
"""
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deskpilot as app                                          # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s   %s" % (name, str(detail)[:400]))


tmp = Path(tempfile.mkdtemp(prefix="fold_"))
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model", "api_key": "",
             "window_geometry": "1280x800+100+100"})
SFILE = tmp / "deskpilot_settings.json"
SFILE.write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = SFILE
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
api = web_main.Api(w)
w._mcp_tool_map = {"mcp_Srv_browser_a": ("Srv", "browser_a"),
                   "mcp_Srv_browser_b": ("Srv", "browser_b")}
GROUP = next(g for g in app.TOOL_GROUPS if g[0] == "agents")
MEMBERS = list(GROUP[3])


def disk():
    return json.loads(SFILE.read_text(encoding="utf-8"))


def tools():
    return w._chrome_state()["tools"]


def header(ts=None):
    return next((t for t in (ts or tools()) if t.get("name") == "tool_group:agents"), None)


# ══ 1. the group ═════════════════════════════════════════════════════════════════════════════
print("=== 1. the agent group ===")
check("the group is the six agent tools, all real TOOLS entries",
      MEMBERS == ["delegate_task", "check_agents", "stop_agent", "message_agent",
                  "apply_agent_changes", "team_notes"] and
      all(m in dict(app.TOOLS) for m in MEMBERS), MEMBERS)
check("shell tools (Background, Processes) are NOT in it",
      "run_background" not in MEMBERS and "processes" not in MEMBERS)
ts = tools()
h = header(ts)
names = [t["name"] for t in ts]
check("*** one header, folded by default: no member chip shows ***",
      h is not None and h["expanded"] is False and not (set(MEMBERS) & set(names)),
      [n for n in names if n in MEMBERS])
check("label 'Agents (6)' with its icon, fields the page needs",
      h and h["label"] == "Agents (6)" and h["icon"] == "\U0001F916" and h["builtin"] is True
      and h["group"] is True and h["mcp"] is False and h["server"] == "agents", h)
first = [n for n, _p in app.TOOLS].index(MEMBERS[0])
before = [n for n, _p in app.TOOLS[:first]]
check("*** the header sits where Subagent was (positions do not shuffle) ***",
      names[:len(before) + 1] == before + ["tool_group:agents"], names[:len(before) + 2])
check("the next chip after it is the tool that followed the group's first member",
      names[len(before) + 1] == "run_background", names[len(before) + 1])
check("the tooltip names its tools and both controls",
      "Subagent" in h["tip"] and "Team notes" in h["tip"] and "shift-click" in h["tip"], h["tip"])
w.settings["tool_permissions"] = {m: "always" for m in MEMBERS}
check("unanimous members -> the header claims that level",
      header()["state"] == "always" and header()["unanimous"] is True)
w.settings["tool_permissions"]["stop_agent"] = "off"
check("a mix -> 'mixed', not some member's level", header()["state"] == "mixed")

r = api.toggle_tool_group("agents")
ts = tools()
names = [t["name"] for t in ts]
i = names.index("tool_group:agents")
check("*** unfolding shows the six chips right after the header, in order ***",
      header(ts)["expanded"] is True and names[i + 1:i + 1 + len(MEMBERS)] == MEMBERS,
      names[i:i + 8])
check("the member chips carry their own state and the plan-aware tip",
      next(t for t in ts if t["name"] == "stop_agent")["state"] == "off" and
      all(t.get("tip") for t in ts if t["name"] in MEMBERS))
check("the unfold persisted to disk", disk().get("tool_groups_expanded") == ["agents"],
      disk().get("tool_groups_expanded"))
api.toggle_tool_group("agents")
check("folding again persists too", disk().get("tool_groups_expanded") == [],
      disk().get("tool_groups_expanded"))
api.toggle_tool_group("nonsense")
check("an unknown group changes nothing", disk().get("tool_groups_expanded") == [])

# ══ 2. bulk set / undo ═══════════════════════════════════════════════════════════════════════
print("=== 2. setting all six at once ===")
w.settings["tool_permissions"] = {"delegate_task": "always", "check_agents": "ask",
                                  "stop_agent": "off", "read_local_file": "ask"}
mix = {m: w.settings["tool_permissions"].get(m, app.DEFAULT_PERMS.get(m, "ask")) for m in MEMBERS}
api.set_tool_group_perm("agents", "off")
tp = w.settings["tool_permissions"]
check("*** every member is now off ***", all(tp.get(m) == "off" for m in MEMBERS),
      {m: tp.get(m) for m in MEMBERS})
check("nothing outside the group moved", tp.get("read_local_file") == "ask")
check("the header now says off", header()["state"] == "off")
d = disk()
check("the previous mix is saved under the group's OWN key",
      (d.get("tool_group_snapshot") or {}).get("agents") == mix and
      "agents" not in (d.get("mcp_group_snapshot") or {}) and not d.get("tools_off_snapshot"),
      d.get("tool_group_snapshot"))
api.restore_tool_group_perm("agents")
tp = w.settings["tool_permissions"]
check("*** shift-click restores each tool's own level ***",
      {m: tp.get(m) for m in MEMBERS} == mix, {m: tp.get(m) for m in MEMBERS})
check("and the snapshot is consumed", "agents" not in (disk().get("tool_group_snapshot") or {}))
w.settings["tool_permissions"] = {m: "always" for m in MEMBERS}
api.set_tool_group_perm("agents")
check("'next' steps the shared level along PERM_CYCLE (always -> ask)",
      all(w.settings["tool_permissions"][m] == "ask" for m in MEMBERS))
w.settings["tool_permissions"]["stop_agent"] = "off"
api.set_tool_group_perm("agents")
check("from a mix, 'next' goes to the first level", all(
    w.settings["tool_permissions"][m] == app.PERM_CYCLE[0] for m in MEMBERS))

# ══ 3. folding the whole strip ═══════════════════════════════════════════════════════════════
print("=== 3. folding the whole strip ===")
check("the strip starts open", w._chrome_state()["tools_collapsed"] is False)
before_list = json.dumps(tools())
before_perm = dict(w.settings["tool_permissions"])
api.toggle_tools_strip()
c = w._chrome_state()
check("*** folded: chrome says so, and it is on disk ***",
      c["tools_collapsed"] is True and disk().get("tools_strip_collapsed") is True)
check("folding changes no permission and no chip", json.dumps(c["tools"]) == before_list and
      w.settings["tool_permissions"] == before_perm)
api.toggle_tools_strip()
check("and opens again", w._chrome_state()["tools_collapsed"] is False and
      disk().get("tools_strip_collapsed") is False)

# ══ 4. folding is presentation only ══════════════════════════════════════════════════════════
print("=== 4. the model still gets the tools ===")
# The request's tools array is built inline in the turn (TOOL_SCHEMAS filtered by permission), so
# this is pinned at the source: the two fold settings are read ONLY by the web strip. If deskpilot.py
# ever reads them outside DEFAULT_SETTINGS, folding has started to change what the model gets.
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
for key in ("tool_groups_expanded", "tools_strip_collapsed"):
    hits = [ln.strip() for ln in src.splitlines() if key in ln]
    check("*** deskpilot.py never reads %s (folding cannot drop a tool from the request) ***" % key,
          len(hits) == 1 and hits[0].startswith('"%s"' % key), hits)
check("every agent tool is still in TOOL_SCHEMAS (what the request is built from)",
      all(m in app.TOOL_SCHEMAS for m in MEMBERS), [m for m in MEMBERS if m not in app.TOOL_SCHEMAS])

# ══ 5. the page ══════════════════════════════════════════════════════════════════════════════
print("=== 5. the page ===")
import _browser as B                                             # noqa: E402
w.settings["tool_groups_expanded"] = []
w.settings["tools_strip_collapsed"] = False
doc_open = B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>")
w.settings["tools_strip_collapsed"] = True
doc_shut = B.shell_doc(chrome=w._chrome_state(), transcript="<p>x</p>")
w.settings["tools_strip_collapsed"] = False
PROBE = r"""
  const s = document.querySelector('.toolstrip');
  const vis = [...s.querySelectorAll('#tools .tb-chip')].filter(c => getComputedStyle(c).display !== 'none');
  const head = document.querySelector('.tb-head');
  const title = document.getElementById('toolsFold');
  const out = {collapsed: s.classList.contains('collapsed'), visible: vis.length,
               key: getComputedStyle(document.querySelector('.tb-key')).display,
               arrow: (document.getElementById('toolsFoldArw') || {}).textContent,
               headClick: !!head.onclick, headCursor: getComputedStyle(head).cursor,
               titleCursor: getComputedStyle(title).cursor, calls: []};
  const g = document.querySelector('#tools .tb-chip.grp.builtin');
  out.grpText = g ? g.innerText.replace(/\s+/g, ' ').trim() : null;
  if (g && !out.collapsed) {
    g.querySelector('.garw').click(); out.calls.push((window.__calls || []).slice(-1)[0]);
    g.querySelector('.gnm').click(); out.calls.push((window.__calls || []).slice(-1)[0]);
    g.querySelector('.gnm').dispatchEvent(new MouseEvent('click', {shiftKey: true, bubbles: true}));
    out.calls.push((window.__calls || []).slice(-1)[0]);
    const m = document.querySelector('#tools .tb-chip.grp.mcp');
    m.querySelector('.garw').click(); out.calls.push((window.__calls || []).slice(-1)[0]);
  }
  title.click(); out.calls.push((window.__calls || []).slice(-1)[0]);
  title.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
  out.calls.push((window.__calls || []).slice(-1)[0]);
  return out;
"""
po = B.run_html(doc_open, PROBE) or {}
ps = B.run_html(doc_shut, PROBE) or {}
m = lambda c: (c or [None])[0] if isinstance(c, list) else (c.get("m") if isinstance(c, dict) else c)
check("open: chips and key show, arrow ▾", po.get("collapsed") is False and
      (po.get("visible") or 0) > 20 and po.get("key") != "none" and po.get("arrow") == "▾", po)
check("*** folded: NO chip and no key - only the heading, arrow ▸ ***",
      ps.get("collapsed") is True and ps.get("visible") == 0 and ps.get("key") == "none"
      and ps.get("arrow") == "▸", ps)
check("the Agents header renders with its label",
      (po.get("grpText") or "").startswith("\U0001F916 Agents (6)"), po.get("grpText"))
calls = [m(c) for c in (po.get("calls") or [])]
check("*** arrow -> toggle_tool_group, name -> set_tool_group_perm, shift -> restore ***",
      calls[:3] == ["toggle_tool_group", "set_tool_group_perm", "restore_tool_group_perm"], calls)
check("the MCP header still routes to its own method", calls[3:4] == ["toggle_mcp_group"], calls)
check("the heading word folds the strip, by click and by keyboard",
      calls[4:6] == ["toggle_tools_strip", "toggle_tools_strip"], calls)
check("only the WORD is a control: the legend pill is not clickable",
      po.get("headClick") is False and po.get("headCursor") != "pointer" and
      po.get("titleCursor") == "pointer", po)
check("no page errors", not (po.get("__dpErrors") or ps.get("__dpErrors")),
      (po.get("__dpErrors"), ps.get("__dpErrors")))

print("\n" + "=" * 70)
print("TOOL STRIP FOLD (H) %s  %d passed, %d failed" % ("OK" if not FAIL else "FAILED", PASS, FAIL))
sys.exit(1 if FAIL else 0)
