# -*- coding: utf-8 -*-
r"""Agent-team SOW Batch B: agents are BACKGROUND jobs.

THE CLAIMS THIS SUITE PROTECTS, most expensive to lose first:

1. The lead is not blocked. delegate_task returns at once with an id; the lead does OTHER tool
   work while the agent is still running, and only then reads the report (section 2). Before
   Batch B a 2-child review cost 339.8 s of a lead doing nothing.

2. An agent answers for the chat that HIRED it, not for whatever the lead runs now. Its project
   (shell allowlist), temperature, chat record and permission anti-spam list are frozen at hire
   time (section 3). Every one of those used to be read off the app's per-turn fields, which
   the lead's NEXT turn overwrites - possibly for another chat.

3. Stop is the lead's brake, not the team's (D1). Stop leaves agents working; stop_agent ends
   one, and kills a command it is running with its whole process tree (sections 4, 5).

4. Concurrency is capped and the rest queue: a 5th agent waits for a free slot (section 6).

5. The lead hears about its team without polling: a [Team update] at its next step, riding on
   the user's message at turn start (never two user messages in a row), and the "team" key
   never reaches the wire (section 7).
"""
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agB_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402
# Workspaces (and agent transcripts beneath them) go to this run's temp folder, never the real
# _agents/ beside the source - this suite used to leave ~20 copies there per run (found in Batch F).
app.agent_workspace_root = lambda: tmp / "_agents"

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
# Batch E streams agent requests; this suite's fake client tells the lead from an agent by the
# `stream` flag, so agents stay non-streaming here (streaming is tested in the Batch E suite).
app.AGENT_STREAM = False

WS = tmp / "ws"
WS.mkdir(exist_ok=True)
(WS / "notes.md").write_text("LEAD-READ-THIS\n", encoding="utf-8")
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
w.settings.setdefault("tool_permissions", {})["run_shell"] = "always"
# Batch D: auto-wake (D2) would start real lead turns here, where tools are called with no turn
# running - and take the team inbox this suite reads. Tested in test_agents_employees_d.py.
w.settings["agent_autowake"] = False
check("WebApp() built headlessly", w is not None)


# ── fakes ────────────────────────────────────────────────────────────────────────────
def resp(text="", tool_calls=None, usage=None):
    msg = types.SimpleNamespace(content=text, tool_calls=tool_calls or [],
                                reasoning_content=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, delta=None)],
                                 usage=usage)


def tcall(cid, name, args):
    return types.SimpleNamespace(id=cid, function=types.SimpleNamespace(
        name=name, arguments=json.dumps(args)))


def chunk(content=None, tool_calls=None):
    d = types.SimpleNamespace(content=content, tool_calls=tool_calls or [],
                              reasoning_content=None, model_extra={})
    return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=d)], model="m",
                                 usage=None)


def tcd(i, cid, name, args):
    return [types.SimpleNamespace(index=i, id=cid, function=types.SimpleNamespace(
        name=name, arguments=json.dumps(args)))]


class Completions:
    """Serves the lead (stream=True) and every agent (stream=False). Agent replies come from
    `child`, a function (kwargs, n) -> response, so a test can block an agent on an Event."""

    def __init__(self, parent=None, child=None):
        self.parent = list(parent or [])
        self.child = child or (lambda kw, n: resp("DEFAULT-REPORT"))
        self.parent_calls = []
        self.child_calls = []
        self.lock = threading.Lock()

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        if kw.get("stream"):
            n = len(self.parent_calls)
            self.parent_calls.append(kw)
            f = self.parent[n] if n < len(self.parent) else (lambda k: [chunk(content="end")])
            return iter(f(kw))
        with self.lock:
            n = len(self.child_calls)
            self.child_calls.append(kw)
        return self.child(kw, n)


class Client:
    def __init__(self, parent=None, child=None):
        self.chat = types.SimpleNamespace(completions=Completions(parent, child))


def use(client):
    w._get_client = lambda: client
    w._client_for = lambda *a, **k: client
    return client


def new_chat(title, **fields):
    cid = "c%d_%s" % (len(w.chats["chats"]) + 1, title)
    chat = {"title": title, "messages": [{"role": "user", "content": "go"}],
            "created": 0, "updated": 0}
    chat.update(fields)
    w.chats["chats"][cid] = chat
    w.chats["order"].append(cid)
    return cid


def as_lead(cid, project="", temperature=None):
    """What _chat_worker captures on the main thread at turn start."""
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._run_project = project
    w._run_temperature = temperature
    w._delegate_calls_this_turn = 0
    w._stop_event.clear()


def ids_of(ack):
    return re.findall(r"^- (ag\d+) ", ack, re.M)


def job(jid):
    return w._agent_reg().get(jid)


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


def wait_done(jids, timeout=60.0):
    return wait_until(lambda: all(job(j) and job(j).state in app.AGENT_TERMINAL for j in jids),
                      timeout)


def settle():
    """Let every running agent end before the next section (they share the global cap)."""
    for j in list(w._agent_reg().values()):
        if j.state not in app.AGENT_TERMINAL:
            j.ctx.cancel.set()
    wait_until(lambda: all(j.state in app.AGENT_TERMINAL for j in w._agent_reg().values()), 30)


# ══ 1. registry basics ═══════════════════════════════════════════════════════════════
print("=== 1. registration ===")
for n in ("check_agents", "stop_agent"):
    check("%s has a schema" % n, n in app.TOOL_SCHEMAS)
    check("%s has a chip" % n, n in [t[0] for t in app.TOOLS])
    check("%s defaults to always" % n, app.DEFAULT_PERMS.get(n) == "always")
    check("%s is NOT offered to an agent (no team-of-teams)" % n,
          n not in app.AGENT_ALLOWED_TOOLS and n not in app.AGENT_WRITE_TOOLS)
    check("%s is refused in plan mode" % n, n not in app.PLAN_ALLOWED_TOOLS)
d = app.TOOL_SCHEMAS["delegate_task"]["function"]["description"]
check("the delegate_task description says it returns at once", "AT ONCE" in d, d[:120])
check("and no longer claims the agent is read-only", "read-only" not in d.lower(), d[:200])
check("delegate_task takes a name", "name" in
      app.TOOL_SCHEMAS["delegate_task"]["function"]["parameters"]["properties"])
check("auto names come from the task", app.agent_auto_name("Review the parser now", 3)
      == "review-the-parser-3", app.agent_auto_name("Review the parser now", 3))
check("result states map onto the three terminal states",
      [app.agent_result_state(r) for r in ({"state": "done", "report": "x"},
                                           {"state": "capped", "report": "x"},
                                           {"state": "done", "report": "  "},
                                           {"state": "stopped"}, {"state": "error"})]
      == ["done", "done", "failed", "cancelled", "failed"])

# ══ 2. the lead keeps working ════════════════════════════════════════════════════════
print("\n=== 2. the lead does other work while the agent runs ===")
gate = threading.Event()
seen_while_reading = {}


def child_blocked(kw, n):
    gate.wait(30)
    return resp("BG-REPORT: the answer is 42")


def lead_step2(kw):
    # The lead's SECOND request, after its own read_local_file ran. The agent must still be
    # working at this moment - that is the whole point.
    j = next(iter(x for x in w._agent_reg().values() if x.task.startswith("Find 42")), None)
    seen_while_reading["state"] = j.state if j else None
    tools = [m for m in kw["messages"] if m.get("role") == "tool"]
    seen_while_reading["read"] = any("LEAD-READ-THIS" in str(m.get("content")) for m in tools)
    gate.set()
    return [chunk(tool_calls=tcd(0, "p3", "check_agents", {"wait": 60})), chunk()]


cid2 = new_chat("lead")
as_lead(cid2)
cli = use(Client(parent=[
    lambda k: [chunk(tool_calls=tcd(0, "p1", "delegate_task",
                                    {"task": "Find 42.", "name": "finder"})), chunk()],
    lambda k: [chunk(tool_calls=tcd(0, "p2", "read_local_file",
                                    {"path": str(WS / "notes.md")})), chunk()],
    lead_step2,
    lambda k: [chunk(content="all done"), chunk()]],
    child=child_blocked))
w._busy = True
t0 = time.time()
th = threading.Thread(target=w._chat_worker_inner,
                      args=(cid2, list(w.chats["chats"][cid2]["messages"])), daemon=True)
th.start()
wait_until(lambda: len(cli.chat.completions.parent_calls) >= 4, 60)
th.join(20)
w._busy = False
msgs = w.chats["chats"][cid2]["messages"]
wait_until(lambda: len([m for m in w.chats["chats"][cid2]["messages"]
                        if m.get("role") == "tool"]) >= 3, 10)
msgs = w.chats["chats"][cid2]["messages"]
tools = [m for m in msgs if m.get("role") == "tool"]
check("the lead made all four requests", len(cli.chat.completions.parent_calls) == 4,
      len(cli.chat.completions.parent_calls))
check("*** the lead's own read ran while the agent was STILL RUNNING ***",
      seen_while_reading.get("state") == "running" and seen_while_reading.get("read"),
      seen_while_reading)
check("the hire result is an ack with the id and the name, not the report",
      len(tools) >= 1 and "finder" in tools[0]["content"] and "BG-REPORT" not in
      tools[0]["content"], tools[0]["content"][:200] if tools else None)
check("check_agents delivered the report", len(tools) >= 3 and "BG-REPORT" in tools[2]["content"],
      tools[2]["content"][:300] if len(tools) >= 3 else tools)
jid2 = ids_of(tools[0]["content"])[0] if tools else ""
check("the job is idle (Batch D: an employee stays) and marked read", job(jid2) and job(jid2).state == "idle"
      and job(jid2).read, job(jid2) and (job(jid2).state, job(jid2).read))
check("a durable row landed in the hiring chat",
      any(r.get("job") == jid2 for r in (w.chats["chats"][cid2].get("agents") or [])),
      w.chats["chats"][cid2].get("agents"))
again = w._tool_check_agents()
check("a second check does not repeat a report already read",
      "already delivered" in again and "BG-REPORT" not in again, again[:300])
named = w._tool_check_agents(ids=[jid2])
check("naming the agent shows its report again", "BG-REPORT" in named, named[:300])
by_name = w._tool_check_agents(ids=w._agent_reg()[jid2].name)   # H1: a team name, not "finder"
check("an agent can be named by its name too", "BG-REPORT" in by_name, by_name[:200])
check("an unknown id is an ERROR that lists who exists",
      w._tool_check_agents(ids=["ag999"]).startswith("ERROR") and jid2 in
      w._tool_check_agents(ids=["ag999"]))
settle()

# ══ 3. the agent's context is frozen at hire time ════════════════════════════════════
print("\n=== 3. a chat switch mid-run changes nothing for the agent ===")
gate3 = threading.Event()
spy = {}
_orig_exec = w._execute_tool


def spy_exec(name, args, *a, **k):
    if getattr(app._agent_state(), "ctx", None) is not None:
        spy.setdefault("calls", []).append({
            "chat": w._ctx_chat_id(), "project": w._ctx_project(),
            "plan_chat_is_A": w._plan_chat() is w.chats["chats"].get(cidA),
            "unanswered_is_own": w._ctx_unanswered() is not getattr(w, "_unanswered_prompts", None),
        })
    return _orig_exec(name, args, *a, **k)


def child3(kw, n):
    spy.setdefault("temps", []).append(kw.get("temperature"))
    if n == 0:
        gate3.wait(30)
        return resp("", [tcall("x1", "read_local_file", {"path": str(WS / "notes.md")})])
    return resp("CTX-REPORT")


cidA = new_chat("A", temperature="0.1")
cidB = new_chat("B", temperature="1.9")
as_lead(cidA, project="proj-a", temperature=0.1)
w._execute_tool = spy_exec
use(Client(child=child3))
ack = w._tool_delegate_task(task="Context test.")
jA = ids_of(ack)[0]
check("the agent froze its hiring chat", job(jA).ctx.chat_id == cidA, job(jA).ctx.chat_id)
check("and its project", job(jA).ctx.project == "proj-a", job(jA).ctx.project)
check("and its temperature", job(jA).ctx.temperature == 0.1, job(jA).ctx.temperature)
# the lead moves on to ANOTHER chat's turn
as_lead(cidB, project="proj-b", temperature=1.9)
w._unanswered_prompts = ["run_shell"]
gate3.set()
wait_done([jA])
w._execute_tool = _orig_exec
check("the agent ran its tool", bool(spy.get("calls")), spy)
c0 = (spy.get("calls") or [{}])[0]
check("*** inside the agent, the chat is still A ***", c0.get("chat") == cidA, c0)
check("*** and the project is still proj-a (the shell allowlist key) ***",
      c0.get("project") == "proj-a", c0)
check("_plan_chat() resolves to chat A on the agent's thread", c0.get("plan_chat_is_A"), c0)
check("the agent has its OWN unanswered-prompt list", c0.get("unanswered_is_own"), c0)
check("*** every request carried A's temperature, not B's ***",
      spy.get("temps") and all(t == 0.1 for t in spy["temps"]), spy.get("temps"))
check("the row landed in chat A", any(r.get("job") == jA for r in
                                      (w.chats["chats"][cidA].get("agents") or [])))
check("and NOT in chat B", not any(r.get("job") == jA for r in
                                   (w.chats["chats"][cidB].get("agents") or [])))
# _chat_mutate by explicit id, from a thread whose own chat is B
res = {}
tm = threading.Thread(target=lambda: res.setdefault("ok", w._chat_mutate(
    lambda c: c.__setitem__("marker", "hit"), cidA)))
tm.start()
tm.join(10)
check("_chat_mutate(fn, chat_id) writes the NAMED chat", w.chats["chats"][cidA].get("marker")
      == "hit" and "marker" not in w.chats["chats"][cidB], res)
w._unanswered_prompts = []
settle()

# ══ 4. Stop is the lead's brake, not the team's ══════════════════════════════════════
print("\n=== 4. Stop leaves the agent working ===")
gate4 = threading.Event()
use(Client(child=lambda kw, n: (gate4.wait(30), resp("SURVIVED-STOP"))[1]))
cid4 = new_chat("stop")
as_lead(cid4)
j4 = ids_of(w._tool_delegate_task(task="Survive stop."))[0]
w._stop_event.set()
time.sleep(0.3)
check("after Stop the agent is still running", job(j4).state == "running", job(j4).state)
# the permission predicate bound on an agent thread ignores the lead's Stop
pc = {}


def bind_pc():
    st = app._agent_state()
    st.ctx = job(j4).ctx
    try:
        pc["fn"] = w._perm_cancel_fn()
        pc["title"] = w._perm_title_prefix()
        pc["abort"] = w._abort_requested()
    finally:
        st.ctx = None


tb = threading.Thread(target=bind_pc)
tb.start()
tb.join(5)
check("an agent's permission prompt is NOT cancelled by the lead's Stop", pc["fn"]() is False)
check("an agent's command is NOT aborted by the lead's Stop", pc["abort"] is False)
check("the prompt names the agent", j4 in pc["title"], pc["title"])
check("the lead's own prompt IS cancelled by Stop", w._perm_cancel_fn()() is True)
gate4.set()
wait_done([j4])
w._stop_event.clear()
check("the agent finished normally after the Stop", job(j4).state == "idle" and
      "SURVIVED-STOP" in job(j4).report_text, (job(j4).state, job(j4).report_text[:100]))
check("and its predicate turns True once IT is cancelled",
      (job(j4).ctx.cancel.set(), pc["fn"]())[1] is True)
settle()

# ══ 5. stop_agent kills a running command's process tree ═════════════════════════════
print("\n=== 5. stop_agent kills a running ping -t tree ===")
MARK = "127.0.0.%d" % (100 + os.getpid() % 100)


def pings():
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='PING.EXE'\" | "
             "Where-Object { $_.CommandLine -like '*%s*' } | Measure-Object).Count" % MARK],
            capture_output=True, text=True, timeout=60)
        return int((out.stdout or "0").strip() or 0)
    except Exception:
        return -1


def child5(kw, n):
    if n == 0:
        return resp("", [tcall("sh1", "run_shell", {"command": "ping -t %s" % MARK,
                                                    "timeout": 600})])
    return resp("after the kill")


use(Client(child=child5))
cid5 = new_chat("kill")
as_lead(cid5)
j5 = ids_of(w._tool_delegate_task(task="Run a ping forever."))[0]
started = wait_until(lambda: pings() >= 1, 60)
check("the agent's ping -t is running", started, pings())
t_stop = time.time()
out5 = w._tool_stop_agent(id=j5)
check("stop_agent says it is stopping", "stopping" in out5, out5)
wait_done([j5], 60)
took = time.time() - t_stop
check("*** the agent's task ended within seconds of stop_agent (it stays, idle) ***", job(j5).state == "idle"
      and took < 20, (job(j5).state, round(took, 1), job(j5).error))
gone = wait_until(lambda: pings() == 0, 20)
check("*** and the ping process tree is gone ***", gone, pings())
check("its report says it was cancelled", "cancel" in job(j5).report_text.lower(),
      job(j5).report_text[:200])
check("stopping it again says it is idle, nothing to stop",
      "idle" in w._tool_stop_agent(id=j5) and job(j5).state == "idle")
check("retire=true lets it go", "retired" in w._tool_stop_agent(id=j5, retire=True)
      and job(j5).state == "retired", job(j5).state)
check("stopping an unknown agent is an ERROR", w._tool_stop_agent(id="ag-nope").startswith("ERROR"))
settle()

# ══ 6. the 5th agent queues ═════════════════════════════════════════════════════════
print("\n=== 6. concurrency cap and queue ===")
gate6 = threading.Event()
use(Client(child=lambda kw, n: (gate6.wait(30), resp("Q-REPORT"))[1]))
cid6 = new_chat("queue")
as_lead(cid6)
ack6 = w._tool_delegate_task(tasks=[{"task": "job %d" % i} for i in range(app.AGENT_MAX_PARALLEL + 1)])
ids6 = ids_of(ack6)
check("all five were hired in one call", len(ids6) == app.AGENT_MAX_PARALLEL + 1, ack6)
states = [job(j).state for j in ids6]
check("*** four run and the fifth is queued ***",
      states.count("running") == app.AGENT_MAX_PARALLEL and states[-1] == "queued", states)
check("the ack says the fifth is queued", "queued" in ack6, ack6)
roster = w._tool_check_agents()
check("check_agents shows the queue", "QUEUED" in roster and "RUNNING" in roster, roster[:300])
rows = w._panel_agents(w.chats["chats"][cid6])
check("the Agents tab lists the live agents", sum(1 for r in rows if r.get("live")) == 5,
      [r.get("state") for r in rows])
lr = w._panel_agent_report(cid6, job(ids6[0]).uid)   # Batch C: cards are keyed by uid
check("clicking a live card says what it is doing", lr.get("ok") and "working" in lr.get("note", ""),
      lr)
out_q = w._tool_stop_agent(id=ids6[-1])
check("a queued agent is cancelled at once", job(ids6[-1]).state == "cancelled", out_q)
w._delegate_calls_this_turn = 0
ack6b = w._tool_delegate_task(task="the replacement")
j6b = ids_of(ack6b)[0]
check("a new hire queues behind the four", job(j6b).state == "queued", job(j6b).state)
gate6.set()
check("when slots free up, the queued one starts and finishes idle",
      wait_done(ids6[:-1] + [j6b], 60) and job(j6b).state == "idle", job(j6b).state)
# the per-chat ceiling. Batch D: it is the ROSTER cap - idle agents count (they are employees),
# and the longest-idle are retired to make room; agents still working never are.
gate6.clear()
w._delegate_calls_this_turn = 0
fill = w._tool_delegate_task(tasks=[{"task": "t%d" % i} for i in range(app.AGENT_ROSTER_MAX)])
check("a full hire retires idle agents to make room, and says so",
      not fill.startswith("ERROR") and "retired" in fill, fill[:300])
w._delegate_calls_this_turn = 0
over = w._tool_delegate_task(task="one too many")
check("a chat cannot hold more than AGENT_ROSTER_MAX working agents",
      over.startswith("ERROR") and str(app.AGENT_ROSTER_MAX) in over, over[:200])
check("too many in one call is refused", w._tool_delegate_task(
    tasks=[{"task": "v"}] * (app.AGENT_MAX_TASKS_PER_CALL + 1)).startswith("ERROR"))
gate6.set()
settle()

# ══ 7. the team inbox ═══════════════════════════════════════════════════════════════
print("\n=== 7. the team inbox ===")
use(Client(child=lambda kw, n: resp("INBOX-REPORT")))
cid7 = new_chat("inbox")
as_lead(cid7)
j7 = ids_of(w._tool_delegate_task(task="Inbox test.", name="mailer"))[0]
wait_done([j7])
note = w._agent_inbox_take(cid7)
check("a finished agent is announced", "Team update" in note and j7 in note and
      w._agent_reg()[j7].name in note, note)   # H1: its team name
check("the announcement says it is automated", "not from the user" in note, note)
check("it tells the lead how to read the report", "check_agents" in note, note)
check("it is announced ONCE", w._agent_inbox_take(cid7) == "")
check("being announced is not the same as being read", job(j7).read is False)
check("a chat with no agents hears nothing", w._agent_inbox_take(new_chat("quiet")) == "")
# on the wire
msgs7 = [{"role": "user", "content": "hello", "team": note}]
wire = app._prepare_request_messages(msgs7, stamp=False)
check("*** the team note rides ON the user message (no second user message) ***",
      len(wire) == 1 and "hello" in wire[0]["content"] and "Team update" in wire[0]["content"],
      wire)
check("*** the 'team' key itself never reaches the wire ***", "team" not in wire[0], wire[0].keys())
wire2 = app._prepare_request_messages([{"role": "user", "content": note, "teamauto": 1}],
                                      stamp=False)
check("a standalone update loses its teamauto marker on the wire", "teamauto" not in wire2[0])
# the worker attaches it at turn start
j7b = ids_of((setattr(w, "_delegate_calls_this_turn", 0),
              w._tool_delegate_task(task="Inbox two."))[1])[0]
wait_done([j7b])
cli7 = use(Client(parent=[lambda k: [chunk(content="noted"), chunk()]],
                  child=lambda kw, n: resp("x")))
w.chats["chats"][cid7]["messages"] = [{"role": "user", "content": "next question"}]
w._busy = True
th7 = threading.Thread(target=w._chat_worker_inner,
                       args=(cid7, list(w.chats["chats"][cid7]["messages"])), daemon=True)
th7.start()
wait_until(lambda: len(cli7.chat.completions.parent_calls) >= 1, 30)
th7.join(15)
w._busy = False
sent = cli7.chat.completions.parent_calls[0]["messages"] if cli7.chat.completions.parent_calls else []
users = [m for m in sent if m.get("role") == "user"]
check("*** at turn start the update is IN the user's own message ***",
      users and "next question" in json.dumps(users[-1]) and j7b in json.dumps(users[-1]),
      json.dumps(users[-1:])[:300])
check("and the request does not carry two user messages in a row",
      not any(a.get("role") == b.get("role") == "user" for a, b in zip(sent, sent[1:])),
      [m.get("role") for m in sent])
check("the stored message keeps it as the 'team' key",
      j7b in str(w.chats["chats"][cid7]["messages"][0].get("team", "")),
      w.chats["chats"][cid7]["messages"][0])
settle()

# ══ 8. delete_chat reaps the chat's agents ══════════════════════════════════════════
print("\n=== 8. deleting the chat stops its agents ===")
gate8 = threading.Event()
use(Client(child=lambda kw, n: (gate8.wait(5), resp("", [tcall("r%d" % n, "read_local_file",
                                                               {"path": str(WS / "notes.md")})]))[1]))
cid8 = new_chat("doomed")
as_lead(cid8)
ids8 = ids_of(w._tool_delegate_task(tasks=[{"task": "a"}, {"task": "b"}]))
n = w._agent_reap_all(cid8, "its conversation was deleted")
gate8.set()
check("both agents were told to stop", n == 2, n)
check("and both end cancelled", wait_done(ids8, 30) and
      all(job(j).state == "cancelled" for j in ids8), [job(j).state for j in ids8])
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
import inspect                                                   # noqa: E402
check("delete_chat calls _agent_reap_all",
      "_agent_reap_all(cid" in inspect.getsource(app.DeskpilotApp.delete_chat))
check("on_close calls _agent_reap_all", "_agent_reap_all(" in inspect.getsource(
    app.DeskpilotApp.on_close))
check("Stop does NOT (D1)", "_agent_reap_all" not in inspect.getsource(app.DeskpilotApp.stop_generation))
check("the pump ticks the registry", "_agent_tick()" in src)
check("the child loop no longer reads the lead's _stop_event unconditionally",
      "_actx is None and self._stop_event.is_set()" in
      inspect.getsource(app.DeskpilotApp._run_subagent_loop))

# ══ 9. tick repaint throttle ════════════════════════════════════════════════════════
print("\n=== 9. repaint throttle ===")
w._chrome_dirty = False
w._agent_tick()
w._chrome_dirty = False
any_job = next(iter(w._agent_reg().values()))
any_job.touch("activity only")
w._agent_paint_t = time.time()
w._agent_tick()
check("activity alone inside the throttle window does not repaint", w._chrome_dirty is False)
w._agent_paint_t = time.time() - 5
w._agent_tick()
check("activity after the window does", w._chrome_dirty is True)
w._chrome_dirty = False
w._agent_sig = None
w._agent_tick()
check("a state change repaints at once", w._chrome_dirty is True)

print("\n%d passed, %d failed" % (ok, fail))
if not fail:
    print("AGENTS BACKGROUND (B) OK  %d passed, 0 failed" % ok)
sys.exit(1 if fail else 0)
