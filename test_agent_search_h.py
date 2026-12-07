"""v1.2.145: what the 2026-12-06 agent trial actually showed, fixed and pinned.

Claims, each proved against the real app object:

1. search_files searches a subagent's OWN copy. A child's copy (_agents/<id>/) usually sits outside
   the user's File Workspace; _safe_path already let the child read there, but search_files'
   per-file re-check knew only the File Workspace, so it dropped every file and "found" nothing.
   A relative path from a child still lands in its own copy.
2. Agent copies and backup folders are not searched on the way down (_agents, *.old, *.bak,
   *.orig, plus the old noise list) - they are never even entered - and the result NAMES what it
   skipped. A folder passed as `path` is always searched.
3. A zero result says what it means: file NAMES that match the pattern are listed (the trial's
   agent searched contents for a filename), a search that scanned nothing says so, and a hit
   carries no hint.
4. delegate_task's answer says when an edit agent will be read-only because the build has no
   source on disk (the installed app), and tells the lead not to promise a workspace - matching
   the brief the agent gets. A project/folder agent, a source run, and mode "read" are unchanged.
5. The agent's MODEL - resolved from config, never from what the model says about itself - is on
   the job at hire time, the durable row, the stored row after a restart, and the roster row.
"""
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "next"))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:500]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

NS = types.SimpleNamespace
URL = "http://127.0.0.1:9/v1"
seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": URL, "model_name": "m", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")
app.probe_server_context = lambda *a, **k: 0
app.AGENT_STREAM = False
AGROOT = tmp / "_agents"                     # never the real _agents folder; OUTSIDE the workspace
app.agent_workspace_root = lambda: AGROOT
WS = tmp / "ws"
PROJ_ROOT = WS / "projects"
PROJ_ROOT.mkdir(parents=True, exist_ok=True)
app.projects_root = lambda: PROJ_ROOT
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
app._sync_active_file_workspace(w.settings)   # relative paths resolve against THIS workspace
check("relative paths resolve inside the test workspace (never the real folder)",
      str(app.default_workspace_root()).lower() == str(WS).lower(), app.default_workspace_root())
w.settings["agent_autowake"] = False
w.settings["agent_notify"] = False
w.settings["endpoints"] = [{"name": "deep", "server_url": URL, "api_key": "", "model": "dm"}]
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()
check("WebApp() built headlessly", w is not None)


def resp(text="", tool_calls=None, usage=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=usage)


class Client:
    def __init__(self, script):
        self.script = script
        self.calls = []
        self.chat = NS(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        self.calls.append(kw)
        n = len(self.calls) - 1
        if callable(self.script):
            return self.script(kw, n)
        return self.script[n] if n < len(self.script) else resp("done.")


def use(client):
    w._get_client = lambda: client
    w._client_for = lambda *a, **k: client
    return client


def wait_until(pred, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if pred():
                return True
        except Exception:
            pass
        time.sleep(0.02)
    return False


cid = "c1_search"
w.chats["chats"][cid] = {"title": "t", "messages": [{"role": "user", "content": "go"}],
                         "created": 0, "updated": 0}
w.chats["order"].append(cid)
w.current_chat_id = cid
w._run_chat_id = cid
w._run_project = ""
w._run_temperature = None
w._stop_event.clear()


def hire(task, **kw):
    w._delegate_calls_this_turn = 0
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    return (w._agent_reg()[ids[0]] if ids else None), ack


def put(rel, text, root=WS):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


st = app._agent_state()

# ══ 1. a child's own copy is searchable ══════════════════════════════════════════════════════
print("=== 1. the child's own copy ===")
CHILD = AGROOT / "kid1"
put("pkg/mod.py", "x = 1\n# NEEDLE-ONE here\n", CHILD)
put("top.py", "NEEDLE-ONE at the top\n", CHILD)
check("the child's copy is outside the File Workspace (the trial's real layout)",
      not str(CHILD.resolve()).lower().startswith(str(WS.resolve()).lower()))
st.workspace, st.writing = str(CHILD), False
try:
    r1 = w._tool_search_files(path=".", pattern="NEEDLE-ONE")
    r1b = w._tool_search_files(path=str(CHILD), pattern="NEEDLE-ONE")
    rd = w._tool_read_local_file(path="top.py")
finally:
    st.workspace, st.writing = "", False
check("*** a child's search of its own copy finds its files (was: 0 scanned) ***",
      r1.startswith("2 matches in 2 files (2 scanned)") and "pkg/mod.py" in r1, r1)
check("the same by absolute path", r1b.startswith("2 matches in 2 files"), r1b)
check("a relative path from a child resolves inside its own copy",
      "NEEDLE-ONE at the top" in rd, rd)
r1c = w._tool_search_files(path=str(CHILD), pattern="NEEDLE-ONE")
check("the LEAD (no child copy) is still kept to the File Workspace",
      r1c.startswith("ERROR: Access denied"), r1c)

# ══ 2. agent copies and backups are skipped on the way down ══════════════════════════════════
print("=== 2. skipped folders ===")
put("real/a.py", "NEEDLE-TWO\n")
put("deskpilot_web/_agents/abc123/a.py", "NEEDLE-TWO\n")
put("deskpilot_web.old/a.py", "NEEDLE-TWO\n")
put("notes.bak/a.txt", "NEEDLE-TWO\n")
put("src.ORIG/a.txt", "NEEDLE-TWO\n")
put("real/__pycache__/a.py", "NEEDLE-TWO\n")
r2 = w._tool_search_files(path=".", pattern="NEEDLE-TWO")
check("*** only the real file matches - no agent copy, no backup folder ***",
      r2.startswith("1 matches in 1 files") and "real/a.py" in r2 and "_agents" not in
      r2.split("[...")[0], r2)
check("the result NAMES what it did not search, and how to search it",
      "not searched: 5" in r2 and "deskpilot_web/_agents" in r2 and "deskpilot_web.old" in r2
      and "pass one as `path`" in r2, r2)
walked = []
_real_walk = os.walk


def _spy_walk(top, *a, **k):
    for dp, dn, fn in _real_walk(top, *a, **k):
        walked.append(dp)
        yield dp, dn, fn


app.os.walk = _spy_walk
try:
    w._tool_search_files(path=".", pattern="NEEDLE-TWO")
finally:
    app.os.walk = _real_walk
check("*** skipped folders are never ENTERED (the 1 m 43 s search walked them all) ***",
      walked and not any(("_agents" in d or ".old" in d or "__pycache__" in d) for d in walked),
      walked)
r2b = w._tool_search_files(path="deskpilot_web/_agents", pattern="NEEDLE-TWO")
check("a skipped folder named as `path` IS searched",
      r2b.startswith("1 matches in 1 files") and "abc123/a.py" in r2b, r2b)
r2c = w._tool_search_files(path="deskpilot_web.old", pattern="NEEDLE-TWO")
check("... a backup folder too", r2c.startswith("1 matches in 1 files"), r2c)
check("search_skip_dir: the list and the suffixes, case-insensitively",
      app.search_skip_dir("_AGENTS") and app.search_skip_dir("x.Old") and
      app.search_skip_dir("node_modules") and not app.search_skip_dir("older") and
      not app.search_skip_dir("bakery"))

# ══ 3. what a zero means ═════════════════════════════════════════════════════════════════════
print("=== 3. zero results ===")
put("tests/test_widget_a.py", "print('hello')\n")
r3 = w._tool_search_files(path="tests", pattern="test_widget")
check("*** a filename searched as content: the matching NAME is offered ***",
      r3.startswith("0 matches") and "file NAMES match" in r3 and "test_widget_a.py" in r3, r3)
r3b = w._tool_search_files(path="tests", pattern="zebra-nowhere")
check("a true zero says it searched contents, not names",
      "matches file CONTENTS, not names" in r3b and "NOTHING WAS SEARCHED" not in r3b, r3b)
r3c = w._tool_search_files(path="tests", pattern="hello", glob="*.zzz")
check("*** a search that scanned nothing says so, with why ***",
      "NOTHING WAS SEARCHED" in r3c and "not matching the glob" in r3c, r3c)
r3d = w._tool_search_files(path="tests", pattern="hello")
check("a hit carries no hint", r3d.startswith("1 matches") and "CONTENTS" not in r3d, r3d)
check("the hint never raises on odd input",
      app.search_zero_hint(None, [pathlib.Path("x")], pathlib.Path("."), 0, 0, 0) == "")

# ══ 4. the lead hears that an agent will be read-only ════════════════════════════════════════
print("=== 4. read-only in the installed build ===")
check("a source run is not read-only", app.agent_profile_readonly_reason() == "")
real_files = app.AGENT_COPY_FILES
real_base = app.BASE_DIR
app.BASE_DIR = tmp
check("a harness BASE_DIR elsewhere is never called read-only",
      app.agent_profile_readonly_reason() == "")
app.BASE_DIR = real_base
app.AGENT_COPY_FILES = ("frozen_a.py", "frozen_b.py", "frozen_c.py")   # the installed build
cl = use(Client(lambda kw, n: resp("looked.")))
try:
    check("the installed build (no source on disk) is read-only",
          "inside the executable" in app.agent_profile_readonly_reason())
    j4, ack4 = hire("review the parser")
    line4 = [l for l in ack4.splitlines() if j4 and l.startswith("- %s " % j4.id)]
    check("*** the hire answer marks the agent READ-ONLY ***",
          j4 is not None and line4 and "READ-ONLY: no workspace in this build" in line4[0], ack4)
    check("... and tells the lead not to promise a workspace or tests",
          "Do not tell them they have a workspace copy" in ack4 and "no run_shell" in ack4, ack4)
    wait_until(lambda: j4.state in ("idle", "failed"), 30)
    sysmsg = str(((cl.calls or [{}])[0].get("messages") or [{}])[0].get("content") or "")
    check("the agent's own brief agrees (No workspace in this build)",
          "No workspace in this build" in sysmsg, sysmsg[-400:])
    w._delegate_calls_this_turn = 0
    ack4b = w._tool_delegate_task(tasks=[{"task": "one"}, {"task": "two"}])
    check("the note is said once for a fan-out",
          ack4b.count("Do not tell them they have a workspace copy") == 1 and
          ack4b.count("READ-ONLY: no workspace in this build") == 2, ack4b)
    put("proj/app.py", "print(1)\n")
    j4c, ack4c = hire("fix it", folder=str(WS / "proj"))
    check("a folder agent copies a real tree - never called read-only",
          j4c is not None and "READ-ONLY" not in ack4c, ack4c)
    j4d, ack4d = hire("just read", mode="read")
    check("mode read keeps its own short label",
          "(read-only: no workspace)" in ack4d and "READ-ONLY: no workspace in this build"
          not in ack4d, ack4d)
finally:
    app.AGENT_COPY_FILES = real_files
for j in list(w._agent_reg().values()):
    wait_until(lambda j=j: j.state not in ("running", "queued"), 30)
fake = NS(ctx=NS(project="", folder=""))
check("a source run: _agent_will_be_readonly is False", w._agent_will_be_readonly(fake) is False)

# ══ 5. which model ran ═══════════════════════════════════════════════════════════════════════
print("=== 5. the model on the row ===")
for j in list(w._agent_reg().values()):
    try:
        w._agent_reap_all(cid, "test")
    except Exception:
        pass
w._agent_jobs.clear()
w.chats["chats"][cid]["agents"] = []
use(Client(lambda kw, n: resp("I am Claude, made by Anthropic.")))
j5, ack5 = hire("who are you", endpoint="deep", mode="read")
check("*** the model is known at hire time, from the endpoint's config ***",
      j5 is not None and j5.model == "dm", getattr(j5, "model", None))
wait_until(lambda: j5.state == "idle", 30)
row5 = next((r for r in w.chats["chats"][cid].get("agents") or [] if r.get("id") == j5.uid), {})
check("*** the durable row stores it - not the model's own claim ***",
      row5.get("model") == "dm" and row5.get("endpoint") == "deep", row5)
live5 = [r for r in w._panel_agents(w.chats["chats"][cid]) if r.get("id") == j5.uid]
check("the roster row carries it", live5 and live5[0].get("model") == "dm", live5)
held = dict(w._agent_jobs)
w._agent_jobs.clear()
try:
    off5 = [r for r in w._panel_agents(w.chats["chats"][cid]) if r.get("id") == j5.uid]
finally:
    w._agent_jobs.update(held)
check("after a restart (off the roster) the stored row still says which model",
      off5 and off5[0].get("model") == "dm", off5)
check("agents_of passes it through",
      any(r.get("model") == "dm" for r in app.agents_of(w.chats["chats"][cid])))
j6, _a6 = hire("primary one", mode="read")
check("an agent on the primary endpoint shows the primary model",
      j6 is not None and j6.model == "m", getattr(j6, "model", None))
wait_until(lambda: j6.state == "idle", 30)
info = w._agent_restart_info(j6)
check("every row writer gets it (start / finish / close all merge _agent_restart_info)",
      info.get("model") == "m", info)

# ══ 6. the page ══════════════════════════════════════════════════════════════════════════════
print("=== 6. page ===")
page = (HERE / "web_ui.html").read_text(encoding="utf-8")
check("a card says where it runs, and the model itself when opened (v1.2.148)",
      "where(x.endpoint)" in page and "if (x.model) bits.push(x.model);" in page)
node = shutil.which("node")
if node:
    bad_n = 0
    for i, blk in enumerate(re.findall(r"<script[^>]*>(.*?)</script>", page, re.S)):
        f = tmp / ("chk_%d.js" % i)
        f.write_text(blk, encoding="utf-8")
        p = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        bad_n += p.returncode != 0
    check("web_ui.html script parses (node --check)", bad_n == 0)
else:
    print("SKIP node is not installed")

for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
print("\nAGENT SEARCH (H) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
