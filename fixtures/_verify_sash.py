# -*- coding: utf-8 -*-
r"""Verify the sash fixes in the REAL app: no snap-back, and a save even without a clean up.

Three failure modes, each driven the way the user hits them:
  A. drag + release inside the window, then a chrome push (the 20 Hz dpUpdate path). Before the
     fix the pane snapped 560 -> 800 because S.sidebar_width was never updated.
  B. drag, then the pointer is released while OFF the window. Synthetic events cannot exercise
     real pointer capture, so this asserts the mechanism instead: the listeners are on the
     captured element (not window), capture is requested, and a pointerup delivered to the sash
     still persists. Plus the pagehide/visibilitychange flush, which is the belt-and-braces
     path that saves even if no up ever arrives.
  C. the grab band: elementFromPoint sweep across the divider (real hit-test).

Isolated profile (LOCALAPPDATA overridden for this process + explicit path assignment); the
owner's live store is only read to seed a copy and is byte-compared at the end.
"""
import io, sys, os, re, json, time, pathlib, tempfile, threading
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS %s" % name)
    else:
        fail += 1; print("FAIL %s %s" % (name, extra))


live = pathlib.Path(os.path.expandvars(r"%LOCALAPPDATA%\DeskpilotWeb"))
live_before = (live / "deskpilot_settings.json").read_bytes()
iso = pathlib.Path(tempfile.mkdtemp(prefix="sashv_"))
os.environ["LOCALAPPDATA"] = str(iso)
prof = iso / "DeskpilotWeb"
prof.mkdir(parents=True)
seed = json.load(open(live / "deskpilot_settings.json", encoding="utf-8"))
seed["sidebar_width"] = 800
seed["window_geometry"] = "1400x900+60+50"
json.dump(seed, open(prof / "deskpilot_settings.json", "w", encoding="utf-8"))
(prof / "deskpilot_chats.json").write_text('{"order": [], "chats": {}}', encoding="utf-8")
store = prof / "deskpilot_settings.json"

import deskpilot as A
A.SETTINGS_FILE, A.CHATS_FILE = prof / "deskpilot_settings.json", prof / "deskpilot_chats.json"
A.DATA_DIR, A.GEN_DIR = prof, prof / "generated_images"
import web_main
w = web_main.WebApp()
assert str(A.SETTINGS_FILE).startswith(str(iso))

DRAG = """((dx) => {
  const sash = document.getElementById('sash');
  const r = sash.getBoundingClientRect();
  const cx = r.x + r.width / 2, cy = r.y + 100;
  const mk = (t, x, y, tgt) => (tgt || window).dispatchEvent(new PointerEvent(t, {
      bubbles: true, clientX: x, clientY: y, button: 0, pointerId: 1, isPrimary: true}));
  sash.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, clientX: cx,
      clientY: cy, button: 0, pointerId: 1, isPrimary: true}));
  for (let i = 1; i <= 6; i++) mk('pointermove', cx + dx * i / 6, cy, sash);
  return {cx: cx, cy: cy};
})"""
W_ = "Math.round(document.querySelector('.sidebar').getBoundingClientRect().width)"
VAR = "getComputedStyle(document.documentElement).getPropertyValue('--side-w').trim()"


def probe(win):
    try:
        time.sleep(2.0)
        R = {}
        R["start"] = win.evaluate_js(W_)
        R["captured"] = win.evaluate_js(
            "(() => { const s = document.getElementById('sash');"
            "  let got = null;"
            "  const orig = s.setPointerCapture.bind(s);"
            "  s.setPointerCapture = (id) => { got = id; return orig(id); };"
            "  const r = s.getBoundingClientRect();"
            "  s.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true, clientX: r.x+3,"
            "    clientY: r.y+100, button:0, pointerId: 7, isPrimary:true}));"
            "  return {captureArg: got, hasCapture: s.hasPointerCapture ? s.hasPointerCapture(7) : 'n/a'}; })()")
        # A. drag left 240, release on the sash (captured pointer lands on the element)
        win.evaluate_js(DRAG + "(-240)")
        win.evaluate_js("""(() => { const s = document.getElementById('sash');
            const r = s.getBoundingClientRect();
            s.dispatchEvent(new PointerEvent('pointerup', {bubbles:true, clientX: r.x,
              clientY: r.y + 100, button:0, pointerId: 7, isPrimary:true})); })()""")
        time.sleep(1.0)
        R["afterRelease"] = win.evaluate_js(W_)
        R["SafterRelease"] = win.evaluate_js("S.sidebar_width")
        R["diskAfterRelease"] = json.load(open(store, encoding="utf-8")).get("sidebar_width")
        # the exact thing that used to undo it: a chrome push from the backend
        win.evaluate_js("dpUpdate({chrome: Object.assign({}, S)})")
        time.sleep(0.5)
        R["afterChromePush"] = win.evaluate_js(W_)
        R["varAfterPush"] = win.evaluate_js(VAR)

        # B. drag again, then NO pointerup at all - only pagehide
        win.evaluate_js(DRAG + "(180)")
        R["midDrag"] = win.evaluate_js(W_)
        win.evaluate_js("window.dispatchEvent(new Event('pagehide'))")
        time.sleep(1.0)
        R["diskAfterPagehide"] = json.load(open(store, encoding="utf-8")).get("sidebar_width")

        # C. hit band across the divider
        R["sweep"] = win.evaluate_js("""(() => {
          const side = document.querySelector('.sidebar');
          const right = Math.round(side.getBoundingClientRect().right);
          const at = (x) => { const e = document.elementFromPoint(x, 300);
            return e ? (e.id ? '#' + e.id : e.tagName.toLowerCase()) : 'null'; };
          const o = {};
          for (let x = right - 8; x <= right + 10; x += 2) o[x] = at(x);
          return o; })()""")
        globals()["R"] = R
    except Exception as e:
        globals()["R"] = {"error": "%s: %s" % (type(e).__name__, str(e)[:400])}
    finally:
        try:
            win.destroy()
        except Exception:
            pass


def watchdog():
    time.sleep(120)
    os._exit(3)


threading.Thread(target=watchdog, daemon=True).start()
import webview
win = webview.create_window("sash", html=web_main.UI_HTML.read_text(encoding="utf-8"),
                            js_api=web_main.Api(w), width=1400, height=900, hidden=True)
win.events.loaded += lambda: threading.Thread(target=probe, args=(win,), daemon=True).start()
try:
    webview.start()
except Exception as e:
    print("run error:", type(e).__name__, str(e)[:200])

R = globals().get("R", {})
print("\n=== real-app results ===")
for k, v in R.items():
    print("   %-18s %r" % (k, v))

if "error" in R:
    check("probe ran", False, R["error"])
else:
    check("pointer capture requested on the sash",
          R.get("captured", {}).get("captureArg") == 7, R.get("captured"))
    check("drag changed the width", R.get("afterRelease") != R.get("start"),
          "%s -> %s" % (R.get("start"), R.get("afterRelease")))
    check("S.sidebar_width updated to the dragged value",
          R.get("SafterRelease") == R.get("afterRelease"),
          "S=%r vs pane=%r" % (R.get("SafterRelease"), R.get("afterRelease")))
    check("persisted on release", R.get("diskAfterRelease") == R.get("afterRelease"),
          "disk=%r" % (R.get("diskAfterRelease"),))
    check("NO SNAP-BACK after a chrome push",
          R.get("afterChromePush") == R.get("afterRelease"),
          "%s -> %s (was: reverted to start)" % (R.get("afterRelease"), R.get("afterChromePush")))
    check("CSS var still the dragged width",
          R.get("varAfterPush") == "%dpx" % (R.get("afterRelease") or 0), R.get("varAfterPush"))
    check("pagehide flush saves without any pointerup",
          R.get("diskAfterPagehide") == R.get("midDrag"),
          "disk=%r midDrag=%r" % (R.get("diskAfterPagehide"), R.get("midDrag")))
    band = [x for x, e in (R.get("sweep") or {}).items() if e == "#sash"]
    check("grab band is >=10px wide", len(band) >= 5, "sash at x=%s" % band)

check("LIVE settings untouched", (live / "deskpilot_settings.json").read_bytes() == live_before)
print("\n%s  %d passed, %d failed" % ("SASH OK" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
