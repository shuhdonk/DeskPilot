# -*- coding: utf-8 -*-
r"""v1.2.80: four owner-requested UI changes (2026-11-12 screenshots).

1. SHELL TAB TIME. Each command card shows when it ran. Tool messages carried NO timestamp at all
   (measured: 0 of 5,248 in the live store), so the data had to be added at the append site first -
   a card that showed a time for new rows and nothing for old ones is the honest outcome, and that
   asymmetry is asserted rather than smoothed over.

2. NO COPY BUTTON on the in-flight "Running…" box. The placeholder is inserted tagged code_block so
   it inherits the drawer's mono styling, and decorate() offers copy on every code block - so the
   button appeared on a box whose whole content is one word. ⚠ The literal must match the app's
   EXACTLY, including the U+2026 ellipsis: a mangled character makes the comparison vacuous and the
   button comes back. So the test reads the string out of deskpilot.py instead of retyping it.

3. CONTEXT TAB: "All windows" label removed (the rows above are already colour-coded). ⚠ Removing
   one of two children of a justify-content:space-between flex row parks the survivor at the LEFT -
   so the CSS had to change to flex-end, and that is checked on PAINTED GEOMETRY, not just the
   computed property (the project's own lesson: a computed value can be correct while nothing paints
   the way it reads).

4. COMPOSER ICONS swapped: attach first, then edit/resend. Markup order is the visual order here
   (no CSS order/flex-direction trickery), asserted on the source and on rendered positions.
"""
import io
import json
import os
import pathlib
import re
import sys
import tempfile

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


SRC_APP = (HERE / "deskpilot.py").read_text(encoding="utf-8", errors="replace")
SRC_UI = (HERE / "web_ui.html").read_text(encoding="utf-8", errors="replace")

# ── 1. the timestamp, at the source of truth ────────────────────────────────
print("=== 1. shell_when ===")
tmp = pathlib.Path(tempfile.mkdtemp(prefix="pol_"))
REAL_LAD = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")
import web_main                                                  # noqa: E402

web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()

from datetime import datetime, timedelta                        # noqa: E402

today = datetime.now().strftime("%Y-%m-%dT09:07:00")
old = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%dT21:14:00")
check("today's stamp shows HH:MM only", app.shell_when(today) == "09:07",
      app.shell_when(today))
check("an older stamp carries the date (a bare 21:14 three days ago would mislead)",
      app.shell_when(old) == (datetime.now() - timedelta(days=3)).strftime("%b %d 21:14"),
      app.shell_when(old))
check("missing stamp -> '' (the card omits the term rather than inventing one)",
      app.shell_when(None) == "" and app.shell_when("") == "")
check("unparseable stamp -> ''", app.shell_when("not a date") == "")
check("a float epoch is not silently accepted as ISO", app.shell_when(1731000000.0) == "")

print("\n=== 2. tool messages now carry ts, and it never reaches the wire ===")
msgs = [
    {"role": "user", "content": "run it", "ts": today},
    {"role": "assistant", "content": "ok", "tool_calls": [
        {"id": "t1", "type": "function",
         "function": {"name": "run_shell",
                      "arguments": json.dumps({"command": "whoami"})}}]},
    {"role": "tool", "tool_call_id": "t1", "name": "run_shell", "content": "donk",
     "dur": 0.4, "ts": today},
    {"role": "tool", "tool_call_id": "t2", "name": "read_local_file", "content": "x"},
]
w.chats = {"order": ["p1"], "chats": {"p1": {"id": "p1", "title": "T", "messages": msgs,
                                             "project": "", "created": today}}}
rows = w._panel_shell(w.chats["chats"]["p1"])
by = {r["name"]: r for r in rows}
check("the row with a stamp carries 'when'", by["run_shell"].get("when") == "09:07",
      by["run_shell"])
check("the row without one carries '' and not a fabricated time",
      by["read_local_file"].get("when") == "", by["read_local_file"])
check("'when' is a string, never None (JS would print 'null')",
      all(isinstance(r.get("when"), str) for r in rows), [r.get("when") for r in rows])

prep = app._prepare_request_messages(json.loads(json.dumps(msgs)))
check("ts is stripped from the outgoing request (strict servers reject unknown keys)",
      all("ts" not in m for m in prep), [sorted(m) for m in prep])
check("dur is stripped too", all("dur" not in m for m in prep))
check("ts is in APP_LOCAL_MSG_KEYS", "ts" in app.APP_LOCAL_MSG_KEYS, app.APP_LOCAL_MSG_KEYS)

print("\n=== 3. the copy button: the literal must match the app's, ellipsis and all ===")
m = re.search(r'insert\("end",\s*"(Running[^"]*)\\n",\s*\[sid \+ "_body", "code_block"\]\)',
              SRC_APP)
check("found the placeholder the app inserts", bool(m), "pattern drifted")
PLACEHOLDER = m.group(1) if m else ""
check("the app's placeholder is 'Running' + U+2026, not three dots",
      PLACEHOLDER == "Running\u2026", repr(PLACEHOLDER))
check("web_ui.html compares against that EXACT string (a mangled char makes it vacuous)",
      '"%s"' % PLACEHOLDER in SRC_UI,
      "the guard would never fire and the button would be back")
loop = SRC_UI.find('querySelectorAll("pre.code_block")')
guard = SRC_UI.find('=== "%s"' % PLACEHOLDER)
check("the guard is inside decorate()'s code-block loop",
      loop != -1 and guard != -1 and 0 < guard - loop < 900, (loop, guard))

print("\n=== 4. the Context tab label is gone, and the number did not move ===")
# Comments mention the removed label to explain WHY it went, so a raw substring search would fail on
# its own documentation. Strip comments first: what matters is that no RENDERED string survives.
nc = re.sub(r"/\*[\s\S]*?\*/", "", SRC_UI)
nc = re.sub(r"(?m)^\s*//.*$", "", nc)
check("no 'All windows' text left outside comments", "All windows" not in nc,
      [l.strip()[:90] for l in nc.split("\n") if "All windows" in l][:3])
check("the lab span is gone from that row's markup",
      '<span class="lab">All windows' not in SRC_UI)
check("the total figure is still emitted", ".ctx-all" in SRC_UI and 'class="num"' in SRC_UI)
css = re.search(r"\.ctx-all\{([^}]*)\}", SRC_UI).group(1)
check("its flex rule is flex-end, not space-between (one child would park LEFT)",
      "flex-end" in css and "space-between" not in css, " ".join(css.split()))

print("\n=== 5. composer icon order ===")
ia, ie = SRC_UI.index('id="attach"'), SRC_UI.index('id="edit"')
check("attach comes before edit in MARKUP (markup order is visual order here)", ia < ie,
      (ia, ie))
check("both buttons kept their ids, titles and handlers",
      'title="Attach files"' in SRC_UI and "Edit and resend your last message" in SRC_UI
      and re.search(r'\$\("edit"\)', SRC_UI) is not None)
# Wiring is by id, so the swap must not have moved any handler with the markup.
for _id in ("attach", "edit"):
    check("the %s handler still binds by id" % _id,
          re.search(r'\$\("%s"\)\.(onclick|onchange)\s*=' % _id, SRC_UI) is not None
          or re.search(r'getElementById\("%s"\)' % _id, SRC_UI) is not None, _id)

os.environ["LOCALAPPDATA"] = REAL_LAD

# ── browser half ────────────────────────────────────────────────────────────
import _browser as B                                             # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - rendering UNVERIFIED ***")
    print("PANEL POLISH OK  %d passed, %d failed" % (ok, fail))
    sys.exit(1 if fail else 0)

from transcript_buffer import TranscriptBuffer                   # noqa: E402
from transcript_html import HtmlRenderer                         # noqa: E402


def transcript(with_result: bool) -> str:
    b = TranscriptBuffer()
    b.insert("end", "Deskpilot\n", ["asst_hdr"])
    b.insert("end", "\u25b8 Tool Output \u00b7 run_shell\n", ["s1_hdr"])
    if with_result:
        b.insert("end", "donk\n", ["s1_body", "code_block"])
    else:
        b.insert("end", PLACEHOLDER + "\n", ["s1_body", "code_block"])
    return HtmlRenderer(b.tag_map()).render(b)


BASE = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                   "selected": True}],
        "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
        "version": "test", "ctx_pct": 12, "ctx_used": 1200, "ctx_window": 10000,
        "ctx_text": "1.2k / 10k", "msgs": 4, "status": "", "speed": "", "tps": "",
        "ttft": "", "thinking": "Default", "temperature": "0.7", "studio": "off",
        "prompt_on": True, "tools": [], "tools_off": False, "attachments": [], "mcp": [],
        "search_hits": [], "search_note": "", "search_q": "", "ui_font_size": 13,
        "chat_font_size": 13, "sidebar_collapsed": False, "panel_open": True,
        "panel_width": 460, "panel_revertable": 0, "panel_files": [],
        "ctx_segments": {"total": 160700, "tools": 40000, "mcp": 600, "messages": 120100}}


def doc(tab, transcript_html_text="<p>hello</p>", **kw):
    c = dict(BASE)
    c["panel_tab"] = tab
    c.update(kw)
    # transcript is a shell_doc() parameter, NOT a chrome key: passing it through **kw would put it
    # in the stub bridge's JSON and render the default "<p>hello</p>" instead - every transcript
    # assertion below would then be checking a box that is not the one under test.
    return B.shell_doc(chrome=c, transcript=transcript_html_text)


print("\n=== browser: the Running placeholder has no copy button ===")
r = B.run_html(doc("shell", transcript_html_text=transcript(False),
                   panel_shell=[{"idx": 9, "name": "run_shell", "args": '{"command":"whoami"}',
                                 "state": "ok", "preview": "donk", "chars": 4,
                                 "rc": 0, "dur": 0.4, "when": "09:07"}]), r"""
  const out = {};
  const pre = document.querySelector('pre.code_block');
  out.placeholderRendered = !!pre && pre.textContent.trim() === "Running\u2026";
  out.copyOnPlaceholder = !!(pre && pre.querySelector('.copy'));
  const card = document.querySelector('.scard .ssub');
  out.meta = card ? card.textContent : '';
  out.ctxAllLabel = !!document.querySelector('.ctx-all .lab');
  return out;
""")
check("no JS errors", not r.get("__dpErrors"), str(r.get("__dpErrors"))[:200])
check("the placeholder really rendered (else the next check is vacuous)",
      r.get("placeholderRendered") is True, r)
check("the 'Running…' box has NO copy button", r.get("copyOnPlaceholder") is False, r)
check("the card's meta line starts with the time",
      (r.get("meta") or "").strip().startswith("09:07"), r.get("meta"))
check("and still carries duration, size and exit code",
      all(s in (r.get("meta") or "") for s in ("Ran", "out", "Exit")), r.get("meta"))

print("\n=== browser: the real result DOES get a copy button (the guard is not a ban) ===")
r2 = B.run_html(doc("shell", transcript_html_text=transcript(True), panel_shell=[]), r"""
  const pre = document.querySelector('pre.code_block');
  return {rendered: !!pre, text: pre ? pre.textContent.trim() : '',
          copy: !!(pre && pre.querySelector('.copy'))};
""")
check("the finished output rendered", r2.get("rendered") is True and "donk" in (r2.get("text") or ""), r2)
check("and it has its copy button", r2.get("copy") is True, r2)

print("\n=== browser: Context tab - no label, number still on the right ===")
r3 = B.run_html(doc("context"), r"""
  const box = document.querySelector('.ctx-all');
  if (!box) return {FATAL: 'no .ctx-all'};
  const num = box.querySelector('.num');
  const br = box.getBoundingClientRect(), nr = num.getBoundingClientRect();
  const cs = getComputedStyle(box);
  return {label: !!box.querySelector('.lab'), text: num.textContent,
          justify: cs.justifyContent,
          children: box.children.length,
          gapRight: Math.round(br.right - nr.right),
          gapLeft: Math.round(nr.left - br.left),
          painted: nr.width > 0 && nr.height > 0};
""")
check("the Context tab rendered", not r3.get("FATAL"), r3)
check("no 'All windows' label element", r3.get("label") is False, r3)
check("the total figure is still shown", (r3.get("text") or "").startswith("160.7k"), r3)
check("justify-content is flex-end", r3.get("justify") == "flex-end", r3.get("justify"))
check("the number is PAINTED at the right edge (geometry, not just the property)",
      r3.get("painted") is True and r3.get("gapRight", 999) <= 2, r3)
check("and it did not drift to the left", r3.get("gapLeft", 0) > 100, r3)

print("\n=== browser: composer icons in the new order ===")
r4 = B.run_html(doc("files"), r"""
  const a = document.getElementById('attach'), e = document.getElementById('edit');
  if (!a || !e) return {FATAL: 'a button is missing', a: !!a, e: !!e};
  const ra = a.getBoundingClientRect(), re = e.getBoundingClientRect();
  return {attachFirst: ra.left < re.left, gap: Math.round(re.left - ra.right),
          attachTitle: a.title, editTitle: e.title,
          bothVisible: ra.width > 0 && re.width > 0};
""")
check("both icon buttons exist", not r4.get("FATAL"), r4)
check("attach is now LEFT of edit/resend", r4.get("attachFirst") is True, r4)
check("they are adjacent (a real swap, not a reflow accident)",
      0 <= r4.get("gap", 999) < 24 and r4.get("bothVisible") is True, r4)
check("tooltips came with them", "Attach files" in (r4.get("attachTitle") or "")
      and "resend" in (r4.get("editTitle") or "").lower(), r4)

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
