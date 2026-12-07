"""v1.2.149: the side panel's tabs (owner: tidier and easier to read).

1. Activity says what each step did in plain words. `python` is not taken by Windows' Store shortcut.
2. Files: each file once, under its folder, its changes below it, and a search box that keeps focus.
3. Activity: "N failed" shows only those. 4. The tab bar is one row at every width.
"""
import io
import json
import os
import pathlib
import sys
import tempfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, "" if cond else str(extra)[:600]))


REAL = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="tabs_")
import deskpilot as app                                          # noqa: E402
os.environ["LOCALAPPDATA"] = REAL
import _browser as B                                             # noqa: E402

print("=== 1. plain words ===")
T = lambda n, **a: app.tool_plain_title(n, json.dumps(a))        # noqa: E731
got = [T("read_local_file", path="C:\\x\\web_ui.html"), T("run_shell", command="dir"),
       T("run_shell", command="cd a && py -3 test_x.py"), T("search_files", pattern="foo"),
       T("edit_local_file", path="a/b.py", dry_run=True), T("mcp_thing", city="Boston")]
check("*** titles ***", got == [
    ("Read web_ui.html", ""), ("Ran a command", "dir"), ("Ran tests", "cd a && py -3 test_x.py"),
    ("Searched files for \u201cfoo\u201d", ""), ("Tried out an edit to b.py", ""),
    ("Used mcp_thing", '{"city": "Boston"}')], got)
bad = []
for n in list(app.TOOL_SCHEMAS) + ["", "x"]:
    for raw in ("", "{}", "[1]", "not json", '{"path": null, "tasks": null}'):
        t, d = app.tool_plain_title(n, raw)
        if not t or "%" in t or t.endswith((" ", "\u201c", " for")):
            bad.append((n, raw, t))
check("every tool has a sound title, whatever its arguments", not bad, bad)
check("every built-in tool has its own words", not set(app.TOOL_SCHEMAS) - set(app.TOOL_TITLES),
      set(app.TOOL_SCHEMAS) - set(app.TOOL_TITLES))
if os.name == "nt":
    import subprocess
    keep = os.environ["PATH"]
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="tabs_py_"))
    (tmp / "python.exe").write_bytes(b"")
    STORE = r"C:\u\Microsoft\WindowsApps"

    def path_for(p):
        os.environ["PATH"] = p
        try:
            return app._child_env()
        finally:
            os.environ["PATH"] = keep

    def P(env):
        return next(v for k, v in env.items() if k.upper() == "PATH")
    got = P(path_for(";".join((STORE, str(tmp), r"C:\b"))))
    check("*** a real Python on the PATH comes before the Store shortcut, nothing added ***",
          got == ";".join((str(tmp), r"C:\b", STORE)), got)
    real = app._installed_python_dirs
    app._installed_python_dirs = lambda: [r"C:\Py", r"C:\Py\Scripts"]
    got = P(path_for(STORE + r";C:\b"))
    app._installed_python_dirs = real
    check("*** v1.2.150: Python not on the PATH at all: the installed one is added ***",
          got == r"C:\b;C:\Py;C:\Py\Scripts;" + STORE, got)
    if real():
        # exactly what Windows gives a program started from the Start menu: no Python on the PATH
        import winreg
        w = []
        for root, key in ((winreg.HKEY_LOCAL_MACHINE,
                           r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            with winreg.OpenKey(root, key) as k:
                w.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        env = path_for(";".join(w))
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "python -c 'print(6*7)'"],
                           env=env, capture_output=True, text=True)
        check("*** `python` runs with this PC's own Windows PATH ***",
              r.returncode == 0 and r.stdout.strip() == "42", (r.returncode, r.stdout, r.stderr))
    else:
        print("*** SKIP: no python.org Python in the registry - the live check is UNVERIFIED. ***")

if not B.browser_available():
    print("*** SKIP: no chromium - the page checks are UNVERIFIED. ***")
else:
    print("=== 2. the page ===")

    def f(turn, path, state):
        d, n = path.rsplit("\\", 1)
        return {"turn_id": turn, "turn_ts": "2026-12-07T0%s:00" % turn[1], "path": path, "name": n,
                "dir": d, "state": state, "bytes": 1, "now_bytes": 1}
    A = "C:\\w\\app\\a.py"
    CH = {"current": "a1", "panel_open": True, "panel_width": 380, "panel_files": [
              f("t3", A, "modified"), f("t2", "C:\\w\\docs\\b.md", "modified"), f("t2", A, "modified"),
              f("t1", A, "new")],
          "panel_shell": [{"idx": i, "name": "run_shell", "args": "x", "title": "Step %d" % i,
                           "detail": "<b>d</b>", "kind": "shell", "chars": 1, "state": s, "rc": rc}
                          for i, s, rc in ((9, "ok", 0), (8, "ok", 1), (7, "error", None))]}
    r = B.run_html(B.shell_doc(chrome=CH), r"""
      return (async () => {
        const sleep = (ms) => new Promise(r => setTimeout(r, ms)), out = {};
        const q = (s) => [...document.querySelectorAll("#panelBody " + s)];
        window.__dpResponses = {panel_diff: {diff: "@@ 1\n+new\n", note: ""}};
        await sleep(200); openPanelTab("files"); await sleep(50);
        out.files = q(".fcard").map(e => e.textContent);
        out.dirs = q(".fdir").map(e => e.textContent);
        q(".fcard")[0].click(); await sleep(50);
        out.below = q(".fcard")[0].nextElementSibling.className + q(".fdetail .p-diff").length;
        out.edits = q(".fedit").length;
        q(".fedit")[2].click(); await sleep(50);
        out.asked = window.__calls.filter(c => c[0] === "panel_diff").map(c => c[1][0]);
        q(".fcard")[0].click(); await sleep(20); out.shut = q(".fdetail").length;
        const i = q(".fq")[0]; i.focus(); i.value = "b.m"; i.dispatchEvent(new Event("input", {bubbles: true}));
        out.found = q(".fcard").length; out.focus = document.activeElement === q(".fq")[0];
        openPanelTab("shell"); await sleep(50);
        out.steps = q(".scard .scmd").map(e => e.textContent); out.det = q(".sdet b").length;
        out.btn = q(".sfail")[0].textContent; q(".sfail")[0].click();
        out.failed = q(".scard .scmd").map(e => e.textContent);
        q(".sfail")[0].click(); out.again = q(".scard").length;
        out.rows = [];
        for (const w of [260, 380, 460, 900]) {
          document.documentElement.style.setProperty("--panel-w", w + "px"); await sleep(60);
          const t = [...document.querySelectorAll("#panelTabs .p-tab")].map(e => e.getBoundingClientRect());
          const bar = document.getElementById("panelTabs").getBoundingClientRect();
          out.rows.push(new Set(t.map(x => Math.round(x.top))).size === 1 && t[4].right <= bar.right);
        }
        out.names = [...document.querySelectorAll("#panelTabs .p-tab")].filter(
          e => e.querySelector("span").offsetWidth).length;
        window.dpUpdate({chrome: {current: "a2"}}); await sleep(50); openPanelTab("files");
        out.q2 = q(".fq")[0].value;
        return out;
      })();""", window="1400,800")
    r = r if isinstance(r, dict) else {"raw": r}
    check("*** each file once, with its edits; created here stays new ***",
          len(r.get("files", [])) == 2 and "3 edits" in r["files"][0] and r["files"][0].endswith("new"), r)
    check("under its folder", r.get("dirs") == ["w \u203a app", "w \u203a docs"], r)
    check("*** its changes open right below it, and close again ***",
          r.get("below") == "fdetail1" and r.get("shut") == 0, r)
    check("*** each turn's edit can be picked ***", r.get("edits") == 3 and r.get("asked") == ["t3", "t1"], r)
    check("*** search, without losing the cursor ***", r.get("found") == 1 and r.get("focus") is True, r)
    check("the search does not follow into another chat", r.get("q2") == "", r)
    check("*** steps read as words; their detail is text ***",
          r.get("steps") == ["Step 9", "Step 8", "Step 7"] and r.get("det") == 0, r)
    check("*** failed only: errors and bad exit codes ***", r.get("btn") == "2 failed" and
          r.get("failed") == ["Step 8", "Step 7"] and r.get("again") == 3, r)
    check("*** the tab bar is one row, inside the panel, at every width ***",
          r.get("rows") == [True] * 4 and r.get("names") == 5, r)
    check("no page errors", not r.get("__dpErrors"), r.get("__dpErrors"))

print("\n%d passed, %d failed" % (ok, fail))
sys.stdout.flush()
os._exit(1 if fail else 0)
