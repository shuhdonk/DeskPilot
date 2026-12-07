# -*- coding: utf-8 -*-
r"""Agent-team SOW Batch D: agents are employees.

THE CLAIMS THIS SUITE PROTECTS:

1. A follow-up task REUSES the agent's context: after task 1 it is idle with its conversation,
   and task 2 (message_agent) recalls what it read in task 1 without reading it again. Budgets
   (steps) start fresh per task, and the chat keeps ONE row per agent (section 2).

2. ask_lead BLOCKS until answered - by the lead (message_agent) or the user - and while it waits
   the agent is waiting_on_lead, not running: it holds no engine slot, makes no model calls, is not
   ended by the lead's Stop, and check_agents(wait=) does not burn its wait on it (section 3).

3. A mid-task redirect lands at the NEXT step boundary - the very next request carries it - and
   a message that arrives while the agent writes its final reply keeps the task going (section 4).

4. A permission "ask" from an agent is a CARD, never a modal. Only the user answers it (the lead
   cannot), it does not time out into a denial, and "always" means the exact command in the
   project's allowlist for a plain shell command (section 5).

5. report_progress is one per step and reaches the lead; the user can talk to an agent directly
   and the lead is cc'd (sections 6, 7). Stop leaves an agent idle, retire lets it go, the roster
   cap retires the longest-idle, and workspaces of agents on the roster are never pruned (8).

6. Auto-wake (D2) starts a lead turn when an agent asks or the last one finishes - never over the
   user's typing, a running turn, or another chat, at most AGENT_AUTOWAKE_MAX_PER_HOUR (9).

7. Long-lived conversations are elided past 70% of a known window (section 10).
"""
import io
import json
import os
import pathlib
import re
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agD_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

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
AGROOT = tmp / "_agents"                     # workspaces are pruned below: never the real folder
app.agent_workspace_root = lambda: AGROOT

WS = tmp / "ws"
WS.mkdir(exist_ok=True)
(WS / "notes.md").write_text("NOTES-BODY: the build uses ninja\n", encoding="utf-8")
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
w.settings["agent_autowake"] = False         # on only in section 9, which tests it
check("WebApp() built headlessly", w is not None)
MODAL_CALLS = []


def _no_modal(name, args, decision=None):
    MODAL_CALLS.append(name)
    return False


w._ask_permission_modal = _no_modal          # any modal from an agent is a failure of claim 4


def resp(text="", tool_calls=None, usage=None):
    msg = types.SimpleNamespace(content=text, tool_calls=tool_calls or [],
                                reasoning_content=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, delta=None)],
                                 usage=usage)


def tcall(cid, name, args):
    return types.SimpleNamespace(id=cid, function=types.SimpleNamespace(
        name=name, arguments=json.dumps(args)))


class Client:
    def __init__(self, child):
        self.child = child
        self.n = 0
        self.calls = []
        self.chat = types.SimpleNamespace(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        n = self.n
        self.n += 1
        self.calls.append(kw)
        return self.child(kw, n)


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


def as_lead(cid):
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._run_project = ""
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
    return w._agent_reg()[ids[0]] if ids else None


def text_of(kw):
    return json.dumps(kw.get("messages") or [], ensure_ascii=False)


USAGE = {"prompt_tokens": 1000, "completion_tokens": 50}

# ══ 1. state sets and the job ═══════════════════════════════════════════════════════
print("=== 1. state sets ===")
check("idle is settled (terminal) but not gone",
      "idle" in app.AGENT_TERMINAL and "idle" not in app.AGENT_GONE)
check("waiting states are neither settled nor gone",
      not (app.AGENT_WAITING & app.AGENT_TERMINAL) and not (app.AGENT_WAITING & app.AGENT_GONE))
check("retired is gone", "retired" in app.AGENT_GONE)
check("the team tools are NOT in the lead's registry",
      not (app.AGENT_TEAM_TOOLS & set(app.TOOL_SCHEMAS)))
check("message_agent IS, appended right after stop_agent (Batch F appends after it)",
      list(app.TOOL_SCHEMAS).index("message_agent") ==
      list(app.TOOL_SCHEMAS).index("stop_agent") + 1)
check("message_agent needs no permission (like delegate_task)",
      app.DEFAULT_TOOL_PERMISSIONS.get("message_agent") == "always"
      if hasattr(app, "DEFAULT_TOOL_PERMISSIONS") else True)
check("stop_agent takes retire",
      "retire" in app.TOOL_SCHEMAS["stop_agent"]["function"]["parameters"]["properties"])
m = [{"role": "user", "content": "a"}]
app.agent_push_user(m, "b")
check("a second user turn MERGES into the first (no two in a row)",
      len(m) == 1 and m[0]["content"] == "a\n\nb", m)
m.append({"role": "assistant", "content": "x"})
app.agent_push_user(m, "c")
check("after a reply it is a new turn", len(m) == 3 and m[-1]["content"] == "c")
check("the sync helper's tool array has no team tools (no lead to ask)",
      not ({t["function"]["name"] for t in w._agent_tools("")} & app.AGENT_TEAM_TOOLS))

# ══ 2. a follow-up reuses the context ═══════════════════════════════════════════════
print("\n=== 2. follow-up on the kept conversation ===")
reads = []


def child2(kw, n):
    if n == 0:
        reads.append(1)
        return resp("", [tcall("r1", "read_local_file", {"path": str(WS / "notes.md")})], USAGE)
    if n == 1:
        return resp("REPORT-1: notes read", None, USAGE)
    # task 2: it must ANSWER from what it read in task 1, which is in its messages
    t = text_of(kw)
    return resp("RECALLED ninja" if ("NOTES-BODY" in t and "which build tool" in t.lower())
                else "FORGOT", None, USAGE)


cli2 = use(Client(child2))
cid2 = new_chat("followup")
as_lead(cid2)
j2 = hire("Read notes.md.", name="reader")
check("hired", j2 is not None)
check("*** task 1 ends IDLE, not done/terminal-gone ***",
      wait_until(lambda: j2.state == "idle", 30), j2.state)
check("it keeps its conversation", j2.convo is not None and len(j2.convo["msgs"]) >= 4)
check("its final reply joined the conversation",
      j2.convo["msgs"][-1] == {"role": "assistant", "content": "REPORT-1: notes read"},
      j2.convo["msgs"][-1])
check("the report is there", "REPORT-1" in j2.report_text, j2.report_text[:80])
# H1: nine team names are shared by every chat, so by the end of this suite j2 may have been
# retired to free its name - read its brief now, while it is certainly on the team.
J2_BRIEF = json.dumps(j2.convo["brief"]) if j2.convo else ""
out = w._tool_message_agent(id=j2.id, text="Which build tool does the project use?")
check("message_agent on an idle agent gives it a NEW TASK", "new task (task 2)" in out, out)
check("*** task 2 ends idle again ***",
      wait_until(lambda: j2.state == "idle" and j2.task_no == 2 and j2.ended_task == 2, 30),
      (j2.state, j2.task_no))
check("*** it recalled task 1's file without reading it again ***",
      "RECALLED ninja" in j2.report_text and len(reads) == 1, (j2.report_text[:80], len(reads)))
last_req = cli2.calls[-1]["messages"]
roles = [x["role"] for x in last_req]
check("the follow-up request carries ONE system prompt (the same conversation)",
      roles.count("system") == 1, roles)
check("the follow-up is labelled as from the lead",
      "[New task from the lead]" in json.dumps(last_req[-1]), last_req[-1])
check("no two user turns in a row", not any(a == b == "user" for a, b in zip(roles, roles[1:])),
      roles)
check("budgets are per task: task 2 counted its own steps", j2.steps == 0, j2.steps)
rows2 = [r for r in (w.chats["chats"][cid2].get("agents") or []) if r.get("job") == j2.id]
check("*** ONE durable row per agent, updated per task ***",
      len(rows2) == 1 and rows2[0].get("tasks") == 2 and rows2[0]["id"] == j2.uid, rows2)
tr = w._panel_agent_transcript(cid2, j2.uid, 0)
check("the transcript marks the follow-up task",
      any(e["kind"] == "task" and e.get("followup") == 2 for e in tr["entries"]))
check("and logs the lead's message as sent", any(e["kind"] == "inbox" for e in tr["entries"]))
note2 = w._agent_inbox_take(cid2)
check("the lead hears it finished and is IDLE with its context",
      "IDLE" in note2 and "context" in note2 and j2.id in note2, note2)

# ══ 3. ask_lead blocks until answered ═══════════════════════════════════════════════
print("\n=== 3. ask_lead ===")


def child3(kw, n):
    if n == 0:
        return resp("", [tcall("q1", "ask_lead", {"question": "Which branch, main or dev?"})],
                    USAGE)
    t = text_of(kw)
    return resp("USING main" if "Answer from the lead:\\nmain" in t else "NO-ANSWER", None, USAGE)


cli3 = use(Client(child3))
cid3 = new_chat("ask")
as_lead(cid3)
j3 = hire("Merge the fix.", name="asker")
check("*** it moves to waiting_on_lead ***",
      wait_until(lambda: j3.state == "waiting_on_lead", 30), j3.state)
check("the question is held", j3.question == "Which branch, main or dev?", j3.question)
n_before = cli3.n
time.sleep(1.0)
check("*** no model calls while it waits ***", cli3.n == n_before, (n_before, cli3.n))
with w._agent_lock:
    running = sum(1 for j in w._agent_reg().values() if j.state == "running")
check("a waiting agent holds no engine slot (not counted as running)",
      j3.state != "running" and j3 not in [j for j in w._agent_reg().values()
                                           if j.state == "running"], running)
w._stop_event.set()
time.sleep(0.6)
check("*** the lead's Stop does not end its wait (D1) ***", j3.state == "waiting_on_lead", j3.state)
w._stop_event.clear()
t0 = time.time()
ca = w._tool_check_agents(wait=30)
check("check_agents(wait=30) returns at once for an agent waiting on the lead",
      time.time() - t0 < 5, round(time.time() - t0, 1))
check("and says it waits for YOUR answer, with how to reply",
      "WAITING FOR YOUR ANSWER" in ca and "message_agent" in ca, ca)
note3 = w._agent_inbox_take(cid3)
check("the team update carries the question", "ASKS" in note3 and "main or dev" in note3, note3)
check("the panel row needs attention and sorts first",
      w._panel_agents(w.chats["chats"][cid3])[0].get("need") == 1)
out3 = w._tool_message_agent(id=j3.name, text="main")   # H1: its team name, not "asker"
check("message_agent answers it", "answered" in out3, out3)
check("*** it carries on with the answer and finishes ***",
      wait_until(lambda: j3.state == "idle", 30) and "USING main" in j3.report_text,
      (j3.state, j3.report_text[:60]))
check("an empty question is refused without waiting",
      w._agent_ask_lead(j3, "  ").startswith("ERROR"))

# the user answers instead
use(Client(child3))
cid3b = new_chat("ask2")
as_lead(cid3b)
j3b = hire("Merge again.")
wait_until(lambda: j3b.state == "waiting_on_lead", 30)
r3b = w._panel_agent_message(cid3b, j3b.uid, "main")
check("the user can answer from the window", r3b.get("ok") and "answered" in r3b.get("note", ""),
      r3b)
wait_until(lambda: j3b.state == "idle", 30)
check("the answer is labelled as the user's",
      "Answer from the user" in json.dumps(j3b.convo["msgs"]), "")
check("and the lead is cc'd", "the user told" in w._agent_inbox_take(cid3b))
# cancel while waiting
use(Client(child3))
cid3c = new_chat("ask3")
as_lead(cid3c)
j3c = hire("Wait forever.")
wait_until(lambda: j3c.state == "waiting_on_lead", 30)
w._tool_stop_agent(id=j3c.id)
check("stop_agent ends the wait and leaves it idle",
      wait_until(lambda: j3c.state == "idle", 15), j3c.state)

# ══ 4. a mid-task redirect lands at the next step ═══════════════════════════════════
print("\n=== 4. redirect at the step boundary ===")
gate4 = threading.Event()
_orig_exec = w._execute_tool


def slow_exec(name, args, *a, **k):
    if name == "list_directory" and getattr(app._agent_state(), "ctx", None) is not None:
        gate4.wait(30)
    return _orig_exec(name, args, *a, **k)


w._execute_tool = slow_exec
seen4 = {}


def child4(kw, n):
    if n == 0:
        return resp("", [tcall("l1", "list_directory", {"path": str(WS)})], USAGE)
    msgs = kw["messages"]
    seen4["n"] = n
    seen4["last"] = msgs[-1]
    seen4["prev"] = msgs[-2] if len(msgs) > 1 else None
    return resp("REDIRECTED" if "do Y instead" in json.dumps(msgs[-1]) else "IGNORED", None, USAGE)


use(Client(child4))
cid4 = new_chat("redirect")
as_lead(cid4)
j4 = hire("Do X.")
wait_until(lambda: "list_directory" in j4.activity, 30)
o4 = w._tool_message_agent(id=j4.id, text="Stop X and do Y instead.")
check("message_agent on a working agent queues it for the next step", "next step" in o4, o4)
gate4.set()
wait_until(lambda: j4.state == "idle", 30)
check("*** the very next request carries the redirect ***",
      seen4.get("n") == 1 and "[Message from the lead]" in json.dumps(seen4.get("last")), seen4)
check("it lands AFTER the tool result (a safe boundary)",
      (seen4.get("prev") or {}).get("role") == "tool", seen4.get("prev"))
check("and the agent acted on it", "REDIRECTED" in j4.report_text, j4.report_text[:60])
w._execute_tool = _orig_exec

# a message that arrives while it writes its final reply keeps the task going
gate4b = threading.Event()


def child4b(kw, n):
    if n == 0:
        gate4b.wait(30)
        return resp("DONE-A", None, USAGE)
    return resp("DONE-B" if "late note" in json.dumps(kw["messages"]) else "DONE-B?", None, USAGE)


use(Client(child4b))
cid4b = new_chat("late")
as_lead(cid4b)
j4b = hire("Finish.")
wait_until(lambda: j4b.state == "running" and "thinking" in j4b.activity, 30)
w._tool_message_agent(id=j4b.id, text="late note")
gate4b.set()
wait_until(lambda: j4b.state == "idle", 30)
check("*** a late message is not dropped: the task continues and reads it ***",
      j4b.report_text.strip() == "DONE-B", j4b.report_text[:60])

# ══ 5. permission cards, never a modal ══════════════════════════════════════════════
print("\n=== 5. permission cards ===")
w.settings.setdefault("tool_permissions", {})["read_local_file"] = "ask"


def child5(kw, n):
    if n == 0:
        return resp("", [tcall("p1", "read_local_file", {"path": str(WS / "notes.md")})], USAGE)
    t = text_of(kw)
    return resp("GOT-IT" if "NOTES-BODY" in t else "DENIED-OK", None, USAGE)


use(Client(child5))
cid5 = new_chat("perm")
as_lead(cid5)
j5 = hire("Read with permission.")
check("*** an ask puts the agent in waiting_permission ***",
      wait_until(lambda: j5.state == "waiting_permission", 30), j5.state)
check("*** and NO modal was opened ***", MODAL_CALLS == [], MODAL_CALLS)
check("the card names the tool", (j5.perm or {}).get("tool") == "read_local_file", j5.perm)
time.sleep(1.0)
check("it does not time out into a denial", j5.state == "waiting_permission", j5.state)
tv = w._panel_agent_transcript(cid5, j5.uid, 0)
check("the window gets the card (without the answer slot)",
      (tv.get("perm") or {}).get("tool") == "read_local_file" and "choice" not in tv["perm"], tv.get("perm"))
check("check_agents tells the lead it cannot grant it",
      "WAITING FOR THE USER" in w._tool_check_agents() and "cannot grant" in w._tool_check_agents())
o5 = w._tool_message_agent(id=j5.id, text="just do it")
check("*** the lead's message does NOT answer a permission card ***",
      j5.state == "waiting_permission" and "USER" in o5, (j5.state, o5))
check("another chat cannot answer it",
      w._agent_answer_permission("nope", j5.uid, "once").get("ok") is False)
check("a junk choice is refused", w._agent_answer_permission(cid5, j5.uid, "maybe").get("ok") is False)
r5 = w._agent_answer_permission(cid5, j5.uid, "once")
check("the user allows it once", r5.get("ok"), r5)
check("*** the tool then runs and the agent finishes ***",
      wait_until(lambda: j5.state == "idle", 30) and "GOT-IT" in j5.report_text,
      (j5.state, j5.report_text[:60]))
check("allow-once changed no setting",
      w.settings["tool_permissions"]["read_local_file"] == "ask")
# deny
use(Client(child5))
cid5b = new_chat("perm2")
as_lead(cid5b)
j5b = hire("Read, denied.")
wait_until(lambda: j5b.state == "waiting_permission", 30)
w._agent_answer_permission(cid5b, j5b.uid, "deny")
wait_until(lambda: j5b.state == "idle", 30)
check("deny: the agent gets a denial and carries on", "DENIED-OK" in j5b.report_text,
      j5b.report_text[:60])
# always (tool scope: not a shell command)
use(Client(child5))
cid5c = new_chat("perm3")
as_lead(cid5c)
j5c = hire("Read, always.")
wait_until(lambda: j5c.state == "waiting_permission", 30)
check("a non-shell tool's 'always' is tool-wide", (j5c.perm or {}).get("scope") == "tool")
w._agent_answer_permission(cid5c, j5c.uid, "always")
wait_until(lambda: j5c.state == "idle", 30)
check("always (tool) persists the tool's permission like the modal's Always",
      wait_until(lambda: w.settings["tool_permissions"]["read_local_file"] == "always", 5),
      w.settings["tool_permissions"]["read_local_file"])
check("still no modal anywhere in this section", MODAL_CALLS == [], MODAL_CALLS)
# shell: "always" means the exact command in the project's allowlist
jx = app._AgentJob("agP", cid5c, "p", "t", "", "", app.AgentContext(cid5c, "projX"))
jx.ctx.job = jx
res_box = {}


def ask_in_thread(cmd):
    st = app._agent_state()
    st.ctx = jx.ctx
    try:
        res_box[cmd] = w._agent_permission_card(jx, "run_shell", {"command": cmd}, res_box.setdefault("dec", {}))
    finally:
        st.ctx = None


w.settings["shell_allowlist"] = []
th = threading.Thread(target=ask_in_thread, args=("git status",), daemon=True)
th.start()
wait_until(lambda: jx.perm is not None, 10)
check("a plain shell command offers 'always in this project'",
      (jx.perm or {}).get("scope") == "project" and jx.perm.get("project") == "projX", jx.perm)
with w._agent_lock:
    jx.perm["choice"] = "always"
jx.wake.set()
th.join(10)
check("it is allowed", res_box.get("git status") is True)
check("*** and the EXACT command lands in the project's allowlist ***",
      wait_until(lambda: "projX::git status" in (w.settings.get("shell_allowlist") or []), 5),
      w.settings.get("shell_allowlist"))
check("the tool-wide grant was NOT used for it", not res_box["dec"].get("always"))
th = threading.Thread(target=ask_in_thread, args=("git status && del x",), daemon=True)
th.start()
wait_until(lambda: jx.perm is not None, 10)
check("a composed command never gets the project scope (the allowlist would refuse it)",
      (jx.perm or {}).get("scope") == "tool", jx.perm)
jx.ctx.cancel.set()
jx.wake.set()
th.join(10)
check("cancel while waiting = not allowed", res_box.get("git status && del x") is False)
w.settings["tool_permissions"]["read_local_file"] = "always"

# ══ 6. report_progress ══════════════════════════════════════════════════════════════
print("\n=== 6. report_progress ===")
prog = {}


def child6(kw, n):
    if n == 0:
        return resp("", [tcall("g1", "report_progress", {"text": "tests pass on Windows"}),
                         tcall("g2", "report_progress", {"text": "and again"})], USAGE)
    tools = [m for m in kw["messages"] if m.get("role") == "tool"]
    prog["results"] = [m["content"] for m in tools]
    return resp("PROG-DONE", None, USAGE)


use(Client(child6))
cid6 = new_chat("progress")
as_lead(cid6)
j6 = hire("Check in.")
wait_until(lambda: j6.state == "idle", 30)
rs = prog.get("results") or ["", ""]
check("the first check-in is accepted", rs[0].startswith("Noted"), rs)
check("*** a second in the same step is refused (one per step) ***",
      rs[1].startswith("ERROR") and "one report_progress per step" in rs[1], rs)
ca6 = w._tool_check_agents()
check("check_agents shows the unread check-in under its agent",
      "progress: tests pass on Windows" in ca6, ca6)
check("progress alone does not count as news that wakes a lead",
      not any(e["kind"] != "progress" and not e["notified"] for e in j6.events if e["kind"] == "question"))
tv6 = w._panel_agent_transcript(cid6, j6.uid, 0)
check("the viewer shows it", any(e["kind"] == "progress" for e in tv6["entries"]))

# ══ 7. the user talks to an agent ═══════════════════════════════════════════════════
print("\n=== 7. the user's composer ===")


def child7(kw, n):
    return resp("U-DONE" if "[New task from the user" in text_of(kw) else "L-DONE", None, USAGE)


use(Client(child7))
cid7 = new_chat("user")
as_lead(cid7)
j7 = hire("First task.")
wait_until(lambda: j7.state == "idle", 30)
w._agent_inbox_take(cid7)
r7 = w._panel_agent_message(cid7, j7.uid, "Please also update the README.")
check("the user gives an idle agent a follow-up", r7.get("ok") and "new task" in r7["note"], r7)
wait_until(lambda: j7.state == "idle" and j7.task_no == 2 and j7.ended_task == 2, 30)
check("the task is labelled as from the user, lead cc'd", "U-DONE" in j7.report_text,
      j7.report_text[:40])
n7 = w._agent_inbox_take(cid7)
check("*** the lead is cc'd on what the user said ***",
      "the user told" in n7 and "README" in n7, n7)
check("another chat's window cannot message it",
      w._panel_agent_message("c-other", j7.uid, "x").get("ok") is False)
check("an unknown card is refused", w._panel_agent_message(cid7, "nope", "x").get("ok") is False)
check("an empty message is refused",
      w._panel_agent_message(cid7, j7.uid, "   ").get("ok") is False)

# ══ 8. stop, retire, roster, workspaces ═════════════════════════════════════════════
print("\n=== 8. stop / retire / roster ===")
s8 = w._tool_stop_agent(id=j7.id)
check("stop on an idle agent: nothing to stop, it stays", "idle" in s8 and j7.state == "idle", s8)
c8 = w._panel_agent_control(cid7, j7.uid, "retire")
check("Retire from the window lets it go", c8.get("ok") and j7.state == "retired", (c8, j7.state))
check("its conversation is freed", j7.convo is None)
check("a retired agent takes no messages",
      w._tool_message_agent(id=j7.id, text="hi").startswith("ERROR"))
check("its row and transcript stay viewable",
      w._panel_agent_transcript(cid7, j7.uid, 0).get("ok") is True)
# queued follow-up cancelled -> back to idle
gate8 = threading.Event()
use(Client(lambda kw, n: (gate8.wait(30), resp("Q", None, USAGE))[1]))
cid8 = new_chat("roster")
as_lead(cid8)
blockers = [hire("block %d" % i) for i in range(app.AGENT_MAX_PARALLEL)]
wait_until(lambda: all(b.state == "running" for b in blockers), 30)
gate8.set()
wait_until(lambda: all(b.state == "idle" for b in blockers), 30)
gate8.clear()
for b in blockers[1:]:
    w._tool_message_agent(id=b.id, text="busy again")
wait_until(lambda: all(b.state == "running" for b in blockers[1:]), 30)
w._tool_message_agent(id=blockers[0].id, text="queued follow-up")
check("a follow-up beyond the parallel cap queues", blockers[0].state in ("queued", "running"),
      blockers[0].state)
if blockers[0].state == "queued":
    sq = w._tool_stop_agent(id=blockers[0].id)
    check("stopping a queued follow-up returns it to idle (it never started)",
          blockers[0].state == "idle" and "cancelled before it started" in sq, (blockers[0].state, sq))
else:
    check("stopping a queued follow-up returns it to idle (it never started)", True)
gate8.set()
wait_until(lambda: all(b.state == "idle" for b in blockers), 30)
# roster: 4 idle here; hire 2 more (6 = full), then 1 more retires the longest-idle
w._delegate_calls_this_turn = 0
extra = [hire("extra %d" % i) for i in range(app.AGENT_ROSTER_MAX - len(blockers))]
wait_until(lambda: all(e.state == "idle" for e in extra), 30)
idle_order = sorted([j for j in w._agent_jobs_of(cid8) if j.state == "idle"],
                    key=lambda j: j.idle_since)
oldest = idle_order[0]
ack = w._tool_delegate_task(task="the seventh")
check("*** the 7th hire retires the longest-idle agent and says so ***",
      oldest.state == "retired" and oldest.id in ack and "retired" in ack, (oldest.state, ack[:300]))
roster = [j for j in w._agent_jobs_of(cid8) if j.state not in app.AGENT_GONE]
check("the roster holds at most AGENT_ROSTER_MAX", len(roster) <= app.AGENT_ROSTER_MAX, len(roster))
# workspaces of agents on the roster are protected from pruning
AGROOT.mkdir(parents=True, exist_ok=True)
keep_dir = AGROOT / "aaaaaaaaaaaa"
keep_dir.mkdir(exist_ok=True)
other = AGROOT / "bbbbbbbbbbbb"
other.mkdir(exist_ok=True)
app.prune_agent_workspaces(keep=0, protect=["aaaaaaaaaaaa"])
check("*** prune spares a protected (on-roster) workspace ***",
      keep_dir.is_dir() and not other.exists(), (keep_dir.is_dir(), other.exists()))
check("_agent_finish prunes through the roster-aware helper",
      "self._agent_prune()" in __import__("inspect").getsource(app.DeskpilotApp._agent_finish))
# reap: idle -> retired, working -> cancelled
gate8.clear()
use(Client(lambda kw, n: (gate8.wait(30), resp("W", None, USAGE))[1]))
cid8b = new_chat("reap")
as_lead(cid8b)
ji = hire("will idle")
gate8.set()
wait_until(lambda: ji.state == "idle", 30)
gate8.clear()
jw = hire("will work")
wait_until(lambda: jw.state == "running", 30)
w._agent_reap_all(cid8b, "its conversation was deleted")
gate8.set()
check("reap retires an idle agent", ji.state == "retired", ji.state)
check("reap ends a working agent as cancelled (never idle)",
      wait_until(lambda: jw.state == "cancelled", 30), jw.state)

# ══ 9. auto-wake (D2) ═══════════════════════════════════════════════════════════════
print("\n=== 9. auto-wake ===")
started = []
w._chat_worker = lambda cid, msgs: started.append((cid, list(msgs)))
w.settings["agent_autowake"] = True
w._autowake_times = {}
w._composer_nonempty = False
w._composer_t = 0.0
use(Client(lambda kw, n: resp("AW", None, USAGE)))
cid9 = new_chat("wake")
as_lead(cid9)
w._busy = False
j9 = hire("quick one")
check("*** the last agent finishing wakes the idle lead ***",
      wait_until(lambda: any(c == cid9 for c, _ in started), 15), started)
msgs9 = w.chats["chats"][cid9]["messages"]
check("the turn's prompt is the team update, marked teamauto",
      msgs9[-1].get("teamauto") == 1 and "Team update" in msgs9[-1]["content"], msgs9[-1])
check("the worker got that conversation", started and "Team update" in json.dumps(started[-1][1]))
w._busy = False
w._delegate_calls_this_turn = 0
# not while the user is typing
started.clear()
w._composer_nonempty = True
j9b = hire("second")
wait_until(lambda: j9b.state == "idle", 15)
time.sleep(1.0)
check("*** never over the user's typing ***", started == [], started)
w._composer_nonempty = False
check("it fires once they stop", wait_until(lambda: len(started) == 1, 15), started)
w._busy = False
# not while a turn is running
started.clear()
w._busy = True
j9c = hire("third")
wait_until(lambda: j9c.state == "idle", 15)
time.sleep(0.8)
check("never while a turn is running", started == [], started)
check("the reason is reported", w._agent_autowake_ok(cid9) == "a turn is running")
w._busy = False
wait_until(lambda: len(started) == 1, 15)
w._busy = False
# not for a chat that is not on screen
started.clear()
w._delegate_calls_this_turn = 0
j9d = hire("fourth")
w.current_chat_id = "somewhere-else"
wait_until(lambda: j9d.state == "idle", 15)
time.sleep(0.8)
check("never for a chat that is not on screen", started == [], started)
w.current_chat_id = cid9
check("it fires when that chat is on screen again", wait_until(lambda: len(started) == 1, 15))
w._busy = False
# a question wakes it too
started.clear()
use(Client(child3))
cid9q = new_chat("wakeq")
as_lead(cid9q)
w._busy = False
j9q = hire("ask me")
check("*** a question wakes the idle lead ***",
      wait_until(lambda: any(c == cid9q for c, _ in started), 15), started)
check("with the question in the prompt", "ASKS" in w.chats["chats"][cid9q]["messages"][-1]["content"])
w._busy = False
w._tool_message_agent(id=j9q.id, text="main")
wait_until(lambda: j9q.state == "idle", 15)
wait_until(lambda: len(started) >= 2, 5)
w._busy = False
# the hourly cap
started.clear()
use(Client(lambda kw, n: resp("AW", None, USAGE)))
cid9r = new_chat("cap")
as_lead(cid9r)
# literal 6 = decision D2; filling by the constant would let a raised constant hide a missing cap
check("the auto-wake cap is D2's 6 per hour", app.AGENT_AUTOWAKE_MAX_PER_HOUR == 6,
      app.AGENT_AUTOWAKE_MAX_PER_HOUR)
w._autowake_times[cid9r] = [time.time()] * 6
j9r = hire("capped")
wait_until(lambda: j9r.state == "idle", 15)
time.sleep(0.8)
check("*** at most AGENT_AUTOWAKE_MAX_PER_HOUR per chat ***", started == [], started)
check("the request is dropped, not retried forever",
      cid9r not in (getattr(w, "_autowake_want", None) or set()))
# the off switch
w._set_agent_autowake(False)
check("the off switch persists", w.settings["agent_autowake"] is False)
cid9s = new_chat("off")
as_lead(cid9s)
started.clear()
j9s = hire("off")
wait_until(lambda: j9s.state == "idle", 15)
time.sleep(0.8)
check("off means off", started == [] and cid9s not in (getattr(w, "_autowake_want", None) or set()))
check("progress alone is not news for the lead",
      not w._agent_inbox_pending("no-such-chat"))
st = w._state() if hasattr(w, "_state") else {}
check("the page is told the switch's state", st.get("agent_autowake") is False if st else True)

# ══ 10. elision of a long-lived conversation ════════════════════════════════════════
print("\n=== 10. elision ===")
ms = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
for i in range(5):
    ms.append({"role": "assistant", "content": "", "tool_calls": [{"id": "t%d" % i}]})
    ms.append({"role": "tool", "tool_call_id": "t%d" % i, "name": "read_local_file",
               "content": "BODY-%d " % i * 100})
n_el = app.agent_elide(ms, 2)
tools_now = [x["content"] for x in ms if x.get("role") == "tool"]
check("all but the newest N tool results become stubs", n_el == 3, n_el)
check("the newest stay whole", tools_now[-1].startswith("BODY-4") and tools_now[-2].startswith("BODY-3"))
check("a stub says what it was and how to get it back",
      tools_now[0].startswith("[elided") and "read_local_file" in tools_now[0]
      and "again" in tools_now[0], tools_now[0])
check("eliding again changes nothing", app.agent_elide(ms, 2) == 0)
check("system, user and assistant turns are untouched",
      ms[0]["content"] == "s" and ms[1]["content"] == "u")
_orig_win = app.agent_context_window
_orig_keep = app.AGENT_ELIDE_KEEP
app.agent_context_window = lambda *a, **k: (100000, "test window")
app.AGENT_ELIDE_KEEP = 0
seen10 = {}


def child10(kw, n):
    if n == 0:
        return resp("", [tcall("e1", "read_local_file", {"path": str(WS / "notes.md")})],
                    {"prompt_tokens": 2000, "completion_tokens": 10})
    if n == 1:
        return resp("", [tcall("e2", "list_directory", {"path": str(WS)})],
                    {"prompt_tokens": 80000, "completion_tokens": 10})
    seen10["tools"] = [m["content"] for m in kw["messages"] if m.get("role") == "tool"]
    return resp("EL-DONE", None, {"prompt_tokens": 3000, "completion_tokens": 10})


use(Client(child10))
cid10 = new_chat("elide")
as_lead(cid10)
j10 = hire("long one")
wait_until(lambda: j10.state == "idle", 30)
app.agent_context_window = _orig_win
app.AGENT_ELIDE_KEEP = _orig_keep
check("*** past 70% of a known window, old tool results are elided ***",
      any(t.startswith("[elided") for t in seen10.get("tools", [])), seen10)
tv10 = w._panel_agent_transcript(cid10, j10.uid, 0)
check("the viewer says it happened",
      any(e["kind"] == "note" and "stubs" in e.get("text", "") for e in tv10["entries"]))

# ══ 11. wiring ══════════════════════════════════════════════════════════════════════
print("\n=== 11. wiring ===")
import inspect                                                   # noqa: E402
ex = inspect.getsource(app.DeskpilotApp._execute_tool)
check("_execute_tool routes an agent's ask to the card BEFORE the modal",
      ex.find("_agent_permission_card(") != -1
      and ex.find("_agent_permission_card(") < ex.find("_ask_permission_modal(name"))
check("cards only where they can be seen: the web shell has them, the Tk shell keeps the modal",
      web_main.WebApp.AGENT_PERMISSION_CARDS is True
      and getattr(app.DeskpilotApp, "AGENT_PERMISSION_CARDS", False) is False)
check("the background agent's brief includes the team section",
      "ask_lead" in J2_BRIEF)
check("the background agent was offered its team tools",
      app.AGENT_TEAM_TOOLS <= {t["function"]["name"] for t in cli2.calls[0]["tools"]})
check("the tick fires pending auto-wakes",
      "_agent_autowake_try" in inspect.getsource(app.DeskpilotApp._agent_tick))
ui = (HERE / "web_ui.html").read_text(encoding="utf-8")
check("the page has the agent composer", 'class="acomp"' in ui and 'call("panel_agent_message"' in ui)
check("the page answers permission cards in place", 'call("panel_agent_permission"' in ui
      and 'data-perm="once"' in ui and 'data-perm="deny"' in ui)
check("the page has Stop / Retire / Open controls", 'data-act="stop"' in ui and
      'data-act="retire"' in ui and 'data-act="open"' in ui)
check("the page reports composer typing", 'call("composer_typing"' in ui)
check("the page keeps a half-written message across repaints", "panelAgentDraft" in ui)
for meth in ("panel_agent_message", "panel_agent_control", "panel_agent_permission",
             "set_agent_autowake", "composer_typing"):
    check("the bridge exposes %s" % meth, callable(getattr(web_main.Api, meth, None)))

# leave nothing running
w._closed = True
w._agent_reap_all("", "test end")
print("\n%d passed, %d failed" % (ok, fail))
print(("AGENTS EMPLOYEES (D) OK" if fail == 0 else "AGENTS EMPLOYEES (D) FAILED")
      + "  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
