"""Agent-team SOW Batch E: hung, restart, survival.

Claims, each proved against the real app object with a scripted engine and REAL commands:

1. The hung rule is phase-aware (§3c, D7): queued, idle and waiting agents never look hung however
   long they sit; a model request is allowed AGENT_HUNG_FIRST_TOKEN_S before its first streamed
   chunk and AGENT_HUNG_STREAM_S between chunks; a command is flagged only after
   AGENT_HUNG_TOOL_S with no output AND no CPU, and never without a CPU reading.
2. Agent requests stream (internal only) and are assembled whole - text, tool-call fragments,
   usage - and a server that rejects stream_options is retried without it. Usage reaches the loop
   as a dict (before Batch E a real server's usage OBJECT never did).
3. A slow first token under the threshold is not flagged; past it the agent is flagged within
   threshold + one tick, is NOT killed, the lead is told, and the flag clears when chunks arrive.
4. A stop lands mid-request at once (before: only when the reply came back).
5. A silent but CPU-busy command is NOT flagged; a command blocked with no output and no CPU IS,
   within threshold + one tick; the flag kills nothing; stop_agent then kills the tree. Agent
   commands get stdin=DEVNULL, so one waiting on input fails at once instead of hanging.
6. Idle and waiting agents are not flagged even with an hour-old clock.
7. Survival: a row is written `working` when an agent starts; a row with no live agent behind it
   reads `interrupted`, never `working` (panel, transcript, report, check_agents); app close
   marks working agents' rows interrupted.
8. Restart: a hung agent restarts as a new agent on the same task (the old record stays); a row
   left by an app restart restarts from its transcript with the FULL task (past the 8,000-char
   entry cap) and its frozen temperature; the window's control does the same, contained to its chat.
9. _chat_mutate on the UI thread runs inline instead of waiting for itself.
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="agE_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402

NS = types.SimpleNamespace
# The SOW's numbers, read BEFORE this suite shortens them to keep the run fast.
DEFAULTS = (app.AGENT_HUNG_FIRST_TOKEN_S, app.AGENT_HUNG_STREAM_S, app.AGENT_HUNG_TOOL_S,
            app.AGENT_TASK_TIMEOUT_S, app.AGENT_REQUEST_TIMEOUT_S, app.AGENT_STREAM)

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
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

w = web_main.WebApp()
w.settings["file_workspace"] = str(WS)
w.settings["agent_autowake"] = False
w._ask_permission_modal = lambda name, args, decision=None: False
check("WebApp() built headlessly", w is not None)

# fast clocks for the suite; the defaults are pinned in section 10
TICK = 0.2
app.AGENT_HUNG_CHECK_S = TICK
app.AGENT_CPU_SAMPLE_S = 0.2
app.AGENT_HUNG_FIRST_TOKEN_S = 2.0
app.AGENT_HUNG_STREAM_S = 1.5
app.AGENT_HUNG_TOOL_S = 2.0
SLACK = 0.8                                  # pump and sampling jitter on a loaded machine


def resp(text="", tool_calls=None, usage=None):
    msg = NS(content=text, tool_calls=tool_calls or [], reasoning_content=None)
    return NS(choices=[NS(message=msg, delta=None)], usage=usage)


def tcall(cid, name, args):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


def chunk(text=None, tcs=None, usage=None):
    ch = [NS(delta=NS(content=text, tool_calls=tcs, reasoning_content=None))] \
        if (text is not None or tcs) else []
    return NS(choices=ch, usage=usage)


class Client:
    """Scripted engine. child(kw, n) returns a whole completion OR a generator of chunks."""

    def __init__(self, child):
        self.child = child
        self.n = 0
        self.calls = []
        self.chat = NS(completions=self)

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


class Watch:
    """Samples a job's hung flag from the side, the way the roster would see it."""

    def __init__(self, job):
        self.job, self.first, self.max_cpu_known = job, None, False
        self.stop = threading.Event()
        self.t = threading.Thread(target=self.run, daemon=True)
        self.t.start()

    def run(self):
        while not self.stop.is_set():
            if self.job.hung and self.first is None:
                self.first = (time.time(), self.job.phase_since, self.job.hung)
            if self.job.cpu_known:
                self.max_cpu_known = True
            time.sleep(0.02)

    def done(self):
        self.stop.set()
        self.t.join(1)
        return self


def entries(job):
    return job.log_since(0)[0]


USAGE_OBJ = NS(prompt_tokens=1000, completion_tokens=50, total_tokens=1050)

# ══ 1. the rule (pure) ══════════════════════════════════════════════════════════════
print("=== 1. the hung rule is phase-aware ===")
now = time.time()
F, S_, T = app.AGENT_HUNG_FIRST_TOKEN_S, app.AGENT_HUNG_STREAM_S, app.AGENT_HUNG_TOOL_S


def fj(state="running", phase="request", quiet=0.0, chunks=0, cpu=False, what="3"):
    return NS(state=state, phase=phase, signal_t=now - quiet, phase_since=now - quiet,
              chunks=chunks, cpu_known=cpu, phase_what=what)


for st in ("queued", "idle", "waiting_on_lead", "waiting_permission"):
    check("*** %s for an hour is never hung ***" % st,
          app.agent_hung_reason(fj(st, "request", 3600), now) == "")
check("a request just under the first-token allowance is fine",
      app.agent_hung_reason(fj(quiet=F - 0.1), now) == "")
r = app.agent_hung_reason(fj(quiet=F + 0.1), now)
check("*** past it, with nothing streamed, it is flagged - and says so ***",
      r and "nothing streamed" in r, r)
check("after the first chunk, the shorter between-chunk allowance applies",
      app.agent_hung_reason(fj(quiet=S_ - 0.1, chunks=3), now) == "" and
      "stopped streaming" in app.agent_hung_reason(fj(quiet=S_ + 0.1, chunks=3), now))
check("*** a command with no CPU reading is NEVER flagged (busy cannot be told from stuck) ***",
      app.agent_hung_reason(fj(phase="tool", quiet=10 ** 5, cpu=False), now) == "")
r = app.agent_hung_reason(fj(phase="tool", quiet=T + 0.1, cpu=True, what="run_shell npm i"), now)
check("a command with a CPU reading and no sign of life past the threshold is flagged, named",
      r and "0% CPU" in r and "npm i" in r, r)
check("under the threshold it is not",
      app.agent_hung_reason(fj(phase="tool", quiet=T - 0.1, cpu=True), now) == "")
check("other tools (fetch, read) have no hung rule",
      app.agent_hung_reason(fj(phase="other", quiet=10 ** 5, cpu=True), now) == "")
check("no phase, no clock", app.agent_hung_reason(fj(phase="", quiet=10 ** 5), now) == "")

# ══ 2. streaming, assembled ═════════════════════════════════════════════════════════
print("\n=== 2. agent requests stream and are assembled whole ===")
app._agent_state().on_chunk = None


def gen_tool():
    yield chunk("Let me ")
    yield chunk("look.")
    yield chunk(tcs=[NS(index=0, id="call_a", function=NS(name="read_local_file", arguments='{"pa'))])
    yield chunk(tcs=[NS(index=0, id=None, function=NS(name=None, arguments='th": "x"}'))])
    yield chunk(tcs=[NS(index=1, id="call_b", function=NS(name="list_directory", arguments="{}"))])
    yield chunk(usage=USAGE_OBJ)


c2 = Client(lambda kw, n: gen_tool())
text, tcs, usage, err = app._agent_create(c2, {"model": "m", "messages": [], "stream": True}, 5)
check("content pieces are joined", text == "Let me look.", text)
check("*** tool-call fragments are joined by index ***",
      [(t["id"], t["name"], t["arguments"]) for t in tcs] ==
      [("call_a", "read_local_file", '{"path": "x"}'), ("call_b", "list_directory", "{}")], tcs)
check("*** usage from the final chunk arrives as a DICT ***",
      usage == {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050}, usage)
check("usage was asked for (stream_options.include_usage)",
      c2.calls[0].get("stream_options") == {"include_usage": True}, c2.calls[0])
check("no error", err == "", err)


def picky(kw, n):
    if "stream_options" in kw:
        raise Exception("400: unrecognized request argument: stream_options")
    return iter([chunk("ok")])


c2b = Client(picky)
text, tcs, usage, err = app._agent_create(c2b, {"model": "m", "messages": [], "stream": True}, 5)
check("a server that rejects stream_options is retried without it",
      text == "ok" and err == "" and len(c2b.calls) == 2 and "stream_options" not in c2b.calls[1],
      (text, err, c2b.calls))
c2c = Client(lambda kw, n: resp("whole", None, USAGE_OBJ))
text, tcs, usage, err = app._agent_create(c2c, {"model": "m", "messages": [], "stream": True}, 5)
check("a server that ignores stream=True (whole reply) still works",
      text == "whole" and err == "", (text, err))
check("*** a NON-stream reply's usage OBJECT also arrives as a dict (the pre-E bug) ***",
      isinstance(usage, dict) and usage.get("prompt_tokens") == 1000, usage)


def broken():
    yield chunk("par")
    raise ConnectionError("peer reset")


text, tcs, usage, err = app._agent_create(Client(lambda kw, n: broken()),
                                          {"model": "m", "messages": [], "stream": True}, 5)
check("a stream that breaks is an error, not a half reply taken as the report",
      text == "" and "broke" in err, (text, err))
check("_usage_dict leaves dicts alone and None as None",
      app._usage_dict({"prompt_tokens": 1}) == {"prompt_tokens": 1} and app._usage_dict(None) is None)

# ══ 3. the model phase, live ════════════════════════════════════════════════════════
print("\n=== 3. model phase: slow first token, flagged past the threshold, never killed ===")
cid = new_chat("model")
as_lead(cid)


def slow_ok(kw, n):
    def g():
        time.sleep(1.0)                         # under the 2.0 s allowance
        yield chunk("DO")
        yield chunk("NE-A")
        yield chunk(usage=USAGE_OBJ)
    return g()


cA = use(Client(slow_ok))
jA = hire("answer slowly")
wA = Watch(jA)
wait_until(lambda: jA.state == "idle", 20)
wA.done()
check("the slow agent finished with its streamed report", jA.state == "idle" and
      "DONE-A" in jA.report_text, (jA.state, jA.report_text[:200]))
check("*** a slow first token UNDER the threshold is not flagged ***", wA.first is None, wA.first)
check("its request streamed", cA.calls and cA.calls[0].get("stream") is True)
check("the real usage reached the loop (tokens counted from a usage OBJECT)",
      jA.tokens >= 1050, jA.tokens)

gateB = threading.Event()


def stalled_first(kw, n):
    def g():
        gateB.wait(20)
        yield chunk("LATE-")
        # keeps streaming for ~2.5 s, so the flag must clear while it is still RUNNING (finishing
        # clears it anyway, which would prove nothing about recovery)
        for _ in range(10):
            time.sleep(0.25)
            yield chunk(".")
        yield chunk("B")
        yield chunk(usage=USAGE_OBJ)
    return g()


use(Client(stalled_first))
jB = hire("stall before the first token")
wB = Watch(jB)
flagged = wait_until(lambda: bool(jB.hung), F + TICK + SLACK + 3)
check("*** no first token past the threshold: flagged ***", flagged, jB.hung)
if wB.first:
    lag = wB.first[0] - wB.first[1]
    check("*** within threshold + one tick ***", F <= lag + 0.05 and lag <= F + TICK + SLACK,
          "flagged %.2fs after the request (threshold %.1f, tick %.1f)" % (lag, F, TICK))
check("the reason is in words", "no reply from the model" in jB.hung, jB.hung)
time.sleep(1.0)
check("*** hung never kills: it is still running a second later ***", jB.state == "running",
      jB.state)
check("the transcript says why", any(e["kind"] == "hung" for e in entries(jB)))
row = next((r for r in w._panel_agents(w.chats["chats"][cid]) if r["id"] == jB.uid), {})
check("the roster carries the red flag and sorts it as needing attention",
      row.get("hung") and row.get("need") == 1, row)
note = w._agent_inbox_take(cid)
check("the lead is told it MAY BE STUCK, and that nothing was killed",
      "MAY BE STUCK" in note and "Nothing has been killed" in note, note)
check("check_agents shows it too", "MAY BE STUCK" in w._tool_check_agents(ids=jB.id))
check("a stuck agent is worth waking the lead for (pending until read)",
      w._agent_inbox_pending(cid) is False)            # read just above
gateB.set()
check("*** the flag clears when chunks arrive - while it is still running ***",
      wait_until(lambda: not jB.hung and jB.state == "running", 2.0), (jB.hung, jB.state))
check("the transcript says it recovered",
      wait_until(lambda: any(e["kind"] == "note" and "no longer looks stuck" in e.get("text", "")
                             for e in entries(jB)), 3))
wait_until(lambda: jB.state == "idle", 10)
check("and the agent finishes normally, the stream assembled in order",
      jB.state == "idle" and "LATE-..........B" in jB.report_text, (jB.state, jB.report_text[:80]))
wB.done()

gateC = threading.Event()


def stalls_mid(kw, n):
    def g():
        yield chunk("part one ")
        gateC.wait(20)
        yield chunk("part two")
    return g()


use(Client(stalls_mid))
jC = hire("stall mid-stream")
check("*** a reply that stops streaming is flagged after the between-chunk allowance ***",
      wait_until(lambda: "stopped streaming" in (jC.hung or ""), S_ + TICK + SLACK + 3), jC.hung)
gateC.set()
wait_until(lambda: jC.state == "idle", 10)
check("and the text before and after the stall is one reply", "part one part two" in jC.report_text,
      jC.report_text[:200])

# ══ 4. a stop lands mid-request ═════════════════════════════════════════════════════
print("\n=== 4. stop lands mid-request at once ===")
gateD = threading.Event()


def never(kw, n):
    def g():
        gateD.wait(30)
        yield chunk("too late")
    return g()


use(Client(never))
jD = hire("block in the request")
wait_until(lambda: jD.phase == "request", 10)
time.sleep(0.3)
t0 = time.time()
w._tool_stop_agent(id=jD.id)
stopped = wait_until(lambda: jD.state == "idle", 10)
dt = time.time() - t0
check("*** a stop mid-request ends the task within about a second (not when the reply comes) ***",
      stopped and dt < 2.0, "%.2fs, state %s" % (dt, jD.state))
gateD.set()
time.sleep(0.3)
check("the abandoned request's late chunks do not revive it", jD.state == "idle", jD.state)

# ══ 5. the command phase, with real processes ═══════════════════════════════════════
print("\n=== 5. commands: busy-silent is fine, blocked is flagged, stdin is closed ===")
w.settings.setdefault("tool_permissions", {})["run_shell"] = "always"
PY = sys.executable
BUSY = tmp / "busy.py"
BUSY.write_text("import time\nt = time.time()\nwhile time.time() - t < 5.0:\n    pass\n",
                encoding="utf-8")
SLEEPER = tmp / "sleeper.py"
PIDF = tmp / "sleeper.pid"
SLEEPER.write_text("import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\n"
                   "time.sleep(90)\n", encoding="utf-8")
READER = tmp / "reader.py"
READER.write_text("x = input()\nprint('GOT', x)\n", encoding="utf-8")
cid5 = new_chat("shell")
as_lead(cid5)


def shell_child(cmd, done_word):
    seen = []

    def child(kw, n):
        if n == 0:
            return resp("", [tcall("s1", "run_shell", {"command": cmd})], USAGE_OBJ)
        seen.append(text_of(kw))
        return resp(done_word, None, USAGE_OBJ)
    return child, seen


child, seen_busy = shell_child('"%s" "%s"' % (PY, BUSY), "DONE-BUSY")
use(Client(child))
jE = hire("run a silent busy build")
wE = Watch(jE)
wait_until(lambda: jE.state == "idle", 40)
wE.done()
check("the busy command ran to the end", jE.state == "idle" and "DONE-BUSY" in jE.report_text,
      (jE.state, jE.error))
if os.name == "nt":
    check("its CPU was read through the job object", wE.max_cpu_known)
check("*** a silent but CPU-busy command past the threshold is NOT flagged ***", wE.first is None,
      wE.first)

child, _ = shell_child('"%s" "%s" "%s"' % (PY, SLEEPER, PIDF), "DONE-SLEEP")
use(Client(child))
jF = hire("run a command that blocks")
wF = Watch(jF)
if os.name == "nt":
    got = wait_until(lambda: bool(jF.hung), T + TICK + SLACK + 6)
    check("*** a command with no output and no CPU IS flagged ***", got, (jF.phase, jF.cpu_known))
    if wF.first:
        lag = wF.first[0] - wF.first[1]
        check("*** within threshold + one tick (+ one CPU sample) ***",
              lag <= T + TICK + app.AGENT_CPU_SAMPLE_S + SLACK,
              "flagged %.2fs after the command started (threshold %.1f)" % (lag, T))
    check("the reason names the command and says 0% CPU",
          "0% CPU" in jF.hung and "run_shell" in jF.hung, jF.hung)
    pid = int(PIDF.read_text()) if wait_until(lambda: PIDF.is_file() and PIDF.read_text(), 5) else 0

    def alive(p):
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % p, "/NH"], capture_output=True,
                             text=True, creationflags=0x08000000).stdout
        return str(p) in out
    time.sleep(1.5)
    check("*** hung never kills: the command and the agent are still alive ***",
          pid and alive(pid) and jF.state == "running", (pid, jF.state))
    w._tool_stop_agent(id=jF.id)
    check("stop_agent ends it", wait_until(lambda: jF.state == "idle", 15), jF.state)
    check("*** and the blocked command's tree is gone ***",
          pid and wait_until(lambda: not alive(pid), 10), pid)
    check("the flag is gone once it is not running", not jF.hung, jF.hung)
else:
    print("(skipped: CPU sampling uses Windows job objects)")
    w._tool_stop_agent(id=jF.id)
    wait_until(lambda: jF.state == "idle", 15)
wF.done()

child, seen_read = shell_child('"%s" "%s"' % (PY, READER), "DONE-READ")
use(Client(child))
t0 = time.time()
jG = hire("run a command that asks for input")
wait_until(lambda: jG.state == "idle", 30)
check("*** a command waiting on input fails AT ONCE (stdin is closed), it does not hang ***",
      jG.state == "idle" and seen_read and "EOFError" in seen_read[0] and time.time() - t0 < 20,
      (jG.state, seen_read[:1]))

# ══ 6. idle and waiting are never hung ══════════════════════════════════════════════
print("\n=== 6. idle or waiting for an hour is not hung ===")
jA.phase, jA.signal_t, jA.chunks = "request", time.time() - 3600, 0
check("*** an idle agent with an hour-old clock is not flagged ***",
      app.agent_hung_reason(jA) == "" and jA not in w._agent_hung_scan() and not jA.hung)
jA.phase = ""
cid6 = new_chat("wait")
as_lead(cid6)


def asks(kw, n):
    if n == 0:
        return resp("", [tcall("q1", "ask_lead", {"question": "which branch?"})], USAGE_OBJ)
    return resp("DONE-WAIT", None, USAGE_OBJ)


use(Client(asks))
jW = hire("ask the lead")
wait_until(lambda: jW.state == "waiting_on_lead", 15)
jW.phase, jW.signal_t, jW.chunks = "request", time.time() - 3600, 0
time.sleep(3 * TICK)
check("*** a waiting agent with an hour-old clock is not flagged ***",
      jW.state == "waiting_on_lead" and not jW.hung, (jW.state, jW.hung))
jW.phase = ""
w._tool_message_agent(id=jW.id, text="main")
wait_until(lambda: jW.state == "idle", 15)

# ══ 7. survival ═════════════════════════════════════════════════════════════════════
print("\n=== 7. survival: working rows, interrupted after a restart, app close ===")
check("agent_row_state: working/queued/waiting read interrupted, finished rows stay",
      [app.agent_row_state({"state": s}) for s in ("working", "queued", "waiting", "ok",
                                                   "error", "cancelled")] ==
      ["interrupted"] * 3 + ["ok", "error", "cancelled"])
cid7 = new_chat("survive")
as_lead(cid7)
gate7 = threading.Event()


def held(kw, n):
    def g():
        gate7.wait(30)
        yield chunk("DONE-HELD")
    return g()


use(Client(held))
w._run_temperature = 0.3
j7 = hire("keep working until released")
w._run_temperature = None


def row7():
    return next((r for r in w.chats["chats"][cid7].get("agents") or [] if r.get("id") == j7.uid), None)


check("*** a row is written as `working` when the agent starts ***",
      wait_until(lambda: (row7() or {}).get("state") == "working", 10), row7())
r7 = row7() or {}
check("it carries what a restart needs (endpoint asked, project, temperature)",
      "ep_req" in r7 and "project" in r7 and r7.get("temp") == 0.3, r7)
check("while the agent lives, the roster shows it live, not the row",
      [x["state"] for x in w._panel_agents(w.chats["chats"][cid7]) if x["id"] == j7.uid] == ["running"])
n_marked = w._agent_close_rows()
r7 = row7() or {}
check("*** app close marks a working agent's row `interrupted`, saying why ***",
      n_marked >= 1 and r7.get("state") == "interrupted" and "app closed" in r7.get("note", ""), r7)
gate7.set()
wait_until(lambda: j7.state == "idle", 10)

# A previous session died mid-task: its row still says working and nothing is behind it.
cid8 = new_chat("after-restart")
as_lead(cid8)
LONG_BG = "BACKGROUND-START " + ("lorem ipsum " * 900) + " BACKGROUND-END"     # ~11 KB
LONG_TASK = "Review the parser change thoroughly. " * 8 + "TASK-END"         # > 200 chars
done_spec = Client(lambda kw, n: resp("DONE-SPEC", None, USAGE_OBJ))
use(done_spec)
jS = hire(LONG_TASK, context=LONG_BG)
wait_until(lambda: jS.state == "idle", 20)
spec = next((e for e in entries(jS) if e["kind"] == "spec"), None)
check("the transcript records the task as given, uncapped (a `spec` entry)",
      spec and spec.get("task") == LONG_TASK and spec.get("context") == LONG_BG)
check("the window never receives the spec (it can be ~50 KB and is not drawn)",
      not any(e["kind"] == "spec" for e in w._panel_agent_transcript(cid, jS.uid, 0)["entries"])
      if jS.chat_id == cid else
      not any(e["kind"] == "spec" for e in w._panel_agent_transcript(cid8, jS.uid, 0)["entries"]))
dead = {"id": "deadbeef0001", "job": "ag1", "name": "crashed", "transcript": jS.transcript,
        "task": LONG_TASK[:200], "tasks": 1, "state": "working", "steps": 2, "calls": 3,
        "chars": 0, "dur": 0, "ts": time.time(), "endpoint": "primary", "workspace": "",
        "changed": [], "note": "", "report": "", "ep_req": "", "project": "", "temp": 0.3}
w.chats["chats"][cid8]["agents"] = [dead] + list(w.chats["chats"][cid8].get("agents") or [])
prow = next((x for x in w._panel_agents(w.chats["chats"][cid8]) if x["id"] == dead["id"]), {})
check("*** a reopened chat shows the cut-off agent as `interrupted`, never `working` ***",
      prow.get("state") == "interrupted", prow)
check("and offers to restart it", prow.get("restart") == 1, prow)
tv = w._panel_agent_transcript(cid8, dead["id"], 0)
check("its window: state interrupted, can restart, transcript readable",
      tv["ok"] and tv["state"] == "interrupted" and tv.get("can_restart") is True and tv["entries"],
      {k: tv.get(k) for k in ("ok", "state", "can_restart", "note")})
rep = w._panel_agent_report(cid8, dead["id"])
check("its report pane says it was interrupted (not 'too old')", "interrupted" in rep["note"], rep)
ca = w._tool_check_agents()
check("*** check_agents tells the lead it was interrupted, and how to re-run it ***",
      "INTERRUPTED" in ca and 'stop_agent(id="deadbeef0001", restart=true)' in ca, ca)

# ══ 8. restart ══════════════════════════════════════════════════════════════════════
print("\n=== 8. restart: a hung agent, a row after an app restart, the window's control ===")
c8 = use(Client(lambda kw, n: resp("DONE-RESTARTED", None, USAGE_OBJ)))
t8 = w._tool_stop_agent(id="deadbeef0001", restart=True)
check("restarting a row from a dead session hires a new agent", "restarted as" in t8, t8)
jR = next((j for j in w._agent_jobs_of(cid8) if j.restart_of == "deadbeef0001"), None)
wait_until(lambda: jR is not None and jR.state == "idle", 20)
first_req = text_of(c8.calls[0]) if c8.calls else ""
check("*** it runs the FULL task and background (past the 8,000-char entry cap) ***",
      "TASK-END" in first_req and "BACKGROUND-END" in first_req and len(LONG_BG) > 8000)
check("*** with the row's frozen temperature ***",
      jR is not None and jR.ctx.temperature == 0.3 and c8.calls and c8.calls[0].get("temperature") == 0.3,
      (jR and jR.ctx.temperature, c8.calls and c8.calls[0].get("temperature")))
check("the new agent finished", jR is not None and "DONE-RESTARTED" in jR.report_text)

gate9 = threading.Event()


def wedged(kw, n):
    def g():
        gate9.wait(30)
        yield chunk("never mind")
    return g()


cid9 = new_chat("restart-live")
as_lead(cid9)
use(Client(wedged))
jH = hire("get wedged")
wait_until(lambda: bool(jH.hung), F + TICK + SLACK + 3)
c9 = use(Client(lambda kw, n: resp("DONE-FRESH", None, USAGE_OBJ)))
t9 = w._tool_stop_agent(id=jH.id, restart=True)
check("stop_agent(restart=true) on a hung agent restarts it", "restarted as" in t9, t9)
jN = next((j for j in w._agent_jobs_of(cid9) if j.restart_of == jH.uid), None)
check("*** the new agent has the same task and a new identity ***",
      jN is not None and jN.task == jH.task and jN.uid != jH.uid and jH.restarted_to == jN.id)
wait_until(lambda: jH.state in app.AGENT_GONE and jN.state == "idle", 20)
check("the old one is let go, the new one reports",
      jH.state == "retired" and "DONE-FRESH" in jN.report_text, (jH.state, jN.report_text[:80]))
uids9 = [r.get("id") for r in w.chats["chats"][cid9].get("agents") or []]
check("*** the old record stays, for comparison ***", jH.uid in uids9 and jN.uid in uids9, uids9)
gate9.set()

cp = w._panel_agent_control(cid8, "deadbeef0001", "restart")
check("the window's Restart works on a row too", cp.get("ok") and cp.get("id"), cp)
wait_until(lambda: all(j.state == "idle" for j in w._agent_jobs_of(cid8)
                       if j.state not in app.AGENT_GONE), 20)
cross = w._panel_agent_control(cid8, jN.uid, "restart")     # jN lives in cid9
check("the window's Restart is contained to its own chat",
      not cross.get("ok") and "another conversation" in cross.get("note", ""), cross)
check("a user's restart is cc'd to the lead",
      "restarted" in (w._agent_inbox_take(cid8) or ""))

# ══ 9. _chat_mutate on the UI thread ════════════════════════════════════════════════
print("\n=== 9. _chat_mutate on the UI thread runs inline ===")
_old, _oldpost = app._UI_THREAD[0], w._post
app._UI_THREAD[0] = threading.current_thread()
# Posted work never runs here, exactly as on the real UI thread while it is busy calling us:
# the old post-and-wait would sit out PLAN_UI_WAIT_S and report failure.
w._post = lambda fn, key=None: None
try:
    t0 = time.time()
    okm = w._chat_mutate(lambda c: c.__setitem__("zz_inline", 1), cid9)
    dtm = time.time() - t0
finally:
    app._UI_THREAD[0] = _old
    w._post = _oldpost
check("*** on the UI thread it applies at once instead of waiting PLAN_UI_WAIT_S for itself ***",
      okm and dtm < 2.0 and w.chats["chats"][cid9].get("zz_inline") == 1, (okm, dtm))

# ══ 10. pins ════════════════════════════════════════════════════════════════════════
print("\n=== 10. the SOW's numbers and the tool contract ===")
check("D7 defaults: 600 s to first token, 180 s between chunks, 300 s quiet command",
      DEFAULTS[:3] == (600.0, 180.0, 300.0), DEFAULTS)
check("no wall clock by default (§6.8)", DEFAULTS[3] == 0)
check("the network timeout outlasts the first-token allowance (the flag is seen first)",
      DEFAULTS[4] > DEFAULTS[0], DEFAULTS)
check("agent requests stream by default", DEFAULTS[5] is True)
check("stop_agent takes restart",
      "restart" in app.TOOL_SCHEMAS["stop_agent"]["function"]["parameters"]["properties"])
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
check("on_close marks rows before reaping", re.search(
    r"self\._agent_close_rows\(\)\s*\n\s*self\._agent_reap_all\(\"\", \"the app closed\"\)", src))
html = (HERE / "web_ui.html").read_text(encoding="utf-8")
check("the agent window offers Restart and shows the hung reason",
      'data-act="restart"' in html and "ahung" in html and 'e.kind === "hung"' in html)
check("the bridge's control call carries restart (one generic action path)",
      "def panel_agent_control" in (HERE / "web_main.py").read_text(encoding="utf-8"))

w._closed = True
print("\n%d passed, %d failed" % (ok, fail))
print("AGENTS HUNG (E) %s  %d passed, %d failed" % ("OK" if fail == 0 else "FAILED", ok, fail))
sys.exit(0 if fail == 0 else 1)
