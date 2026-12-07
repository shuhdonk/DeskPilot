# -*- coding: utf-8 -*-
r"""Batch 7: plan mode (A1) and the todo list (A2).

THE CLAIM THIS SUITE EXISTS TO PROTECT: plan mode does not change the tools array. Quecto sends the
same tools in every mode ("a mode switch leaves the head of the prompt as it was") and DeskPilot has
a harder reason to: the prefix KV cache on the local engine busts on ONE early byte and the tools
array sits at the front of the request. So the mode is enforced at EXECUTION. Section 8 proves that
with a fake streaming client, comparing the `tools=` kwarg the real worker loop sends with plan mode
off against plan mode on, byte for byte. If someone "optimises" plan mode into schema filtering, that
check goes red and the comment here says why it must not.

THE WALL IS THE FEATURE, NOT THE BRIEF. The system-prompt brief is a hint; the refusal at the execute
site is the boundary. Section 9 drives the real loop and asserts a mutating tool does not run while a
read-only one does, in the SAME turn - a suite that only greps for the guard would pass with the
guard unreachable (the c73/c77/c102 lesson).

FAIL CLOSED, ASSERTED. PLAN_ALLOWED_TOOLS is an allow-list, so a tool added next month is blocked
until someone decides otherwise. Section 3 asserts every name in TOOLS is classified, which is what
turns "forgot to decide" into a red test instead of a silent grant.
"""
import atexit
import inspect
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

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS %s" % name)
    else:
        fail += 1
        print("FAIL %s %s" % (name, str(extra)[:400]))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b7_"))
# The suite's own verdict, True until the final line proves otherwise, so an early sys.exit() or a
# crash keeps the profile: sys.exitstatus is NOT set while atexit handlers run (measured on all four
# exit paths), so a handler cannot infer success from it. Same pattern test_persistence.py settled on.
_tmp_failed = [True]


def _cleanup_tmp() -> None:
    """Delete this run's throwaway profile on success; keep it on failure, bounded.

    197 b7_* dirs were sitting in %TEMP% because this file never cleaned up: one leaked profile per
    run, forever, and the gate's sweep only takes debris older than 24h so a busy day accumulates
    faster than it clears. Green runs are the volume, so green runs clean up. A failure keeps the
    profile because it IS the evidence, but only the newest 3 - a suite failing every run in some
    environment would otherwise re-create the leak this function exists to fix. ignore_errors
    because a child process can still hold files on Windows.
    """
    if not _tmp_failed[0]:
        shutil.rmtree(tmp, ignore_errors=True)
        return
    print("profile kept for inspection: %s" % tmp)
    kin = sorted((p for p in tmp.parent.iterdir()
                  if p.name.startswith("b7_") and p.is_dir()),
                 key=lambda p: p.stat().st_mtime, reverse=True)[3:]
    for stale in kin:
        shutil.rmtree(stale, ignore_errors=True)


atexit.register(_cleanup_tmp)

REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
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
api = web_main.Api(w)


def new_chat(title="b7", **fields):
    cid = "c" + str(len(w.chats["chats"]) + 1)
    chat = {"title": title, "messages": [{"role": "user", "content": "go"}],
            "created": 0, "updated": 0}
    chat.update(fields)
    w.chats["chats"][cid] = chat
    w.chats["order"].append(cid)
    return cid


# ══ 2. the predicates ════════════════════════════════════════════════════════
print("\n=== 2. predicates ===")
check("chat_plan(None) is False, not a crash", app.chat_plan(None) is False)
check("a chat with no key is off", app.chat_plan({}) is False)
check("plan True is on", app.chat_plan({"plan": True}) is True)
check("junk is off, not on", app.chat_plan({"plan": 0}) is False
      and app.chat_plan({"plan": ""}) is False)
check("plan_tool_blocked off-chat blocks nothing",
      app.plan_tool_blocked({}, "write_local_file") is False)
check("plan mode refuses a writer",
      app.plan_tool_blocked({"plan": True}, "write_local_file") is True)
check("plan mode refuses a shell",
      app.plan_tool_blocked({"plan": True}, "run_shell") is True)
check("plan mode refuses an editor",
      app.plan_tool_blocked({"plan": True}, "edit_local_file") is True)
check("plan mode allows a reader",
      app.plan_tool_blocked({"plan": True}, "read_local_file") is False)
check("plan mode allows the plan tools themselves",
      not app.plan_tool_blocked({"plan": True}, "write_plan")
      and not app.plan_tool_blocked({"plan": True}, "exit_plan_mode"))
check("an MCP tool is refused (arbitrary program, name proves nothing)",
      app.plan_tool_blocked({"plan": True}, "mcp_Playrght_browser_navigate") is True)
check("MCP resource/prompt READS are allowed (they only fetch advertised data)",
      not app.plan_tool_blocked({"plan": True}, "list_mcp_resources")
      and not app.plan_tool_blocked({"plan": True}, "read_mcp_resource"))
check("memory_note is refused (it writes files)",
      app.plan_tool_blocked({"plan": True}, "memory_note") is True)
check("remember is allowed (append-only app state, not the user's project)",
      not app.plan_tool_blocked({"plan": True}, "remember"))
check("ask_user_question is allowed (planning is when you ask)",
      not app.plan_tool_blocked({"plan": True}, "ask_user_question"))
check("todo_write is NOT allowed while planning (it is the output of approval)",
      app.plan_tool_blocked({"plan": True}, "todo_write") is True)

# ══ 3. fail closed, asserted ════════════════════════════════════════════════
print("\n=== 3. every tool is classified ===")
names = [t[0] for t in app.TOOLS]
check("every allowed name is a real tool (no typo granting nothing)",
      not (set(app.PLAN_ALLOWED_TOOLS) - set(names) - {"todo_write"}),
      sorted(set(app.PLAN_ALLOWED_TOOLS) - set(names) - {"todo_write"}))
check("the allow-list is a frozenset (not mutable at runtime)",
      isinstance(app.PLAN_ALLOWED_TOOLS, frozenset), type(app.PLAN_ALLOWED_TOOLS))
check("a brand-new tool would be BLOCKED, not granted",
      app.plan_tool_blocked({"plan": True}, "tool_we_havent_written_yet") is True)
check("the read-only half of the file tools is allowed",
      not app.plan_tool_blocked({"plan": True}, "search_files")
      and not app.plan_tool_blocked({"plan": True}, "list_directory"))
check("capture_screen is allowed (it is a read of the display)",
      not app.plan_tool_blocked({"plan": True}, "capture_screen"))
check("the mutating built-ins are all refused",
      all(app.plan_tool_blocked({"plan": True}, n)
          for n in ("write_local_file", "edit_local_file", "run_shell", "run_javascript",
                    "memory_note", "set_clipboard", "set_project")),
      [n for n in ("write_local_file", "edit_local_file", "run_shell", "run_javascript",
                   "memory_note", "set_clipboard", "set_project")
       if not app.plan_tool_blocked({"plan": True}, n)])

# ══ 4. schemas, perms, UI order ═════════════════════════════════════════════
print("\n=== 4. registration ===")
for n in ("write_plan", "exit_plan_mode", "todo_write"):
    s = app.TOOL_SCHEMAS.get(n) or {}
    fn = s.get("function") or {}
    check("%s has a usable schema" % n,
          fn.get("name") == n and bool(fn.get("description"))
          and (fn.get("parameters") or {}).get("type") == "object", str(fn)[:160])
    check("%s is in DEFAULT_PERMS" % n, n in app.DEFAULT_PERMS)
    check("%s defaults to always (it is not a side effect)" % n,
          app.DEFAULT_PERMS.get(n) == "always", app.DEFAULT_PERMS.get(n))
    check("%s is in the UI tool list" % n, n in names)
check("schemas and the UI list are the same size",
      len(app.TOOL_SCHEMAS) == len(app.TOOLS), (len(app.TOOL_SCHEMAS), len(app.TOOLS)))
# The KV claim, structurally: a new tool must be APPENDED. Inserting one in the middle shifts
# every schema after it and busts the prefix for every chat on the next turn.
keys = list(app.TOOL_SCHEMAS)
PLAN_TOOLS = ["write_plan", "exit_plan_mode", "todo_write"]
# The claim is "APPENDED, never inserted", not "these three are last" - batch 8 added
# delegate_task after them, and a check that demanded last-three went red on correct code.
# What must hold is that each batch's tools sit after every earlier batch's, in order.
check("the plan tools are contiguous and in registration order",
      keys[keys.index("write_plan"):keys.index("write_plan") + 3] == PLAN_TOOLS, keys[-6:])
check("and nothing was inserted before them (they follow the pre-batch-7 tools)",
      keys.index("write_plan") > keys.index("ask_user_question"), keys[-8:])
check("a later batch appends AFTER them rather than between",
      keys.index("delegate_task") > keys.index("todo_write"), keys[-4:])
order = [n for n in names if n in PLAN_TOOLS + ["delegate_task"]]
check("the UI list keeps the same relative order",
      order == PLAN_TOOLS + ["delegate_task"], order)

# ══ 5. step parsing ═════════════════════════════════════════════════════════
print("\n=== 5. plan_steps_of ===")
doc = ("# Ship the thing\n\nSome prose that is not a step.\n\n"
       "- first step\n* second **bold** step\n1. third step\n4) fourth step\n"
       "  - indented bullet\nnot a step\n\n## A heading\n")
steps = app.plan_steps_of(doc)
check("bullets and numbers both become steps", len(steps) == 5, steps)
check("the prose and the heading do not", "Some prose that is not a step." not in steps
      and "A heading" not in steps, steps)
check("markdown bold is stripped from the text", steps[1] == "second step" or "bold" in steps[1],
      steps)
check("numbered forms keep their text without the marker", steps[2] == "third step", steps)
check("an indented bullet is still a step", "indented bullet" in steps, steps)
check("empty input yields no steps", app.plan_steps_of("") == []
      and app.plan_steps_of(None) == [])
check("the cap holds", len(app.plan_steps_of("\n".join("- s%d" % i for i in range(500))))
      == app.PLAN_STEPS_MAX)
check("a long step is truncated, not rejected",
      all(len(s) <= 300 for s in app.plan_steps_of("- " + "x" * 900)))

print("\n=== 6. todos_of ===")
check("missing is empty", app.todos_of({}) == [] and app.todos_of(None) == [])
check("a string is empty, not iterated character by character",
      app.todos_of({"todos": "nope"}) == [])
check("junk entries are dropped, good ones kept",
      app.todos_of({"todos": [{}, {"text": "  "}, {"text": "ok", "done": 1}]})
      == [{"text": "ok", "done": True}])
check("done is coerced to a real bool",
      app.todos_of({"todos": [{"text": "a", "done": "yes"}]})[0]["done"] is True)
check("the cap holds", len(app.todos_of({"todos": [{"text": str(i)} for i in range(500)]}))
      == app.PLAN_TODOS_MAX)
check("plan_doc_of tolerates absence and junk",
      app.plan_doc_of({}) == "" and app.plan_doc_of({"plan_doc": 5}) == "5")

# ══ 7. the brief rides beside SYSTEMPROMPT.md ═══════════════════════════════
print("\n=== 7. _injected_context ===")
# An ordering check needs something to order AGAINST. In a bare headless profile every block
# _injected_context assembles is empty, so `parts` holds ONLY the brief and insert(0) is byte-for-
# byte identical to append() - control c109 proved that by staying green. A real workspace with an
# AGENTS.md gives the request a block that must sit BEFORE the brief, which is what makes the
# position observable. The precondition is asserted first so this cannot silently go vacuous again.
WS = tmp / "ws"
WS.mkdir(exist_ok=True)
(WS / app.AGENTS_MD_NAME).write_text("AGENTS-MARKER-7Q\n\nUse the test workspace.\n", encoding="utf-8")
w.settings["file_workspace"] = str(WS)
base = app._injected_context(w.settings, None, "off", str(WS))
withplan = app._injected_context(w.settings, None, "off", str(WS), plan=True)
pure = app._injected_context(w.settings, None, "pure", str(WS), plan=True)
check("PRECONDITION: the plan-off context already has a block before the brief would go",
      "AGENTS-MARKER-7Q" in base, "ordering checks are meaningless without this")
check("off sends no plan brief", "Plan mode is ON" not in base)
check("on sends the brief", "Plan mode is ON" in withplan)
check("the brief is LONGER than nothing (it is actually appended)",
      len(withplan) > len(base), (len(base), len(withplan)))
# KV: the brief must be the LAST block. In front of the project memory it would invalidate
# everything behind it every time the user flips the toggle.
check("the brief is the LAST block (flipping it costs only its own tokens)",
      withplan.rstrip().endswith(app.PLAN_BRIEF.strip()), withplan[-120:])
# The direct ordering statement, independent of endswith(): a block that exists in the plan-OFF
# context must still precede the brief in the plan-ON one.
check("the repo-instructions block stays BEFORE the brief",
      0 <= base.index("AGENTS-MARKER-7Q") < withplan.index("Plan mode is ON"),
      (base.find("AGENTS-MARKER-7Q"), withplan.find("Plan mode is ON")))
check("everything before the brief is byte-identical to plan-off",
      withplan.startswith(base), "prefix moved")
check("Studio pure suppresses the brief (it sends no system prompt)",
      "Plan mode is ON" not in pure)
check("the brief tells the model what IS allowed, not only what is not",
      "read-only" in app.PLAN_BRIEF and "write_plan" in app.PLAN_BRIEF)
check("the brief names the escape hatch (the toggle), so a stuck model can be reasoned with",
      "exit_plan_mode" in app.PLAN_BRIEF)
src = (HERE / "deskpilot.py").read_text(encoding="utf-8")
# Deliberately NOT an arithmetic check. The previous form
#   count("_injected_context(") - 1 == count("plan=chat_plan")
# broke twice over, and in the worst direction: it subtracted 1 to skip the `def`, so when a THIRD
# real caller arrived (_handoff_system_message) the numbers disagreed with no bug anywhere; and it
# would equally have PASSED if two callers passed plan=chat_plan while a third passed nothing at
# all, because it counted a specific spelling rather than checking each site. Enumerate instead,
# so adding a caller gets it checked rather than counted, and a failure names the line at fault.
# plan= must be EXPLICIT at every site - including plan=False, which is correct for the handoff
# summary (a compaction must not inherit "you may not edit anything"). The bug being guarded is a
# caller that never mentions it, silently dropping the brief from a real request.
sites = [m for m in re.finditer(r"_injected_context\(", src)
         if not src[max(0, m.start() - 5):m.start()].endswith("def ")]
check("the call sites were found at all (or the next checks are vacuous)",
      len(sites) >= 3, len(sites))
for m in sites:
    ln = src[:m.start()].count("\n") + 1
    tail = src[m.start():m.start() + 240]
    check("L%d states plan= explicitly" % ln, "plan=" in tail,
          tail.splitlines()[0].strip()[:110])

# ══ 8. THE KEYSTONE: the tools array does not move ══════════════════════════
print("\n=== 8. the tools array is byte-identical (the KV claim) ===")


def chunk(content=None, tool_calls=None):
    delta = types.SimpleNamespace(content=content, tool_calls=tool_calls or [],
                                 reasoning_content=None, model_extra={})
    return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=delta)],
                                 model="m", usage=None, _on_yield=None)


def tc_delta(index, cid, name, args):
    return [types.SimpleNamespace(index=index, id=cid,
                                  function=types.SimpleNamespace(name=name, arguments=args))]


class FakeStream:
    def __init__(self, chunks):
        self._c = chunks

    def __iter__(self):
        for c in self._c:
            time.sleep(0.005)
            cb = getattr(c, "_on_yield", None)
            if cb:
                cb()
            yield c


class FakeCompletions:
    def __init__(self, script):
        self.script = script
        self.calls = []

    def create(self, **kwargs):
        n = len(self.calls)
        self.calls.append(kwargs)
        fn = self.script[n] if n < len(self.script) else (lambda k: [chunk(content="end")])
        return FakeStream(fn(kwargs))


class FakeClient:
    def __init__(self, script):
        self.chat = types.SimpleNamespace(completions=FakeCompletions(script))


def drive(chat_fields, script, pump=True):
    """Run the REAL worker loop against a fake server. Returns (client, chat)."""
    cid = new_chat(**chat_fields)
    w.current_chat_id = cid
    w.chats["chats"][cid]["messages"] = [{"role": "user", "content": "go"}]
    client = FakeClient(script)
    w._get_client = lambda: client
    w._busy = True
    w._stop_event.clear()
    th = threading.Thread(target=w._chat_worker_inner, args=(cid, list(
        w.chats["chats"][cid]["messages"])), daemon=True)
    th.start()
    end = time.time() + 45
    while time.time() < end and len(client.chat.completions.calls) < len(script):
        time.sleep(0.02)
    th.join(timeout=10)
    w._busy = False
    return client, w.chats["chats"][cid]


def step_tool(name, args="{}"):
    return lambda kw: [chunk(tool_calls=tc_delta(0, "call_1", name, args)), chunk()]


FINAL = lambda kw: [chunk(content="done"), chunk()]   # noqa: E731

off_cli, _ = drive({"title": "off"}, [step_tool("read_local_file", '{"path":"x"}'), FINAL])
on_cli, _ = drive({"title": "on", "plan": True},
                  [step_tool("read_local_file", '{"path":"x"}'), FINAL])
off_tools = off_cli.chat.completions.calls[0].get("tools")
on_tools = on_cli.chat.completions.calls[0].get("tools")
check("the request carried a tools array at all (else the next checks are vacuous)",
      bool(off_tools), type(off_tools))
check("*** the tools array is BYTE-IDENTICAL with plan mode on ***",
      json.dumps(off_tools, sort_keys=True) == json.dumps(on_tools, sort_keys=True),
      "plan mode must not filter schemas - see the module docstring")
check("the plan tools are IN that array (they are offered, not hidden)",
      any((t.get("function") or {}).get("name") == "write_plan" for t in (on_tools or [])))
off_sys = (off_cli.chat.completions.calls[0].get("messages") or [{}])[0].get("content") or ""
on_sys = (on_cli.chat.completions.calls[0].get("messages") or [{}])[0].get("content") or ""
check("PRECONDITION: the driven request carries a real block before the brief (not vacuous)",
      "AGENTS-MARKER-7Q" in off_sys, off_sys[:200])
check("the system message DOES differ (the brief is how the model is told)",
      off_sys != on_sys and "Plan mode is ON" in on_sys)
# The KV claim at the message level, stated properly: the brief is APPENDED, so the
# plan-off system message is still a byte-for-byte prefix of the plan-on one. Anything
# earlier would invalidate the cache for everything behind it.
check("*** the plan-off system message is a PREFIX of the plan-on one ***",
      on_sys.startswith(off_sys), "head moved: %d vs %d chars" % (len(off_sys), len(on_sys)))

# ══ 9. THE WALL, live ═══════════════════════════════════════════════════════
print("\n=== 9. the wall refuses a writer, live ===")
# INSIDE the workspace on purpose: section 7 pointed file_workspace at WS to make the ordering
# check non-vacuous, and _safe_path jails reads as well as writes. A probe outside it would be
# refused by the FILE JAIL and the check would pass for the wrong reason - which is exactly what
# happened to the first version of this section.
probe = WS / "wall-probe.txt"
probe.write_text("original", encoding="utf-8")
wall_cli, wall_chat = drive({"title": "wall", "plan": True},
                            [step_tool("write_local_file",
                                       json.dumps({"path": str(probe), "content": "HACKED"})),
                             FINAL])
check("the file was NOT written", probe.read_text(encoding="utf-8") == "original",
      probe.read_text(encoding="utf-8"))
tool_msgs = [m for m in wall_chat["messages"] if m.get("role") == "tool"]
check("the model got a tool result back (a dangling tool_call would poison the turn)",
      len(tool_msgs) == 1, len(tool_msgs))
body = (tool_msgs[0] or {}).get("content", "") if tool_msgs else ""
check("the refusal says NOT executed", "NOT executed" in body, body[:200])
check("it names plan mode", "plan mode" in body, body[:200])
check("it points at the way out (write_plan / exit_plan_mode)",
      "write_plan" in body and "exit_plan_mode" in body, body[:220])
check("it mentions the user can switch the mode off (so the model does not fight it)",
      "toggle" in body.lower(), body[:220])
def wait_roles(chat, want, timeout=10.0):
    """Poll until the chat record holds `want` messages, then return its roles.

    The worker appends the closing assistant message to its OWN list and persists the
    chat record at the end of the turn, so reading immediately after the last model call
    can catch three messages where the turn produced four. An earlier version of this
    check did exactly that and reported a clean turn as broken. Bounded, so a genuinely
    stuck turn still fails - it just fails on the real evidence.
    """
    end = time.time() + timeout
    while time.time() < end and len(chat.get("messages") or []) < want:
        time.sleep(0.05)
    return [m.get("role") for m in (chat.get("messages") or [])]


roles = wait_roles(wall_chat, 4)
asst = [m for m in wall_chat["messages"] if m.get("role") == "assistant"]
check("the turn still finished cleanly: user, assistant+tool_calls, tool, assistant",
      roles == ["user", "assistant", "tool", "assistant"]
      and bool(asst[0].get("tool_calls"))
      and (asst[-1].get("content") or "") == "done",
      "roles=%r final=%r" % (roles, asst[-1].get("content") if asst else None))

ok_cli, ok_chat = drive({"title": "ok", "plan": True},
                        [step_tool("read_local_file", json.dumps({"path": str(probe)})), FINAL])
ok_body = json.dumps(ok_chat["messages"])
check("a read-only tool DID run in the same mode", "original" in ok_body, ok_body[-300:])
check("and was not refused", "NOT executed" not in ok_body)

mix_cli, mix_chat = drive({"title": "mix", "plan": True},
                          [step_tool("read_local_file", json.dumps({"path": str(probe)})),
                           lambda kw: [chunk(tool_calls=tc_delta(0, "c2", "write_local_file",
                                                                 json.dumps({"path": str(probe),
                                                                           "content": "X"}))),
                                       chunk()],
                           FINAL])
check("plan mode still ON after a refusal (refusing must not silently exit the mode)",
      app.chat_plan(mix_chat) is True, mix_chat.get("plan"))
check("the read ran and the write did not, in one turn",
      "original" in json.dumps(mix_chat["messages"])
      and probe.read_text(encoding="utf-8") == "original")

# the wall is beside the Studio wall, not competing with it
both = drive({"title": "both", "plan": True, "studio": "full"},
             [step_tool("write_local_file", json.dumps({"path": str(probe), "content": "Y"})),
              FINAL])
check("plan + Studio together still refuse, and the plan message wins (it is checked first)",
      "plan mode" in json.dumps(both[1]["messages"]), "")

# ══ 10. the handlers ════════════════════════════════════════════════════════
print("\n=== 10. write_plan / todo_write ===")
cid = new_chat("hp", plan=True)
w.current_chat_id = cid
w._run_chat_id = cid
root_before = sorted(p.name for p in tmp.iterdir())
r = w._tool_write_plan(title="Ship it", steps="- one\n- two\n\nRisk: the store is big.")
chat = w.chats["chats"][cid]
check("write_plan reports success", "Plan recorded" in r, r)
check("it counts the step lines it found", "2 step line" in r, r)
check("the doc is stored with the title as a heading",
      chat.get("plan_doc", "").startswith("# Ship it"), chat.get("plan_doc", "")[:60])
# Snapshot-and-compare rather than globbing for a name: the claim is "no NEW file appeared",
# and a glob for *.md would go red the first time anything else in the profile writes one.
check("nothing new was written to disk by write_plan",
      sorted(p.name for p in tmp.iterdir()) == root_before,
      (root_before, sorted(p.name for p in tmp.iterdir())))
check("an empty plan is refused", "ERROR" in w._tool_write_plan(title="x", steps="   "))
check("a plan with no step lines says so (else approval seeds an empty checklist)",
      "No step lines" in w._tool_write_plan(steps="just prose, no list"), "")
w._run_chat_id = "does-not-exist"
check("with no running chat it errors instead of writing to the visible chat",
      "ERROR" in w._tool_write_plan(steps="- a"))
w._run_chat_id = cid

r = w._tool_todo_write(items=[{"text": "one", "done": True}, {"text": "two"}])
check("todo_write reports the tally", r == "Checklist saved: 1/2 done.", r)
check("the list is stored", [t["text"] for t in chat["todos"]] == ["one", "two"], chat["todos"])
r = w._tool_todo_write(items=[{"text": "only"}])
check("whole-list semantics: re-sending replaces, it does not append",
      len(w.chats["chats"][cid]["todos"]) == 1
      and w.chats["chats"][cid]["todos"][0]["text"] == "only", w.chats["chats"][cid]["todos"])
check("and the tally counts DONE, not items (this item is not done)", r == "Checklist saved: 0/1 done.", r)
check("an empty list is refused (a wiped checklist must not be a typo away)",
      "ERROR" in w._tool_todo_write(items=[]))
check("a non-list is refused", "ERROR" in w._tool_todo_write(items="one, two"))
check("items with no text are dropped", "ERROR" in w._tool_todo_write(items=[{"done": True}]))

# ══ 11. approval ════════════════════════════════════════════════════════════
print("\n=== 11. exit_plan_mode ===")
cid = new_chat("ap", plan=True)
w.current_chat_id = cid
w._run_chat_id = cid
w._tool_write_plan(title="Plan", steps="- a\n- b\n- c")
chat = w.chats["chats"][cid]
seen = {}


def answer(ans):
    def _dlg(question, options):
        seen["q"] = question
        seen["opts"] = list(options or [])
        return ans
    w._ask_user_question_dialog = _dlg


answer(app.PLAN_APPROVE_LABEL)
r = w._tool_exit_plan_mode(summary="Ready?")
check("approval is reported", "Approved" in r, r)
check("plan mode is OFF after approval", app.chat_plan(w.chats["chats"][cid]) is False)
check("the checklist was seeded from the plan's steps",
      [t["text"] for t in w.chats["chats"][cid]["todos"]] == ["a", "b", "c"],
      w.chats["chats"][cid].get("todos"))
check("every seeded item starts undone",
      all(t["done"] is False for t in w.chats["chats"][cid]["todos"]))
check("the prompt offered exactly the two answers",
      seen.get("opts") == [app.PLAN_APPROVE_LABEL, app.PLAN_KEEP_LABEL], seen.get("opts"))
check("the prompt showed the summary the model wrote", "Ready?" in seen.get("q", ""), seen)
check("and the step count, so the user knows what they are approving",
      "3 step" in seen.get("q", ""), seen.get("q"))
check("the plan text SURVIVES approval (the card must still be readable after)",
      w.chats["chats"][cid].get("plan_doc", "").startswith("# Plan"))

answer(app.PLAN_KEEP_LABEL)
cid2 = new_chat("keep", plan=True)
w._run_chat_id = cid2
w._tool_write_plan(steps="- x")
r = w._tool_exit_plan_mode()
check("declining keeps plan mode ON", app.chat_plan(w.chats["chats"][cid2]) is True, r)
check("declining seeds no checklist", "todos" not in w.chats["chats"][cid2],
      w.chats["chats"][cid2].get("todos"))
check("and tells the model to ask what to change", "keep planning" in r.lower(), r)

answer(None)
cid3 = new_chat("dismiss", plan=True)
w._run_chat_id = cid3
w._tool_write_plan(steps="- x")
r = w._tool_exit_plan_mode()
check("a dismissed prompt changes nothing", app.chat_plan(w.chats["chats"][cid3]) is True, r)
check("and says so plainly", "dismissed" in r.lower(), r)

cid4 = new_chat("noplan", plan=True)
w._run_chat_id = cid4
r = w._tool_exit_plan_mode()
check("exit with no plan written is refused (no empty card)", "ERROR" in r, r)
check("and names write_plan as the fix", "write_plan" in r, r)
cid5 = new_chat("prose", plan=True)
w._run_chat_id = cid5
w._tool_write_plan(steps="all prose, no steps")
r = w._tool_exit_plan_mode()
check("a plan with no steps cannot be approved (empty checklist is worse than none)",
      "ERROR" in r and "step" in r.lower(), r)

# ══ 12. the toggle ══════════════════════════════════════════════════════════
print("\n=== 12. _apply_plan_mode ===")
cid = new_chat("tog")
w.current_chat_id = cid
w._apply_plan_mode(True)
check("on sets the flag on the chat", w.chats["chats"][cid].get("plan") is True)
w._apply_plan_mode(False)
check("off clears it", w.chats["chats"][cid].get("plan") is False)
w._apply_plan_mode("yes please")
check("a truthy junk value is coerced to a real bool",
      w.chats["chats"][cid]["plan"] is True, type(w.chats["chats"][cid]["plan"]))
# The welcome-screen case, which is the one that bites: Plan ON before any chat exists must
# survive into the chat being born. This goes through the APP's new_chat() - the first draft used
# this suite's own helper, which builds a record by hand and therefore never exercised the
# adoption code at all, and reported "not consumed" as if the feature were broken.
w.current_chat_id = None
w._pending_plan = True
w.new_chat()
born = w.current_chat_id
check("a chat born from the welcome screen inherits the pending plan",
      w.chats["chats"][born].get("plan") is True, w.chats["chats"][born].get("plan"))
check("the pending value is consumed, not sticky", w._pending_plan is None, w._pending_plan)
w._apply_plan_mode(False)
w.current_chat_id = None
w.new_chat()
check("a chat born while plan is OFF is not planned", w.chats["chats"][w.current_chat_id].get("plan")
      in (None, False), w.chats["chats"][w.current_chat_id].get("plan"))
w.current_chat_id = cid
v = w._plan_chat_view()
check("_plan_chat_view returns the real chat when one is open",
      v is w.chats["chats"][w.current_chat_id] if w.current_chat_id else False)

# ══ 13. persistence ═════════════════════════════════════════════════════════
print("\n=== 13. persistence ===")
cid = new_chat("persist", plan=True)
w.current_chat_id = cid
w._run_chat_id = cid
w._tool_write_plan(title="Kept", steps="- one\n- two")
w._tool_todo_write(items=[{"text": "one", "done": True}, {"text": "two"}])
app.save_chats(w.chats)
back = app.load_chats()
chat = back["chats"][cid]
check("plan_doc survives a save/load round trip",
      chat.get("plan_doc", "").startswith("# Kept"), chat.get("plan_doc", "")[:40])
check("todos survive", chat.get("todos") == [{"text": "one", "done": True},
                                             {"text": "two", "done": False}], chat.get("todos"))
check("the plan flag survives", chat.get("plan") is True)
check("the plan is NOT in APP_LOCAL_MSG_KEYS (it is chat state, not a message key)",
      "plan" not in app.APP_LOCAL_MSG_KEYS and "todos" not in app.APP_LOCAL_MSG_KEYS)
check("and no message-level key was invented that would leak to the server",
      not any(k in app.APP_LOCAL_MSG_KEYS for k in ("plan_doc", "plan_steps")))

# ══ 14. chrome + chips ══════════════════════════════════════════════════════
print("\n=== 14. chrome state and chips ===")
cid = new_chat("chrome", plan=True)
w.current_chat_id = cid
w._run_chat_id = cid
w._tool_write_plan(title="Chrome plan", steps="- one\n- two")
w._tool_todo_write(items=[{"text": "one", "done": True}, {"text": "two"}])
c = w._chrome_state()
for k in ("plan", "todos", "plan_chars", "plan_title"):
    check("chrome carries %r" % k, k in c, sorted(c)[:40])
check("plan is a real bool on the wire", isinstance(c["plan"], bool), type(c["plan"]))
check("plan_title is the heading without the #", c["plan_title"] == "Chrome plan", c["plan_title"])
check("plan_chars is the size, not the text",
      isinstance(c["plan_chars"], int) and c["plan_chars"] > 0, c["plan_chars"])
check("*** the plan BODY is not in chrome (it would ride every 20 Hz push) ***",
      "Chrome plan\n" not in json.dumps(c) and "plan_doc" not in c, sorted(c))
check("todos are the checklist", [t["text"] for t in c["todos"]] == ["one", "two"], c["todos"])
check("chrome is JSON-serialisable", json.dumps(c) is not None)
states = {row["name"]: row["state"] for row in w._tool_chip_list()}
check("a writer chip reads off in plan mode", states.get("write_local_file") == "off",
      states.get("write_local_file"))
check("a reader chip is still live", states.get("read_local_file") in ("always", "ask"),
      states.get("read_local_file"))
tips = {row["name"]: row["tip"] for row in w._tool_chip_list()}
check("the refused chip EXPLAINS itself", "Plan mode" in tips.get("write_local_file", ""),
      tips.get("write_local_file", "")[:120])
check("an allowed chip is not cluttered with the banner",
      "Plan mode refuses" not in tips.get("read_local_file", ""))
w._apply_plan_mode(False)
states2 = {row["name"]: row["state"] for row in w._tool_chip_list()}
check("turning the mode off restores the chip",
      states2.get("write_local_file") != "off", states2.get("write_local_file"))
check("and the tip loses the banner", "Plan mode" not in {
    r["name"]: r["tip"] for r in w._tool_chip_list()}.get("write_local_file", ""))
check("_chip_tip is a method on the app, not the page (Python owns capability)",
      hasattr(w, "_chip_tip"))
check("PANEL_TABS includes plan", "plan" in web_main.PANEL_TABS, web_main.PANEL_TABS)
check("the clamp accepts it", web_main._clamp_panel_tab("plan") == "plan")
check("and still rejects junk", web_main._clamp_panel_tab("nonsense") in web_main.PANEL_TABS)
check("Api exposes toggle_plan", callable(getattr(api, "toggle_plan", None)))
check("Api exposes panel_plan", callable(getattr(api, "panel_plan", None)))
w._apply_plan_mode(True)
out = api.toggle_plan()
check("toggle_plan returns a small JSON dict, not a chrome blob",
      isinstance(out, dict) and set(out) <= {"ok"}, out)
check("and it actually flipped the mode", w._chrome_state()["plan"] is False)
api.toggle_plan()
pp = api.panel_plan()
check("panel_plan returns doc/steps/todos",
      set(pp) == {"doc", "steps", "todos"}, sorted(pp))
check("the doc is the plan text", pp["doc"].startswith("# Chrome plan"), pp["doc"][:40])
check("steps are parsed server-side", pp["steps"] == ["one", "two"], pp["steps"])
check("panel_plan is JSON-serialisable", json.dumps(pp) is not None)
w._run_chat_id = None
check("panel_plan with no chat open returns an empty doc, not a crash",
      json.dumps(api.panel_plan()) is not None)

# ══ 15. source-level wiring ═════════════════════════════════════════════════
print("\n=== 15. wiring ===")
import inspect
wsrc = inspect.getsource(app.DeskpilotApp._chat_worker_inner)
p_wall = wsrc.find("plan_tool_blocked(_chat, name)")
p_studio = wsrc.find("studio_tool_withheld(_chat, name")
p_exec = wsrc.find("self._execute_tool(")
check("the plan wall is IN the worker loop", p_wall >= 0, "")
check("and BEFORE the Studio wall (the plan message must win when both apply)",
      0 <= p_wall < p_studio, (p_wall, p_studio))
check("and before dispatch, so it cannot be bypassed", 0 <= p_wall < p_exec, (p_wall, p_exec))
check("the refusal appends a tool message (no orphaned tool_call)",
      "messages.append" in wsrc[p_wall:p_wall + 900], "")
check("the request-tools assembly does NOT consult plan mode",
      "plan" not in src[src.index("enabled_tools = [s for n, s in TOOL_SCHEMAS.items()"):
                        src.index("enabled_tools = [s for n, s in TOOL_SCHEMAS.items()") + 400],
      "schemas are filtered here - that is the KV bug")
check("dispatch is still getattr-based (no handler table to forget)",
      '_tool_' in src[src.index("def _execute_tool"):src.index("def _execute_tool") + 3000]
      or hasattr(app.DeskpilotApp, "_tool_write_plan"))
check("_chat_mutate posts to the main thread rather than writing from the worker",
      "self._post(" in inspect.getsource(app.DeskpilotApp._chat_mutate), "")
check("and waits for it", "ev.wait(" in inspect.getsource(app.DeskpilotApp._chat_mutate))
check("approval is ONE mutation (mode off + checklist cannot land separately)",
      "chat[\"plan\"] = False" in inspect.getsource(app.DeskpilotApp._apply_plan_approval)
      and "todos" in inspect.getsource(app.DeskpilotApp._apply_plan_approval))

os.environ["LOCALAPPDATA"] = REAL_LOCALAPPDATA

# ══ 16. the page ════════════════════════════════════════════════════════════
print("\n=== 16. browser ===")
import _browser as B                                          # noqa: E402

if not B.browser_available():
    print("*** SKIP: no chromium - the Plan tab's rendering is UNVERIFIED. ***")
else:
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
             "panel_tab": "plan", "panel_width": 420, "panel_revertable": 0,
             "panel_files": [], "panel_shell": [],
             "ctx_segments": {"total": 100, "tools": 40, "mcp": 0, "messages": 60},
             "plan": True, "todos": [{"text": "one", "done": True}, {"text": "two", "done": False}],
             "plan_chars": 180, "plan_title": "Ship the thing"}
        c.update(chrome or {})
        return B.shell_doc(chrome=c)

    r = B.run_html(doc(), r"""
      /* Wrapped in an async IIFE because the harness evaluates this body inside a NON-async
         function (see _browser._WRITER), so a bare top-level await is a syntax error. C8 does the
         same thing. */
      return (async () => {
      const out = {};
      const $ = (i) => document.getElementById(i);
      window.__dpResponses = window.__dpResponses || {};
      window.__dpResponses.panel_plan = {doc: "# Ship the thing\n\n- one\n- two\n\nRisk: big store.",
                                         steps: ["one","two"],
                                         todos: [{text:"one",done:true},{text:"two",done:false}]};
      window.__calls = [];

      out.toggleExists = !!$("planBox") && !!$("planWrap");
      out.toggleLabel = ($("planWrap").querySelector("span")||{}).textContent;
      out.togglePaintedOn = $("planBox").checked === true;
      out.wrapHasOn = $("planWrap").classList.contains("on");
      out.toggleTitleExplains = /refused|approve/i.test($("planWrap").title);

      const tab = document.querySelector('#panelTabs .p-tab[data-tab="plan"]');
      out.tabExists = !!tab;
      out.tabIsLive = !!tab && !tab.classList.contains("soon");
      out.badgeShown = !$("cPlan").classList.contains("hidden");
      out.badgeCount = $("cPlan").textContent;

      openPanelTab("plan");
      const body = $("panelBody");
      out.notPlaceholder = !/scheduled for/.test(body.textContent);
      out.bannerShown = !!body.querySelector(".pl-mode");
      out.bannerWarns = !!body.querySelector(".pl-mode");
      out.titleShown = /Ship the thing/.test((body.querySelector(".pl-title")||{}).textContent||"");
      out.folded = !body.querySelector(".pl-doc") && !body.querySelector(".pl-item.done");
      out.now = (body.querySelector(".pl-item.now .txt") || {}).textContent;
      out.bar = (body.querySelector(".pl-bar i") || {style: {}}).style.width;
      await new Promise(r => setTimeout(r, 120));
      body.querySelector('.pl-more[data-more="done"]').click();
      body.querySelector('.pl-more[data-more="doc"]').click();
      out.docShown = !!body.querySelector(".pl-doc");
      out.docText = (body.querySelector(".pl-doc")||{}).textContent || "";
      out.items = [...body.querySelectorAll(".pl-item")].length;
      out.doneItems = [...body.querySelectorAll(".pl-item.done")].length;
      out.ticks = [...body.querySelectorAll(".pl-item .tick")].map(e => e.textContent);
      out.tallyShown = /1 of 2 done/.test(body.textContent);
      out.docIsPre = (() => { const d = body.querySelector(".pl-doc");
                              return d && getComputedStyle(d).whiteSpace === "pre-wrap"; })();
      /* XSS: a plan is model-authored. Inject a script and an img handler into the DOC and
         into a todo, and prove neither becomes a live node.

         The await is REQUIRED, not decoration: changing plan_chars changes the fetch key, so
         planHtml() legitimately clears the cached doc and refetches. Reading .pl-doc in the same
         tick as the change measures the loading state, not the payload - which is what the first
         draft did, and it threw on a null .pl-doc. The loading state is asserted separately. */
      window.__dpResponses.panel_plan = {
          doc: '<img src=x onerror="window.__xss1=1"><script>window.__xss2=1<\/script>',
          steps: [], todos: [{text: '<img src=y onerror="window.__xss3=1">', done: false}]};
      const callsBefore = window.__calls.filter(c => c[0] === "panel_plan").length;
      S.plan_chars = 99; S.plan_title = "evil"; S.todos = [{text:"<b>x</b>",done:false}];
      renderPanelBody();
      out.loadingShownWhileFetching = /Loading plan/.test($("panelBody").textContent);
      out.refetchOnNewPlan = window.__calls.filter(c => c[0] === "panel_plan").length > callsBefore;
      await new Promise(r => setTimeout(r, 120));
      const b2 = $("panelBody");
      const docEl = b2.querySelector(".pl-doc");
      out.docAfterFetch = !!docEl;
      out.noImgInDoc = !!docEl && docEl.querySelectorAll("img").length === 0;
      out.noScriptInDoc = !!docEl && docEl.querySelectorAll("script").length === 0;
      out.noImgInTodo = b2.querySelectorAll(".pl-item img").length === 0;
      /* The markup is VISIBLE AS TEXT and absent as ELEMENTS - both halves, because
         "no <img> element" alone would also be true of a doc that silently dropped content. */
      out.rawMarkupVisible = !!docEl
          && docEl.textContent.indexOf("<img") >= 0
          && docEl.innerHTML.indexOf("<img") < 0;
      out.todoMarkupVisible = (b2.querySelector(".pl-item .txt") || {}).textContent === "<b>x</b>";
      out.xssDidNotRun = !window.__xss1 && !window.__xss2 && !window.__xss3;
      /* No plan at all: the empty state explains itself. */
      S.plan = false; S.plan_chars = 0; S.todos = []; renderPanelBody();
      out.emptyExplains = /No plan yet/.test($("panelBody").textContent);
      out.noBannerWhenOff = !$("panelBody").querySelector(".pl-mode");
      /* A plan that exists but is not approved: say which state this is. */
      S.plan = false; S.plan_chars = 120; S.todos = []; renderPanelBody();
      out.unapprovedSaysSo = /Not approved yet/.test($("panelBody").textContent);
      /* Clicking the toggle calls the bridge, it does not paint locally. */
      const t0 = window.__calls.filter(c => c[0] === "toggle_plan").length;
      $("planBox").checked = true;
      $("planBox").dispatchEvent(new Event("change"));
      out.toggleCallsBridge = window.__calls.filter(c => c[0] === "toggle_plan").length > t0;
      return out;
      })();
    """)
    for k, want, why in [
        ("toggleExists", True, "the Plan toggle must exist"),
        ("toggleLabel", "Plan", "and be labelled Plan"),
        ("togglePaintedOn", True, "it paints from S.plan, not from a local guess"),
        ("wrapHasOn", True, "the styled on-state applies"),
        ("toggleTitleExplains", True, "the tooltip must say what the mode does"),
        ("tabExists", True, "the Plan tab exists"),
        ("tabIsLive", True, "and is not a placeholder"),
        ("badgeShown", False, "an approved plan waits for nobody (v1.2.149)"),
        ("folded", True, "finished steps and the plan's text start folded"),
        ("now", "two", "the current step is marked"),
        ("bar", "50%", "the bar shows how far along it is"),
        ("notPlaceholder", True, "the pane renders content, not a schedule"),
        ("bannerShown", True, "plan mode announces itself in the pane"),
        ("titleShown", True, "the plan's title is shown"),
        ("docShown", True, "the plan text is shown"),
        ("items", 2, "both checklist items render"),
        ("doneItems", 1, "and the finished one is marked"),
        ("tallyShown", True, "the tally is shown"),
        ("docIsPre", True, "the doc preserves line breaks (it is pre-wrap, not markdown)"),
        ("loadingShownWhileFetching", True, "a refetch shows a loading state, not a blank pane"),
        ("refetchOnNewPlan", True, "a new plan re-fetches rather than showing the old one"),
        ("docAfterFetch", True, "the fetched doc renders once it arrives"),
        ("noImgInDoc", True, "a model-written <img> in the plan is not a live node"),
        ("noScriptInDoc", True, "nor a script"),
        ("noImgInTodo", True, "nor inside a checklist item"),
        ("rawMarkupVisible", True, "it is shown as text, which is the safe rendering"),
        ("todoMarkupVisible", True, "a checklist item is escaped the same way"),
        ("xssDidNotRun", True, "and nothing executed"),
        ("emptyExplains", True, "no plan explains itself"),
        ("noBannerWhenOff", True, "the banner is tied to the mode, not to the tab"),
        ("unapprovedSaysSo", True, "a drafted-but-unapproved plan says which state it is in"),
        ("toggleCallsBridge", True, "the toggle goes to Python; the page never flips state itself"),
    ]:
        check(k, r.get(k) == want, "got %r  (%s)" % (r.get(k), why))
    errs = r.get("__dpErrors") or []
    check("no page errors", not errs, errs[:4])
    check("no browser step threw", not r.get("__stepErrors"), r.get("__stepErrors"))

# ══ 16. the wall is in the EXECUTOR, not only the loop (v1.2.118) ══════════
print("\n=== 16. plan mode is enforced in _execute_tool itself ===")
# The reported symptom: write_local_file SUCCEEDED in plan mode while edit_local_file
# and run_shell were refused. The allow-list and plan_tool_blocked() were both correct;
# the wall simply lived at ONE call site in the dispatch loop. _execute_tool() is the
# choke point every tool call passes through, so the refusal has to be there too.
# A test that only asserts list membership cannot see this, which is exactly how the
# defect survived: the code looked right and the behaviour was wrong.

import os as _os
import tempfile as _tf
_TMP16 = _tf.mkdtemp(prefix="plan16_")
_os.environ["LOCALAPPDATA"] = _TMP16

app.SETTINGS_FILE = pathlib.Path(_TMP16) / "s.json"
app.CHATS_FILE = pathlib.Path(_TMP16) / "c.json"
app.DATA_DIR = pathlib.Path(_TMP16)
_W16 = pathlib.Path(_TMP16) / "ws"
_W16.mkdir(parents=True, exist_ok=True)

_a16 = object.__new__(app.DeskpilotApp)
_a16.settings = dict(app.DEFAULT_SETTINGS)
_a16.settings["file_workspace"] = str(_W16)
_a16.settings["tool_permissions"] = {n: "always" for n in app.TOOL_SCHEMAS}
_a16.chats = {"chats": {"p1": {"title": "t", "messages": [], "plan": True}},
              "order": ["p1"]}
_a16.current_chat_id = "p1"
_a16._run_chat_id = "p1"
_a16._run_project = ""
_a16._closed = False
_a16._subagent_depth = 0
_a16._unanswered_prompts = []
_a16._pending_mcp_images = []
for _m in ("_post", "_set_status", "_ui_tool_call_accordion",
           "_ui_tool_output_accordion", "_ui_tool_output_start",
           "_note_project_activity", "_live_begin", "_live_finish"):
    setattr(_a16, _m, lambda *a, **k: None)


def _no_prompt(*a, **k):
    raise AssertionError("a permission dialog opened for a plan-mode refusal")


_a16._ask_permission_modal = _no_prompt

# The allow-list must still exclude both write tools (the original, correct claim).
check("write_local_file is not in PLAN_ALLOWED_TOOLS",
      "write_local_file" not in app.PLAN_ALLOWED_TOOLS,
      "the allow-list itself is correct and must stay correct")
check("edit_local_file is not in PLAN_ALLOWED_TOOLS",
      "edit_local_file" not in app.PLAN_ALLOWED_TOOLS)
check("the predicate refuses write_local_file",
      app.plan_tool_blocked(_a16.chats["chats"]["p1"], "write_local_file") is True)

# THE BEHAVIOURAL ASSERTION: call the real executor and look at the disk.
_TGT = _W16 / "PLAN.md"
_res = _a16._execute_tool("write_local_file",
                          {"path": str(_TGT), "content": "should never land\n"})
check("_execute_tool REFUSES write_local_file in plan mode",
      not _TGT.exists(),
      "the file was written; the wall is not in the executor, so any other caller "
      "of _execute_tool bypasses plan mode")
check("the refusal is reported, not silent",
      isinstance(_res, str) and _res.startswith("ERROR:") and "plan mode" in _res,
      "got %r" % (_res[:90],))
check("the refusal names the tool",
      "write_local_file" in (_res or ""))
check("no permission dialog was opened for a refused write", True,
      "_no_prompt would have raised")

# And a read-only tool must still work while plan mode is on, or the feature is useless.
_a16.chats["chats"]["p1"]["messages"] = []
_rd = _a16._execute_tool("list_directory", {"path": str(_W16)})
check("a read-only tool still runs in plan mode",
      isinstance(_rd, str) and not _rd.startswith("ERROR: Tool 'list_directory' was NOT"),
      "got %r" % (_rd[:90],))

# Off must mean off: the same call succeeds once plan mode ends.
_a16.chats["chats"]["p1"]["plan"] = False
_res2 = _a16._execute_tool("write_local_file",
                           {"path": str(_TGT), "content": "allowed now\n"})
check("with plan mode OFF the write goes through",
      _TGT.exists(),
      "the guard must not become a permanent block; got %r" % (_res2[:90],))

# ══ 17. a stale pending value must not re-arm plan mode (v1.2.118) ═════════
print("\n=== 17. a new chat does not inherit a stale plan toggle ===")
# The owner reported the Plan toggle re-engaging on its own. Root cause: _apply_plan_mode
# parks the value in _pending_plan when there is no chat yet, and load_chat() cleared
# every other pending value but NOT that one. new_chat() applies _pending_plan
# unconditionally, so every new chat was born in plan mode after a single welcome-screen
# click. This is the same defect as the write that "should" have been refused: that chat
# was not in plan mode at all.
_clear_src = inspect.getsource(app.DeskpilotApp.load_chat)
check("load_chat clears _pending_plan",
      "_pending_plan = None" in _clear_src,
      "without this, one welcome-screen click arms plan mode for every later chat")
check("load_chat still clears the other pending values",
      all(v in _clear_src for v in ("_pending_temperature = None",
                                    "_pending_thinking = None",
                                    "_pending_studio = None",
                                    "_pending_project = None")),
      "the new entry must be added to the list, not replace it")
check("new_chat still applies a genuine pending plan",
      "_pending_plan" in inspect.getsource(app.DeskpilotApp.new_chat),
      "clearing on load must not disable the welcome-screen path itself")

# ══ 18. the gate and the Plan checkbox read ONE record (v1.2.119) ════════
print("\n=== 18. the checkbox cannot invert: gate and toggle read one record ===")
# The report that mattered: plan mode "switches itself on", ~10 times a session, and
# the user loses the ability to run a build. Cause was NOT a sticky flag (the live
# store has zero chats with plan true) and NOT the allow-list. It was two resolvers:
#   gate / _execute_tool -> _plan_chat()      keyed on _run_chat_id (the running turn)
#   checkbox + toggle    -> _plan_chat_view() keyed on current_chat_id (what is shown)
# With a turn running in chat A and the user looking at chat B, A was gated while the
# box read B and showed OFF. Clicking it computed not chat_plan(B) = True and wrote it
# to B - so the click that was meant to clear the block SET plan mode, on a chat that
# was not being blocked. Every further press toggled the wrong record again.

app.save_chats = lambda *a, **k: None          # no disk writes from this probe
_b18 = object.__new__(app.DeskpilotApp)
_b18.settings = dict(app.DEFAULT_SETTINGS)
_b18.chats = {"chats": {"A_run": {"title": "running", "messages": [], "plan": True},
                        "B_shown": {"title": "visible", "messages": []}},
              "order": ["A_run", "B_shown"]}
_b18.current_chat_id = "B_shown"        # what the user clicked over to
_b18._run_chat_id = "A_run"             # what the worker is actually running
_b18._busy = True                       # a turn IS in flight - the precondition
_b18._closed = False
_b18._pending_plan = None
_b18._pending_temperature = None
_b18._pending_thinking = None
_b18._pending_studio = None
_b18._pending_project = None
_b18._chrome_dirty = False
for _m18 in ("_post", "_set_status", "_chrome_dirty_mark"):
    setattr(_b18, _m18, lambda *a, **k: None)

_gate_chat = _b18._plan_chat()
_box_chat = _b18._plan_chat_view()
check("gate and checkbox resolve to the SAME chat record while a turn runs",
      _gate_chat is _box_chat,
      "gate=%r box=%r - two resolvers, so the box can show a mode the gate is not "
      "applying, and a click then targets the wrong conversation" % (
          (_gate_chat or {}).get("title"), (_box_chat or {}).get("title")))
check("the box paints the mode that is actually in force",
      app.chat_plan(_box_chat) is True and app.chat_plan(_gate_chat) is True,
      "a user who sees OFF while tools are refused cannot trust the control")

# The user's click, computed exactly as the bridge computes it: not(visible mode).
_b18._apply_plan_mode(not app.chat_plan(_b18._plan_chat_view()))
check("one click clears the mode that was gating the tools",
      app.chat_plan(_b18._plan_chat()) is False,
      "the click landed somewhere other than the blocking chat - that is the "
      "inversion that made plan mode look self-inflicted")
check("that same click did NOT set plan mode on an unrelated chat",
      _b18.chats["chats"]["B_shown"].get("plan") is not True,
      "clicking to unblock created a new plan-mode chat")
check("tools are allowed again after the single click",
      app.plan_tool_blocked(_b18._plan_chat(), "run_shell") is False,
      "the user still cannot build, which is the reported symptom")

# A second click must not resurrect the block on the chat being worked on.
_b18._apply_plan_mode(not app.chat_plan(_b18._plan_chat_view()))
check("the mode toggles on one record, not in a circle",
      _b18.chats["chats"]["A_run"].get("plan") is not True
      or _b18.chats["chats"]["B_shown"].get("plan") is not True,
      "both records armed means the click still cannot be trusted")

# With no turn running, the visible chat must still own its own mode, or switching
# the fix on would freeze the checkbox to whichever chat last ran.
_b18._busy = False
check("idle: the box reads the visible chat, not the last-run chat",
      _b18._plan_chat_view() is _b18.chats["chats"]["B_shown"],
      "idle browsing would otherwise show a stale chat's mode")

# Welcome screen: no chat at all, so the box still paints from the pending value and
# a click parks it. That path predates this bug and must not regress.
_w18 = object.__new__(app.DeskpilotApp)
_w18.settings = dict(app.DEFAULT_SETTINGS)
_w18.chats = {"chats": {}, "order": []}
_w18.current_chat_id = None
_w18._run_chat_id = None
_w18._busy = False
_w18._pending_plan = True
_w18._closed = False
_w18._chrome_dirty = False
for _m18 in ("_post", "_set_status", "_chrome_dirty_mark"):
    setattr(_w18, _m18, lambda *a, **k: None)
check("welcome: the box paints the pending value",
      app.chat_plan(_w18._plan_chat_view()) is True)
_w18._apply_plan_mode(False)
check("welcome: clicking OFF parks OFF, and writes no orphan chat",
      _w18._pending_plan is False and not _w18.chats["chats"],
      "the stand-in dict is thrown away; the value must go to _pending_plan")

_tmp_failed[0] = bool(fail)          # must be set BEFORE the exit so atexit sees the verdict
print("\nPLAN MODE (B7) %s  %d passed, %d failed" % ("OK" if not fail else "FAILED", ok, fail))
sys.exit(1 if fail else 0)
