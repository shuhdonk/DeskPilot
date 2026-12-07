# -*- coding: utf-8 -*-
r"""RELAUNCH test for the sidebar width: drag in one process, confirm a SECOND process boots at
the dragged width.

_verify_sash.py proves the WRITE lands in the store. It says nothing about what a fresh launch
DOES with the stored value - which is the half the user actually experiences ("close app,
relaunch, back to defaults"). That gap is why this file exists.

  process 1 (_restart_child.py drag): open hidden, drag the sash, read the store, close.
  process 2 (_restart_child.py boot):  fresh interpreter, fresh WebApp, SAME profile; read the
             width BOOT applied.

Isolated profile: LOCALAPPDATA is overridden in the child env AND the child assigns
A.SETTINGS_FILE explicitly (DESKPILOT_DATA_DIR is not honored by deskpilot.py). The live store
is only read to seed the copy and is byte-compared at the end.

Before launching anything, the child's injected JS is syntax-checked with node - a broken
evaluate_js string used to be able to fail silently and leave every number looking plausible.
"""
import io, sys, os, json, time, pathlib, tempfile, subprocess
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS %s" % name)
    else:
        fail += 1; print("FAIL %s %s" % (name, extra))


def gate(name, cond, extra=""):
    """A precondition failure aborts: continuing would produce green checks over nothing."""
    check(name, cond, extra)
    if not cond:
        print("\nABORT - precondition failed, results below would be meaningless")
        sys.exit(2)


live = pathlib.Path(os.path.expandvars(r"%LOCALAPPDATA%\DeskpilotWeb"))
gate("live web profile readable", (live / "deskpilot_settings.json").exists())
live_before = (live / "deskpilot_settings.json").read_bytes()

iso = pathlib.Path(tempfile.mkdtemp(prefix="restart_"))
prof = iso / "DeskpilotWeb"
prof.mkdir(parents=True)
seed = json.loads((live / "deskpilot_settings.json").read_text(encoding="utf-8"))
seed["sidebar_width"] = 800          # the stale value currently on the owner's disk
# Pin the sidebar VISIBLE: the width write on close is guarded by _sidebar_visible, so a profile
# seeded from a collapsed live profile never exercises it and the clobber check passes vacuously.
seed["sidebar_collapsed"] = False
seed["window_geometry"] = "1400x900+60+50"
seed["panel_open"] = False             # starts closed; the child opens it by clicking
seed["panel_width"] = 380              # the default, so a dragged value is distinguishable
seed["panel_tab"] = "files"
(prof / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
(prof / "deskpilot_chats.json").write_text('{"order": [], "chats": {}}', encoding="utf-8")
store = prof / "deskpilot_settings.json"

# ── syntax-check the JS the child injects ────────────────────────────────────
sys.path.insert(0, str(HERE))
import _restart_child as C
js_probe = iso / "_drag.js"
js_probe.write_text("const f = " + C.DRAG + ";\nf(0);\n", encoding="utf-8")
r = subprocess.run(["node", "--check", str(js_probe)], capture_output=True, text=True)
gate("child's DRAG JS parses (node --check)", r.returncode == 0,
     (r.stderr or "")[:400])
for _nm in ("PANEL_OPEN", "PANEL_DRAG", "PANEL_TAB"):
    js_probe.write_text("const f = " + getattr(C, _nm) + ";\nf(0);\n", encoding="utf-8")
    r = subprocess.run(["node", "--check", str(js_probe)], capture_output=True, text=True)
    gate("child's %s JS parses (node --check)" % _nm, r.returncode == 0,
         (r.stderr or "")[:400])

child = HERE / "_restart_child.py"
gate("child script exists", child.exists())

env = dict(os.environ)
env["LOCALAPPDATA"] = str(iso)
env["PYTHONIOENCODING"] = "utf-8"


def run(mode):
    p = subprocess.run([sys.executable, str(child), str(prof), mode], cwd=str(HERE),
                       env=env, capture_output=True, text=True, timeout=300)
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    line = [l for l in out.splitlines() if l.startswith("RESULT ")]
    return (json.loads(line[-1][7:]) if line else {"no_result": out[-1500:]}), p.returncode


print("=== process 1: open, drag, close ===")
R1, rc1 = run("drag")
print("   ", json.dumps(R1))
print("    rc:", rc1)
gate("process 1 reported no error", "error" not in R1 and "no_result" not in R1, R1)

disk_now = json.loads(store.read_text(encoding="utf-8")).get("sidebar_width")
print("\n    store after process 1:", disk_now)

print("\n=== process 2: fresh launch, same profile ===")
R2, rc2 = run("boot")
print("   ", json.dumps(R2))
print("    rc:", rc2)
gate("process 2 reported no error", "error" not in R2 and "no_result" not in R2, R2)

dragged = R1.get("draggedWidth")
gate("drag actually changed the width", bool(dragged) and dragged != R1.get("bootWidth"),
     "%s -> %s" % (R1.get("bootWidth"), dragged))
check("store holds the dragged width", disk_now == dragged,
      "disk=%r dragged=%r" % (disk_now, dragged))
check("process 2 BOOTS at the dragged width (the user-visible half)",
      R2.get("bootWidth") == dragged,
      "booted %r vs dragged %r; store at boot %r" % (R2.get("bootWidth"), dragged,
                                                     R2.get("diskAtBoot")))
check("process 2 CSS var matches", R2.get("bootVar") == "%spx" % (dragged or "?"),
      repr(R2.get("bootVar")))
check("process 2 S.sidebar_width matches", R2.get("bootS") == dragged, repr(R2.get("bootS")))
check("process 2 did not fall back to the 246 default", R2.get("bootWidth") != 246,
      repr(R2.get("bootWidth")))

print("\n=== the panel survives the same close path (SOW 7a) ===")
_pd = R1.get("panelDraggedWidth")
gate("the child opened the panel", R1.get("panelOpened") is True, str(R1)[:220])
check("the open was on disk BEFORE close", R1.get("diskPanelOpenAfterClick") is True,
      "the setter must save immediately, not at close: %r"
      % R1.get("diskPanelOpenAfterClick"))
check("the panel sash drag changed its width", bool(_pd) and _pd != 380,
      "booted %r dragged %r" % (R1.get("panelBootWidth"), _pd))
check("the dragged width was on disk BEFORE close",
      R1.get("diskPanelWidthAfterDrag") == _pd,
      "disk=%r dragged=%r" % (R1.get("diskPanelWidthAfterDrag"), _pd))
check("the tab choice was on disk BEFORE close",
      R1.get("diskPanelTabAfterClick") == "diff", repr(R1.get("diskPanelTabAfterClick")))
_after_close = json.loads(store.read_text(encoding="utf-8"))
check("on_close() did NOT clobber panel_open on disk",
      _after_close.get("panel_open") is True,
      "the close handler overwrote it - the sidebar bug, back again")
check("on_close() did NOT clobber panel_width on disk",
      _after_close.get("panel_width") == _pd,
      "disk=%r dragged=%r" % (_after_close.get("panel_width"), _pd))
check("on_close() did NOT clobber panel_tab on disk",
      _after_close.get("panel_tab") == "diff", repr(_after_close.get("panel_tab")))
check("process 2 BOOTS with the panel open", R2.get("panelOpenAtBoot") is True,
      repr(R2.get("panelOpenAtBoot")))
check("process 2 BOOTS at the dragged width", R2.get("panelBootWidth") == _pd,
      "booted %r vs dragged %r; disk at boot %r"
      % (R2.get("panelBootWidth"), _pd, R2.get("diskPanelWidthAtBoot")))
check("process 2 CSS var matches", R2.get("panelBootVar") == "%spx" % (_pd or "?"),
      repr(R2.get("panelBootVar")))
check("process 2 reopens on the persisted tab", R2.get("panelBootTab") == "diff",
      "booted tab=%r disk=%r" % (R2.get("panelBootTab"), R2.get("diskPanelTabAtBoot")))
check("process 2 did not fall back to the 380 default", R2.get("panelBootWidth") != 380,
      repr(R2.get("panelBootWidth")))
check("LIVE settings untouched",
      (live / "deskpilot_settings.json").read_bytes() == live_before)
print("\n%s  %d passed, %d failed" % ("RESTART OK" if not fail else "FAILURES", ok, fail))
sys.exit(1 if fail else 0)
