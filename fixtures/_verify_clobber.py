# -*- coding: utf-8 -*-
r"""The clobber test, headless (no window, no webview).

Two failure modes were found in DeskpilotApp.on_close(), which the web build inherits:

    self.settings["sidebar_width"] = int(self.sidebar.winfo_width())

  (1) FrameShim.winfo_width() returned a hardcoded 800, so every close wrote 800 over whatever
      the user dragged to.
  (2) Even reading opts["width"], a fresh WebApp never configured the shim - Tk does that in
      _init_ui, which the web build replaces - so a stored 540 was still clobbered to the
      fallback on the first close, dragged or not.

This drives the REAL path: construct WebApp against an isolated profile with a stored width,
call the inherited on_close(), read the store. Then the same via Api.set_sidebar_width (a drag).
"""
import io, sys, os, json, pathlib, tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS %s" % name)
    else:
        fail += 1; print("FAIL %s %s" % (name, extra))


def fresh_app(stored_width):
    iso = pathlib.Path(tempfile.mkdtemp(prefix="clobber_"))
    prof = iso / "DeskpilotWeb"
    prof.mkdir(parents=True)
    (prof / "deskpilot_settings.json").write_text(json.dumps({
        "sidebar_width": stored_width,
        "window_geometry": "1400x900+60+50",
        "composer_height": 0,
    }), encoding="utf-8")
    (prof / "deskpilot_chats.json").write_text('{"order": [], "chats": {}}', encoding="utf-8")
    import deskpilot as A
    A.SETTINGS_FILE = prof / "deskpilot_settings.json"
    A.CHATS_FILE = prof / "deskpilot_chats.json"
    A.DATA_DIR, A.GEN_DIR = prof, prof / "generated_images"
    import web_main
    w = web_main.WebApp()
    return w, prof, web_main


def store(prof):
    return json.loads((prof / "deskpilot_settings.json").read_text(encoding="utf-8"))


print("=== A. boot with a stored width, then close (no drag at all) ===")
w, prof, web_main = fresh_app(540)
check("shim reports the stored width, not a fallback",
      w.sidebar.winfo_width() == 540, "winfo_width()=%r" % w.sidebar.winfo_width())
w.on_close()
d = store(prof)
check("close PRESERVED the stored 540", d.get("sidebar_width") == 540,
      "store says %r" % d.get("sidebar_width"))

print("\n=== B. a real drag through Api.set_sidebar_width, then close ===")
w2, prof2, web_main = fresh_app(800)
api = web_main.Api(w2)
r = api.set_sidebar_width(612)
check("set_sidebar_width accepted the drag", r.get("ok") is True, repr(r))
check("store updated immediately by the drag", store(prof2).get("sidebar_width") == 612,
      repr(store(prof2).get("sidebar_width")))
check("shim kept in step with the drag", w2.sidebar.winfo_width() == 612,
      "winfo_width()=%r" % w2.sidebar.winfo_width())
w2.on_close()
check("close PRESERVED the dragged 612 (the reported bug)",
      store(prof2).get("sidebar_width") == 612,
      "store says %r" % store(prof2).get("sidebar_width"))

print("\n=== C. clamping at the bridge (it is a trust boundary) ===")
w3, prof3, web_main = fresh_app(300)
api3 = web_main.Api(w3)
# Real documented bounds: max(170, min(900, w)). 170 is Tk's pane minsize; the 900 ceiling is
# deliberately ABOVE what the Tk build writes uncapped, so a tighter web clamp would silently
# shrink the user's pane. Assert those numbers, not invented ones.
for raw, want in ((-50, 170), (0, 170), (99999, 900), ("420", 420)):
    res = api3.set_sidebar_width(raw)
    got = store(prof3).get("sidebar_width")
    check("set_sidebar_width(%r) clamps to %r" % (raw, want), got == want,
          "%r -> %r store=%r" % (raw, res, got))

before_junk = store(prof3).get("sidebar_width")
res = api3.set_sidebar_width("junk")
got = store(prof3).get("sidebar_width")
check("non-numeric rejected, store left at its PRIOR value", res.get("ok") is False and got == before_junk,
      "before=%r -> %r store=%r" % (before_junk, res, got))

print("\n=== D. composer_height round trip ===")
w4, prof4, web_main = fresh_app(300)
api4 = web_main.Api(w4)
check("chrome publishes composer_height", api4.state().get("composer_height") == 0,
      repr(api4.state().get("composer_height")))
api4.set_composer_height(300)
check("set_composer_height persisted", store(prof4).get("composer_height") == 300,
      repr(store(prof4).get("composer_height")))
check("chrome reflects it after the save", api4.state().get("composer_height") == 300,
      repr(api4.state().get("composer_height")))
api4.set_composer_height(99999)
check("oversized composer height clamped to 600",
      store(prof4).get("composer_height") == 600, repr(store(prof4).get("composer_height")))
api4.set_composer_height(0)
check("0 means autosize and is stored as 0", store(prof4).get("composer_height") == 0,
      repr(store(prof4).get("composer_height")))
w4.on_close()
check("close did not clobber composer_height", store(prof4).get("composer_height") == 0,
      repr(store(prof4).get("composer_height")))

print("\n%s  %d passed, %d failed" % ("CLOBBER FIXED" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
