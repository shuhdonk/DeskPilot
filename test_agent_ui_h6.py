"""v1.2.146 (SOW 2026-12-06 H6): the agent team's UI and settings.

Claims, proved against the real code (and the real pages in Chromium where one is present):

1. Settings -> Agent team has "Agents folder" and "DeskPilot source folder" (each a folder field
   with Browse) and the two review switches. Each folder gets a LIVE check judged against what
   is on screen - green with what it will do, red with why - and Save refuses a bad folder
   inline under its field (the app would otherwise fall back silently). The check never leaves
   the app's folder settings changed.
2. The Agents tab: every row shows its folder (the team name; a click opens it in Explorer, also
   for a finished agent, contained to this conversation) and a review badge ("reviewing…",
   "N findings", "clean", "· 1 reviewer").
3. The agent window gains a Review section: the reviewers listed UNDER the agent (not as team
   members), each with what it found and its own bill, then the findings. The Report box shows
   the agent's own words; copy still copies the whole report. While a review runs the window
   keeps polling, and fetches the report again when it ends. The pop-out window shows it too.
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agH6_"))
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")    # chromium is found through it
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
SRC = WS / "deskpilot_web"
SRC.mkdir(parents=True)
for n in app.SELF_SOURCE_REQUIRED:
    (SRC / n).write_text("# %s\n" % n, encoding="utf-8")
PROJ = WS / "shop"
PROJ.mkdir()
(PROJ / "app.py").write_text("def total(xs):\n    return sum(xs) - 1\n", encoding="utf-8")
app._sync_active_file_workspace({"file_workspace": str(WS)})

# ══ 1. the folder checks (pure, against the values on screen) ════════════════════════════════
print("=== 1. folder checks ===")
R = app.agent_folder_report
before = (app._AGENTS_DIR_OVERRIDE, app._SELF_SOURCE_OVERRIDE, app._ACTIVE_FILE_WORKSPACE)
r = R({"agents_dir": str(AG), "deskpilot_source_dir": str(SRC), "file_workspace": str(WS)})
check("*** good folders: no error, and each says what it will do ***",
      not r["agents_dir"]["error"] and not r["deskpilot_source_dir"]["error"] and
      "agents work in" in r["agents_dir"]["ok"] and "made on Save" in r["agents_dir"]["ok"] and
      "holds deskpilot.py" in r["deskpilot_source_dir"]["ok"], r)
check("*** the check leaves the app's folder settings exactly as they were ***",
      (app._AGENTS_DIR_OVERRIDE, app._SELF_SOURCE_OVERRIDE, app._ACTIVE_FILE_WORKSPACE) == before)
check("a relative Agents folder is refused, saying why",
      "full path" in R({"agents_dir": "Agents"})["agents_dir"]["error"])
check("an Agents folder inside the app (a reinstall wipes it) is refused",
      "inside DeskPilot's own folder" in R({"agents_dir": str(app.BASE_DIR / "x")})
      ["agents_dir"]["error"])
bad = WS / "notsrc"
bad.mkdir()
(bad / "deskpilot.py").write_text("x", encoding="utf-8")
check("*** a source folder missing files names what is missing ***",
      "web_main.py, web_ui.html are missing" in R({"deskpilot_source_dir": str(bad),
                                                  "file_workspace": str(WS)})
      ["deskpilot_source_dir"]["error"])
check("*** the source inside the Agents folder ON SCREEN is refused (not the saved one) ***",
      "inside the Agents folder" in R({"agents_dir": str(WS), "deskpilot_source_dir": str(SRC),
                                       "file_workspace": str(WS)})["deskpilot_source_dir"]
      ["error"])
check("the Agents folder inside the source ON SCREEN is refused",
      "inside the DeskPilot source folder" in R({"agents_dir": str(SRC / "Agents"),
                                                 "deskpilot_source_dir": str(SRC),
                                                 "file_workspace": str(WS)})["agents_dir"]
      ["error"])
check("the source outside the File Workspace ON SCREEN is refused",
      "outside the File Workspace" in R({"deskpilot_source_dir": str(SRC),
                                         "file_workspace": str(PROJ)})["deskpilot_source_dir"]
      ["error"])
r = R({})
check("blank folders: no error, and each says where agents will work instead",
      not r["agents_dir"]["error"] and "reinstall wipes it" in r["agents_dir"]["ok"] and
      "running app's own folder" in r["deskpilot_source_dir"]["ok"], r)
check("... and still nothing changed", (app._AGENTS_DIR_OVERRIDE, app._SELF_SOURCE_OVERRIDE,
                                        app._ACTIVE_FILE_WORKSPACE) == before)

# ══ 1b. the settings window: schema, save, live-check bridge ═════════════════════════════════
print("=== 1b. the settings window ===")
import settings_schema as ss                                     # noqa: E402
import settings_window as sw                                     # noqa: E402
sec = next(s for s in ss.SECTIONS if s["id"] == "agentteam")
fk = {f["key"]: f for f in sec["fields"]}
check("*** Agent team has the two folders (Browse fields) and the two review switches ***",
      fk.get("agents_dir", {}).get("type") == "path" and
      fk.get("deskpilot_source_dir", {}).get("type") == "path" and
      fk.get("agent_review", {}).get("type") == "bool" and
      fk.get("agent_review_consultant", {}).get("type") == "bool", list(fk))
check("both folder fields carry the live check", fk["agents_dir"].get("check") and
      fk["deskpilot_source_dir"].get("check"))
check("the review switches default ON, like the app",
      fk["agent_review"]["default"] is True and fk["agent_review_consultant"]["default"] is True
      and app.DEFAULT_SETTINGS["agent_review"] is True)
check("the consultant switch says the code is SENT to the consultant's provider",
      "SENDS THE CHANGED CODE" in fk["agent_review_consultant"]["help"])
pay = ss.build_payload({"agents_dir": str(AG)})
check("the form is filled from the settings", pay["values"]["agents_dir"] == str(AG) and
      pay["values"]["agent_review"] is True)
SP = tmp / "sw_settings.json"
SP.write_text(json.dumps(seed), encoding="utf-8")
api = sw.Api(None, json.loads(json.dumps(seed, )) | {"file_workspace": str(WS)}, SP)
res = api.save({"agents_dir": "relative\\Agents"})
check("*** Save refuses a bad Agents folder, inline under the field ***",
      res.get("ok") is False and "full path" in str((res.get("errors") or {}).get("agents_dir")),
      res)
check("... and nothing was written", "relative" not in SP.read_text(encoding="utf-8"))
res = api.save({"deskpilot_source_dir": str(bad)})
check("Save refuses a source folder missing files",
      res.get("ok") is False and "missing" in str((res.get("errors") or {})
                                                  .get("deskpilot_source_dir")), res)
res = api.save({"agents_dir": str(AG), "deskpilot_source_dir": str(SRC),
                "agent_review": False, "agent_review_consultant": False})
saved = json.loads(SP.read_text(encoding="utf-8"))
check("*** good values save ***", res.get("ok") is True and saved.get("agents_dir") == str(AG)
      and saved.get("deskpilot_source_dir") == str(SRC) and saved.get("agent_review") is False
      and saved.get("agent_review_consultant") is False, (res, {k: saved.get(k) for k in
                                                                ("agents_dir", "agent_review")}))
check("*** ... and the 9 team folders were made on Save ***",
      all((AG / n).is_dir() for n in app.AGENT_NAMES), sorted(p.name for p in AG.glob("*")))
cf = api.check_folders({"agents_dir": "rel", "deskpilot_source_dir": str(SRC)})
check("the live-check bridge judges what is on screen",
      "full path" in cf["agents_dir"]["error"] and not cf["deskpilot_source_dir"]["error"], cf)
app.sync_agents_dir({})
app.sync_deskpilot_source({})

# ══ 2/3. rows and the window's data ══════════════════════════════════════════════════════════
print("=== 2. badges and the review view (pure) ===")
B_ = app.review_badge
check("badges", B_({"state": "reviewing"}) == "reviewing…" and
      B_({"state": "done", "findings": 2, "reviewers": ["a", "b"]}) == "2 findings" and
      B_({"state": "done", "findings": 1, "reviewers": ["a", "b"]}) == "1 finding" and
      B_({"state": "done", "findings": 0, "reviewers": ["a"]}) == "clean · 1 reviewer" and
      B_(None) == "")
REP = ("Fixed total().\n\n# Review (round 1) - the reviewers only report; nothing was changed\n"
       "\n## Reviewer-m (the main AI's model) - 1 finding(s): 1 bug, 0 risk, 0 nit\n"
       "- [bug] app.py:2 - off\n\n## Reviewer-g (the consultant) - FAILED: ConnectionError: down\n"
       "\nYou decide: ...")
V = app.review_view({"state": "done", "round": 1, "findings": 1,
                     "reviewers": ["Reviewer-m", "Reviewer-g"], "failed": ["Reviewer-g"],
                     "bill": [{"name": "Reviewer-m", "tok_in": 1200, "tok_out": 80, "cost": 0.002},
                              {"name": "Reviewer-g", "tok_in": 0, "tok_out": 0, "cost": 0}],
                     "note": ""}, REP)
check("*** the view lists each reviewer with what it found and its own bill ***",
      V["reviewers"][0]["name"] == "Reviewer-m" and V["reviewers"][0]["where"] ==
      "the main AI's model" and V["reviewers"][0]["result"].startswith("1 finding(s)") and
      "1.2k in" in V["reviewers"][0]["spend"] and "$" in V["reviewers"][0]["spend"], V)
check("a failed reviewer says FAILED and is marked",
      V["reviewers"][1]["failed"] and V["reviewers"][1]["result"].startswith("FAILED"), V)
check("the findings text is the latest review section only",
      V["text"].startswith("# Review (round 1)") and "Fixed total()" not in V["text"])
check("never reviewed: no section", app.review_view({}, "x") is None)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agents_dir": str(AG), "agent_autowake": False,
                   "agent_notify": False, "agent_review": True, "server_url": URL,
                   "model_name": "m", "api_key": ""})
perms = w.settings.setdefault("tool_permissions", {})
perms.update({"edit_local_file": "always", "write_local_file": "always"})
app._sync_active_file_workspace(w.settings)
app.sync_agents_dir(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._agent_autowake_request = lambda cid: None


def resp(text="", tool_calls=None, usage=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=usage)


def tcall(cid, name, args):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


GATE = threading.Event()


class Brain:
    def __init__(self):
        self.chat = NS(completions=self)
        self.agent = [resp("", [tcall("e1", "edit_local_file", {"path": "app.py", "edits": [
            {"old_text": "sum(xs) - 1", "new_text": "sum(xs)"}]})]), resp("Fixed total().")]

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        if "CODE REVIEWER" in str((kw.get("messages") or [{}])[0].get("content") or ""):
            GATE.wait(20)
            return resp("- [bug] app.py:2 - total([]) is fine but total([-1]) ...",
                        usage={"prompt_tokens": 900, "completion_tokens": 50})
        return self.agent.pop(0) if self.agent else resp("done.")


BR = Brain()
w._get_client = lambda: BR
w._client_for = lambda *a, **k: BR
w.chats["chats"]["c1"] = {"title": "c1", "messages": [{"role": "user", "content": "go"}],
                          "created": 0, "updated": 0}
w.chats["chats"]["c2"] = {"title": "c2", "messages": [], "created": 0, "updated": 0}
w.chats["order"] += ["c1", "c2"]
w.current_chat_id = w._run_chat_id = "c1"
w._run_project = ""
w._run_temperature = None
w._pump = threading.current_thread()
w._delegate_calls_this_turn = 0
ack = w._tool_delegate_task(task="Fix the off-by-one in total().", folder=str(PROJ))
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


def row_of(cid, uid):
    return next((r for r in w._panel_agents(w.chats["chats"][cid]) if r.get("id") == uid), {})


print("=== 2. the Agents tab rows ===")
check("its work goes under review", wait_until(lambda: w._agent_reviewing(job), 30), job.review)
rr = row_of("c1", job.uid)
check("*** the row shows its folder - the team name ***",
      rr.get("folder") == job.name and rr.get("workspace", "").endswith(job.name), rr)
check("*** ... and 'reviewing…' ***", rr.get("review") == "reviewing…", rr.get("review"))
tr = w._panel_agent_transcript("c1", job.uid, 0)
check("*** the window's data has the Review section, reviewers listed under the agent ***",
      tr.get("review") and tr["review"]["state"] == "reviewing" and
      [v["name"] for v in tr["review"]["reviewers"]] == ["Reviewer-m"], tr.get("review"))
check("no findings text while it runs", tr["review"]["text"] == "")
GATE.set()
check("the review ends", wait_until(lambda: not w._agent_reviewing(job), 30), job.review)
rr = row_of("c1", job.uid)
check("*** the row's badge counts the findings, and says one reviewer ran ***",
      rr.get("review") == "1 finding · 1 reviewer", rr.get("review"))
tr = w._panel_agent_transcript("c1", job.uid, 0)
check("*** the Review section: what the reviewer found, its bill, and the findings ***",
      tr["review"]["reviewers"][0]["result"].startswith("1 finding(s)") and
      "900 in" in tr["review"]["reviewers"][0]["spend"] and
      "[bug] app.py:2" in tr["review"]["text"] and
      "one reviewer (no consultant configured)" in tr["review"]["note"], tr["review"])
OPENED = []
REAL_SF = getattr(os, "startfile", None)
os.startfile = lambda p: OPENED.append(p)
try:
    oc = w._panel_agent_control("c1", job.uid, "open")
    check("*** the folder link opens its folder ***", oc.get("ok") and OPENED[-1] == job.ws_path,
          (oc, OPENED))
    w._agent_stop(job, True, "test")
    wait_until(lambda: job.state in app.AGENT_GONE, 10)
    rr = row_of("c1", job.uid)
    check("*** a FINISHED (retired) row keeps its folder link and badge ***",
          rr.get("folder") == job.name and rr.get("review") == "1 finding · 1 reviewer", rr)
    tr = w._panel_agent_transcript("c1", job.uid, 0)
    check("*** ... and its window still has the Review section ***",
          tr.get("review") and "[bug] app.py:2" in tr["review"]["text"], tr.get("review"))
    # an app restart: the agent is gone from memory, only the conversation's row is left
    with w._agent_lock:
        w._agent_reg().pop(job.id, None)
    check("(the agent is no longer in memory)", w._agent_by_uid(job.uid) is None)
    rr = row_of("c1", job.uid)
    check("*** after a restart the row keeps its folder link and badge ***",
          rr.get("folder") == job.name and rr.get("review") == "1 finding · 1 reviewer", rr)
    tr = w._panel_agent_transcript("c1", job.uid, 0)
    check("*** ... and its window keeps the Review section ***",
          tr.get("review") and "[bug] app.py:2" in tr["review"]["text"] and
          tr.get("workspace") == job.ws_path, tr.get("review"))
    n0 = len(OPENED)
    oc = w._panel_agent_control("c1", job.uid, "open")
    check("*** a finished row's folder opens too ***", oc.get("ok") and OPENED[-1] ==
          job.ws_path and len(OPENED) == n0 + 1, oc)
    oc = w._panel_agent_control("c2", job.uid, "open")
    check("another conversation cannot open it (contained like Changes)",
          not oc.get("ok") and len(OPENED) == n0 + 1, oc)
finally:
    if REAL_SF is not None:
        os.startfile = REAL_SF
for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
app.sync_agents_dir({})

# ══ the pages ════════════════════════════════════════════════════════════════════════════════
print("=== 3. the pages ===")
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA
import _browser as BRW                                           # noqa: E402
if not BRW.browser_available():
    print("*** SKIP: no chromium - the H6 page checks are UNVERIFIED. ***")
else:
    ROWS = [{"id": "u1", "task": "Fix total()", "state": "idle", "steps": 2, "calls": 1,
             "chars": 300, "dur": 3.0, "ts": 1, "preview": "Fixed", "name": "Julie",
             "agent": "ag1", "team": 1, "live": 0, "need": 0, "tasks": 1,
             "workspace": "C:\\W\\Agents\\Julie", "folder": "Julie", "review": "2 findings"},
            {"id": "u2", "task": "Other", "state": "idle", "steps": 1, "calls": 0, "chars": 1,
             "dur": 1, "ts": 2, "preview": "", "name": "Shawn", "agent": "ag2", "team": 1,
             "live": 0, "need": 0, "tasks": 1, "workspace": "C:\\W\\Agents\\Shawn",
             "folder": "Shawn", "review": "reviewing…"},
            {"id": "u3", "task": "Clean", "state": "ok", "steps": 1, "calls": 0, "chars": 1,
             "dur": 1, "ts": 3, "preview": "", "name": "Sydney", "workspace": "", "folder": "",
             "review": "clean · 1 reviewer"}]
    REVIEW = {"state": "done", "round": 1, "findings": 2, "badge": "2 findings", "note": "",
              "reviewers": [{"name": "Reviewer-m", "where": "the main AI's model",
                             "result": "1 finding(s): 1 bug, 0 risk, 0 nit", "failed": False,
                             "spend": "1.2k in / 80 out"},
                            {"name": "Reviewer-g", "where": "the consultant",
                             "result": "FAILED: down", "failed": True, "spend": ""}],
              "text": "# Review (round 1) - ...\n- [bug] app.py:2 - REVIEW-FINDING-XYZ"}
    FULLREP = "AGENT-OWN-WORDS\n\n# Review (round 1) - ...\n- [bug] app.py:2 - REVIEW-FINDING-XYZ"

    def doc():
        c = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                        "selected": True}],
             "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
             "version": "test", "ctx_pct": 12, "ctx_used": 1200, "ctx_window": 10000,
             "ctx_text": "1.2k / 10k", "msgs": 4, "status": "", "speed": "", "tps": "",
             "ttft": "", "thinking": "Default", "temperature": "0.7", "studio": "off",
             "prompt_on": True, "tools": [], "tools_off": False, "attachments": [], "mcp": [],
             "search_hits": [], "search_note": "", "search_q": "", "ui_font_size": 13,
             "chat_font_size": 13, "sidebar_collapsed": False, "panel_open": True,
             "panel_tab": "agents", "panel_width": 460, "panel_revertable": 0,
             "panel_files": [], "panel_shell": [], "panel_agents": [dict(r) for r in ROWS],
             "ctx_segments": {"total": 100, "tools": 40, "mcp": 0, "messages": 60},
             "plan": False, "todos": [], "plan_chars": 0, "plan_title": ""}
        return BRW.shell_doc(chrome=c)

    out = BRW.run_html(doc(), r"""
      return (async () => {
      const out = {};
      const $ = (i) => document.getElementById(i);
      const sleep = (ms) => new Promise(r => setTimeout(r, ms));
      window.__dpResponses = window.__dpResponses || {};
      window.__dpResponses.panel_agent_report = {ok: true, task: "Fix total()", state: "idle",
        report: %s, note: ""};
      window.__dpResponses.panel_agent_transcript = {ok: true, entries: [], next: 1, first: 1,
        changed: true, live: false, state: "idle", name: "Julie", agent: "ag1",
        workspace: "C:\\W\\Agents\\Julie", review: %s};
      window.__dpResponses.panel_agent_control = {ok: true, note: "C:\\W\\Agents\\Julie"};
      openPanelTab("agents");
      const body = $("panelBody");
      const card = (id) => body.querySelector('.acard[data-run="' + id + '"]');
      out.badges = [...body.querySelectorAll(".arev")].map(e => e.textContent + "|" + e.className);
      out.folders = [...body.querySelectorAll(".afold")].map(e => e.textContent);
      out.folderTitle = (body.querySelector(".afold") || {}).title || "";
      out.statuses = [...body.querySelectorAll(".acard .p-state")].map(e => e.textContent);
      /* v1.2.148: the folder link is in the opened card */
      out.closedFolders = out.folders.length;
      card("u1").click();
      await sleep(400);
      out.folders = [...$("panelBody").querySelectorAll(".afold")].map(e => e.textContent);
      out.folderTitle = ($("panelBody").querySelector(".afold") || {}).title || "";
      /* the folder link: opens the folder, leaves the card as it is */
      const c0 = window.__calls.filter(c => c[0] === "panel_agent_control").length;
      $("panelBody").querySelector('.afold[data-open="u1"]').click();
      await sleep(60);
      const ctl = window.__calls.filter(c => c[0] === "panel_agent_control");
      out.openCalled = ctl.length === c0 + 1 && JSON.stringify(ctl[ctl.length - 1][1]) ===
        JSON.stringify(["u1", "open"]);
      out.cardNotOpened = !!$("panelBody").querySelector('.acard.sel[data-run="u1"]');
      /* the open card: the Review section */
      const b2 = $("panelBody");
      const rv = b2.querySelector(".areview");
      out.reviewSection = !!rv;
      out.reviewTitle = rv ? rv.querySelector(".pl-title").textContent : "";
      out.reviewers = rv ? [...rv.querySelectorAll(".arv")].map(e => e.textContent) : [];
      out.failedMarked = rv ? rv.querySelectorAll(".arv.bad").length : -1;
      out.findingsShown = rv ? /REVIEW-FINDING-XYZ/.test(rv.textContent) : false;
      const rep = b2.querySelector(".arep");
      out.reportOwn = rep ? rep.textContent : "";
      const k0 = window.__calls.filter(c => c[0] === "copy_text").length;
      b2.querySelector(".ahead .scopy") && [...b2.querySelectorAll(".scopy")].pop().click();
      const cp = window.__calls.filter(c => c[0] === "copy_text");
      out.copyFull = cp.length > k0 ? cp[cp.length - 1][1][0] : "";
      /* reviewing keeps the window polling */
      out.pollsWhileReviewing = agentReviewing({id: "u2", review: null});
      out.noPollWhenDone = agentReviewing({id: "u1", review: {state: "done"}});
      return out;
      })();
    """ % (json.dumps(FULLREP), json.dumps(REVIEW)))
    out = out if isinstance(out, dict) else {}
    check("*** rows show review badges, coloured by what they say ***",
          out.get("badges") == ["2 findings|arev find", "clean · 1 reviewer|arev clean"] and
          out.get("statuses", [""])[0] == "Being reviewed", (out.get("badges"), out.get("statuses")))
    check("*** the open card shows its folder (team name) as a link, with the full path on hover ***",
          [f.split(" ", 1)[-1] for f in out.get("folders", [])] == ["Julie"] and
          out.get("closedFolders") == 0 and
          "C:\\W\\Agents\\Julie" in out.get("folderTitle", ""), (out.get("folders"),
                                                                 out.get("folderTitle")))
    check("*** clicking the folder asks the app to open it ***", out.get("openCalled"), out)
    check("... and does not close the card", out.get("cardNotOpened"), out)
    check("*** the open card has a Review section with its round ***",
          out.get("reviewSection") and out.get("reviewTitle") == "Review (round 1)", out)
    check("*** each reviewer is listed under the agent with what it found and its bill ***",
          len(out.get("reviewers", [])) == 2 and "Reviewer-m" in out["reviewers"][0] and
          "1 finding(s)" in out["reviewers"][0] and "1.2k in / 80 out" in out["reviewers"][0]
          and "FAILED" in out["reviewers"][1], out.get("reviewers"))
    check("a failed reviewer is marked", out.get("failedMarked") == 1, out.get("failedMarked"))
    check("the findings are shown", out.get("findingsShown"))
    check("*** the Report box shows the agent's own words, not the review twice ***",
          out.get("reportOwn", "").startswith("AGENT-OWN-WORDS") and
          "REVIEW-FINDING-XYZ" not in out.get("reportOwn", ""), out.get("reportOwn"))
    check("*** copy still copies the WHOLE report ***", out.get("copyFull") == FULLREP,
          out.get("copyFull"))
    check("*** an agent under review keeps the window polling; a finished review does not ***",
          out.get("pollsWhileReviewing") is True and out.get("noPollWhenDone") is False, out)

    # the pop-out window
    POP = web_main.POPOUT_HTML
    STATE = {"ok": True, "entries": [], "next": 1, "changed": True, "live": False,
             "state": "idle", "name": "Julie", "agent": "ag1", "steps": 2, "calls": 1,
             "workspace": "C:\\W\\Agents\\Julie", "review": REVIEW}
    stub = ("<script>window.pywebview={api:{state:async()=>(%s),control:async()=>({ok:true}),"
            "permission:async()=>({}),message:async()=>({})}};</script>" % json.dumps(STATE))
    k = POP.find("<head>")
    pop = POP[:k + 6] + stub + POP[k + 6:] if k >= 0 else stub + POP
    po = BRW.run_html(pop, r"""
      return (async () => {
        await new Promise(r => setTimeout(r, 600));
        const rv = document.getElementById("rev");
        return {shown: rv && rv.style.display === "block", text: rv ? rv.textContent : ""};
      })();
    """)
    po = po if isinstance(po, dict) else {}
    check("*** the pop-out window shows the Review section too ***",
          po.get("shown") and "Reviewer-m" in po.get("text", "") and
          "REVIEW-FINDING-XYZ" in po.get("text", "") and "2 findings" in po.get("text", ""), po)

    # the settings window
    ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8")
    payload = sw.build_payload({"server_url": URL, "agents_dir": "rel"})
    html = ui.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
    SSTUB = """
    window.__checks = [];
    window.pywebview = { api: {
      test_connection: async () => ({ok:true, message:"ok"}),
      refresh_models: async () => ({ok:true, ids:[], loaded:[], rows:[], note:""}),
      refresh_expert_models: async () => ({ok:true, ids:[]}),
      prompt_get: async () => ({enabled:false, text:"", managed:[]}),
      skills_list: async () => ({ok:true, skills:[]}),
      mcp_list: async () => ({ok:true, servers:[], max:8}),
      profiles_list: async () => ({ok:true, profiles:[], max:40}),
      save: async () => ({ok:false, errors:{agents_dir:"SAVE-REFUSED-REASON"}}),
      cancel: async () => ({}), pick_folder: async () => "C:\\\\Picked\\\\Agents",
      verify_sampling: async () => ({lines:[]}),
      check_folders: async (v) => { window.__checks.push(JSON.parse(JSON.stringify(v)));
        return {agents_dir: v.agents_dir === "rel" ? {error:"BAD-REL-REASON", ok:""}
                                                  : {error:"", ok:"GOOD-FOLDER-NOTE"},
                deskpilot_source_dir: {error:"", ok:"BLANK-SOURCE-NOTE"}}; },
    }};
    """
    k = html.find("<head>")
    html = html[:k + 6] + "<script>" + SSTUB + "</script>" + html[k + 6:]
    so = BRW.run_html(html, r"""
      return (async () => {
        const out = {};
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        const nav = [...document.querySelectorAll('#navlist .nav-item')]
          .find(b => /agent team/i.test(b.textContent));
        out.hasSection = !!nav;
        if (nav) nav.click();
        await sleep(700);
        const f = (k) => document.querySelector('.field[data-key="' + k + '"]');
        out.fields = ["agents_dir", "deskpilot_source_dir", "agent_review",
                      "agent_review_consultant"].map(k => !!f(k));
        out.browse = !!(f("agents_dir") && [...f("agents_dir").querySelectorAll("button")]
          .some(b => /Browse/.test(b.textContent)));
        const ck = (k) => f(k) && f(k).querySelector(".folder-check");
        out.badLine = ck("agents_dir") ? ck("agents_dir").textContent + "|" + ck("agents_dir").className : "";
        out.srcLine = ck("deskpilot_source_dir") ? ck("deskpilot_source_dir").textContent : "";
        const inp = f("agents_dir").querySelector("input");
        inp.value = "C:\\Good\\Agents";
        inp.dispatchEvent(new Event("input"));
        await sleep(700);
        out.goodLine = ck("agents_dir").textContent + "|" + ck("agents_dir").className;
        out.checkedOnScreen = window.__checks.length >= 2 &&
          window.__checks[window.__checks.length - 1].agents_dir === "C:\\Good\\Agents";
        f("agents_dir").querySelector("button").click();
        await sleep(700);
        out.picked = f("agents_dir").querySelector("input").value;
        out.checkedAfterBrowse = window.__checks[window.__checks.length - 1].agents_dir;
        return out;
      })();
    """)
    so = so if isinstance(so, dict) else {}
    check("*** Settings has an Agent team section with the four new fields ***",
          so.get("hasSection") and so.get("fields") == [True, True, True, True], so)
    check("the Agents folder has a Browse button", so.get("browse"), so)
    check("*** a bad folder shows the reason in red, live ***",
          so.get("badLine", "").startswith("\u2716 BAD-REL-REASON") and "bad" in
          so.get("badLine", ""), so.get("badLine"))
    check("the source field shows what blank means", "BLANK-SOURCE-NOTE" in so.get("srcLine", ""),
          so.get("srcLine"))
    check("*** typing a good folder re-checks it, green, against what is on screen ***",
          so.get("goodLine", "").startswith("\u2714 GOOD-FOLDER-NOTE") and "good" in
          so.get("goodLine", "") and so.get("checkedOnScreen"), so)
    check("Browse fills the field and checks the picked folder",
          so.get("picked") == "C:\\Picked\\Agents" and
          so.get("checkedAfterBrowse") == "C:\\Picked\\Agents", so)

shutil.rmtree(str(tmp), ignore_errors=True)
print("\nAGENT UI (H6) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
sys.exit(1 if fail else 0)
