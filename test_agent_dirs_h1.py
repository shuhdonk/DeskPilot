"""v1.2.146 (SOW 2026-12-06 H1): agents work in the owner's Agents folder, one folder per team name.

Claims, each proved against the real app object:

1. Settings -> agents_dir moves every agent folder there. Refused values (relative, a drive root,
   inside the app's own folder, a file) fall back to the default with the reason kept; blank is the
   old <app>\\_agents. Setting it creates the nine team folders and never deletes anything.
   load_settings and save_settings both apply it.
2. Agents are named from the fixed team list (Julie, Shawn, Sydney, Stretchy, Ollie, Lucie, Freddy,
   Butter, Kitty): first free name, a requested team name if free, never anything else (the lead is
   told). Names are shared by EVERY conversation.
3. A team member's workspace is <Agents>\\<Name>, and the source record names the agent that owns it.
4. All nine busy: the longest-idle agent (any chat) is retired for its name; with none idle the
   hire is refused, listing who holds each name. Never silent.
5. Reusing a name PARKS the earlier agent's folder in _retired\\<Name>-<uid> - nothing is deleted -
   and applying the earlier agent's changes finds the parked copy, never the new agent's work.
6. Team folders are never pruned by age; _retired keeps the newest few; old per-run folders still
   prune as before.
7. Searches and filtered copies skip the Agents folder wherever it is, by path (it is not called
   _agents any more); named as `path` it is searched.
8. Reviewer names (H4): Reviewer-<model>, made safe for Windows.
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH1_"))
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
WS = tmp / "ws"                       # stands in for DeskPilot_Working_Directory
PROJ_ROOT = WS / "projects"
PROJ_ROOT.mkdir(parents=True, exist_ok=True)
app.projects_root = lambda: PROJ_ROOT
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)
AG = WS / "Agents"                    # the owner's layout: Agents inside the working directory
REAL_DEFAULT = app.BASE_DIR / app.AGENT_WORKSPACE_DIR
real_before = sorted(p.name for p in REAL_DEFAULT.iterdir()) if REAL_DEFAULT.is_dir() else []

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

# ══ 1. the setting ═══════════════════════════════════════════════════════════════════════════
print("=== 1. the Agents folder setting ===")
P = app.agents_dir_problem
check("blank is fine (the default)", P("") == "")
check("a relative path is refused", "full path" in P("Agents"), P("Agents"))
check("a drive root is refused", "drive root" in P("C:\\"), P("C:\\"))
check("*** inside DeskPilot's own folder is refused (a reinstall wipes it) ***",
      "own folder" in P(str(app.BASE_DIR / "Agents")), P(str(app.BASE_DIR / "Agents")))
(tmp / "afile").write_text("x", encoding="utf-8")
check("a file is refused", "is a file" in P(str(tmp / "afile")), P(str(tmp / "afile")))
check("a folder in the working directory is fine", P(str(AG)) == "", P(str(AG)))

app.sync_agents_dir({"agents_dir": ""})
check("blank -> <app>\\_agents, as before", app.agent_workspace_root() == REAL_DEFAULT,
      app.agent_workspace_root())
app.sync_agents_dir({"agents_dir": "relative\\Agents"})
check("a refused value falls back to the default and keeps the reason",
      app.agent_workspace_root() == REAL_DEFAULT and "full path" in app._AGENTS_DIR_ERROR,
      (app.agent_workspace_root(), app._AGENTS_DIR_ERROR))
(AG / "Julie").mkdir(parents=True)
(AG / "Julie" / "owner_note.txt").write_text("mine", encoding="utf-8")
app.sync_agents_dir({"agents_dir": str(AG)})
check("*** a valid value moves the root there ***",
      str(app.agent_workspace_root()).lower() == str(AG.resolve()).lower() and
      not app._AGENTS_DIR_ERROR, app.agent_workspace_root())
check("*** the nine team folders exist ***",
      all((AG / n).is_dir() for n in app.AGENT_NAMES) and len(app.AGENT_NAMES) == 9,
      sorted(p.name for p in AG.iterdir()))
check("the team list is the owner's, in order",
      app.AGENT_NAMES == ("Julie", "Shawn", "Sydney", "Stretchy", "Ollie", "Lucie", "Freddy",
                          "Butter", "Kitty"))
check("making the folders deletes nothing already there",
      (AG / "Julie" / "owner_note.txt").read_text(encoding="utf-8") == "mine")
shutil.rmtree(str(AG / "Kitty"))
app.ensure_agent_name_dirs()
check("a missing team folder is recreated", (AG / "Kitty").is_dir())
(AG / "Julie" / "owner_note.txt").unlink()
transcripts_root = app.agent_transcript_root()
check("transcripts follow the setting (Agents\\_transcripts)",
      str(transcripts_root).lower() == str(AG.resolve() / "_transcripts").lower(), transcripts_root)
app.sync_agents_dir({"agents_dir": ""})
s2 = json.loads(json.dumps(seed))
s2["agents_dir"] = str(AG)
app.save_settings(s2)
check("save_settings applies it", str(app.agent_workspace_root()).lower() ==
      str(AG.resolve()).lower())
app.sync_agents_dir({"agents_dir": ""})
app.load_settings()
check("load_settings applies it (from the saved file)",
      str(app.agent_workspace_root()).lower() == str(AG.resolve()).lower(),
      app.agent_workspace_root())
check("agents_dir is a known setting, blank by default", app.DEFAULT_SETTINGS.get("agents_dir") == "")

# ══ app object ═══════════════════════════════════════════════════════════════════════════════
w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
w.settings["agents_dir"] = str(AG)
app._sync_active_file_workspace(w.settings)
app.sync_agents_dir(w.settings)
w.settings["agent_autowake"] = False
w.settings["agent_notify"] = False
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()


def resp(text="", tool_calls=None, usage=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=usage)


GATE = threading.Event()


class Client:
    """Replies 'done.' - or, for a task containing HOLD, waits for GATE first (a working agent)."""
    def __init__(self):
        self.chat = NS(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        msgs = kw.get("messages") or []
        if any("HOLD" in str(m.get("content") or "") for m in msgs if m.get("role") == "user"):
            GATE.wait(60)
        return resp("done.")


cl = Client()
w._get_client = lambda: cl
w._client_for = lambda *a, **k: cl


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


def put(rel, text, root=WS):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def settle():
    for j in list(w._agent_reg().values()):
        wait_until(lambda j=j: j.state not in ("running", "queued"), 30)


put("proj/app.py", "print(1)\n")
PROJ = str(WS / "proj")

# ══ 2/3. names and folders ═══════════════════════════════════════════════════════════════════
print("=== 2. team names ===")
chat("c1")
j1, a1 = hire("fix it", folder=PROJ)
check("*** the first agent is Julie ***", j1 is not None and j1.name == "Julie", a1)
wait_until(lambda: j1.state == "idle", 30)
check("*** Julie works in Agents\\Julie ***",
      str(j1.ws_path).lower() == str((AG / "Julie").resolve()).lower() or
      str(j1.ws_path).lower() == str(AG / "Julie").lower(), j1.ws_path)
check("the copy is there", (AG / "Julie" / "app.py").is_file())
check("the source record names the agent that owns the folder",
      app.agent_ws_owner(AG / "Julie") == j1.uid, app.agent_ws_owner(AG / "Julie"))
j2, a2 = hire("look", mode="read", name="kitty")
check("a requested team name is honoured, case-insensitively", j2 and j2.name == "Kitty", a2)
check("a read agent gets a name but makes no folder content",
      not any((AG / "Kitty").iterdir()))
j3, a3 = hire("look", mode="read", name="Bob the builder")
check("*** a name off the list is not used: the next free team name is ***",
      j3 and j3.name == "Shawn", a3)
check("... and the lead is told why", "agents are named from the team list" in a3, a3)
j4, a4 = hire("look", mode="read", name="Julie")
check("a busy team name gives the next free one, and says so",
      j4 and j4.name == "Sydney" and "who is busy" in a4, a4)
settle()
chat("c2")
j5, a5 = hire("look", mode="read")
check("*** names are shared across conversations (c2 gets Stretchy) ***",
      j5 and j5.name == "Stretchy", a5)
check("pick_name order", w._agent_pick_name("") == "Ollie")
settle()

# ══ 4. all nine busy ═════════════════════════════════════════════════════════════════════════
print("=== 4. all names busy ===")
GATE.clear()
chat("c3")
held = []
for k in range(4):                                     # Ollie, Lucie, Freddy, Butter: WORKING
    jj, aa = hire("HOLD %d" % k, mode="read")
    held.append(jj)
check("nine agents now hold all nine names",
      len(w._agent_names_busy()) == 9, sorted(w._agent_names_busy()))
check("the working ones are working",
      wait_until(lambda: all(h.state == "running" for h in held), 15),
      [h.state for h in held])
idle_order = sorted([j for j in w._agent_names_busy().values() if j.state == "idle"],
                    key=lambda j: j.idle_since)
oldest = idle_order[0]
j10, a10 = hire("look", mode="read")
check("*** a tenth hire retires the longest-idle agent (any chat) and takes its name ***",
      j10 is not None and j10.name == oldest.name and oldest.state == "retired", (a10,
                                                                                   oldest.name))
check("... and says who was retired", oldest.name in a10 and "retired" in a10, a10)
for j in [j for j in w._agent_names_busy().values() if j.state == "idle"]:
    w._agent_retire(j, "test")
check("the four working agents and the queued tenth hold names (a queued agent's name is busy)",
      len(w._agent_names_busy()) == 5 and getattr(j10, "state", "") == "queued",
      (sorted(w._agent_names_busy()), getattr(j10, "state", None)))
chat("c4")                                             # the other four, in another chat
for k in range(4):
    hire("HOLD c4 %d" % k, mode="read")
check("all nine names held by WORKING agents",
      len(w._agent_names_busy()) == 9 and
      all(j.state != "idle" for j in w._agent_names_busy().values()),
      {n: j.state for n, j in w._agent_names_busy().items()})
j11, a11 = hire("look", mode="read")
check("*** with nobody idle the hire is REFUSED, naming who holds each name ***",
      j11 is None and a11.startswith("ERROR: all 9 team names are in use") and "Julie" in a11
      and "running" in a11, a11)
GATE.set()
settle()
for j in list(w._agent_names_busy().values()):
    w._agent_retire(j, "test")

# ══ 5. parking ═══════════════════════════════════════════════════════════════════════════════
print("=== 5. reusing a name parks the old folder ===")
chat("c5")
check("Julie is free again", w._agent_pick_name("Julie") == "Julie")
old = j1                                               # retired above, folder still holds its copy
put("app.py", "print('julie one changed this')\n", AG / "Julie")
check("the old Julie's folder still holds its (changed) work",
      "julie one" in (AG / "Julie" / "app.py").read_text(encoding="utf-8"))
jn, an = hire("fix it again", folder=PROJ, name="Julie")
wait_until(lambda: jn.state == "idle", 30)
check("the new agent is Julie", jn.name == "Julie", an)
parked = list((AG / "_retired").glob("Julie-%s*" % old.uid))
check("*** the old Julie's work was PARKED in _retired\\Julie-<uid>, not deleted ***",
      len(parked) == 1 and "julie one" in (parked[0] / "app.py").read_text(encoding="utf-8"),
      [p.name for p in (AG / "_retired").iterdir()] if (AG / "_retired").is_dir() else "none")
check("the new Julie has a fresh copy, owned by her",
      app.agent_ws_owner(AG / "Julie") == jn.uid and
      (AG / "Julie" / "app.py").read_text(encoding="utf-8") == "print(1)\n")
w.chats["chats"]["c1"]  # the old agent belongs to c1
ws_old, _lb, err_old = w._agent_ws_of("c1", old.id)
check("*** applying the OLD Julie finds her parked copy - never the new Julie's work ***",
      not err_old and pathlib.Path(ws_old).resolve() == parked[0].resolve(), (ws_old, err_old))
ws_new, _lb2, err_new = w._agent_ws_of("c5", jn.id)
check("the new Julie's apply points at Agents\\Julie",
      not err_new and pathlib.Path(ws_new).resolve() == (AG / "Julie").resolve(), (ws_new, err_new))
check("a row's path that now belongs to another agent, with no parked copy, is refused",
      app.agent_ws_locate(str(AG / "Julie"), "deadbeef0000") == "")
check("a per-run folder from before H1 (no owner) is used as is",
      app.agent_ws_locate(str(WS / "proj"), "abc") == str(WS / "proj"))
check("a folder that is simply gone comes back unchanged (reported as before)",
      app.agent_ws_locate(str(AG / "nowhere"), "abc") == str(AG / "nowhere"))
row_old = {"id": old.uid, "workspace": str(AG / "Julie")}
check("a durable row of the old Julie also finds the parked copy",
      pathlib.Path(app.agent_ws_locate(row_old["workspace"], row_old["id"])).resolve() ==
      parked[0].resolve())

# ══ 6. pruning ═══════════════════════════════════════════════════════════════════════════════
print("=== 6. pruning ===")
(AG / "legacyrun1").mkdir()
(AG / "legacyrun2").mkdir()
app.prune_agent_workspaces(keep=0, protect=())
check("*** team folders are never pruned by age ***",
      all((AG / n).is_dir() for n in app.AGENT_NAMES))
check("old per-run folders still prune", not (AG / "legacyrun1").exists() and
      not (AG / "legacyrun2").exists())
check("the new Julie's work survives a prune", (AG / "Julie" / "app.py").is_file())
for k in range(6):
    d = AG / "_retired" / ("Freddy-%d" % k)
    d.mkdir(parents=True)
    os.utime(str(d), (time.time() - 1000 + k, time.time() - 1000 + k))
app._prune_retired(4)
left = sorted(p.name for p in (AG / "_retired").iterdir())
check("_retired keeps the newest 4", len(left) == 4 and "Freddy-0" not in left, left)

# ══ 7. searches and copies skip the Agents folder ════════════════════════════════════════════
print("=== 7. searches skip the Agents folder ===")
put("real/a.py", "NEEDLE-H1\n")
put("x.py", "NEEDLE-H1\n", AG / "Shawn")
r7 = w._tool_search_files(path=".", pattern="NEEDLE-H1")
check("*** a search of the working directory never enters Agents ***",
      r7.startswith("1 matches in 1 files") and "Agents/Shawn" not in r7.split("not searched")[0],
      r7)
check("... and names it as not searched", "not searched" in r7 and "Agents" in r7, r7)
r7b = w._tool_search_files(path="Agents", pattern="NEEDLE-H1")
check("Agents named as `path` is searched", r7b.startswith("1 matches in 1 files"), r7b)
walked = app._agent_walk(WS, [])
check("*** a filtered copy of the working directory leaves Agents out ***",
      walked and not any(k.lower().startswith("agents/") for k in walked),
      sorted(walked)[:20])
check("... but keeps the rest", "real/a.py" in walked)
check("an agent pointed INSIDE Agents is refused (an agent workspace, not a project)",
      "agent workspace" in app.agent_workspace_source("", str(AG / "Julie"))["error"])

# ══ 8. reviewer names ════════════════════════════════════════════════════════════════════════
print("=== 8. reviewer names ===")
R = app.reviewer_name
check("Reviewer-<model>", R("gpt-5") == "Reviewer-gpt-5", R("gpt-5"))
check("'/' and ':' become '-'", R("google/gemini-3.8-flash") == "Reviewer-google-gemini-3.8-flash"
      and R("qwen3:32b") == "Reviewer-qwen3-32b", (R("google/gemini-3.8-flash"), R("qwen3:32b")))
check("never longer than 60", len(R("x" * 200)) == 60)
check("blank model still gives a usable name", R("") == "Reviewer-model")
check("a reviewer name is not a team name", app.agent_name_canon(R("julie")) == "")

# ══ 9. restart keeps the name ════════════════════════════════════════════════════════════════
print("=== 9. restart ===")
chat("c9")
jr, ar = hire("look", mode="read", name="Lucie")
wait_until(lambda: jr.state == "idle", 30)
new, what = w._agent_restart("c9", job=jr, by="lead")
check("a restarted agent keeps its team name", new is not None and new.name == "Lucie", what)
settle()

check("the real <app>\\_agents folder was not touched",
      (sorted(p.name for p in REAL_DEFAULT.iterdir()) if REAL_DEFAULT.is_dir() else []) ==
      real_before)

for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
GATE.set()
app.sync_agents_dir({"agents_dir": ""})
print("\nAGENT DIRS (H1) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
