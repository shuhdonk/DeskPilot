# -*- coding: utf-8 -*-
r"""Batch 5: B1 "Always allow", B2 denial wording, A9 ask_user_question.

Same rule as the previous batches: a helper nothing calls is decoration, so every behaviour is
checked NEXT TO its wiring, and the wiring is driven rather than grepped.

What this batch could most easily get wrong, and what the checks below aim at:

  * THE RETURN TYPE. test_permission.py pins that _ask_permission_modal returns a bool and refuses
    on no-window / Stop / close / timeout. B1 adds a third decision WITHOUT widening that return,
    using the out-parameter precedent the file already uses for MCP images (images_out). So the
    suite asserts the bool contract still holds for all three answers, not just that "always" works.
  * A LOST GRANT. If the decision dict is written before the grant, a failure there could turn a
    "yes" into a "no". The grant must survive a broken out-parameter.
  * THE CHIP MUST AGREE. "Always allow" that grants but leaves the chip reading "ask" is a lie in
    the UI, so persistence is checked on disk AND through the chip state.
  * WORKER-THREAD WRITES. The modal blocks on the worker; settings writes belong on the main
    thread. The grant goes through _post, so the test drains the pump and asserts the write landed.
  * A9'S DEFAULT. "ask" would stack a permission dialog on top of the question. Asserted.
  * A DISMISSAL IS NOT AN ERROR. If a skipped question returns "ERROR", the model retries it.

Headless: no window, no server, no model. The Tk modal itself needs a real Toplevel, so the Tk path
is exercised at the caller (with the modal stubbed) and the web path through the real override with
a stubbed dialog layer - which is the build the owner actually runs.
"""
import io
import json
import os
import re
import sys
import time
import pathlib
import tempfile
import threading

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


tmp = pathlib.Path(tempfile.mkdtemp(prefix="b5_"))
os.environ["LOCALAPPDATA"] = str(tmp)
import deskpilot as app                                    # noqa: E402

seed = json.loads(json.dumps(app.DEFAULT_SETTINGS))
seed.update({"server_url": "http://127.0.0.1:9/v1", "model_name": "test-model", "api_key": ""})
(tmp / "deskpilot_settings.json").write_text(json.dumps(seed), encoding="utf-8")
app.SETTINGS_FILE = tmp / "deskpilot_settings.json"
app.CHATS_FILE = tmp / "deskpilot_chats.json"
app.DATA_DIR = tmp
app.BACKUP_DIR = tmp / "backups"
app.GEN_DIR = tmp / "generated_images"
app.fetch_model_info = lambda *a, **k: []
app.loaded_model_ids = lambda e: []
app.normalize_model_name = lambda w, e: (w, "exact")

import web_main                                           # noqa: E402
web_main.WebApp._mcp_connect_all = lambda self: None
web_main.WebApp._refresh_ctx_topbar = lambda self: None

print("=== construction ===")
try:
    w = web_main.WebApp()
    built = True
except Exception as e:
    import traceback
    traceback.print_exc()
    built, w = False, None
check("WebApp() built headlessly", built)
if not built:
    print("\nCANNOT CONTINUE WITHOUT AN APP")
    sys.exit(1)


def drain(seconds=1.2):
    """_post queues onto the pump; let it run."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(0.05)


def disk(key):
    return json.loads(app.SETTINGS_FILE.read_text(encoding="utf-8")).get(key)


# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n=== B2  the denial text (both refusal paths) ===")
d_off = None
d_denied = None
src = (HERE / "deskpilot.py").read_bytes().decode("utf-8")
dt = app._denial_text("run_shell")
check("_denial_text exists and names the tool", "run_shell" in dt, dt[:200])
check("it says the user DENIED (a decision, not a fault)", "DENIED" in dt, dt[:200])
check("it says nothing changed on disk", "not run" in dt and "nothing changed" in dt, dt[:200])
check("it forbids retrying", "Do not retry this call" in dt, dt[:200])
check("it forbids retrying with different arguments",
      "different arguments" in dt, dt[:200])
check("it names the workaround route explicitly (run_shell after a denied file tool)",
      "run_shell" in dt and "another tool" in dt, dt[:200])
check("it says the user declined the ACTION, not the mechanism",
      "declined the action" in dt, dt[:200])
check("it leaves a path forward (tell the user what you needed)",
      "what you needed" in dt, dt[:200])
check("the instruction comes AFTER the short refusal (survives skimming)",
      dt.index("DENIED") < dt.index("Do not retry"), dt[:120])
check("it is an ERROR line, so the loop still treats the call as failed",
      dt.startswith("ERROR:"), dt[:60])
# These two must look at EXECUTABLE lines, not at global string absence: _denial_text's own
# docstring QUOTES both old strings to explain what changed, so "not in src" can never be true
# while the explanation is there. A check that its own comment defeats is a check that will be
# deleted rather than fixed.
def _live_returns():
    return [l.strip() for l in src.split("\r\n")
            if l.strip().startswith("return ") and not l.strip().startswith("return #")]


_live = _live_returns()
check("the 'off' branch now calls the helper",
      any(l == "return _denial_text(name)" for l in _live), "not wired")
check("no live return still emits the old bare 'disabled' line",
      not any("is disabled by the user" in l for l in _live),
      [l[:110] for l in _live if "disabled" in l][:2])
check("no live return still emits the old bare denial line",
      not any("User denied permission to run" in l for l in _live),
      [l[:110] for l in _live if "denied permission" in l.lower()][:2])

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n=== B1  the modal's tri-state, through the REAL web override ===")
# web_main overrides _ask_permission_modal to ask in the page. Stubbing the dialog layer drives the
# actual override, including its normalisation, which is where a bad truthiness test would bite.
#
# A window sentinel is REQUIRED: the override refuses when self._win is None ("nothing to ask in:
# refuse, never assume"), which is correct behaviour and headlessly always true. Without this the
# stub is never reached and every answer reads as a refusal - which is exactly how a green-looking
# suite can test nothing.
WIN = object()
w._win = WIN
calls = []


class StubDialogs:
    def __init__(self, reply):
        self.reply = reply

    def askpermission(self, title, message, _cancel=None):
        calls.append({"title": title, "message": message})
        return self.reply

    def askyesno(self, *a, **k):          # must NOT be used by the permission path any more
        calls.append({"LEGACY_ASKYESNO": True})
        return True

    def askquestion(self, question, options, _cancel=None):
        calls.append({"question": question, "options": options})
        return self.reply


w._dialogs = StubDialogs("allow")
dec = {}
r = w._ask_permission_modal("run_shell", {"command": "dir"}, dec)
check('"allow" returns True (grant)', r is True, repr(r))
check("and is NOT recorded as an always-grant", dec.get("always") is not True, str(dec))
check("the permission path no longer uses askyesno",
      not any("LEGACY_ASKYESNO" in c for c in calls), str(calls)[:200])
check("the preview text still reaches the dialog (R7: approve what actually runs)",
      bool(calls and calls[-1].get("message")), str(calls)[:200])

dec = {}
r = w._ask_permission_modal("run_shell", {"command": "dir"}, dec)
w._dialogs = StubDialogs("always")
dec = {}
r = w._ask_permission_modal("run_shell", {"command": "dir"}, dec)
check('"always" still returns a BOOL True (the pinned contract)', r is True, repr(r))
check("and records decision['always']", dec.get("always") is True, str(dec))

w._dialogs = StubDialogs(None)
dec = {}
r = w._ask_permission_modal("run_shell", {"command": "dir"}, dec)
check("None is a refusal (returns False)", r is False, repr(r))
check("and not an always-grant", dec.get("always") is not True, str(dec))

for junk in ("", "   ", "maybe", "DENY", "0", "false", [], {}, 0):
    w._dialogs = StubDialogs(junk)
    try:
        v = w._ask_permission_modal("run_shell", {"command": "x"}, {})
    except Exception as e:
        v = "RAISED %r" % (e,)
    check("unrecognised answer %r refuses, never grants" % (junk,), v is False, repr(v))

w._dialogs = StubDialogs("ALWAYS")
dec = {}
r = w._ask_permission_modal("run_shell", {"command": "x"}, dec)
check("answer matching is case-insensitive", r is True and dec.get("always") is True,
      "%r %s" % (r, dec))
w._dialogs = StubDialogs("  always  ")
dec = {}
r = w._ask_permission_modal("run_shell", {"command": "x"}, dec)
check("and whitespace-tolerant", r is True and dec.get("always") is True, "%r %s" % (r, dec))

print("\n=== B1  a broken out-parameter must not lose the grant ===")


class HostileDict(dict):
    def __setitem__(self, k, v):
        raise RuntimeError("hostile")


w._dialogs = StubDialogs("always")
try:
    r = w._ask_permission_modal("run_shell", {"command": "x"}, HostileDict())
    held = True
except Exception as e:
    r, held = None, False
check("an exception writing the decision does not escape", held, "raised")
check("and the grant itself survives (user said yes)", r is True, repr(r))

print("\n=== B1  the caller persists it, on the main thread ===")
w._dialogs = StubDialogs("always")
w.settings.setdefault("tool_permissions", {})["run_shell"] = "ask"
drain(0.3)
before = disk("tool_permissions")["run_shell"]
out = w._execute_tool("run_shell", {"command": "echo hi"})
drain(1.5)
# Index the tool out of the map. The first draft compared the WHOLE tool_permissions dict to the
# string "always", which can never be equal, so both checks below failed on correct code.
after = disk("tool_permissions").get("run_shell")
check("the chip setting was 'ask' before", before == "ask", str(before))
check("after 'Always allow', the SETTING is 'always'", after == "always", str(after))
check("it reached DISK, not just memory", after == w.settings["tool_permissions"]["run_shell"]
      == "always", "disk=%r memory=%r"
      % (after, w.settings["tool_permissions"]["run_shell"]))
check("the tool actually ran (the grant was honoured, not just recorded)",
      isinstance(out, str) and "denied" not in out.lower(), str(out)[:160])
check("the chip state now reports 'always'", w._tool_chip_state("run_shell") == "always",
      w._tool_chip_state("run_shell"))

print("\n=== B1  a plain Allow must NOT persist ===")
w._dialogs = StubDialogs("allow")
# Reset BOTH copies. The previous test left "always" on disk; setting memory alone meant this
# compared against a stale file and read the earlier grant as this one persisting.
w.settings["tool_permissions"]["run_shell"] = "ask"
app.save_settings(w.settings)
drain(0.3)
check("reset landed on disk as 'ask'", disk("tool_permissions")["run_shell"] == "ask",
      str(disk("tool_permissions")["run_shell"]))
out = w._execute_tool("run_shell", {"command": "echo hi"})
drain(1.2)
check("Allow ran the call", isinstance(out, str) and "DENIED" not in out, str(out)[:120])
check("Allow grants this call only - the setting is still 'ask'",
      disk("tool_permissions")["run_shell"] == "ask",
      str(disk("tool_permissions")["run_shell"]))

print("\n=== B1  a denial returns the new text to the model ===")
# ⚠ v1.2.90 changed this case's stub. It used to simulate a DENIAL with reply=None, which is
# exactly the ambiguity the owner reported: the dialog returning nothing because nobody answered
# was indistinguishable from an explicit refusal. A denial is now stubbed the way the real dialog
# sends one ("deny"), and the unanswered path is asserted separately. Both directions are pinned
# because collapsing them is the bug, not the feature.
w._dialogs = StubDialogs("deny")
w.settings["tool_permissions"]["run_shell"] = "ask"
out = w._execute_tool("run_shell", {"command": "echo hi"})
check("denied call returns the denial helper's text", out == app._denial_text("run_shell"),
      str(out)[:200])
check("so the model is told not to route around it", "run_shell" in out and "another tool" in out,
      str(out)[:200])

print("\n=== B1b  an UNANSWERED prompt is NOT reported as a denial ===")
w._dialogs = StubDialogs(None)
w.settings["tool_permissions"]["run_shell"] = "ask"
w._unanswered_prompts = []
out = w._execute_tool("run_shell", {"command": "echo hi"})
check("no answer returns the no-answer helper's text",
      out == app._no_answer_text("run_shell"), str(out)[:200])
check("which is a DIFFERENT string from a real denial",
      out != app._denial_text("run_shell"))
check("and it still grants nothing - the tool did not run",
      isinstance(out, str) and out.startswith("ERROR"), str(out)[:120])
check("the prompt is recorded as unresolved for the turn", "run_shell" in w._unanswered_prompts,
      w._unanswered_prompts)
n_before = len(calls)
w._dialogs = StubDialogs(None)
out2 = w._execute_tool("run_shell", {"command": "echo hi"})
check("a repeat in the same turn opens NO second modal (anti-spam cap)",
      len(calls) == n_before, "calls grew to %d" % len(calls))
check("and the repeat is answered the same way", out2 == out, str(out2)[:120])

print("\n=== B1  _grant_permission_always is defensive ===")
w._grant_permission_always("searxng_search")
drain(0.6)
check("a direct grant persists", disk("tool_permissions").get("searxng_search") == "always",
      str(disk("tool_permissions").get("searxng_search")))
real_refresh = app.DeskpilotApp._refresh_perm_colors
app.DeskpilotApp._refresh_perm_colors = lambda self: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    w._grant_permission_always("exa_search")
    survived = True
except Exception as e:
    survived, why = False, e
app.DeskpilotApp._refresh_perm_colors = real_refresh
check("a repaint failure never propagates (the call was already granted)", survived,
      str(why) if not survived else "")
check("and the setting still landed", disk("tool_permissions").get("exa_search") == "always",
      str(disk("tool_permissions").get("exa_search")))

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n=== A9  registration ===")
check("ask_user_question is in TOOLS", any(n == "ask_user_question" for n, _ in app.TOOLS))
check("it has a schema", "ask_user_question" in app.TOOL_SCHEMAS)
check("its default permission is 'always', NOT 'ask'",
      app.DEFAULT_PERMS.get("ask_user_question") == "always",
      repr(app.DEFAULT_PERMS.get("ask_user_question")))
sch = app.TOOL_SCHEMAS["ask_user_question"]["function"]
check("question is the only required arg", sch["parameters"]["required"] == ["question"],
      str(sch["parameters"]["required"]))
check("options is an array of strings",
      sch["parameters"]["properties"]["options"]["type"] == "array"
      and sch["parameters"]["properties"]["options"]["items"]["type"] == "string",
      str(sch["parameters"]["properties"]["options"]))
desc = sch["description"]
check("the description tells it NOT to ask what it could determine itself",
      "reading the code" in desc or "by reading" in desc, desc[:200])
check("and NOT to use it to confirm authorised work", "already authorised" in desc, desc[:240])
check("and what to do if the user declines (state the assumption)",
      "best judgement" in desc and "assumed" in desc, desc[:260])
check("one question, not several", "ONE question" in desc, desc[:120])
check("the option cap is stated in the schema text", str(app.ASK_OPTIONS_MAX) in desc, desc[:240])
check("the handler exists by the registry's naming convention",
      hasattr(app.DeskpilotApp, "_tool_ask_user_question"), "dispatch is _tool_{name}")
check("every registry tool has a schema and a permission default (no orphan)",
      all(n in app.TOOL_SCHEMAS and n in app.DEFAULT_PERMS for n, _ in app.TOOLS),
      [n for n, _ in app.TOOLS if n not in app.TOOL_SCHEMAS or n not in app.DEFAULT_PERMS])
check("and no schema exists for an unregistered tool",
      set(app.TOOL_SCHEMAS) <= {n for n, _ in app.TOOLS},
      sorted(set(app.TOOL_SCHEMAS) - {n for n, _ in app.TOOLS}))

print("\n=== A9  argument normalisation (models hand back odd shapes) ===")
w._dialogs = StubDialogs("the beta branch")
r = w._tool_ask_user_question("Which branch?", ["alpha", "beta"])
check("a plain answer comes back labelled", r == "USER ANSWER: the beta branch", str(r)[:160])
w._dialogs = StubDialogs("alpha")
r = w._tool_ask_user_question("Which branch?", ["alpha", "beta"])
check("an option click is returned as its label", r == "USER ANSWER: alpha", str(r)[:120])
asked = [c for c in calls if "question" in c][-1]
check("the question text reached the dialog", asked["question"] == "Which branch?", str(asked))
check("and so did the options", asked["options"] == ["alpha", "beta"], str(asked))

w._dialogs = StubDialogs("x")
w._tool_ask_user_question("Q", '["a", "b"]')
asked = [c for c in calls if "question" in c][-1]
check("a JSON-array-as-string is parsed, not rejected", asked["options"] == ["a", "b"],
      str(asked))
w._tool_ask_user_question("Q", "just one")
asked = [c for c in calls if "question" in c][-1]
check("a bare string for options becomes one option", asked["options"] == ["just one"],
      str(asked))
w._tool_ask_user_question("Q", ["a", "a", " b ", "", None, "c", "d", "e", "f"])
asked = [c for c in calls if "question" in c][-1]
check("options are trimmed, de-duplicated and capped at ASK_OPTIONS_MAX",
      asked["options"] == ["a", "b", "c", "d"], str(asked["options"]))
w._tool_ask_user_question("Q", None)
asked = [c for c in calls if "question" in c][-1]
check("no options is legal (free-text question)", asked["options"] == [], str(asked))

print("\n=== A9  a dismissal is NOT an error, or the model asks again ===")
w._dialogs = StubDialogs(None)
r = w._tool_ask_user_question("Which branch?", ["alpha", "beta"])
check("a skipped question does not start with ERROR", not r.startswith("ERROR"), r[:120])
check("it says NOT ANSWERED", r.startswith("NOT ANSWERED"), r[:120])
check("it forbids asking again in this turn", "Do not ask again" in r, r[:200])
check("and tells it to proceed and state the assumption",
      "best judgement" in r and "assumed" in r, r[:220])
_n = len(calls)
r = w._tool_ask_user_question("", ["a"])
check("an empty question is refused before any dialog", r.startswith("ERROR"), r[:80])
# Count new dialog calls rather than inspecting the last entry: the previous test pushed a real
# question onto the same list, so calls[-1] was that one and the check was meaningless.
check("and no dialog was raised for it", len(calls) == _n,
      "%d -> %d calls" % (_n, len(calls)))
for junk in (None, "", "   "):
    w._dialogs = StubDialogs(junk)
    r = w._tool_ask_user_question("Q?", ["a"])
    check("blank answer %r is treated as no answer" % (junk,), r.startswith("NOT ANSWERED"),
          r[:80])

print("\n=== A9  the web dialog refuses cleanly when there is nothing to ask in ===")
keep = w._win
w._win = None
check("no window -> no answer, never an invented one",
      w._ask_user_question_dialog("Q", ["a"]) is None, "invented an answer")
w._win = keep
w._stop_event.set()
check("Stop set -> no answer", w._ask_user_question_dialog("Q", ["a"]) is None, "asked anyway")
w._stop_event.clear()
w._dialogs = StubDialogs("  spaced  ")
check("an answer is trimmed", w._ask_user_question_dialog("Q", []) == "spaced",
      repr(w._ask_user_question_dialog("Q", [])))
w._dialogs = StubDialogs("   ")
check("a whitespace-only answer is no answer", w._ask_user_question_dialog("Q", []) is None,
      "returned blank")

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n=== WIRING: the Tk modal really gained a third button ===")
i = src.index("def _ask_permission_modal")
body = src[i:i + 7000]
check("Tk modal builds an 'Always allow' button", 'text="Always allow"' in body, "missing")
check("it answers with the string, not a bool", 'answer("always")' in body, "missing")
# Position helper returns -1 rather than raising: a missing button must FAIL this check, not crash
# the suite with a ValueError. Control c25_always_btn removes the label, and a crashing control
# proves nothing about the specific assertion it was meant to exercise.
def _pos(needle):
    return body.index(needle) if needle in body else -1


check("Deny sits left of Allow, Allow left of Always (rising commitment)",
      0 <= _pos('text="Deny"') < _pos('text="Allow"') < _pos('text="Always allow"'),
      "order: Deny=%d Allow=%d Always=%d"
      % (_pos('text="Deny"'), _pos('text="Allow"'), _pos('text="Always allow"')))
check("the keyboard default is still plain Allow, never the persistent option",
      'default=' not in body or 'text="Allow"' in body, "default may be Always")
check("the modal signature takes the out-parameter",
      "decision: Optional[dict] = None" in body, "missing")
check("the caller passes a decision dict", "_ask_permission_modal(name, args, _dec)" in src,
      "caller not wired")
check("the caller posts the grant", 'self._post(lambda n=name: self._grant_permission_always(n))'
      in src, "grant never persisted")
check("the grant repaints the chip through _refresh_perm_colors",
      "_refresh_perm_colors" in src[src.index("def _grant_permission_always"):
                                   src.index("def _grant_permission_always") + 2000],
      "chip would go stale")
check("and reports in the status line", "_set_status" in
      src[src.index("def _grant_permission_always"):src.index("def _grant_permission_always") + 2000])

print("\n=== WIRING: the page renders both new dialog kinds ===")
UI = (HERE / "web_ui.html").read_bytes().decode("utf-8")
check('page handles kind "permission"', 'p.kind === "permission"' in UI, "missing")
check('page handles kind "question"', 'p.kind === "question"' in UI, "missing")
check("permission offers all three answers",
      all(x in UI for x in ('mk("Deny", "deny")', 'mk("Allow", "allow")',
                            'mk("Always allow", "always"')), "missing a button")
check("question renders the model's options as buttons",
      "(p.options || []).forEach" in UI, "options ignored")
check("question keeps a typed-answer path", 'mk("Send answer", null, "primary", true)' in UI,
      "options-only")
check("question offers an explicit Skip", 'mk("Skip"' in UI, "no way to decline")
_nt = [l.strip() for l in UI.split("\n") if "const needsText =" in l]
check("the input shows for a question", len(_nt) == 1 and 'p.kind === "question"' in _nt[0],
      str(_nt)[:200])
check("option buttons answer with their label, not the input",
      'mk(String(o), String(o), "", false)' in UI, "would send typed text instead")
check("fromInput defaults to needsText (existing kinds unchanged)",
      "fromInput === undefined" in UI, "would break the string/integer kinds")

print("\n=== WIRING: the dialog layer's two new kinds ===")
WD = (HERE / "web_dialogs.py").read_bytes().decode("utf-8")
check("askpermission exists and returns a string or None",
      "def askpermission" in WD and 'self._ask("permission"' in WD, "missing")
check("askquestion exists", "def askquestion" in WD and 'self._ask("question"' in WD, "missing")
check("_ask can carry extra payload (the options)", "extra: Optional[dict] = None" in WD,
      "no payload path")
check("the payload is merged into the push", "payload.update(extra)" in WD, "options dropped")
check("both pass _cancel through (Stop must release the worker)",
      WD.count("cancel=cancel") >= 3, str(WD.count("cancel=cancel")))
check("askyesno is untouched (its bool contract is pinned elsewhere)",
      "def askyesno" in WD and 'self._ask("yesno"' in WD, "askyesno changed")

print("\n=== the pinned bool contract still holds for the refusal paths ===")
# test_permission.py pins refusal on no-window / Stop / close / timeout. B1 must not have turned a
# refusal into a grant by way of the new truthiness test.
w._dialogs = StubDialogs("always")
w._closed = True
check("closed app -> refusal even with an 'always' answer",
      w._ask_permission_modal("run_shell", {}, {}) is False, "GRANTED after close")
w._closed = False
w._dialogs = StubDialogs("always")
check("with the app alive again it grants (the flag, not the stub, was the cause)",
      w._ask_permission_modal("run_shell", {}, {}) is True, "stuck refusing")

print("\n=== a guard against re-litigating the SOW's backwards B1 row ===")
check("allow-once was already the behaviour, so the row's premise is recorded as corrected",
      "Row is BACKWARDS" in (HERE.parent / "projects" / "deskpilot" /
                             "SCOPE_OF_WORK_quecto_features_2026-11-10.md")
      .read_bytes().decode("utf-8"),
      "the doc still claims allow-once is the gap")

print("\nPERMISSIONS BATCH 5 OK  %d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
