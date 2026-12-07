# -*- coding: utf-8 -*-
"""Geometry round-trip + sidebar clamp, calling the REAL functions.

Earlier revision re-implemented the arithmetic in the test, so it could pass while the app was
broken. Now it drives web_main._geometry_string and web_main._split_geometry - the same code
main() runs - and includes a negative control built from the ORIGINAL expressions to prove the
test can see the bug it claims to have fixed.

Units, settled from pywebview source rather than assumed: winforms get_size()/get_position()
return LOGICAL pixels ("Size is in physical pixels, convert to logical pixels"), and
webview.Window has no `scale` property. So the original `getattr(win, "scale", 1.0)` stored a
logical value into a field the loader divides by scale again - a double shrink per launch."""
import io, sys, os, re, json, shutil, ctypes, pathlib, tempfile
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
tmp = pathlib.Path(tempfile.mkdtemp(prefix="geom_"))
for n in ("deskpilot_settings.json", "deskpilot_chats.json"):
    shutil.copy2(live / n, tmp / n)

import deskpilot as A
A.SETTINGS_FILE, A.CHATS_FILE = tmp / "deskpilot_settings.json", tmp / "deskpilot_chats.json"
A.DATA_DIR, A.GEN_DIR = tmp, tmp / "generated_images"
import web_main

scale = ctypes.windll.user32.GetDpiForSystem() / 96.0 or 1.0
print("DPI scale: %.4f" % scale)

# ── the only remaining `win.scale` reference must be prose ──────────────────
W = open("web_main.py", encoding="utf-8").read()
code = re.sub(r'""".*?"""', "", W, flags=re.S)
code = re.sub(r"^\s*#.*$", "", code, flags=re.M)
check("no live getattr(win, 'scale') remains", 'getattr(win, "scale"' not in code)

# ── replay launches through the REAL functions ──────────────────────────────
def one_launch(stored):
    """Exactly main()'s load path + remember_geometry()'s save path."""
    width, height, left, top = web_main._split_geometry(stored)
    logical = (int(width / scale), int(height / scale), int(left / scale), int(top / scale))
    return web_main._geometry_string(logical, scale, (width, height, left, top))

stored0 = "2082x1281+37+8"
seq, cur = [stored0], stored0
for _ in range(6):
    cur = one_launch(cur)
    seq.append(cur)
print("launch sequence:", " -> ".join(dict.fromkeys(seq)))
check("size+position stable across 6 launches", all(s == stored0 for s in seq), seq[-1])

# a window the user actually resized must still be recorded, not treated as unchanged
resized = web_main._geometry_string((1500, 900, 50, 40), scale, (2082, 1281, 37, 8))
check("a real resize is still saved", resized != stored0 and resized.startswith("1656x993"),
      resized)
check("resaved resize round-trips next launch", one_launch(resized) == resized, resized)

# a constant small WM offset must not defeat the verbatim path
offset = web_main._geometry_string((1885 - 3, 1160 + 2, 34, 7), scale, (2082, 1281, 37, 8))
check("constant WM offset tolerated -> verbatim", offset == stored0, offset)

# ── negative control: the ORIGINAL expressions, to prove the test can see it ─
def old_launch(stored):
    width, height, left, top = web_main._split_geometry(stored)
    logical = (int(width / scale), int(height / scale), int(left / scale), int(top / scale))
    s = 1.0                                    # getattr(win, "scale", 1.0) - no such attr
    return "%dx%d%+d%+d" % (int(logical[0] * s), int(logical[1] * s),
                            int(logical[2] * s), int(logical[3] * s))

cur, drift = stored0, []
for _ in range(6):
    cur = old_launch(cur)
    drift.append(cur)
print("old (buggy) sequence:", stored0, "->", " -> ".join(drift[:3]), "...")
check("negative control: old code visibly shrank",
      int(drift[-1].split("x")[0]) < int(stored0.split("x")[0]) * 0.6, drift[-1])

# ── sidebar clamp must no longer clobber what the Tk build wrote ────────────
s = json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))
tk_width = int(s.get("sidebar_width") or 0)
print("live sidebar_width (written by the Tk build):", tk_width)
check("profile holds a width above the old 620 clamp", tk_width > 620, repr(tk_width))

w = web_main.WebApp()
api = web_main.Api(w)
w._win = None
check("chrome publishes it unclamped", w._chrome_state()["sidebar_width"] == tk_width,
      repr(w._chrome_state()["sidebar_width"]))
api.set_sidebar_width(tk_width)
after = json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))["sidebar_width"]
check("re-saving it keeps it (was rewritten to 620)", after == tk_width, repr(after))
api.set_sidebar_width(900)
check("900 accepted at the ceiling",
      json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))["sidebar_width"] == 900)
api.set_sidebar_width(1200)
check("1200 clamped to 900",
      json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))["sidebar_width"] == 900)
api.set_sidebar_width(40)
check("40 clamped up to 170",
      json.load(open(tmp / "deskpilot_settings.json", encoding="utf-8"))["sidebar_width"] == 170)
api.set_sidebar_width(tk_width)

for bad, want in (("", (1280, 800, 100, 100)), ("garbage", (1280, 800, 100, 100)),
                  ("1600x900", (1600, 900, 100, 100)), ("1600x900-8-8", (1600, 900, -8, -8))):
    check("_split_geometry(%r)" % bad, web_main._split_geometry(bad) == want)

check("LIVE settings untouched", (live / "deskpilot_settings.json").read_bytes() == live_before)
print("\n%s  %d passed, %d failed" % ("GEOMETRY OK" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
