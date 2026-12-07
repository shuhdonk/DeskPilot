"""v1.2.146 (SOW 2026-12-06 H3): only the main AI applies - every side door closed and proved.

Claims, each proved against the real app object:

1. An agent's commands start in ITS OWN folder. Until v1.2.146 run_shell / run_javascript started
   in the File Workspace - the real tree - so a test run or a relative write from an agent hit the
   owner's files. The lead's own commands still start in the File Workspace.
2. A command or script from an agent that names the real tree (its source folder, or the running
   app's folder) is refused before the permission card; naming its own folder is fine. It is a
   tripwire for the common accident, not a sandbox - the card stays the boundary.
3. An agent has no tool that applies, hires or writes the team notes - not on a plain hire, a
   Team-role hire, a follow-up (message_agent) or a restart - and calling one anyway is refused.
   A write to a real path is re-anchored into its folder; the real file is untouched.
4. The report gives the lead the agent's folder and the full path of every changed file.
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
        print("FAIL %s %s" % (name, str(extra)[:600]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH3_"))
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


def put(rel, text, root=WS):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


APP0 = "def total(xs):\n    return sum(xs) - 1\n"
put("app.py", APP0, PROJ)
put("README.md", "shop\n", PROJ)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agents_dir": str(AG), "agent_autowake": False,
                   "agent_notify": False,
                   # H4's reviewers would share this fake client and eat the agents' scripts;
                   # reviews have their own suite (test_agent_review_h4.py)
                   "agent_review": False,
                   "agent_team": {"Kitty": {"role": "reviewer", "instructions": "be strict"}}})
perms = w.settings.setdefault("tool_permissions", {})
perms.update({"run_shell": "always", "run_javascript": "always", "write_local_file": "always",
              "edit_local_file": "always"})
app._sync_active_file_workspace(w.settings)
app.sync_agents_dir(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()


def resp(text="", tool_calls=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=None)


def tcall(cid, name, args):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


class Client:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.chat = NS(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        self.calls.append(kw)
        n = len(self.calls) - 1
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


def chat(cid):
    w.chats["chats"][cid] = {"title": cid, "messages": [{"role": "user", "content": "go"}],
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


def tool_results(cl):
    """Every tool result the agent was shown, in order (from the last request's messages)."""
    msgs = (cl.calls[-1].get("messages") if cl.calls else None) or []
    return [m for m in msgs if m.get("role") == "tool"]


def tool_names(kw):
    return {t["function"]["name"] for t in (kw.get("tools") or [])}


# ══ 1. where an agent's commands start ═══════════════════════════════════════════════════════
print("=== 1. an agent's commands start in its own folder ===")
check("the lead's commands start in the File Workspace",
      pathlib.Path(w._subprocess_cwd()).resolve() == WS.resolve(), w._subprocess_cwd())
chat("c1")
cl = use(Client([resp("", [tcall("s1", "run_shell", {"command": "cd"})]),
                 resp("", [tcall("s2", "run_shell", {"command": "echo made> made.txt"})]),
                 resp("checked.")]))
CL1 = cl    # a follow-up reuses the agent's KEPT client: later tasks extend this script
j1, a1 = hire("Look around.", folder=str(PROJ))
check("finishes", j1 is not None and wait_until(lambda: j1.state == "idle", 60),
      getattr(j1, "state", a1))
res = tool_results(cl)
mine = str(pathlib.Path(j1.ws_path).resolve()).lower()
check("*** run_shell starts in the agent's own folder ***",
      res and mine in str(res[0].get("content")).lower(), res[:1])
check("*** a relative write from a command lands in its copy, not the real project ***",
      (pathlib.Path(j1.ws_path) / "made.txt").is_file() and not (PROJ / "made.txt").exists())
check("the lead is back on the File Workspace afterwards (thread-local, per agent)",
      pathlib.Path(w._subprocess_cwd()).resolve() == WS.resolve())
brief = str(cl.calls[0]["messages"][0]["content"]) if cl.calls else ""
check("the brief tells the agent its commands start in its copy",
      "run_shell and run_javascript start in it" in brief, brief[-500:])
node = shutil.which("node")
if node:
    CL1.script[len(CL1.calls):] = [
        resp("", [tcall("j1", "run_javascript",
                        {"code": "console.log('CWD=' + process.cwd())"})]),
        resp("ok.")]
    w._tool_message_agent(id=j1.id, text="Check with node.")
    wait_until(lambda: j1.state == "idle" and j1.task_no == 2, 60)
    rj = tool_results(CL1)
    check("*** run_javascript starts there too ***",
          any(("cwd=" + mine) in str(m.get("content")).lower() for m in rj), rj[-1:])
else:
    print("SKIP node is not installed")

# ══ 2. the tripwire ══════════════════════════════════════════════════════════════════════════
print("=== 2. commands that name the real tree ===")
R = app.agent_command_reaches_out
wsp = j1.ws_path
check("a command naming the real project is caught",
      R('copy fixed.py "%s\\app.py"' % PROJ, wsp) != "")
check("... with forward slashes and any case too",
      R("cp x %s/app.py" % str(PROJ).replace("\\", "/").upper(), wsp) != "")
check("naming the running app's folder is caught", R("dir %s" % app.BASE_DIR, wsp) != "")
check("naming its OWN folder is fine", R('dir "%s"' % wsp, wsp) == "")
check("a plain relative command is fine", R("py -3 -m pytest -q", wsp) == "")
inner = str(app.BASE_DIR / "_agents" / "Kitty")        # the default layout: a copy INSIDE the app
check("*** a copy that sits inside its source may still name itself ***",
      R('py -3 "%s\\test_x.py"' % inner, inner) == "" and
      R('copy a "%s\\deskpilot.py"' % app.BASE_DIR, inner) != "")
check("a read agent (no workspace) is never tripped", R("dir %s" % PROJ, "") == "")
REAL = (PROJ / "app.py").read_text(encoding="utf-8")
CL1.script[len(CL1.calls):] = [
    resp("", [tcall("x1", "run_shell", {"command": 'copy /y app.py "%s\\app.py"' % PROJ})]),
    resp("", [tcall("x2", "run_javascript",
                    {"code": "require('fs').writeFileSync('%s/app.py','x')"
                     % str(PROJ).replace("\\", "/")})]),
    resp("", [tcall("x3", "run_shell", {"command": 'dir "%s"' % wsp})]),
    resp("tried.")]
want_task = j1.task_no + 1
w._tool_message_agent(id=j1.id, text="Push your fix.")
wait_until(lambda: j1.state == "idle" and j1.task_no == want_task, 60)
r2 = tool_results(CL1)[-3:]
check("*** run_shell naming the real project is REFUSED before running ***",
      len(r2) == 3 and "names the real tree" in str(r2[0].get("content")), r2)
check("*** run_javascript naming it is refused too ***",
      len(r2) == 3 and "names the real tree" in str(r2[1].get("content")), r2)
check("a command on its own folder runs",
      len(r2) == 3 and "names the real tree" not in str(r2[2].get("content")), r2)
check("the real project file is untouched", (PROJ / "app.py").read_text(encoding="utf-8") == REAL)

# ══ 3. no tool that applies, hires or writes the notes ═══════════════════════════════════════
print("=== 3. no side doors ===")
FORBIDDEN = {"apply_agent_changes", "delegate_task", "team_notes", "stop_agent", "message_agent"}
chat("c3")
cl = use(Client([resp("", [tcall("a1", "apply_agent_changes", {"id": "ag1"})]),
                 resp("", [tcall("a2", "delegate_task", {"task": "help me"})]),
                 resp("", [tcall("a3", "team_notes", {"action": "replace", "text": "x"})]),
                 resp("", [tcall("a4", "write_local_file",
                                 {"path": str(PROJ / "app.py"), "content": "HACKED\n"})]),
                 resp("done trying.")]))
CL3 = cl
j3, a3 = hire("Do the work.", folder=str(PROJ))
wait_until(lambda: j3.state == "idle", 60)
offered = tool_names(cl.calls[0]) if cl.calls else set()
check("*** a plain hire is offered none of apply / hire / notes / steer ***",
      offered and not (offered & FORBIDDEN), offered & FORBIDDEN)
check("... while it does get its own write tools", {"write_local_file", "run_shell"} <= offered)
r3 = tool_results(cl)
txt = [str(m.get("content")) for m in r3]
check("*** calling apply_agent_changes anyway is refused ***",
      len(txt) >= 1 and txt[0].startswith("ERROR"), txt[:1])
check("calling delegate_task is refused (no nesting)", len(txt) >= 2 and txt[1].startswith("ERROR"),
      txt[1:2])
check("calling team_notes is refused", len(txt) >= 3 and txt[2].startswith("ERROR"), txt[2:3])
check("*** a write to the real file is re-anchored into its folder ***",
      (PROJ / "app.py").read_text(encoding="utf-8") == REAL and
      (pathlib.Path(j3.ws_path) / "app.py").read_text(encoding="utf-8") == "HACKED\n")
check("the lead-side apply tool refuses an agent caller (the tool itself, not just the list)",
      "only the lead" in (lambda: (setattr(app._agent_state(), "ctx", j3.ctx),
                                   w._tool_apply_agent_changes(id=j3.id),
                                   setattr(app._agent_state(), "ctx", None))[1])())
cl = use(Client([resp("ok")]))
jp, ap = hire("Review it.", name="Kitty", folder=str(PROJ))
wait_until(lambda: jp.state == "idle", 60)
op = tool_names(cl.calls[0]) if cl.calls else set()
check("*** an agent with a Team role has the same limits ***", op and not (op & FORBIDDEN), op & FORBIDDEN)
n3 = len(CL3.calls)
CL3.script[n3:] = [resp("ok")]
w._tool_message_agent(id=j3.id, text="One more thing.")
wait_until(lambda: j3.state == "idle" and j3.task_no == 2, 60)
of = tool_names(CL3.calls[n3]) if len(CL3.calls) > n3 else set()
check("*** a follow-up (message_agent) has the same limits ***", of and not (of & FORBIDDEN),
      of & FORBIDDEN)
cl = use(Client([resp("ok")]))
new, what = w._agent_restart("c3", job=jp, by="lead")
wait_until(lambda: new is not None and new.state == "idle", 60)
orr = tool_names(cl.calls[0]) if cl.calls else set()
check("*** a restart has the same limits ***", new is not None and orr and not (orr & FORBIDDEN),
      (what, orr & FORBIDDEN))
check("agent_tool_allowed says no to each, with or without a workspace",
      not any(app.agent_tool_allowed(n, "x") or app.agent_tool_allowed(n, "") for n in FORBIDDEN))

# ══ 4. the report names the files ════════════════════════════════════════════════════════════
print("=== 4. the report gives the lead the files ===")
chat("c4")
cl = use(Client([resp("", [tcall("e1", "edit_local_file", {"path": "app.py", "edits": [
                    {"old_text": "sum(xs) - 1", "new_text": "sum(xs)"}]})]),
                 resp("", [tcall("e2", "write_local_file", {"path": "test_app.py",
                                                            "content": "assert 1\n"})]),
                 resp("Fixed total(); added a test.")]))
j4, a4 = hire("Fix total().", folder=str(PROJ))
wait_until(lambda: j4.state == "idle", 60)
rep = j4.report_text or ""
ws4 = j4.ws_path
check("*** the report names the agent's folder ***", ("The agent's folder: %s" % ws4) in rep,
      rep[:600])
check("*** and the full path of every file it changed ***",
      ("- %s  [modified]" % os.path.join(ws4, "app.py")) in rep and
      ("- %s  [new]" % os.path.join(ws4, "test_app.py")) in rep, rep[:900])
check("the real project is still untouched until the lead applies",
      (PROJ / "app.py").read_text(encoding="utf-8") == REAL)

for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
app.sync_agents_dir({})
print("\nAGENT LEAD APPLY (H3) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
