# -*- coding: utf-8 -*-
r"""Prove the two frozen-build fixes, without opening a window.

The bug being fixed: in a FROZEN web build web_main.main() is the entry point, and it had no
--settings-window branch, so the Settings child fell through and launched a second APP WINDOW.
Static grepping for the flag is not enough - the branch has to actually route, and route with the
paths pointed at the profile the PARENT passed (deskpilot.py's docstring is explicit that a child
which re-derives the path edits the wrong profile).

_run_settings_window_child is stubbed: the real one opens WebView2, which is the GUI-launch hazard
this project already records. What is under test is the dispatch and the path assignment, not the
window.
"""
import io
import sys
import tempfile
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import deskpilot as app
import web_main

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(extra)[:220]))
    ok += cond
    fail += (not cond)


# ── 1. the flag routes to the child, and does NOT reach the app ──────────────
seen = {}
app._run_settings_window_child = lambda d: seen.update(dir=d) or 0
real_main = app.main
app.main = lambda *a, **k: seen.update(reached_tk_main=True) or 0
webview_was = web_main.webview
try:
    tmp = Path(tempfile.mkdtemp()) / "deskpilot_settings.json"
    tmp.write_text("{}", encoding="utf-8")
    rc = web_main.main(["--settings-window", "--settings-file", str(tmp)])
    check("--settings-window returns the child's rc", rc == 0, rc)
    check("the child was invoked", "dir" in seen, seen)
    check("it did NOT fall through into the app", "reached_tk_main" not in seen, seen)
    check("the child's data dir is the PARENT's profile, not a re-derived one",
          seen.get("dir") == tmp.parent, (seen.get("dir"), tmp.parent))
    check("SETTINGS_FILE was pointed there too",
          app.SETTINGS_FILE == tmp, app.SETTINGS_FILE)
    check("CHATS_FILE derives from the same profile",
          app.CHATS_FILE == tmp.parent / "deskpilot_chats.json", app.CHATS_FILE)
    check("system_prompt_file() resolves inside that profile (it derives from DATA_DIR)",
          str(app.system_prompt_file()).startswith(str(tmp.parent)), app.system_prompt_file())

    # ── 2. no --settings-file: must fall back to the WEB profile, never the Tk one ──
    seen.clear()
    app.SETTINGS_FILE = Path("C:/sentinel/should-not-be-used.json")
    tk_profile = Path(app.resolve_data_dir())
    rc = web_main.main(["--settings-window"])
    d = seen.get("dir")
    check("without --settings-file it still routes to the child", "dir" in seen, seen)
    check("and lands on the WEB profile, not %LOCALAPPDATA%\\Deskpilot",
          d is not None and d.name.lower() == "deskpilotweb", (d, tk_profile))
finally:
    app.main = real_main
    web_main.webview = webview_was

# ── 3. _resource_dir: frozen -> _MEIPASS, source -> script folder ────────────
check("source run resolves web_ui.html next to the script",
      web_main.UI_HTML == HERE / "web_ui.html", web_main.UI_HTML)
check("that file exists (a build that ships no html exits 2)", web_main.UI_HTML.is_file())
import importlib
meip = tempfile.mkdtemp()
(Path(meip) / "web_ui.html").write_text("<html></html>", encoding="utf-8")
sys._MEIPASS = meip
try:
    importlib.reload(web_main)
    check("frozen run resolves web_ui.html at sys._MEIPASS, not __file__'s folder",
          web_main.UI_HTML == Path(meip) / "web_ui.html", web_main.UI_HTML)
    check("and the frozen path is readable", web_main.UI_HTML.is_file())
finally:
    del sys._MEIPASS
    importlib.reload(web_main)

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
