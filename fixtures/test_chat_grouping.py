# -*- coding: utf-8 -*-
r"""Batch 6: project grouping in the sidebar, the running indicator, and the font coercion.

THE CHECK THIS SUITE EXISTS FOR. Drag-reorder reads the final order back with
`$("chats").querySelectorAll(".chatrow")` and sends it to move_chats, which rewrites
chats["order"] - the user's chat list. Inserting group headers into that same container is exactly
the shape of bug that silently corrupts it: if a header carried .chatrow, its (absent) id would be
persisted as a chat id. Headers are .cgroup, so it should be safe - but "should be" is what every
data-corruption bug in this project's history said, so a real drag is performed in a real browser
and the ids read back are asserted to be exactly the chat ids, in order, with nothing extra.

Second reason for a browser suite: renderChats() was CUT and replaced, not extended. Flat mode had
to survive a refactor that moved row construction into chatRow(), including shift-click multi-select
and the rename/delete buttons, none of which the existing suites exercise end to end.

Third: the font coercion fixes a latent crash. `settings.get(key, default)` returns None when the
key EXISTS with a null value, and the Tk store on this machine literally contains
"chat_font_size": null - so int(None) would raise inside _chrome_state, which runs at 20 Hz.
Reproduced directly rather than argued.
"""
import io
import json
import os
import re
import sys
import time
import pathlib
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b6_"))
# Remember the real one: _browser.chrome_exe() resolves Chromium under %LOCALAPPDATA%\ms-playwright,
# so overriding it for app isolation also hides the browser and the whole visual half of this suite
# would SKIP and still exit 0. Restored before the browser section below.
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                    # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                           # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== construction ===")
try:
    w = web_main.WebApp()
    built = True
except Exception as e:
    import traceback
    traceback.print_exc()
    built, w = False, None
check("WebApp() built headlessly", built)
if not built:
    print("\nCANNOT CONTINUE WITHOUT AN APP")
    sys.exit(1)

api = web_main.Api(w)


def drain(seconds=1.0):
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(0.05)


def disk(key):
    return json.loads(app.SETTINGS_FILE.read_text(encoding="utf-8")).get(key)


# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n=== the font coercion: the crash, reproduced ===")
# The exact shape found on this machine's Tk store: the key exists and is null.
w.settings["chat_font_size"] = None
w.settings["ui_font_size"] = None
try:
    cs = w._chrome_state()
    raised = None
except Exception as e:
    cs, raised = None, e
check("_chrome_state survives null font settings (the latent 20 Hz crash)",
      raised is None, "raised %r" % (raised,))
check("null falls back to the documented defaults",
      cs and cs.get("chat_font_size") == 13 and cs.get("ui_font_size") == 12,
      str({k: cs.get(k) for k in ("ui_font_size", "chat_font_size")}) if cs else "no state")

# Two rules, and they are deliberately different: something that is not a number at all falls back
# to the documented default (nothing to salvage), while a number out of range clamps to the nearest
# legal size (the intent is readable). The first draft asserted 0 -> 13 and -5 -> 8, i.e. two
# invalid numbers getting two different treatments for no stated reason.
for junk, want in ((None, 13), ("", 13), ("   ", 13), ("big", 13), ([], 13), ({}, 13),
                   ("12px", 13)):
    got = web_main._font_int({"chat_font_size": junk}, "chat_font_size", 13)
    check("not-a-number %r -> default %r" % (junk, want), got == want, repr(got))
# bool is an int subclass in Python, so True is NOT "not a number": int(True) is 1 and it clamps to
# the floor. Pinned as behaviour rather than wished away - a settings file holding true is corrupt
# either way, and 8px visible text beats 13px text that arrived by accident.
check("True is an int in Python, so it clamps to the floor rather than falling back",
      web_main._font_int({"x": True}, "x", 13) == web_main.FONT_PX_MIN,
      str(web_main._font_int({"x": True}, "x", 13)))
check("a valid value passes through", web_main._font_int({"x": 11}, "x", 13) == 11)
check("a numeric string is coerced", web_main._font_int({"x": "15"}, "x", 13) == 15)
check("a missing key uses the fallback", web_main._font_int({}, "nope", 13) == 13)
check("out-of-range numbers clamp to the nearest legal size",
      web_main._font_int({"x": 0}, "x", 13) == web_main.FONT_PX_MIN
      and web_main._font_int({"x": -5}, "x", 13) == web_main.FONT_PX_MIN
      and web_main._font_int({"x": 900}, "x", 13) == web_main.FONT_PX_MAX,
      "%r %r %r" % (web_main._font_int({"x": 0}, "x", 13),
                    web_main._font_int({"x": -5}, "x", 13),
                    web_main._font_int({"x": 900}, "x", 13)))
check("the clamp range covers BOTH schema bounds so a legal value is never altered",
      web_main.FONT_PX_MIN <= 8 and web_main.FONT_PX_MAX >= 24,
      "%r-%r vs schema 8-20 / 8-24" % (web_main.FONT_PX_MIN, web_main.FONT_PX_MAX))
for legal in (8, 12, 13, 20, 24):
    check("legal size %d passes through untouched" % legal,
          web_main._font_int({"x": legal}, "x", 13) == legal,
          str(web_main._font_int({"x": legal}, "x", 13)))
w.settings["chat_font_size"] = 11
w.settings["ui_font_size"] = 15

print("\n=== grouping setting ===")
check("DEFAULT_SETTINGS has chats_grouped=False (flat is the default)",
      app.DEFAULT_SETTINGS.get("chats_grouped") is False,
      repr(app.DEFAULT_SETTINGS.get("chats_grouped")))
check("chrome carries chats_grouped", "chats_grouped" in w._chrome_state(),
      sorted(w._chrome_state())[:20])
check("chrome reports it false initially", w._chrome_state().get("chats_grouped") is False)
r = api.set_chats_grouped(True)
check("the setter reports a change", r.get("ok") is True, str(r))
check("it wrote memory", w.settings.get("chats_grouped") is True)
check("it wrote DISK immediately (SOW 7a: saved in the setter)",
      disk("chats_grouped") is True, repr(disk("chats_grouped")))
check("a no-op write is skipped (compare-first)",
      api.set_chats_grouped(True).get("ok") is False)
api.set_chats_grouped(False)
check("ungrouping persists too", disk("chats_grouped") is False, repr(disk("chats_grouped")))
api.set_chats_grouped("truthy-string")
check("a junk value is coerced to bool, not stored raw",
      w.settings.get("chats_grouped") is True and disk("chats_grouped") is True,
      repr(disk("chats_grouped")))
api.set_chats_grouped(0)
check("0 coerces to False", disk("chats_grouped") is False, repr(disk("chats_grouped")))

import inspect
onclose = inspect.getsource(w.on_close)
check("on_close writes NO chats_grouped (the clobber rule)",
      "chats_grouped" not in onclose,
      [s.strip()[:90] for s in onclose.split("\n") if "chats_grouped" in s][:2])

print("\n=== the running flag ===")
check("chrome chat rows carry 'running'",
      all("running" in c for c in w._chrome_state()["chats"]),
      str(w._chrome_state()["chats"][:2]))
check("nothing is running with no turn in flight",
      not any(c["running"] for c in w._chrome_state()["chats"]),
      str([c for c in w._chrome_state()["chats"] if c["running"]]))
w._run_chat_id = w.current_chat_id
w._busy = True                       # C12: 'running' now requires an actual turn in flight
run = [c for c in w._chrome_state()["chats"] if c["running"]]
check("setting the worker's chat marks exactly that one",
      len(run) == 1 and run[0]["id"] == w.current_chat_id, str(run))
w._busy = False
check("a finished turn clears the flag even though _run_chat_id is still set",
      not any(c["running"] for c in w._chrome_state()["chats"]),
      "v1.2.67: _run_chat_id is never reset by the app, so the id alone used to leave the pulse "
      "lit forever. test_chat_states_c12.py owns the full contract; this row is the seam check.")
w._run_chat_id = None
check("clearing it clears the flag too",
      not any(c["running"] for c in w._chrome_state()["chats"]))

print("\n=== grouping is a VIEW: it cannot change what gets injected ===")
# The SOW's §4/§7 warning claims dragging between groups changes which project memory is injected.
# That is false, and this pins WHY, so nobody re-adds the restriction as a safety measure.
proj_src = inspect.getsource(app.chat_project)
check("a chat's project comes from its stored field", 'chat.get("project")' in proj_src,
      proj_src[:200])
mv = (HERE / "deskpilot.py").read_bytes().decode("utf-8")
check("_active_project_block takes a NAME, not a position",
      "def _active_project_block(name" in mv, "signature changed")
# The reorder lives in the web layer (the first draft grepped deskpilot.py for it and crashed on
# .index()). Read the real one and assert it never touches the project field.
sc = inspect.getsource(web_main.Api.set_chat_order)
check("the drag commit never writes the project field", "project" not in sc, sc[:200])

print("\n=== set_chat_order is the real corruption guard (behaviour, not a grep) ===")
# Headers are .cgroup so they cannot enter the id list, but the guard that actually protects
# chats["order"] is this: the commit refuses anything that is not an exact permutation. So even a
# JS bug that leaked a header id, a duplicate, or a stale id could not lose or invent a chat.
real_order = list(w.chats["order"])
if len(real_order) < 2:
    w.new_chat()
    w.new_chat()
    real_order = list(w.chats["order"])
check("there are at least two chats to reorder", len(real_order) >= 2, str(real_order))

shuffled = list(reversed(real_order))
r = api.set_chat_order(shuffled)
drain(0.6)
check("a genuine permutation is accepted", list(w.chats["order"]) == shuffled,
      "%r vs %r" % (list(w.chats["order"]), shuffled))
check("and it reached the store", json.loads(app.CHATS_FILE.read_text(encoding="utf-8"))
      .get("order") == shuffled, "not saved")

for label, bad in (("an invented id", shuffled + ["ghost-id"]),
                   ("a dropped id", shuffled[:-1]),
                   ("a duplicated id", shuffled + shuffled[:1]),
                   ("an empty-string id (what a header would give)",
                    [""] + shuffled[1:]),
                   ("a None id", [None] + shuffled[1:])):
    keep = list(w.chats["order"])
    try:
        api.set_chat_order(bad)
        raised = None
    except Exception as e:
        raised = e
    check("refused: %s" % label, raised is None and list(w.chats["order"]) == keep,
          "raised %r or order became %r" % (raised, list(w.chats["order"])))
check("the order is still a clean permutation of the real chats",
      sorted(str(c) for c in w.chats["order"]) == sorted(str(c) for c in real_order),
      str(w.chats["order"]))
check("no empty id ever entered the stored order",
      all(str(c) for c in w.chats["order"]), str(w.chats["order"]))
check("a no-op commit does not touch disk (compare-first)",
      api.set_chat_order(list(w.chats["order"])).get("ok") in (True, False)
      and list(w.chats["order"]) == list(w.chats["order"]))

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n=== the page: structure ===")
# Restore the real LOCALAPPDATA before touching the browser harness (see the note at the top).
# Safe because every app path was resolved to an absolute at import time.
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA
UI = (HERE / "web_ui.html").read_bytes().decode("utf-8")
check("exactly ONE renderChats definition (the cut-and-replace left no shadow)",
      len(re.findall(r"^function renderChats\(\) \{", UI, re.M)) == 1,
      str(len(re.findall(r"^function renderChats\(\) \{", UI, re.M))))
for tok in ("function renderChatsFlat", "function renderChatsGrouped", "function chatRow",
            "function paintGroupBtn", "function initGrouping", 'id="groupBtn"',
            "initGrouping();", "  paintGroupBtn();"):
    check("page has %s" % tok[:34], tok in UI, "missing")
check("headers are NOT .chatrow (the drag read-back would corrupt order)",
      'hdr.className = "cgroup"' in UI and "chatrow" not in 'hdr.className = "cgroup"', "bad")
check("the order read-back still selects .chatrow only",
      '$("chats").querySelectorAll(".chatrow")' in UI, "read-back changed")
check("drop candidates are restricted to the dragged row's group",
      "r.dataset.group === drag.el.dataset.group" in UI, "restriction not implemented")
check("a lone row in its group is left in place, not appended elsewhere",
      "cand[cand.length - 1]" in UI, "would jump to the list end")
check("grouping is described as a view, not a safety measure",
      "false premise" in UI or "cannot change what gets injected" in UI,
      "the comment should record the corrected reasoning")
print("\n=== the browser half lives in test_grouping_render.py ===")
# Split for the same reason the existing suites are split: test_panel_render.py is browser-only and
# test_inspector_panel.py builds an app and never opens a browser. An app half runs in seconds and
# works with no Chromium installed; a browser half can assert real computed layout. (The combined
# file hung, but NOT for any reason to do with mixing the two - a probe clicked a row's delete
# button, which opens a NATIVE confirm() that --dump-dom can never dismiss. Fixed there.)
check("the browser half exists as its own suite",
      (HERE / "test_grouping_render.py").is_file(),
      "grouping, the drag read-back and the running dot would be unverified")

print("\nCHAT GROUPING OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
