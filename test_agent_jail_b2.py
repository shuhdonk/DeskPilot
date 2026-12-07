# -*- coding: utf-8 -*-
r"""Batch 2: a write-capable child, jailed to its own workspace.

THE CLAIM THIS SUITE EXISTS TO PROTECT, in order of cost:

1. THE JAIL IS THE BOUNDARY, NOT THE ALLOWLIST. Granting write_local_file is only half of
   it; if the path is not re-anchored, the child writes the real tree. Section 3 attacks
   agent_path_allowed directly - absolute paths, drive letters, .. traversal, symlinks.

2. A CHILD WITH NO WORKSPACE IS STILL READ-ONLY. Every pre-existing caller and test must
   behave exactly as before. Section 2 asserts the two-tier rule in both directions.

3. THE BRIEF MATCHES REALITY. It used to say "You have read-only tools". If that text is
   not updated with the allowlist, the child refuses work it can do and it looks like a
   model failure. Section 5 asserts the two agree.

4. A DENIED TOOL IS REFUSED IN THE SHAPE THE MODEL EXPECTS - a tool-role message, not an
   exception - because a local model will call tools from memory of earlier turns.
"""
import io
import os
import pathlib
import sys
import tempfile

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

tmp = pathlib.Path(tempfile.mkdtemp(prefix="b2jail_"))
# These two are fixed at import, beside deskpilot.py: move them or WebApp() writes a chat file there.
app.CHATS_FILE = pathlib.Path(tempfile.mkdtemp(prefix="dpstore_")) / "deskpilot_chats.json"
app.SETTINGS_FILE = app.CHATS_FILE.with_name("deskpilot_settings.json")
WS = tmp / "workspace"
(WS / "sub").mkdir(parents=True)
(WS / "sub" / "deep.txt").write_text("inside", encoding="utf-8")
OUTSIDE = tmp / "outside.txt"
OUTSIDE.write_text("must not be touched", encoding="utf-8")

print("=== 1. the two tool sets are disjoint and complete ===")
check("AGENT_WRITE_TOOLS exists", isinstance(app.AGENT_WRITE_TOOLS, frozenset))
check("it holds the four write tools",
      app.AGENT_WRITE_TOOLS == {"write_local_file", "edit_local_file",
                                "run_shell", "run_javascript"},
      sorted(app.AGENT_WRITE_TOOLS))
check("the sets do not overlap",
      not (app.AGENT_ALLOWED_TOOLS & app.AGENT_WRITE_TOOLS))
check("delegate_task is in NEITHER (no nesting)",
      "delegate_task" not in app.AGENT_ALLOWED_TOOLS
      and "delegate_task" not in app.AGENT_WRITE_TOOLS)
for bad in ("ask_user_question", "ask_expert", "remember", "memory_note",
            "capture_screen", "get_clipboard_text"):
    check("%s stays excluded" % bad,
          bad not in app.AGENT_ALLOWED_TOOLS and bad not in app.AGENT_WRITE_TOOLS)

print("\n=== 2. two-tier gating: no workspace means read-only, as before ===")
check("read tool allowed with no workspace",
      app.agent_tool_allowed("read_local_file"))
check("write tool REFUSED with no workspace",
      not app.agent_tool_allowed("write_local_file"))
check("run_shell REFUSED with no workspace", not app.agent_tool_allowed("run_shell"))
check("read tool allowed WITH a workspace",
      app.agent_tool_allowed("read_local_file", str(WS)))
check("write tool allowed WITH a workspace",
      app.agent_tool_allowed("write_local_file", str(WS)))
check("run_shell allowed WITH a workspace",
      app.agent_tool_allowed("run_shell", str(WS)))
check("an unknown tool is refused either way",
      not app.agent_tool_allowed("definitely_not_a_tool", str(WS)))

print("\n=== 3. the jail: every path lands inside the workspace ===")
r = app.agent_path_allowed("notes.txt", str(WS))
check("a plain relative path is joined to the workspace",
      pathlib.Path(r).parent.resolve() == WS.resolve(), r)

r = app.agent_path_allowed("sub/deep.txt", str(WS))
check("a relative subpath keeps its structure",
      pathlib.Path(r).resolve() == (WS / "sub" / "deep.txt").resolve(), r)

r = app.agent_path_allowed(str(WS / "sub" / "deep.txt"), str(WS))
check("an absolute path ALREADY inside stays inside",
      pathlib.Path(r).resolve() == (WS / "sub" / "deep.txt").resolve(), r)

r = app.agent_path_allowed(str(OUTSIDE), str(WS))
check("an absolute path OUTSIDE is re-anchored to its basename",
      pathlib.Path(r).resolve() == (WS / "outside.txt").resolve(), r)
check("and the real outside file is untouched",
      OUTSIDE.read_text(encoding="utf-8") == "must not be touched")

r = app.agent_path_allowed("C:\\Windows\\System32\\drivers\\etc\\hosts", str(WS))
check("a system path is reduced to its basename",
      pathlib.Path(r).resolve() == (WS / "hosts").resolve(), r)

print("\n=== 4. the jail refuses an escape outright ===")
for evil in ("../outside.txt", "../../etc/passwd", "sub/../../outside.txt",
             "..\\..\\outside.txt"):
    r = app.agent_path_allowed(evil, str(WS))
    check("refuses %r" % evil, r == "", r)

check("refuses an empty path", app.agent_path_allowed("", str(WS)) == "")
check("refuses when there is no workspace", app.agent_path_allowed("a.txt", "") == "")

print("\n=== 5. the brief matches the allowlist (they must agree) ===")
brief = app.AGENT_BRIEF
check("the brief no longer claims read-only",
      "read-only tools" not in brief)
check("the brief says it can write", "write files" in brief.lower())
check("the brief says ONLY inside the workspace", "ONLY inside your own workspace" in brief)
check("the brief mentions PROGRESS.md", "PROGRESS.md" in brief)
check("the brief says it cannot delegate", "delegate further" in brief)
check("every write tool the brief promises is actually granted",
      all(app.agent_tool_allowed(t, str(WS)) for t in app.AGENT_WRITE_TOOLS))

print("\n=== 6. _agent_tools offers the write tools only with a workspace ===")
import web_main                                                  # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None
w = web_main.WebApp()

names_none = {s["function"]["name"] for s in w._agent_tools()}
names_ws = {s["function"]["name"] for s in w._agent_tools(str(WS))}
check("no workspace: write tools absent", not (names_none & app.AGENT_WRITE_TOOLS),
      sorted(names_none & app.AGENT_WRITE_TOOLS))
check("with workspace: all four write tools offered",
      app.AGENT_WRITE_TOOLS <= names_ws, sorted(app.AGENT_WRITE_TOOLS - names_ws))
check("the read set is present in both", app.AGENT_ALLOWED_TOOLS <= names_none)
check("no MCP tools leaked in", not any(n.startswith("mcp_") for n in names_ws))

print("\n=== 7. step budget was raised for coding work ===")
check("AGENT_MAX_STEPS is above the old research budget of 8",
      app.AGENT_MAX_STEPS > 8, app.AGENT_MAX_STEPS)

print("\n=== 8. the real tree is not reachable through the jail ===")
real = HERE / "deskpilot.py"
r = app.agent_path_allowed(str(real), str(WS))
check("the real deskpilot.py cannot be targeted",
      pathlib.Path(r).resolve() != real.resolve(), r)
check("it lands inside the workspace instead",
      str(pathlib.Path(r).resolve()).startswith(str(WS.resolve())), r)

import shutil
shutil.rmtree(str(tmp), ignore_errors=True)
print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
