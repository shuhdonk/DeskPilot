"""Agent-team SOW Batch G: polish.

Claims, each proved against the real app object with a scripted engine:

1. (Presets were replaced by Settings -> Team in v1.2.147: test_agent_team_147.py.)
2. Spend: every reply is added to the agent's bill - tokens in/out and dollars - cumulatively across
   its tasks. The server's own usage.cost wins; else the endpoint's published /models price; a
   reply nobody can price is never counted as $0 (the row then shows tokens only, or a floor "≥").
   The bill is on the durable row, the roster row and the window.
3. The desktop nudge: an agent that needs the USER (a permission card, a question with auto-wake
   off, a hung flag) flashes the taskbar and chimes - only with a real window, only when the setting
   is on, and at most once per AGENT_NOTIFY_GAP_S. A question the lead will answer (auto-wake on)
   does not nudge.
4. The pop-out (D3): one agent's window in its own OS window, pinned to its chat and agent (it keeps
   working when the main window switches chat), one window per agent, refused for another chat's
   agent, limited to the in-app window's controls, closed with the main window.
5. TEAM_NOTES.md: off by default (the tool says how to turn it on); the lead reads / replaces /
   appends it, capped; it lives in the app's own _agents/_team folder (per project, else per chat),
   never in the user's project; every agent is given it with its first task, and again with a
   follow-up only when it changed; agents get no tool to write it; a deleted chat takes its notes.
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
        print("FAIL %s %s" % (name, str(extra)[:400]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agG_"))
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
AGROOT = tmp / "_agents"                     # never the real _agents folder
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
w.settings["agent_autowake"] = False
w.settings["endpoints"] = [{"name": "deep", "server_url": URL, "api_key": "", "model": "dm"}]
w._ask_permission_modal = lambda *a, **k: False
w._pump = threading.current_thread()         # Api._call runs inline (no UI pump in a test)
check("WebApp() built headlessly", w is not None)

# The nudge is recorded, never sent: no window here, and the OS call is replaced as well.
NUDGES = []
REAL_ATTENTION = type(w)._desktop_attention
w._desktop_attention = lambda text="": (NUDGES.append(text), True)[1]


def resp(text="", tool_calls=None, usage=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=usage)


def tcall(cid, name, args):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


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


KEEP = []        # H1: agents a later section uses again; never retired to free a team name


def hire(task, **kw):
    w._delegate_calls_this_turn = 0
    # H1: nine team names are shared by every chat. Free one by letting an idle agent go that no
    # later section needs, so the app's own longest-idle rule never picks a KEEP agent.
    with w._agent_lock:
        busy = w._agent_names_busy()
    if len(busy) >= len(app.AGENT_NAMES):
        spare = sorted([j for j in busy.values() if j.state == "idle" and j not in KEEP],
                       key=lambda j: j.idle_since)
        if spare:
            w._agent_retire(spare[0], "test")
    ack = w._tool_delegate_task(task=task, **kw)
    ids = re.findall(r"^- (ag\d+) ", ack, re.M)
    return (w._agent_reg()[ids[0]] if ids else None), ack


def user_text(kw, i=1):
    m = (kw.get("messages") or [])
    return str(m[i].get("content") or "") if len(m) > i else ""


def all_text(kw):
    return "\n".join(str(m.get("content") or "") for m in (kw.get("messages") or []))


def tool_names(kw):
    return [t["function"]["name"] for t in (kw.get("tools") or [])]


def row_of(cid, uid):
    for r in (w.chats["chats"][cid].get("agents") or []):
        if r.get("id") == uid:
            return r
    return {}


def panel_row(cid, uid):
    w.current_chat_id = cid
    for r in w._panel_agents(w.chats["chats"][cid]):
        if r.get("id") == uid:
            return r
    return {}


def njobs():
    return len(w._agent_reg())


# ══ 1. pins ═══════════════════════════════════════════════════════════════════════════════
print("=== 1. pins ===")
names = list(app.TOOL_SCHEMAS)
check("team_notes is appended last", names[-1] == "team_notes" and
      names[-2] == "apply_agent_changes", names[-3:])
check("it does not ask (it writes only the app's own notes file)",
      app.DEFAULT_PERMS.get("team_notes") == "always")
check("plan mode refuses it; an agent can never call it",
      "team_notes" not in app.PLAN_ALLOWED_TOOLS and
      "team_notes" not in app.AGENT_ALLOWED_TOOLS | app.AGENT_WRITE_TOOLS)
check("it has a chip label", any(n == "team_notes" for n, _l in app.TOOLS))
check("settings defaults: nudge on, team notes OFF (optional)",
      app.DEFAULT_SETTINGS.get("agent_notify") is True and
      app.DEFAULT_SETTINGS.get("agent_team_notes") is False)
import settings_schema as ss                                     # noqa: E402
secs = {s["id"]: s for s in ss.SECTIONS}
check("Settings has an Agent team section",
      {f["key"] for f in secs.get("agentteam", {}).get("fields", [])} ==
      {"agent_notify", "agent_team_notes", "agent_max_tokens",
       # SOW 2026-12-06 H6
       "agents_dir", "deskpilot_source_dir", "agent_review", "agent_review_consultant"},
      list(secs))
check("both toggles are form fields with the same defaults",
      ss.FIELDS["agent_notify"]["default"] is True and
      ss.FIELDS["agent_team_notes"]["default"] is False)

ui = (HERE / "next" / "settings_ui.html").read_text(encoding="utf-8")

# ══ 4. spend ═════════════════════════════════════════════════════════════════════════════════
print("=== 4. spend ===")
check("the server's usage.cost wins", app.agent_reply_cost(
    {"prompt_tokens": 1000, "completion_tokens": 10, "cost": 0.5}, (1.0, 1.0)) == 0.5)
check("else the published price times the tokens", abs(app.agent_reply_cost(
    {"prompt_tokens": 1000, "completion_tokens": 100}, (1e-6, 2e-6)) - 0.0012) < 1e-12)
check("*** nobody can price it -> None, never 0.0 ***",
      app.agent_reply_cost({"prompt_tokens": 1000, "completion_tokens": 100}, None) is None and
      app.agent_reply_cost(None, None) is None)
check("a server that says the reply was free is believed ($0 is then the truth)",
      app.agent_reply_cost({"prompt_tokens": 5, "cost": 0}, None) == 0.0)
check("spend text: tokens only when nothing was priced",
      app.agent_spend_text(12345, 678, 0, 0, 3) == "12.3k in / 678 out")
check("spend text: money when priced, a floor (≥) when some replies were not",
      app.agent_spend_text(1000, 10, 0.0042, 2, 0) == "1.0k in / 10 out · $0.0042" and
      app.agent_spend_text(1000, 10, 0.0042, 2, 1).endswith("≥ $0.0042"))
check("spend text: nothing counted -> ''", app.agent_spend_text(0, 0, 0, 0, 0) == "")
check("money formats", app.agent_money(1.234) == "$1.23" and app.agent_money(0.0123) == "$0.012"
      and app.agent_money(0.00005) == "<$0.0001")
u = app._usage_dict(NS(prompt_tokens=10, completion_tokens=2, total_tokens=12,
                       model_extra={"cost": 0.003}))
check("the SDK usage object's cost (model_extra) is kept", u.get("cost") == 0.003, u)
app.fetch_model_info = lambda *a, **k: [{"id": "pm", "context_length": 100000,
                                         "pricing": {"prompt": "0.000001",
                                                     "completion": "0.000002"}}]
app.agent_context_window("http://price.test/v1", "", "pm")
check("the endpoint's /models price is learned from the window probe (no extra request)",
      app.agent_price("http://price.test/v1", "pm") == (1e-6, 2e-6),
      app.agent_price("http://price.test/v1", "pm"))
app.fetch_model_info = lambda *a, **k: [{"id": "free", "pricing": {"prompt": "0",
                                                                    "completion": "0"}}]
app.agent_context_window("http://free.test/v1", "", "free")
check("a zero / absent price is not a price", app.agent_price("http://free.test/v1", "free") is None)
app.fetch_model_info = lambda *a, **k: []

cid4 = new_chat("spend")
as_lead(cid4)
U1 = {"prompt_tokens": 1000, "completion_tokens": 100, "cost": 0.002}
U2 = {"prompt_tokens": 1500, "completion_tokens": 50, "cost": 0.003}
cl = use(Client([resp("", [tcall("s1", "list_directory", {"path": str(WS)})], U1),
                 resp("Report one.", None, U2),
                 resp("Report two.", None, {"prompt_tokens": 400, "completion_tokens": 40,
                                             "cost": 0.001})]))
j4, _a = hire("Count things.", mode="read")
check("it finishes", wait_until(lambda: j4.state == "idle", 30), j4.state)
check("*** the bill sums every reply: tokens in/out and dollars ***",
      j4.tok_in == 2500 and j4.tok_out == 150 and abs(j4.cost - 0.005) < 1e-9 and
      j4.cost_n == 2 and j4.cost_gap == 0, (j4.tok_in, j4.tok_out, j4.cost, j4.cost_n))
r4 = row_of(cid4, j4.uid)
check("the durable row carries the bill", r4.get("tok_in") == 2500 and
      abs(float(r4.get("cost") or 0) - 0.005) < 1e-9 and r4.get("cost_n") == 2, r4)
pr = panel_row(cid4, j4.uid)
check("*** the roster row shows tokens in/out and the money ***",
      pr.get("spend") == "2.5k in / 150 out · $0.0050", pr.get("spend"))
as_lead(cid4)
w._tool_message_agent(id=j4.id, text="One more count, please.")
check("a follow-up runs", wait_until(lambda: j4.state == "idle" and j4.task_no == 2 and
                                     len(cl.calls) >= 3, 30), (j4.state, j4.task_no))
check("*** the bill is cumulative across tasks (the per-task token budget is not) ***",
      j4.tok_in == 2900 and abs(j4.cost - 0.006) < 1e-9 and j4.tokens == 440,
      (j4.tok_in, j4.cost, j4.tokens))
tr = w._panel_agent_transcript(cid4, j4.uid, 0)
check("the window (and the pop-out) get the bill too", "$0.0060" in (tr.get("spend") or ""),
      tr.get("spend"))
KEEP.append(j4)   # H1: the pop-out section talks to j4 again

cid4b = new_chat("unpriced")
as_lead(cid4b)
cl = use(Client([resp("Local report.", None, {"prompt_tokens": 800, "completion_tokens": 20})]))
j4b, _a = hire("Local model work.", mode="read")
wait_until(lambda: j4b.state == "idle", 30)
pr = panel_row(cid4b, j4b.uid)
check("*** a local server's agent shows tokens and NO money (never a fake $0) ***",
      pr.get("spend") == "800 in / 20 out" and "$" not in pr.get("spend", ""), pr.get("spend"))
cid4c = new_chat("priced")
as_lead(cid4c)
app._AGENT_PRICE[app._agent_ctx_key(URL, "m")] = (1e-6, 2e-6)
cl = use(Client([resp("Priced report.", None, {"prompt_tokens": 1000, "completion_tokens": 100})]))
j4c, _a = hire("Priced work.", mode="read")
wait_until(lambda: j4c.state == "idle", 30)
check("with no usage.cost the endpoint's published price is used",
      abs(j4c.cost - 0.0012) < 1e-12 and j4c.cost_n == 1, (j4c.cost, j4c.cost_n))
app._AGENT_PRICE.clear()
cid4d = new_chat("nousage")
as_lead(cid4d)
cl = use(Client([resp("No usage at all.")]))
j4d, _a = hire("No usage.", mode="read")
wait_until(lambda: j4d.state == "idle", 30)
check("a reply with no usage is an UNPRICED reply, not a free one",
      j4d.cost_gap == 1 and j4d.cost_n == 0 and
      panel_row(cid4d, j4d.uid).get("spend", "x") == "", (j4d.cost_gap, j4d.cost_n))
old_row = {"id": "x1", "task": "t", "state": "ok", "tokens": 5}
check("a row from before Batch G has no spend (the token count shows instead)",
      app.agent_row_spend(old_row) == "" and app.agents_of({"agents": [old_row]})[0]["spend"] == "")
page = (HERE / "web_ui.html").read_text(encoding="utf-8")
check("the roster row shows the spend, falling back to the token count",
      "if (x.spend) bits.push(x.spend);" in page and
      "else if (x.tokens) bits.push(agentTok(x.tokens));" in page)

# ══ 5. the desktop nudge ═════════════════════════════════════════════════════════════════════
print("=== 5. the desktop nudge ===")
check("*** no real window -> the OS is never touched (the test harness, headless use) ***",
      getattr(w, "_win", None) is None and REAL_ATTENTION(w, "x") is False)
app.AGENT_NOTIFY_GAP_S = 0.0
w.settings.setdefault("tool_permissions", {})["read_local_file"] = "ask"
(WS / "notes.md").write_text("NOTES-BODY\n", encoding="utf-8")


def child_perm(kw, n):
    if n == 0:
        return resp("", [tcall("p1", "read_local_file", {"path": str(WS / "notes.md")})])
    return resp("finished")


NUDGES.clear()
cid5 = new_chat("nudge")
as_lead(cid5)
use(Client(child_perm))
j5, _a = hire("Read with permission.", mode="read")
check("the agent waits on a permission card", wait_until(lambda: j5.state == "waiting_permission",
                                                           30), j5.state)
wait_until(lambda: len(NUDGES) >= 1, 5.0)
check("*** a permission card nudges the user, naming the agent and the tool ***",
      len(NUDGES) == 1 and j5.name in NUDGES[0] and "read_local_file" in NUDGES[0], NUDGES)
w._agent_answer_permission(cid5, j5.uid, "deny")
wait_until(lambda: j5.state == "idle", 30)
app.AGENT_NOTIFY_GAP_S = 3600.0
NUDGES.clear()
w._agent_notify_t = 0.0
use(Client(child_perm))
j5b, _a = hire("Read again.", mode="read")
wait_until(lambda: j5b.state == "waiting_permission", 60)
use(Client(child_perm))
j5c, _a = hire("And again.", mode="read")
wait_until(lambda: j5c.state == "waiting_permission", 60)
check("two agents are waiting on cards at once",
      j5b.state == "waiting_permission" and j5c.state == "waiting_permission",
      (j5b.state, j5c.state))
# The nudge is sent just AFTER the state flips, on the agent's thread: give a second nudge time to
# land, so a broken rate limit cannot slip past this check under load.
wait_until(lambda: len(NUDGES) >= 2, 2.0)
check("*** two cards inside the gap are ONE nudge ***", len(NUDGES) == 1, NUDGES)
for j in (j5b, j5c):
    w._agent_answer_permission(cid5, j.uid, "deny")
wait_until(lambda: j5b.state == "idle" and j5c.state == "idle", 30)
app.AGENT_NOTIFY_GAP_S = 0.0
w.settings["agent_notify"] = False
NUDGES.clear()
use(Client(child_perm))
j5d, _a = hire("Quietly.", mode="read")
wait_until(lambda: j5d.state == "waiting_permission", 30)
wait_until(lambda: len(NUDGES) >= 1, 1.5)
check("with the setting off there is no nudge", NUDGES == [], NUDGES)
w._agent_answer_permission(cid5, j5d.uid, "deny")
wait_until(lambda: j5d.state == "idle", 30)
w.settings["agent_notify"] = True
w.settings["tool_permissions"]["read_local_file"] = "always"


def child_ask(kw, n):
    if n == 0:
        return resp("", [tcall("q1", "ask_lead", {"question": "main or dev?"})])
    return resp("thanks")


NUDGES.clear()
w.settings["agent_autowake"] = True
w._agent_autowake_request = lambda chat_id: None          # no lead turn is started in a test
use(Client(child_ask))
j6, _a = hire("Ask something.", mode="read")
wait_until(lambda: j6.state == "waiting_on_lead", 30)
wait_until(lambda: len(NUDGES) >= 1, 1.5)
check("a question the lead will answer (auto-wake on) does NOT nudge", NUDGES == [], NUDGES)
w._agent_deliver(j6, "main", "lead")
wait_until(lambda: j6.state == "idle", 30)
w.settings["agent_autowake"] = False
use(Client(child_ask))
j6b, _a = hire("Ask again.", mode="read")
wait_until(lambda: j6b.state == "waiting_on_lead", 30)
wait_until(lambda: len(NUDGES) >= 1, 5.0)
check("*** with auto-wake off the question nudges the user ***",
      len(NUDGES) == 1 and "question" in NUDGES[0], NUDGES)
w._agent_deliver(j6b, "dev", "user")
wait_until(lambda: j6b.state == "idle", 30)
NUDGES.clear()
real_reason = app.agent_hung_reason
app.agent_hung_reason = lambda job, now=None: "no output for 9m" if job is j6b else ""
w._agent_hung_scan()
w._agent_hung_scan()
app.agent_hung_reason = real_reason
w._agent_hung_scan()
check("*** a newly hung agent nudges once (not on every scan) ***",
      len(NUDGES) == 1 and "stuck" in NUDGES[0], NUDGES)
# the real attention call, against a fake user32: only when we are NOT in front
w._win = object()
calls = {"flash": 0}
if os.name == "nt":
    import ctypes as _ct
    real_windll = _ct.windll

    class _U32:
        def __init__(self, fg_mine):
            self.fg_mine = fg_mine

        def GetForegroundWindow(self):
            return 1

        def GetWindowThreadProcessId(self, h, ref):
            ref._obj.value = (os.getpid() if (h == 1 and self.fg_mine) or h == 7 else 99999)
            return 0

        def EnumWindows(self, cb, l):
            cb(7, 0)
            return 1

        def IsWindowVisible(self, h):
            return 1

        def GetWindowTextLengthW(self, h):
            return 5

        def FlashWindowEx(self, ref):
            calls["flash"] += 1
            return 1

    class _K32:
        def GetCurrentProcessId(self):
            return os.getpid()

    w.settings["notify_sound"] = False
    try:
        _ct.windll = NS(user32=_U32(True), kernel32=_K32())
        r_front = REAL_ATTENTION(w, "x")
        f_front = calls["flash"]
        _ct.windll = NS(user32=_U32(False), kernel32=_K32())
        r_back = REAL_ATTENTION(w, "x")
    finally:
        _ct.windll = real_windll
    check("*** in front -> no flash; behind another window -> our window flashes ***",
          r_front is False and f_front == 0 and r_back is True and calls["flash"] == 1,
          (r_front, f_front, r_back, calls))
else:
    print("SKIP the attention call is Windows-only")
w._win = None

# ══ 6. the pop-out ═══════════════════════════════════════════════════════════════════════════
print("=== 6. the pop-out ===")
WINS = []


class FakeWin:
    def __init__(self, title, kw):
        self.title, self.kw = title, kw
        self.events = NS(closed=self)
        self.handlers = []
        self.shown = self.destroyed = 0

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def restore(self):
        pass

    def show(self):
        self.shown += 1

    def destroy(self):
        self.destroyed += 1

    def close(self):
        for fn in self.handlers:
            fn()


def fake_create(title, **kw):
    win = FakeWin(title, kw)
    WINS.append(win)
    return win


real_webview = web_main.webview
web_main.webview = NS(create_window=fake_create)
api = web_main.Api(w)
w.current_chat_id = cid4
r = api.panel_agent_popout(j4.uid)
check("*** Pop out opens ONE new OS window for the agent ***", r.get("ok") and len(WINS) == 1, r)
pw = WINS[0] if WINS else FakeWin("", {})
check("it shows the pop-out page with its own pinned bridge",
      pw.kw.get("html") == web_main.POPOUT_HTML and
      isinstance(pw.kw.get("js_api"), web_main.PopoutApi) and j4.id in pw.title, pw.title)
r = api.panel_agent_popout(j4.uid)
check("a second click brings the same window forward (no second window)",
      r.get("ok") and len(WINS) == 1 and pw.shown == 1, r)
pa = pw.kw.get("js_api")
w.current_chat_id = cid5                     # the main window moves to another conversation
st = pa.state(0) if pa else {}
check("*** the pop-out stays on ITS agent after the main window switches chat ***",
      st.get("ok") is True and st.get("agent") == j4.id and st.get("entries"), st.get("note"))
_pm = pa.message("thanks")
check("it can talk to the agent (same path as the in-app window)",
      _pm.get("ok") is True, (_pm, j4.state, j4.name))
check("it offers only the in-app window's controls",
      pa.control("delete").get("ok") is False and "not a control" in pa.control("x")["note"])
check("the bridge exposes no attributes, only methods (underscored state)",
      all(k.startswith("_") for k in vars(pa)))
r = api.panel_agent_popout(j6.uid)           # j6 belongs to cid5 (now current): allowed
check("another agent gets its own window", r.get("ok") and len(WINS) == 2)
w.current_chat_id = cid4
r = api.panel_agent_popout(j6.uid)
check("*** another conversation's agent is refused (no window) ***",
      r.get("ok") is False and len(WINS) == 2, r)
pw.close()
r = api.panel_agent_popout(j4.uid)
check("closing the window forgets it - the next click opens a fresh one",
      r.get("ok") and len(WINS) == 3)
api._popouts_close()
check("the main window closing takes every pop-out with it",
      WINS[1].destroyed == 1 and WINS[2].destroyed == 1)
web_main.webview = None
api2 = web_main.Api(w)
r = api2.panel_agent_popout(j4.uid)
check("no pywebview -> a clear refusal, not a crash", r.get("ok") is False, r)
web_main.webview = real_webview
check("the in-app window has a Pop out button that calls the bridge",
      'data-pop="\' + pEsc(x.id)' in page and 'call("panel_agent_popout", po.dataset.pop)' in page)
check("Api.panel_agent_popout exists (the bridge-completeness gate needs it)",
      callable(getattr(web_main.Api, "panel_agent_popout", None)))
ph = web_main.POPOUT_HTML
check("the pop-out page uses only its pinned bridge methods",
      all(s in ph for s in ("a.state(", "a.message(", "a.control(", "a.permission(",
                            "pywebviewready")) and "call(" not in ph.replace("a.control(", ""))
check("the pop-out escapes model text (one esc() for every interpolation of entry text)",
      "esc(t)" in ph and "innerHTML = P.entries.length" in ph)

# ══ 7. TEAM_NOTES.md ═════════════════════════════════════════════════════════════════════════
print("=== 7. team notes ===")
w.settings["agent_team_notes"] = False
cid7 = new_chat("notes")
as_lead(cid7, "Shop")
off = w._tool_team_notes("replace", "Use tabs.")
check("*** off by default: the tool refuses and says where to turn it on ***",
      off.startswith("ERROR") and "Settings" in off, off)
check("and nothing was written", not (AGROOT / app.AGENT_TEAM_NOTES_DIR).exists())
w.settings["agent_team_notes"] = True
r = w._tool_team_notes("replace", "# Conventions\n- 4-space indents\n- tests live in tests/")
path = app.agent_team_notes_path(cid7, "Shop")
check("replace writes the project's TEAM_NOTES.md", path.is_file() and
      "4-space" in path.read_text(encoding="utf-8") and "replaced" in r, r)
check("*** it lives in the app's own _agents/_team folder, never the user's project ***",
      path.is_relative_to(AGROOT / app.AGENT_TEAM_NOTES_DIR) and
      not (PROJ_ROOT / "Shop" / "TEAM_NOTES.md").exists(), str(path))
check("the team folder is never pruned as a workspace",
      app.AGENT_TEAM_NOTES_DIR.startswith("_"))
r = w._tool_team_notes("append", "- never touch vendor/")
check("append adds to it", "vendor/" in path.read_text(encoding="utf-8") and
      "4-space" in path.read_text(encoding="utf-8"))
r = w._tool_team_notes("read")
check("read returns it", "4-space" in r and "vendor/" in r, r)
check("no action + no text = read", "4-space" in w._tool_team_notes())
r = w._tool_team_notes("replace", "z" * 7000)        # the cap is 6,000 chars
check("over the cap is refused, the old notes kept", r.startswith("ERROR") and
      "vendor/" in path.read_text(encoding="utf-8"), r)
check("a bad action is refused", w._tool_team_notes("delete", "x").startswith("ERROR"))
cl = use(Client([resp("first done"), resp("second done"), resp("third done")]))
j7, _a = hire("Do part one.", mode="read")
check("it finishes", wait_until(lambda: j7.state == "idle", 30), j7.state)
t1 = user_text(cl.calls[0]) if cl.calls else ""
check("*** the agent's first task carries the team notes ***",
      "# Team notes" in t1 and "4-space" in t1 and "vendor/" in t1, t1[-400:])
check("they are not in the system brief (the cached prefix stays the same)",
      "4-space" not in str(cl.calls[0]["messages"][0]["content"]))
check("*** the agent has no tool to write them ***", "team_notes" not in tool_names(cl.calls[0]))
as_lead(cid7, "Shop")
w._tool_message_agent(id=j7.id, text="Do part two.")
wait_until(lambda: j7.state == "idle" and j7.task_no == 2 and len(cl.calls) >= 2, 30)
t2 = all_text(cl.calls[1]).split("Do part two.", 1)[-1] if len(cl.calls) > 1 else ""
check("a follow-up with UNCHANGED notes does not resend them", "# Team notes" not in t2, t2[-300:])
w._tool_team_notes("append", "- prefer pathlib")
as_lead(cid7, "Shop")
w._tool_message_agent(id=j7.id, text="Do part three.")
wait_until(lambda: j7.state == "idle" and j7.task_no == 3 and len(cl.calls) >= 3, 30)
t3 = all_text(cl.calls[2]).split("Do part three.", 1)[-1] if len(cl.calls) > 2 else ""
check("*** a follow-up after the notes CHANGED gets them again, marked updated ***",
      "UPDATED" in t3 and "prefer pathlib" in t3, t3[-400:])
w.settings["agent_team_notes"] = False
cl = use(Client([resp("quiet")]))
j7b, _a = hire("No notes now.", mode="read")
wait_until(lambda: j7b.state == "idle", 30)
check("turned off again -> agents are not given them",
      "# Team notes" not in user_text(cl.calls[0]) if cl.calls else False)
w.settings["agent_team_notes"] = True
cid7c = new_chat("chatnotes")
as_lead(cid7c, "")
w._tool_team_notes("replace", "chat-only convention")
cpath = app.agent_team_notes_path(cid7c, "")
check("with no project the notes are per conversation", cpath.is_file() and
      cpath.parent.name.startswith("chat-") and cpath != path)
w.load_chat(cid7c)
w.current_chat_id = cid7c
w.delete_chat(False)
check("*** deleting the conversation takes its notes with it ***",
      not cpath.exists() and path.is_file(), (cpath.exists(), path.is_file()))

# ══ 8. page scripts parse ════════════════════════════════════════════════════════════════════
print("=== 8. scripts ===")
node = shutil.which("node")
if node:
    for nm, html in (("web_ui.html", page), ("settings_ui.html", ui), ("pop-out", ph)):
        bad_n = 0
        for i, blk in enumerate(re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)):
            f = tmp / ("chk_%d.js" % i)
            f.write_text(blk, encoding="utf-8")
            p = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
            bad_n += p.returncode != 0
        check("%s script parses (node --check)" % nm, bad_n == 0)
else:
    print("SKIP node is not installed")

for j in list(w._agent_reg().values()):
    try:
        j.ctx.cancel.set()
    except Exception:
        pass
print("\n%d passed, %d failed" % (ok, fail))
shutil.rmtree(str(tmp), ignore_errors=True)
sys.exit(1 if fail else 0)
