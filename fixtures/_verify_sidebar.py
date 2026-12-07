# -*- coding: utf-8 -*-
"""Sidebar ☰ toggle: state machine, on an ISOLATED copy of the web profile.

Owns STATE (app flag is the source of truth, persistence under Tk's key, restart restores).
The LAYOUT half - .sidebar.collapsed actually removing the aside from flex flow - is proven in
Chromium by _gen_sidebar_proof.py; headless checks cannot see layout, and a stub that only set a
dirty flag passed every Python-side assertion while doing nothing visible.

Recreated 2026-11-09 after a buggy cleanup script deleted the original."""
import io, sys, os, json, shutil, pathlib, tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS %s" % name)
    else:
        fail += 1; print("FAIL %s %s" % (name, extra))


src = pathlib.Path(os.environ["LOCALAPPDATA"]) / "DeskPilotWeb"
tmp = pathlib.Path(tempfile.mkdtemp(prefix="side_"))
shutil.copy2(src / "deskpilot_settings.json", tmp / "deskpilot_settings.json")

import deskpilot as A
A.SETTINGS_FILE, A.CHATS_FILE, A.DATA_DIR = tmp / "deskpilot_settings.json", tmp / "c.json", tmp
A.GEN_DIR = tmp / "generated_images"
assert str(A.SETTINGS_FILE).startswith(str(tmp)), "isolation failed - would touch the live store"

import web_main
w = web_main.WebApp()
api = web_main.Api(w)
w._win = None                      # headless: pushes skipped, _call still runs on the pump

check("starts visible", w._sidebar_visible is True, repr(getattr(w, "_sidebar_visible", None)))
check("chrome says visible", w._chrome_state()["sidebar"] is True)

# toggle through the BRIDGE - what ☰ actually calls - not by poking fields
r = api.toggle_sidebar()
check("bridge returns a JSON dict", isinstance(r, dict) and r.get("ok") is True, repr(r)[:80])
check("app flag flipped to hidden", w._sidebar_visible is False, repr(w._sidebar_visible))
check("chrome publishes false", w._chrome_state()["sidebar"] is False)
s = json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
check("persisted under Tk's key sidebar_collapsed", s.get("sidebar_collapsed") is True,
      repr(s.get("sidebar_collapsed")))

api.toggle_sidebar()
check("flag restored to visible", w._sidebar_visible is True)
s = json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
check("collapse cleared on disk", s.get("sidebar_collapsed") is False, repr(s.get("sidebar_collapsed")))

mt = (tmp / "deskpilot_settings.json").stat().st_mtime_ns
w._set_sidebar_visible(True)
check("no-op write skipped (early-out)", (tmp / "deskpilot_settings.json").stat().st_mtime_ns == mt)

# restart with the setting stored: boot must restore it WITHOUT re-saving
s = json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
s["sidebar_collapsed"] = True
json.dump(s, open(tmp / "deskpilot_settings.json", "w", encoding="utf-8"))
mt = (tmp / "deskpilot_settings.json").stat().st_mtime_ns
w2 = web_main.WebApp()
check("restart restores collapsed", w2._sidebar_visible is False, repr(w2._sidebar_visible))
check("chrome reflects restored state", w2._chrome_state()["sidebar"] is False)
check("restore did not re-save (save=False path)",
      (tmp / "deskpilot_settings.json").stat().st_mtime_ns == mt)

# toggle_sidebar must be deskpilot's, not a web reimplementation that could diverge
check("toggle_sidebar inherited from DeskpilotApp",
      type(w).__mro__[1].__dict__.get("toggle_sidebar") is A.DeskpilotApp.__dict__["toggle_sidebar"],
      "owner=%s" % next(c.__name__ for c in type(w).__mro__ if "toggle_sidebar" in c.__dict__))

# a settings-write failure must not swallow the toggle itself
real = A.save_settings
A.save_settings = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
try:
    w2.toggle_sidebar()
    flipped = w2._sidebar_visible is True
except Exception as e:
    flipped = False
    print("   raised:", type(e).__name__, e)
finally:
    A.save_settings = real
check("toggle still works when save fails", flipped)

print("\n%s  %d passed, %d failed" % ("ALL SIDEBAR CHECKS PASSED" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
