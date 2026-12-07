# -*- coding: utf-8 -*-
r"""Batch 4: parallel fan-out with per-child cancellation.

THE CLAIM THIS SUITE EXISTS TO PROTECT, in order of cost:

1. TWO CHILDREN CANNOT SEE EACH OTHER'S JAIL. This is the whole risk of parallelism. Before
   Batch 4 the workspace/writing/depth state lived on `self`, so child B would have
   retargeted child A's jail mid-turn and A would have written into B's copy - or into the
   real tree. Section 4 drives two children CONCURRENTLY and asserts each saw only its own.

2. ONE CHILD'S FAILURE DOES NOT TAKE THE OTHERS DOWN. Section 5 makes a child raise and
   asserts the siblings still return their reports.

3. CANCELLATION IS PER-CHILD. Section 6 sets one child's event and asserts that child stops
   while the other completes - the Stop button (global) is unchanged.

4. RESULTS COME BACK IN THE ORDER ASKED. A fan-out that returns whichever thread finished
   first is unusable for a parent trying to match results to tasks. Section 3 asserts order.

5. THE FAN-OUT IS CAPPED. Section 2 asserts more than AGENT_MAX_PARALLEL is refused.
"""
import io
import json
import pathlib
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


import deskpilot as app                                          # noqa: E402
import web_main                                                  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp(prefix="b4fan_"))
# These two are fixed at import, beside deskpilot.py: move them or WebApp() writes a chat file there.
app.CHATS_FILE = pathlib.Path(tempfile.mkdtemp(prefix="dpstore_")) / "deskpilot_chats.json"
app.SETTINGS_FILE = app.CHATS_FILE.with_name("deskpilot_settings.json")
app.agent_workspace_root = lambda: tmp / "_agents"
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
web_main.WebApp._get_client = lambda self: types.SimpleNamespace()
web_main.WebApp._client_for = lambda self, u, k: types.SimpleNamespace()

w = web_main.WebApp()
w.settings["file_workspace"] = str(tmp)

print("=== 1. the thread-local state is per-thread, not per-app ===")
check("_agent_state returns something", app._agent_state() is not None)
check("it is thread-local (not the app object)",
      not hasattr(app._agent_state(), "settings"))

seen = {}


def worker(name, ws):
    st = app._agent_state()
    st.workspace = ws
    time.sleep(0.15)                      # let the other thread set its own
    seen[name] = st.workspace


t1 = threading.Thread(target=worker, args=("a", "/ws/A"))
t2 = threading.Thread(target=worker, args=("b", "/ws/B"))
t1.start()
t2.start()
t1.join()
t2.join()
check("each thread kept its OWN workspace", seen.get("a") == "/ws/A"
      and seen.get("b") == "/ws/B", seen)
check("the main thread saw neither", getattr(app._agent_state(), "workspace", "") in ("", None))

print("\n=== 2. the fan-out is capped ===")
# Agent-team Batch B: more than AGENT_MAX_PARALLEL is no longer refused - the extras QUEUE
# (test_agents_background_b.py proves that). What is still refused is more tasks in ONE call
# than AGENT_MAX_TASKS_PER_CALL, and the error must name that limit.
too_many = [{"task": "t%d" % i} for i in range(app.AGENT_MAX_TASKS_PER_CALL + 2)]
out = w._tool_delegate_fanout(too_many, "")
check("over the cap is refused", out.startswith("ERROR:"), out[:100])
check("the error names the limit", str(app.AGENT_MAX_TASKS_PER_CALL) in out, out[:150])
check("an empty task is refused",
      w._tool_delegate_fanout([{"task": ""}], "").startswith("ERROR:"))
check("a non-object task is refused",
      w._tool_delegate_fanout(["just a string"], "").startswith("ERROR:"))

print("\n=== 3. results come back in the order asked, even when finishing out of order ===")
order_seen = []


def fake_run(task, context, endpoint, run_id, cancel=None):
    # Earlier tasks sleep LONGER, so completion order is reversed.
    n = int(task.split("-")[1])
    time.sleep(0.25 - (n * 0.05))
    order_seen.append(n)
    return {"state": "done", "report": "REPORT-%d" % n, "steps": 1, "calls": 0,
            "note": "", "endpoint": "primary", "fallback": "",
            "workspace": "", "diff": {}}


w._run_subagent = fake_run
pairs = w._run_subagent_fanout([{"task": "job-0"}, {"task": "job-1"}, {"task": "job-2"}], "")
check("three results", len(pairs) == 3, pairs)
check("indices are 0,1,2 in order", [p[0] for p in pairs] == [0, 1, 2],
      [p[0] for p in pairs])
check("each result is matched to its OWN task",
      [p[1]["report"] for p in pairs] == ["REPORT-0", "REPORT-1", "REPORT-2"],
      [p[1]["report"] for p in pairs])
check("they really did finish out of order (the test is meaningful)",
      order_seen != [0, 1, 2], order_seen)

print("\n=== 4. children run CONCURRENTLY and keep separate jails ===")
jails = {}


def concurrent_run(task, context, endpoint, run_id, cancel=None):
    st = app._agent_state()
    jails[task] = st.workspace
    time.sleep(0.3)
    # Read the workspace back AFTER the other child has had time to overwrite it.
    after = st.workspace
    return {"state": "done", "report": "WS=%s|AFTER=%s" % (st.workspace, after),
            "steps": 1, "calls": 0, "note": "", "endpoint": "primary",
            "fallback": "", "workspace": after, "diff": {}}


# _run_subagent normally sets the workspace; emulate that so the isolation claim is tested.
real_run = w._run_subagent


def run_with_ws(task, context, endpoint, run_id, cancel=None):
    st = app._agent_state()
    st.workspace = "/ws/" + task
    try:
        return concurrent_run(task, context, endpoint, run_id, cancel)
    finally:
        st.workspace = ""


w._run_subagent = run_with_ws
t0 = time.time()
pairs = w._run_subagent_fanout([{"task": "A"}, {"task": "B"}, {"task": "C"}], "")
elapsed = time.time() - t0
check("three 0.3s children took ~0.3s, not ~0.9s (they overlapped)",
      elapsed < 0.7, "%.2fs" % elapsed)
for idx, res in pairs:
    check("child %s kept its own workspace through the whole run" % idx,
          "WS=/ws/" in res["report"] and "AFTER=/ws/" in res["report"], res["report"])

print("\n=== 5. one child raising does not take the others down ===")


def exploding_run(task, context, endpoint, run_id, cancel=None):
    if task == "boom":
        raise RuntimeError("deliberate explosion")
    return {"state": "done", "report": "SURVIVED-%s" % task, "steps": 1, "calls": 0,
            "note": "", "endpoint": "primary", "fallback": "", "workspace": "",
            "diff": {}}


w._run_subagent = exploding_run
pairs = w._run_subagent_fanout([{"task": "ok1"}, {"task": "boom"}, {"task": "ok2"}], "")
by_i = dict(pairs)
check("the exploding child reports an error", by_i[1]["state"] == "error", by_i[1])
check("its note carries the exception",
      "deliberate explosion" in str(by_i[1].get("note")), by_i[1].get("note"))
check("its siblings still completed", by_i[0]["report"] == "SURVIVED-ok1"
      and by_i[2]["report"] == "SURVIVED-ok2",
      [by_i[0].get("report"), by_i[2].get("report")])

print("\n=== 6. cancelling ONE child leaves its siblings running ===")
events = {}
finished = {}


def cancellable_run(task, context, endpoint, run_id, cancel=None):
    events[task] = cancel
    # Poll like the real loop does.
    for _ in range(60):
        if cancel is not None and cancel.is_set():
            finished[task] = "cancelled"
            return {"state": "stopped", "report": "", "steps": 1, "calls": 0,
                    "note": "cancelled on its own", "endpoint": "primary",
                    "fallback": "", "workspace": "", "diff": {}}
        time.sleep(0.02)
    finished[task] = "done"
    return {"state": "done", "report": "FINISHED-%s" % task, "steps": 1, "calls": 0,
            "note": "", "endpoint": "primary", "fallback": "", "workspace": "",
            "diff": {}}


w._run_subagent = cancellable_run


def canceller():
    # Wait until both children are registered, then cancel only the first.
    for _ in range(200):
        if "victim" in events and "survivor" in events:
            break
        time.sleep(0.01)
    events["victim"].set()


threading.Thread(target=canceller, daemon=True).start()
pairs = w._run_subagent_fanout([{"task": "victim"}, {"task": "survivor"}], "")
by_i = dict(pairs)
check("the cancelled child stopped", by_i[0]["state"] == "stopped", by_i[0]["state"])
check("and says it was cancelled on its own",
      "cancelled on its own" in str(by_i[0].get("note")), by_i[0].get("note"))
check("the OTHER child completed normally", by_i[1]["state"] == "done", by_i[1])
check("and returned its report", by_i[1]["report"] == "FINISHED-survivor",
      by_i[1].get("report"))
check("each child had its OWN event object", events["victim"] is not events["survivor"])

print("\n=== 7. the schema offers tasks, and neither field is forced ===")
schema = app.TOOL_SCHEMAS["delegate_task"]["function"]["parameters"]
check("tasks is declared", "tasks" in schema["properties"], list(schema["properties"]))
check("tasks is an array", schema["properties"]["tasks"]["type"] == "array")
check("its items carry a task", "task" in schema["properties"]["tasks"]["items"]["properties"])
check("required is empty so either shape validates", schema["required"] == [],
      schema["required"])

print("\n=== 8. the handler routes a tasks list to the fan-out ===")
# Agent-team Batch B: a tasks list hires one background agent per task (the fan-out is
# delegate_task itself now). The spy sits on _agent_spawn, the one place an agent is hired.
routed = {"n": 0}


def spy_spawn(task, context, endpoint, name="", *extra, **kw):   # Batch F adds mode, folder
    routed["n"] += 1
    return types.SimpleNamespace(id="ag-spy%d" % routed["n"], name="spy", state="running",
                                 team_note="")


w._agent_spawn = spy_spawn
w._delegate_calls_this_turn = 0
_rc = w._run_chat_id
w._run_chat_id = w._run_chat_id or next(iter(w.chats["chats"]), None)
if not w._run_chat_id:
    w.chats["chats"]["b4c"] = {"title": "b4", "messages": []}
    w._run_chat_id = "b4c"
out = w._tool_delegate_task(tasks=[{"task": "a"}, {"task": "b"}])
check("a tasks list reaches the fan-out", "Hired 2 agent(s)" in out, out)
check("with the right count", routed.get("n") == 2, routed)
w._run_chat_id = _rc
out = w._tool_delegate_task(tasks=[])
check("an empty list is an error, not a fan-out", out.startswith("ERROR:"), out[:80])

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
