"""v1.2.147: Settings -> Team (it replaced "Agent presets").

Claims, proved against the real app object with a scripted engine, and the real settings page:

1. `agent_team` = {name: {role, endpoint, instructions}} for the nine team names; the reader copes
   with junk, and the bridge saves one member at a time, validated. No server key reaches the page.
2. The main AI is sent the roles with delegate_task - settings only, and only when one is set.
3. A general job goes to an agent WITHOUT a role. Asking for an agent with a role hires it with its
   role, instructions and model. Busy: an agent without a role stands in with the same settings, and
   the answer says so. A specialist covering a general job leaves its role out.
4. An idle specialist is hired again (not stood in for) only when nothing would be lost.
5. The model the user fixed wins over an endpoint the lead passes (v1.2.148); a Team model that was removed falls back to the main model and
   says so. A restart keeps the role text once.
6. The page: nine cards that save themselves, and the reviewers for information.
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
        print("FAIL %s %s" % (name, str(extra)[:500]))


REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
tmp = pathlib.Path(tempfile.mkdtemp(prefix="agT_"))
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
AGROOT = tmp / "_agents"
app.agent_workspace_root = lambda: AGROOT
WS = tmp / "ws"
PROJ = WS / "proj"
PROJ.mkdir(parents=True)
(PROJ / "a.txt").write_text("one\n", encoding="utf-8")
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
import settings_schema as ss                                     # noqa: E402
import settings_window as sw                                     # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()
w.settings.update({"file_workspace": str(WS), "agent_autowake": False, "agent_notify": False,
                   "agent_review": False, "endpoints": [
                       {"name": "deep", "server_url": URL, "api_key": "", "model": "dm"},
                       {"name": "alt", "server_url": URL, "api_key": "", "model": "am"}]})
w.settings.setdefault("tool_permissions", {}).update(
    {"write_local_file": "always", "edit_local_file": "always"})
app._sync_active_file_workspace(w.settings)
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()
GATE = threading.Event()


def resp(text="", tool_calls=None):
    return NS(choices=[NS(message=NS(content=text, tool_calls=tool_calls or [],
                                     reasoning_content=None), delta=None)], usage=None)


class Client:
    """Answers "done"; a task containing HOLD blocks until GATE, one containing WRITE writes."""
    def __init__(self):
        self.calls = []
        self.chat = NS(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        text = str(kw["messages"])
        if "HOLD" in text:
            GATE.wait(60)
        if "WRITE" in text and not any(m.get("role") == "tool" for m in kw["messages"]
                                       if isinstance(m, dict)):
            return resp("", [NS(id="t1", type="function", function=NS(
                name="write_local_file",
                arguments=json.dumps({"path": "new.txt", "content": "made by the agent\n"})))])
        return resp("done.")


CL = Client()
w._get_client = lambda: CL
w._client_for = lambda *a, **k: CL
w.chats["chats"]["c1"] = {"title": "t", "messages": [{"role": "user", "content": "go"}],
                          "created": 0, "updated": 0}
w.chats["order"].append("c1")
w.current_chat_id = w._run_chat_id = "c1"
w._run_project = ""
w._run_temperature = None


def wait_until(pred, timeout=40.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def hire(task="", **kw):
    """([jobs], answer)"""
    w._delegate_calls_this_turn = 0
    kw.setdefault("mode", "read")
    ack = w._tool_delegate_task(task=task, **kw)
    return [w._agent_reg()[i] for i in re.findall(r"^- (ag\d+) ", ack, re.M)], ack


def idle(*jobs):
    return wait_until(lambda: all(j.state == "idle" for j in jobs))


def clear():
    """Everyone off the team."""
    GATE.set()
    wait_until(lambda: not any(j.state in ("running", "queued") for j in w._agent_reg().values()))
    for j in list(w._agent_reg().values()):
        w._agent_retire(j, "test")
    GATE.clear()
    del CL.calls[:]


def sent(marker):
    """(model, whole text) of the request whose task holds `marker`."""
    for k in CL.calls:
        s = "\n".join(str(m.get("content") or "") for m in k["messages"])
        if marker in s:
            return k.get("model"), s
    return None, ""


# ══ 1. the setting ═══════════════════════════════════════════════════════════════════════════
print("=== 1. the setting and the bridge ===")
check("the default team is empty", app.DEFAULT_SETTINGS.get("agent_team") == {} and
      "agent_presets" not in app.DEFAULT_SETTINGS)
T = app.agent_team({"agent_team": {"sydney": {"role": "  strict   reviewer ", "instructions":
                                              "x" * 9000}, "Bob": {"role": "x"}, "Julie": "junk"}})
check("the reader: nine names, case-insensitive, tidy and capped, strangers dropped",
      list(T) == list(app.AGENT_NAMES) and T["Sydney"]["role"] == "strict reviewer" and
      len(T["Sydney"]["instructions"]) == app.AGENT_INSTR_MAX and T["Julie"]["role"] == "", T)
check("junk settings never raise", all(
    not any(m["role"] for m in app.agent_team(x).values())
    for x in (None, {}, {"agent_team": "x"}, {"agent_team": [1]})))
secs = {s["id"]: s for s in ss.SECTIONS}
check("Settings has Team and no Agent presets", secs.get("team", {}).get("kind") == "team" and
      "presets" not in secs)
dp = app.TOOL_SCHEMAS["delegate_task"]["function"]["parameters"]["properties"]
check("delegate_task has no preset; `name` lists the team",
      "preset" not in dp and "preset" not in dp["tasks"]["items"]["properties"] and
      all(n in dp["name"]["description"] for n in app.AGENT_NAMES), dp["name"])

api = type("H", (), {})()
api._settings = {"server_url": URL, "model_name": "m", "api_key": "SECRET-A",
                 "expert_server_url": "http://x/v1", "expert_api_key": "SECRET-B",
                 "expert_model": "org/big", "endpoints": list(w.settings["endpoints"])}
api._lock = threading.RLock()
SAVES = []
api._persist = lambda: (SAVES.append(1), True)[1]
B = sw.Api
check("a member saves", B.team_save(api, "sydney", " strict  reviewer ", "deep", "Only bugs.") ==
      {"ok": True} and api._settings["agent_team"] == {"Sydney": {
          "role": "strict reviewer", "endpoint": "deep", "instructions": "Only bugs."}} and SAVES)
before = json.dumps(api._settings["agent_team"])
bad = [B.team_save(api, "Bob", "x", "", ""), B.team_save(api, "Julie", "x", "nowhere", ""),
       B.team_save(api, "Julie", "r" * 999, "", ""), B.team_save(api, "Julie", "", "", "i" * 9999)]
check("a stranger, an unknown model and over-long text are refused, with the reason",
      all(b.get("ok") is False and b.get("error") for b in bad) and
      json.dumps(api._settings["agent_team"]) == before, bad)
api._settings["endpoints"] = api._settings["endpoints"][1:]
r = B.team_save(api, "Sydney", "reviewer", "deep", "")
check("a model removed later is marked, and does not block editing the role",
      r.get("ok") and B.team_list(api)["members"][2]["endpoint_ok"] is False, r)
L = B.team_list(api)
check("the list: nine members, both reviewers by name", len(L["members"]) == 9 and
      [x["name"] for x in L["reviewers"]] == ["Reviewer-m", "Reviewer-org-big"], L["reviewers"])
check("*** no server key is sent to the page ***", "SECRET" not in json.dumps(L))
B.team_save(api, "Sydney", "", "", "")
check("all blank removes the entry", api._settings["agent_team"] == {})

# ══ 2. the main AI is told ═══════════════════════════════════════════════════════════════════
print("=== 2. the main AI sees the roles ===")
w.settings["agent_team"] = {
    "Julie": {"role": "strict code reviewer", "endpoint": "deep",
              "instructions": "Report only real bugs."},
    "Shawn": {"role": "test writer"},
    "Stretchy": {"instructions": "Answer in Dutch.", "endpoint": "alt"}}
pristine = json.dumps(app.TOOL_SCHEMAS)
TL = list(app.TOOL_SCHEMAS.values())


def ddesc(tools):
    return next(s["function"]["description"] for s in tools
                if s["function"]["name"] == "delegate_task")


d = ddesc(app.with_team_roles(TL, w.settings))
check("each role is listed with its agent; agents without a role are not; fixed models are named",
      "- Julie: strict code reviewer\n" in d and "- Shawn: test writer\n" in d and
      "- Stretchy" not in d and "Julie: deep, Stretchy: alt." in d, d[-900:])
check("the shared schema is untouched", json.dumps(app.TOOL_SCHEMAS) == pristine)
check("no roles: exactly the tools as they were", app.with_team_roles(TL, {}) is TL)
SRC = (HERE / "deskpilot.py").read_text(encoding="utf-8")
i = SRC.index("enabled_tools = [s for n, s in TOOL_SCHEMAS.items() if _keep(n)]")
check("*** the turn's request is built with the roles ***",
      "enabled_tools = with_team_roles(enabled_tools, self.settings)" in SRC[i:i + 250])

# ══ 3. who gets the job ══════════════════════════════════════════════════════════════════════
print("=== 3. who gets the job ===")
(j,), a = hire("JOB-GENERAL")
check("*** a general job goes to the first agent without a role ***", j.name == "Sydney", a)
(s,), a2 = hire("JOB-OWN")
idle(j, s)
m, txt = sent("JOB-OWN")
check("an agent with no role still gets its own model and instructions",
      s.name == "Stretchy" and m == "am" and "Answer in Dutch." in txt and "(on alt)" in a2, (a2, m))
check("... and a plain agent gets nothing added", "Standing instructions" not in sent("JOB-GENERAL")[1])
(r1,), a = hire("JOB-REVIEW HOLD", name="julie", context="CTX-FROM-LEAD")
wait_until(lambda: sent("JOB-REVIEW")[0])
m, txt = sent("JOB-REVIEW")
check("*** asking for an agent with a role: its role, instructions and model ***",
      r1.name == "Julie" and m == "dm" and "strict code reviewer" in txt and
      "Report only real bugs." in txt and "CTX-FROM-LEAD" in txt, (a, m))
check("the answer says the role and the model", "(role: strict code reviewer; on deep)" in a, a)
(r2,), a = hire("JOB-SECOND", name="Julie")
idle(r2)
m, txt = sent("JOB-SECOND")
check("*** busy: an agent without a role stands in with the same settings ***",
      r2.name == "Ollie" and m == "dm" and "Report only real bugs." in txt, (r2.name, m, a))
check("*** ... and the answer says so ***", "Julie is busy, so Ollie is standing in" in a and
      "you asked for" not in a, a)
clear()
(x,), a = hire("JOB-ALT", name="Julie", endpoint="alt")
idle(x)
check("*** the model the user fixed wins, and the answer says so ***",
      sent("JOB-ALT")[0] == "dm" and "on deep, not alt: the user fixed Julie's model" in a and
      "Report only real bugs." in sent("JOB-ALT")[1], a)
clear()
js, a = hire(tasks=[{"task": "FAN-1", "mode": "read"},
                    {"task": "FAN-2", "name": "Sydney", "mode": "read"}])
check("in one call, a general job leaves the name another job asks for",
      [k.name for k in js] == ["Stretchy", "Sydney"], a)
clear()
keep = w.settings["agent_team"]
w.settings["agent_team"] = {n: {"role": "role of " + n, "instructions": "INSTR-" + n}
                            for n in app.AGENT_NAMES}
(x,), a = hire("JOB-COVER")
idle(x)
check("*** a specialist covering a general job leaves its role out, and the answer says so ***",
      x.name == "Julie" and "INSTR-" not in sent("JOB-COVER")[1] and "was not used" in a, a)
clear()
w.settings["agent_team"] = {"Julie": {"role": "reviewer", "endpoint": "gone"}}
(x,), a = hire("JOB-GONE", name="Julie")
idle(x)
check("a Team model that was removed: the main model, and it says so",
      sent("JOB-GONE")[0] == "m" and "'gone' is no longer set up" in a, a)
w.settings["agent_team"] = keep
clear()

# ══ 4. hiring an idle specialist again ═══════════════════════════════════════════════════════
print("=== 4. an idle specialist ===")
(x,), a = hire("JOB-ONE", name="Julie")
idle(x)
(y,), a = hire("JOB-TWO", name="Julie")
idle(y)
check("its report is unread: a stand-in, and the answer says why",
      x.state == "idle" and y.name == "Sydney" and "unread report or unapplied work" in a, a)
w._tool_check_agents()
(z,), a = hire("JOB-THREE", name="Julie")
idle(z)
check("*** report read, nothing unapplied: the specialist itself is hired again ***",
      z.name == "Julie" and x.state == "retired" and "Hired again" in a, (z.name, a))
clear()
(x,), a = hire("JOB-EDIT WRITE", name="Julie", mode="edit", folder=str(PROJ))
idle(x)
w._tool_check_agents()
made = bool(x.ws_path) and (pathlib.Path(x.ws_path) / "new.txt").is_file()
check("(setup) the agent changed a file in its copy", made, (x.ws_path, x.report_text[-300:]))
(y,), a = hire("JOB-AFTER", name="Julie")
idle(y)
check("*** unapplied changes: it is kept, and a stand-in does the job ***",
      made and x.state == "idle" and y.name == "Sydney", (x.state, y.name, a))
shutil.copy(pathlib.Path(x.ws_path or tmp) / "new.txt", PROJ / "new.txt") if made else None
check("once the changes are in the real tree, nothing is unapplied",
      made and app.agent_unapplied(x.ws_path) is False)
clear()

# ══ 5. restart ═══════════════════════════════════════════════════════════════════════════════
print("=== 5. restart ===")
(x,), a = hire("JOB-RESTART", name="Julie")
idle(x)
new, text = w._agent_restart("c1", job=x)
check("*** a restart keeps the name, the model and the role text - once ***",
      new is not None and new.name == "Julie" and new.endpoint_req == "deep" and
      new.context.count("Report only real bugs.") == 1, (text, new and new.context))
if new is not None:
    idle(new)
clear()

# ══ 6. the page ══════════════════════════════════════════════════════════════════════════════
print("=== 6. the settings page ===")
os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA
import _browser as BRW                                           # noqa: E402
if not BRW.browser_available():
    print("*** SKIP: no chromium - the Team page checks are UNVERIFIED. ***")
else:
    api._settings["agent_team"] = {"Sydney": {"role": "a \"quoted\" <b>role</b>", "endpoint": "gone",
                                              "instructions": "line1\nline2 </textarea>"}}
    html = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8").replace(
        "__PAYLOAD__", json.dumps(sw.build_payload({"server_url": URL}), ensure_ascii=False))
    stub = """<script>window.__saves = [];
    window.pywebview = { api: {
      test_connection: async () => ({ok:true, message:"ok"}),
      refresh_models: async () => ({ok:true, ids:[], loaded:[], rows:[], note:""}),
      refresh_expert_models: async () => ({ok:true, ids:[]}),
      prompt_get: async () => ({enabled:false, text:"", managed:[]}),
      skills_list: async () => ({ok:true, skills:[]}),
      mcp_list: async () => ({ok:true, servers:[], max:8}),
      profiles_list: async () => ({ok:true, profiles:[], max:40}),
      check_folders: async () => ({}), cancel: async () => ({}),
      team_list: async () => (%s),
      team_save: async (...a) => { window.__saves.push(a);
        return a[0] === "Kitty" ? {ok:false, error:"REFUSED-REASON"} : {ok:true}; },
    }};</script>""" % json.dumps(B.team_list(api)).replace("</", "<\\/")
    k = html.find("<head>") + 6
    out = BRW.run_html(html[:k] + stub + html[k:], r"""
      return (async () => {
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        const navs = [...document.querySelectorAll('#navlist .nav-item')];
        const out = {presets: navs.some(b => /preset/i.test(b.textContent))};
        const nav = navs.find(b => /(^|\s)Team\s*$/.test(b.textContent) && !/agent/i.test(b.textContent));
        if (!nav) return out;
        nav.click(); await sleep(500);
        const cards = [...document.querySelectorAll('[data-member]')];
        out.names = cards.map(c => c.dataset.member);
        const f = (n, k) => document.querySelector(`[data-member="${n}"] [data-f="${k}"]`);
        out.syd = ["role", "endpoint", "instructions"].map(k => f("Sydney", k).value);
        out.rev = document.getElementById("team-reviewers").textContent;
        const set = (n, k, v) => { const e = f(n, k); e.value = v;
          e.dispatchEvent(new Event("change", {bubbles: true})); };
        set("Julie", "role", "test writer"); await sleep(100);
        set("Julie", "endpoint", "alt"); await sleep(100);
        set("Kitty", "role", "x"); await sleep(100);
        out.saves = window.__saves;
        const msg = (n) => document.querySelector(`[data-member="${n}"] [data-msg]`).textContent;
        out.msgs = [msg("Julie"), msg("Kitty")];
        return out;
      })();
    """)
    out = out if isinstance(out, dict) else {"raw": out}
    check("the Team tab lists all nine agents; the presets tab is gone",
          out.get("names") == list(app.AGENT_NAMES) and out.get("presets") is False, out)
    check("saved values show as typed, a removed model included",
          out.get("syd") == ["a \"quoted\" <b>role</b>", "gone", "line1\nline2 </textarea>"],
          out.get("syd"))
    check("*** a card saves itself when a field changes ***",
          (out.get("saves") or [])[:2] == [["Julie", "test writer", "", ""],
                                           ["Julie", "test writer", "alt", ""]], out.get("saves"))
    check("it says Saved, or why not", (out.get("msgs") or [""])[0] == "Saved" and
          "REFUSED-REASON" in (out.get("msgs") or ["", ""])[1], out.get("msgs"))
    check("the reviewers are shown", "Reviewer-m" in out.get("rev", "") and
          "Reviewer-org-big" in out.get("rev", ""), out.get("rev"))

GATE.set()
print("\n%d passed, %d failed" % (ok, fail))
shutil.rmtree(tmp, ignore_errors=True)
sys.stdout.flush()
os._exit(1 if fail else 0)
