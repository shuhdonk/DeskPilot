"""v1.2.146 (SOW 2026-12-06 H5): a tool that never returns is caught.

Claims, each proved against the real app object (limits shrunk to seconds so the suite is quick):

1. Every tool call has a time limit - an agent's (and a reviewer's) 90 s, the main AI's 180 s -
   except tools with their own rules (run_shell, run_javascript, ask_user_question, check_agents,
   delegate_task, apply_agent_changes, MCP ...).
2. At the limit the caller gets "tool X did not finish in N s" and moves on; the call is left
   on its worker thread and its late result is dropped.
3. An agent whose call is still stuck shows the hung flag (Batch E) on its row, with why; the
   agent still finishes its task.
4. search_files checks the clock while it walks: at its deadline it returns what it found so
   far, saying "stopped after N s, M files scanned ... narrow path or glob" - never the error.
5. The handler runs with the caller's agent state (its folder jail), so the limit does not
   loosen the jail; handler errors still reach the caller as before.
6. Stop unwinds the main AI's waiting call at once; Stop does not cut a reviewer's call.
7. A call made on the UI thread is not moved off it (a handler that posts to the UI and waits
   would wait for itself).
"""
import io
import json
import os
import pathlib
import re
import shutil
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
        print("FAIL %s %s" % (name, str(extra)[:700]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH5_"))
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
WS = tmp / "ws"
PROJ_ROOT = WS / "projects"
PROJ_ROOT.mkdir(parents=True, exist_ok=True)
app.projects_root = lambda: PROJ_ROOT
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)
AG = WS / "Agents"
PROJ = WS / "shop"
(PROJ).mkdir(parents=True, exist_ok=True)
(PROJ / "app.py").write_text("def total(xs):\n    return sum(xs)  # needle\n", encoding="utf-8")

# ══ 1. the limits (pure) ═════════════════════════════════════════════════════════════════════
print("=== 1. limits ===")
L = app.tool_time_limit
check("*** an agent's tool call: 90 s ***", L("search_files", True) == 90.0)
check("*** the main AI's: 180 s ***", L("search_files", False) == 180.0)
check("tools with their own rules have no limit of ours",
      all(L(n, True) == 0 for n in ("run_shell", "run_javascript", "ask_user_question",
                                    "check_agents", "delegate_task", "apply_agent_changes",
                                    "mcp_srv_tool")))
check("reads, lists, fetches and writes are limited",
      all(L(n, True) == 90.0 for n in ("read_local_file", "list_directory", "fetch_url",
                                       "write_local_file", "edit_local_file")))
check("no deadline on a plain thread", not app.tool_deadline_passed())

# ══ the app ══════════════════════════════════════════════════════════════════════════════════
import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agents_dir": str(AG), "agent_autowake": False,
                   "agent_notify": False, "agent_review": False, "server_url": URL,
                   "model_name": "m", "api_key": ""})
perms = w.settings.setdefault("tool_permissions", {})
for n in ("list_directory", "search_files", "read_local_file", "write_local_file",
          "edit_local_file"):
    perms[n] = "always"
app._sync_active_file_workspace(w.settings)
app.sync_agents_dir(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._agent_autowake_request = lambda cid: None
REAL_LIST = w._tool_list_directory


def in_thread(fn, *a, **k):
    """Run on a worker thread, like the main AI's turn does (the test's main thread is the UI)."""
    box = {}

    def go():
        try:
            box["r"] = fn(*a, **k)
        except BaseException as e:                              # noqa: BLE001
            box["e"] = e
    t = threading.Thread(target=go, daemon=True)
    t0 = time.time()
    t.start()
    t.join(60)
    box["dt"] = time.time() - t0
    return box


RELEASE = threading.Event()
LATE = []


def slow_list(path="", **kw):
    """A list_directory that does not come back until released (or 20 s)."""
    SEEN.append((getattr(app._agent_state(), "workspace", ""), getattr(app._agent_state(),
                                                                      "ctx", None),
                 threading.current_thread().name))
    RELEASE.wait(6)
    LATE.append(path)
    return "LATE RESULT"


SEEN = []

# ══ 2. the main AI's call ════════════════════════════════════════════════════════════════════
print("=== 2. the main AI ===")
app.LEAD_TOOL_TIMEOUT_S = 1.0
app.AGENT_TOOL_TIMEOUT_S = 1.0
w._tool_list_directory = slow_list
w._stop_event.clear()
b = in_thread(w._execute_tool, "list_directory", {"path": str(PROJ)})
r = str(b.get("r"))
check("*** a call past its limit returns an error saying so ***",
      r.startswith("ERROR: tool list_directory did not finish in 1 s") and
      "result will not arrive" in r and "Narrow it" in r, b)
check("*** ... at the limit, not when the tool finally ends ***", b["dt"] < 3.0, b["dt"])
check("the tool ran on its own worker thread", SEEN and SEEN[-1][2] == "tool-list_directory",
      SEEN)
RELEASE.set()
time.sleep(0.4)
check("its late result is dropped (it arrived, and nobody took it)", LATE and r != "LATE RESULT")
RELEASE.clear()
w._tool_list_directory = REAL_LIST
b = in_thread(w._execute_tool, "list_directory", {"path": str(PROJ)})
check("a quick call is untouched", "app.py" in str(b.get("r")), b)


def bad_args(path="", **kw):
    raise TypeError("unexpected keyword 'pth'")


w._tool_list_directory = bad_args
b = in_thread(w._execute_tool, "list_directory", {"path": "x"})
check("a handler's error still reaches the caller as before",
      str(b.get("r")).startswith("ERROR: Invalid arguments for list_directory"), b)

w._tool_list_directory = slow_list
app.LEAD_TOOL_TIMEOUT_S = 30.0


def stop_soon():
    time.sleep(0.6)
    w._stop_event.set()


threading.Thread(target=stop_soon, daemon=True).start()
b = in_thread(w._execute_tool, "list_directory", {"path": str(PROJ)})
check("*** Stop unwinds the main AI's waiting call at once ***",
      "was stopped (cancelled)" in str(b.get("r")) and b["dt"] < 3.0, b)
w._stop_event.clear()
RELEASE.set()
time.sleep(0.3)
RELEASE.clear()

# 7. on the UI thread: inline
app.LEAD_TOOL_TIMEOUT_S = 1.0
w._tool_list_directory = lambda path="", **k: (time.sleep(1.5), "INLINE " +
                                              threading.current_thread().name)[1]
_old_ui = app._UI_THREAD[0]
app._UI_THREAD[0] = threading.current_thread()   # pretend this thread drains the UI queue
try:
    r = w._execute_tool("list_directory", {"path": str(PROJ)})
finally:
    app._UI_THREAD[0] = _old_ui
check("*** a call on the UI thread stays on it (no limit there) ***",
      r == "INLINE " + threading.current_thread().name, r)
w._tool_list_directory = REAL_LIST

# ══ 4. search_files stops itself ═════════════════════════════════════════════════════════════
print("=== 4. search_files checks the clock ===")
app.LEAD_TOOL_TIMEOUT_S = 3.0
app.SEARCH_DEADLINE_MARGIN_S = 1.5          # soft deadline = 3 - min(1.5, 0.75) = 2.25 s
REAL_WALK = os.walk


def slow_walk(top, *a, **k):
    for i in range(200):
        time.sleep(0.25)
        yield str(PROJ), [], ["app.py"]


app.os.walk = slow_walk
try:
    b = in_thread(w._execute_tool, "search_files", {"path": str(PROJ), "pattern": "needle"})
finally:
    app.os.walk = REAL_WALK
r = str(b.get("r"))
check("*** at its deadline search_files RETURNS what it found (not the error) ***",
      not r.startswith("ERROR") and "app.py:2:" in r, r[:500])
check("*** ... and says it stopped, how much it scanned, and to narrow path or glob ***",
      re.search(r"stopped after \d+ s, \d+ files scanned - this is NOT the whole tree; "
                r"narrow `path` or `glob`", r) is not None, r[-400:])
check("it stopped before the hard limit", b["dt"] < 3.0, b["dt"])


def quick_walk(top, *a, **k):
    yield str(PROJ), [], ["app.py"] * 60


REAL_RB = pathlib.Path.read_bytes


def slow_read(self):
    time.sleep(0.1)
    return REAL_RB(self)


app.os.walk = quick_walk
pathlib.Path.read_bytes = slow_read
try:
    b = in_thread(w._execute_tool, "search_files", {"path": str(PROJ), "pattern": "needle"})
finally:
    app.os.walk = REAL_WALK
    pathlib.Path.read_bytes = REAL_RB
r = str(b.get("r"))
check("*** slow READING (not walking) also stops at the deadline, with what it found ***",
      not r.startswith("ERROR") and "app.py:2:" in r and "stopped after" in r and b["dt"] < 3.0,
      (b["dt"], r[-300:]))
b = in_thread(w._execute_tool, "search_files", {"path": str(PROJ), "pattern": "needle"})
check("a search that finishes in time says nothing about stopping",
      "app.py:2:" in str(b.get("r")) and "stopped after" not in str(b.get("r")), b)

# ══ 3/5. an agent ════════════════════════════════════════════════════════════════════════════
print("=== 3. an agent ===")
app.AGENT_TOOL_TIMEOUT_S = 1.0
app.SEARCH_DEADLINE_MARGIN_S = 5.0


def resp(text="", tool_calls=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=None)


def tcall(cid, name, args):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


HOLD = threading.Event()
SENT = []


class Client:
    def __init__(self, script):
        self.chat = NS(completions=self)
        self.script = list(script)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        SENT.append(kw)
        nxt = self.script.pop(0) if self.script else resp("done.")
        if callable(nxt):
            return nxt(kw)
        return nxt


def second(kw):
    HOLD.wait(20)                        # the agent is still running while we look at its row
    return resp("", [tcall("s2", "search_files", {"pattern": "needle"})])


CL = Client([resp("", [tcall("l1", "list_directory", {"path": "."})]), second,
             resp("Listed nothing; found the needle.")])
w._get_client = lambda: CL
w._client_for = lambda *a, **k: CL
w.chats["chats"]["c1"] = {"title": "c1", "messages": [{"role": "user", "content": "go"}],
                          "created": 0, "updated": 0}
w.chats["order"].append("c1")
w.current_chat_id = w._run_chat_id = "c1"
w._run_project = ""
w._run_temperature = None
w._pump = threading.current_thread()
w._tool_list_directory = slow_list
SEEN.clear()
w._delegate_calls_this_turn = 0
ack = w._tool_delegate_task(task="List the project, then find the needle.", folder=str(PROJ))
ids = re.findall(r"^- (ag\d+) ", ack, re.M)
job = w._agent_reg()[ids[0]] if ids else None
check("hired", job is not None, ack)


def wait_until(pred, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if pred():
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


check("the agent reached its second step (it moved on)", wait_until(lambda: len(SENT) >= 2, 20),
      len(SENT))
tmsg = [m for m in SENT[1]["messages"] if m.get("role") == "tool"]
check("*** the agent was told its call did not finish, and how to go on ***",
      tmsg and str(tmsg[-1].get("content")).startswith(
          "ERROR: tool list_directory did not finish in 1 s"), tmsg)
check("*** the handler ran with the AGENT's state: its own folder and context ***",
      SEEN and SEEN[0][0] == job.ws_path and SEEN[0][1] is job.ctx, (SEEN, job.ws_path))
check("*** while the call is still stuck the row shows the hung flag, saying why ***",
      "tool list_directory did not finish" in str(job.hung), job.hung)
w._agent_hung_scan()
check("... and the pump's hung scan keeps it (the worker is still stuck)",
      "list_directory" in str(job.hung) and "still stuck" in str(job.hung) and
      "still stuck" in app.agent_hung_reason(job), (job.hung, app.agent_hung_reason(job)))
row = [r for r in w._panel_agents(w.chats["chats"]["c1"]) if r.get("id") == job.uid]
check("the Agents tab row carries it", row and "list_directory" in str(row[0].get("hung")),
      row[:1])
check("it is in the agent's transcript",
      any(e.get("kind") == "hung" and "list_directory" in str(e.get("text")) for e in
          (job.log or [])), [e for e in (job.log or []) if e.get("kind") == "hung"])
RELEASE.set()
time.sleep(0.4)
check("once the stuck call ends, the hung rule no longer sees it",
      "list_directory" not in app.agent_hung_reason(job), app.agent_hung_reason(job))
HOLD.set()
check("*** the agent finishes its task ***", wait_until(lambda: job.state == "idle", 30),
      job.state)
check("its later search (jailed to its copy) worked through the same path",
      "app.py:2:" in str(job.report_text) or any(
          "app.py:2:" in str(m.get("content")) for m in SENT[-1]["messages"]
          if m.get("role") == "tool"), job.report_text[:400])
check("finished: no hung flag left", not job.hung, job.hung)

# ══ 6. a reviewer's call ═════════════════════════════════════════════════════════════════════
print("=== 6. reviewers ===")
RELEASE.clear()
w._tool_list_directory = slow_list


def as_reviewer():
    st = app._agent_state()
    st.workspace, st.writing, st.reviewing = job.ws_path, False, True
    return w._review_tool("list_directory", {"path": "."})


w._stop_event.set()                      # the lead pressed Stop: reviews keep going (D1)
b = in_thread(as_reviewer)
w._stop_event.clear()
check("*** a reviewer's call has the agent limit too - and Stop does not cut it ***",
      str(b.get("r")).startswith("ERROR: tool list_directory did not finish in 1 s"), b)
RELEASE.set()

w._tool_list_directory = REAL_LIST
for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
app.sync_agents_dir({})
print("\nAGENT TOOL TIMEOUT (H5) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED",
                                                            ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
