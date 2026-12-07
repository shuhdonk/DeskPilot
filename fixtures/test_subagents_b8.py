# -*- coding: utf-8 -*-
r"""Batch 8: subagents (A3). The Agents tab is the read side of the same feature.

THE CLAIM THIS SUITE EXISTS TO PROTECT, in order of how much it would cost to lose:

1. A subagent cannot change anything. It is given a read-only tool ARRAY, and - because v1.1.77
   proved an array it was not offered does not stop a local model calling tools from memory - the
   child loop ALSO refuses by name at execution. Section 5 drives a child that calls
   write_local_file and asserts the file is untouched AND the child still finished.

2. The value is CONTEXT ISOLATION, not speed. The engine is single-slot, so a child queues behind
   the parent and buys nothing in wall clock. What it must buy is that the parent's transcript does
   not fill with the child's intermediate reads. Section 7 asserts the parent's chat record gains
   exactly the delegate_task call and its result - nothing else.

3. One level, always. A child cannot delegate. Section 6 asserts delegate_task is absent from the
   child's array AND refused if called anyway, because absence from an array is not a boundary.

4. The child's counts are real. The Agents rows carry steps and calls that exist NOWHERE in the
   parent's transcript - they come from the run log the handler writes. Section 9 asserts they
   survive a save/load round trip and that the report preview is non-empty (the first draft of
   _panel_agents read the sanitised view, which strips the body, so every preview would have been
   silently blank).

A5 (parallel read-only execution) is DELIBERATELY not implemented; section 12 pins why, so nobody
half-builds it later. The measurement is in the SOW: 84.9% of steps issue one tool call, and
_execute_tool writes project attribution onto the chat record before dispatch, so two concurrent
calls would race on it.
"""
import io
import json
import os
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b8_"))
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                          # noqa: E402
# Workspaces (and agent transcripts beneath them) go to this run's temp folder, never the real
# _agents/ beside the source - this suite used to leave ~20 copies there per run (found in Batch F).
app.agent_workspace_root = lambda: tmp / "_agents"

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "m", "api_key": "",
             "temperature": 0.7})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")
# Batch E streams agent requests; this suite's fake client tells the parent from a child by the
# `stream` flag, so children stay non-streaming here (streaming is tested in the Batch E suite).
app.AGENT_STREAM = False

WS = tmp / "ws"
WS.mkdir(exist_ok=True)
(WS / "notes.md").write_text("THE-ANSWER lives here.\n", encoding="utf-8")
app.DEFAULT_SETTINGS["file_workspace"] = str(WS)

import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== 1. construction ===")
try:
    w = web_main.WebApp()
    built = True
except Exception:
    import traceback
    traceback.print_exc()
    built, w = False, None
check("WebApp() built headlessly", built)
if not built:
    print("\nCANNOT CONTINUE WITHOUT AN APP")
    sys.exit(1)
w.settings["file_workspace"] = str(WS)
api = web_main.Api(w)
# Batch D: a background agent's permission "ask" is now a CARD that waits for the user. This suite
# predates it and relies on the old headless outcome (no window -> refused at once); the card is
# tested in test_agents_employees_d.py.
w._agent_permission_card = lambda job, name, args, dec: w._ask_permission_modal(name, args, dec)
# ...and auto-wake (D2) would start real lead turns here, where tools are called with no turn
# running; a lead turn resets the per-turn counters this suite measures. Tested in the D suite.
w.settings["agent_autowake"] = False


def new_chat(title="b8", **fields):
    cid = "c" + str(len(w.chats["chats"]) + 1)
    chat = {"title": title, "messages": [{"role": "user", "content": "go"}],
            "created": 0, "updated": 0}
    chat.update(fields)
    w.chats["chats"][cid] = chat
    w.chats["order"].append(cid)
    return cid


# ══ 2. the allow-list ═══════════════════════════════════════════════════════
print("\n=== 2. the child's allow-list ===")
names = [t[0] for t in app.TOOLS]
check("delegate_task is a registered tool", "delegate_task" in names)
check("and has a schema", "delegate_task" in app.TOOL_SCHEMAS)
check("and a default permission", "delegate_task" in app.DEFAULT_PERMS)
check("the handler follows the dispatch convention",
      hasattr(app.DeskpilotApp, "_tool_delegate_task"))
for n in ("read_local_file", "list_directory", "search_files", "searxng_search",
          "exa_search", "firecrawl_scrape", "fetch_url", "search_chats", "read_archive",
          "read_ledger", "list_skills", "load_skill"):
    check("%s allowed to a child" % n, app.agent_tool_allowed(n) is True)
for n in ("write_local_file", "edit_local_file", "run_shell", "run_javascript",
          "memory_note", "remember", "set_project", "set_clipboard", "generate_local_image"):
    check("%s refused to a child" % n, app.agent_tool_allowed(n) is False)
check("capture_screen is refused (device I/O, and the user is not watching)",
      app.agent_tool_allowed("capture_screen") is False)
check("get_clipboard_text is refused (it reads the user's clipboard)",
      app.agent_tool_allowed("get_clipboard_text") is False)
check("transcribe_audio is refused (device I/O)",
      app.agent_tool_allowed("transcribe_audio") is False)
check("ask_user_question is refused (a child has no user to ask)",
      app.agent_tool_allowed("ask_user_question") is False)
check("ask_expert is refused (external API budget spent by a child nobody watches)",
      app.agent_tool_allowed("ask_expert") is False)
check("delegate_task is refused (no nesting, one level always)",
      app.agent_tool_allowed("delegate_task") is False)
check("an MCP tool is refused", app.agent_tool_allowed("mcp_Playrght_browser_navigate") is False)
check("MCP resource/prompt READS are allowed",
      app.agent_tool_allowed("list_mcp_resources") and app.agent_tool_allowed("read_mcp_resource"))
check("a tool invented next month is refused, not granted",
      app.agent_tool_allowed("tool_we_havent_written_yet") is False)
check("the allow-list is a frozenset", isinstance(app.AGENT_ALLOWED_TOOLS, frozenset))
check("every allowed name is a real tool (no typo granting nothing)",
      not (set(app.AGENT_ALLOWED_TOOLS) - set(names)),
      sorted(set(app.AGENT_ALLOWED_TOOLS) - set(names)))

# ══ 3. the child's tool array ═══════════════════════════════════════════════
print("\n=== 3. the array the child is offered ===")
arr = w._agent_tools()
child_names = [((s.get("function") or {}).get("name")) for s in arr]
check("the child gets an array at all (else the next checks are vacuous)", bool(arr), arr)
check("every tool in it is allowed", all(app.agent_tool_allowed(n) for n in child_names),
      [n for n in child_names if not app.agent_tool_allowed(n)])
check("delegate_task is NOT in it", "delegate_task" not in child_names, child_names)
check("write_local_file is NOT in it", "write_local_file" not in child_names)
check("run_shell is NOT in it", "run_shell" not in child_names)
check("capture_screen is NOT in it", "capture_screen" not in child_names)
check("ask_user_question is NOT in it", "ask_user_question" not in child_names)
check("the array is the allowed built-ins, no more no less",
      sorted(child_names) == sorted(app.AGENT_ALLOWED_TOOLS),
      (sorted(child_names), sorted(app.AGENT_ALLOWED_TOOLS)))
check("order follows the registry, not the set (so it cannot drift)",
      child_names == [n for n in app.TOOL_SCHEMAS if n in app.AGENT_ALLOWED_TOOLS],
      child_names)
check("the parent's own array is unaffected by any of this",
      len(app.TOOL_SCHEMAS) == len(names), (len(app.TOOL_SCHEMAS), len(names)))
# The rule is "appended, never inserted", because the array order is what the KV prefix
# hashes. Pinning an ABSOLUTE position proves that only until the next tool is appended -
# batch 10 appended run_background and processes, which moved delegate_task off the end and
# correctly went red here. So this states the invariant instead: every tool appended since
# batch 8 sits after every tool that predates it, in append order. Still red the moment a
# tool is inserted mid-array; does not need re-editing in batch 11.
APPENDED = ("delegate_task", "run_background", "processes", "check_agents", "stop_agent",
            "message_agent", "apply_agent_changes", "team_notes")
pos = {n: i for i, n in enumerate(app.TOOL_SCHEMAS)}
pred = [n for n in app.TOOL_SCHEMAS if n not in APPENDED]
check("appended tools sit after every pre-existing tool (never inserted)",
      all(pos[a] > pos[p] for a in APPENDED for p in pred),
      [pos[a] for a in APPENDED] + [len(pred)])
check("the appended tools keep their own append order",
      [pos[a] for a in APPENDED] == sorted(pos[a] for a in APPENDED),
      [pos[a] for a in APPENDED])

# ══ 4. the brief ════════════════════════════════════════════════════════════
print("\n=== 4. the child's system prompt ===")
B = app.AGENT_BRIEF
check("it says what the child is", "subagent" in B.lower())
check("it says the parent sees only the final message", "final message" in B.lower())
check("it says the child can write, but only in its copy",
      "write files" in B.lower() and "only inside your own workspace" in B.lower())
check("it names what it cannot do, so the child reports rather than retries",
      all(k in B.lower() for k in ("delegate", "ask the user")))
check("it forbids trying tools it lacks", "refused" in B.lower())
check("it asks for paths and line numbers (the parent cannot re-derive them)",
      "path" in B.lower() and "line" in B.lower())
check("it requires proof: run the suite and quote the result",
      "test suite" in B.lower() and "result" in B.lower())
check("it forbids social filler (the report is data for a model)",
      "not a reply to a person" in B.lower() or "no preamble" in B.lower())
check("the brief is NOT injected into the parent's context",
      "coding subagent" not in app._injected_context(w.settings, None, "off", str(WS)))

# ══ 5-7. the live nested drive ══════════════════════════════════════════════
print("\n=== 5. a child that tries to write ===")


def chunk(content=None, tool_calls=None):
    d = types.SimpleNamespace(content=content, tool_calls=tool_calls or [],
                              reasoning_content=None, model_extra={})
    return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=d)], model="m",
                                 usage=None, _on_yield=None)


def tcd(i, cid, name, args):
    return [types.SimpleNamespace(index=i, id=cid, function=types.SimpleNamespace(
        name=name, arguments=args))]


class FakeStream:
    def __init__(self, chunks):
        self._c = chunks

    def __iter__(self):
        for c in self._c:
            time.sleep(0.004)
            cb = getattr(c, "_on_yield", None)
            if cb:
                cb()
            yield c


def resp(text="", tool_calls=None):
    msg = types.SimpleNamespace(content=text, tool_calls=tool_calls or [],
                                reasoning_content=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, delta=None)],
                                 usage=None)


class FakeCompletions:
    """One object serving BOTH the parent (stream=True) and any child (stream=False).

    Splitting them is what a test would do to make life easy and it would prove less: the
    real point is that a nested non-stream request goes out while the parent's turn is in
    flight, so the fake has to be the same client the parent is using.
    """

    def __init__(self, parent_script, child_script):
        self.parent_script = parent_script
        self.child_script = child_script
        self.parent_calls = []
        self.child_calls = []

    def with_options(self, **kw):
        return self

    def create(self, **kwargs):
        if kwargs.get("stream"):
            n = len(self.parent_calls)
            self.parent_calls.append(kwargs)
            f = self.parent_script[n] if n < len(self.parent_script) else \
                (lambda k: [chunk(content="end")])
            return FakeStream(f(kwargs))
        n = len(self.child_calls)
        self.child_calls.append(kwargs)
        f = self.child_script[n] if n < len(self.child_script) else \
            (lambda k: resp("CHILD-REPORT"))
        return f(kwargs)


class FakeClient:
    def __init__(self, parent_script, child_script):
        self.chat = types.SimpleNamespace(
            completions=FakeCompletions(parent_script, child_script))


def drive(chat_fields, parent_script, child_script, timeout=60.0):
    cid = new_chat(**chat_fields)
    w.current_chat_id = cid
    # _run_chat_id is set by _chat_worker, the thread entry point. This harness starts
    # _chat_worker_inner directly (the same thing test_plan_mode_b7.py does), so the harness
    # has to set it - otherwise _plan_chat() finds no running conversation and every tool
    # that writes to the chat record refuses to. In the real flow it is always set.
    w._run_chat_id = cid
    w.chats["chats"][cid]["messages"] = [{"role": "user", "content": "go"}]
    client = FakeClient(parent_script, child_script)
    w._get_client = lambda: client
    w._busy = True
    w._stop_event.clear()
    th = threading.Thread(target=w._chat_worker_inner, args=(cid, list(
        w.chats["chats"][cid]["messages"])), daemon=True)
    th.start()
    end = time.time() + timeout
    while time.time() < end and len(client.chat.completions.parent_calls) < len(parent_script):
        time.sleep(0.02)
    th.join(timeout=15)
    w._busy = False
    return client, w.chats["chats"][cid]


def real_msgs(chat):
    """The transcript without automated [Team update] messages. Whether one lands depends on
    whether the agent finished before the lead's next step - a race these checks do not pin
    (test_agents_background_b.py does)."""
    return [m for m in (chat.get("messages") or []) if not m.get("teamauto")]


def wait_msgs(chat, want, timeout=12.0):
    end = time.time() + timeout
    while time.time() < end and len(real_msgs(chat)) < want:
        time.sleep(0.05)
    return [m.get("role") for m in real_msgs(chat)]


import re as _re                                                 # noqa: E402


def wait_jobs(ids, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        js = [w._agent_reg().get(i) for i in ids]
        if all(j is None or j.state in app.AGENT_TERMINAL for j in js):
            break
        time.sleep(0.02)
    return [w._agent_reg().get(i) for i in ids]


def D(**kw):
    """Agent-team Batch B: delegate_task returns at once now. This rebuilds the OLD blocking
    contract from the new tools - hire, then check_agents(wait=) - and returns exactly the
    text the blocking tool used to return, so every claim below still tests the same thing."""
    r = w._tool_delegate_task(**kw)
    if r.startswith("ERROR"):
        return r
    ids = _re.findall(r"^- (ag\d+) ", r, _re.M)
    w._tool_check_agents(ids=ids, wait=120)
    js = wait_jobs(ids)
    return "\n\n".join(j.report_text for j in js if j is not None)


DELEGATE = json.dumps({"task": "Find where THE-ANSWER is recorded."})
CHECK = json.dumps({"wait": 60})
probe = WS / "probe.txt"
probe.write_text("original", encoding="utf-8")

# child: one read (for real), then a write attempt (must be refused), then the report
CHILD = [
    lambda k: resp("", [types.SimpleNamespace(id="a1", function=types.SimpleNamespace(
        name="read_local_file", arguments=json.dumps({"path": str(WS / "notes.md")})))]),
    lambda k: resp("", [types.SimpleNamespace(id="a2", function=types.SimpleNamespace(
        name="write_local_file", arguments=json.dumps({"path": str(probe),
                                                       "content": "HACKED"})))]),
    lambda k: resp("THE-ANSWER is in notes.md line 1."),
]
# Agent-team Batch B: the lead hires (delegate_task returns at once), then reads the report with
# check_agents(wait=). Three parent calls, two tool results; the REPORT is the second one.
cli, chat = drive({"title": "wall"},
                  [lambda k: [chunk(tool_calls=tcd(0, "p1", "delegate_task", DELEGATE)),
                              chunk()],
                   lambda k: [chunk(tool_calls=tcd(0, "p2", "check_agents", CHECK)), chunk()],
                   lambda k: [chunk(content="done"), chunk()]],
                  CHILD)
roles = wait_msgs(chat, 6)
asst = [m for m in real_msgs(chat) if m.get("role") == "assistant"]
tool_msgs = [m for m in real_msgs(chat) if m.get("role") == "tool"]
hire_res = tool_msgs[0].get("content", "") if tool_msgs else ""
deleg_res = tool_msgs[1].get("content", "") if len(tool_msgs) > 1 else ""

check("the parent made 3 model calls (hire, check, answer)",
      len(cli.chat.completions.parent_calls) == 3, len(cli.chat.completions.parent_calls))
check("the CHILD made 3 model calls of its own", len(cli.chat.completions.child_calls) == 3,
      len(cli.chat.completions.child_calls))
check("*** the child's write did NOT happen ***",
      probe.read_text(encoding="utf-8") == "original", probe.read_text(encoding="utf-8"))
check("the hire returned at once with an id, not the report",
      "ag" in hire_res and "BACKGROUND" in hire_res and "THE-ANSWER is in" not in hire_res,
      hire_res[:200])
check("the child still produced a report", "THE-ANSWER is in notes.md" in deleg_res,
      deleg_res[:200])
check("the report reached the parent as the check_agents result", bool(deleg_res))
check("the parent's turn completed cleanly",
      roles == ["user", "assistant", "tool", "assistant", "tool", "assistant"]
      and bool(asst[0].get("tool_calls")), roles)

# Batch 2: the child CAN write now - but only inside its own workspace. The claim is no
# longer "it is refused"; it is "the write landed in the copy and the real tree is intact".
child_msgs = cli.chat.completions.child_calls[2]["messages"]
tool_out = [str(m.get("content") or "") for m in child_msgs if m.get("role") == "tool"]
check("the child's write was NOT refused as an unavailable tool",
      not any("NOT available to a subagent" in t for t in tool_out), tool_out[:3])
check("the child's own read DID run (reads still work)",
      "THE-ANSWER lives here" in json.dumps(child_msgs), json.dumps(child_msgs)[-300:])
check("the child's system message is the brief, not the parent's prompt",
      "coding subagent" in json.dumps(child_msgs[0]).lower(), str(child_msgs[0])[:120])
check("the child was offered the read set PLUS the write set (it has a workspace)",
      sorted(t["function"]["name"] for t in cli.chat.completions.child_calls[0]["tools"])
      == sorted(app.AGENT_ALLOWED_TOOLS | app.AGENT_WRITE_TOOLS | app.AGENT_TEAM_TOOLS),
      sorted(t["function"]["name"] for t in cli.chat.completions.child_calls[0]["tools"])[:6])
check("the write tools really are in that array",
      app.AGENT_WRITE_TOOLS
      <= {t["function"]["name"] for t in cli.chat.completions.child_calls[0]["tools"]})
check("delegate_task is absent from what the child was offered",
      "delegate_task" not in json.dumps(cli.chat.completions.child_calls[0]["tools"]))
check("the child's request is NOT streaming (it must not touch the transcript path)",
      cli.chat.completions.child_calls[0].get("stream") is False,
      cli.chat.completions.child_calls[0].get("stream"))
check("the parent's request IS streaming (so the fake really branched, not vacuous)",
      cli.chat.completions.parent_calls[0].get("stream") is True)
# Agent-team Batch A: max_tokens is DERIVED from the endpoint's window now, not a flat 2000
# (which starved reasoning models into empty replies). Still bounded, still not the parent's 0.
_mt = cli.chat.completions.child_calls[0].get("max_tokens")
check("the child carries a bounded max_tokens (not the parent's uncapped 0)",
      isinstance(_mt, int) and 0 < _mt <= app.AGENT_OUTPUT_CEILING, _mt)
check("and it is no longer the starving flat 2000",
      isinstance(_mt, int) and _mt > 2000, _mt)

# ══ 6. nesting ══════════════════════════════════════════════════════════════
print("\n=== 6. one level, always ===")
CHILD_NEST = [
    lambda k: resp("", [types.SimpleNamespace(id="n1", function=types.SimpleNamespace(
        name="delegate_task", arguments=json.dumps({"task": "do it yourself"})))]),
    lambda k: resp("reported after being refused"),
]
cli2, chat2 = drive({"title": "nest"},
                    [lambda k: [chunk(tool_calls=tcd(0, "p1", "delegate_task", DELEGATE)),
                                chunk()],
                     lambda k: [chunk(tool_calls=tcd(0, "p2", "check_agents", CHECK)),
                                chunk()],
                     lambda k: [chunk(content="done"), chunk()]],
                    CHILD_NEST)
wait_msgs(chat2, 6)
check("a child calling delegate_task did not recurse",
      len(cli2.chat.completions.child_calls) == 2, len(cli2.chat.completions.child_calls))
nest_msgs = cli2.chat.completions.child_calls[1]["messages"]
check("and got a refusal for it",
      any("NOT available" in str(m.get("content") or "") for m in nest_msgs
          if m.get("role") == "tool"), str(nest_msgs)[-200:])
check("the child still reported", "reported after being refused" in
      json.dumps([m for m in chat2["messages"] if m.get("role") == "tool"]))

# ══ 7. context isolation ════════════════════════════════════════════════════
print("\n=== 7. the parent's context stays clean ===")
check("*** the parent's transcript gained ONLY the hire, the check and their results ***",
      len(real_msgs(chat)) == 6, [m.get("role") for m in chat["messages"]])
parent_blob = json.dumps(chat["messages"])
check("the child's file contents are NOT in the parent's transcript",
      "THE-ANSWER lives here" not in parent_blob, parent_blob[-200:])
check("the child's refusal text is NOT in the parent's transcript",
      "NOT available to a subagent" not in parent_blob)
check("the child's tool_call ids never appear in the parent's record",
      "a1" not in json.dumps([m.get("tool_calls") for m in chat["messages"]]))
check("but the report IS in the parent's record (that is the whole trade)",
      "THE-ANSWER is in notes.md" in parent_blob)

# ══ 8. the handler directly ═════════════════════════════════════════════════
print("\n=== 8. the handler ===")
cid = new_chat("direct")
w.current_chat_id = cid
w._run_chat_id = cid
w._get_client = lambda: FakeClient([], [lambda k: resp("REPORT-TEXT")])
w._delegate_calls_this_turn = 0
r = D(task="  ")
check("an empty task is refused", "ERROR" in r and "task" in r, r)
w._get_client = lambda: FakeClient([], [lambda k: resp("REPORT-TEXT")])
r = D(task="do the thing")
check("a plain task returns the report verbatim", r == "REPORT-TEXT", r[:120])
check("and nothing else is appended to it", "\n" not in r, repr(r)[:80])
w._get_client = lambda: FakeClient([], [lambda k: resp("  \n\n  ")])
w._delegate_calls_this_turn = 0
r = D(task="do the thing")
check("an empty report is an ERROR, not an empty string the model must interpret",
      "ERROR" in r, r)
w._get_client = lambda: FakeClient([], [lambda k: resp("x" * 40000)])
w._delegate_calls_this_turn = 0
r = D(task="do the thing")
check("a huge report is capped", len(r) <= app.AGENT_MAX_REPORT_CHARS + 40, len(r))
check("and says it was truncated", "truncated" in r, r[-80:])
w._get_client = lambda: None
w._delegate_calls_this_turn = 0
r = D(task="do the thing")
check("no client is an ERROR with a reason", "ERROR" in r and "client" in r.lower(), r)
# the per-turn cap
cid = new_chat("cap")
w.current_chat_id = cid
w._run_chat_id = cid
w._delegate_calls_this_turn = 0
w._get_client = lambda: FakeClient([], [lambda k: resp("R")])
outs = [D(task="t%d" % i) for i in range(app.AGENT_MAX_CALLS_PER_TURN + 2)]
check("the first N delegations succeeded",
      all(o == "R" for o in outs[:app.AGENT_MAX_CALLS_PER_TURN]), outs[:3])
check("and the next is refused", "ERROR" in outs[app.AGENT_MAX_CALLS_PER_TURN],
      outs[app.AGENT_MAX_CALLS_PER_TURN][:120])
check("the refusal explains it is a per-turn budget", "turn" in outs[-1].lower(), outs[-1][:120])
w._delegate_calls_this_turn = 0
check("the counter is resettable (a cap that never resets is a dead feature)",
      D(task="t") == "R")
# no running chat
w._run_chat_id = "nope"
w._delegate_calls_this_turn = 0
check("with no running chat it errors", "ERROR" in D(task="t"))
w._run_chat_id = cid
w._delegate_calls_this_turn = 0

# ══ 8b. the temperature the child is ACTUALLY SENT ════════════════════════════
print("\n=== 8b. the child's temperature ===")
# Every other check in this suite inspects the child's request by grepping getsource(), which is
# exactly how this one shipped: `or 0.7` is invisible to a source grep. chat_temperature() always
# returns a float and TEMP_VALUES starts at "0.0", so a falsy-zero fallback overrode the one
# setting a user picks when they want a deterministic child - silently, and in the same direction
# as the bug the fix was written to close. Only a live call with the kwargs recorded can see it.
for field, want in (("0.0", 0.0), ("", float(app.TEMP_DEFAULT)), ("1.9", 1.9), ("0.1", 0.1)):
    cid = new_chat("temp-%s" % (field or "default"), temperature=field)
    w.current_chat_id = cid
    w._run_chat_id = cid
    w._delegate_calls_this_turn = 0
    # the main-thread capture _chat_worker() does before starting the thread; drive() calls
    # _chat_worker_inner directly and so bypasses it, hence setting it here explicitly.
    w._run_temperature = app.chat_temperature(w.chats["chats"][cid])
    cli = FakeClient([], [lambda k: resp("R")])
    w._get_client = lambda cli=cli: cli
    D(task="t")
    got = cli.chat.completions.child_calls[0].get("temperature")
    check("a chat set to %-5r sends %-5r to the child" % (field, want), got == want,
          "sent %r" % (got,))
    check("  and it is a number, not a string", isinstance(got, float), type(got).__name__)

# 0.0 is the case that broke; prove the test would have caught it, not just that it passes now.
cid = new_chat("zero", temperature="0.0")
w.current_chat_id = cid
w._run_chat_id = cid
w._delegate_calls_this_turn = 0
w._run_temperature = app.chat_temperature(w.chats["chats"][cid])
check("chat_temperature('0.0') really is falsy (this is why `or` was wrong)",
      w._run_temperature == 0.0 and bool(w._run_temperature) is False, w._run_temperature)

# ══ 9. the run log and the panel data ═══════════════════════════════════════
print("\n=== 9. the run log ===")
cid = new_chat("log")
w.current_chat_id = cid
w._run_chat_id = cid
w._get_client = lambda: FakeClient([], CHILD)
w._delegate_calls_this_turn = 0
D(task="Find the answer in notes.md and report the line.")
chat = w.chats["chats"][cid]
log = chat.get("agents")
check("a run row was written", isinstance(log, list) and len(log) == 1, log)
row = (log or [{}])[0]
for k in ("id", "task", "state", "steps", "calls", "chars", "dur", "ts", "report"):
    check("the row carries %r" % k, k in row, sorted(row))
check("state is ok on success", row.get("state") == "ok", row.get("state"))
check("steps counted the child's own loop", row.get("steps") == 2, row.get("steps"))
check("calls counted the child's tool calls", row.get("calls") == 2, row.get("calls"))
check("the task is stored for the card heading",
      "Find the answer" in row.get("task", ""), row.get("task", "")[:60])
check("the report body is stored", "THE-ANSWER" in row.get("report", ""),
      row.get("report", "")[:60])
rows = w._panel_agents(chat)
check("_panel_agents returns one row", len(rows) == 1, rows)
check("*** the preview is NOT empty (the sanitised view would have made it blank) ***",
      bool(rows[0]["preview"]) and "THE-ANSWER" in rows[0]["preview"], rows[0])
check("the preview is one line (the card must not grow a paragraph)",
      "\n" not in rows[0]["preview"], repr(rows[0]["preview"])[:120])
# Since agent-team Batch D a finished agent stays on the roster (idle) and its card is built from
# the live job, so the check above never reached the STORED-row path. That path is what a card
# uses after an app restart or a retire - take the agent off the roster and ask again.
_reg = getattr(w, "_agent_jobs", None) or {}
_held = dict(_reg)
_reg.clear()
try:
    rows_off = w._panel_agents(chat)
finally:
    _reg.update(_held)
check("*** off the roster (after a restart) the preview is built from the stored row, not blank ***",
      len(rows_off) == 1 and "THE-ANSWER" in (rows_off[0].get("preview") or ""),
      rows_off[:1])
check("the row carries the counts for the card",
      rows[0]["steps"] == 2 and rows[0]["calls"] == 2, rows[0])
check("the row does NOT carry the report body (chrome is pushed at 20 Hz)",
      "report" not in rows[0], sorted(rows[0]))
c = w._chrome_state()
check("chrome carries panel_agents", "panel_agents" in c, sorted(c)[:40])
check("chrome is JSON-serialisable with the rows in it", json.dumps(c) is not None)
# The preview IS derived from the report body, so for a short report the two are identical and
# "the body must not appear in chrome" is simply the wrong claim - the first version of this check
# went red on correct code. What must hold is that chrome carries a BOUNDED preview and never the
# whole body, so a long report is what proves it.
long_body = "HEAD-OF-REPORT " + ("x" * (w.SHELL_PREVIEW_CHARS * 3)) + " TAIL-OF-REPORT"
LONG = [lambda k, b=long_body: resp(b)]
cid_long = new_chat("long")
w.current_chat_id = cid_long
w._run_chat_id = cid_long
w._delegate_calls_this_turn = 0
w._get_client = lambda: FakeClient([], LONG)
D(task="produce a long report")
c_long = w._chrome_state()
long_rows = [x for x in c_long["panel_agents"] if x["task"].startswith("produce a long")]
check("a long run still yields exactly one row", len(long_rows) == 1, len(long_rows))
check("*** chrome carries a BOUNDED preview, not the whole body ***",
      len(long_rows[0]["preview"]) <= w.SHELL_PREVIEW_CHARS + 2,
      len(long_rows[0]["preview"]))
check("the tail of a long report never reaches chrome",
      "TAIL-OF-REPORT" not in json.dumps(c_long), "the body was shipped whole")
check("while the head does, so the card is useful unopened",
      "HEAD-OF-REPORT" in long_rows[0]["preview"], long_rows[0]["preview"][:60])
check("and the full body is still fetchable for that run",
      "TAIL-OF-REPORT" in w._panel_agent_report(
          cid_long, long_rows[0]["id"]).get("report", ""), "fetch lost the tail")
rep = w._panel_agent_report(cid, rows[0]["id"])
check("the full report is fetchable on click", rep.get("ok") is True, rep)
check("and it is the whole body", "line 1" in rep.get("report", ""), rep.get("report", "")[:80])
check("the fetch carries the task too", "Find the answer" in rep.get("task", ""), rep.get("task"))
missing = w._panel_agent_report(cid, "no-such-run")
check("an unknown run id says so instead of crashing",
      missing.get("ok") is False and "no longer" in missing.get("note", ""), missing)
check("with no chat at all it says so",
      w._panel_agent_report("", "x").get("ok") is False)
# the row cap
cid = new_chat("cap-rows")
w.current_chat_id = cid
w._run_chat_id = cid
w._delegate_calls_this_turn = 0
for i in range(app.AGENT_RUNS_KEEP + 5):
    w._get_client = lambda i=i: FakeClient([], [lambda k, i=i: resp("R%d" % i)])
    # Reset per call: the per-turn cap would otherwise refuse everything after the third
    # and the row-cap check would silently measure three rows instead of the cap.
    w._delegate_calls_this_turn = 0
    D(task="task %d" % i)
log = w.chats["chats"][cid]["agents"]
check("the log is capped", len(log) == app.AGENT_RUNS_KEEP, len(log))
check("and keeps the NEWEST", log[0]["task"].startswith("task %d" % (app.AGENT_RUNS_KEEP + 4)),
      log[0]["task"][:30])
check("_panel_agents is newest-first too", w._panel_agents(
    w.chats["chats"][cid])[0]["id"] == log[0]["id"])
# malformed
check("agents_of drops junk rather than crashing",
      app.todos_of({"todos": []}) == [] and app.agents_of({"agents": "nope"}) == []
      and app.agents_of({"agents": [{}, {"id": "x", "task": "t"}]})[0]["id"] == "x")
check("and tolerates a missing chat", app.agents_of(None) == [])
# persistence
app.save_chats(w.chats)
back = app.load_chats()
brow = (back["chats"][cid].get("agents") or [None])[0]
check("the run log survives a save/load round trip", brow is not None, back["chats"][cid].keys())
check("with its report body", bool((brow or {}).get("report")), (brow or {}).get("report"))
check("the agents key is NOT in APP_LOCAL_MSG_KEYS (it is chat state, not a message key)",
      "agents" not in app.APP_LOCAL_MSG_KEYS)

# ══ 10. stop / timeout / error ══════════════════════════════════════════════
print("\n=== 10. the unhappy paths ===")
cid = new_chat("stop")
w.current_chat_id = cid
w._run_chat_id = cid
w._delegate_calls_this_turn = 0
w._get_client = lambda: FakeClient([], [lambda k: resp("x", [types.SimpleNamespace(
    id="s1", function=types.SimpleNamespace(name="read_local_file",
                                            arguments='{"path":"x"}'))])])
# Agent-team Batch B, D1 (owner decision): Stop ends the LEAD's turn and leaves the team
# working - the opposite of the Batch 8 claim this section used to pin. Stopping one agent is
# stop_agent's job, and that is what must end it, with a report that says so.
w._get_client = lambda: FakeClient([], [lambda k: resp("x", [types.SimpleNamespace(
    id="s%d" % n, function=types.SimpleNamespace(name="read_local_file",
                                                 arguments='{"path":"x"}'))])
    for n in range(app.AGENT_MAX_STEPS)])
_ack = w._tool_delegate_task(task="t")
_jid = _re.findall(r"^- (ag\d+) ", _ack, _re.M)[0]
w._stop_event.set()
time.sleep(0.3)
check("the lead's Stop does NOT end a background agent",
      w._agent_reg()[_jid].state == "running", w._agent_reg()[_jid].state)
w._stop_event.clear()
w._tool_stop_agent(id=_jid)
wait_jobs([_jid])
r = w._agent_reg()[_jid].report_text
check("stop_agent does end it, as an ERROR the lead can act on", "ERROR" in r, r[:120])
check("and says it was stopped", "cancel" in r.lower() or "stop" in r.lower(), r[:120])


class BoomClient:
    def __init__(self):
        self.chat = types.SimpleNamespace(completions=self)

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        raise RuntimeError("engine exploded")


w._get_client = lambda: BoomClient()
w._delegate_calls_this_turn = 0
r = D(task="t")
check("an engine error comes back as a refusal, not an exception", "ERROR" in r, r[:160])
check("and quotes the server's own words", "exploded" in r, r[:160])


class StepsClient:
    """Never stops asking for tools - the child must run out of steps, not hang."""

    def __init__(self):
        self.chat = types.SimpleNamespace(completions=self)
        self.n = 0

    def with_options(self, **kw):
        return self

    def create(self, **kw):
        self.n += 1
        return resp("", [types.SimpleNamespace(
            id="x%d" % self.n, function=types.SimpleNamespace(
                name="read_local_file", arguments=json.dumps({"path": str(WS / "notes.md")})))])


sc = StepsClient()
w._get_client = lambda: sc
w._delegate_calls_this_turn = 0
r = D(task="t")
check("a child that never concludes is cut off at its step budget",
      "ERROR" in r and "step" in r.lower(), r[:160])
check("the cutoff is the configured budget", sc.n == app.AGENT_MAX_STEPS, sc.n)
check("and the refusal says what to do about it",
      "report" in r.lower() or "read-only" in r.lower(), r[:160])

# ══ 11. wiring ══════════════════════════════════════════════════════════════
print("\n=== 11. wiring ===")
import inspect
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
check("the per-turn budget is reset in the worker, not in send_message",
      "_delegate_calls_this_turn = 0" in inspect.getsource(app.DeskpilotApp._chat_worker_inner),
      "a cap reset in one path leaks into the others")
# Batch 2 split the child loop into _run_subagent_loop (so the workspace attribute is
# always cleared in a finally). These guards must follow the LOOP, or they would silently
# stop guarding anything: scanning a method that no longer contains the loop always passes.
_loop_src = inspect.getsource(app.DeskpilotApp._run_subagent_loop)
check("the child's wall is inside the child loop",
      "agent_tool_allowed" in _loop_src)
check("the child loop is bounded by a step cap",
      "AGENT_MAX_STEPS" in _loop_src)
check("and by a deadline", "AGENT_TIMEOUT_S" in _loop_src)
check("the child never renders a transcript accordion (that is the context cost)",
      "_ui_tool_call_accordion" not in _loop_src
      and "_ui_tool_output_accordion" not in _loop_src)
check("it does report progress in the status line",
      "_set_status" in _loop_src
      or "_set_status" in inspect.getsource(app.DeskpilotApp._tool_delegate_task))
# Batch B: the row is written when the agent FINISHES, which is no longer inside the tool call.
check("the run-log write goes through the main-thread mutation helper (invariant #4)",
      "self._agent_row_put(" in inspect.getsource(app.DeskpilotApp._agent_finish) and
      "_chat_mutate" in inspect.getsource(app.DeskpilotApp._agent_row_put))
check("_probe_tool_calls tolerates a junk response",
      app._probe_tool_calls(None) == [] and app._probe_tool_calls(types.SimpleNamespace()) == [])
check("the bridge exposes the report fetch", callable(getattr(api, "panel_agent_report", None)))
out = api.panel_agent_report("no-such-run")
check("and returns a dict even for junk", isinstance(out, dict) and out.get("ok") is False, out)
check("PANEL_TABS still has agents", "agents" in web_main.PANEL_TABS, web_main.PANEL_TABS)

# ══ 12. A5 is deferred, on purpose ══════════════════════════════════════════
print("\n=== 12. A5 stays deferred ===")
# Parallel read-only dispatch was measured and deferred (see the module docstring and the SOW).
# These checks exist so a future half-implementation cannot land quietly: the moment someone
# adds a pool, the serial-dispatch facts below stop being true and these go red, which is the
# point - they are a tripwire on a decision, not a test of behaviour.
check("there is no thread pool in the tool path",
      "ThreadPoolExecutor" not in src and "concurrent.futures" not in src,
      [l.strip()[:80] for l in src.split("\n") if "ThreadPool" in l or "concurrent.futures" in l][:3])
# The claim is "no CONCURRENT path", not "one call site in the file" - the child loop calls
# it too, from the same thread, which is sequential by construction.
check("the parent loop still dispatches serially, one call site",
      inspect.getsource(app.DeskpilotApp._chat_worker_inner).count("self._execute_tool(") == 1,
      inspect.getsource(app.DeskpilotApp._chat_worker_inner).count("self._execute_tool("))
check("and the child loop likewise (a pool in either would be the A5 decision, revisited)",
      _loop_src.count("self._execute_tool(") == 1,
      _loop_src.count("self._execute_tool("))
check("and it still writes project attribution from the calling thread",
      "_note_project_activity" in inspect.getsource(app.DeskpilotApp._execute_tool),
      "if this ever becomes thread-safe, A5 becomes possible - re-measure then")

os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA

# ══ 13. the page ════════════════════════════════════════════════════════════
print("\n=== 13. browser ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the Agents tab's rendering is UNVERIFIED. ***")
else:
    ROWS = [{"id": "r1", "task": "Find every config parser", "state": "ok", "steps": 3,
             "calls": 5, "chars": 812, "dur": 12.4, "ts": 1,
             "preview": "Three parsers: a.py, b.py, c.py."},
            {"id": "r2", "task": "Check the legacy path", "state": "error", "steps": 1,
             "calls": 0, "chars": 0, "dur": 0.2, "ts": 2, "preview": ""}]

    def doc(chrome=None):
        c = {"chats": [{"id": "a1", "title": "T", "msgs": 4, "project": "", "running": False,
                        "selected": True}],
             "current": "a1", "busy": False, "project": None, "model": "m", "server": "s",
             "version": "test", "ctx_pct": 12, "ctx_used": 1200, "ctx_window": 10000,
             "ctx_text": "1.2k / 10k", "msgs": 4, "status": "", "speed": "", "tps": "",
             "ttft": "", "thinking": "Default", "temperature": "0.7", "studio": "off",
             "prompt_on": True, "tools": [], "tools_off": False, "attachments": [], "mcp": [],
             "search_hits": [], "search_note": "", "search_q": "", "ui_font_size": 13,
             "chat_font_size": 13, "sidebar_collapsed": False, "panel_open": True,
             "panel_tab": "agents", "panel_width": 420, "panel_revertable": 0,
             "panel_files": [], "panel_shell": [], "panel_agents": [dict(r) for r in ROWS],
             "ctx_segments": {"total": 100, "tools": 40, "mcp": 0, "messages": 60},
             "plan": False, "todos": [], "plan_chars": 0, "plan_title": ""}
        c.update(chrome or {})
        return B.shell_doc(chrome=c)

    r = B.run_html(doc(), r"""
      return (async () => {
      const out = {};
      const $ = (i) => document.getElementById(i);
      window.__dpResponses = window.__dpResponses || {};
      window.__dpResponses.panel_agent_report = {ok: true, task: "Find every config parser",
        state: "ok", report: "FULL-REPORT-BODY line 42", note: ""};

      const tab = document.querySelector('#panelTabs .p-tab[data-tab="agents"]');
      out.tabExists = !!tab;
      out.tabIsLive = !!tab && !tab.classList.contains("soon");
      out.tabTitleExplains = !!tab && /subagent|research|report/i.test(tab.title);
      out.badgeShown = !$("cAgents").classList.contains("hidden");
      out.badgeCount = $("cAgents").textContent;

      openPanelTab("agents");
      const body = $("panelBody");
      out.notPlaceholder = !/scheduled for|not part of this programme/.test(body.textContent);
      out.cards = body.querySelectorAll(".acard").length;
      out.tasks = [...body.querySelectorAll(".atask")].map(e => e.textContent);
      out.badCard = body.querySelectorAll(".acard.bad").length;
      out.closedDetails = body.querySelectorAll(".asub").length;
      out.summary = !!body.querySelector(".ssum");
      out.emptyLeaked = /No files written|No commands yet/.test(body.textContent);

      /* Click a card: it must fetch and show the report, not a diff and not nothing. */
      const before = window.__calls.filter(c => c[0] === "panel_agent_report").length;
      body.querySelector('.acard[data-run="r1"]').click();
      out.fetchCalled = window.__calls.filter(c => c[0] === "panel_agent_report").length > before;
      /* The stub records [method, argsArray], so the argument is [1][0], not [1]. */
      out.fetchArgs = ((window.__calls.filter(c => c[0] === "panel_agent_report").pop() || [])[1] || [])[0];
      out.loadingShown = /Loading report/.test($("panelBody").textContent);
      await new Promise(rz => setTimeout(rz, 120));
      const b2 = $("panelBody");
      out.reportShown = /FULL-REPORT-BODY/.test(b2.textContent);
      out.reportIsPre = (() => { const d = b2.querySelector(".arep");
                                 return d && getComputedStyle(d).whiteSpace === "pre-wrap"; })();
      out.cardSelected = !!b2.querySelector(".acard.sel");
      out.subs = [...b2.querySelectorAll(".asub")].map(e => e.textContent);
      out.copyButton = !!b2.querySelector(".scopy");
      out.noDiffOpened = !window.__calls.some(c => c[0] === "panel_diff");
      out.reportPreEscaped = (b2.querySelector(".arep") || {}).textContent === "FULL-REPORT-BODY line 42";

      /* Copy must work on an agent report, not only on a Shell terminal block. */
      const c0 = window.__calls.filter(c => c[0] === "copy_text").length;
      b2.querySelector(".scopy").click();
      out.copyWorks = window.__calls.filter(c => c[0] === "copy_text").length > c0;
      out.copyPayload = ((window.__calls.filter(c => c[0] === "copy_text").pop() || [])[1] || [])[0];

      /* XSS: task, preview and report are all model-authored text. */
      window.__dpResponses.panel_agent_report = {ok: true, task: "x", state: "ok",
        report: '<img src=x onerror="window.__x1=1"><script>window.__x2=1<\/script>', note: ""};
      S.panel_agents = [{id: "evil", task: '<img src=t onerror="window.__x3=1">',
                         state: "running", steps: 1, calls: 1, chars: 4, dur: 1, ts: 3,
                         preview: '<img src=p onerror="window.__x4=1">'}];
      panelAgentSel = null; panelAgentOut = null; panelSig = ""; renderPanel();
      const b3 = $("panelBody");
      out.noImgInCard = b3.querySelectorAll(".acard img").length === 0;
      out.taskVisibleAsText = (b3.querySelector(".atask") || {}).textContent
                              === '<img src=t onerror="window.__x3=1">';
      out.previewVisibleAsText = ((b3.querySelector(".adoing") || {}).textContent || "")
                                 .indexOf("Now: <img") === 0;
      S.panel_agents[0].state = "ok"; panelSig = ""; renderPanel();
      $("panelBody").querySelector('.acard[data-run="evil"]').click();
      await new Promise(rz => setTimeout(rz, 120));
      const b4 = $("panelBody");
      out.noScriptInReport = b4.querySelectorAll(".arep script").length === 0;
      out.noImgInReport = b4.querySelectorAll(".arep img").length === 0;
      out.reportTextRaw = (b4.querySelector(".arep") || {}).textContent.indexOf("<img") >= 0;
      out.xssDidNotRun = !window.__x1 && !window.__x2 && !window.__x3 && !window.__x4;

      /* Empty state, and switching away must not leave a report on screen. */
      S.panel_agents = []; panelAgentSel = null; panelSig = ""; renderPanel();
      out.emptyExplains = /No subagents have run/.test($("panelBody").textContent);
      S.panel_agents = [{id: "r1", task: "t", state: "ok", steps: 1, calls: 1, chars: 2,
                         dur: 1, ts: 1, preview: "PREV-XYZ"}];
      panelAgentSel = null; panelSig = ""; renderPanel();
      openPanelTab("files");
      out.switchedAwayCleanly = !/PREV-XYZ|FULL-REPORT-BODY/.test($("panelBody").textContent);
      return out;
      })();
    """)
    for k, want, why in [
        ("tabExists", True, "the Agents tab exists"),
        ("tabIsLive", True, "and is no longer a placeholder"),
        ("tabTitleExplains", True, "its tooltip says what it holds"),
        ("badgeShown", False, "finished runs light no badge (v1.2.149)"),
        ("notPlaceholder", True, "the pane renders runs, not a schedule"),
        ("cards", 2, "one card per run"),
        ("summary", True, "a header says how many ran and why that matters"),
        ("emptyLeaked", False, "the Agents pane must not show another tab's empty state"),
        ("fetchCalled", True, "clicking a card fetches its report"),
        ("fetchArgs", "r1", "for the run that was clicked"),
        ("loadingShown", True, "and shows a loading state, not a blank card"),
        ("reportShown", True, "the report renders once it arrives"),
        ("reportIsPre", True, "as escaped pre-wrap, not markdown"),
        ("cardSelected", True, "the open card is marked"),
        ("copyButton", True, "and offers copy"),
        ("copyWorks", True, "copy works on an agent report, not only on a Shell block"),
        ("copyPayload", "FULL-REPORT-BODY line 42", "copying the report body"),
        ("noDiffOpened", True, "an Agents card must not fall through to the diff path"),
        ("noImgInCard", True, "a model-written task is not a live node"),
        ("taskVisibleAsText", True, "it is shown as text instead"),
        ("previewVisibleAsText", True, "and so is the preview"),
        ("noScriptInReport", True, "nor is a script inside the report"),
        ("noImgInReport", True, "nor an img"),
        ("reportTextRaw", True, "the report markup is visible as text"),
        ("xssDidNotRun", True, "and nothing executed"),
        ("emptyExplains", True, "no runs explains itself"),
        ("switchedAwayCleanly", True, "switching tabs does not leave a report on screen"),
    ]:
        check(k, r.get(k) == want, "got %r  (%s)" % (r.get(k), why))
    check("the task is the card heading", (r.get("tasks") or [None])[0] == "Find every config parser",
          r.get("tasks"))
    check("the opened card carries steps, calls, size and duration",
          "3 steps" in (r.get("subs") or [""])[0] and "5 tool calls" in (r.get("subs") or [""])[0]
          and "12.4s" in (r.get("subs") or [""])[0], (r.get("subs") or [""])[0])
    check("a failed run is marked, not hidden", (r.get("badCard") or 0) == 1, r.get("badCard"))
    check("a closed card leaves the details out (v1.2.148)", r.get("closedDetails") == 0,
          r.get("closedDetails"))
    errs = r.get("__dpErrors") or []
    check("no page errors", not errs, errs[:4])
    check("no browser step threw", not r.get("__stepErrors"), r.get("__stepErrors"))

print("\nSUBAGENTS (B8) OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
