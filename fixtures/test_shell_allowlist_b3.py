# -*- coding: utf-8 -*-
r"""B3: the per-project command-prefix allowlist.

WHY THIS SUITE IS NOT JUST TESTING shell_prefix_match. The security value of B3 is not in the
matching function - it is in WHERE the check sits. "An allowlist entry can never re-enable a tool set
to Off" is true only because the gate is inside the `perm == "ask"` branch, after the Off return. A
suite that only exercised the matcher would stay green if someone moved that block above the Off
check, which is the change that actually turns the feature into a bypass. So the gate is driven
through the real _execute_tool with the real permission lookup, and the modal is stubbed with a
recorder so "did it ask?" is a measured fact rather than an inference.

The other half is the bypass surface: a prefix must never approve a compound command, must end at a
word boundary, and a broken allowlist must fall through to the modal (fail CLOSED). run_shell's own
docstring records that a command denylist was rejected as trivially bypassable; an allowlist matched
naively is the same mistake pointing the other way, and the more dangerous one because it looks like a
control.
"""
import io
import json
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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b3_"))
REAL = os.environ.get("LOCALAPPDATA", "")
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

import web_main                                                 # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== construction ===")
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
os.environ["LOCALAPPDATA"] = REAL

PROJ = "b3proj"
w._run_project = PROJ
w.settings["shell_allowlist"] = []
w.settings["tool_permissions"] = dict(app.DEFAULT_PERMS)

# The modal is the thing B3 skips, so record every call instead of answering it. A denial path must
# be observable too: returning False is what "asked and was refused" means.
ASKED = []


def fake_modal(name, args, decision=None):
    ASKED.append((name, str((args or {}).get("command") or "")))
    return False          # refuse, so an asked-for command never actually runs


w._ask_permission_modal = fake_modal
RAN = []
w._tool_run_shell = lambda **kw: (RAN.append(kw.get("command")), "ran: %s" % kw.get("command"))[1]
w._tool_run_background = lambda **kw: (RAN.append(kw.get("command")),
                                       "bg: %s" % kw.get("command"))[1]


def gate(tool, command, perm="ask", allow=(), project=PROJ):
    """Run the REAL permission gate for one tool call. Returns (asked, ran, result)."""
    ASKED.clear()
    RAN.clear()
    w.settings["tool_permissions"] = dict(app.DEFAULT_PERMS, **{tool: perm})
    # Assigned RAW, not list(allow): the fail-closed cases below deliberately pass values that
    # are not lists, and coercing them here tested the harness instead of the app.
    w.settings["shell_allowlist"] = allow
    w._run_project = project
    r = w._execute_tool(tool, {"command": command})
    return (len(ASKED) > 0), (len(RAN) > 0), r


# ── 1. the matcher, on its own ───────────────────────────────────────────────
print("\n=== the matcher ===")
M = app.shell_prefix_match
check("an exact prefix matches", M("git status", ["git status"]) == "git status", M("git status", ["git status"]))
check("a prefix plus arguments matches", M("git status -s", ["git status"]) == "git status")
check("matching is case-insensitive (Windows paths are)", M("GIT STATUS", ["git status"]) == "git status")
check("a non-matching command does not match", M("git commit -m x", ["git status"]) == "")
check("a prefix must end at a WORD BOUNDARY: `git` must not approve `gitleaks`",
      M("gitleaks detect", ["git"]) == "", M("gitleaks detect", ["git"]))
check("the longest matching entry wins, so a specific entry beats a broad one",
      M("git status", ["git", "git status"]) == "git status")
check("empty command matches nothing", M("", ["git"]) == "")
check("empty prefix list matches nothing", M("git status", []) == "")
check("None prefixes do not raise", M("git status", None) == "")
check("a blank entry is ignored, not treated as match-all", M("rm -rf /", [""]) == "")

print("\n=== compound commands are refused outright, however well they match ===")
COMPOUND = [
    ("git status && rmdir /s /q C:\\", "&& chains a second command"),
    ("git status || del x", "|| runs a fallback"),
    ("git status | findstr x", "a pipe redirects output into another program"),
    ("git status ; shutdown /s", "a semicolon separates commands"),
    ("git status & taskkill /f", "a bare & backgrounds a second command"),
    ("git status\nrm -rf /", "a newline is a second command"),
    ("git status `rm -rf /`", "backticks are command substitution"),
    ("git status $(whoami)", "$() is command substitution"),
    ("git status > C:\\startup\\x.bat", "a redirect writes a file"),
    ("git status < input.txt", "a redirect reads one"),
]
for cmd, why in COMPOUND:
    got = M(cmd, ["git status"])
    if got:
        check("refused: %s" % cmd[:34], False, "%s -- %s" % (got, why))
        break
else:
    check("all %d compound forms refused for a matching prefix" % len(COMPOUND), True)
check("and the refusal is not just because the prefix stopped matching: the same prefix DOES match "
      "the bare command", M("git status", ["git status"]) == "git status")

# ── 2. the parser ────────────────────────────────────────────────────────────
print("\n=== the parser ===")
P = app.parse_shell_allowlist
check("project::prefix parses", P(["p::git status"]) == {"p": ["git status"]}, P(["p::git status"]))
check("several prefixes for one project group",
      P(["p::git", "p::npm test"]) == {"p": ["git", "npm test"]}, P(["p::git", "p::npm test"]))
check("two projects stay separate",
      P(["a::git", "b::git"]) == {"a": ["git"], "b": ["git"]})
check("only the FIRST :: splits, so a path with :: in it survives",
      P(["p::a::b"]) == {"p": ["a::b"]}, P(["p::a::b"]))
check("a line with no :: is dropped, not made global", P(["git status"]) == {}, P(["git status"]))
check("an empty project is dropped", P(["::git"]) == {})
check("an empty prefix is dropped", P(["p::"]) == {})
check("blank lines are dropped", P(["", "  ", "\n"]) == {})
check("None is tolerated", P(None) == {})
check("a bare string is tolerated, not iterated character by character",
      P("git status") == {}, P("git status"))
check("a stored dict (hand-edited settings) still works",
      P({"p": ["git"]}) == {"p": ["git"]}, P({"p": ["git"]}))
check("DEFAULT_SETTINGS ships it EMPTY", app.DEFAULT_SETTINGS["shell_allowlist"] == [],
      app.DEFAULT_SETTINGS["shell_allowlist"])

# ── 3. THE GATE. These are the checks that carry the security claims. ────────
print("\n=== the gate, driven through the real _execute_tool ===")
ALLOW = ["%s::git status" % PROJ]

asked, ran, r = gate("run_shell", "git status", perm="ask", allow=ALLOW)
check("an allowed prefix runs WITHOUT asking", (not asked) and ran, (asked, ran, r[:120]))
check("and the result is the tool's real output, not a stub", "ran: git status" in r, r[:120])

asked, ran, r = gate("run_shell", "git status", perm="ask", allow=[])
check("with an empty allowlist the same command DOES ask", asked and not ran, (asked, ran))

asked, ran, r = gate("run_shell", "del C:\\important", perm="ask", allow=ALLOW)
check("a command outside the allowlist still asks", asked and not ran, (asked, ran))

asked, ran, r = gate("run_shell", "git status && del x", perm="ask", allow=ALLOW)
check("*** a compound command still asks even with a matching prefix",
      asked and not ran, (asked, ran, r[:140]))

asked, ran, r = gate("run_shell", "git status", perm="off", allow=ALLOW)
# The refusal wording is batch 5 B2: a denial must read as a DECISION, not a mechanism
# failure, so it does not contain the word "off". Assert the property, then the text the app
# actually returns - an earlier draft asserted "off" in r and went red on correct code.
check("*** Off beats the allowlist: an entry can never re-enable a switched-off tool",
      (not ran) and (not asked) and "DENIED" in r, (asked, ran, r[:140]))
check("and it does not ask either - Off is silent and absolute", not asked, asked)

asked, ran, r = gate("run_shell", "git status", perm="always", allow=[])
check("Always needs no allowlist", (not asked) and ran, (asked, ran))

# B3 is shell-only. A non-shell tool takes no `command`, and letting a prefix entry approve
# one would turn a command allowlist into a general permission bypass.
ASKED.clear()
RAN.clear()
w.settings["tool_permissions"] = dict(app.DEFAULT_PERMS, **{"read_local_file": "ask"})
w.settings["shell_allowlist"] = ["%s::git status" % PROJ]
w._run_project = PROJ
_r = w._execute_tool("read_local_file", {"command": "git status", "path": "x"})
check("*** a prefix entry cannot auto-approve a NON-shell tool",
      len(ASKED) > 0 or "DENIED" in _r or "ERROR" in _r, (len(ASKED), _r[:140]))

asked, ran, r = gate("run_background", "npm run dev", perm="ask",
                     allow=["%s::npm run dev" % PROJ])
check("run_background is covered too", (not asked) and ran and "bg:" in r, (asked, ran, r[:120]))

asked, ran, r = gate("run_shell", "git status", perm="ask", allow=["otherproj::git status"])
check("*** another project's entry does not apply here", asked and not ran, (asked, ran))
asked, ran, r = gate("run_shell", "git status", perm="ask", allow=["otherproj::git status"],
                     project="otherproj")
check("and does apply when that project IS the running one", (not asked) and ran, (asked, ran))
asked, ran, r = gate("run_shell", "git status", perm="ask", allow=["::git status"])
check("no project selected: nothing is auto-approved", asked and not ran, (asked, ran))

# ── 4. fail CLOSED ───────────────────────────────────────────────────────────
print("\n=== a broken allowlist must fall through to the modal, never past it ===")
for bad in ({"not": "a list"}, "a string", 42, [None], ["p::"], ["p::  "]):
    asked, ran, r = gate("run_shell", "git status", perm="ask", allow=bad)
    if ran or not asked:
        check("falls through to Ask for %r" % (bad,), False, (asked, ran, str(r)[:120]))
        break
else:
    check("six malformed allowlist values all fall through to the modal", True)

# and a matcher that raises, not just bad data
orig = app.shell_prefix_match
app.shell_prefix_match = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    asked, ran, r = gate("run_shell", "git status", perm="ask", allow=ALLOW)
    check("*** if the matcher raises, the command still asks (fail closed)", asked and not ran,
          (asked, ran, str(r)[:140]))
finally:
    app.shell_prefix_match = orig

# ── 5. the skip is announced ─────────────────────────────────────────────────
print("\n=== an auto-approval is visible, not silent ===")
# Statuses posted by the EARLIER calls may still be queued on a busy machine; let the UI queue
# drain before listening, or STAT[0] is one of theirs (3 of 12 parallel runs, 2026-12-06).
import threading
_drained = threading.Event()
w._post(_drained.set)
check("(the earlier calls' statuses have drained)", _drained.wait(30))
STAT = []
w._set_status = lambda t: STAT.append(str(t))
w._run_chat_id = "c1"
w.chats = {"chats": {"c1": {"id": "c1", "title": "t", "messages": []}}, "order": ["c1"]}
w.current_chat_id = "c1"
asked, ran, r = gate("run_shell", "git status", perm="ask", allow=ALLOW)
import time
t0 = time.time()
while not STAT and time.time() - t0 < 3:
    time.sleep(0.02)
check("the status line names the tool and the prefix",
      bool(STAT) and "auto-approved" in STAT[0] and "git status" in STAT[0], STAT)
check("and it says which mechanism did it, so the user can go find the setting",
      bool(STAT) and "allowlist" in STAT[0], STAT)
asked, ran, r = gate("run_shell", "git status", perm="always", allow=[])
STAT.clear()
time.sleep(0.15)
check("an Always tool does not claim an allowlist approval it did not use",
      not any("auto-approved" in s for s in STAT), STAT)

# ── 6. plan mode still refuses, allowlist or not ─────────────────────────────
print("\n=== plan mode is unaffected ===")
SRC = pathlib.Path("deskpilot.py").read_text(encoding="utf-8")
i = SRC.find("PLAN_ALLOWED_TOOLS = frozenset({")
blk = SRC[i:SRC.find("})", i)]
check("run_shell is not plan-allowed", '"run_shell"' not in blk)
check("run_background is not plan-allowed", '"run_background"' not in blk)
check("so the allowlist cannot leak a change into planning", True)

# ── 7. the settings field exists in BOTH trees ───────────────────────────────
print("\n=== the field is configurable ===")
for tree in ("next", "../deskpilot_data/next"):
    p = pathlib.Path(tree) / "settings_schema.py"
    t = p.read_text(encoding="utf-8") if p.exists() else ""
    check("%s has the field" % tree, 'key="shell_allowlist"' in t, p)
    if t:
        j = t.find('key="shell_allowlist"')
        seg = t[j:j + 700]
        check("%s declares it type=list with a default of []" % tree,
              'type="list"' in seg and "default=[]" in seg, seg[:200])
        check("%s help warns that an interpreter entry approves arbitrary code" % tree,
              "interpreter" in seg and "arbitrary code" in seg, seg[:300])
        check("%s help states the single-command rule" % tree, "SINGLE command" in seg, seg[:300])
        check("%s help says it never overrides Off" % tree, "Never overrides" in seg, seg[:300])

print("\n=== nothing leaked ===")
check("the tool schemas were NOT changed (the model is not told which prefixes are pre-approved)",
      "shell_allowlist" not in json.dumps(app.TOOL_SCHEMAS), "allowlist leaked into a schema")
import shutil
shutil.rmtree(tmp, ignore_errors=True)
check("temp profile removed", not tmp.exists())

print("\n%d checks, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
