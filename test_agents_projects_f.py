"""Agent-team SOW Batch F: real projects.

Claims, each proved against the real app object with a scripted engine:

1. Source selection (Â§5c, D8): no project or the DeskPilot project -> the self-development profile;
   a project folder that is a git repo -> a worktree; any other folder -> a filtered copy; a project
   with no folder is an ERROR, never a silent fall back to DeskPilot's own source.
2. The filtered copy leaves out dependency and build folders and what the root .gitignore ignores
   (negation honoured), leaves out an oversize file and SAYS so, and refuses (leaving no directory)
   when the project is over the size cap. A fresh copy diffs as unchanged.
3. An agent edits a non-DeskPilot git project in a worktree: `git worktree add -b
   deskpilot-agent/<uid> <path> HEAD` is run in the project, the agent edits there, the real
   project is untouched, the report lists the change and names apply_agent_changes.
   (This machine has no git, so a stand-in git records the commands and makes the checkout; a
   REAL-git section runs the same path wherever git is installed and prints SKIP otherwise.)
4. apply_agent_changes refuses a file changed in the real tree since the snapshot (stale base),
   still applies the others, is idempotent, needs the user's permission (modal), deletes only what
   it is told to, refuses while the agent is working, and works from the durable row once the live
   agent is gone.
5. Cleanup: removing a worktree workspace runs `worktree remove --force`, `branch -D` and
   `worktree prune`; the newest-N prune goes through the same path. git missing or failing falls
   back to a filtered copy with a note.
6. A read agent creates NO directory and never calls make_agent_workspace, gets no write tools and
   a read-only brief; restart keeps the mode.
7. delegate_task validates mode and folder (folder must pass the lead's own file guard).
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
import textwrap
import time
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agF_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

NS = types.SimpleNamespace
REAL_GIT_CMD = app.agent_git_cmd

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": ""})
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
AGROOT = tmp / "_agents"                     # never the real _agents folder
app.agent_workspace_root = lambda: AGROOT

WS = tmp / "ws"                              # the File Workspace
PROJ_ROOT = WS / "projects"
PROJ_ROOT.mkdir(parents=True, exist_ok=True)
app.projects_root = lambda: PROJ_ROOT
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
w.settings["agent_autowake"] = False
perms = w.settings.setdefault("tool_permissions", {})
perms.update({"write_local_file": "always", "edit_local_file": "always"})
MODAL = {"answer": False, "seen": []}


def _modal(name, args, decision=None):
    MODAL["seen"].append((name, w._permission_preview(name, args)))
    return MODAL["answer"]


w._ask_permission_modal = _modal
check("WebApp() built headlessly", w is not None)

# ---- a stand-in git (this machine has none) -------------------------------------------------
SHIM = tmp / "fakegit.py"
SHIM.write_text(textwrap.dedent(r'''
    import json, os, shutil, sys
    a = sys.argv[1:]
    cwd = os.getcwd()
    with open(os.environ["FAKEGIT_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"cwd": cwd, "argv": a}) + "\n")
    g = os.path.join(cwd, ".git")
    if a[:2] == ["worktree", "add"]:
        if os.environ.get("FAKEGIT_FAIL"):
            sys.stderr.write("fatal: invalid reference: HEAD\n"); sys.exit(128)
        if not os.path.isdir(g):
            sys.stderr.write("fatal: not a git repository\n"); sys.exit(128)
        br, path = a[3], a[4]
        shutil.copytree(cwd, path, ignore=shutil.ignore_patterns(".git"))
        with open(os.path.join(path, ".git"), "w") as f:
            f.write("gitdir: " + os.path.join(g, "worktrees", br.replace("/", "_")) + "\n")
        with open(os.path.join(g, "worktrees.txt"), "a") as f:
            f.write(path + "\t" + br + "\n")
        print("Preparing worktree (new branch '%s')" % br); sys.exit(0)
    if a[:2] == ["worktree", "remove"]:
        path = a[-1]
        shutil.rmtree(path, ignore_errors=True)
        wt = os.path.join(g, "worktrees.txt")
        if os.path.isfile(wt):
            keep = [l for l in open(wt).read().splitlines() if not l.startswith(path + "\t")]
            open(wt, "w").write("".join(k + "\n" for k in keep))
        sys.exit(0)
    if a[:2] == ["branch", "-D"]:
        with open(os.path.join(g, "deleted_branches.txt"), "a") as f:
            f.write(a[2] + "\n")
        sys.exit(0)
    if a[:2] == ["worktree", "prune"]:
        sys.exit(0)
    sys.exit(1)
''').lstrip(), encoding="utf-8")
GITLOG = tmp / "fakegit.log"
os.environ["FAKEGIT_LOG"] = str(GITLOG)
os.environ.pop("FAKEGIT_FAIL", None)
app.agent_git_cmd = lambda: [sys.executable, str(SHIM)]


def git_calls():
    if not GITLOG.is_file():
        return []
    return [json.loads(l) for l in GITLOG.read_text(encoding="utf-8").splitlines() if l.strip()]


# ---- the scripted engine ---------------------------------------------------------------------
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


def new_chat(title):
    cid = "c%d_%s" % (len(w.chats["chats"]) + 1, title)
    w.chats["chats"][cid] = {"title": title, "messages": [{"role": "user", "content": "go"}],
                             "created": 0, "updated": 0}
    w.chats["order"].append(cid)
    return cid


def as_lead(cid, project=""):
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._run_project = project
    w._run_temperature = None
    w._delegate_calls_this_turn = 0
    w._stop_event.clear()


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


def hire(task, **kw):
    w._delegate_calls_this_turn = 0
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    return (w._agent_reg()[ids[0]] if ids else None), ack


def tool_names(kw):
    return [t["function"]["name"] for t in (kw.get("tools") or [])]


def dirs_in(p):
    return sorted(d.name for d in p.iterdir() if d.is_dir()) if p.is_dir() else []


def make_project(name, files, git=False):
    root = PROJ_ROOT / name
    for rel, body in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body.encode("utf-8") if isinstance(body, str) else body)
    if git:
        (root / ".git").mkdir(parents=True, exist_ok=True)
        (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    return root


# â•â• 1. pins â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 1. pins ===")
names = list(app.TOOL_SCHEMAS)
# Batch G appended team_notes after it; the claim is "appended after everything before it".
check("apply_agent_changes is appended last (before Batch G's team_notes)",
      names.index("apply_agent_changes") == names.index("message_agent") + 1 and
      names[-1] == "team_notes" and names[-2] == "apply_agent_changes", names[-3:])
check("it asks first by default (it writes the user's real files)",
      app.DEFAULT_PERMS.get("apply_agent_changes") == "ask")
check("plan mode refuses it", "apply_agent_changes" not in app.PLAN_ALLOWED_TOOLS)
check("an agent can never call it",
      "apply_agent_changes" not in app.AGENT_ALLOWED_TOOLS | app.AGENT_WRITE_TOOLS)
check("it has a chip label", any(n == "apply_agent_changes" for n, _l in app.TOOLS))
dp = app.TOOL_SCHEMAS["delegate_task"]["function"]["parameters"]["properties"]
check("delegate_task takes mode (edit|read) and folder, top level and per task",
      dp["mode"].get("enum") == ["edit", "read"] and "folder" in dp and
      dp["tasks"]["items"]["properties"]["mode"].get("enum") == ["edit", "read"] and
      "folder" in dp["tasks"]["items"]["properties"])
check("the schema says read mode is for review/research",
      "review" in app.TOOL_SCHEMAS["delegate_task"]["function"]["description"])

# â•â• 2. source selection â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 2. where a workspace comes from ===")
plain = make_project("WebShop", {"index.js": "x\n"})
gitp = make_project("GitApp", {"a.py": "x\n"}, git=True)
S = app.agent_workspace_source
check("no project -> DeskPilot profile", S("", "")["kind"] == "profile")
check("the DeskPilot project -> profile (its folder holds the SOW, not the code)",
      S("deskpilot")["kind"] == "profile" and S("DeskPilot")["kind"] == "profile")
check("a plain project folder -> filtered copy",
      S("WebShop") == {"kind": "copy", "root": str(plain.resolve()), "error": ""}, S("WebShop"))
check("a git project folder -> worktree", S("GitApp")["kind"] == "git", S("GitApp"))
miss = S("NoSuchProject")
check("*** a project with no folder is an ERROR, not DeskPilot's source ***",
      miss["kind"] == "" and "has no folder" in miss["error"], miss)
check("an explicit folder wins over the project", S("WebShop", str(gitp))["kind"] == "git")
check("a folder that is BASE_DIR is the profile", S("", str(app.BASE_DIR))["kind"] == "profile")
AGROOT.mkdir(parents=True, exist_ok=True)
(AGROOT / "zzz").mkdir(exist_ok=True)
check("an agent workspace is not a project", "agent workspace" in S("", str(AGROOT / "zzz"))["error"])
shutil.rmtree(AGROOT / "zzz", ignore_errors=True)

# â•â• 3. the filtered copy â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 3. filtered copy ===")
fproj = make_project("Filtered", {
    "src/app.py": "def f():\n    return 1\n",
    "README.md": "readme\n",
    ".gitignore": "secret.txt\n*.tmp\n!keep.tmp\n/local/\nlogs/\n",
    "secret.txt": "s\n", "a.tmp": "t\n", "keep.tmp": "k\n",
    "local/x.txt": "l\n", "sub/local/y.txt": "kept: /local/ is anchored\n",
    "deep/logs/z.txt": "z\n",
    "node_modules/pkg/index.js": "n\n", ".venv/lib.py": "v\n", "build/out.bin": "b\n",
    "Node_Modules/case.js": "case-insensitive\n", "__pycache__/m.pyc": "p\n", "x.pyc": "p\n",
    "big.dat": "B" * 5000,
})
app.AGENT_PROJECT_FILE_MAX_MB = 0.002          # 2,000 bytes: big.dat (5,000) is left out
src = S("Filtered")
r = app.make_agent_workspace("copy1", src)
cp = pathlib.Path(r["path"]) if r["path"] else None
got = sorted(app.agent_workspace_files(cp, "copy")) if cp else []
check("the copy is made", r["error"] == "" and r["kind"] == "copy" and cp and cp.is_dir(), r)
check("it holds the source, the .gitignore and the negated file",
      {"src/app.py", "README.md", ".gitignore", "keep.tmp", "sub/local/y.txt"} <= set(got), got)
for gone in ("secret.txt", "a.tmp", "local/x.txt", "deep/logs/z.txt", "node_modules/pkg/index.js",
             ".venv/lib.py", "build/out.bin", "Node_Modules/case.js", "__pycache__/m.pyc", "x.pyc"):
    check("left out: %s" % gone, cp is not None and not (cp / gone).exists())
check("an oversize file is left out AND the note says so",
      cp is not None and not (cp / "big.dat").exists() and "big.dat" in r["note"], r["note"])
meta = app.agent_workspace_meta(r["path"])
check("the workspace records its source (and, since H1, the agent that owns it)",
      meta == {"kind": "copy", "source": str(fproj.resolve()), "agent": "copy1"}, meta)
man = json.loads((cp / app.AGENT_MANIFEST_NAME).read_text(encoding="utf-8")) if cp else {}
check("the manifest covers exactly the copied files", sorted(man) == got, (sorted(man), got))
d0 = app.agent_workspace_diff(r["path"])
check("a fresh copy diffs as unchanged",
      not (d0["changed"] or d0["added"] or d0["deleted"] or d0["error"]), d0)
app.AGENT_PROJECT_FILE_MAX_MB = 20
app.AGENT_PROJECT_COPY_MAX_MB = 0.00001         # 10 bytes
before = dirs_in(AGROOT)
r2 = app.make_agent_workspace("copy2", src)
check("over the size cap: refused with a reason, and NO directory is left",
      r2["path"] == "" and "MB" in r2["error"] and dirs_in(AGROOT) == before, (r2, dirs_in(AGROOT)))
app.AGENT_PROJECT_COPY_MAX_MB = 200
app.agent_workspace_remove(r["path"])

# â•â• 4. an agent edits a non-DeskPilot git project in a worktree â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 4. worktree agent ===")
APP0 = "def total(xs):\n    return sum(xs) + 1\n"
UTIL0 = "def util():\n    return 'u'\n"
wproj = make_project("Shop", {"src/app.py": APP0, "src/util.py": UTIL0, "README.md": "shop\n",
                              ".gitignore": "*.log\n"}, git=True)
GITLOG.write_text("", encoding="utf-8")
cid = new_chat("shop")
as_lead(cid, "Shop")
cl = use(Client([
    resp("", [tcall("t1", "edit_local_file", {"path": "src/app.py", "edits": [
        {"old_text": "return sum(xs) + 1", "new_text": "return sum(xs)"}]})]),
    resp("", [tcall("t2", "write_local_file", {"path": "src/test_app.py",
                                               "content": "assert True\n"})]),
    resp("", [tcall("t3", "edit_local_file", {"path": "src/util.py", "edits": [
        {"old_text": "'u'", "new_text": "'U'"}]})]),
    resp("Fixed the off-by-one in total(); added a test; util returns 'U'."),
]))
job, ack = hire("Fix the off-by-one in src/app.py total().", name="fixer")
check("hired", job is not None, ack)
check("it finishes", wait_until(lambda: job.state == "idle", 30), job.state if job else None)
wsp = pathlib.Path(job.ws_path) if job and job.ws_path else None
calls = git_calls()
add = [c for c in calls if c["argv"][:2] == ["worktree", "add"]]
check("*** `git worktree add -b deskpilot-agent/<uid> <path> HEAD` ran IN the project ***",
      len(add) == 1 and add[0]["argv"] == ["worktree", "add", "-b",
                                            "deskpilot-agent/" + job.uid, str(wsp), "HEAD"]
      and pathlib.Path(add[0]["cwd"]).resolve() == wproj.resolve(), calls)
check("the workspace is a worktree of the project",
      wsp is not None and app.agent_workspace_meta(str(wsp)) ==
      {"kind": "git", "source": str(wproj.resolve()), "branch": "deskpilot-agent/" + job.uid,
       "agent": job.uid})
brief = cl.calls[0]["messages"][0]["content"] if cl.calls else ""
check("the brief says project, worktree, throwaway branch, HEAD, apply_agent_changes",
      all(s in brief for s in ("PROJECT, not on DeskPilot", "git worktree", "deskpilot-agent/",
                               "HEAD", "apply_agent_changes")), brief[-900:])
check("an edit agent has the write tools",
      {"write_local_file", "edit_local_file", "run_shell"} <= set(tool_names(cl.calls[0])))
check("the agent's edits landed in the worktree",
      wsp is not None and "return sum(xs)\n" in (wsp / "src/app.py").read_text(encoding="utf-8")
      and (wsp / "src/test_app.py").is_file())
check("*** the REAL project is untouched ***",
      (wproj / "src/app.py").read_text(encoding="utf-8") == APP0 and
      not (wproj / "src/test_app.py").exists())
rep = job.report_text
check("the report lists the changes and names apply_agent_changes(id=...)",
      "src/app.py" in rep and "src/test_app.py" in rep and
      'apply_agent_changes(id="%s")' % job.id in rep, rep[-800:])
check("the .git pointer file and the source record are not 'changes'",
      ".git" not in re.findall(r"^## (\S+)", rep, re.M) and app.AGENT_SOURCE_NAME not in rep)

# â•â• 5. apply â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 5. apply_agent_changes ===")
# the user edits app.py in the real tree AFTER the agent's snapshot
USER_APP = APP0 + "# the user's own edit\n"
(wproj / "src/app.py").write_bytes(USER_APP.encode("utf-8"))
plan = app.agent_apply_plan(str(wsp))
check("the plan refuses app.py as STALE and would write the other two",
      [r for r, _w in plan["refused"]] == ["src/app.py"] and
      plan["refused"][0][1].startswith("STALE BASE") and
      sorted(r for r, _k, _s in plan["writes"]) == ["src/test_app.py", "src/util.py"], plan)
MODAL["answer"], MODAL["seen"] = False, []
res = w._execute_tool("apply_agent_changes", {"id": job.id})
check("*** permission is asked, and a NO writes nothing ***",
      MODAL["seen"] and MODAL["seen"][0][0] == "apply_agent_changes" and
      not (wproj / "src/test_app.py").exists() and
      (wproj / "src/util.py").read_text(encoding="utf-8") == UTIL0, (res, MODAL["seen"]))
pv = MODAL["seen"][0][1] if MODAL["seen"] else ""
check("the modal lists the target, each file, and the refusal",
      str(wproj.resolve()) in pv and "src/util.py" in pv and "src/test_app.py" in pv and
      "refused src/app.py" in pv, pv)
MODAL["answer"] = True
res = w._execute_tool("apply_agent_changes", {"id": job.id})
check("*** a stale file is REFUSED: the user's edit survives ***",
      (wproj / "src/app.py").read_text(encoding="utf-8") == USER_APP and
      "REFUSED" in res and "src/app.py: STALE BASE" in res, res)
check("the other files ARE applied, byte for byte",
      (wproj / "src/util.py").read_bytes() == (wsp / "src/util.py").read_bytes() and
      (wproj / "src/test_app.py").read_bytes() == (wsp / "src/test_app.py").read_bytes(), res)
check("the result says how many were applied", "Applied 2 file(s)" in res, res)
res2 = w._execute_tool("apply_agent_changes", {"id": job.id})
check("applying twice is harmless: identical files are skipped",
      "already applied" in res2 and "Applied NOTHING" in res2, res2)
# the user reverts their own edit: the base matches again, so app.py now applies
(wproj / "src/app.py").write_bytes(APP0.encode("utf-8"))
res3 = w._execute_tool("apply_agent_changes", {"id": job.name, "files": ["src/app.py"]})  # H1
check("once the real file matches the snapshot again, it applies (by name, via `files`)",
      (wproj / "src/app.py").read_text(encoding="utf-8").endswith("return sum(xs)\n") and
      "Applied 1 file(s)" in res3, res3)
res4 = w._execute_tool("apply_agent_changes", {"id": job.id, "files": ["nope.py"]})
check("a file the agent did not change is refused by name", "nope.py: the agent did not change" in res4,
      res4)
# a working agent cannot be applied
with w._agent_lock:
    job.state = "running"
res5 = w._tool_apply_agent_changes(id=job.id)
with w._agent_lock:
    job.state = "idle"
check("an agent still working is refused (its files may be half-written)",
      res5.startswith("ERROR") and "still running" in res5, res5)
# a child can never apply
res6 = w._tool_apply_agent_changes(id="")
check("no id -> a clear error", res6.startswith("ERROR") and "name the agent" in res6, res6)
# deletions: only when named
(wsp / "README.md").unlink()
p_del = app.agent_apply_plan(str(wsp))
check("a file the agent deleted is NOT deleted unless named",
      p_del["deletes"] == [] and any(r == "README.md" and "name it" in why
                                     for r, why in p_del["skipped"]), p_del)
res7 = w._execute_tool("apply_agent_changes", {"id": job.id, "files": ["README.md"]})
check("named, it is deleted in the real tree", not (wproj / "README.md").exists() and
      "README.md (deleted)" in res7, res7)
# the agent window's Changes tab and the user's own Apply
(wsp / "src/util.py").write_bytes(b"def util():\n    return 'ui'\n")   # real util moved on: stale
(wsp / "src/extra.py").write_bytes(b"X = 1\n")
ch = w._panel_agent_changes(cid, job.uid)
st = {f["rel"]: f["status"] for f in ch.get("files") or []}
check("Changes lists each file with what an apply would do",
      ch.get("ok") and st.get("src/extra.py") == "ready" and
      st.get("src/util.py", "").startswith("refused: STALE") and ch.get("ready") == 1 and
      any(f["rel"] == "src/extra.py" and "X = 1" in f["diff"] for f in ch["files"]), ch)
other = new_chat("other")
ch2 = w._panel_agent_changes(other, job.uid)
check("another conversation cannot read this agent's changes",
      not ch2.get("ok") and "no agent" in ch2.get("note", ""), ch2)
ap2 = w._panel_agent_apply(other, job.uid, None)
check("...nor apply them", not ap2.get("ok") and not (wproj / "src/extra.py").exists(), ap2)
with w._agent_lock:
    job.events[:] = []
ap = w._panel_agent_apply(cid, job.uid, None)
check("the user's Apply writes the ready file and refuses the stale one",
      ap.get("ok") and (wproj / "src/extra.py").read_bytes() == b"X = 1\n" and
      b"'ui'" not in (wproj / "src/util.py").read_bytes() and ap.get("applied") == ["src/extra.py (added)"],
      ap)
check("the lead is told the user applied it (team inbox)",
      any(e.get("kind") == "applied" and "src/extra.py" in e.get("text", "") for e in job.events),
      job.events)
as_lead(cid, "Shop")
html = (HERE / "web_ui.html").read_text(encoding="utf-8")
wm = (HERE / "web_main.py").read_text(encoding="utf-8")
check("the page has the Changes control, view and Apply, wired to the bridge",
      'data-chg="1"' in html and "function agentChangesHtml" in html and 'data-apply="*"' in html
      and 'call("panel_agent_changes"' in html and 'call("panel_agent_apply"' in html and
      "window.confirm(" in html.split("function agentApply", 1)[-1][:800] and
      "def panel_agent_changes" in wm and "def panel_agent_apply" in wm)
check("a deletion is never in Apply-all: it has its own button",
      "Delete it too" in html and 'f.kind === \'deleted\'' in html)
# Revert covers an apply: the checkpoint holds the pre-apply bytes
check("applies are checkpointed like any write (Revert undoes them)",
      wait_until(lambda: bool(w._cp_done), 5) and
      any(str(wproj.resolve() / "src" / "util.py") in k for k in w._cp_done), list(w._cp_done)[:3])
# from the durable row, once the live agent is gone (an app restart)
row = next((x for x in w.chats["chats"][cid].get("agents") or [] if x.get("id") == job.uid), None)
check("the agent's row records its workspace", row is not None and row.get("workspace") == str(wsp),
      row)
check("the row records mode and folder for a restart",
      row is not None and row.get("mode") == "edit" and row.get("folder") == "", row)
(wsp / "src/util.py").write_bytes(b"def util():\n    return 'row'\n")
(wproj / "src/util.py").write_bytes(UTIL0.encode("utf-8"))
with w._agent_lock:
    w._agent_reg().pop(job.id, None)
res8 = w._execute_tool("apply_agent_changes", {"id": job.uid, "files": ["src/util.py"]})
check("*** with no live agent, the durable row still applies while the workspace exists ***",
      "return 'row'" in (wproj / "src/util.py").read_text(encoding="utf-8") and
      "Applied 1 file(s)" in res8, res8)

# â•â• 6. cleanup â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 6. worktree cleanup ===")
GITLOG.write_text("", encoding="utf-8")
gone = app.agent_workspace_remove(str(wsp))
c = [x["argv"] for x in git_calls()]
check("*** removal unregisters the worktree, deletes its branch, prunes ***",
      gone and not wsp.exists() and
      ["worktree", "remove", "--force", str(wsp)] in c and
      ["branch", "-D", "deskpilot-agent/" + job.uid] in c and ["worktree", "prune"] in c and
      c.index(["worktree", "remove", "--force", str(wsp)]) <
      c.index(["branch", "-D", "deskpilot-agent/" + job.uid]), c)
check("the repo no longer lists it",
      str(wsp) not in (wproj / ".git" / "worktrees.txt").read_text(encoding="utf-8"))
r_a = app.make_agent_workspace("prune1", S("Shop"))
time.sleep(0.05)
r_b = app.make_agent_workspace("prune2", S("Shop"))
GITLOG.write_text("", encoding="utf-8")
n = app.prune_agent_workspaces(keep=1)
c = [x["argv"] for x in git_calls()]
check("the newest-N prune removes an old worktree the same way",
      n >= 1 and not pathlib.Path(r_a["path"]).exists() and pathlib.Path(r_b["path"]).exists() and
      ["worktree", "remove", "--force", r_a["path"]] in c, (n, c))
app.agent_workspace_remove(r_b["path"])
os.environ["FAKEGIT_FAIL"] = "1"
r_f = app.make_agent_workspace("fall1", S("Shop"))
os.environ.pop("FAKEGIT_FAIL", None)
check("worktree add failing -> a filtered copy, and the note says why",
      r_f["kind"] == "copy" and "git worktree was not possible" in r_f["note"] and
      "invalid reference" in r_f["note"] and pathlib.Path(r_f["path"], "src/app.py").is_file() and
      not pathlib.Path(r_f["path"], ".git").exists(), r_f)
app.agent_workspace_remove(r_f["path"])
app.agent_git_cmd = lambda: []
r_n = app.make_agent_workspace("fall2", S("Shop"))
app.agent_git_cmd = lambda: [sys.executable, str(SHIM)]
check("git not installed -> a filtered copy that says so",
      r_n["kind"] == "copy" and "git is not installed" in r_n["note"], r_n)
app.agent_workspace_remove(r_n["path"])

# â•â• 7. read mode â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 7. read agents ===")
made = []
_orig_make = app.make_agent_workspace


def _spy(*a, **k):
    made.append(a)
    return _orig_make(*a, **k)


app.make_agent_workspace = _spy
before = dirs_in(AGROOT)
cid2 = new_chat("review")
as_lead(cid2, "Shop")
cl2 = use(Client([resp("Reviewed: total() is fine.")]))
rj, ack2 = hire("Review src/app.py in the Shop project.", mode="read", name="rev")
check("the ack says read-only", "(read-only: no workspace)" in ack2, ack2)
check("it finishes", wait_until(lambda: rj.state == "idle", 20), rj.state)
check("*** a read agent creates NO directory ***", dirs_in(AGROOT) == before,
      (before, dirs_in(AGROOT)))
check("and never asks for a workspace (it starts at once)", made == [], made)
check("no write tools", not ({"write_local_file", "edit_local_file", "run_shell",
                             "run_javascript"} & set(tool_names(cl2.calls[0]))),
      tool_names(cl2.calls[0]))
check("its brief says read-only", "Read-only task" in cl2.calls[0]["messages"][0]["content"])
check("its report has no Changes section", "# Changes" not in rj.report_text, rj.report_text)
check("apply on a read agent is refused plainly",
      "read-only agent changes nothing" in w._tool_apply_agent_changes(id=rj.id))
cl3 = use(Client([resp("Reviewed again.")]))
new, txt = w._agent_restart(cid2, job=rj)
check("a restart keeps read mode", new is not None and new.ctx.mode == "read", txt)
wait_until(lambda: new.state == "idle", 20)
check("...and still makes no directory", dirs_in(AGROOT) == before)
app.make_agent_workspace = _orig_make

# a project with no folder: the agent degrades to read-only, never DeskPilot's source
cid3 = new_chat("ghost")
as_lead(cid3, "GhostProject")
cl4 = use(Client([resp("Could not edit: no project folder.")]))
gj, _a = hire("Fix the ghost project.")
wait_until(lambda: gj.state == "idle", 20)
b4 = cl4.calls[0]["messages"][0]["content"] if cl4.calls else ""
check("*** a project with no folder: no workspace, and the brief says why ***",
      gj.ws_path == "" and "has no folder" in b4 and
      "write_local_file" not in tool_names(cl4.calls[0]) and dirs_in(AGROOT) == before, b4[-400:])

# â•â• 8. delegate_task validation â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 8. validation ===")
as_lead(cid2, "Shop")
e1 = w._tool_delegate_task(task="x", mode="write")
check("an unknown mode is refused", e1.startswith("ERROR") and "mode must be" in e1, e1)
e2 = w._tool_delegate_task(task="x", folder=str(WS / "nope"))
check("a folder that does not exist is refused", e2.startswith("ERROR") and "does not exist" in e2,
      e2)
outside = tmp / "outside"
outside.mkdir(exist_ok=True)
e3 = w._tool_delegate_task(task="x", folder=str(outside))
check("a folder outside the File Workspace is refused (the lead's own guard)",
      e3.startswith("ERROR") and "not allowed" in e3, e3)
e4 = w._tool_delegate_task(tasks=[{"task": "a"}, {"task": "b", "mode": "bogus"}])
check("a bad mode inside tasks names the item", e4.startswith("ERROR: tasks[1]"), e4)

# â•â• 9. real git (only where git is installed) â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
print("=== 9. real git ===")
app.agent_git_cmd = REAL_GIT_CMD
if not REAL_GIT_CMD():
    print("SKIP real git: git is not installed on this machine (sections 4-6 used a stand-in)")
else:
    rg = PROJ_ROOT / "RealRepo"
    (rg / "src").mkdir(parents=True, exist_ok=True)
    (rg / "src" / "m.py").write_text("x = 1\n", encoding="utf-8")
    g = REAL_GIT_CMD()

    def G(*a):
        return subprocess.run(g + list(a), cwd=str(rg), capture_output=True, text=True)
    G("init", "-q")
    G("add", ".")
    G("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init")
    rr = app.make_agent_workspace("real1", app.agent_workspace_source("RealRepo"))
    check("real git: a worktree is made", rr["kind"] == "git" and rr["error"] == "", rr)
    if rr["path"]:
        p = pathlib.Path(rr["path"])
        (p / "src" / "m.py").write_text("x = 2\n", encoding="utf-8")
        d = app.agent_workspace_diff(rr["path"])
        check("real git: the edit diffs against the project",
              [c_[0] for c_ in d["changed"]] == ["src/m.py"] and not d["added"], d)
        pl = app.agent_apply_plan(rr["path"])
        check("real git: apply plans the file", [x[0] for x in pl["writes"]] == ["src/m.py"], pl)
        app.agent_workspace_remove(rr["path"])
        lst = G("worktree", "list").stdout
        br = G("branch", "--list", "deskpilot-agent/*").stdout
        check("real git: removal leaves no worktree and no branch",
              not p.exists() and rr["path"] not in lst and not br.strip(), (lst, br))

print("\n%d passed, %d failed" % (ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
