"""v1.2.146 (SOW 2026-12-06 H2): DeskPilot work copies from the owner's source folder.

Claims, each proved against the real app object:

1. Settings -> deskpilot_source_dir is validated: a full path to an existing folder that holds
   deskpilot.py, web_main.py and web_ui.html (missing ones are named), not inside the Agents
   folder, inside the File Workspace when one is set. Blank = the running app's folder. A refused
   value falls back with the reason kept; load_settings and save_settings both apply it.
2. An agent working on DeskPilot (no project, or `folder` naming the source folder) gets a copy
   of THAT folder - not of the running app - and the copy records it as its source.
3. The installed build (no source on disk): without the setting the agent is read-only and the
   reason says which setting fixes it; with the setting it gets a real copy and the lead is not
   told READ-ONLY.
4. apply_agent_changes writes back into the source folder, never into the running app; the stale
   check compares against the source folder.
5. A source folder that loses its files after it was set: the copy is refused, naming the setting.
6. The Agents folder may not sit inside the source folder.
"""
import hashlib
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


def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH2_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

REAL_SHA = sha(app.BASE_DIR / "deskpilot.py")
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
WS = tmp / "ws"                                   # stands in for DeskPilot_Working_Directory
PROJ_ROOT = WS / "projects"
PROJ_ROOT.mkdir(parents=True, exist_ok=True)
app.projects_root = lambda: PROJ_ROOT
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)
SRC = WS / "deskpilot_web"                        # the owner's working copy of the source
AG = WS / "Agents"


def put(rel, text, root=WS):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


for nm in app.AGENT_COPY_FILES:
    put(nm, "# SRC MARKER %s\nVALUE = 1\n" % nm, SRC)
put("test_fake.py", "print('suite')\n", SRC)
put("next/x.js", "1\n", SRC)
put("unrelated.txt", "not on the copy list\n", SRC)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

# ══ 1. the setting ═══════════════════════════════════════════════════════════════════════════
print("=== 1. the DeskPilot source folder setting ===")
app._sync_active_file_workspace({"file_workspace": str(WS)})
P = app.deskpilot_source_problem
check("blank is fine (the app's own folder)", P("") == "")
check("a relative path is refused", "full path" in P("deskpilot_web"), P("deskpilot_web"))
check("a missing folder is refused", "does not exist" in P(str(WS / "nope")), P(str(WS / "nope")))
put("a.txt", "x", WS / "half")
put("deskpilot.py", "x", WS / "half")
check("*** a folder without the source is refused, naming what is missing ***",
      "web_main.py, web_ui.html are missing" in P(str(WS / "half")), P(str(WS / "half")))
outside = tmp / "elsewhere"
for nm in app.SELF_SOURCE_REQUIRED:
    put(nm, "x", outside)
check("*** outside the File Workspace is refused (apply could not write back) ***",
      "outside the File Workspace" in P(str(outside)), P(str(outside)))
check("the owner's working copy is fine", P(str(SRC)) == "", P(str(SRC)))

app.sync_deskpilot_source({"deskpilot_source_dir": ""})
check("blank -> the running app's folder", app.agent_self_source() == app.BASE_DIR)
app.sync_deskpilot_source({"deskpilot_source_dir": str(WS / "half")})
check("a refused value falls back to the app's folder and keeps the reason",
      app.agent_self_source() == app.BASE_DIR and "missing" in app._SELF_SOURCE_ERROR,
      app._SELF_SOURCE_ERROR)
app.sync_deskpilot_source({"deskpilot_source_dir": str(SRC)})
check("*** a valid value is the source ***",
      str(app.agent_self_source()).lower() == str(SRC.resolve()).lower(), app.agent_self_source())
check("deskpilot_source_dir is a known setting, blank by default",
      app.DEFAULT_SETTINGS.get("deskpilot_source_dir") == "")
app.sync_deskpilot_source({})
s2 = json.loads(json.dumps(seed))
s2.update({"deskpilot_source_dir": str(SRC), "file_workspace": str(WS)})
app.save_settings(s2)
check("save_settings applies it", str(app.agent_self_source()).lower() == str(SRC.resolve()).lower())
app.sync_deskpilot_source({})
app.load_settings()
check("load_settings applies it (from the saved file)",
      str(app.agent_self_source()).lower() == str(SRC.resolve()).lower(), app.agent_self_source())

# ══ 6. Agents may not sit inside the source ══════════════════════════════════════════════════
print("=== 6. Agents folder vs the source folder ===")
check("*** an Agents folder inside the source folder is refused ***",
      "inside the DeskPilot source folder" in app.agents_dir_problem(str(SRC / "Agents")),
      app.agents_dir_problem(str(SRC / "Agents")))
check("Agents beside it (the owner's layout) is fine", app.agents_dir_problem(str(AG)) == "")
app.sync_agents_dir({"agents_dir": str(AG)})
for nm in app.SELF_SOURCE_REQUIRED:
    put(nm, "x", AG / "Julie")
check("*** a source folder inside the Agents folder is refused, even with the files ***",
      "inside the Agents folder" in P(str(AG / "Julie")), P(str(AG / "Julie")))
for nm in app.SELF_SOURCE_REQUIRED:
    (AG / "Julie" / nm).unlink()

# ══ app object ═══════════════════════════════════════════════════════════════════════════════
w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agents_dir": str(AG),
                   "deskpilot_source_dir": str(SRC), "agent_autowake": False,
                   "agent_notify": False})
w.settings.setdefault("tool_permissions", {})["apply_agent_changes"] = "allow"
app._sync_active_file_workspace(w.settings)
app.sync_deskpilot_source(w.settings)
app.sync_agents_dir(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()


def resp(text="", tool_calls=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=None)


class Client:
    def __init__(self):
        self.calls = []
        self.chat = NS(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        self.calls.append(kw)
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


def chat(cid, project=""):
    w.chats["chats"][cid] = {"title": cid, "messages": [{"role": "user", "content": "go"}],
                             "created": 0, "updated": 0}
    w.chats["order"].append(cid)
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._run_project = project
    w._run_temperature = None
    w._stop_event.clear()


def hire(task, **kw):
    w._delegate_calls_this_turn = 0
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    return (w._agent_reg()[ids[0]] if ids else None), ack


# ══ 2. the copy comes from the source folder ═════════════════════════════════════════════════
print("=== 2. DeskPilot work copies from the source folder ===")
chat("c1")
src_info = app.agent_workspace_source("", "")
check("no project -> the profile, rooted at the source folder",
      src_info["kind"] == "profile" and
      str(src_info["root"]).lower() == str(SRC.resolve()).lower(), src_info)
check("`folder` naming the source folder is DeskPilot work too",
      app.agent_workspace_source("", str(SRC))["kind"] == "profile")
check("`folder` naming the running app is still the profile",
      app.agent_workspace_source("", str(app.BASE_DIR))["kind"] == "profile")
check("the DeskPilot project key keeps the profile",
      app.agent_workspace_source("deskpilot", "")["kind"] == "profile")
j1, a1 = hire("Fix the parser in deskpilot.py.")
check("hired", j1 is not None, a1)
check("finishes", wait_until(lambda: j1.state == "idle", 60), j1.state)
wsp = pathlib.Path(j1.ws_path or "")
check("*** the copy is in Agents\\<Name> ***",
      j1.ws_path and wsp.resolve() == (AG / j1.name).resolve(), j1.ws_path)
check("*** deskpilot.py in the copy is the SOURCE FOLDER's, not the running app's ***",
      (wsp / "deskpilot.py").is_file() and
      (wsp / "deskpilot.py").read_text(encoding="utf-8").startswith("# SRC MARKER deskpilot.py"))
check("the suites and folders on the copy list come along",
      (wsp / "test_fake.py").is_file() and (wsp / "next" / "x.js").is_file())
check("files not on the copy list stay behind", not (wsp / "unrelated.txt").exists())
meta = app.agent_workspace_meta(str(wsp))
check("*** the copy records the source folder as its source ***",
      meta.get("kind") == "profile" and str(meta.get("source")).lower() ==
      str(SRC.resolve()).lower(), meta)
check("the agent's brief names its workspace",
      str(wsp) in str((cl.calls or [{}])[0].get("messages", [{}])[0].get("content", "")))

# ══ 4. apply goes back to the source folder ══════════════════════════════════════════════════
print("=== 4. apply writes back to the source folder ===")
(wsp / "deskpilot.py").write_text("# SRC MARKER deskpilot.py\nVALUE = 2\n", encoding="utf-8")
res = w._execute_tool("apply_agent_changes", {"id": j1.id})
check("*** apply writes into the source folder ***",
      "VALUE = 2" in (SRC / "deskpilot.py").read_text(encoding="utf-8") and "Applied 1" in res, res)
check("*** and never into the running app ***", sha(app.BASE_DIR / "deskpilot.py") == REAL_SHA)
j2, a2 = hire("Another fix.")
wait_until(lambda: j2.state == "idle", 60)
ws2 = pathlib.Path(j2.ws_path)
(ws2 / "web_main.py").write_text("# agent edit\n", encoding="utf-8")
put("web_main.py", "# the owner edited it meanwhile\n", SRC)
res2 = w._execute_tool("apply_agent_changes", {"id": j2.id})
check("*** the stale check compares against the source folder ***",
      "STALE" in res2 and "owner edited" in (SRC / "web_main.py").read_text(encoding="utf-8"),
      res2)

# ══ 3. the installed build ═══════════════════════════════════════════════════════════════════
print("=== 3. the installed build ===")
real_files = app.AGENT_COPY_FILES
app.AGENT_COPY_FILES = ("frozen_a.py", "frozen_b.py", "frozen_c.py")   # nothing on disk: frozen
try:
    app.sync_deskpilot_source({})
    why = app.agent_profile_readonly_reason()
    check("*** without the setting: read-only, and the reason names the setting ***",
          "inside the executable" in why and "DeskPilot source folder" in why, why)
    app.sync_deskpilot_source({"deskpilot_source_dir": str(WS / "half")})
    why2 = app.agent_profile_readonly_reason()
    check("a refused setting is named in the reason too",
          "was refused" in why2 and "missing" in why2, why2)
    for nm in app.AGENT_COPY_FILES:
        put(nm, "# frozen-sim %s\n" % nm, SRC)
    app.sync_deskpilot_source({"deskpilot_source_dir": str(SRC)})
    check("*** with the setting: not read-only ***", app.agent_profile_readonly_reason() == "")
    chat("c3")
    j3, a3 = hire("Edit the frozen app's source.")
    check("*** the lead is NOT told READ-ONLY ***", j3 is not None and "READ-ONLY" not in a3, a3)
    wait_until(lambda: j3.state == "idle", 60)
    check("*** and the agent really gets a copy of the source folder ***",
          j3.ws_path and (pathlib.Path(j3.ws_path) / "frozen_a.py").is_file(), j3.ws_path)
finally:
    app.AGENT_COPY_FILES = real_files

# ══ 5. files go missing after the setting was accepted ══════════════════════════════════════
print("=== 5. the source folder loses its files ===")
for nm in app.AGENT_COPY_FILES:
    if nm != "web_ui.html":
        (SRC / nm).unlink()
r5 = app.make_agent_workspace("missing1", {"kind": "profile", "root": str(SRC), "error": ""},
                              "Kitty")
check("*** the copy is refused, naming the setting's folder ***",
      r5["error"] and "source folder set in Settings" in r5["error"] and str(SRC) in r5["error"],
      r5)
check("... and leaves no copy behind",
      not (AG / "Kitty").exists() or not any((AG / "Kitty").iterdir()))

check("the running app's own deskpilot.py was never touched",
      sha(app.BASE_DIR / "deskpilot.py") == REAL_SHA)

for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
app.sync_deskpilot_source({})
app.sync_agents_dir({})
print("\nAGENT SELF SOURCE (H2) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
