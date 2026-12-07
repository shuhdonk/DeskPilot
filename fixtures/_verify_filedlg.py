# -*- coding: utf-8 -*-
"""File-dialog routing, verified end to end WITHOUT opening a real dialog.

A stub window records what the router hands pywebview, so both fixed bugs are asserted on
the actual arguments instead of inferred from source: (1) dialog_type must be pywebview's
FileDialog.OPEN/FOLDER/SAVE, not tkinter's 0/1/2; (2) file_types must be a tuple of
'Description (*.a;*.b)' strings that parse_file_type() accepts - never None.

Also drives the app's real attach_files() through the router to prove the 📎 path returns
paths and registers them, and re-checks every filter literal in deskpilot.py against
pywebview's own regex."""
import io, sys, os, re, json, shutil, pathlib, tempfile, warnings
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
warnings.simplefilter("error")                      # SyntaxWarning-as-error, as the gate does

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS %s" % name)
    else:
        fail += 1; print("FAIL %s %s" % (name, extra))


# ── module compiles clean under -W error ────────────────────────────────────
import py_compile
for f in ("web_dialogs.py", "web_main.py"):
    try:
        py_compile.compile(f, doraise=True)
        check("compiles %s" % f, True)
    except Exception as e:
        check("compiles %s" % f, False, str(e)[:200])

import webview
from webview import FileDialog as FD
from webview.window import parse_file_type
import web_dialogs as WD
R = WD.FileDialogRouter

# ── bug 1: dialog-type constants must be pywebview's ────────────────────────
check("OPEN == FileDialog.OPEN", R.OPEN == FD.OPEN, "%r vs %r" % (R.OPEN, FD.OPEN))
check("SAVE == FileDialog.SAVE", R.SAVE == FD.SAVE, "%r vs %r" % (R.SAVE, FD.SAVE))
check("FOLDER == FileDialog.FOLDER", R.FOLDER == FD.FOLDER, "%r vs %r" % (R.FOLDER, FD.FOLDER))
check("constants are not tkinter's 0/1/2", {R.OPEN, R.SAVE, R.FOLDER} != {0, 1, 2})


class StubWin:
    """Stands in for pywebview's Window; records the call and returns a canned result."""
    def __init__(self, result):
        self.result, self.calls = result, []

    def create_file_dialog(self, dialog_type, directory="", allow_multiple=False,
                           save_filename="", file_types=(), uid="stub"):
        # Reproduce pywebview's own preflight exactly: it iterates file_types unconditionally.
        for f in file_types:
            parse_file_type(f)
        self.calls.append(dict(dialog_type=dialog_type, directory=directory,
                               allow_multiple=allow_multiple, save_filename=save_filename,
                               file_types=file_types))
        return self.result


FT = [("Supported files", "*.png *.jpg *.jpeg *.pdf *.txt *.md *.json *.csv"),
      ("All files", "*.*")]

# ── bug 2: filter shape ─────────────────────────────────────────────────────
t = R._types(FT)
check("_types returns a tuple of str", isinstance(t, tuple) and all(isinstance(x, str) for x in t), repr(t)[:120])
check("_types never returns None", R._types([]) == () and R._types(None) == ())
try:
    for f in t:
        parse_file_type(f)
    check("every emitted filter parses", True, "")
except Exception as e:
    check("every emitted filter parses", False, "%s: %s | %r" % (type(e).__name__, e, t))
check("globs became semicolons", ";*.jpg" in t[0], t[0][:80])

# labels the app really uses must survive pywebview's ^[\w ]+ description regex
# Scoped to real filetypes= literals. A bare `("a", "b")` scan matched 295 unrelated tuples,
# so the old wording claimed coverage it did not have (this regressed when _recover4.py
# restored the pre-fix .bak). parse_file_type() is now applied to each emitted filter, which
# is the actual failure mode.
with open("deskpilot.py", encoding="utf-8") as fh:      # closed: warnings are errors here
    D = fh.read()
lits = []
for blk in re.findall(r"filetypes=\[(.*?)\]\)", D, re.S):
    lits += re.findall(r'\("([^"]*)",\s*"([^"]*)"\)', blk)
bad_labels = []
for lab, globs in lits:
    out = WD.FileDialogRouter._types([(lab, globs)])
    if not out:
        bad_labels.append((lab, "dropped"))
        continue
    try:
        parse_file_type(out[0])
    except Exception as e:
        bad_labels.append((lab, type(e).__name__))
check("all %d real app filetype filters parse" % len(lits), not bad_labels, str(bad_labels)[:160])

# ── the router now hands pywebview valid arguments on all four methods ───────
for meth, kwargs, want_type in (
        ("askopenfilenames", dict(filetypes=FT), FD.OPEN),
        ("askopenfilename", dict(filetypes=FT), FD.OPEN),
        ("asksaveasfilename", dict(filetypes=[("Markdown", "*.md")], defaultextension=".md"), FD.SAVE),
        ("askdirectory", {}, FD.FOLDER)):
    win = StubWin(("/tmp/x.md",) if want_type != FD.FOLDER else "/tmp/dir")
    r = R(lambda: win)
    try:
        res = getattr(r, meth)(**kwargs)
    except Exception as e:
        check("%s runs" % meth, False, "%s: %s" % (type(e).__name__, e)); continue
    c = win.calls[0]
    good = (c["dialog_type"] == want_type and isinstance(c["file_types"], tuple)
            and all(isinstance(x, str) for x in c["file_types"]))
    check("%s -> type=%r file_types ok" % (meth, c["dialog_type"]), good, repr(c)[:160])
    if meth == "askopenfilenames":
        check("  allow_multiple=True", c["allow_multiple"] is True)
    if meth == "asksaveasfilename":
        check("  defaultextension applied", str(res).endswith(".md"), repr(res))

# ── cancel and failure paths stay quiet-but-typed ───────────────────────────
win = StubWin(None)                                # user pressed Cancel
r = R(lambda: win)
check("cancel -> () for multi", r.askopenfilenames(filetypes=FT) == ())
check("cancel -> '' for save", r.asksaveasfilename(filetypes=FT) == "")
check("cancel -> '' for folder", r.askdirectory() == "")


class BoomWin:                                     # a real defect must be reported, not hidden
    def create_file_dialog(self, *a, **k):
        raise RuntimeError("simulated backend fault")

r = R(lambda: BoomWin())
err = io.StringIO()
old, sys.stderr = sys.stderr, err
try:
    got_multi = r.askopenfilenames(filetypes=FT)
    got_save = r.asksaveasfilename(filetypes=FT)
    got_dir = r.askdirectory()
finally:
    sys.stderr = old
log = err.getvalue()
check("fault still returns safe values", got_multi == () and got_save == "" and got_dir == "")
check("fault is logged, not swallowed", "simulated backend fault" in log, repr(log)[:160])

# ── the app's own attach_files() through the router (the reported button) ────
tmp = pathlib.Path(tempfile.mkdtemp(prefix="attach_"))
shutil.copy2(pathlib.Path(os.environ["LOCALAPPDATA"]) / "DeskPilotWeb" / "deskpilot_settings.json",
             tmp / "deskpilot_settings.json")
import deskpilot as A
A.SETTINGS_FILE, A.CHATS_FILE, A.DATA_DIR = tmp / "deskpilot_settings.json", tmp / "c.json", tmp
A.GEN_DIR = tmp / "generated_images"

picked = []
for ext in ("png", "txt"):
    p = tmp / ("sample.%s" % ext)
    p.write_bytes(b"x" * 32)
    picked.append(str(p))

import web_main
w = web_main.WebApp()
win = StubWin(tuple(picked))
# Same router object the app is monkeypatched with (web_main.py:118 installs
# FileDialogRouter(lambda: self._win)); swapping in a stub-window one drives the real
# attach_files() code path without showing a dialog.
A.filedialog = R(lambda: win)
# attach_files is a METHOD on DeskpilotApp, so `A.attach_files` does not exist. This line came
# back as the OLD buggy version when _recover4.py restored the file from a .bak taken before I
# fixed it - restoring from backup can resurrect bugs you already removed.
check("the handler resolves `filedialog` to our router",
      type(w).attach_files.__globals__.get("filedialog") is A.filedialog,
      repr(type(w).attach_files.__globals__.get("filedialog"))[:80])
w._attachments.clear()
try:
    w.attach_files()                               # the 📎 button's actual handler
    atts = list(w._attachments)                    # flat list of Path (deskpilot.py:18624)
    check("attach_files registered both picks", len(atts) == 2, "got %d: %r" % (len(atts), atts))
    check("stored as Path objects", all(isinstance(a, pathlib.Path) for a in atts), repr(atts)[:120])
    check("registered paths are the picked ones", sorted(str(a) for a in atts) == sorted(picked),
          repr([str(a) for a in atts])[:160])
except Exception as e:
    check("attach_files runs", False, "%s: %s" % (type(e).__name__, e))

# the chip render that follows must not raise on the web shim (it did once before)
try:
    w._render_chips()
    check("_render_chips survives the widget shim", True)
except Exception as e:
    check("_render_chips survives the widget shim", False, "%s: %s" % (type(e).__name__, e))

c = w._chrome_state()
check("chrome exposes attachments list", isinstance(c.get("attachments"), list), repr(c.get("attachments"))[:140])
names = json.dumps(c.get("attachments"), default=str)
check("picked files reach the page state", "sample.png" in names and "sample.txt" in names, names[:200])

print("\n%s  %d passed, %d failed" % ("ALL FILE-DIALOG CHECKS PASSED" if not fail else "FAILURES PRESENT", ok, fail))
sys.exit(1 if fail else 0)
